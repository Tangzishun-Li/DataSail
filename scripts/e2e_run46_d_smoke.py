#!/usr/bin/env python3
"""Run46-D E2E 冒烟：密码复杂度策略 全链路（管理员配置 → 各入口统一校验 → 前端动态提示 → 关闭回落）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5373/8123，可用环境变量 E2E46D_API_PORT / E2E46D_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程、预览配置与临时库
（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run46_d_smoke.py

覆盖（对照验收清单，断言 ≥15）：
1) API：默认策略（GET /api/settings/security：password_min_length=8 /
   password_require_complex=false）；管理员调 min_length=10 → 9 位建号 422
   （detail「密码至少 10 位」）/ 10 位成功；
2) API：开复杂度 → 2 类字符（小写+数字）建号 422（复杂文案）/ 3 类成功；
3) API：各入口一致性——改密（弱 422 / 强 200）、管理员重置（弱 422 / 强 200）、
   批量导入（显式弱密码行失败 / 显式强密码行成功 / 生成的一次性密码豁免复杂度
   且 must_change_password=true）；
4) API：普通用户 /auth/me 回显当前策略（改密页动态提示数据源）；
5) API：策略变更走既有 update/setting 审计（values 含 password_min_length）；
6) UI：设置页安全 tab 管理员「密码复杂度策略」卡（最小长度输入回显 10 +
   复杂开关开状态）；改密表单新密码 7 位即时红字 + 提交禁用 → 强密码提交成功
   （登录验证新密码）；UsersPage 建号表单红字 + 重置弹窗红字；
7) UI：关闭复杂开关（toast）→ API 回落验证（2 类密码建号恢复，行为与引入前一致）；
8) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库含 wal/shm）。

服务自管模式照 scripts/e2e_run45_d_smoke.py（5373/8123 本轮新段；wal/shm 一并清理）。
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
API_PORT = int(os.environ.get("E2E46D_API_PORT", "5373"))
WEB_PORT = int(os.environ.get("E2E46D_WEB_PORT", "8123"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run46D密码策略冒烟"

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


def create_user(token: str, username: str, password: str = "pass123456") -> dict:
    st, u = api("/api/users", "POST", {"username": username, "password": password, "is_admin": False}, token)
    assert st == 201, f"建用户 {username} 失败 {st} {u}"
    return u


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run46d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d46d-preview.config.ts"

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
        env["DATASAIL_JWT_SECRET"] = f"run46d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 管理员登录（O4 改密适配）+ 默认策略 ----------
        admin = admin_login()
        st, sec = api("/api/settings/security", "GET", token=admin)
        check(
            "API：默认策略（min=8 / complex=false）",
            st == 200 and sec.get("password_min_length") == 8 and sec.get("password_require_complex") is False,
            f"{sec}",
        )

        # ---------- 2. 最小长度生效（调 10 → 9 位拒绝 / 10 位成功） ----------
        st, sec = api("/api/settings/security", "PUT", {"password_min_length": 10}, admin)
        check("API：最小长度调 10（回显持久化）", st == 200 and sec.get("password_min_length") == 10, f"{sec}")
        st, body = api("/api/users", "POST", {"username": "nine", "password": "abcdefghi", "is_admin": False}, admin)
        check("API：9 位建号 422（密码至少 10 位）", st == 422 and body.get("detail") == "密码至少 10 位", f"{body}")
        st, body = api("/api/users", "POST", {"username": "ten", "password": "abcdefghij", "is_admin": False}, admin)
        check("API：10 位建号成功", st == 201, f"status={st} {body}")

        # ---------- 3. 复杂度开启（四类至少 3 类） ----------
        st, sec = api("/api/settings/security", "PUT", {"password_require_complex": True}, admin)
        check("API：开启复杂度（回显持久化）", st == 200 and sec.get("password_require_complex") is True, f"{sec}")
        st, body = api("/api/users", "POST", {"username": "two", "password": "abcdefgh12", "is_admin": False}, admin)
        check(
            "API：2 类字符（小写+数字）建号 422",
            st == 422 and body.get("detail") == "密码需包含大写字母、小写字母、数字、符号中的至少 3 类",
            f"{body}",
        )
        st, body = api("/api/users", "POST", {"username": "three", "password": "Abcdefgh12", "is_admin": False}, admin)
        check("API：3 类字符（大写+小写+数字）建号成功", st == 201, f"status={st} {body}")

        # ---------- 4. 各入口一致性（改密 / 重置 / 批量导入） ----------
        bob = create_user(admin, "bob", "Abcd1234ab")
        # policyman 供 UI 改密表单测试（强密码建号，10 位 3 类）
        create_user(admin, "policyman", "Abcd1234ab")
        st, login = api("/api/auth/login", "POST", {"username": "bob", "password": "Abcd1234ab"})
        bob_tok = login["access_token"]
        st, body = api("/api/me/password", "POST", {"old_password": "Abcd1234ab", "new_password": "abcdefgh12"}, bob_tok)
        check("API：改密弱新密码 422", st == 422, f"{body}")
        st, body = api("/api/me/password", "POST", {"old_password": "Abcd1234ab", "new_password": "Newpwd1234"}, bob_tok)
        check("API：改密强新密码 200", st == 200, f"status={st}")

        st, body = api(f"/api/users/{bob['id']}", "PATCH", {"password": "abcdefgh12"}, admin)
        check("API：管理员重置弱密码 422", st == 422, f"{body}")
        st, body = api(f"/api/users/{bob['id']}", "PATCH", {"password": "Reset1234x"}, admin)
        check("API：管理员重置强密码 200", st == 200, f"status={st}")

        st, body = api(
            "/api/users/batch-import", "POST",
            {"rows": [
                {"username": "impweak", "password": "abcdefgh12"},
                {"username": "impstrong", "password": "Abcdef1234"},
                {"username": "impgen"},
            ]},
            admin,
        )
        check(
            "API：批量导入显式弱密码行失败（不阻断整批）",
            st == 201 and [c["username"] for c in body["created"]] == ["impstrong", "impgen"],
            f"{body}",
        )
        check(
            "API：批量导入生成密码豁免复杂度（行成功）",
            any(c["username"] == "impgen" and len(c["password"]) >= 12 for c in body["created"]),
            f"{body}",
        )
        gen_pwd = next(c["password"] for c in body["created"] if c["username"] == "impgen")
        st, login_gen = api("/api/auth/login", "POST", {"username": "impgen", "password": gen_pwd})
        check(
            "API：生成密码用户首登 must_change_password=true（O4 语义）",
            st == 200 and login_gen.get("must_change_password") is True,
            f"{login_gen}",
        )

        # ---------- 5. 普通用户 /auth/me 回显当前策略 ----------
        st, me = api("/api/auth/me", "GET", token=bob_tok)
        check(
            "API：普通用户 /auth/me 回显策略（min=10 / complex=true）",
            st == 200 and me.get("password_min_length") == 10 and me.get("password_require_complex") is True,
            f"{me}",
        )

        # ---------- 6. 审计留痕 ----------
        st, audit = api("/api/admin/audit-logs?action=update&resource=setting", token=admin)
        hit = any(
            d.get("key") == "security"
            and d.get("values", {}).get("password_min_length") == 10
            and d.get("values", {}).get("password_require_complex") is True
            for i in audit.get("items", [])
            if (d := i.get("detail"))
        ) if st == 200 else False
        check("API：策略变更落 update/setting 审计（values 含密码策略键）", hit, f"status={st}")

        # ---------- 7. UI 全链路 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 7a. 普通用户登录 → 设置页安全 tab：改密表单动态提示 + 红字 + 提交禁用
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("policyman")
            page.locator("input[type=password]").fill("Abcd1234ab")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=15000)
            page.goto(BASE + "/#/settings?tab=security")
            form = page.locator('[data-testid="run46d-change-password-form"]')
            form.wait_for(state="visible", timeout=10000)
            # 策略异步加载（/auth/me）：等标签按当前生效策略（至少 10 位）渲染后再断言
            new_label = form.locator("span.label", has_text="新密码（")
            new_label.wait_for(state="visible", timeout=5000)
            page.wait_for_function(
                """() => [...document.querySelectorAll('[data-testid="run46d-change-password-form"] span.label')]
                    .some((el) => el.textContent.includes('至少 10 位'))""",
                timeout=5000,
            )
            label = new_label.inner_text()
            check("UI：改密表单标签按策略动态提示（至少 10 位）", "至少 10 位" in label, f"{label!r}")
            pwd_input = form.locator('[data-testid="run46d-new-password"]')
            pwd_input.fill("abcdefg")  # 7 位 → 不足 10 位
            err = form.locator('[data-testid="run46d-new-password-error"]')
            err.wait_for(state="visible", timeout=5000)
            check("UI：7 位新密码即时红字提示", "至少 10 位" in err.inner_text(), err.inner_text())
            submit_btn = form.locator('[data-testid="run46d-change-password-submit"]')
            check("UI：策略不满足时提交按钮禁用", submit_btn.is_disabled())
            # 补足 3 类 + 10 位 → 红字消失、提交可用
            pwd_input.fill("Newpwd1234")
            check("UI：满足策略后红字消失", err.count() == 0)
            check("UI：满足策略后提交按钮可用", not submit_btn.is_disabled())

            # 7b. 普通用户改密成功（真实提交）→ 新密码可登录
            form.locator("input[type=password]").first.fill("Abcd1234ab")  # 当前密码
            pwd_input.fill("Newpwd1234")
            form.locator("input[placeholder='再次输入新密码']").fill("Newpwd1234")
            submit_btn.click()
            page.wait_for_selector("text=密码已修改", timeout=10000)
            check("UI：改密提交成功（toast）", True)
            st, login2 = api("/api/auth/login", "POST", {"username": "policyman", "password": "Newpwd1234"})
            check("API：改密后新密码登录成功", st == 200 and "access_token" in login2, f"status={st}")
            # 旧密码失效
            st, _ = api("/api/auth/login", "POST", {"username": "policyman", "password": "Abcd1234ab"})
            check("API：旧密码已失效（401）", st == 401, f"status={st}")

            # 7c. 管理员 UI：策略配置卡回显 + UsersPage 建号/重置红字
            admin_ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            admin_page = admin_ctx.new_page()
            admin_js_errors: list[str] = []
            admin_page_errors: list[str] = []
            admin_page.on("console", lambda m: admin_js_errors.append(m.text) if m.type == "error" else None)
            admin_page.on("pageerror", lambda e: admin_page_errors.append(str(e)))
            admin_page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(admin)})")
            admin_page.goto(BASE + "/#/settings?tab=security")
            card = admin_page.locator('[data-testid="run46d-password-policy-card"]')
            card.wait_for(state="visible", timeout=10000)
            min_input = admin_page.locator('[data-testid="run46d-password-min-length"]')
            check("UI：管理员策略卡最小长度输入回显 10", min_input.input_value() == "10", min_input.input_value())
            toggle = admin_page.locator('[data-testid="run46d-require-complex-toggle"] [role="switch"]')
            check("UI：复杂开关回显开启", toggle.get_attribute("aria-checked") == "true")

            admin_page.goto(BASE + "/#/users")
            admin_page.wait_for_selector('[data-testid="run46d-create-password"]', timeout=10000)
            create_input = admin_page.locator('[data-testid="run46d-create-password"]')
            create_input.fill("abcdefg")  # 7 位 → 红字 + 提交禁用
            admin_page.locator('[data-testid="run46d-create-password-error"]').wait_for(state="visible", timeout=5000)
            check("UI：UsersPage 建号 7 位红字提示", "至少 10 位" in admin_page.locator('[data-testid="run46d-create-password-error"]').inner_text())
            check("UI：建号提交按钮禁用", admin_page.locator('[data-testid="run46d-create-submit"]').is_disabled())
            create_input.fill("")
            # 重置密码弹窗：行内「重置密码」按钮（exact 匹配避免命中「重置两步验证」）
            admin_page.get_by_role("button", name="重置密码", exact=True).first.click()
            reset_input = admin_page.locator('[data-testid="run46d-reset-password"]')
            reset_input.wait_for(state="visible", timeout=5000)
            reset_input.fill("abcdefg")
            admin_page.locator('[data-testid="run46d-reset-password-error"]').wait_for(state="visible", timeout=5000)
            check("UI：重置弹窗 7 位红字提示", "至少 10 位" in admin_page.locator('[data-testid="run46d-reset-password-error"]').inner_text())
            check("UI：重置按钮禁用", admin_page.locator('[data-testid="run46d-reset-submit"]').is_disabled())
            admin_page.locator("button:has-text('取消')").first.click()

            # 7d. 管理员 UI 关闭复杂开关 → 回落验证
            admin_page.goto(BASE + "/#/settings?tab=security")
            admin_page.locator('[data-testid="run46d-password-policy-card"]').wait_for(state="visible", timeout=10000)
            toggle = admin_page.locator('[data-testid="run46d-require-complex-toggle"] [role="switch"]')
            toggle.click()
            admin_page.wait_for_selector("text=已关闭密码复杂度要求", timeout=10000)
            check("UI：关闭复杂度开关 toast 提示生效", True)
            st, sec = api("/api/settings/security", "GET", token=admin)
            check("API：UI 关闭后 complex=false（回落）", st == 200 and sec.get("password_require_complex") is False, f"{sec}")
            st, body = api("/api/users", "POST", {"username": "rollback", "password": "abcdefgh12", "is_admin": False}, admin)
            check("API：关闭后 2 类密码建号恢复（行为与引入前一致）", st == 201, f"status={st} {body}")

            check("JS console 无 error（主流程）", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常（主流程）", len(page_errors) == 0, f"errors={page_errors[:3]}")
            check("JS console 无 error（管理员流程）", len(admin_js_errors) == 0, f"errors={admin_js_errors[:3]}")
            check("页面无未捕获异常（管理员流程）", len(admin_page_errors) == 0, f"errors={admin_page_errors[:3]}")
            browser.close()

        # ---------- 8. 汇总 ----------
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
        # 临时库含 wal/shm 一并清理（SQLite WAL 模式下 -wal/-shm 同生命周期）
        for suffix in ("", "-wal", "-shm"):
            try:
                db_path.with_name(db_path.name + suffix).unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
