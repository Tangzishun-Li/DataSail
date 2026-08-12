#!/usr/bin/env python3
"""Run35-F E2E 冒烟：调度级失败外部通知开关（per-schedule notify_on_failure）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口；被占用时退出码 2，绝不误杀其他进程），
外加一个本地 Webhook 接收器（临时端口）做「外部推送真的发出去了」的计数断言，
结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run35f_notify_on_failure.py

覆盖（验收标准逐条）：
1) API：默认 true —— 创建不带字段 → 响应 true；失败 → 本地 webhook 收到 1 次推送
   + 站内通知存在（默认行为照旧）；
2) API：false 短路 —— notify_on_failure=false 任务失败 → 站内通知有、webhook 零新增；
   同库默认 true 任务照常推送（其他任务不受影响）；
3) API：PATCH 开关 + 审计 —— notify_on_failure 可改，审计 changed 含该字段；
4) UI：SchedulesPage 列表「失败推送」列展示状态（推送/不推送徽标）；
   编辑弹窗切换开关 → 保存 → 重进页面断言状态持久化（不推送徽标 + API 确认）；
5) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库）。
"""
from __future__ import annotations

import http.server
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
# 端口可用环境变量覆盖（并行冒烟时避开其他 worker 占用的 5300/8050）
API_PORT = int(os.environ.get("E2E35F_API_PORT", "5300"))
WEB_PORT = int(os.environ.get("E2E35F_WEB_PORT", "8050"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run35F失败推送开关冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    path = urllib.parse.quote(path, safe="/:?&=%")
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


def _ports_free() -> bool:
    for port in PORTS:
        r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
        if r.stdout.strip():
            return False
    return True


def _kill_ports():
    for pgid in _our_pgids:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pgid, sig)
            except (ProcessLookupError, PermissionError):
                pass
    time.sleep(1)
    for port in PORTS:
        subprocess.run(f"lsof -ti tcp:{port} | xargs kill -9 2>/dev/null", shell=True)


_our_pgids: list[int] = []


def _wait_ready(timeout: int = 120) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=2) as r:
                b_ok = r.status == 200
            with urllib.request.urlopen(BASE + "/", timeout=2) as r:
                f_ok = r.status == 200
            if b_ok and f_ok:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


# ---------------- 本地 Webhook 接收器（外部推送计数断言） ----------------

class _HookHandler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8", "replace")
        with _hook_lock:
            _hook_calls.append({"path": self.path, "body": body})
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format, *args):  # noqa: A002  # 静默，避免刷屏
        pass


_hook_calls: list[dict] = []
_hook_lock = threading.Lock()
_hook_server: http.server.ThreadingHTTPServer | None = None


def _start_webhook() -> int:
    """在临时端口起接收器，返回端口号。"""
    global _hook_server
    _hook_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HookHandler)
    port = _hook_server.server_address[1]
    threading.Thread(target=_hook_server.serve_forever, daemon=True).start()
    return port


