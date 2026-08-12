#!/usr/bin/env python3
"""Run44-C 冒烟：通知渠道「发送测试通知」（配置后一键验证可达性）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5362/8112 自管，仅动这两个端口；Run43 段 5350-5354/8100-8104 已用，
本轮顺延 5362/8112），结束清理进程、临时库与预览配置。

覆盖（Run44-C 验收）：
1) API 前置：POST /api/notifications/test 未带 token → 401；带 token 且未配置
   任何渠道 → 200 + {channels: [], note: '未配置渠道'}；
2) UI 设置页「告警推送」出现「发送测试通知」按钮，未配置渠道时禁用 +
   title 提示「先配置至少一个渠道」；
3) 配置 mock 接收端（本地 http 服务收 POST）→ 配置通用 Webhook 渠道 →
   API POST /test → 该通道 ok、其余 skipped，mock 收到带完整消息体的请求
   （app=DataSail / kind=test / title / body 含时间戳+来源 / time / detail）；
4) UI 点「发送测试通知」（route 延迟 600ms 制造在途窗口）→ 请求中按钮禁用、
   重复点击不产生重复请求 → toast 成功（含跳过计数）；mock 端收到带签名请求；
5) 改坏地址 → 保存 → 点测试 → toast 失败原因（成功 0 / 失败 1 + 原因），
   API 复核 status=error 且 error 非空；
6) 全程不落站内通知（GET /api/notifications 仍为空）；0 JS error / 0 pageerror。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run44_c_smoke.py
（端口可用环境变量 E2E44C_API_PORT / E2E44C_WEB_PORT 覆盖；mock 接收端 18998）
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E44C_API_PORT", "5362"))
WEB_PORT = int(os.environ.get("E2E44C_WEB_PORT", "8112"))
MOCK_PORT = int(os.environ.get("E2E44C_MOCK_PORT", "18998"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run44C 发送测试通知冒烟"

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


# ---------- 本地 webhook 收件服务（mock 接收端：收 POST，记录 payload） ----------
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
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run44c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d44c-preview.config.ts"

    # mock 接收端：本地 http 服务收 POST
    _Handler.received.clear()
    receiver = HTTPServer(("127.0.0.1", MOCK_PORT), _Handler)
    thread = threading.Thread(target=receiver.serve_forever, daemon=True)
    thread.start()
    hook_url = f"http://127.0.0.1:{MOCK_PORT}/hook"
    bad_url = "http://127.0.0.1:1/hook"  # 不可达地址（连接被拒）

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run44c-{stamp}-secret-0123456789abcdef"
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
            ["node", "node_modules/vite/bin/vite.js", "preview", "--config", preview_cfg.name],
            cwd=ROOT / "frontend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(frontend_proc.pid)
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配 + API 前置断言 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        st, body = http("/api/notifications/test", "POST")
        check("POST /test 未带 token → 401", st == 401, str(st))
        st, body = http("/api/notifications/test", "POST", token=admin_token)
        check(
            "未配置渠道 → 200 + {channels: [], note: '未配置渠道'}",
            st == 200 and body.get("channels") == [] and body.get("note") == "未配置渠道",
            str(body),
        )

        # ---------- 2. UI：无渠道按钮禁用 + title 提示 ----------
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
            # 等导航栏出现（已认证）再进设置页，点「告警推送」标签（tab 不支持 URL 直取）
            page.wait_for_selector("text=退出登录", timeout=15000)
            page.goto(BASE + "/#/settings")
            page.wait_for_selector("text=设置", timeout=10000)
            page.click("text=告警推送")
            page.wait_for_selector('[data-testid="run44c-send-test-notify"]', timeout=10000)

            btn = page.locator('[data-testid="run44c-send-test-notify"]')
            check("「发送测试通知」按钮存在", btn.count() == 1)
            check("无渠道时按钮禁用", btn.is_disabled())
            check(
                "禁用态 title 提示「先配置至少一个渠道」",
                btn.get_attribute("title") == "先配置至少一个渠道",
                btn.get_attribute("title") or "",
            )

            # ---------- 3. 配置 mock 接收端 → 通用 Webhook 渠道 → 按钮启用 ----------
            hook_input = page.locator("form:has-text('外部告警通道') input").first
            hook_input.fill(hook_url)
            page.click("form:has-text('外部告警通道') button:has-text('保存')")
            # 保存完成信号：受控输入被清空（PATCH 响应已回填 alertConfig/alertForm）。
            # 不用 toast 文本作门——两次保存 toast 文案相同，旧 toast 未消失时会误判。
            page.wait_for_function(
                '() => document.querySelector("form input").value === ""',
                timeout=8000,
            )
            page.wait_for_function(
                '() => !document.querySelector(\'[data-testid="run44c-send-test-notify"]\').disabled',
                timeout=8000,
            )
            check("配置后按钮启用", not btn.is_disabled())

            # API 复核：已配置渠道 ok、其余 skipped
            st, body = http("/api/notifications/test", "POST", token=admin_token)
            by = {c["channel"]: c for c in body.get("channels", [])}
            check(
                "API 复核：通用 Webhook ok / 其余 skipped",
                st == 200 and by.get("alert_webhook_url", {}).get("status") == "ok"
                and by.get("alert_wecom_webhook_url", {}).get("status") == "skipped"
                and by.get("alert_dingtalk_webhook_url", {}).get("status") == "skipped",
                str(body.get("channels")),
            )
            time.sleep(0.3)
            check("mock 接收端收到带消息体的请求", len(_Handler.received) == 1, str(len(_Handler.received)))
            if _Handler.received:
                p1 = _Handler.received[0]
                check(
                    "payload 完整（app/kind/title/body 时间戳+来源/time/detail）",
                    p1.get("app") == "DataSail" and p1.get("kind") == "test"
                    and p1.get("title") == "DataSail 测试通知"
                    and "配置验证" in p1.get("body", "") and "设置页" in p1.get("body", "")
                    and p1.get("time") and p1.get("detail", {}).get("kind") == "test",
                    str(sorted(p1.keys())),
                )

            # ---------- 4. UI 点测试：在途禁用 + 防重复 + toast 成功 ----------
            before = len(_Handler.received)
            page.route(
                "**/api/notifications/test",
                lambda route: (time.sleep(0.6), route.continue_()),
            )
            btn.click()
            in_flight_disabled = btn.is_disabled()  # route 延迟 600ms → 此刻必在途
            btn.click(force=True)  # 在途期强制再点：按钮 disabled 应吞掉这次点击
            try:
                page.wait_for_selector("text=测试通知发送成功", timeout=8000)
                check("UI 测试成功 toast", True)
            except Exception:
                check("UI 测试成功 toast", False, "未出现 toast")
            page.unroute("**/api/notifications/test")
            time.sleep(0.3)
            check("请求中按钮禁用（防重复）", in_flight_disabled)
            check(
                "在途重复点击不产生重复请求",
                len(_Handler.received) == before + 1,
                f"before={before} now={len(_Handler.received)}",
            )
            if len(_Handler.received) == before + 1:
                p2 = _Handler.received[-1]
                check(
                    "UI 触发消息体同构（带时间戳/来源标注）",
                    p2.get("app") == "DataSail" and p2.get("kind") == "test"
                    and "配置验证" in p2.get("body", ""),
                    str(sorted(p2.keys())),
                )

            # ---------- 5. 改坏地址 → 点测试 → toast 失败原因 ----------
            hook_input.fill(bad_url)
            page.click("form:has-text('外部告警通道') button:has-text('保存')")
            # 同 3：等受控输入清空 = PATCH 已完成，配置确实切到坏地址
            page.wait_for_function(
                '() => document.querySelector("form input").value === ""',
                timeout=8000,
            )
            btn.click()
            try:
                page.wait_for_selector("text=成功 0 / 失败 1", timeout=8000)
                check("失败 toast 含成功/失败计数", True)
            except Exception:
                check("失败 toast 含成功/失败计数", False, "未出现失败 toast")
            st, body = http("/api/notifications/test", "POST", token=admin_token)
            by = {c["channel"]: c for c in body.get("channels", [])}
            err = by.get("alert_webhook_url", {}).get("error") or ""
            check(
                "API 复核：坏地址 → status=error 且 error 含原因",
                st == 200 and by.get("alert_webhook_url", {}).get("status") == "error" and err,
                err[:80],
            )

            # ---------- 6. 不落站内通知 ----------
            st, body = http("/api/notifications", token=admin_token)
            check("全程不落站内通知（列表仍为空）", st == 200 and body.get("items") == [], str(body.get("items"))[:60])

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        receiver.shutdown()
        _kill_ports()
        for pth in (db_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
