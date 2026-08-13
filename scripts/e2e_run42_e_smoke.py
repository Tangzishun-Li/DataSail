#!/usr/bin/env python3
"""Run42-E INTEG 冒烟：桌面端自动更新（tauri-plugin-updater 接入 + 无签名降级）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + 本地更新源 HTTP 服务
（:5340 提供模拟 update.json）+ vite preview 前端（端口 5336/8086，仅动这三个端口；
Run41 段 5332-5337/8082-8087 用尽后按 INTEG 约定顺延 5336/8086），结束清理进程、
临时库与预览配置。

覆盖（Run42-E 验收）：
1) Web 模式（无 __TAURI__）：关于弹窗「检查更新」→ 后端更新源返回 9.9.9 → 发现新版本
   弹窗仅展示「前往下载」（手动降级路径），无「下载并安装」按钮；
2) 桌面端 mock（updater 插件可用）：检查更新 → 弹窗展示「下载并安装」主按钮；点击 →
   plugin:updater|download 收到 {rid, onEvent(Channel)} 且进度事件驱动按钮「下载中 x%」
   → install 收到 {updateRid, bytesRid} → 完成态「更新已完成，请重启应用」+ toast；
3) 桌面端 mock（updater 插件未注册，模拟无 pubkey 本地构建）：plugin:updater|check
   invoke 抛错 → 优雅降级为「前往下载」，无 JS 报错；
4) 全程 0 JS error / 0 pageerror；结束清理。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run42_e_smoke.py
（需先 vite build 出 frontend/dist；缺失时本脚本自动构建）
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
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

API_PORT = int(os.environ.get("E2E42E_API_PORT", "5336"))
WEB_PORT = int(os.environ.get("E2E42E_WEB_PORT", "8086"))
UPDATE_PORT = int(os.environ.get("E2E42E_UPDATE_PORT", "5340"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
UPDATE_URL = f"http://127.0.0.1:{UPDATE_PORT}/update.json"
PORTS = (API_PORT, WEB_PORT, UPDATE_PORT)

PREFIX = "Run42E 自动更新冒烟"
UPDATE_JSON = json.dumps(
    {
        "latest_version": "9.9.9",
        "release_notes": "Run42-E 冒烟：模拟正式发布版本更新说明",
        "download_url": "https://example.com/DataSail_9.9.9.dmg",
    }
).encode()

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api_request(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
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


# ---------- 本地更新源（模拟 GitHub Release JSON） ----------

class _UpdateHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (BaseHTTPRequestHandler 命名约定)
        if self.path.startswith("/update.json"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(UPDATE_JSON)))
            self.end_headers()
            self.wfile.write(UPDATE_JSON)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):  # noqa: A002 — 静默访问日志
        pass


# ---------- 进程生命周期 ----------

def _port_busy(port: int) -> bool:
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        return bool(out.stdout.strip())
    except Exception:
        return False


def _kill_port(port: int):
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        for pid in out.stdout.split():
            try:
                os.killpg(int(pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                try:
                    os.kill(int(pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
    except Exception:
        pass


def _port_free(port: int, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=5)
            if not out.stdout.strip():
                return True
        except Exception:
            return True
        time.sleep(0.5)
    return False


def _wait_ready(timeout: int = 150) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=3) as r:
                b_ok = r.status == 200
        except Exception:
            b_ok = False
        try:
            with urllib.request.urlopen(BASE + "/", timeout=3) as r:
                f_ok = r.status == 200
        except Exception:
            f_ok = False
        if b_ok and f_ok:
            return True
        time.sleep(1)
    return False


def main() -> int:
    procs: list[subprocess.Popen] = []
    update_server = None
    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run42_e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d42e-preview.config.ts"

    print(f"== {PREFIX}：隔离库 {db_path.name}，端口 API={API_PORT} WEB={WEB_PORT} UPDATE={UPDATE_PORT} ==")
    busy = [p for p in PORTS if _port_busy(p)]
    if busy:
        print(f"  FAIL 端口 {busy} 被占用，拒绝启动（exit 2）")
        return 2
    if not os.path.exists(ROOT / "frontend" / "node_modules"):
        print("  FAIL frontend/node_modules 缺失（自管模式需要；可软链主树 node_modules）")
        return 1

    try:
        # ---------- 0. 自管服务：隔离库后端 + 本地更新源 + vite preview ----------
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
            "    },\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        if not (ROOT / "frontend" / "dist" / "index.html").exists():
            print("  INFO dist 缺失，先 vite build …")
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
        env["DATASAIL_JWT_SECRET"] = f"run42e-{stamp}-secret-0123456789abcdef"
        env["DATASAIL_UPDATE_URL"] = UPDATE_URL
        backend = subprocess.Popen(
            [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            cwd=ROOT / "backend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        procs.append(backend)
        frontend = subprocess.Popen(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            cwd=ROOT / "frontend",
            env=dict(os.environ),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        procs.append(frontend)
        update_server = http.server.ThreadingHTTPServer(("127.0.0.1", UPDATE_PORT), _UpdateHandler)
        threading.Thread(target=update_server.serve_forever, daemon=True).start()
        check("自管服务就绪（后端+前端+更新源）", _wait_ready(), f"db={db_path.name}")

        # ---------- 0b. O4 首登改密（API 清标志，密码不变） ----------
        st, login = api_request("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = api_request("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = api_request("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # ---------- 桌面端 mock：__TAURI__.core.invoke + Channel ----------
        # __taMode='ok'：updater 插件可用（正式签名构建模拟）；'updFail'：插件未注册（无 pubkey 模拟）。
        TAURI_MOCK_JS = f"""
