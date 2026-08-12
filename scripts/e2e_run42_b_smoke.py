#!/usr/bin/env python3
"""Run42-B E2E 冒烟：2FA 一次性恢复码（backup codes）全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（默认端口 5340/8090，可用环境变量 E2E42B_API_PORT / E2E42B_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程与临时文件。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run42_b_smoke.py

覆盖（对照验收清单）：
1) API：未启用 2FA 生成恢复码 → 409；启用 2FA 后生成 → 8 个 xxxx-xxxx 明文；
2) API：状态查询只给数量（generated/count），响应无明文/哈希字段；
3) API：恢复码换发登录成功，同码二次使用 401（一次性）；错码计入锁定（pytest 已覆盖，冒烟从简）；
4) API：重新生成后旧码全部作废（旧码登录 401）；
5) UI：设置页安全 tab「两步验证」卡片内恢复码子区（状态文案 + 生成按钮）；
6) UI：生成二次确认弹窗（作废旧码警告）→ 8 个新码展示 → 「我已保存」关闭 → 状态刷新；
7) UI：登出 → 登录页用恢复码登录（自动提交 → 进工作台）→ 再次登出同码被拒（页面错误提示）；
8) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库）。

服务自管模式照 scripts/e2e_run41_a_smoke.py（端口 5340+/8090+ 本轮新段）。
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
# 端口可用环境变量覆盖（Run42 冒烟新段：5340+/8090+，避开 Run40/Run41 的 5300-5339/8050-8089）
API_PORT = int(os.environ.get("E2E42B_API_PORT", "5341"))
WEB_PORT = int(os.environ.get("E2E42B_WEB_PORT", "8091"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run42B恢复码冒烟"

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
    db_path = Path(f"/tmp/datasail_run42b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d42b-preview.config.ts"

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
        env["DATASAIL_JWT_SECRET"] = f"run42b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 2. API：未启用 2FA 生成恢复码 → 409 ----------
        st, _ = api("/api/auth/2fa/backup-codes", "POST", {}, token)
        check("API：未启用 2FA 生成恢复码 409", st == 409, f"status={st}")
        st, status0 = api("/api/auth/2fa/backup-codes", "GET", token=token)
        check("API：未生成时状态 {generated:false,count:0}", st == 200 and status0 == {"generated": False, "count": 0}, str(status0))

        # ---------- 3. API：启用 2FA → 生成恢复码 8 个明文，二次查询只给数量 ----------
        st, setup = api("/api/auth/2fa/setup", "POST", {}, token)
        assert st == 200, setup
        secret = setup["secret"]
        st, _ = api("/api/auth/2fa/enable", "POST", {"code": totp(secret)}, token)
        check("API：TOTP 绑定成功", st == 200, f"status={st}")

        st, gen = api("/api/auth/2fa/backup-codes", "POST", {}, token)
        batch1 = gen.get("codes", [])
        check(
            "API：生成返回 8 个 xxxx-xxxx 明文码",
            st == 200 and len(batch1) == 8 and all(len(c) == 9 and c[4] == "-" for c in batch1),
            f"status={st}",
        )
        st, status1 = api("/api/auth/2fa/backup-codes", "GET", token=token)
        check("API：状态 {generated:true,count:8} 且无明文字段",
              st == 200 and status1 == {"generated": True, "count": 8} and "codes" not in status1 and "hash" not in status1,
              str(status1))

        # ---------- 4. API：恢复码登录成功 + 一次性 + 重生成作废旧码 ----------
        def login_with_code(code: str):
            _, l = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            assert l.get("need_2fa"), f"预期 need_2fa，实际 {l}"
            return api("/api/auth/2fa/verify", "POST", {"temp_token": l["temp_token"], "code": code})

        st, v = login_with_code(batch1[0])
        check("API：恢复码换发登录成功", st == 200 and "access_token" in v, f"status={st}")
        st, _ = login_with_code(batch1[0])
        check("API：同码二次使用 401（一次性）", st == 401, f"status={st}")
        st, status2 = api("/api/auth/2fa/backup-codes", "GET", token=token)
        check("API：用掉 1 个后 count=7", st == 200 and status2["count"] == 7, str(status2))

        st, gen2 = api("/api/auth/2fa/backup-codes", "POST", {}, token)
        batch2 = gen2.get("codes", [])
        check("API：重新生成返回 8 个新码", st == 200 and len(batch2) == 8 and set(batch1).isdisjoint(set(batch2)), f"status={st}")
        st, _ = login_with_code(batch1[1])
        check("API：重生成后旧码全部作废（401）", st == 401, f"status={st}")

        # ---------- 5. UI：设置页安全 tab 恢复码子区 + 生成二次确认 + 我已保存 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 登录（2FA 已启用：验证码步骤用 TOTP 码）
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.locator('input[autocomplete="one-time-code"]').wait_for(state="visible", timeout=10000)
            page.locator('input[autocomplete="one-time-code"]').fill(totp(secret))
            page.wait_for_url("**/#/dashboard", timeout=15000)
            check("UI：TOTP 登录进入工作台", True)

            # 安全 tab：恢复码子区（当前 8 个）
            page.goto(BASE + "/#/settings?tab=security")
            page.wait_for_selector('[data-testid="run42b-backup-zone"]', timeout=10000)
            status_text = page.locator('[data-testid="run42b-backup-status"]').inner_text()
            check("UI：恢复码子区显示「已生成 8 个」", "8" in status_text and "已生成" in status_text, status_text.strip())

            # 生成按钮 → 二次确认弹窗 → 确认 → 8 新码 + 我已保存
            page.click('[data-testid="run42b-backup-generate"]')
            page.wait_for_selector("text=生成并作废旧码", timeout=10000)
            check("UI：二次确认弹窗出现（作废旧码警告）", True)
            page.click("text=生成并作废旧码")
            page.wait_for_selector('[data-testid="run42b-backup-codes"]', timeout=10000)
            code_cells = page.locator('[data-testid="run42b-backup-codes"] > div')
            batch3 = [code_cells.nth(i).inner_text().strip() for i in range(code_cells.count())]
            check("UI：弹窗展示 8 个新码（xxxx-xxxx）",
                  len(batch3) == 8 and all(len(c) == 9 and c[4] == "-" for c in batch3),
                  f"count={len(batch3)}")
            page.click('[data-testid="run42b-backup-saved"]')
            page.wait_for_selector('[data-testid="run42b-backup-codes"]', state="detached", timeout=10000)
            status_text2 = page.locator('[data-testid="run42b-backup-status"]').inner_text()
            check("UI：我已保存后状态刷新为 8 个", "已生成 8 个" in status_text2, status_text2.strip())

            # 登出（重新访问登录页，等价全新会话）→ 恢复码登录（UI 输入自动提交 → 工作台）
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            otp_in = page.locator('input[autocomplete="one-time-code"]')
            otp_in.wait_for(state="visible", timeout=10000)
            otp_in.fill(batch3[0])
            page.wait_for_url("**/#/dashboard", timeout=15000)
            check("UI：恢复码登录自动提交进入工作台", True)

            # 再次访问登录页 → 同码被拒（401 错误提示，停留在 2FA 阶段）
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            otp_in = page.locator('input[autocomplete="one-time-code"]')
            otp_in.wait_for(state="visible", timeout=10000)
            otp_in.fill(batch3[0])
            page.wait_for_selector('[role="alert"]', timeout=10000)
            alert_text = page.locator('[role="alert"]').inner_text()
            check("UI：同码二次登录被拒并提示", "验证码" in alert_text or "不正确" in alert_text, alert_text.strip())
            check("UI：被拒后停留在验证码输入阶段", otp_in.is_visible())

            # 注：同码被拒步骤故意触发一次 401（验证码不正确）——浏览器网络层会以 console
            # error 记录该资源加载失败，属预期噪音，过滤后断言其余为 0
            real_js_errors = [e for e in js_errors if "Failed to load resource" not in e]
            check("JS console 无 error（预期 401 噪音除外）", len(real_js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            browser.close()

        # ---------- 6. 汇总 ----------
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
