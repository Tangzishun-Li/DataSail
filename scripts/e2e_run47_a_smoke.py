#!/usr/bin/env python3
"""Run47-A 冒烟：飞书机器人告警通道（Q1 补齐，ALERT_CHANNELS + alert_feishu_webhook_url）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5378/8128，Run47 C/D/E 已用 5377/8127、5375/8125，避开用户 :8000/:8777）
+ 本地 mock 飞书接收端（127.0.0.1:19091，收集真实 httpx 出网请求），结束清理。

覆盖（Run47-A 验收）：
1) API 前置：GET /api/admin/alert-config 四通道齐备且含 alert_feishu_webhook_url，
   初始均未配置；PATCH 配置飞书 URL 后 configured=true 且 masked 脱敏；
2) 测试通知端到端：POST /api/notifications/test → 真实 httpx 出网到 mock 接收端，
   payload 形状为飞书官方 {msg_type:"text", content:{text}}（键名与企微/钉钉不同，
   已核对 open.feishu.cn「自定义机器人 → 发送文本消息」），content.text 含标题；
   未配置通道返回 skipped；
3) 清空 URL → PATCH 空串 → configured=false → 再发测试通知零额外请求；
4) UI：设置页「告警推送」区块出现「飞书机器人」标签与输入框，配置后回显
   「已配置 · 脱敏值」，发送测试通知按钮可点；全程 0 JS error / 0 pageerror；
5) 结束清理（进程 + 临时库 + 预览配置 + mock 端口）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run47_a_smoke.py
（端口可用环境变量 E2E47A_API_PORT / E2E47A_WEB_PORT / E2E47A_MOCK_PORT 覆盖）
"""
from __future__ import annotations

import http.server as http_server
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
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E47A_API_PORT", "5378"))
WEB_PORT = int(os.environ.get("E2E47A_WEB_PORT", "8128"))
MOCK_PORT = int(os.environ.get("E2E47A_MOCK_PORT", "19091"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT, MOCK_PORT)

PREFIX = "Run47A 飞书通道冒烟"
FEISHU_KEY = "alert_feishu_webhook_url"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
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
    my_pid = str(os.getpid())
    for port in PORTS:
        r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
        for pid in r.stdout.split():
            if pid != my_pid:  # mock 接收端在本进程内，绝不能杀自己（SIGKILL→137）
                subprocess.run(f"kill -9 {pid} 2>/dev/null", shell=True)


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


# ---------- mock 飞书接收端：收集真实 httpx 出网请求 ----------

class _FeishuRecorder(http_server.BaseHTTPRequestHandler):
    received: list[dict] = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw or b"{}")
        except Exception:
            body = {"_raw": raw.decode(errors="replace")}
        type(self).received.append({"path": self.path, "headers": dict(self.headers), "body": body})
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"code":0,"msg":"success"}')

    def log_message(self, format: str, *args):  # noqa: A002 静默
        pass