window.__taCalls = [];
window.__taMode = 'ok';
window.__TAURI__ = {{
  core: {{
    Channel: class {{
      constructor() {{ this.onmessage = null; }}
      toJSON() {{ return {{ __CHANNEL__: 1 }}; }}
    }},
    invoke: async (cmd, args) => {{
      const sleep = (ms) => new Promise(r => setTimeout(r, ms));
      if (cmd === 'get_api_base') return '{API}';
      if (cmd === 'get_autostart') return false;
      if (cmd === 'set_autostart') return args.enabled;
      if (cmd === 'plugin:updater|check') {{
        window.__taCalls.push({{ cmd, args: args === undefined ? null : args }});
        if (window.__taMode === 'updFail') throw new Error('plugin `updater` not found (mock 未注册)');
        return {{ rid: 7, currentVersion: '1.3.1', version: '9.9.9', date: null, body: 'mock', rawJson: {{}} }};
      }}
      if (cmd === 'plugin:updater|download') {{
        window.__taCalls.push({{
          cmd,
          rid: args.rid,
          hasChannel: !!(args.onEvent && typeof args.onEvent.toJSON === 'function'),
        }});
        const ch = args.onEvent;
        ch.onmessage({{ event: 'Started', data: {{ contentLength: 1000 }} }});
        await sleep(150);
        ch.onmessage({{ event: 'Progress', data: {{ chunkLength: 400 }} }});
        await sleep(150);
        ch.onmessage({{ event: 'Progress', data: {{ chunkLength: 600 }} }});
        ch.onmessage({{ event: 'Finished' }});
        await sleep(120);
        return 99;
      }}
      if (cmd === 'plugin:updater|install') {{
        window.__taCalls.push({{ cmd, updateRid: args.updateRid, bytesRid: args.bytesRid }});
        await sleep(200);
        return null;
      }}
      throw new Error('unknown cmd: ' + cmd);
    }},
  }},
}};
"""

        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()

            def new_page(init_script: str | None = None):
                ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                if init_script:
                    ctx.add_init_script(init_script)
                page = ctx.new_page()
                page.set_default_timeout(90000)
                page.set_default_navigation_timeout(180000)
                page.on(
                    "console",
                    lambda m: js_errors.append(m.text)
                    if m.type == "error" and "Failed to load resource" not in m.text
                    else None,
                )
                page.on("pageerror", lambda e: page_errors.append(str(e)))
                return page

            def goto(page, url: str):
                for attempt in (1, 2):
                    try:
                        page.goto(url, timeout=120000, wait_until="domcontentloaded")
                        return
                    except Exception as e:
                        print(f"  [goto] attempt {attempt} failed: {str(e)[:120]}")
                        page.wait_for_timeout(5000)
                raise RuntimeError(f"goto {url} failed twice")

            def ui_login(page):
                goto(page, BASE + "/#/login")
                page.wait_for_selector("button:has-text('登录')", timeout=60000)
                page.wait_for_selector("input[type=password]", timeout=10000)
                page.fill("input:not([type=password])", "admin")
                page.fill("input[type=password]", "admin123")
                page.click("button:has-text('登录')")
                page.wait_for_selector("button[title='版本信息与更新检查']", timeout=30000)

            def open_about(page):
                page.click("button[title='版本信息与更新检查']")
                page.wait_for_selector("text=关于 DataSail 数帆", timeout=20000)

            def click_check_update(page):
                page.click("button:has-text('检查更新')")
                # 「稍后再说」按钮只存在于发现新版本弹窗 footer（避免 text= 假匹配关于弹窗说明文字）
                page.wait_for_selector("button:has-text('稍后再说')", timeout=20000)

            # ---------- 1) Web 模式（无 __TAURI__）：手动下载降级路径 ----------
            pw = new_page()
            ui_login(pw)
            open_about(pw)
            click_check_update(pw)
            modal = pw.locator("text=发现新版本")
            pw.wait_for_selector("text=9.9.9", timeout=10000)
            check("Web 弹窗展示新版本号 9.9.9", modal.count() >= 1)
            check("Web 弹窗含「前往下载」手动按钮", pw.locator("button:has-text('前往下载')").count() == 1)
            check("Web 弹窗无「下载并安装」按钮", pw.locator("[data-testid=run42e-download-install-btn]").count() == 0)
            pw.close()

            # ---------- 2) 桌面端 mock（updater 可用）：应用内自动下载安装 ----------
            pd = new_page(init_script=TAURI_MOCK_JS)
            ui_login(pd)
            open_about(pd)
            click_check_update(pd)
            pd.wait_for_selector("text=9.9.9", timeout=10000)
            dl_btn = pd.locator("[data-testid=run42e-download-install-btn]")
            check("桌面端弹窗展示「下载并安装」主按钮", dl_btn.count() == 1 and dl_btn.inner_text() == "下载并安装")
            check("桌面端弹窗同时保留「前往下载」", pd.locator("button:has-text('前往下载')").count() == 1)

            dl_btn.click()
            # 进度事件驱动按钮文案：下载中（40% 与 100% 各有 150ms 窗口可观测）
            pd.wait_for_selector("text=下载中 40%", timeout=8000)
            pd.wait_for_selector("text=下载中 100%", timeout=8000)
            pd.wait_for_selector("text=正在安装…", timeout=8000)
            # 完成态：按钮消失 → footer 常驻「更新已完成，请重启应用」+ toast
            pd.wait_for_selector("text=更新已完成，请重启应用", timeout=10000)
            check("完成后主按钮消失", dl_btn.count() == 0)
            calls = pd.evaluate("() => window.__taCalls")
            check_calls = [c for c in calls if c["cmd"] == "plugin:updater|check"]
            dl_calls = [c for c in calls if c["cmd"] == "plugin:updater|download"]
            inst_calls = [c for c in calls if c["cmd"] == "plugin:updater|install"]
            check(
                "check 以空参形状调用 1 次",
                len(check_calls) == 1 and check_calls[0]["args"] in (None, {}),
                str(check_calls),
            )
            check(
                "download 收到 {rid:7, onEvent:Channel}",
                len(dl_calls) == 1 and dl_calls[0]["rid"] == 7 and dl_calls[0]["hasChannel"],
                str(dl_calls),
            )
            check(
                "install 收到 {updateRid:7, bytesRid:99}",
                len(inst_calls) == 1 and inst_calls[0]["updateRid"] == 7 and inst_calls[0]["bytesRid"] == 99,
                str(inst_calls),
            )
            pd.close()

            # ---------- 3) 桌面端 mock（updater 未注册/无 pubkey）：优雅降级手动路径 ----------
            pf = new_page(init_script=TAURI_MOCK_JS.replace("__taMode = 'ok'", "__taMode = 'updFail'"))
            ui_login(pf)
            open_about(pf)
            click_check_update(pf)
            pf.wait_for_selector("text=9.9.9", timeout=10000)
            check("未注册场景弹窗含「前往下载」", pf.locator("button:has-text('前往下载')").count() == 1)
            check("未注册场景无「下载并安装」按钮", pf.locator("[data-testid=run42e-download-install-btn]").count() == 0)
            pf.close()

        check(
            "全程 0 JS error / 0 pageerror",
            not js_errors and not page_errors,
            f"js={js_errors[:2]} pg={page_errors[:2]}",
        )
    finally:
        if update_server is not None:
            update_server.shutdown()
        for p in procs:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except Exception:
                pass
        time.sleep(1)
        for p in procs:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except Exception:
                pass
        for port in PORTS:
            _kill_port(port)
        for path in (db_path, db_path.with_suffix(".db-wal"), db_path.with_suffix(".db-shm"), preview_cfg):
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass

    ok = len(failed) == 0
    print(f"\n{PREFIX} 结果: {len(passed)} passed, {len(failed)} failed")
    for name in failed:
        print(f"  FAILED: {name}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
