#!/usr/bin/env python3
"""Run36-A E2E 冒烟：管理员强制下线（token 撤销 + 会话失效）——UI 踢人流程 + 被踢用户 401 跳登录。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口），结束清理进程与临时文件。
用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run36a.py

覆盖（验收标准逐条）：
1) API：管理员建普通用户 alice → alice 登录拿 token → 踢前 /api/auth/me 200；
2) UI（管理员）：用户管理页 alice 行出现「强制下线」按钮 → 点击弹二次确认
   「强制下线」→ 确认后 toast 成功 + 列表刷新；
3) API：被踢后 alice 旧 token 调任意 API 立即 401（detail 含「强制下线」）——
   token 未过期也失效；alice 重新登录新 token 正常；
4) UI（被踢用户）：alice 页面 reload 后自动跳登录页（client.ts 401 拦截：
   清 token + 回 #/login）；
5) API：alice 重登后站内通知存在 kind=system「账号会话已失效」；
6) 全程 0 JS 错误；结束清理（删除进程、预览配置与隔离库）。
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
# 端口可用环境变量覆盖（并行冒烟时避开其他 worker 占用的端口）
API_PORT = int(os.environ.get("E2E36A_API_PORT", "5300"))
WEB_PORT = int(os.environ.get("E2E36A_WEB_PORT", "8050"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run36A强制下线冒烟"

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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run36a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d36a-preview.config.ts"
    backend_proc = frontend_proc = None
    admin_token = ""
    alice_token = ""
    alice_id = 0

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
        env["DATASAIL_JWT_SECRET"] = f"run36a-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 建用户 + alice 登录 ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert admin_token, "登录失败"

        st, alice = api("/api/users", "POST", {"username": "alice", "password": "alice123456"}, admin_token)
        assert st == 201, (st, alice)
        alice_id = alice["id"]
        st, alice_login = api("/api/auth/login", "POST", {"username": "alice", "password": "alice123456"})
        alice_token = alice_login.get("access_token", "")
        check("API：建用户 alice + 登录拿 token", st == 200 and bool(alice_token), f"alice_id={alice_id}")
        st, me = api("/api/auth/me", token=alice_token)
        check("API：踢前 alice 旧 token 正常（200）", st == 200 and me.get("username") == "alice", str(st))

        # ---------- 2. UI 双上下文：管理员进用户管理页，alice 停在仪表盘 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            admin_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            alice_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            js_errors: list[str] = []
            page_errors: list[str] = []
            admin_page = admin_ctx.new_page()
            alice_page = alice_ctx.new_page()
            admin_page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            admin_page.on("pageerror", lambda e: page_errors.append(str(e)))
            alice_page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            alice_page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 管理员 → 用户管理页
            admin_page.goto(BASE + "/#/login")
            admin_page.wait_for_selector("input[type=password]", timeout=10000)
            admin_page.locator("input:not([type=password])").fill("admin")
            admin_page.locator("input[type=password]").fill("admin123")
            admin_page.click("button[type=submit], button:has-text('登录')")
            admin_page.wait_for_url("**/#/dashboard", timeout=10000)
            admin_page.goto(BASE + "/#/users")
            admin_page.wait_for_selector(f"[data-testid='btn-revoke-{alice_id}']", timeout=10000)
            check("UI：用户管理页 alice 行可见「强制下线」按钮", True)

            # alice → 仪表盘（先登录，踢人后用于验证 401 跳登录）
            alice_page.goto(BASE + "/#/login")
            alice_page.wait_for_selector("input[type=password]", timeout=10000)
            alice_page.locator("input:not([type=password])").fill("alice")
            alice_page.locator("input[type=password]").fill("alice123456")
            alice_page.click("button[type=submit], button:has-text('登录')")
            alice_page.wait_for_url("**/#/dashboard", timeout=10000)
            check("UI：alice 正常登录停在仪表盘", True)

            # ---------- 3. 管理员点击强制下线 → 二次确认 → toast ----------
            revoke_btn = admin_page.locator(f"[data-testid='btn-revoke-{alice_id}']")
            revoke_btn.scroll_into_view_if_needed()
            admin_page.locator(f"[data-testid='btn-revoke-{alice_id}']").hover()
            revoke_btn.click()
            dialog = admin_page.locator(".modal, [role=dialog]").last  # ConfirmDialog 走 Modal
            dialog.wait_for(state="visible", timeout=5000)
            dlg_text = dialog.inner_text()
            check("UI：弹出二次确认（含目标用户名与影响说明）",
                  "强制下线" in dlg_text and "alice" in dlg_text and "会话" in dlg_text, dlg_text[:100])
            dialog.locator("button:has-text('强制下线')").last.click()
            # toast 成功 + 列表刷新（弹窗关闭；toast 文案「已将「alice」强制下线，其全部登录会话已失效」）
            admin_page.locator("div.fixed.bottom-4.right-4", has_text="全部登录会话已失效").wait_for(
                state="visible", timeout=5000
            )
            toast_text = admin_page.locator("div.fixed.bottom-4.right-4").last.inner_text()
            check("UI：确认后 toast 成功（已强制下线）", "强制下线" in toast_text and "失效" in toast_text, toast_text[:100])

            # ---------- 4. 被踢用户 401 跳登录 ----------
            st, r401 = api("/api/auth/me", token=alice_token)
            check("API：被踢后旧 token 立即 401（未过期也失效）",
                  st == 401 and "强制下线" in str(r401.get("detail", "")), f"{st} {r401}")
            alice_page.reload(wait_until="domcontentloaded")
            alice_page.wait_for_url("**/#/login", timeout=10000)
            check("UI：被踢用户刷新后自动跳登录页（client.ts 401 拦截）", True)

            # ---------- 5. 重新登录恢复 + 站内通知 ----------
            st, alice_login2 = api("/api/auth/login", "POST", {"username": "alice", "password": "alice123456"})
            alice_token2 = alice_login2.get("access_token", "")
            st, me2 = api("/api/auth/me", token=alice_token2)
            check("API：重新登录新 token 正常（200）", st == 200 and me2.get("username") == "alice", str(st))
            st, notifs = api("/api/notifications", token=alice_token2)
            has_kick = any(
                n.get("kind") == "system" and n.get("title") == "账号会话已失效"
                for n in notifs.get("items", [])
            )
            check("API：被踢用户收到 kind=system 站内通知", st == 200 and has_kick, str(st))

            # 401 资源加载报错是被踢用户页面「故意」产生的（401 拦截 = 本功能验收点），
            # 其余 console error 一律判失败
            def _real_errors(errs: list[str]) -> list[str]:
                return [
                    e
                    for e in errs
                    if "ERR_CONNECTION_REFUSED" not in e
                    and "the server responded with a status of 401" not in e
                ]

            real_errors = _real_errors(js_errors)
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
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
