#!/usr/bin/env python3
"""Run 19 N1 归档阻断自动触发 E2E 冒烟：建流程 → 发布 → Webhook/API Key/调度 → 归档 → 三通道全停

覆盖（对照验收清单）：
1) 流程卡片菜单「归档」→ toast 提示「已归档，定时任务/Webhook/API Key 触发将停止」可见；
2) 归档后卡片徽标变「已归档」；服务端 /api/schedules 该流程调度 enabled 全部为 false；
3) 归档后 Webhook 公开端点 POST → 403 detail「流程已归档，无法触发运行」；
4) 归档后 API Key 调开放端口 → 403 同 detail；
5) 归档后开放端口登录态 GET 同样 403；不产生新运行记录；
6) 手动通道保留：归档流程 debug-run 仍 200（UI 编辑/试运行不受影响）；
7) 全程 0 JS 错误；结束清理测试流程。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run19_n1_archived.py [base_url] [api_url]
前置: 后端 :8012 + vite :5197 已运行（VITE_PROXY_TARGET=http://127.0.0.1:8012）
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5197"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "n1-archived")
PREFIX = "n1-archived"
ARCHIVED_DETAIL = "流程已归档，无法触发运行"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None, timeout: int = 60):
    """返回 (status, json)；4xx/5xx 由 HTTPError 路径返回状态码与错误体。

    timeout 默认 60s：并发 worker 高负载下后端响应可能超过 20s。
    """
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw) if raw else {}
        except Exception:  # noqa: BLE001
            return e.code, {}
    except Exception as exc:  # noqa: BLE001
        # 超时/连接中断：返回 599 占位，调用方按失败处理
        return 599, {"detail": str(exc)[:120]}


def _flow_dsl() -> dict:
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def cleanup(token: str):
    for f in api("/api/flows?archived=true", token=token)[1]:
        if f["name"].startswith(PREFIX):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    for f in api("/api/flows", token=token)[1]:
        if f["name"].startswith(PREFIX):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)


def main():
    st, body = 0, {}
    for _ in range(3):  # 高负载下首请求可能超时，重试
        st, body = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        if st == 200:
            break
        time.sleep(3)
    assert st == 200, body
    token = body["access_token"]
    cleanup(token)
    os.makedirs(SHOTS, exist_ok=True)

    # ---------- API 侧准备：建流程 → 发布 → Webhook / API Key / 调度 ----------
    st, flow = api("/api/flows", "POST", {"name": f"{PREFIX} 流程", "dsl": _flow_dsl()}, token=token)
    assert st == 201, flow
    fid = flow["id"]
    st, _ = api(f"/api/flows/{fid}/publish", "POST", token=token)
    assert st == 200
    st, wh = api(f"/api/flows/{fid}/webhook", "POST", token=token)
    assert st == 200, wh
    webhook_path = wh["url"]  # 相对路径（api() 内部会拼 API 前缀）
    st, key = api("/api/apikeys", "POST", {"name": f"{PREFIX} Key", "flow_id": fid}, token=token)
    assert st == 201, key
    raw_key = key["key"]
    st, sched = api(
        "/api/schedules",
        "POST",
        {"name": f"{PREFIX} 调度", "flow_id": fid, "version": "v1", "cron": "0 9 * * *", "params": {}, "enabled": True},
        token=token,
    )
    assert st == 201, sched
    sid = sched["id"]

    # 归档前三通道均可用
    st, body = api(webhook_path, "POST", {})
    check("归档前 Webhook 触发 200", st == 200, str(st))
    st, body = api(f"/api/open/{fid}/v1", "POST", {}, token=raw_key)
    check("归档前 API Key 触发 200", st == 200, str(st))

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            # 并发 worker 高负载下 vite 冷模块转换很慢：整体放宽到 120s
            page.set_default_timeout(120000)
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login", timeout=180000)
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=90000)
            page.goto(BASE + "/#/flows", timeout=180000)
            page.wait_for_url("**/#/flows", timeout=90000)
            page.wait_for_selector("text=新建流程", timeout=60000)
            page.wait_for_selector("[data-testid=skeleton]", state="detached", timeout=60000)

            # ---------- 1) 菜单归档 → toast 提示「定时任务/Webhook/API Key 触发将停止」 ----------
            card = page.locator("div[role=link]", has_text=f"{PREFIX} 流程").first
            check("流程卡片可见", card.count() == 1)
            card.locator('button[aria-label="更多操作"]').click()
            # 注意：页面筛选区也有「归档」标签按钮，必须限定在卡片内点击菜单项
            card.locator("button", has_text="归档").click()
            toast = page.locator("[role=status]", has_text="定时任务/Webhook/API Key 触发将停止")
            toast.wait_for(timeout=15000)
            check("归档 toast 提示自动触发将停止", toast.count() >= 1, toast.first.inner_text()[:60])
            page.screenshot(path=f"{SHOTS}/1_archive_toast.png")
            page.wait_for_timeout(800)  # 等列表刷新

            # ---------- 2) 卡片徽标「已归档」+ 服务端调度全部停用 ----------
            # 归档后默认列表不再展示该流程，先切到「归档」筛选（菜单已关闭，
            # 此时页面上含「归档」文本的 button 只有筛选区标签）
            page.locator("button", has_text="归档").click()
            badge = page.locator("div[role=link]", has_text=f"{PREFIX} 流程").first
            badge.wait_for(timeout=15000)
            check("卡片徽标已归档", badge.count() == 1 and badge.locator("text=已归档").count() >= 1, f"count={badge.count()}")
            st, schedules = api("/api/schedules", token=token)
            mine = [s for s in schedules if s["id"] == sid]
            check("调度 enabled 已置 false", st == 200 and mine and mine[0]["enabled"] is False, str(mine))

            # ---------- 3) 归档后 Webhook 触发 403 ----------
            st, body = api(webhook_path, "POST", {})
            check("归档后 Webhook 触发 403", st == 403, str(st))
            check("Webhook 403 detail 明确", body.get("detail") == ARCHIVED_DETAIL, str(body.get("detail")))

            # ---------- 4) 归档后 API Key 触发 403 ----------
            st, body = api(f"/api/open/{fid}/v1", "POST", {}, token=raw_key)
            check("归档后 API Key 触发 403", st == 403, str(st))
            check("API Key 403 detail 明确", body.get("detail") == ARCHIVED_DETAIL, str(body.get("detail")))

            # 登录态 GET 同样 403
            st, body = api(f"/api/open/{fid}/v1", "GET", token=token)
            check("归档后登录态 GET 触发 403", st == 403, str(st))

            # ---------- 5) 不产生新运行记录（open/webhook 各只有归档前 1 条） ----------
            st, runs = api("/api/runs?source=open", token=token)
            check("open 运行记录仅 1 条（归档后不再执行）", st == 200 and runs.get("total") == 1, str(runs.get("total")))
            st, runs = api("/api/runs?source=webhook", token=token)
            check("webhook 运行记录仅 1 条", st == 200 and runs.get("total") == 1, str(runs.get("total")))

            # ---------- 6) 手动通道保留：归档流程 debug-run 仍 200 ----------
            st, body = api(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token=token)
            check("归档流程 debug-run 仍 200", st == 200, str(st))
            check("debug-run 输出正常", body.get("output", {}).get("count") == 1, str(body.get("output")))

            # ---------- 7) 0 JS 错误 ----------
            check("0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
            check("0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        cleanup(token)

    print(f"\nN1 归档阻断冒烟: {len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
