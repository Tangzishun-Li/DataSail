#!/usr/bin/env python3
"""Q1 告警推送冒烟：设置页「告警推送」区块管理员可见/普通用户不可见 + 管理端配置端点 + 本地 webhook 端到端

覆盖（验收标准）：
1) 管理员登录 → 设置页出现「告警推送」标签页，进入后三个通道输入框渲染；
2) 普通用户登录 → 设置页无「告警推送」标签（全局配置仅管理员）；
3) 管理端填写通用 Webhook URL 并保存 → 后端 GET /api/admin/alert-config 脱敏回显 configured=true；
4) 端到端：本地收件服务收到 POST 且 payload 为 {app,kind,title,body,detail,time} 结构
   （notify.push_external_alert 直推，与 create_notification 内部调用路径同一函数）；
5) 清空通道 → configured=false；全程 0 JS 错误；结束清理。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runQ1_alert_push.py [base_url] [api_url]
前置: 后端(8000) + 前端(5174) 已启动。
"""
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5174"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"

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


# ---------- 本地 webhook 收件服务 ----------
class _Handler(BaseHTTPRequestHandler):
    received: list[dict] = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length)
        try:
            self.received.append(json.loads(raw))
        except Exception:
            self.received.append({"raw": raw.decode(errors="replace")})
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"errcode":0}')

    def log_message(self, *args):
        pass


