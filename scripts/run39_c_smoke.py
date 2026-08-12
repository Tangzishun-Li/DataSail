#!/usr/bin/env python3
"""Run39-C E2E 冒烟：HTTP 节点 SSL 证书验证开关（内网自签证书 API 场景）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5315/8065，仅动这两个端口）+ 本地自签 HTTPS 桩（cryptography 现场
生成证书），结束清理进程与临时文件。
用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/run39_c_smoke.py

覆盖（Run39-C 验收）：
1) API：自签 HTTPS 桩 + http_source ssl_verify=false → debug-run 成功取数
   （node_outputs 含记录，error=None）；
2) API：同一自签桩 ssl_verify 缺省（默认开）→ debug-run error 含
   「证书验证失败」+「关闭 SSL 验证」可读提示；显式 ssl_verify=true 同样失败；
3) UI：流程编辑器 → HTTP 节点属性面板 →「SSL 证书验证」开关默认开；
   点击关闭 → 出现「仅限内网可信环境」警示；再开启 → 警示消失；
4) 全程 0 JS 错误；结束清理（进程、隔离库、数据文件、预览配置）。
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
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E39C_API_PORT", "5315"))
WEB_PORT = int(os.environ.get("E2E39C_WEB_PORT", "8065"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run39C SSL 验证开关冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 150):
    path = urllib.parse.quote(path, safe="/:?&=%")
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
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


# ---------- 本地自签 HTTPS 桩（cryptography 现场生成证书） ----------

class _SelfSignedHttpsServer:
    """返回固定 JSON 的自签 HTTPS 桩，模拟内网自签证书 API。"""

    def __init__(self):
        import datetime as _dt
        import ipaddress
        import tempfile
        from http.server import BaseHTTPRequestHandler, HTTPServer

        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
        now = _dt.datetime.now(_dt.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - _dt.timedelta(days=1))
            .not_valid_after(now + _dt.timedelta(days=30))
            .add_extension(
                x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                critical=False,
            )
            .sign(key, hashes.SHA256())
        )
        cert_pem = cert.public_bytes(serialization.Encoding.PEM)
        key_pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )

        class H(BaseHTTPRequestHandler):
            def _respond(self):
                data = json.dumps([{"id": 1, "name": "内网API数据"}]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._respond()

            def log_message(self, *args):  # 静默
                pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        with tempfile.NamedTemporaryFile(suffix=".crt", delete=False) as cf, \
                tempfile.NamedTemporaryFile(suffix=".key", delete=False) as kf:
            cf.write(cert_pem)
            kf.write(key_pem)
            cert_path, key_path = cf.name, kf.name
        import ssl
        tls_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls_ctx.load_cert_chain(cert_path, key_path)
        self.server.socket = tls_ctx.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def url(self, path="/api"):
        return f"https://127.0.0.1:{self.port}{path}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _create_http_flow(admin_token: str, name: str, cfg: dict) -> int:
    dsl = {
        "nodes": [
            {"id": "n1", "type": "http_source", "label": "外呼", "config": cfg},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    st, r = api("/api/flows", "POST", {"name": name, "dsl": dsl}, admin_token)
    assert st == 201, (st, r)
    return r["id"]


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run39c_{stamp}.db")
    data_file = Path(f"/tmp/datasail_run39c_{stamp}_data.db")
    preview_cfg = ROOT / "frontend" / "d39c-preview.config.ts"
    backend_proc = frontend_proc = None
    admin_token = ""
    tls_stub = None
    flow_off = flow_on = flow_omit = 0

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()
        if data_file.exists():
            data_file.unlink()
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
        env["DATASAIL_JWT_SECRET"] = f"run39c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 登录 ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # ---------- 2. 本地自签 HTTPS 桩就绪 ----------
        tls_stub = _SelfSignedHttpsServer()
        check("自签 HTTPS 桩就绪", True, tls_stub.url())

        # ---------- 3. API：ssl_verify=false → 自签 HTTPS 成功取数 ----------
        flow_off = _create_http_flow(
            admin_token, f"Run39C关验证-{stamp}",
            {"method": "GET", "url": tls_stub.url(), "headers": {}, "body": "", "params": {}, "data_path": "", "timeout": 5, "ssl_verify": False},
        )
        st, r = api(f"/api/flows/{flow_off}/debug-run", "POST", {"params": {}}, admin_token)
        assert st == 200, (st, r)
        off_ok = r.get("error") is None
        records = (r.get("node_outputs") or {}).get("n1", {}).get("records") or []
        off_data = bool(off_ok and records and records[0].get("name") == "内网API数据")
        check("API：ssl_verify=false 成功访问自签 HTTPS 并取数", off_data, f"records={len(records)}")
        check("API：关验证时 debug-run error 为空", off_ok)

        # ---------- 4. API：缺省（默认开）与显式 true → 自签 HTTPS 失败且提示可读 ----------
        flow_omit = _create_http_flow(
            admin_token, f"Run39C缺省验证-{stamp}",
            {"method": "GET", "url": tls_stub.url(), "headers": {}, "body": "", "params": {}, "data_path": "", "timeout": 5},
        )
        st, r = api(f"/api/flows/{flow_omit}/debug-run", "POST", {"params": {}}, admin_token)
        err_omit = (r.get("error") or "")
        check("API：缺省 ssl_verify（默认开）→ 自签 HTTPS 失败", bool(err_omit), err_omit[:80])
        check("API：失败提示含「证书验证失败」", "证书验证失败" in err_omit)
        check("API：失败提示含「关闭 SSL 验证」指引", "关闭 SSL 验证" in err_omit)

        flow_on = _create_http_flow(
            admin_token, f"Run39C显式验证-{stamp}",
            {"method": "GET", "url": tls_stub.url(), "headers": {}, "body": "", "params": {}, "data_path": "", "timeout": 5, "ssl_verify": True},
        )
        st, r = api(f"/api/flows/{flow_on}/debug-run", "POST", {"params": {}}, admin_token)
        err_on = (r.get("error") or "")
        check("API：显式 ssl_verify=true 同样失败（默认开语义）", "证书验证失败" in err_on, err_on[:80])

        # ---------- 5. UI：属性面板开关渲染 + 切换警示 ----------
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
            check("UI：admin 登录成功", True)

            page.goto(BASE + f"/#/flows/{flow_omit}")
            page.wait_for_selector('[data-node-type="http_source"].ds-node-card', timeout=30000)
            page.locator('[data-node-type="http_source"].ds-node-card').first.click()
            page.wait_for_selector("label:has-text('SSL 证书验证')", timeout=10000)
            switch = page.locator("label:has-text('SSL 证书验证') [role=switch]")
            check("UI：HTTP 节点属性面板出现「SSL 证书验证」开关", switch.count() == 1)
            check("UI：开关默认开启", switch.get_attribute("aria-checked") == "true")

            # 关闭 → 警示出现
            switch.click()
            page.wait_for_timeout(300)
            check("UI：关闭后 aria-checked=false", switch.get_attribute("aria-checked") == "false")
            warn = page.locator("text=已关闭证书验证：仅限内网可信环境")
            check("UI：关闭后出现「仅限内网可信环境」警示", warn.count() == 1)

            # 再开启 → 警示消失
            switch.click()
            page.wait_for_timeout(300)
            check("UI：重新开启后 aria-checked=true", switch.get_attribute("aria-checked") == "true")
            check("UI：重新开启后警示消失", page.locator("text=已关闭证书验证：仅限内网可信环境").count() == 0)

            real = [e for e in js_errors + page_errors if "favicon" not in e.lower()]
            check("全程 0 JS error", len(real) == 0, "; ".join(real[:3]))
            browser.close()

    except Exception as e:
        failed.append(f"异常中断: {e}")
        raise
    finally:
        _kill_ports()
        if tls_stub is not None:
            try:
                tls_stub.close()
            except Exception:
                pass
        for f in (db_path, data_file, preview_cfg):
            try:
                f.unlink()
            except OSError:
                pass

    print(f"\n{PREFIX}：{len(passed)} PASS / {len(failed)} FAIL")
    for f in failed:
        print("  FAIL " + f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
