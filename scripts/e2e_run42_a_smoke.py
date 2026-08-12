#!/usr/bin/env python3
"""Run42-A E2E 冒烟：管理员清除两步验证（reset-2fa）全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（默认端口 5340/8090，可用环境变量 E2E42A_API_PORT / E2E42A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程与临时文件。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run42_a_smoke.py

覆盖（对照验收清单，断言 ≥12）：
1) API：管理员建 alice → alice 绑定 2FA → 登录走两步（need_2fa）→ 换发旧 token；
2) UI：用户管理页 alice 行显示 2FA 徽标 + 「重置两步验证」按钮（仅已开启 2FA 渲染）；
3) UI：弹窗二次确认——不输/输错用户名时确认键禁用，输对后可用；
4) UI：确认后 toast「已重置…」+ 列表刷新（按钮随 2FA 关闭消失）；
5) API：重置后 alice 登录恢复单步（直接发正式 token，无 need_2fa）；
6) API：旧会话 token 立即 401（会话行已清）；
7) API：审计 action=reset_2fa 落库，detail 含目标 username + was_enabled=true；
8) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库）。

服务自管模式照 scripts/e2e_run41_a_smoke.py（本轮新段端口 5340+/8090+，
避开 Run41 的 5332-5337/8082-8087）。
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
# 端口可用环境变量覆盖（Run42 冒烟新段：5340+/8090+，避开 Run41 的 5332-5337/8082-8087）
API_PORT = int(os.environ.get("E2E42A_API_PORT", "5340"))
WEB_PORT = int(os.environ.get("E2E42A_WEB_PORT", "8090"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run42A重置两步验证冒烟"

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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run42a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d42a-preview.config.ts"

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
        env["DATASAIL_JWT_SECRET"] = f"run42a-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 管理员清场 ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        if login.get("must_change_password"):
            api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            token = login2.get("access_token", "")
        assert token, "登录失败"
        # 清场：O4 阶段产生多余会话行，管理员自踢后重新登录，保证后续断言基线干净
        st, me0 = api("/api/auth/me", "GET", token=token)
        assert st == 200
        st, _ = api(f"/api/users/{me0['id']}/revoke-sessions", "POST", {}, token)
        assert st == 200, f"自踢失败 {st}"
        _, login_clean = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login_clean.get("access_token", "")
        assert token, "清场后登录失败"

        # ---------- 2. API 准备：alice 建号 + 绑定 2FA + 登录走两步 ----------
        st, alice = api("/api/users", "POST", {"username": "alice", "password": "pass123456", "is_admin": False}, token)
        assert st == 201, alice
        alice_id = alice["id"]
        st, alice_login = api("/api/auth/login", "POST", {"username": "alice", "password": "pass123456"})
        alice_tok = alice_login.get("access_token", "")
        assert alice_tok, f"alice 首登失败 {alice_login}"
        st, setup = api("/api/auth/2fa/setup", "POST", {}, alice_tok)
        assert st == 200, setup
        secret = setup["secret"]
        st, _ = api("/api/auth/2fa/enable", "POST", {"code": totp(secret)}, alice_tok)
        check("API：alice 绑定 2FA 成功", st == 200, f"status={st}")
        # 绑定后登录需两步 → 换发一个「旧正式 token」（会话行存在，重置后应 401）
        st, need = api("/api/auth/login", "POST", {"username": "alice", "password": "pass123456"})
        check("API：启用后 alice 登录 need_2fa", st == 200 and need.get("need_2fa") is True, f"keys={sorted(need.keys())}")
        st, verify = api("/api/auth/2fa/verify", "POST", {"temp_token": need["temp_token"], "code": totp(secret)})
        old_tok = verify.get("access_token", "")
        assert old_tok, f"换发失败 {verify}"
        check("API：换发的旧正式 token 可用", api("/api/auth/me", "GET", token=old_tok)[0] == 200)

        # ---------- 3. UI：用户管理页重置两步验证（真实点击链路） ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 管理员 UI 登录（admin 无 2FA，单步）
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=15000)
            check("UI：管理员登录进入工作台", True)

            # 用户管理页：alice 行 2FA 徽标 + 重置按钮
            page.goto(BASE + "/#/users")
            btn = page.locator(f'[data-testid="btn-reset-2fa-{alice_id}"]')
            btn.wait_for(state="visible", timeout=10000)
            check("UI：alice 行渲染「重置两步验证」按钮", btn.is_visible())
            check("UI：alice 行 2FA 徽标可见", page.locator("text=2FA").count() >= 1)

            # 弹窗二次确认：不输 → 禁用；输错 → 禁用；输对 → 可用
            btn.click()
            confirm_btn = page.locator('[data-testid="btn-reset-2fa-confirm"]')
            confirm_btn.wait_for(state="visible", timeout=10000)
            check("UI：确认键初始禁用（未输入用户名）", confirm_btn.is_disabled())
            page.fill('[data-testid="reset-2fa-confirm-input"]', "bob")
            check("UI：输错用户名仍禁用", confirm_btn.is_disabled())
            page.fill('[data-testid="reset-2fa-confirm-input"]', "alice")
            check("UI：输入目标用户名后确认键可用", not confirm_btn.is_disabled())

            # 确认 → toast + 列表刷新（2FA 关闭 → 按钮消失）
            confirm_btn.click()
            page.get_by_text("已重置「alice」的两步验证").wait_for(timeout=10000)
            check("UI：重置成功 toast 出现", True)
            page.wait_for_selector(f'[data-testid="btn-reset-2fa-{alice_id}"]', state="detached", timeout=10000)
            check("UI：列表刷新后重置按钮消失（2FA 已关闭）", True)
            browser.close()

        # ---------- 4. API 结果验证：单步登录 + 旧 token 401 + 审计 ----------
        st, relogin = api("/api/auth/login", "POST", {"username": "alice", "password": "pass123456"})
        check(
            "API：重置后 alice 登录恢复单步（直接发正式 token）",
            st == 200 and "access_token" in relogin and relogin.get("need_2fa") is not True,
            f"keys={sorted(relogin.keys())}",
        )
        check("API：重置前签发的旧 token 立即 401", api("/api/auth/me", "GET", token=old_tok)[0] == 401)
        st, audit = api("/api/admin/audit-logs?action=reset_2fa&resource=user", "GET", token=token)
        items = audit.get("items", [])
        ok_audit = st == 200 and len(items) == 1 and items[0]["detail"].get("username") == "alice" \
            and items[0]["detail"].get("was_enabled") is True
        check("API：审计 action=reset_2fa 落库（目标 alice + was_enabled）", ok_audit, f"items={len(items)}")

        check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
        check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")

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
