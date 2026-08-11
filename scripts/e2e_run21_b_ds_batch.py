#!/usr/bin/env python3
"""Run 21 E2E 冒烟：B 数据源批量测试（一键「全部测试」+ 逐行状态流转 + 汇总 toast）

覆盖：造 2 个有效 SQLite 数据源 + 1 个无效（不存在的文件路径）→ 数据源页三条「未测试」（灰）
→ 点「全部测试」（route 注入 250ms 延迟制造可见窗口）→ 按钮禁用防连点 + 首行「测试中…」（蓝脉冲）
→ 测试请求严格串行（无并发）→ 2 绿 1 红 + toast「2 个成功 / 1 个失败」并列出失败数据源名
→ 按钮恢复可用。全程 0 JS 错误。
用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run21_b_ds_batch.py [base_url] [api_url]
"""
import os
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright

from e2e_common import API, BASE, check, api, summary

api_ = api  # e2e_common.api 返回 (status, json)；本脚本统一取 (status, json) 并自行断言


def main():
    token = api_("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})[1]["access_token"]

    # ---- 造数据：2 个有效 SQLite（真实空文件）+ 1 个无效 ----
    # 注意：sqlite3 连接会自动创建缺失的文件，所以「不存在」的路径反而测试成功；
    # 无效用例必须用「父目录不存在」的路径（打开必然失败）。
    tmp_dir = tempfile.mkdtemp(prefix="datasail_e2e21b_")
    ok1_path = os.path.join(tmp_dir, "ok1.db")
    ok2_path = os.path.join(tmp_dir, "ok2.db")
    bad_path = os.path.join(tmp_dir, "no_such_subdir", "bad.db")  # 父目录不存在 → 必然失败
    open(ok1_path, "w").close()
    open(ok2_path, "w").close()
    ok3_path: str | None = None  # 单行测试用例的文件（在用例阶段创建）

    # 预检（用一次性数据源，验证「无效连接 → 400」契约；不污染正式用例的健康状态）
    probe = api_("/api/datasources", "POST", {"name": "B21 预检坏库", "db_type": "sqlite", "options": {"path": bad_path}}, token=token)[1]
    st, body = api_(f"/api/datasources/{probe['id']}/test", "POST", token=token)
    check("无效数据源测试接口返回 400（既有契约）", st == 400, f"status={st} body={body}")
    api_(f"/api/datasources/{probe['id']}", "DELETE", token=token)

    ds_ok1 = api_("/api/datasources", "POST", {"name": "B21 有效库A", "db_type": "sqlite", "options": {"path": ok1_path}}, token=token)[1]
    ds_ok2 = api_("/api/datasources", "POST", {"name": "B21 有效库B", "db_type": "sqlite", "options": {"path": ok2_path}}, token=token)[1]
    ds_bad = api_("/api/datasources", "POST", {"name": "B21 坏库", "db_type": "sqlite", "options": {"path": bad_path}}, token=token)[1]
    ids = [ds_ok1["id"], ds_ok2["id"], ds_bad["id"]]
    created_ids = list(ids)

    test_order: list[int] = []   # 请求到达顺序（应等于 id 顺序 = 串行）
    peak_in_flight = 0           # 任意时刻并发在途峰值（串行时应恒为 1）
    cur_in_flight = 0

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            def on_test(route):
                """拦截测试请求：记录顺序 + 延时 250ms 制造「测试中」可见窗口；顺带检测并发。"""
                nonlocal peak_in_flight, cur_in_flight
                cur_in_flight += 1
                peak_in_flight = max(peak_in_flight, cur_in_flight)
                # URL 形如 …/api/datasources/{id}/test → id 是倒数第二段
                test_order.append(int(route.request.url.rstrip("/").split("/")[-2]))
                page.wait_for_timeout(250)
                route.continue_()
                cur_in_flight -= 1

            page.route("**/api/datasources/*/test", on_test)

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/datasources")
            page.wait_for_url("**/#/datasources", timeout=10000)
            for i in ids:
                page.wait_for_selector(f'[data-testid="ds-health-{i}"]', timeout=10000)
            page.wait_for_timeout(300)

            def health_state(i: int) -> str:
                return page.get_attribute(f'[data-testid="ds-health-{i}"]', "data-state")

            # ============ 1. 初始：三条全部「未测试」（灰） ============
            check("初始 3 条数据源均为未测试（灰）", all(health_state(i) == "none" for i in ids),
                  str([health_state(i) for i in ids]))

            # ============ 2. 点「全部测试」→ 进行中：按钮禁用防连点 + 行状态流转 ============
            btn = page.get_by_test_id("ds-test-all")
            check("全部测试按钮初始可用", btn.is_enabled())
            btn.click()
            page.wait_for_timeout(100)
            check("测试进行中按钮禁用防连点", btn.is_disabled())
            check("测试进行中按钮文案为「测试中…」", btn.inner_text().strip() == "测试中…", btn.inner_text().strip())
            check("首行流转为测试中（蓝脉冲）", health_state(ds_ok1["id"]) == "testing", health_state(ds_ok1["id"]))

            # 等批量结束：汇总 toast 出现
            page.wait_for_selector('[role="status"] >> text=2 个成功 / 1 个失败', timeout=15000)

            # ============ 3. 结束后：2 绿 1 红 + toast 汇总文案 + 按钮恢复 ============
            check("有效库A 转绿", health_state(ds_ok1["id"]) == "ok", health_state(ds_ok1["id"]))
            check("有效库B 转绿", health_state(ds_ok2["id"]) == "ok", health_state(ds_ok2["id"]))
            check("坏库转红", health_state(ds_bad["id"]) == "fail", health_state(ds_bad["id"]))
            check("toast 汇总含失败数据源名「B21 坏库」",
                  page.locator('[role="status"] >> text=「B21 坏库」').count() > 0)
            page.wait_for_timeout(100)
            check("测试结束后按钮恢复可用", btn.is_enabled() and btn.inner_text().strip() == "全部测试",
                  f"enabled={btn.is_enabled()} text={btn.inner_text().strip()}")

            # ============ 4. 串行性：请求按列表顺序逐个发出，任意时刻至多 1 个在途 ============
            check("测试请求严格串行（无并发在途）", peak_in_flight <= 1, f"peak={peak_in_flight}")
            check("测试请求覆盖全部 3 个数据源且顺序与列表一致", test_order == ids, str(test_order))

            # ============ 5. 防连点后置验证：批量刚结束即可再次点击（按钮状态复位） ============
            # 先关掉第一批的汇总 toast，避免二次点击后误匹配仍在展示的旧 toast
            page.locator('[role="status"] button[aria-label="关闭提示"]').first.click()
            page.wait_for_selector('[role="status"]', state="detached", timeout=5000)
            btn.click()
            page.wait_for_selector('[role="status"] >> text=2 个成功 / 1 个失败', timeout=15000)
            page.wait_for_timeout(300)  # 等徽标状态渲染落定
            check("再次点击全部测试可正常执行（同样的汇总 toast）",
                  page.locator('[role="status"] >> text=2 个成功 / 1 个失败').count() > 0)
            check("二次批量后仍 2 绿 1 红",
                  all(health_state(i) == "ok" for i in ids[:2]) and health_state(ds_bad["id"]) == "fail",
                  str([health_state(i) for i in ids]))

            real_errors = [e for e in console_errors if "favicon" not in e.lower() and not e.startswith("Failed to load resource")]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))

            # ============ 6. 单行测试：与批量共用同一流转逻辑（灰 → 蓝脉冲 → 绿 + 单条 toast） ============
            # 用批量结束后新建的数据源验证：进页面时保持「未测试」，走行内「测试连接」按钮
            ok3_path = os.path.join(tmp_dir, "ok3.db")
            open(ok3_path, "w").close()
            ds_ok3 = api_("/api/datasources", "POST", {"name": "B21 单测库", "db_type": "sqlite", "options": {"path": ok3_path}}, token=token)[1]
            created_ids.append(ds_ok3["id"])
            page.reload()
            page.wait_for_selector(f'[data-testid="ds-health-{ds_ok3["id"]}"]', timeout=10000)
            page.wait_for_timeout(300)
            check("单测库初始未测试（灰）", health_state(ds_ok3["id"]) == "none")
            single_card = page.locator("div.card", has_text="B21 单测库")
            single_card.get_by_role("button", name="测试连接").click()
            page.wait_for_timeout(120)  # route 注入 250ms 延迟，此刻应在测试中
            check("单行测试进行中流转为测试中（蓝脉冲）", health_state(ds_ok3["id"]) == "testing",
                  health_state(ds_ok3["id"]))
            page.wait_for_selector(f'[role="status"] >> text=数据源 #{ds_ok3["id"]}', timeout=15000)
            page.wait_for_timeout(300)
            check("单行测试结束流转为绿 + 单条成功 toast",
                  health_state(ds_ok3["id"]) == "ok",
                  f'state={health_state(ds_ok3["id"])} toast={page.locator("[role=status]").first.inner_text()[:40]}')
            page.locator('[role="status"] button[aria-label="关闭提示"]').first.click()
            page.wait_for_selector('[role="status"]', state="detached", timeout=5000)
            check("单行测试后其余行不受影响（坏库仍红）", health_state(ds_bad["id"]) == "fail")

            real_errors = [e for e in console_errors if "favicon" not in e.lower() and not e.startswith("Failed to load resource")]
            check("单行测试全程无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            page.unroute_all(behavior="ignoreErrors")  # 忽略仍在途的 route 回调（页面即将关闭）
            browser.close()
    finally:
        for i in created_ids:
            try:
                api_(f"/api/datasources/{i}", "DELETE", token=token)
            except Exception:
                pass
        try:
            os.remove(ok1_path)
            os.remove(ok2_path)
            if ok3_path:
                os.remove(ok3_path)
            os.rmdir(tmp_dir)
        except OSError:
            pass

    sys.exit(summary("Run 21 B E2E"))


if __name__ == "__main__":
    main()
