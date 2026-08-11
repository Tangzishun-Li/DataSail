#!/usr/bin/env python3
"""Run26-B E2E 冒烟：Webhook 投递日志分页「加载更早」（后端 offset/limit + 前端按钮）。

验收覆盖（对照任务卡）：
1) API 级：25 条投递下 GET /webhook/deliveries 默认返回 20 条 + total=25；
   offset=20 拿剩余 5 条；items/total/offset/limit 结构完整；
2) UI：打开 WebhookDialog → 标题「投递记录（共 25 条）」、列表 20 条、底部「加载更早」按钮可见；
3) 点「加载更早」→ 追加 5 条（共 25 条，最早 5 条 failed 红徽标可见）、按钮消失、出现「已加载全部」；
4) 加载中按钮禁用（点击后 disabled + 「加载中…」）；
5) 点「刷新」→ 回到最新 20 条 + 「加载更早」按钮重新出现（分页重置语义）；
6) 全程 0 JS error；结束清理（删除冒烟流程，投递日志级联清理）。

造数方式：API 建流程/发布/生成 webhook 后，直写隔离库插入 25 条
webhook_deliveries（前 5 条 id 最小 = 最旧，failed 带 snippet；其余 success），
避免触发 1s/5s/30s 退避等待（7 次失败调用 ≈ 252s 不可接受）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \
  scripts/e2e_run26b_delivery_paging.py [base_url] [api_url] [meta_db]
前置: 本分支后端(5300) + 前端 preview(8050) 已启动（隔离库，见 run26b 驱动脚本）。
"""
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run26b.db"

TOTAL = 25  # 验收：25+ 条 → 首页 20 → 加载更早追加 5
PAGE = 20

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
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def seed_deliveries(webhook_id: int) -> None:
    """直写隔离库：25 条投递（id 1..25；最旧 5 条 failed 带 snippet，其余 success）。"""
    conn = sqlite3.connect(META_DB)
    try:
        cur = conn.cursor()
        for i in range(1, TOTAL + 1):
            failed_row = i <= 5  # 最旧 5 条失败（追加页可见红徽标）
            cur.execute(
                "INSERT INTO webhook_deliveries "
                "(webhook_id, status, attempts, latency_ms, response_status, response_snippet, created_at) "
                "VALUES (?, ?, 1, 12, ?, ?, datetime('now', ?))",
                (
                    webhook_id,
                    "failed" if failed_row else "success",
                    500 if failed_row else 200,
                    "模拟投递失败原因" if failed_row else "",
                    f"-{TOTAL - i} seconds",  # 时间递增：id 越大越新
                ),
            )
        conn.commit()
    finally:
        conn.close()


