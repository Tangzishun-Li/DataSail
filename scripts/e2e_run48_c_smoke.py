#!/usr/bin/env python3
"""Run48-C 冒烟：改密/管理员重置后强制失效其他会话——旧 JWT 安全闭环。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5383/8133，Run47 段 5375-5378/8125-8128 已用，本轮用 5383+/8133+，
避开用户 :8000/:8777），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run48-C 验收）：
1) O4 首登改密适配：全新隔离库默认管理员 must_change_password=True，
   登录 → POST /api/me/password 清标志 → 当前 token 继续有效（Run48-C
   保留当前会话语义，冒烟同步验证「改密不掉线」）；
2) 本人改密强制下线其他设备：alice 两台设备登录 → token1 改密 →
   token2 立即 401（会话行已删）/ token1 仍 200 / 旧密码 401 / 新密码
   登录 200 / 「我的活跃会话」只剩当前+新登录行 / 审计 change_password
   detail.revoked_sessions=1；
3) 管理员重置密码全失效：alice 重新登录两台 → admin PATCH 重置 →
   两个旧 token 均 401（tv+1 同 revoke-sessions 语义）/ 新密码登录 200
   且 must_change_password=True（O4 重置不清标志）/ 审计 update detail
   revoked_sessions=2 且 changed 含 password；
4) 管理员自重置：自己的旧 token 立即 401 → 新密码重新登录恢复；
5) UI 零改动验证：设置页「安全」改密表单（run46d-* testid）提交 →
   toast「密码已修改，请使用新密码登录」→ 当前页面不跳登录（当前登录不失效）；
6) 全程 0 JS error / 0 pageerror；结束清理（进程 + 临时库含 wal/shm + 预览配置）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run48_c_smoke.py
（端口可用环境变量 E2E48C_API_PORT / E2E48C_WEB_PORT 覆盖）
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E48C_API_PORT", "5383"))
WEB_PORT = int(os.environ.get("E2E48C_WEB_PORT", "8133"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run48C 会话失效冒烟"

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


_our_pgids: list[int] = []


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


def _login(username: str, password: str) -> tuple[int, dict]:
    st, body = http("/api/auth/login", "POST", {"username": username, "password": password})
    return st, body


def _create_user(admin_token: str, username: str, password: str = "pass123456") -> dict:
    st, body = http(
        "/api/users", "POST",
        {"username": username, "password": password, "is_admin": False},
        admin_token,
    )
    assert st == 201, f"建号失败 {st} {body}"
    return body


def _backend_py(code: str, db_path: Path, secret: str) -> tuple[int, str]:
    """在 backend 目录、同一隔离库下跑一段后端代码（ORM 造数/置位）。"""
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["DATASAIL_JWT_SECRET"] = secret
    r = subprocess.run(
        [VENV_PY, "-c", code],
        cwd=ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    return r.returncode, r.stdout.strip() + r.stderr.strip()


# 置位 alice 的 O4 强制改密标志（模拟「管理员重置前标志为 True」的状态，
# 验证重置【不】清标志的 O4 语义）
_SET_MUST_CHANGE = r"""
from app import db as db_module
from app.models import User
db_module.configure("sqlite:///%(db)s")
with db_module.SessionLocal() as db:
    u = db.query(User).filter(User.username == "alice").first()
    u.must_change_password = True
    db.commit()
    print("flag_set")