BLANK_DSL = {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []}
FAILING_DSL = {
    "nodes": [
        {"id": "n1", "type": "sql_source", "label": "查询",
         "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}}},
        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run35f_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d35f-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""

    try:
        # ---------- 0b. 自管服务：本地 webhook 接收器 + 全新隔离库 + 后端 + vite preview ----------
        hook_port = _start_webhook()
        check(f"本地 webhook 接收器就绪 :{hook_port}", _hook_server is not None)

        if db_path.exists():
            db_path.unlink()

        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            f"    port: {WEB_PORT},\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            f"      '/api': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            f"      '/share': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            "    },\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        # dist 缺失时先构建（worktree 前端通常无产物）
        if not (ROOT / "frontend" / "dist" / "index.html").exists():
            print("dist 缺失，先 vite build …")
            r = subprocess.run(
                ["node", "node_modules/vite/bin/vite.js", "build"],
                cwd=ROOT / "frontend",
                capture_output=True,
                text=True,
            )
            assert r.returncode == 0, r.stderr[-2000:]

        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
        env["DATASAIL_JWT_SECRET"] = f"run35f-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = f"http://127.0.0.1:{API_PORT}"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            cwd=ROOT / "backend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(backend_proc.pid)
        frontend_proc = subprocess.Popen(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            cwd=ROOT / "frontend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(frontend_proc.pid)
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配 ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        if login.get("must_change_password"):
            api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            token = login2.get("access_token", "")
        assert token, "登录失败"

        # ---------- 2. 配置告警通道指向本地接收器 + 建必失败流程 ----------
        st, r = api("/api/admin/alert-config", "PATCH",
                    {"alert_webhook_url": f"http://127.0.0.1:{hook_port}/hook"}, token)
        check("API：告警通道指向本地接收器", st == 200 and r.get("alert_webhook_url", {}).get("configured") is True, str(r))

        st, r = api("/api/flows", "POST", {"name": "Run35F必失败流程", "dsl": FAILING_DSL}, token)
        assert st == 201, (st, r)
        flow_id = r["id"]
        st, r = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        assert st == 200, (st, r)

        def mk_schedule(name: str, notify: bool | None = None) -> dict:
            body = {
                "name": name, "flow_id": flow_id, "version": "v1",
                "cron": "*/5 * * * *", "params": {}, "enabled": True,
                "max_retries": 0, "retry_delay_minutes": 3,
            }
            if notify is not None:
                body["notify_on_failure"] = notify
            st, r = api("/api/schedules", "POST", body, token)
            assert st == 201, (st, r)
            return r

        # ---------- 3. 默认 true：失败 → 本地 webhook 收到推送 + 站内通知 ----------
        a = mk_schedule("Run35F默认推送")
        check("API：创建不带字段 → notify_on_failure 默认 true", a.get("notify_on_failure") is True, str(a.get("notify_on_failure")))

        st, r = api(f"/api/schedules/{a['id']}/run", "POST", token=token)
        assert st == 200 and r.get("status") == "error", (st, r)
        time.sleep(0.5)
        with _hook_lock:
            n_after_a = len(_hook_calls)
        check("API：默认 true 失败 → 外部推送 1 次", n_after_a == 1, f"webhook={n_after_a}")
        st, r = api("/api/notifications?kind=schedule_failed", token=token)
        a_notifs = [n for n in r.get("items", []) if n.get("schedule_id") == a["id"]]
        check("API：默认 true 失败 → 站内通知存在", st == 200 and len(a_notifs) == 1, str(len(a_notifs)))

        # ---------- 4. false 短路：站内保留、外部零新增；他人不受影响 ----------
        b = mk_schedule("Run35F静默任务", notify=False)
        check("API：创建带 notify_on_failure=false → 响应 false", b.get("notify_on_failure") is False)

        st, r = api(f"/api/schedules/{b['id']}/run", "POST", token=token)
        assert st == 200 and r.get("status") == "error", (st, r)
        time.sleep(0.5)
        with _hook_lock:
            n_after_b = len(_hook_calls)
        check("API：false 失败 → 外部推送零新增", n_after_b == n_after_a, f"webhook={n_after_b}")
        st, r = api("/api/notifications?kind=schedule_failed", token=token)
        b_notifs = [n for n in r.get("items", []) if n.get("schedule_id") == b["id"]]
        check("API：false 失败 → 站内通知保留", st == 200 and len(b_notifs) == 1, str(len(b_notifs)))

        c = mk_schedule("Run35F告警任务")  # 默认 true
        st, r = api(f"/api/schedules/{c['id']}/run", "POST", token=token)
        assert st == 200 and r.get("status") == "error", (st, r)
        time.sleep(0.5)
        with _hook_lock:
            n_after_c = len(_hook_calls)
        check("API：其他任务（默认 true）不受影响照常推送", n_after_c == n_after_a + 1, f"webhook={n_after_c}")

        # ---------- 5. PATCH 开关 + 审计 ----------
        st, r = api(f"/api/schedules/{b['id']}", "PATCH", {"notify_on_failure": True}, token)
        check("API：PATCH 开关 true → 响应 true", st == 200 and r.get("notify_on_failure") is True, str(r.get("notify_on_failure")))
        st, r = api("/api/admin/audit-logs?page_size=50", token=token)
        updates = [
            i for i in r.get("items", [])
            if i.get("resource_type") == "schedule" and i.get("resource_id") == b["id"]
            and i.get("action") == "update"
        ]
        check("API：审计 changed 含 notify_on_failure",
              any("notify_on_failure" in (i.get("detail") or {}).get("changed", []) for i in updates), str(updates))
        # 审计断言完把 B 切回 false：让 UI 初始列表同时展示「不推送」（B）与「推送」（A/C）两种状态
        st, r = api(f"/api/schedules/{b['id']}", "PATCH", {"notify_on_failure": False}, token)
        assert st == 200 and r.get("notify_on_failure") is False, (st, r)

        # ---------- 6. UI：列表徽标 + 编辑弹窗切换 → 保存 → 重进断言 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/schedules")
            page.wait_for_url("**/#/schedules", timeout=10000)

            # 列表「失败推送」列徽标：B（false）不推送 / A、C（true）推送
            for sid, expect in ((b["id"], "不推送"), (a["id"], "推送"), (c["id"], "推送")):
                badge = page.locator(f'[data-testid="schedule-notify-{sid}"]')
                badge.wait_for(state="visible", timeout=10000)
                check(f"UI：任务 {sid} 列表徽标 = {expect}", badge.inner_text().strip() == expect, badge.inner_text().strip())

            # 编辑 C：弹窗切换「失败推送」→ 保存 → 重进断言持久化
            row = page.locator(f'tr:has([data-testid="schedule-notify-{c["id"]}"])')
            row.locator("button:has-text('编辑')").click()
            page.locator('[data-testid="form-notify-on-failure"]').wait_for(state="visible", timeout=5000)
            toggle = page.locator('[data-testid="form-notify-on-failure"] [role="switch"]')
            # 初始应为开（aria-checked=true）→ 点击关闭
            initial_checked = toggle.get_attribute("aria-checked")
            check("UI：编辑弹窗「失败推送」初始为开", initial_checked == "true", str(initial_checked))
            toggle.click()
            check("UI：点击后开关为关", toggle.get_attribute("aria-checked") == "false")
            page.click("button:has-text('保存修改')")
            page.wait_for_selector("text=已更新", timeout=8000)
            page.wait_for_timeout(500)

            # 重进页面：C 徽标变为「不推送」+ API 确认 false
            page.goto(BASE + "/#/schedules")
            page.wait_for_url("**/#/schedules", timeout=10000)
            badge_c = page.locator(f'[data-testid="schedule-notify-{c["id"]}"]')
            badge_c.wait_for(state="visible", timeout=10000)
            check("UI：重进后 C 徽标 = 不推送（持久化）", badge_c.inner_text().strip() == "不推送", badge_c.inner_text().strip())

            st, r = api("/api/schedules", token=token)
            c_now = next(x for x in r if x["id"] == c["id"])
            check("API：UI 保存后服务端 notify_on_failure=false", st == 200 and c_now.get("notify_on_failure") is False)

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        if _hook_server:
            _hook_server.shutdown()
        for proc in (backend_proc, frontend_proc):
            if proc and proc.poll() is None:
                proc.terminate()
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        if db_path.exists():
            db_path.unlink()

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
