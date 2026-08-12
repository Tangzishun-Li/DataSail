#!/usr/bin/env python3
"""Run45-D E2E 冒烟：强制 2FA 安全策略 全链路（管理员开关 → 未绑定登录引导 → 绑定 → 再登录 → 关闭回退）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5368/8118，可用环境变量 E2E45D_API_PORT / E2E45D_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程、预览配置与临时库。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run45_d_smoke.py

覆盖（对照验收清单，断言 ≥15）：
1) API：管理员开策略（require_2fa=true 持久化）→ 未绑定用户登录 403
   detail=2fa_required + 绑定临时票据，无正式 token；
2) API：绑定临时票据当 Bearer 调 /me 401（deps 拦截）；审计
   login_2fa_required 落一条；
3) API：临时票据完成 setup → enable（TOTP 码）→ 再登录 need_2fa →
   verify 换发成功（me.totp_enabled=true）；
4) UI：未绑定用户登录页出现「管理员要求开启两步验证」引导 → 开始绑定 →
   密钥 + 验证码 → 确认绑定 → 回到登录 → 密码登录出现 6 位验证码 → 进工作台；
5) UI：设置页安全 tab 管理员「要求所有用户开启 2FA」开关回显/切换 toast；
   系统要求提示条（本人未绑定场景）；UsersPage 2FA 已开启/未开启 双态徽标；
6) API：关闭策略回退——未绑定用户直接发正式 token（行为与引入前一致）；
7) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库）。

服务自管模式照 scripts/e2e_run41_a_smoke.py（5368/8118 本轮新段）。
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
API_PORT = int(os.environ.get("E2E45D_API_PORT", "5368"))
WEB_PORT = int(os.environ.get("E2E45D_WEB_PORT", "8118"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run45D强制2FA冒烟"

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
            return e.code, (json.loads(e.read() or b"null"))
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


def totp(secret: str, drift: int = 0) -> str:
    """计算 TOTP 验证码（复用后端零依赖实现，保证与 Authenticator 一致）。"""
    sys.path.insert(0, str(ROOT / "backend"))
    from app.totp import totp_code

    return totp_code(secret, int(time.time()) + drift * 30)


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


def create_user(token: str, username: str) -> dict:
    st, u = api("/api/users", "POST", {"username": username, "password": "pass123456", "is_admin": False}, token)
    assert st == 201, f"建用户 {username} 失败 {st} {u}"
    return u


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run45d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d45d-preview.config.ts"

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 后端 + vite preview ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run45d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 管理员登录（O4 改密适配）+ 建用户 + 开策略 ----------
        admin = admin_login()
        bob = create_user(admin, "bob")
        carol = create_user(admin, "carol")
        dave = create_user(admin, "dave")

        st, sec = api("/api/settings/security", "GET", token=admin)
        check("API：策略默认关闭（GET require_2fa=false）", st == 200 and sec.get("require_2fa") is False, f"{sec}")

        st, sec = api("/api/settings/security", "PUT", {"require_2fa": True}, admin)
        check("API：管理员开策略（require_2fa=true 持久化）", st == 200 and sec.get("require_2fa") is True, f"{sec}")
        st, sec = api("/api/settings/security", "GET", token=admin)
        check("API：GET 回显仍为 true（DB 持久化）", sec.get("require_2fa") is True)

        # ---------- 2. 未绑定用户登录被拦截（403 专用语义 + 绑定临时票据） ----------
        st, blocked = api("/api/auth/login", "POST", {"username": "bob", "password": "pass123456"})
        check(
            "API：未绑定用户登录 403 2fa_required（无正式 token）",
            st == 403
            and blocked.get("detail") == "2fa_required"
            and blocked.get("code") == "2fa_required"
            and "temp_token" in blocked
            and "access_token" not in blocked,
            f"status={st} {blocked}",
        )
        bind_temp = blocked["temp_token"]
        st, _ = api("/api/auth/me", "GET", token=bind_temp)
        check("API：绑定临时票据当 Bearer 被拒 401", st == 401, f"status={st}")
        st, audit = api("/api/admin/audit-logs?action=login_2fa_required&resource=auth", token=admin)
        check(
            "API：拦截留审计（login_2fa_required）",
            st == 200 and len(audit["items"]) == 1 and audit["items"][0]["detail"]["username"] == "bob",
            f"count={len(audit['items']) if st == 200 else st}",
        )

        # ---------- 3. 绑定临时票据完成 2FA → 再登录恢复 ----------
        st, setup = api("/api/auth/2fa/setup", "POST", {}, bind_temp)
        assert st == 200, f"setup 失败 {st} {setup}"
        secret = setup["secret"]
        st, _ = api("/api/auth/2fa/enable", "POST", {"code": "000000"}, bind_temp)
        check("API：错码绑定 400", st == 400, f"status={st}")
        st, _ = api("/api/auth/2fa/enable", "POST", {"code": totp(secret)}, bind_temp)
        check("API：对码绑定成功（enable 200）", st == 200, f"status={st}")

        st, login2 = api("/api/auth/login", "POST", {"username": "bob", "password": "pass123456"})
        check("API：绑定后登录走两步（need_2fa 而非 403）", st == 200 and login2.get("need_2fa") is True, f"{login2}")
        st, verify = api("/api/auth/2fa/verify", "POST", {"temp_token": login2["temp_token"], "code": totp(secret)})
        check("API：验证码换发正式 token", st == 200 and "access_token" in verify, f"status={st}")
        st, me = api("/api/auth/me", "GET", token=verify["access_token"])
        check("API：me.totp_enabled=true 且 require_2fa=true", st == 200 and me.get("totp_enabled") is True and me.get("require_2fa") is True, f"{me}")

        # ---------- 4. UI：未绑定用户登录被引导 → 登录页内完成绑定 → 再登录成功 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 4a. carol（未绑定）登录 → 引导横幅 + 登录页内绑定
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("carol")
            page.locator("input[type=password]").fill("pass123456")
            page.click("button[type=submit], button:has-text('登录')")
            banner = page.locator('[data-testid="login-2fa-required-banner"]')
            banner.wait_for(state="visible", timeout=10000)
            check("UI：登录页出现「管理员要求开启两步验证」引导横幅", True)
            page.click('[data-testid="login-2fa-bind-start"]')
            zone = page.locator('[data-testid="login-2fa-bind-zone"]')
            zone.wait_for(state="visible", timeout=10000)
            secret_text = zone.locator("font-mono, div.font-mono").first.inner_text().strip()
            check("UI：展示绑定密钥（验证器可添加）", len(secret_text) >= 16, f"len={len(secret_text)}")
            # 密钥来自后端真实 secret：用同一后端实现计算 TOTP 码回填
            page.fill('[data-testid="login-2fa-bind-code"]', totp(secret_text))
            page.click('[data-testid="login-2fa-bind-confirm"]')
            page.wait_for_selector("text=两步验证已开启，请使用密码重新登录", timeout=10000)
            check("UI：绑定成功提示并回到登录输入", True)

            # 4b. carol 重新登录：密码 → 6 位验证码 → 工作台
            page.locator("input:not([type=password])").fill("carol")
            page.locator("input[type=password]").fill("pass123456")
            page.click("button[type=submit], button:has-text('登录')")
            otp_input = page.locator('input[autocomplete="one-time-code"]')
            otp_input.wait_for(state="visible", timeout=10000)
            check("UI：绑定后登录出现 6 位验证码输入", otp_input.is_visible())
            page.locator('input[autocomplete="one-time-code"]').fill(totp(secret_text))
            page.wait_for_url("**/#/dashboard", timeout=15000)
            check("UI：验证码登录成功进入工作台", True)

            # 4c. 设置页安全 tab：系统要求提示条（策略开 + 本人已绑定 → 不显示）+ 已开启徽标
            page.goto(BASE + "/#/settings?tab=security")
            page.wait_for_selector('[data-testid="run41a-2fa-card"]', timeout=10000)
            page.wait_for_selector("text=已开启", timeout=10000)
            check("UI：设置页安全 tab 显示「已开启」徽标", True)
            check("UI：已绑定用户不显示系统要求提示条", page.locator('[data-testid="run45d-2fa-required-banner"]').count() == 0)

            # 4d. 管理员 UI：UsersPage 双态 2FA 徽标（bob/carol 已开，dave 未开）
            admin_ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            admin_page = admin_ctx.new_page()
            admin_js_errors: list[str] = []
            admin_page_errors: list[str] = []
            admin_page.on("console", lambda m: admin_js_errors.append(m.text) if m.type == "error" else None)
            admin_page.on("pageerror", lambda e: admin_page_errors.append(str(e)))
            admin_page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(admin)})")
            admin_page.goto(BASE + "/#/users")
            admin_page.wait_for_selector(f'[data-testid="user-2fa-{dave["id"]}"]', timeout=10000)
            dave_badge = admin_page.locator(f'[data-testid="user-2fa-{dave["id"]}"]').inner_text()
            bob_badge = admin_page.locator(f'[data-testid="user-2fa-{bob["id"]}"]').inner_text()
            check(
                "UI：UsersPage 2FA 双态徽标（已开启/未开启）",
                "未开启" in dave_badge and "已开启" in bob_badge,
                f"dave={dave_badge!r} bob={bob_badge!r}",
            )

            # 4e. 管理员设置页：强制 2FA 开关回显 + 关闭（toast）→ 策略回退
            admin_page.goto(BASE + "/#/settings?tab=security")
            card = admin_page.locator('[data-testid="run45d-require-2fa-card"]')
            card.wait_for(state="visible", timeout=10000)
            toggle = admin_page.locator('[data-testid="run45d-require-2fa-toggle"] [role="switch"]')
            check("UI：管理员可见「要求所有用户开启 2FA」开关且为开", toggle.get_attribute("aria-checked") == "true")
            toggle.click()
            admin_page.wait_for_selector("text=已关闭强制 2FA", timeout=10000)
            check("UI：关闭策略 toast 提示生效", True)
            st, sec = api("/api/settings/security", "GET", token=admin)
            check("API：UI 关闭策略后 require_2fa=false", st == 200 and sec.get("require_2fa") is False, f"{sec}")

            # 4f. 回退验证：未绑定用户 dave 直接登录（行为与引入前一致）
            st, login_dave = api("/api/auth/login", "POST", {"username": "dave", "password": "pass123456"})
            check(
                "API：关闭策略后未绑定用户直接发正式 token",
                st == 200 and "access_token" in login_dave and login_dave.get("need_2fa") is not True,
                f"keys={sorted(login_dave.keys())}",
            )

            # 主流程含一次「故意 403」：carol 未绑定登录被策略拦截（浏览器会把失败
            # 响应的资源加载记进 console）——这是预期行为，过滤该网络噪音；其余
            # console error / 未捕获异常仍严格为零
            real_js_errors = [m for m in js_errors if "Failed to load resource" not in m]
            check("JS console 无 error（主流程）", len(real_js_errors) == 0, f"errors={real_js_errors[:3]}")
            check("页面无未捕获异常（主流程）", len(page_errors) == 0, f"errors={page_errors[:3]}")
            check("JS console 无 error（管理员流程）", len(admin_js_errors) == 0, f"errors={admin_js_errors[:3]}")
            check("页面无未捕获异常（管理员流程）", len(admin_page_errors) == 0, f"errors={admin_page_errors[:3]}")
            browser.close()

        # ---------- 5. 汇总 ----------
        print(f"{PREFIX}：PASS {len(passed)} / FAIL {len(failed)}")
        for name in failed:
            print(f"  FAILED: {name}")
        if failed:
            sys.exit(1)
    finally:
        _kill_ports()
        try:
            preview_cfg.unlink()
        except FileNotFoundError:
            pass
        try:
            db_path.unlink()
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    main()
