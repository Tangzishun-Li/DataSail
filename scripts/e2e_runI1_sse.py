"""I1 SSE 实时通道冒烟：登录 → 验证 /api/events 长连接 → 试运行触发 run 事件 →
监控页免轮询即时刷新 → 开放端口失败触发通知 → 顶栏红点即时出现 → 0 JS 错误

覆盖（验收标准）：
1) 页面建立 EventSource 长连接（/api/events 200 + text/event-stream）；
2) 试运行完成后监控页「最近运行」立即出现新记录（<8s，远小于原 30s 轮询）；
3) 开放端口调用失败 → 站内通知（notify_run_failed）→ 红点即时出现（<8s）；
4) 全程 0 JS 错误（含 EventSource 连接失败这类网络错误）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runI1_sse.py [base_url] [api_url] [meta_db]
前置: 后端(8000，DATASAIL_DATABASE_URL 指向 meta_db) + 前端(5173) 已启动。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

from e2e_common import BASE, API, check, summary

STAMP = str(int(time.time()))[-6:]
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/ds_i1_smoke/meta.db"


def api(path: str, method: str = "GET", body=None, token: str | None = None, headers=None):
    """请求后端 JSON API，返回 (status, json)。非 JSON 响应体兜底为 {"raw": ...}。"""
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    data = json.dumps(body).encode() if body is not None else None

    def _load(raw: bytes):
        try:
            return json.loads(raw or b"null")
        except json.JSONDecodeError:
            return {"raw": (raw or b"").decode("utf-8", "replace")[:500]}

    try:
        with urllib.request.urlopen(req, data, timeout=10) as r:
            return r.status, _load(r.read())
    except urllib.error.HTTPError as e:
        return e.code, _load(e.read())


def main():
    global good_id, bad_id, key_id  # _setup_and_run 写回的模块级资源 id，供 finally 清理
    # ---------- API 准备：登录 + 好流程（mock 可跑通）+ 坏流程（执行必失败） ----------
    code, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    assert code == 200, f"登录失败 {code} {login}"
    token = login["access_token"]

    good_name = f"I1 SSE 冒烟流程 {STAMP}"
    good_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
             "config": {"mock_rows": 5, "sql": "SELECT 1 AS x", "params": {}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    bad_name = f"I1 SSE 坏流程 {STAMP}"
    bad_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": 999999, "sql": "SELECT 1 AS x", "params": {}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }
    good_id = bad_id = key_id = None
    try:
        _setup_and_run(token, good_name, good_dsl, bad_name, bad_dsl)
    finally:
        # ---------- 清理（含 setup 阶段失败：断言崩溃也要回收资源） ----------
        if good_id:
            api(f"/api/flows/{good_id}", "DELETE", token=token)
        if bad_id:
            api(f"/api/flows/{bad_id}", "DELETE", token=token)
        if key_id:
            api(f"/api/apikeys/{key_id}", "DELETE", token=token)
        # 运行记录级联删除不可靠：直接按流程清掉本次冒烟产生的运行，避免污染共享 smoke DB
        import sqlite3

        conn = sqlite3.connect(META_DB)
        if good_id:
            conn.execute("DELETE FROM flow_runs WHERE flow_id = ?", (good_id,))
        if bad_id:
            conn.execute("DELETE FROM flow_runs WHERE flow_id = ?", (bad_id,))
        conn.execute("DELETE FROM notifications")
        conn.commit()
        conn.close()

    sys.exit(summary("Run I1 SSE E2E"))


def _setup_and_run(token: str, good_name: str, good_dsl: dict, bad_name: str, bad_dsl: dict) -> None:
    """创建流程/Key 并跑浏览器冒烟（资源 id 写回模块级变量，供 finally 清理）。"""
    global good_id, bad_id, key_id

    code, gresp = api("/api/flows", "POST", {"name": good_name, "description": "I1 冒烟", "dsl": good_dsl}, token)
    good_id = gresp.get("id") if isinstance(gresp, dict) else None
    assert code in (200, 201) and good_id, f"创建好流程失败 {code} {gresp}"

    code, bresp = api("/api/flows", "POST", {"name": bad_name, "description": "I1 冒烟", "dsl": bad_dsl}, token)
    bad_id = bresp.get("id") if isinstance(bresp, dict) else None
    assert code in (200, 201) and bad_id, f"创建坏流程失败 {code} {bresp}"

    code, pub = api(f"/api/flows/{bad_id}/publish", "POST", {}, token)
    version = pub.get("version") if isinstance(pub, dict) else None
    assert code == 200 and version, f"发布坏流程失败 {code} {pub}"

    code, kresp = api("/api/apikeys", "POST",
                      {"name": f"I1冒烟Key-{STAMP}", "rate_limit_per_minute": 60}, token)
    api_key = kresp.get("key") if isinstance(kresp, dict) else None
    key_id = kresp.get("id") if isinstance(kresp, dict) else None
    assert code == 201 and api_key, f"创建 API Key 失败 {code} {kresp}"

    # 幂等：清空历史通知（SSE 红点断言要求从 0 起步，避免上次运行残留污染徽标计数）
    import sqlite3

    conn = sqlite3.connect(META_DB)
    conn.execute("DELETE FROM notifications")
    conn.commit()
    conn.close()

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page.on("pageerror", lambda e: js_errors.append(str(e)))
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)

        # 监听 SSE 长连接：eventsource 请求（response 事件对无限流不可靠，用 request 判定）
        sse_requests: list[str] = []
        page.on(
            "request",
            lambda r: sse_requests.append(r.url)
            if r.resource_type == "eventsource"
            else None,
        )

        # ---------- 登录 → 监控页 ----------
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button:has-text('登录')")
        page.wait_for_selector('[data-testid="notification-bell"]', timeout=10000)
        check("登录成功进入工作台", True)

        page.goto(BASE + "/#/monitor")
        # 空库时监控页是 D4 空态（无 recent-runs）；有数据时是卡片。两者任一出现即页面就绪
        try:
            page.wait_for_selector('[data-testid="recent-runs"]', timeout=6000)
        except Exception:
            page.wait_for_selector("text=还没有运行记录", timeout=6000)
        check("监控页加载完成（空态或卡片）", True)

        # ---------- SSE 长连接建立 ----------
        deadline = time.time() + 8
        while time.time() < deadline and len(sse_requests) < 1:
            page.wait_for_timeout(200)
        check("页面建立 /api/events SSE 长连接", len(sse_requests) >= 1, f"count={len(sse_requests)}")

        # ---------- 试运行 → run.completed → 监控页免轮询即时刷新 ----------
        code, dbg = api(f"/api/flows/{good_id}/debug-run", "POST", {"params": {}}, token)
        check("试运行成功（触发 run.completed 事件）", code == 200 and "output" in dbg, f"code={code}")

        # 8s 内出现新运行记录（原 30s 轮询不可能这么快 → 证明 SSE 驱动刷新）
        row = page.locator('[data-testid="recent-runs"] tr', has_text=good_name)
        try:
            row.first.wait_for(state="visible", timeout=8000)
            check("监控页收到 run 事件后免轮询即时刷新（<8s）", True)
        except Exception:
            check("监控页收到 run 事件后免轮询即时刷新（<8s）", False)

        # ---------- 开放端口调用失败 → 通知 → 红点即时出现 ----------
        code, _ = api(f"/api/open/{bad_id}/{version}", "POST", {"p": 1},
                      headers={"X-API-Key": api_key})
        check("开放端口调用失败（400 + 写通知）", code == 400, f"code={code}")

        badge = page.locator('[data-testid="notification-badge"]')
        try:
            badge.wait_for(state="visible", timeout=8000)
            check("通知红点即时出现（<8s，SSE 驱动）", badge.inner_text() == "1", badge.inner_text())
        except Exception:
            check("通知红点即时出现（<8s，SSE 驱动）", False)

        # 抽屉里能看到这条失败通知（列表随 SSE 刷新）
        page.click('[data-testid="notification-bell"]')
        page.wait_for_selector('[data-testid="notification-drawer"]', timeout=5000)
        try:
            page.wait_for_selector(f"text={bad_name[:16]}", timeout=5000)
            check("通知抽屉即时列出失败通知", True)
        except Exception:
            check("通知抽屉即时列出失败通知", False)

        check("全程 0 JS 错误", len(js_errors) == 0, " | ".join(js_errors[:3]))


if __name__ == "__main__":
    main()
