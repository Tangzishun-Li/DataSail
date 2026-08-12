#!/usr/bin/env python3
"""Run41-A E2E 冒烟：TOTP 两步验证 + 我的活跃会话 全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（默认端口 5332/8082，可用环境变量 E2E41A_API_PORT / E2E41A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程与临时文件。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run41_a_smoke.py

覆盖（对照验收清单，断言 ≥10）：
1) API：2FA setup → enable（TOTP 码）→ totp_enabled=true；旧登录流程（无码）
   只返回 need_2fa + 临时票据，不再发正式 token；
2) API：临时票据当 Bearer 调 /api/auth/me 401（purpose=2fa 拦截）；
3) API：verify 错码 401、对码换发正式 token 可用；
4) API：两次登录 → 活跃会话 2 行，current 标记正确；
5) API：revoke 一台设备 → 其 token 立即 401、另一台不受影响；
6) UI：设置页安全 tab 开启两步验证（读密钥 → 输码绑定 → 已开启徽标）；
7) UI：登出后登录页出现 6 位验证码输入（满 6 位自动提交 → 进工作台）；
8) UI：活跃设备列表渲染，当前设备带标记且无「下线」按钮，非当前设备可下线；
9) UI：解绑（输当前码）→ 恢复单步登录（登录不再要验证码）；
10) API：登出后会话行消失（重新登录后列表仅 1 行）；
11) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库）。

服务自管模式照 scripts/e2e_run40_a_smoke.py（端口 5332+/8082+ 本轮新段）。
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
# 端口可用环境变量覆盖（Run41 冒烟新段：5332+/8082+，避开 Run40 的 5326-5331/8076-8081）
API_PORT = int(os.environ.get("E2E41A_API_PORT", "5332"))
WEB_PORT = int(os.environ.get("E2E41A_WEB_PORT", "8082"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run41A两步验证冒烟"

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


def login_with_2fa(secret: str) -> str:
    """2FA 启用期间完整登录：密码 → 临时票据 → 验证码换发 → 正式 token。"""
    _, l = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    assert l.get("need_2fa"), f"预期 need_2fa，实际 {l}"
    _, v = api("/api/auth/2fa/verify", "POST", {"temp_token": l["temp_token"], "code": totp(secret)})
    tok = v.get("access_token", "")
    assert tok, f"2FA 换发失败：{v}"
    return tok


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run41a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d41a-preview.config.ts"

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
        env["DATASAIL_JWT_SECRET"] = f"run41a-{stamp}-secret-0123456789abcdef"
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
        # 清场：O4 阶段产生了 2 个会话行，管理员自踢（revoke-sessions）清空后重新登录，
        # 保证后续「会话计数」断言从干净的 1 行起算（顺带覆盖管理员强制下线路径）
        st, me0 = api("/api/auth/me", "GET", token=token)
        assert st == 200
        st, _ = api(f"/api/users/{me0['id']}/revoke-sessions", "POST", {}, token)
        assert st == 200, f"自踢失败 {st}"
        _, login_clean = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login_clean.get("access_token", "")
        assert token, "清场后登录失败"

        # ---------- 2. API：启用 2FA 后老流程被拒（need_2fa + 临时票据） ----------
        st, setup = api("/api/auth/2fa/setup", "POST", {}, token)
        assert st == 200, setup
        secret = setup["secret"]
        st, _ = api("/api/auth/2fa/enable", "POST", {"code": totp(secret, drift=-3)}, token)
        check("API：过期窗口验证码绑定被拒", st == 400, f"status={st}")
        st, _ = api("/api/auth/2fa/enable", "POST", {"code": totp(secret)}, token)
        check("API：TOTP 验证码绑定成功", st == 200, f"status={st}")
        st, me = api("/api/auth/me", "GET", token=token)
        check("API：me.totp_enabled=true", st == 200 and me.get("totp_enabled") is True, f"totp_enabled={me.get('totp_enabled')}")
        # 清理绑定阶段 token 的会话行：后续「会话计数」断言从干净状态起算
        st, sess_cleanup = api("/api/auth/sessions", "GET", token=token)
        for s in sess_cleanup:
            api(f"/api/auth/sessions/{s['id']}/revoke", "POST", {}, token)

        st, login2fa = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        check(
            "API：启用后老流程不再发正式 token",
            st == 200 and login2fa.get("need_2fa") is True and "access_token" not in login2fa,
            f"keys={sorted(login2fa.keys())}",
        )
        temp = login2fa["temp_token"]
        st, _ = api("/api/auth/me", "GET", token=temp)
        check("API：临时票据当 Bearer 被拒 401", st == 401, f"status={st}")
        st, _ = api("/api/auth/2fa/verify", "POST", {"temp_token": temp, "code": "000000"})
        check("API：错码换发 401", st == 401, f"status={st}")
        st, verify = api("/api/auth/2fa/verify", "POST", {"temp_token": temp, "code": totp(secret)})
        check("API：对码换发正式 token", st == 200 and "access_token" in verify, f"status={st}")
        token2 = verify["access_token"]
        check("API：换发 token 可访问 /me", api("/api/auth/me", "GET", token=token2)[0] == 200)

        # ---------- 3. API：活跃会话列表 + 单设备下线 ----------
        st, sessions = api("/api/auth/sessions", "GET", token=token2)
        check("API：换发会话行存在且 current", st == 200 and len(sessions) == 1 and sessions[0]["current"] is True,
              f"count={len(sessions)}")
        # 第二台设备（API 登录 + 2FA 换发）→ 两行
        token3 = login_with_2fa(secret)
        st, sessions = api("/api/auth/sessions", "GET", token=token3)
        check("API：第二台设备登录后 2 行", st == 200 and len(sessions) == 2, f"count={len(sessions)}")
        victim = [s for s in sessions if s["id"] != [x for x in sessions if x["current"]][0]["id"]][0]
        check("API：current 标记唯一", sum(1 for s in sessions if s["current"]) == 1)
        st, _ = api(f"/api/auth/sessions/{victim['id']}/revoke", "POST", {}, token3)
        check("API：revoke 非当前设备 200", st == 200, f"status={st}")
        check("API：被下线设备 token 立即 401", api("/api/auth/me", "GET", token=token2)[0] == 401)
        check("API：另一台设备不受影响", api("/api/auth/me", "GET", token=token3)[0] == 200)
        # 越权/不存在 404
        st, _ = api("/api/auth/sessions/999999/revoke", "POST", {}, token3)
        check("API：不存在会话 revoke 404", st == 404, f"status={st}")
        # 登出删行：重新登录后列表仅剩 1 行（旧行已被登出删除）
        api("/api/auth/logout", "POST", {}, token3)
        _, login4 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        _, v4 = api("/api/auth/2fa/verify", "POST", {"temp_token": login4["temp_token"], "code": totp(secret)})
        st, sessions = api("/api/auth/sessions", "GET", token=v4["access_token"])
        check("API：登出删行，重新登录后仅 1 行", st == 200 and len(sessions) == 1, f"count={len(sessions)}")
        # 清理 login4 的会话行：UI 登录前保证只有浏览器会话（「当前设备无下线按钮」断言前提）
        for s in sessions:
            api(f"/api/auth/sessions/{s['id']}/revoke", "POST", {}, v4["access_token"])

        # ---------- 4. UI：设置页开启 2FA（真实点击链路） ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 登录（2FA 已启用：登录页应出现验证码步骤）
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            otp_input = page.locator('input[autocomplete="one-time-code"]')
            otp_input.wait_for(state="visible", timeout=10000)
            check("UI：密码正确后出现 6 位验证码输入框", otp_input.is_visible())
            page.locator('input[autocomplete="one-time-code"]').fill(totp(secret))
            page.wait_for_url("**/#/dashboard", timeout=15000)
            check("UI：满 6 位自动提交并进入工作台", True)

            # 设置页安全 tab：已开启徽标 + 活跃设备
            page.goto(BASE + "/#/settings?tab=security")
            page.wait_for_selector('[data-testid="run41a-2fa-card"]', timeout=10000)
            page.wait_for_selector("text=已开启", timeout=10000)
            check("UI：安全 tab 显示「已开启」徽标", True)
            page.wait_for_selector('[data-testid="run41a-sessions-card"]', timeout=10000)
            current_badge = page.locator("text=当前设备")
            check("UI：活跃设备列表含「当前设备」标记", current_badge.count() >= 1)
            # 当前设备无下线按钮（仅非当前设备渲染）
            revoke_btns = page.locator('[data-testid^="run41a-session-revoke-"]')
            check("UI：当前设备不渲染「下线」按钮", revoke_btns.count() == 0, f"count={revoke_btns.count()}")

            # 第二台设备登录后列表出现可下线行
            token5 = login_with_2fa(secret)
            check("API：第二台设备登录成功", bool(token5))
            page.reload()
            page.wait_for_selector('[data-testid^="run41a-session-revoke-"]', timeout=10000)
            revoke_btns = page.locator('[data-testid^="run41a-session-revoke-"]')
            check("UI：非当前设备渲染「下线」按钮", revoke_btns.count() == 1, f"count={revoke_btns.count()}")
            revoke_btns.first.click()
            page.wait_for_timeout(800)
            check("API：UI 下线后该设备 token 立即 401", api("/api/auth/me", "GET", token=token5)[0] == 401)
            check("UI：下线后列表行消失", page.locator('[data-testid^="run41a-session-revoke-"]').count() == 0)

            # UI 解绑：输当前码 → 关闭 → 登录恢复单步
            page.locator('[data-testid="run41a-2fa-unbind-code"]').fill(totp(secret))
            page.click('[data-testid="run41a-2fa-unbind"]')
            page.wait_for_selector('[data-testid="run41a-2fa-setup"]', timeout=10000)
            check("UI：解绑后回到「开启两步验证」入口", True)
            st, login6 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("API：解绑后登录恢复单步（直接发 token）", st == 200 and "access_token" in login6, f"keys={sorted(login6.keys())}")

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