"""


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run48c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d48c-preview.config.ts"

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
        for pth in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm")):
            if pth.exists():
                pth.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            f"    preview: {{\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run48c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 改密不掉线 ----------
        st, login = _login("admin", "admin123")
        check("O4 默认管理员首登 must_change_password=True", login.get("must_change_password") is True, str(login.get("must_change_password")))
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（清标志）", st2 == 200, str(raw2)[:80])
            # Run48-C：改密保留当前会话 → 原 token 不 401，无需重新登录
            st3, _ = http("/api/auth/me", token=admin_token)
            check("改密后当前 token 仍有效（会话保留不掉线）", st3 == 200)
            _, login2 = _login("admin", "admin123")
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # ---------- 2. 本人改密：其他设备 401 / 当前设备保留 ----------
        alice = _create_user(admin_token, "alice")
        st, t1 = _login("alice", "pass123456")
        token1 = t1["access_token"]
        st, t2 = _login("alice", "pass123456")
        token2 = t2["access_token"]
        check("alice 两台设备登录成功", bool(token1 and token2))
        check("改密前两个 token 均可访问 /me", http("/api/auth/me", token=token1)[0] == 200 and http("/api/auth/me", token=token2)[0] == 200)

        st, body = http("/api/me/password", "POST", {"old_password": "pass123456", "new_password": "alice123456"}, token1)
        check("alice 用 token1 改密成功", st == 200, str(body)[:80])
        st2, _ = http("/api/auth/me", token=token2)
        check("改密后 token2（其他设备）立即 401", st2 == 401)
        st3, _ = http("/api/auth/me", token=token1)
        check("改密后 token1（当前设备）仍 200", st3 == 200)
        st4, _ = _login("alice", "pass123456")
        check("改密后旧密码登录 401", st4 == 401)
        st5, body5 = _login("alice", "alice123456")
        check("改密后新密码登录 200", st5 == 200 and bool(body5.get("access_token")))
        new_tok = body5["access_token"]
        st6, sessions = http("/api/auth/sessions", token=new_tok)
        check(
            "活跃会话只剩当前+新登录（其他设备行已删）",
            st6 == 200 and isinstance(sessions, list) and len(sessions) == 2
            and any(s.get("current") for s in sessions),
            str(sessions)[:160],
        )
        st7, audits = http("/api/admin/audit-logs?action=change_password&resource=user", token=admin_token)
        detail = audits["items"][0]["detail"] if st7 == 200 and audits.get("items") else {}
        check("审计 change_password detail.revoked_sessions=1", detail.get("revoked_sessions") == 1, str(detail))

        # ---------- 3. 管理员重置密码：全部会话失效 ----------
        token_a = _login("alice", "alice123456")[1]["access_token"]
        token_b = _login("alice", "alice123456")[1]["access_token"]
        # 置位 alice 强制改密标志（O4 语义验证：重置【不】清标志）
        rc, out = _backend_py(_SET_MUST_CHANGE % {"db": db_path}, db_path, env.get("DATASAIL_JWT_SECRET", ""))
        check("ORM 置位 alice must_change_password=True", rc == 0 and "flag_set" in out, out[-120:])
        st, body = http(
            f"/api/users/{alice['id']}", "PATCH",
            {"password": "reset123456"},
            admin_token,
        )
        check("管理员重置 alice 密码 200", st == 200, str(body)[:80])
        st_a, _ = http("/api/auth/me", token=token_a)
        st_b, _ = http("/api/auth/me", token=token_b)
        check("重置后 alice 两个旧 token 均 401（tv+1 全失效）", st_a == 401 and st_b == 401)
        st, body2 = _login("alice", "reset123456")
        check(
            "重置后新密码登录 200 且 must_change_password=True（O4 不清标志）",
            st == 200 and body2.get("must_change_password") is True,
            str(body2.get("must_change_password")),
        )
        st, audits2 = http("/api/admin/audit-logs?action=update&resource=user", token=admin_token)
        hit = next(
            (i["detail"] for i in audits2.get("items", []) if i.get("resource_id") == alice["id"] and "password" in i["detail"].get("changed", [])),
            {},
        )
        # 重置时刻 alice 共 4 个会话行：§2 保留的当前会话 + 新登录 1 个 + 本节新登录 2 个
        check(
            "审计 update detail.revoked_sessions=4 且 changed 含 password",
            hit.get("revoked_sessions") == 4 and "password" in hit.get("changed", []),
            str(hit),
        )

        # ---------- 4. 管理员自重置：自己的旧 token 也失效 ----------
        st, me = http("/api/auth/me", token=admin_token)
        admin_id = me["id"]
        st, _ = http(f"/api/users/{admin_id}", "PATCH", {"password": "admin999888"}, admin_token)
        check("管理员重置自己密码 200", st == 200)
        st, _ = http("/api/auth/me", token=admin_token)
        check("自重置后旧 admin token 立即 401", st == 401)
        st, body3 = _login("admin", "admin999888")
        check("自重置后新密码重新登录 200", st == 200 and bool(body3.get("access_token")))
        admin_token = body3["access_token"]

        # ---------- 5. UI 零改动验证：设置页「安全」改密表单 ----------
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
            page.locator("input[type=password]").fill("admin999888")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + "/#/settings")
            page.wait_for_selector("text=安全", timeout=10000)
            page.click("text=安全")
            form = page.locator('[data-testid="run46d-change-password-form"]')
            form.wait_for(timeout=10000)
            check("设置页「安全」出现改密表单（前端零改动）", form.count() == 1)
            # 提示文案与 Run48-C 语义一致：修改成功后当前登录不失效
            page_text = form.inner_text()
            check("改密表单保留「修改成功后当前登录不失效」提示", "修改成功后当前登录不失效" in page_text)
            form.locator('input[placeholder="请输入当前密码"]').fill("admin999888")
            form.locator('[data-testid="run46d-new-password"]').fill("admin888777")
            form.locator('input[placeholder="再次输入新密码"]').fill("admin888777")
            form.locator('[data-testid="run46d-change-password-submit"]').click()
            try:
                page.wait_for_selector("text=密码已修改，请使用新密码登录", timeout=8000)
                check("UI 改密成功 toast「密码已修改，请使用新密码登录」", True)
            except Exception:
                check("UI 改密成功 toast「密码已修改，请使用新密码登录」", False, "未出现 toast")
            page.wait_for_timeout(800)
            check("改密后仍停留在设置页（当前登录不失效）", "/#/settings" in page.url or "settings" in page.url, page.url)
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
        for pth in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
