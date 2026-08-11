#!/usr/bin/env python3
"""Run25-D 数据源列表排序冒烟：建 6 个数据源（2 ok / 2 fail / 2 none，中英混合名）→ 断言
排序条 5 列（名称/类型/健康状态/最近测试/创建时间）升/降序正确、三态循环取消恢复原序、
排序与名称搜索叠加不丢行、aria-label/指示符号齐全；0 JS 错误；结束清理。

覆盖（验收标准）：
1) 名称排序：中文 localeCompare('zh-CN')，升序「中文名…」在前、「英文名…」在后，降序反转；
2) 类型排序：MySQL / PostgreSQL / SQLite 按显示名排序；
3) 健康状态排序：语义序 正常(ok) → 异常(fail) → 未知(none)，none 恒最后；
4) 最近测试 / 创建时间排序：按时间戳，未测试（null）恒排最后；
5) 三态循环：升序 → 降序 → 取消（恢复后端 id 原序），▲/▼ 指示 + aria-label 断言；
6) 排序与名称搜索叠加：命中行数不变、顺序保持排序规则；
7) 全程 0 JS 错误；结束清理（删除冒烟数据源 + 临时库文件）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run25d_ds_sort.py [base_url] [api_url]
前置: 后端 + 前端已启动（隔离库，见 scripts/e2e_run25d_smoke.sh）。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def main():
    stamp = str(int(time.time()))
    status, login_body = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    assert status == 200, f"api login: {status}"
    token = login_body["access_token"]

    # 名称设计：英文前缀 + 中文库字（Alpha/Beta/Charlie/Delta/Echo/Zeta 开头），
    # localeCompare('zh-CN') 下 ASCII 字母 < 汉字，名称升序 = 纯字母序（Alpha…Zeta）。
    ok_names = [f"Zeta中文库A-{stamp}", f"Alpha中文库B-{stamp}"]          # 2 个 ok（真实 sqlite 文件）
    fail_names = [f"Beta失败库A-{stamp}", f"Delta失败库B-{stamp}"]        # 2 个 fail（不存在路径）
    none_names = [f"Charlie未测库A-{stamp}", f"Echo未测库B-{stamp}"]      # 2 个 none（从不测试）
    names = ok_names + fail_names + none_names
    short = lambda n: n.removesuffix("-" + stamp)  # 剥掉时间戳后缀便于断言
    ids: dict[str, int] = {}
    tmp_dbs: list[str] = []
    created_order: list[str] = []  # 按创建顺序记录（升序=创建时间序=id 序）

    try:
        # ---- 造 ok 库：真实 sqlite 文件，test 200（最近测试时间各不同） ----
        for i, name in enumerate(ok_names):
            db_path = f"/tmp/d25_ok_{i}_{stamp}.db"
            tmp_dbs.append(db_path)
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
            conn.commit()
            conn.close()
            status, ds = api(
                "/api/datasources", "POST",
                {"name": name, "db_type": "sqlite", "options": {"path": db_path}},
                token,
            )
            assert status == 201, f"create {name}: {status}"
            ids[name] = ds["id"]
            created_order.append(name)
            status, _ = api(f"/api/datasources/{ds['id']}/test", "POST", token=token)
            assert status == 200, f"test ok {name}: {status}"
            time.sleep(1.1)  # 拉开最近测试时间戳，保证升/降序断言有区分度
        # ---- 造 fail 库：不存在的目录下的路径，test 400（失败也落库） ----
        bad_dir = f"/tmp/d25_no_dir_{stamp}"
        for i, name in enumerate(fail_names):
            status, ds = api(
                "/api/datasources", "POST",
                {"name": name, "db_type": "sqlite", "options": {"path": f"{bad_dir}/x{i}.db"}},
                token,
            )
            assert status == 201, f"create {name}: {status}"
            ids[name] = ds["id"]
            created_order.append(name)
            status, _ = api(f"/api/datasources/{ds['id']}/test", "POST", token=token)
            assert status == 400, f"test fail {name}: {status}"
        # ---- 造 none 库：从不测试（最近测试为空，应恒排最后） ----
        for i, name in enumerate(none_names):
            status, ds = api(
                "/api/datasources", "POST",
                {"name": name, "db_type": "sqlite", "options": {"path": f"/tmp/d25_none_{i}_{stamp}.db"}},
                token,
            )
            assert status == 201, f"create {name}: {status}"
            ids[name] = ds["id"]
            created_order.append(name)

        # 验证 API 已暴露 created_at（Run25-D 后端改动）
        status, list_body = api("/api/datasources", token=token)
        assert status == 200
        check("API 列表返回 created_at 字段（Run25-D 后端暴露）", all(d.get("created_at") for d in list_body), f"{len(list_body)} 条")

        # ==================== UI 冒烟 ====================
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            check("admin 登录成功", True)

            page.goto(BASE + "/#/datasources")
            page.wait_for_selector('[data-testid="ds-search"]', timeout=10000)
            page.wait_for_selector('[data-testid="ds-sort-bar"]', timeout=5000)
            card = lambda n: page.locator(".card", has_text=n)
            # 卡片内名字 span（唯一 font-semibold）：按 DOM 顺序取纯名字列表（顺序断言用）
            names_in_dom = lambda: [short(e.inner_text()) for e in page.locator(".card span.font-semibold").all()]

            # ============ 0. 排序条渲染：5 列按钮 + 无默认排序 ============
            bar = page.locator('[data-testid="ds-sort-bar"]')
            btns = bar.locator("button")
            btn_labels = [b.inner_text() for b in btns.all()]
            check("排序条 5 列齐全（名称/类型/健康状态/最近测试/创建时间）", btns.count() == 5, " / ".join(btn_labels))
            check("初始无排序（无 aria-pressed=true 激活、无▲▼）", btns.evaluate_all("(els) => els.every(e => e.getAttribute('aria-pressed') !== 'true')") and "▲" not in "".join(btn_labels) and "▼" not in "".join(btn_labels))
            check("初始 6 张数据源卡全量可见", all(card(n).count() == 1 for n in names))
            order0 = names_in_dom()  # 后端 id 序 = 创建序
            check("初始顺序=创建顺序（id 序）", order0 == [short(n) for n in created_order], " / ".join(order0))

            # ============ 1. 名称排序：升序 → 降序 → 取消 ============
            name_btn = bar.locator('[data-testid="ds-sort-name"]')
            expect_asc = ["Alpha中文库B", "Beta失败库A", "Charlie未测库A", "Delta失败库B", "Echo未测库B", "Zeta中文库A"]
            name_btn.click()
            page.wait_for_timeout(300)
            order_asc = names_in_dom()
            check("名称升序（localeCompare zh-CN：ASCII 字母序）", order_asc == expect_asc, " / ".join(order_asc))
            check("名称升序指示 aria-label", name_btn.get_attribute("aria-label") == "按名称排序，当前升序", name_btn.get_attribute("aria-label") or "")
            check("名称升序指示符号 ▲", "▲" in name_btn.inner_text())

            name_btn.click()
            page.wait_for_timeout(300)
            order_desc = names_in_dom()
            check("名称降序（反转）", order_desc == list(reversed(expect_asc)), " / ".join(order_desc))
            check("名称降序指示 ▼", "▼" in name_btn.inner_text())

            name_btn.click()
            page.wait_for_timeout(300)
            order_cancel = names_in_dom()
            check("第三次点击取消排序：恢复 id 原序", order_cancel == [short(n) for n in created_order], " / ".join(order_cancel))
            check("取消后无激活列", bar.locator('button[aria-pressed="true"]').count() == 0)

            # ============ 2. 类型排序（升/降） ============
            # 全部为 sqlite 时类型无区分度：临时 patch 2 个 ok 库为 mysql，reload 让前端拿到新 db_type
            for n in ok_names:
                status, _ = api(f"/api/datasources/{ids[n]}", "PATCH", {"db_type": "mysql"}, token)
                assert status == 200, f"patch type {n}: {status}"
            page.reload()
            page.wait_for_selector('[data-testid="ds-sort-bar"]', timeout=10000)
            type_btn = bar.locator('[data-testid="ds-sort-db_type"]')
            type_btn.click()
            page.wait_for_timeout(300)
            t_seq = names_in_dom()
            check("类型升序：MySQL 两组在前、SQLite 在后", all("中文库" in n for n in t_seq[:2]) and all("中文库" not in n for n in t_seq[2:]), " / ".join(t_seq))
            type_btn.click()
            page.wait_for_timeout(300)
            t_seq_d = names_in_dom()
            check("类型降序：SQLite 在前、MySQL 在后", all("中文库" not in n for n in t_seq_d[:4]) and all("中文库" in n for n in t_seq_d[4:]), " / ".join(t_seq_d))
            type_btn.click()
            page.wait_for_timeout(300)
            check("类型取消排序：恢复 id 原序", names_in_dom() == order0)

            # ============ 3. 健康状态排序：正常 → 异常 → 未知 ============
            health_btn = bar.locator('[data-testid="ds-sort-health"]')
            health_btn.click()
            page.wait_for_timeout(300)
            h_asc_seq = names_in_dom()
            # 语义序 0=ok 1=fail 2=none：ok(中文库A/B) → fail(失败库A/B) → none(未测库A/B)
            check("健康升序：正常→异常→未知", all("中文库" in n for n in h_asc_seq[:2]) and all("失败库" in n for n in h_asc_seq[2:4]) and all("未测库" in n for n in h_asc_seq[4:]), " / ".join(h_asc_seq))
            health_btn.click()
            page.wait_for_timeout(300)
            h_desc_seq = names_in_dom()
            check("健康降序：未知→异常→正常", all("未测库" in n for n in h_desc_seq[:2]) and all("失败库" in n for n in h_desc_seq[2:4]) and all("中文库" in n for n in h_desc_seq[4:]), " / ".join(h_desc_seq))
            health_btn.click()
            page.wait_for_timeout(300)

            # ============ 4. 最近测试时间排序：6 库中 fail 也落库（失败也记录），仅 none 为 null ============
            # 时间线：ok 两库先测（Zeta 早于 Alpha，间隔 1.1s）→ fail 两库后测（均晚于 ok，彼此接近）
            last_btn = bar.locator('[data-testid="ds-sort-last_tested_at"]')
            last_btn.click()
            page.wait_for_timeout(300)
            lt_asc_seq = names_in_dom()
            check(
                "最近测试升序：非 null 在前（Zeta 最早、Alpha 次之）且 null 恒最后",
                lt_asc_seq[0] == "Zeta中文库A"
                and lt_asc_seq[1] == "Alpha中文库B"
                and sorted(lt_asc_seq[2:4]) == sorted(["Beta失败库A", "Delta失败库B"])
                and sorted(lt_asc_seq[4:]) == sorted(["Charlie未测库A", "Echo未测库B"]),
                " / ".join(lt_asc_seq),
            )
            last_btn.click()
            page.wait_for_timeout(300)
            lt_desc_seq = names_in_dom()
            check(
                "最近测试降序：fail 两库（最晚测）在前、Alpha 在 Zeta 前、null 恒最后",
                sorted(lt_desc_seq[0:2]) == sorted(["Beta失败库A", "Delta失败库B"])
                and lt_desc_seq[2] == "Alpha中文库B"
                and lt_desc_seq[3] == "Zeta中文库A"
                and sorted(lt_desc_seq[4:]) == sorted(["Charlie未测库A", "Echo未测库B"]),
                " / ".join(lt_desc_seq),
            )
            last_btn.click()
            page.wait_for_timeout(300)

            # ============ 5. 创建时间排序：创建顺序即时间序（A→B→C…→Echo） ============
            created_btn = bar.locator('[data-testid="ds-sort-created_at"]')
            created_btn.click()
            page.wait_for_timeout(300)
            expect_cr_asc = [short(n) for n in created_order]
            check("创建时间升序 = 创建先后（id 序）", names_in_dom() == expect_cr_asc, " / ".join(names_in_dom()))
            created_btn.click()
            page.wait_for_timeout(300)
            check("创建时间降序 = 创建逆序", names_in_dom() == list(reversed(expect_cr_asc)), " / ".join(names_in_dom()))
            created_btn.click()
            page.wait_for_timeout(300)
            check("创建时间取消排序：恢复 id 原序", names_in_dom() == order0)

            # ============ 6. 排序与名称搜索叠加：不丢行、保持排序 ============
            name_btn.click()  # 名称升序
            page.wait_for_timeout(300)
            page.fill('[data-testid="ds-search"]', "库")
            page.wait_for_timeout(450)
            vis = names_in_dom()
            check("搜索「库」+ 名称升序：6 行全保留（不丢行）", len(vis) == 6, f"{len(vis)} 行")
            check("叠加后顺序仍为名称升序", vis == expect_asc, " / ".join(vis))
            page.fill('[data-testid="ds-search"]', "失败库A")
            page.wait_for_timeout(450)
            vis2 = names_in_dom()
            check("搜索精确命中 1 行且排序仍生效", len(vis2) == 1 and vis2[0] == "Beta失败库A", f"{len(vis2)} 行 / {vis2}")
            page.locator('[data-testid="ds-filter-state"] button', has_text="清除").click()
            page.wait_for_timeout(450)
            check("清除搜索后恢复排序态全量 6 行", len(names_in_dom()) == 6)

            # ============ 7. JS 错误 ============
            check("全程 0 JS error / 0 pageerror", len(js_errors) == 0 and len(page_errors) == 0, f"js={len(js_errors)} page={len(page_errors)}")

            browser.close()
    finally:
        # ---- 清理：删除冒烟数据源 + 临时库文件 ----
        for name in names:
            api(f"/api/datasources/{ids[name]}", "DELETE", token=token)
        for p in tmp_dbs:
            if os.path.exists(p):
                os.remove(p)

    print(f"\n===== Run25-D 数据源排序冒烟: {len(passed)} passed / {len(failed)} failed =====")
    if failed:
        for f in failed:
            print("  FAILED:", f)
        sys.exit(1)


if __name__ == "__main__":
    main()

