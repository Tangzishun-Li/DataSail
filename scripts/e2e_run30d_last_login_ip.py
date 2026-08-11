#!/usr/bin/env python3
"""Run30-D E2E 冒烟：用户列表「最近登录」列下方小字展示登录来源 IP（NULL 显示「—」）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口；被占用时退出码 2，绝不误杀其他进程），
结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run30d_last_login_ip.py

覆盖（验收标准逐条，断言 ≥12）：
1) API：登录带 X-Forwarded-For → 用户 last_login_ip 落库 + /api/users 透出（UserOut）；
2) API：两次登录不同来源 IP → last_login_ip 更新为最近一次；
3) API：登录失败（错密码）不更新 last_login_ip；新建用户 last_login_ip 为 null；
4) UI：从未登录用户行「最近登录」列显示灰色「从未登录」+ IP 小字「—」；
5) UI：登录后该用户行 IP 小字显示来源 IP（run30d-last-login-ip-{id}）；
6) O4 首登改密适配（must_change_password 清标志）；全程 0 JS 错误；
   结束清理（删除进程、预览配置与隔离库）。
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
BASE = "http://127.0.0.1:8050"
API = "http://127.0.0.1:5300"
PORTS = (5300, 8050)

PREFIX = "Run30D登录IP冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", xff: str | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if xff:
        req.add_header("X-Forwarded-For", xff)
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
    """清理本脚本自起的进程组；兜底扫端口（启动前已确认空闲，残留只可能是本脚本孤儿）。"""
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
    db_path = Path(f"/tmp/datasail_run30d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d30d-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""
    never_user = login_user = None

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 全新后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()

        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            "    port: 8050,\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            "      '/api': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
            "      '/share': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run30d-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = "http://127.0.0.1:5300"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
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
        check("自管服务就绪（后端 5300 + 前端 8050）", _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配（新建库默认 must_change_password=True） ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # ---------- 2. API：登录来源 IP 打点（X-Forwarded-For 模拟反代） ----------
        # 2a. 首次登录来源 A
        st, login_a = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"}, xff="203.0.113.7")
        assert st == 200, login_a
        st, users = api("/api/users", token=token)
        admin = next(u for u in users if u["username"] == "admin")
        check("API：登录成功（来源 A）→ /api/users 透出 last_login_ip", st == 200 and admin.get("last_login_ip") == "203.0.113.7", str(admin.get("last_login_ip")))
        # 2b. 二次登录来源 B → 更新
        st, _ = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"}, xff="198.51.100.9")
        assert st == 200
        st, users = api("/api/users", token=token)
        admin = next(u for u in users if u["username"] == "admin")
        check("API：两次登录不同来源 → last_login_ip 更新为最近一次", st == 200 and admin.get("last_login_ip") == "198.51.100.9", str(admin.get("last_login_ip")))
        # 2c. 登录失败（错密码，来源 C）→ 不更新
        st, _ = api("/api/auth/login", "POST", {"username": "admin", "password": "wrong"}, xff="192.0.2.55")
        assert st == 401
        st, users = api("/api/users", token=token)
        admin = next(u for u in users if u["username"] == "admin")
        check("API：登录失败不更新 last_login_ip（仍为来源 B）", st == 200 and admin.get("last_login_ip") == "198.51.100.9", str(admin.get("last_login_ip")))
        # 2d. 直查隔离库确认落库
        with sqlite3.connect(db_path) as conn:
            row = conn.execute("SELECT last_login_ip FROM users WHERE username='admin'").fetchone()
        check("DB：users.last_login_ip 落库 = 来源 B", row and row[0] == "198.51.100.9", str(row))

        # ---------- 3. API：新建用户 last_login_ip 为 null（从未登录） ----------
        stamp2 = str(int(time.time()))
        never_name = f"run30d_never_{stamp2}"
        login_name = f"run30d_login_{stamp2}"
        st, r = api("/api/users", "POST", {"username": never_name, "password": "pass123456", "is_admin": False}, token)
        assert st == 201, r
        never_user = r["id"]
        check("API：新建用户「从未登录」last_login_ip 为 null", r.get("last_login_ip") is None, str(r.get("last_login_ip")))
        st, r = api("/api/users", "POST", {"username": login_name, "password": "pass123456", "is_admin": False}, token)
        assert st == 201, r
        login_user = r["id"]
        check("API：新建用户「将登录」last_login_ip 为 null", r.get("last_login_ip") is None, str(r.get("last_login_ip")))

        # 该用户从来源 C 登录一次 → IP 落库
        st, r = api("/api/auth/login", "POST", {"username": login_name, "password": "pass123456"}, xff="192.0.2.55")
        assert st == 200, r
        st, users = api("/api/users", token=token)
        lu = next(u for u in users if u["id"] == login_user)
        check("API：用户登录（来源 C）→ last_login_ip = 192.0.2.55", st == 200 and lu.get("last_login_ip") == "192.0.2.55", str(lu.get("last_login_ip")))

        # ---------- 4. UI：最近登录列时间下方小字展示 IP，NULL 显示「—」 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # UI 登录（无 XFF → 直连 127.0.0.1）
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/users")
            page.wait_for_url("**/#/users", timeout=10000)
            page.wait_for_selector('[data-testid="run29c-sort-last-login"]', timeout=15000)

            # admin 行：时间下方小字 IP = 127.0.0.1（UI 登录直连来源）
            admin_ip = page.locator('[data-testid="run30d-last-login-ip-1"]')
            admin_ip.wait_for(state="visible", timeout=10000)
            check("UI：admin 行 IP 小字显示 127.0.0.1（UI 登录直连来源）", admin_ip.inner_text().strip() == "127.0.0.1", admin_ip.inner_text().strip())
            admin_title = admin_ip.get_attribute("title") or ""
            check("UI：admin 行 IP 小字 title 为「登录来源 IP：…」", admin_title == "登录来源 IP：127.0.0.1", admin_title)

            # 从未登录用户行：时间显示「从未登录」+ IP 小字「—」（inner_text 两行，首行为时间文案）
            never_cell = page.locator(f'[data-testid="run29c-last-login-{never_user}"]')
            never_cell.wait_for(state="visible", timeout=10000)
            check("UI：从未登录用户行显示「从未登录」", never_cell.inner_text().strip().split("\n")[0] == "从未登录", never_cell.inner_text().strip())
            never_ip = page.locator(f'[data-testid="run30d-last-login-ip-{never_user}"]')
            check("UI：从未登录用户行 IP 小字显示「—」", never_ip.inner_text().strip() == "—", never_ip.inner_text().strip())
            check("UI：从未登录用户行 IP 小字 title 提示未记录", never_ip.get_attribute("title") == "从未记录登录 IP", never_ip.get_attribute("title") or "")

            # 已登录用户行：时间下方小字显示来源 IP（192.0.2.55）
            login_cell = page.locator(f'[data-testid="run29c-last-login-{login_user}"]')
            login_cell.wait_for(state="visible", timeout=10000)
            check("UI：已登录用户行显示相对时间（非从未登录）", "从未登录" not in login_cell.inner_text().strip(), login_cell.inner_text().strip())
            login_ip = page.locator(f'[data-testid="run30d-last-login-ip-{login_user}"]')
            check("UI：已登录用户行 IP 小字显示 192.0.2.55", login_ip.inner_text().strip() == "192.0.2.55", login_ip.inner_text().strip())

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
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