def main():
    stamp = str(int(time.time()))[-6:]
    flow_name = f"Run26B分页-{stamp}"
    flow_id = None
    token = ""

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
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

            # ============ 1. API 准备：流程 + 发布 + webhook ============
            dsl = {
                "nodes": [
                    {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
                    {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
            }
            st, r = api("/api/flows", "POST", {"name": flow_name, "dsl": dsl}, token)
            check("API 创建冒烟流程", st == 201 and r.get("id"), f"status={st}")
            flow_id = r["id"]
            st, _ = api(f"/api/flows/{flow_id}/publish", "POST", {}, token)
            check("API 发布流程", st == 200, f"status={st}")
            st, r = api(f"/api/flows/{flow_id}/webhook", "POST", {}, token)
            check("API 生成 Webhook", st == 200 and r.get("url"), f"status={st}")

            # 拿 webhook_id（API 不暴露，直查隔离库）+ SQL 造 25 条投递
            conn = sqlite3.connect(META_DB)
            try:
                webhook_id = conn.execute(
                    "SELECT id FROM flow_webhooks WHERE flow_id=?", (flow_id,)
                ).fetchone()[0]
            finally:
                conn.close()
            check("隔离库找到 webhook_id", webhook_id > 0, f"id={webhook_id}")
            seed_deliveries(webhook_id)

            # ============ 2. API 级分页验证（与 pytest 同语义的冒烟快速检查） ============
            st, r = api(f"/api/flows/{flow_id}/webhook/deliveries", token=token)
            check("API 默认页：20 条 + total=25", st == 200 and len(r["items"]) == PAGE and r["total"] == TOTAL, f"n={len(r.get('items', []))} total={r.get('total')}")
            check("API 响应含 offset/limit 回显", r.get("offset") == 0 and r.get("limit") == 20)
            st, r2 = api(f"/api/flows/{flow_id}/webhook/deliveries?offset=20", token=token)
            check("API offset=20：剩余 5 条", st == 200 and len(r2["items"]) == TOTAL - PAGE, f"n={len(r2.get('items', []))}")
            ids1 = {d["id"] for d in r["items"]}
            ids2 = {d["id"] for d in r2["items"]}
            check("API 两页无重叠且第一页最新", ids1.isdisjoint(ids2) and min(ids1) > max(ids2))

            # ============ 3. UI：投递记录初始 20 条 + 加载更早 ============
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector("button:has-text('Webhook')", timeout=15000)
            page.click("button:has-text('Webhook')")
            page.wait_for_selector("text=Webhook 触发运行", timeout=10000)
            modal = page.locator(".ds-modal-in")

            page.wait_for_selector(".ds-modal-in [data-testid='delivery-load-more']", timeout=10000)
            check("标题带总数「投递记录（共 25 条）」", modal.locator("text=/投递记录（共 \\d+ 条）/").count() == 1)
            n0 = modal.locator("ul li").count()
            check("首次加载显示 20 条", n0 == PAGE, f"n={n0}")
            check("「加载更早」按钮可见", modal.locator("[data-testid='delivery-load-more']").count() == 1)
            check("未到底：无「已加载全部」", modal.locator("[data-testid='delivery-end']").count() == 0)
            check("首页无 failed 红徽标（最新 20 条全 success）", modal.locator(".badge-red").count() == 0)

            # ============ 4. 点「加载更早」→ 追加 5 条 → 到底 ============
            # 制造「加载中」窗口：CDP 网络延迟 800ms（route handler 里 sleep 会阻塞 sync driver，
            # 故用 Network.emulateNetworkConditions，只影响在途的 offset=20 请求）
            cdp = ctx.new_cdp_session(page)

            def slow_net():
                cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": 800, "downloadThroughput": -1, "uploadThroughput": -1})

            def fast_net():
                cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1})

            slow_net()
            modal.locator("[data-testid='delivery-load-more']").click()
            page.wait_for_timeout(250)
            btn = modal.locator("[data-testid='delivery-load-more']")
            check("加载中：按钮禁用", btn.count() > 0 and btn.is_disabled(), f"disabled={btn.is_disabled() if btn.count() else 'gone'}")
            check("加载中：按钮文案「加载中…」", btn.count() > 0 and btn.inner_text() == "加载中…", btn.inner_text() if btn.count() else "")
            fast_net()

            # 等追加完成：li 数量到 25（异步，轮询等待）
            page.wait_for_function(
                "() => document.querySelectorAll('.ds-modal-in ul li').length === 25",
                timeout=10000,
            )
            n1 = modal.locator("ul li").count()
            check("点「加载更早」后共 25 条", n1 == TOTAL, f"n={n1}")
            check("加载更早按钮消失", modal.locator("[data-testid='delivery-load-more']").count() == 0)
            check("出现「已加载全部」", modal.locator("[data-testid='delivery-end']").count() == 1)
            check("追加页含 5 条 failed（红徽标）", modal.locator(".badge-red").count() == 5, f"n={modal.locator('.badge-red').count()}")

            # ============ 5. 刷新 → 回到最新 20 条 + 加载更早回来 ============
            modal.locator("button:has-text('刷新')").click()
            page.wait_for_function(
                "() => document.querySelectorAll('.ds-modal-in ul li').length === 20",
                timeout=10000,
            )
            check("点刷新回到 20 条", modal.locator("ul li").count() == PAGE)
            check("刷新后「加载更早」重新出现", modal.locator("[data-testid='delivery-load-more']").count() == 1)
            check("刷新后红徽标清空（回到最新页）", modal.locator(".badge-red").count() == 0)

            # ============ 6. 0 JS error ============
            real = [e for e in js_errors + page_errors if "favicon" not in e.lower()]
            check("全程 0 JS error", len(real) == 0, "; ".join(real[:3]))

            # ============ 7. 清理 ============
            try:
                if flow_id:
                    api(f"/api/flows/{flow_id}", "DELETE", token=token)
                    api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
            except Exception:
                pass
            browser.close()

    except Exception as e:
        failed.append(f"异常中断: {e}")
        # 异常也要清理
        try:
            if flow_id:
                api(f"/api/flows/{flow_id}", "DELETE", token=token)
                api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
        except Exception:
            pass
        raise

    print(f"\nRun26-B 投递分页冒烟：{len(passed)} PASS / {len(failed)} FAIL")
    for f in failed:
        print("  FAIL:", f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