def main():
    stamp = str(int(time.time()))
    receiver = HTTPServer(("127.0.0.1", 18999), _Handler)
    thread = threading.Thread(target=receiver.serve_forever, daemon=True)
    thread.start()
    hook_url = "http://127.0.0.1:18999/hook"
    time.sleep(0.2)

    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    check("预置：admin 登录拿 token", bool(token))
    headers = {"Authorization": f"Bearer {token}"}

    # ============ 0. 后端：管理端配置端点 ============
    status, cfg = api("/api/admin/alert-config", token=token)
    check("GET /api/admin/alert-config 200", status == 200, str(status))
    check("初始全未配置", all(not v["configured"] for v in cfg.values()))

    # 普通用户 403
    _, u = api("/api/users", "POST", {"username": f"q1bob{stamp}", "password": "bob12345"}, token=token)
    assert u.get("id"), u
    _, b_login = api("/api/auth/login", "POST", {"username": f"q1bob{stamp}", "password": "bob12345"})
    b_token = b_login.get("access_token", "")
    status, _ = api("/api/admin/alert-config", token=b_token)
    check("普通用户 GET 403", status == 403, str(status))

    # 保存通用 URL（指向本地收件服务）→ 脱敏回显
    status, cfg = api(
        "/api/admin/alert-config", "PATCH",
        {"alert_webhook_url": hook_url, "alert_wecom_webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=smoketoken"},
        token=token,
    )
    check("PATCH 保存两通道 200", status == 200, str(status))
    check("通用通道 configured", cfg["alert_webhook_url"]["configured"] is True)
    masked = cfg["alert_wecom_webhook_url"]["masked"]
    check("企微 URL 脱敏（token 不落地）", "smoketoken" not in masked and masked.startswith("https://qyapi.weixin.qq.com"), masked)

    # ============ 1. 端到端：notify.push_external_alert 直推本地收件服务 ============
    import subprocess
    import tempfile

    probe_lines = [
        "import os, sys",
        "sys.path.insert(0, os.getcwd())",
        "os.environ.pop('DATASAIL_DATABASE_URL', None)",
        "db_path = '/tmp/q1_smoke_meta.db'",
        "if os.path.exists(db_path): os.remove(db_path)",
        "from app import notify, db as dbm",
        "dbm.configure('sqlite:///' + db_path)",
        "dbm.init_db()",
        "from app.models import AppSetting",
        "s = dbm.SessionLocal()",
        "s.add(AppSetting(key='alert_webhook_url', value='" + hook_url + "'))",
        "s.commit()",
        "s.close()",
        "n = notify.push_external_alert(",
        "    'schedule_failed', '定时任务「每日对账」执行失败',",
        "    '对账流程（0 9 * * *）：数据库连接超时',",
        "    {'user_id': 1, 'flow_id': 2, 'schedule_id': 3}, db=dbm.SessionLocal())",
        "print('SENT', n)",
    ]
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as probe:
        probe.write("\n".join(probe_lines) + "\n")
        probe_path = probe.name
    r = subprocess.run(
        ["/Users/litz/codespace/DataSail/.venv/bin/python3", probe_path],
        capture_output=True, text=True, cwd="backend", env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
        timeout=60,
    )
    check("push_external_alert 直推成功(SENT=1)", "SENT 1" in r.stdout, (r.stdout + r.stderr).strip()[-120:])
    time.sleep(0.3)
    check("本地收件服务收到 1 条", len(_Handler.received) == 1, str(len(_Handler.received)))
    if _Handler.received:
        p = _Handler.received[0]
        check(
            "payload 结构 {app,kind,title,body,detail,time}",
            p.get("app") == "DataSail" and p.get("kind") == "schedule_failed"
            and "每日对账" in p.get("title", "") and "数据库连接超时" in p.get("body", "")
            and p.get("detail", {}).get("schedule_id") == 3 and p.get("time"),
            str(sorted(p.keys())),
        )

    # ============ 2. 前端：设置页区块可见性 ============
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        js_errors: list[str] = []
        page.on("pageerror", lambda e: js_errors.append(str(e)))

        # 管理员：设置页应有「告警推送」标签
        page.goto(f"{BASE}/login")
        page.fill('input[autocomplete="username"]', "admin")
        page.fill('input[autocomplete="current-password"]', "admin123")
        page.click('button[type="submit"], button:has-text("登录")')
        # 等登录完成（导航栏出现 = 已认证），再进设置页
        page.wait_for_selector("text=退出登录", timeout=15000)
        page.goto(f"{BASE}/#/settings")
        page.wait_for_selector("text=设置", timeout=10000)
        time.sleep(0.5)
        tab_visible = page.locator("text=告警推送").first.is_visible()
        check("设置页管理员可见「告警推送」标签", tab_visible)
        if tab_visible:
            page.click("text=告警推送")
            page.wait_for_selector("text=外部告警通道", timeout=10000)
            check("告警推送区块渲染（外部告警通道标题）", page.locator("text=外部告警通道").is_visible())
            check("区块含通用 Webhook 输入", page.locator("input").count() >= 3)

        # 普通用户：不应看到该标签（新开 browser context，隔离 admin 会话）
        browser.close()
        browser2 = pw.chromium.launch()
        page2 = browser2.new_page()
        page2.on("pageerror", lambda e: js_errors.append(str(e)))
        page2.goto(f"{BASE}/login")
        page2.fill('input[autocomplete="username"]', f"q1bob{stamp}")
        page2.fill('input[autocomplete="current-password"]', "bob12345")
        page2.click('button[type="submit"], button:has-text("登录")')
        page2.wait_for_selector("text=退出登录", timeout=15000)
        page2.goto(f"{BASE}/#/settings")
        page2.wait_for_selector("text=设置", timeout=10000)
        time.sleep(0.5)
        check("普通用户设置页无「告警推送」标签", page2.locator("text=告警推送").count() == 0)
        browser2.close()
        check("全程 0 JS 错误", not js_errors, "; ".join(js_errors[:3]))

    # ============ 3. 清理 ============
    _, cfg = api("/api/admin/alert-config", "PATCH", {"alert_webhook_url": "", "alert_wecom_webhook_url": ""}, token=token)
    check("清空通道后 configured=false", all(not v["configured"] for v in cfg.values()))
    receiver.shutdown()
    receiver.server_close()

    print(f"\nQ1 告警推送冒烟: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("FAILED:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
