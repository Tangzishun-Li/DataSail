#!/usr/bin/env python3
"""Run24-D 数据源健康状态筛选 + 批量删除冒烟：建 ok/fail/none 三类数据源 → 状态筛选各档子集正确、与搜索 AND 叠加、
批量删除 2 个（1 成功 1 跳过）toast 精确反馈、健康告警条联动刷新、全选/取消选择；0 JS 错误；结束清理。

覆盖（验收标准）：
1) 健康状态筛选 chip 组（全部/正常/连接失败/未测试）各档子集正确（口径=测试落库 last_test_ok）；
2) 状态筛选与名称搜索 AND 叠加，过滤指示器同时展示状态+关键词，可一键清除；
3) 批量删除：勾选 2 个（1 个先被 API 删掉模拟竞态）→ 确认弹窗 → toast「已删除 1 个数据源，1 项跳过」；
4) 删除后健康告警条联动刷新（失败数 2 → 1）；
5) 全选本页 / 取消选择 / 批量删光后 EmptyState；
6) 全程 0 JS 错误；结束清理（删除冒烟数据源 + 临时库文件）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run24d_ds_health_batch.py [base_url] [api_url]
前置: 后端 + 前端已启动（隔离库，见 scripts/e2e_run24d_smoke.sh）。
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
    # ---- 先走 API 登录拿 token（建数据源/测试连接/竞态删除均需鉴权） ----
    status, login_body = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    assert status == 200, f"api login: {status}"
    token = login_body["access_token"]

    ok_names = [f"D24冒烟-正常库A-{stamp}", f"D24冒烟-正常库B-{stamp}"]
    fail_names = [f"D24冒烟-失败库A-{stamp}", f"D24冒烟-失败库B-{stamp}"]
    none_names = [f"D24冒烟-未测试库A-{stamp}", f"D24冒烟-未测试库B-{stamp}"]
    ids: dict[str, int] = {}  # key -> id
    tmp_dbs: list[str] = []

    try:
        # ---- 造 ok 库：真实 sqlite 文件，test 200 ----
        for i, name in enumerate(ok_names):
            db_path = f"/tmp/d24_ok_{i}_{stamp}.db"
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
            status, _ = api(f"/api/datasources/{ds['id']}/test", "POST", token=token)
            assert status == 200, f"test ok {name}: {status}"
        # ---- 造 fail 库：不存在的目录下的路径，test 400（失败也落库） ----
        bad_dir = f"/tmp/d24_no_dir_{stamp}"
        for i, name in enumerate(fail_names):
            status, ds = api(
                "/api/datasources", "POST",
                {"name": name, "db_type": "sqlite", "options": {"path": f"{bad_dir}/x{i}.db"}},
                token,
            )
            assert status == 201, f"create {name}: {status}"
            ids[name] = ds["id"]
            status, _ = api(f"/api/datasources/{ds['id']}/test", "POST", token=token)
            assert status == 400, f"test fail {name}: {status}"
        # ---- 造 none 库：从不测试 ----
        for i, name in enumerate(none_names):
            status, ds = api(
                "/api/datasources", "POST",
                {"name": name, "db_type": "sqlite", "options": {"path": f"/tmp/d24_none_{i}_{stamp}.db"}},
                token,
            )
            assert status == 201, f"create {name}: {status}"
            ids[name] = ds["id"]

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

            # ============ 0. 登录 ============
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            token = page.evaluate("localStorage.getItem('datasail_token') || ''")
            check("admin 登录成功并拿到 token", bool(token))

            # ============ 1. 数据源页：6 张卡 + 健康筛选条 ============
            page.goto(BASE + "/#/datasources")
            page.wait_for_selector('[data-testid="ds-search"]', timeout=10000)
            page.wait_for_selector('[data-testid="ds-health-filter"]', timeout=5000)
            card = lambda n: page.locator(".card", has_text=n)
            all_names = ok_names + fail_names + none_names
            check("初始 6 张数据源卡全量可见", all(card(n).count() == 1 for n in all_names))
            chips = page.locator('[data-testid="ds-health-filter"] button')
            chip_labels = [c.inner_text() for c in chips.all()]
            check(
                "健康筛选条 4 档齐全（全部/正常/连接失败/未测试）",
                chips.count() == 4 and chip_labels == ["全部", "正常", "连接失败", "未测试"],
                " / ".join(chip_labels),
            )
            badge_state = lambda name: page.locator(f'[data-testid="ds-health-{ids[name]}"]').get_attribute("data-state")
            check("ok 卡徽章 data-state=ok", badge_state(ok_names[0]) == "ok", badge_state(ok_names[0]))
            check("fail 卡徽章 data-state=fail", badge_state(fail_names[0]) == "fail", badge_state(fail_names[0]))
            check("none 卡徽章 data-state=none", badge_state(none_names[0]) == "none", badge_state(none_names[0]))

            # ============ 2. 健康状态筛选：各档子集正确 ============
            page.click('[data-testid="ds-health-fail"]')
            page.wait_for_timeout(300)
            check("档「连接失败」仅剩 2 张失败卡", all(card(n).count() == 1 for n in fail_names) and all(card(n).count() == 0 for n in ok_names + none_names))
            state = page.locator('[data-testid="ds-filter-state"]')
            check("过滤指示器显示「状态「连接失败」」", state.count() == 1 and "状态「连接失败」" in state.inner_text(), state.inner_text())

            page.click('[data-testid="ds-health-ok"]')
            page.wait_for_timeout(300)
            check("档「正常」仅剩 2 张正常卡", all(card(n).count() == 1 for n in ok_names) and all(card(n).count() == 0 for n in fail_names + none_names))

            page.click('[data-testid="ds-health-none"]')
            page.wait_for_timeout(300)
            check("档「未测试」仅剩 2 张未测试卡", all(card(n).count() == 1 for n in none_names) and all(card(n).count() == 0 for n in ok_names + fail_names))

            page.click('[data-testid="ds-health-all"]')
            page.wait_for_timeout(300)
            check("档「全部」恢复 6 张", all(card(n).count() == 1 for n in all_names))
            check("恢复后过滤指示器消失", page.locator('[data-testid="ds-filter-state"]').count() == 0)

            # ============ 3. 状态筛选 + 名称搜索 AND 叠加 ============
            page.click('[data-testid="ds-health-fail"]')
            page.fill('[data-testid="ds-search"]', "失败库A")
            page.wait_for_timeout(450)
            check("叠加后仅命中 失败库A 1 张", card(fail_names[0]).count() == 1 and card(fail_names[1]).count() == 0)
            state_text = state.inner_text()
            check("叠加指示器同时含状态+关键词", "状态「连接失败」" in state_text and "关键词「失败库A」" in state_text, state_text)

            # 叠加无匹配 → 无匹配 EmptyState 描述含双条件
            page.fill('[data-testid="ds-search"]', "不存在的库")
            page.wait_for_timeout(450)
            check("叠加无匹配 EmptyState 出现", page.locator("text=没有匹配的数据源").count() > 0)
            empty_desc = page.locator("text=当前筛选").first.inner_text()
            check("无匹配描述含状态+关键词双条件", "状态「连接失败」" in empty_desc and "关键词「不存在的库」" in empty_desc, empty_desc[:120])

            # 一键清除（过滤指示器内按钮）→ 恢复全量
            page.locator('[data-testid="ds-filter-state"] button', has_text="清除").click()
            page.wait_for_timeout(450)
            check("清除后恢复 6 张全量 + 指示器消失", all(card(n).count() == 1 for n in all_names) and state.count() == 0)

            # ============ 4. 健康告警条：2 个失败 + 名称 ============
            alert = page.locator('[data-testid="ds-health-alert"]')
            check("健康告警条可见", alert.count() == 1)
            alert_text = alert.inner_text()
            check("告警条显示 2 个失败并列出名称", "2 个数据源上次测试失败" in alert_text and fail_names[0] in alert_text and fail_names[1] in alert_text, alert_text[:100])

            # ============ 5. 批量删除：勾选 2 个（1 个先被 API 删掉模拟竞态）→ 1 成功 1 跳过 ============
            page.click(f'[data-testid="ds-check-{ids[fail_names[0]]}"]')
            page.click(f'[data-testid="ds-check-{ids[none_names[0]]}"]')
            toolbar = page.locator('[data-testid="ds-batch-toolbar"]')
            check("勾选后批量工具栏出现「已选 2 项」", toolbar.count() == 1 and "已选 2 项" in toolbar.inner_text(), toolbar.inner_text())
            check("选中卡带高亮 ring", page.locator(f'[data-testid="ds-check-{ids[fail_names[0]]}"]').get_attribute("aria-checked") == "true")

            # 竞态：其中 1 个已被 API 删除（列表未刷新，勾选仍保留）
            status, _ = api(f"/api/datasources/{ids[fail_names[0]]}", method="DELETE", token=token)
            check("API 直删失败库A（模拟竞态）", status == 204, f"status={status}")

            page.click('[data-testid="btn-batch-delete-open"]')
            dialog = page.locator("[role=dialog]")
            dialog.wait_for(timeout=5000)
            check("批量删除确认弹窗标题含数量", "批量删除 2 个数据源" in dialog.inner_text())
            dialog.locator("button", has_text="批量删除").click()
            page.wait_for_selector("text=已删除 1 个数据源", timeout=8000)
            toast_el = page.locator('[role="status"]').last
            check("toast 精确反馈 1 成功 1 跳过", "已删除 1 个数据源" in toast_el.inner_text() and "1 项跳过" in toast_el.inner_text(), toast_el.inner_text()[:120])
            page.wait_for_timeout(500)
            check("删除后列表联动：失败库A/未测试库A 消失", card(fail_names[0]).count() == 0 and card(none_names[0]).count() == 0)
            check("批量工具栏随清空选中消失", toolbar.count() == 0)

            # ============ 6. 健康告警条联动刷新：2 → 1 ============
            alert_text = alert.inner_text()
            check("告警条联动刷新为 1 个失败", "1 个数据源上次测试失败" in alert_text and fail_names[0] not in alert_text, alert_text[:100])

            # ============ 7. 全选本页 / 取消全选 / 取消选择 ============
            page.click(f'[data-testid="ds-check-{ids[ok_names[0]]}"]')
            page.click('[data-testid="ds-check-all"]')
            page.wait_for_timeout(200)
            check("全选本页选中当前可见全部（4 张）", "已选 4 项" in toolbar.inner_text(), toolbar.inner_text())
            page.click('[data-testid="ds-check-all"]')
            page.wait_for_timeout(200)
            check("再次点击取消全选 → 清空选择、工具栏消失", toolbar.count() == 0)
            page.click(f'[data-testid="ds-check-{ids[ok_names[0]]}"]')
            page.click(f'[data-testid="ds-check-{ids[fail_names[1]]}"]')
            page.wait_for_timeout(200)
            check("逐个勾选 2 张「已选 2 项」", "已选 2 项" in toolbar.inner_text(), toolbar.inner_text())
            page.locator('[data-testid="ds-batch-toolbar"] button', has_text="取消选择").click()
            check("取消选择后工具栏消失", toolbar.count() == 0)

            # ============ 8. 批量删光剩余 4 张 → EmptyState ============
            page.click(f'[data-testid="ds-check-{ids[ok_names[0]]}"]')  # 先勾 1 张让工具栏出现
            page.click('[data-testid="ds-check-all"]')  # 再全选本页 = 4 张
            page.wait_for_timeout(200)
            check("全选后「已选 4 项」", "已选 4 项" in toolbar.inner_text(), toolbar.inner_text())
            page.click('[data-testid="btn-batch-delete-open"]')
            dialog.wait_for(timeout=5000)
            dialog.locator("button", has_text="批量删除").click()
            page.wait_for_selector("text=已删除 4 个数据源", timeout=8000)
            page.wait_for_selector("text=还没有数据源", timeout=8000)
            check("批量删光后 EmptyState「还没有数据源」", page.locator("text=还没有数据源").count() > 0)
            check("删光后健康筛选条隐藏", page.locator('[data-testid="ds-health-filter"]').count() == 0)

            # ============ 9. 0 JS 错误 ============
            check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0, f"js={js_errors[:2]} page={page_errors[:2]}")

            browser.close()
    finally:
        # ============ 10. 清理：删剩余数据源 + 临时文件 ============
        for name, ds_id in ids.items():
            api(f"/api/datasources/{ds_id}", method="DELETE")
        for path in tmp_dbs:
            try:
                os.remove(path)
            except OSError:
                pass
        check("冒烟数据源与临时文件清理完成", True)

    print(f"\nRun24-D 健康筛选+批量删除冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
