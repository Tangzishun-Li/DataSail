#!/usr/bin/env python3
"""Run50-A E2E 冒烟：Webhook 出站自定义请求头（目标系统鉴权：Authorization/Bearer 等）全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5381/8131，可用环境变量 E2E50A_API_PORT / E2E50A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），并在进程内起本地回显 HTTP 服务
（端口 0 自动分配）作为「目标系统」，验证自定义头真实到达目标端。结束后
清理进程、预览配置、临时库（含 wal/shm）与回显服务。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run50_a_smoke.py

覆盖（对照验收清单，断言 ≥20）：
1) API：生成 webhook 未带头 → custom_headers 回显 {}；未配置时触发 → 目标端
   收不到 Authorization（隔离基线）；
2) API：PATCH 配置 3 个头（Authorization/Bearer + 同名覆盖节点头 + 附加头）→
   200 回显；触发 → 本地回显服务确认 Authorization/Bearer 到达目标端、用户头
   覆盖节点同名配置头、附加头到达、未覆盖的 Content-Type 回落 JSON 默认；
3) API：非法头名 422 / 含换行值 422（头注入）；直查库 custom_headers JSON 列；
   重新生成不带键 → 继承既有配置；
4) UI：Webhook 弹窗回显「N 条已配置 + 头名预览」→ 修改（行回显）→ 删行/改值/
   添加行 → 保存（空值行删除）→ 回显新条数；API 验证整体替换生效；
5) UI 保存后再次触发 → 目标端收到新 Authorization + 新头，被删头不再出现；
6) 全程 0 JS console error / 0 页面异常；结束清理（进程、监听、临时库含 wal/shm）。

服务自管模式照 scripts/e2e_run48_d_smoke.py（5384/8134；本轮 5381/8131）。
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E50A_API_PORT", "5381"))
WEB_PORT = int(os.environ.get("E2E50A_WEB_PORT", "8131"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run50A出站头冒烟"
AUTH_HEADER = "Authorization"
AUTH_VALUE = "Bearer tok-e2e-50a-9f2a"
NODE_HEADER = "X-Node-Hdr"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", headers: dict | None = None):
    path = urllib.parse.quote(path, safe="/:?&=%")
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, (json.loads(e.read() or b"null"))
        except Exception:
            return e.code, {}


class _EchoHandler(BaseHTTPRequestHandler):
    """本地回显「目标系统」：记录每次收到的请求头/体，回 JSON 数组。"""

    captured: list[dict] = []

    def do_GET(self) -> None:  # noqa: N802
        self._handle()

    def do_POST(self) -> None:  # noqa: N802
        self._handle()

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        _EchoHandler.captured.append(
            {
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": body.decode("utf-8", "replace"),
            }
        )
        payload = json.dumps([{"echo": 1}]).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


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


def admin_login() -> str:
    """管理员登录（O4 首登改密适配：改同密码后重登，返回正式 token）。"""
    st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        st, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, f"管理员登录失败 {login}"
    return token


def _http_flow_dsl(url: str) -> dict:
    """http_source → 输出（指向本地回显服务；节点自带一个头供「覆盖」断言）。"""
    return {
        "nodes": [
            {
                "id": "h1",
                "type": "http_source",
                "label": "HTTP",
                "config": {
                    "method": "POST",
                    "url": url,
                    "headers": {NODE_HEADER: "node-v"},
                    "body": '{"city": "Beijing"}',
                    "params": {},
                    "data_path": "",
                    "timeout": 10,
                    "ssl_verify": True,
                    "pagination": "none",
                },
            },
            {"id": "o1", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "h1", "target": "o1"}],
    }


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run50a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d50a-preview.config.ts"

    # ---------- 0b. 本地回显「目标系统」（进程内，端口 0 自动分配） ----------
    _EchoHandler.captured = []
    echo_srv = ThreadingHTTPServer(("127.0.0.1", 0), _EchoHandler)
    threading.Thread(target=echo_srv.serve_forever, daemon=True).start()
    echo_url = f"http://127.0.0.1:{echo_srv.server_address[1]}"

    try:
        # ---------- 0c. 自管服务：全新隔离库 + 后端 + vite preview ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run50a-{stamp}-secret-0123456789abcdef"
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
        check("自管服务就绪（后端 %d + 前端 %d + 回显服务）" % (API_PORT, WEB_PORT), _wait_ready(), f"db={db_path.name}")

        # ---------- 1. 管理员登录 + 建流程（http_source → 回显） + 发布 ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)
        st, flow = api("/api/flows", "POST", {"name": "出站头冒烟", "dsl": _http_flow_dsl(echo_url)}, admin)
        assert st == 201, f"建流程失败 {st} {flow}"
        flow_id = flow["id"]
        st, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=admin)
        assert st == 200, f"发布失败 {st}"

        # ---------- 2. 生成 webhook（不带自定义头）→ 回显 {}；未配置触发 → 目标端无 Authorization ----------
        st, wh = api(f"/api/flows/{flow_id}/webhook", "POST", {"with_secret": False}, admin)
        check("API：生成 webhook 未带头 → custom_headers 回显 {}", st == 200 and wh.get("custom_headers") == {}, f"{wh}")
        url = wh["url"]

        _EchoHandler.captured.clear()
        st, body = api(url, "POST", {"city": "Beijing"})
        got0 = _EchoHandler.captured[-1]["headers"] if _EchoHandler.captured else {}
        check("API：未配置时触发 200（行为与旧版一致）", st == 200, f"status={st}")
        check("API：未配置时目标端收不到 Authorization（隔离基线）", "authorization" not in got0)
        check("API：未配置时节点自身头照常携带", got0.get("x-node-hdr") == "node-v", f"{got0}")

        # ---------- 3. PATCH 配置出站自定义请求头 → 触发 → 回显服务验证到达目标端 ----------
        st, body = api(
            f"/api/flows/{flow_id}/webhook", "PATCH",
            {"custom_headers": {
                AUTH_HEADER: AUTH_VALUE,           # 目标系统鉴权（核心场景）
                NODE_HEADER: "webhook-v",          # 同名覆盖节点头
                "X-Extra": "extra-1",              # 附加头
            }},
            admin,
        )
        check("API：PATCH 配置 3 个出站头 → 200 回显", st == 200 and body.get("custom_headers") == {
            AUTH_HEADER: AUTH_VALUE, NODE_HEADER: "webhook-v", "X-Extra": "extra-1",
        }, f"{body}")

        # 非法头名 / 换行值 → 422（头注入防护）
        st, _ = api(f"/api/flows/{flow_id}/webhook", "PATCH", {"custom_headers": {"Bad Header": "v"}}, admin)
        check("API：非法头名（含空格）→ 422", st == 422, f"status={st}")
        st, body = api(f"/api/flows/{flow_id}/webhook", "PATCH", {"custom_headers": {"X-Inj": "a\r\nX-Evil: 1"}}, admin)
        check("API：含换行值（头注入）→ 422", st == 422 and "换行/控制字符" in body.get("detail", ""), f"{body}")

        _EchoHandler.captured.clear()
        st, _ = api(url, "POST", {"city": "Beijing"})
        got = _EchoHandler.captured[-1]["headers"] if _EchoHandler.captured else {}
        check("API：触发后目标端收到 Authorization/Bearer", got.get("authorization") == AUTH_VALUE, f"{got}")
        check("API：用户头覆盖节点同名配置头", got.get("x-node-hdr") == "webhook-v")
        check("API：附加头到达目标端", got.get("x-extra") == "extra-1")
        check("API：未覆盖的 Content-Type 回落 JSON 默认", got.get("content-type") == "application/json")

        # 库中 JSON 列 + 重新生成继承
        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT custom_headers FROM flow_webhooks WHERE flow_id = ?", (flow_id,)).fetchone()
        conn.close()
        check("API：库中 custom_headers 为 JSON 列", row is not None and json.loads(row[0]).get(AUTH_HEADER) == AUTH_VALUE)
        st, wh2 = api(f"/api/flows/{flow_id}/webhook", "POST", {"with_secret": False}, admin)
        check("API：重新生成不带键 → 继承既有出站头", st == 200 and wh2.get("custom_headers", {}).get(AUTH_HEADER) == AUTH_VALUE, f"{wh2}")

        # ---------- 4. UI：弹窗回显 → 修改（删行/改值/添加行）→ 保存（空值行删除） ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.set_default_timeout(60000)
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(admin)})")
            page.goto(BASE + f"/#/flows/{flow_id}", timeout=120000)
            page.wait_for_selector("input[value*='出站头冒烟']", timeout=60000)
            page.click("text=Webhook", timeout=60000)
            page.wait_for_selector("text=Webhook 触发运行", timeout=60000)

            body_txt = page.locator("body").inner_text()
            check("UI：弹窗回显「3 条已配置」+ 头名预览", "3 条已配置" in body_txt and AUTH_HEADER in body_txt)

            # 修改 → 行回显既有配置
            page.click('[data-testid="webhook-ch-edit"]', timeout=30000)
            page.wait_for_selector('[data-testid="webhook-ch-key-0"]', timeout=30000)
            check(
                "UI：修改态行回显既有头名/值",
                page.input_value('[data-testid="webhook-ch-key-0"]') == AUTH_HEADER
                and page.input_value('[data-testid="webhook-ch-value-0"]') == AUTH_VALUE,
            )
            # 改值 + 删行 + 添加行（新头）→ 保存（空值行删除：3 行 → 2 条）
            page.fill('[data-testid="webhook-ch-value-0"]', "Bearer tok-ui-7788")
            page.click('[data-testid="webhook-ch-del-1"]', timeout=30000)  # 删除 X-Node-Hdr 行
            page.click('[data-testid="webhook-ch-add-row"]', timeout=30000)
            page.fill('[data-testid="webhook-ch-key-1"]', "X-UI-Header")
            page.fill('[data-testid="webhook-ch-value-1"]', "ui-v")
            page.click('[data-testid="webhook-ch-save"]', timeout=30000)
            page.wait_for_selector("text=自定义请求头已保存（2 条）", timeout=30000)
            body_txt = page.locator("body").inner_text()
            check("UI：保存后回显「2 条已配置」", "2 条已配置" in body_txt)

            st, info = api(f"/api/flows/{flow_id}/webhook", token=admin)
            check(
                "UI：保存即整体替换（新值 + 新头生效，被删头消失）",
                st == 200
                and info.get("custom_headers") == {"Authorization": "Bearer tok-ui-7788", "X-UI-Header": "ui-v"},
                f"{info.get('custom_headers')}",
            )

            # UI 保存后再触发 → 目标端收到新配置，被删头不再出现
            # （上一步重新生成过 → 用新 token 的 URL 触发）
            _EchoHandler.captured.clear()
            st, _ = api(wh2["url"], "POST", {"city": "Beijing"})
            got2 = _EchoHandler.captured[-1]["headers"] if _EchoHandler.captured else {}
            check("API：触发后目标端收到新 Authorization", got2.get("authorization") == "Bearer tok-ui-7788", f"{got2}")
            check("API：新增头 X-UI-Header 到达目标端", got2.get("x-ui-header") == "ui-v")
            check("API：被删的 Webhook 覆盖头不再生效（回落节点自身配置值）", got2.get("x-node-hdr") == "node-v", f"{got2}")

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            browser.close()

        # ---------- 5. 汇总 ----------
        print(f"{PREFIX}：PASS {len(passed)} / FAIL {len(failed)}")
        for name in failed:
            print(f"  FAILED: {name}")
        if failed:
            sys.exit(1)
    finally:
        _kill_ports()
        echo_srv.shutdown()
        try:
            preview_cfg.unlink()
        except FileNotFoundError:
            pass
        # 临时库含 wal/shm 一并清理（SQLite WAL 模式下 -wal/-shm 同生命周期）
        for suffix in ("", "-wal", "-shm"):
            try:
                db_path.with_name(db_path.name + suffix).unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