def _start_mock() -> http_server.ThreadingHTTPServer:
    _FeishuRecorder.received = []
    srv = http_server.ThreadingHTTPServer(("127.0.0.1", MOCK_PORT), _FeishuRecorder)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run47a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d47a-preview.config.ts"

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview + mock 接收端 ----------
        if db_path.exists():
            db_path.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "    preview: {\n"
            f"        port: {WEB_PORT},\n"
            "        host: '127.0.0.1',\n"
            "        strictPort: true,\n"
            "        proxy: {\n"
            f"            '/api': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            "        },\n"
            "    },\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run47a-{stamp}-secret-0123456789abcdef"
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
        mock_srv = _start_mock()
        check("自管服务就绪（后端 %d + 前端 %d + mock %d）" % (API_PORT, WEB_PORT, MOCK_PORT), _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配 + API 前置断言 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # GET alert-config：四通道齐备 + 含飞书 + 初始未配置
        st, cfg = http("/api/admin/alert-config", token=admin_token)
        check("GET alert-config 200", st == 200, str(cfg)[:120])
        keys_ok = all(k in cfg for k in ("alert_webhook_url", "alert_wecom_webhook_url", "alert_dingtalk_webhook_url", FEISHU_KEY))
        check("四通道齐备（含 alert_feishu_webhook_url）", keys_ok, str(list(cfg.keys())))
        check("初始飞书未配置", cfg.get(FEISHU_KEY, {}).get("configured") is False, str(cfg.get(FEISHU_KEY)))

        # PATCH 配置飞书 URL → configured=true + masked 脱敏（query 掩盖）
        feishu_url = f"http://127.0.0.1:{MOCK_PORT}/open-apis/bot/v2/hook/run47a-test-token?x=1"
        st, cfg2 = http("/api/admin/alert-config", "PATCH", {FEISHU_KEY: feishu_url}, admin_token)
        check("PATCH 飞书 URL 200", st == 200, str(cfg2)[:120])
        check("PATCH 后飞书 configured=true", cfg2.get(FEISHU_KEY, {}).get("configured") is True, str(cfg2.get(FEISHU_KEY)))
        masked = cfg2.get(FEISHU_KEY, {}).get("masked", "")
        check("回显脱敏（query 掩盖 ?****）", "?****" in masked or "/****" in masked, masked)

        # 测试通知端到端：mock 接收端收到真实 httpx 请求，payload 为飞书官方格式
        st, res = http("/api/notifications/test", "POST", {}, admin_token)
        channels = res.get("channels") or []
        feishu_res = next((c for c in channels if c.get("channel") == FEISHU_KEY), {})
        check("POST /test 200 且返回 4 通道", st == 200 and len(channels) == 4, str(channels)[:160])
        check("飞书通道状态 ok（真实出网成功）", feishu_res.get("status") == "ok", str(feishu_res)[:120])
        time.sleep(0.5)
        got = list(_FeishuRecorder.received)
        check("mock 接收端收到 1 条请求", len(got) == 1, f"received={len(got)}")
        payload = got[0]["body"] if got else {}
        check(
            "payload 为飞书官方格式 {msg_type, content:{text}}",
            payload.get("msg_type") == "text"
            and isinstance(payload.get("content"), dict)
            and "text" in payload.get("content", {}),
            json.dumps(payload, ensure_ascii=False)[:160],
        )
        text = (payload.get("content") or {}).get("text", "")
        check("content.text 含标题「DataSail 测试通知」", "DataSail 测试通知" in text, text[:120])
        check("content.text 含配置验证标记（source=settings-page）", "settings-page" in text or "配置验证" in text, text[:120])
        skipped_ok = all(
            c.get("status") == "skipped" for c in channels if c.get("channel") != FEISHU_KEY
        )
        check("其余三通道 skipped（未配置）", skipped_ok, str([(c.get("channel"), c.get("status")) for c in channels]))

        # 清空飞书 URL → configured=false → 再发测试零请求
        st, cfg3 = http("/api/admin/alert-config", "PATCH", {FEISHU_KEY: ""}, admin_token)
        check("PATCH 空串清空 → configured=false", st == 200 and cfg3.get(FEISHU_KEY, {}).get("configured") is False, str(cfg3.get(FEISHU_KEY)))
        before = len(_FeishuRecorder.received)
        st, res2 = http("/api/notifications/test", "POST", {}, admin_token)
        time.sleep(0.5)
        after = len(_FeishuRecorder.received)
        check("清空后测试通知零额外请求（mock 计数不变）", st == 200 and after == before, f"{before}→{after}")

        # ---------- 2. UI：设置页「告警推送」出现飞书标签/输入框，配置后脱敏回显 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + "/#/settings")
            page.wait_for_selector("text=告警推送", timeout=10000)
            page.click("text=告警推送")
            page.wait_for_timeout(800)

            # 飞书标签 + 输入框存在
            feishu_label = page.locator("span.label", has_text="飞书机器人")
            check("设置页出现「飞书机器人」标签", feishu_label.count() > 0)
            inputs = page.locator('input.font-mono')
            check("飞书输入框存在（4 个通道输入框）", inputs.count() == 4, f"count={inputs.count()}")

            # 填 URL → 保存 → 回显「已配置 · 脱敏」
            feishu_input = page.locator("div", has_text="飞书机器人").locator("input.font-mono").first
            feishu_input.fill(feishu_url)
            page.click("button:has-text('保存')")
            try:
                page.wait_for_selector("text=已配置 · ", timeout=8000)
                check("保存后回显「已配置 · 脱敏值」", True)
            except Exception:
                check("保存后回显「已配置 · 脱敏值」", False, "未出现脱敏回显")

            # 发送测试通知按钮存在且可点（任意通道已配置）
            test_btn = page.locator('[data-testid="run44c-send-test-notify"]')
            check("「发送测试通知」按钮存在", test_btn.count() == 1)
            before2 = len(_FeishuRecorder.received)
            test_btn.click()
            page.wait_for_timeout(1500)
            after2 = len(_FeishuRecorder.received)
            check("UI 点发送测试通知 → mock 收到新请求", after2 > before2, f"{before2}→{after2}")
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        try:
            mock_srv.shutdown()  # type: ignore[possibly-undefined]
            mock_srv.server_close()  # type: ignore[possibly-undefined] 释放 19091 端口
        except Exception:
            pass
        time.sleep(1)
        # 清理断言：kill 之后端口必须释放、临时库（含 wal/shm）必须删除
        residual = []
        for retry in range(10):
            residual = []
            for port in PORTS:
                r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
                if r.stdout.strip():
                    residual.append(port)
            if not residual:
                break
            time.sleep(1)
        print(f"  {'PASS' if not residual else 'FAIL'} 结束无残留监听（{PORTS[0]}/{PORTS[1]}/{PORTS[2]}）  [{residual}]")
        (passed if not residual else failed).append("结束无残留监听")
        for pth in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
        db_gone = not db_path.exists() and not Path(str(db_path) + "-wal").exists() and not Path(str(db_path) + "-shm").exists()
        print(f"  {'PASS' if db_gone else 'FAIL'} 临时库已删除（含 wal/shm）")
        (passed if db_gone else failed).append("临时库已删除")
        if failed:
            print(f"  FAILED {len(failed)}: {failed}")
            return 1


if __name__ == "__main__":
    sys.exit(main())
