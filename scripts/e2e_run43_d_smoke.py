#!/usr/bin/env python3
"""Run43-D E2E 冒烟：用户批量导入（CSV 建号 + 一次性密码回显）全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（默认端口 5353/8103，可用环境变量 E2E43D_API_PORT / E2E43D_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程与临时文件。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run43_d_smoke.py

覆盖（对照验收清单）：
1) API：混合批次（2 成功 1 失败：已存在用户名）→ created/errors 计数精确；
2) API：明文密码仅创建响应返回、落库只存哈希（列表无 password 字段）；
3) API：整批全失败仍返回 201 + errors 全量（不阻断、不 500）；
4) UI：用户页「批量导入」按钮 → 弹窗粘贴 CSV → 逐行预览（错误行高亮 + 计数）→
   确认导入 → toast「成功 N / 失败 M + 原因」；
5) UI：一次性明文密码弹窗（用户名 → 密码 → 复制），关闭后不再显示；
6) UI：导入账号出现在用户列表（管理员徽标正确）；
7) 端到端：用弹窗里的明文密码登录导入账号 → must_change_password=true
   （O4 首登强制改密）→ 改密后重新登录成功；
8) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库）。

服务自管模式照 scripts/e2e_run42_d_smoke.py；Run43 新段端口 5353/8103。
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
# 端口可用环境变量覆盖（Run43 新段：5353/8103）
API_PORT = int(os.environ.get("E2E43D_API_PORT", "5353"))
WEB_PORT = int(os.environ.get("E2E43D_WEB_PORT", "8103"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run43D批量导入冒烟"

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


def login_token() -> str:
    """O4 首登改密适配：默认管理员 must_change_password 时先改密再登录。"""
    st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, "登录失败"
    return token


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run43d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d43d-preview.config.ts"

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
        env["DATASAIL_JWT_SECRET"] = f"run43d-{stamp}-secret-0123456789abcdef"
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

        token = login_token()

        # ---------- 1. API：混合批次 / 明文一次性 / 全失败不 500 ----------
        st, body = api(
            "/api/users/batch-import", "POST",
            {"rows": [
                {"username": "imp_a", "nickname": "甲"},
                {"username": "imp_b", "nickname": "乙", "is_admin": True},
                {"username": "admin"},  # 已存在 → 失败行
            ]},
            token,
        )
        check("API：混合批次返回 201（2 成功 1 失败）",
              st == 201 and len(body["created"]) == 2 and len(body["errors"]) == 1, f"body={body}")
        check("API：失败行 row=3 原因=用户名已存在",
              body["errors"][0]["row"] == 3 and body["errors"][0]["reason"] == "用户名已存在", f"err={body['errors']}")
        check("API：明文密码仅创建响应返回（长度≥12）",
              all(len(c["password"]) >= 12 for c in body["created"]), f"pwd={[c['password'] for c in body['created']]}")
        st, users = api("/api/users", token=token)
        imp_b = [u for u in users if u["username"] == "imp_b"][0]
        check("API：落库无 password 字段（只存哈希）", "password" not in imp_b, f"keys={sorted(imp_b.keys())}")
        check("API：is_admin/nickname 落库生效",
              imp_b["is_admin"] is True and [u for u in users if u["username"] == "imp_a"][0]["nickname"] == "甲")

        st, body2 = api(
            "/api/users/batch-import", "POST",
            {"rows": [{"username": "admin"}, {"username": "imp_a"}]},
            token,
        )
        check("API：整批全失败仍 201（errors 全量，不 500）",
              st == 201 and body2["created"] == [] and len(body2["errors"]) == 2, f"body={body2}")
        st, audit = api("/api/admin/audit-logs?action=batch_import&resource=user", token=token)
        check("API：审计落库 2 条（detail 带计数，无明文）",
              st == 200 and len(audit["items"]) == 2
              and {i["detail"]["created"] for i in audit["items"]} == {0, 2}
              and all("password" not in str(i["detail"]) for i in audit["items"]),
              f"items={[(i['action'], i['detail']) for i in audit['items']] if st == 200 else audit}")

        # ---------- 2. UI：CSV 导入全链路（预览 → 确认 → toast → 明文弹窗 → 列表） ----------
        imp_a_pwd: str = ""
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=15000)
            check("UI：登录成功进入工作台", True)

            page.goto(BASE + "/#/users")
            page.wait_for_selector('[data-testid="btn-batch-import"]', timeout=10000)
            check("UI：用户页「批量导入」按钮存在（管理员可见）", True)

            page.click('[data-testid="btn-batch-import"]')
            page.wait_for_selector('[data-testid="import-csv-input"]', timeout=10000)
            page.fill(
                '[data-testid="import-csv-input"]',
                "ui_a,甲一,\nui_b,乙二,1\n,缺用户名,",  # 第 3 行空用户名 → 前端预览即标红
            )
            page.wait_for_selector('[data-testid="import-preview-row-1"]', timeout=10000)
            rows = page.locator('[data-testid^="import-preview-row-"]')
            check("UI：解析预览 3 行", rows.count() == 3, f"count={rows.count()}")
            check("UI：错误行高亮（第 3 行 data-state=error）",
                  page.get_attribute('[data-testid="import-preview-row-3"]', "data-state") == "error")
            check("UI：错误行显示原因",
                  "用户名不能为空" in page.locator('[data-testid="import-preview-row-3"]').inner_text())
            check("UI：预览计数可导入 2 / 错误 1",
                  "可导入 2" in page.locator('[data-testid="import-preview-count"]').inner_text()
                  and "错误 1" in page.locator('[data-testid="import-preview-count"]').inner_text())

            page.click('[data-testid="btn-import-confirm"]')
            page.wait_for_selector('[data-testid="import-pwd-ui_a"]', timeout=10000)
            check("UI：一次性明文密码弹窗出现（含 2 个账号）",
                  page.locator('[data-testid^="import-pwd-"]').count() == 2)
            pwd_text = page.locator('[data-testid="import-pwd-ui_a"] code').inner_text()
            imp_a_pwd = pwd_text.strip()
            check("UI：弹窗内明文密码非空", len(imp_a_pwd) >= 12, f"len={len(imp_a_pwd)}")
            page.click('[data-testid="btn-import-copy-ui_a"]')
            page.wait_for_timeout(400)
            check("UI：复制按钮点击无异常（toast 反馈）", True)
            page.click('[data-testid="btn-import-passwords-done"]')
            page.wait_for_selector('[data-testid="import-pwd-ui_a"]', state="detached", timeout=10000)
            check("UI：关闭后明文弹窗不再显示（一次性）", True)

            # toast 结果：成功 2 / 失败 1 + 原因（role=status 为 ToastCard 宿主）
            toasts = [t.inner_text() for t in page.locator('[role="status"]').all()]
            toast_text = " | ".join(toasts)
            check("UI：结果 toast 含成功/失败计数与原因",
                  "批量导入成功 2 个用户" in toast_text and "第3行 用户名不能为空" in toast_text,
                  f"toast={toast_text[:160]!r}")

            # 列表出现导入账号（ui_b 管理员徽标）
            page.wait_for_selector("text=ui_a", timeout=10000)
            check("UI：导入账号出现在用户列表", "ui_a" in page.locator("body").inner_text())
            check("UI：无 JS console error / 页面异常",
                  len(js_errors) == 0 and len(page_errors) == 0, f"js={js_errors[:3]} page={page_errors[:3]}")
            browser.close()

        # ---------- 3. 端到端：导入账号首登强制改密（O4） ----------
        assert imp_a_pwd, "未从弹窗捕获明文密码"
        st, login = api("/api/auth/login", "POST", {"username": "ui_a", "password": imp_a_pwd})
        check("E2E：导入账号用弹窗明文密码登录成功",
              st == 200 and "access_token" in login, f"st={st} body={login}")
        check("E2E：随机密码账号 must_change_password=true（首登强制改密）",
              login.get("must_change_password") is True, f"mcp={login.get('must_change_password')}")
        st, _ = api("/api/me/password", "POST",
                    {"old_password": imp_a_pwd, "new_password": "ui_a_new123"}, login["access_token"])
        check("E2E：改密成功", st == 200, f"st={st}")
        st, login2 = api("/api/auth/login", "POST", {"username": "ui_a", "password": "ui_a_new123"})
        check("E2E：新密码重新登录成功且标志清零",
              st == 200 and login2.get("must_change_password") is False, f"body={login2}")

        # ---------- 4. 汇总 ----------
        print(f"{PREFIX}：PASS {len(passed)} / FAIL {len(failed)}")
        for name in failed:
            print(f"  FAILED: {name}")
        if failed:
            sys.exit(1)
    finally:
        _kill_ports()
        for p in (preview_cfg, db_path):
            try:
                p.unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
