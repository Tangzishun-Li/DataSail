#!/usr/bin/env python3
"""Run29-A E2E 冒烟：登录失败锁定保护全链路（全新隔离库 + O4 首登改密适配）。

覆盖（验收标准逐条，断言 >= 15）：
1) 全新库首登：admin/admin123 → must_change_password=true → 设置页安全 tab
   （O4 首登改密适配：UI 内改密清标志，继续主流程）；
2) 配置卡：安全 tab「登录失败锁定」卡片可见，失败阈值默认 5 次、锁定时长默认 10 分钟；
3) 改配置：锁定时长改 1 分钟 → toast 确认 + GET /api/settings/security 落库 1；
4) 失败锁定流程：普通用户输错 5 次（每次提示用户名或密码错误）→ 第 6 次正确密码
   也被拒（提示账号已锁定 + 剩余时间）→ API 侧 423 + retry_after_seconds>0 →
   等锁定期满自动解锁（轮询登录成功）；
5) 审计留痕：login_locked / login_unlocked 均落 audit_logs；
6) 全程 0 JS error；结束清理端口（5300/8050）与临时隔离库。

用法（双模式）：
- 自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5300）+ 前端
  （vite dev :8050，VITE_API_BASE 直连后端），健康检查就绪后跑冒烟，结束自动清理；
  端口 5300/8050 被占用时退出码 2（不自杀他人进程）；
- 外部模式：传入 [base_url] [api_url] [meta_db]，由 INTEG 驱动脚本接管服务生命周期。

前置: /Users/litz/codespace/DataSail/.venv/bin/python3（playwright + jwt + 后端依赖）；
自管模式另需 frontend/node_modules（worktree 下可软链主树 node_modules）。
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

from playwright.sync_api import sync_playwright

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run29a_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run29aPass2026"
USER_NAME = "run29auser"
USER_PWD = "run29aUser2026"
JWT_SECRET = "run29a-secret-0123456789abcdef"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 60):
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
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}


# ---------- 自管模式：进程生命周期 ----------

def _port_busy(port: int) -> bool:
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        return bool(out.stdout.strip())
    except Exception:
        return False


def _kill_port(port: int):
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        for pid in out.stdout.split():
            try:
                os.killpg(int(pid), signal.SIGKILL)  # 进程组级击杀（npx 子进程树）
            except ProcessLookupError:
                pass
            except PermissionError:
                os.kill(int(pid), signal.SIGKILL)
    except Exception:
        pass


def _port_free(port: int, timeout: float = 8.0) -> bool:
    """轮询等待端口释放（lsof 无输出 = 已释放）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=5)
            if not out.stdout.strip():
                return True
        except Exception:
            return True
        time.sleep(0.5)
    return False


def _start_servers() -> list[subprocess.Popen]:
    # 端口被占 → 退出码 2（不自杀他人进程，由 INTEG/人工清理）
    if _port_busy(5300) or _port_busy(8050):
        print(f"  FAIL 端口 5300/8050 被占用（{5300 if _port_busy(5300) else 8050}），拒绝启动")
        sys.exit(2)
    time.sleep(1)

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{META_DB}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    b_log = open(f"/tmp/run29a-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5300"  # 前端直连后端（不经代理）
    f_log = open(f"/tmp/run29a-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8050", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run29a-backend-{os.getpid()}.log').read()[-800:]}")
    return [backend, frontend]


def _wait_ready(timeout: int = 150) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=3) as r:
                b_ok = r.status == 200
        except Exception:
            b_ok = False
        try:
            with urllib.request.urlopen(BASE + "/", timeout=3) as r:
                f_ok = r.status == 200
        except Exception:
            f_ok = False
        if b_ok and f_ok:
            return True
        time.sleep(1)
    return False


def _stop_servers(procs: list[subprocess.Popen]):
    for p in procs:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except Exception:
            pass
    time.sleep(2)
    for p in procs:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except Exception:
            pass
    _kill_port(5300)
    _kill_port(8050)
    _port_free(5300)
    _port_free(8050)


def _db_cleanup():
    """清理隔离库残留（幂等：INTEG 外部模式下由驱动脚本传库路径复用）。"""
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm"):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


# ---------- 冒烟主体 ----------

def main() -> int:
    procs: list[subprocess.Popen] = []
    if SELF_MANAGED:
        print(f"== Run29-A 自管模式：隔离库 {META_DB}，启动 5300/8050 ==")
        if not os.path.exists(os.path.join(WORKTREE, "frontend", "node_modules")):
            print("  FAIL frontend/node_modules 缺失（自管模式需要；可软链主树 node_modules）")
            return 1
        procs = _start_servers()
        if not _wait_ready():
            print("  FAIL 服务健康检查超时（后端/api/health 或前端 / 未就绪）")
            _stop_servers(procs)
            return 1
        print("  INFO 后端 + 前端就绪")
    else:
        print(f"== Run29-A 外部模式：{BASE} / {API} / {META_DB} ==")

    try:
        # ---------- 0) 全新库首登（O4 改密适配前置） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        check("默认登录 200（全新库默认口令）", st == 200, str(st))
        check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)
        ui_token = login.get("access_token", "")

        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            # 锁定流程会故意触发 401/423（浏览器记「Failed to load resource」日志），属预期网络噪声，
            # 与 W1 冒烟同口径过滤；真正 JS 错误（未捕获异常/语法错误）仍全量计数
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # ---------- 1) O4 首登改密（UI 内完成，清标志后继续主流程） ----------
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", PASSWORD)
            page.click("button:has-text('登录')")
            page.wait_for_selector("[data-testid=banner-must-change-password]", timeout=30000)
            check("O4 首登跳转设置页安全 tab（强制改密横幅出现）", True, page.url)
            page.fill("input[placeholder='请输入当前密码']", PASSWORD)
            page.fill("input[placeholder='设置新密码']", NEW_PWD)
            page.fill("input[placeholder='再次输入新密码']", NEW_PWD)
            page.click("button:has-text('修改密码')")
            page.wait_for_selector("text=密码已修改", timeout=20000)
            page.wait_for_selector("[data-testid=banner-must-change-password]", state="detached", timeout=20000)
            check("O4 改密成功、横幅消失", True)

            # ---------- 2) 登录失败锁定配置卡（默认值 + 改 1 分钟） ----------
            page.wait_for_selector("[data-testid=run29a-login-lock-card]", timeout=20000)
            check("安全 tab「登录失败锁定」卡片可见（仅管理员）", True)
            page.wait_for_function(
                "() => { const s = document.querySelector('[data-testid=run29a-fail-limit]'); return s && !s.disabled; }",
                timeout=20000,
            )
            check("失败阈值默认 = 5 次",
                  page.input_value("[data-testid=run29a-fail-limit]") == "5",
                  page.input_value("[data-testid=run29a-fail-limit]"))
            check("锁定时长默认 = 10 分钟",
                  page.input_value("[data-testid=run29a-lock-minutes]") == "10",
                  page.input_value("[data-testid=run29a-lock-minutes]"))
            card_text = page.text_content("[data-testid=run29a-login-lock-card]") or ""
            check("说明文案含「锁定期间即使密码正确也拒绝」", "即使密码正确也拒绝" in card_text)
            page.select_option("[data-testid=run29a-lock-minutes]", "1")
            page.wait_for_selector("text=登录失败锁定已更新", timeout=20000)
            check("锁定时长改 1 分钟 → toast 确认", True)
            check("下拉回显 1 分钟",
                  page.input_value("[data-testid=run29a-lock-minutes]") == "1",
                  page.input_value("[data-testid=run29a-lock-minutes]"))

            # 落库验证（GET 与直读隔离库）
            st, sec = http("/api/settings/security", token=ui_token)
            check("GET /api/settings/security = {5,1}",
                  st == 200 and sec.get("login_fail_limit") == 5 and sec.get("login_lock_minutes") == 1,
                  str(sec))
            conn = sqlite3.connect(META_DB, timeout=10)
            row = conn.execute("SELECT value FROM app_settings WHERE key='login_lock_minutes'").fetchone()
            conn.close()
            check("DB app_settings 落库 login_lock_minutes = '1'", row is not None and row[0] == "1", str(row))

            # ---------- 3) 准备被锁定的普通用户 ----------
            st, u = http("/api/users", "POST",
                         {"username": USER_NAME, "password": USER_PWD, "is_admin": False}, ui_token)
            check("创建普通用户 run29auser（API）", st == 201, str(st))

            # 登出 admin（清本地登录态 → 回登录页）
            page.evaluate("localStorage.clear()")
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)

            # ---------- 4) 失败锁定流程：输错 5 次 → 锁定提示 → 正确密码也拒 ----------
            for i in range(5):
                page.fill("input:not([type=password])", USER_NAME)
                page.fill("input[type=password]", "wrongpass")
                page.click("button:has-text('登录')")
                page.wait_for_selector("text=用户名或密码错误", timeout=20000)
                check(f"第 {i + 1} 次输错 → 提示用户名或密码错误", True)
            # 第 6 次：正确密码也被拒 → 锁定提示 + 剩余时间
            page.fill("input:not([type=password])", USER_NAME)
            page.fill("input[type=password]", USER_PWD)
            page.click("button:has-text('登录')")
            page.wait_for_selector("text=账号已锁定", timeout=20000)
            alert_text = page.text_content(".alert-error") or ""
            check("第 6 次正确密码 → 提示账号已锁定", "账号已锁定" in alert_text, alert_text)
            check("锁定提示含剩余时间（分钟后再试）", "分钟后再试" in alert_text, alert_text)

            st, locked = http("/api/auth/login", "POST",
                              {"username": USER_NAME, "password": USER_PWD})
            check("API 侧 423 Locked", st == 423, str(st))
            retry_after = locked.get("retry_after_seconds", 0)
            check("423 body 带 retry_after_seconds>0（剩余秒数）",
                  isinstance(retry_after, int) and retry_after > 0, str(retry_after))

            # ---------- 5) 等锁定期满自动解锁（1 分钟，轮询 ≤90s） ----------
            locked_at = time.time()  # 423 确认时刻（锁定期 ≈ 60s）
            unlocked_at = None
            deadline = time.time() + 90
            while time.time() < deadline:
                st, _ = http("/api/auth/login", "POST",
                             {"username": USER_NAME, "password": USER_PWD})
                if st == 200:
                    unlocked_at = time.time()
                    break
                time.sleep(5)
            check("锁定期满自动解锁（轮询登录成功）", unlocked_at is not None,
                  f"锁定 {int((unlocked_at - locked_at))}s 后恢复" if unlocked_at else "90s 超时")

            # UI 用正确密码重新登录成功 → 进入工作台
            page.fill("input:not([type=password])", USER_NAME)
            page.fill("input[type=password]", USER_PWD)
            page.click("button:has-text('登录')")
            page.wait_for_selector("[data-testid=dashboard-page]", timeout=30000)
            check("解锁后 UI 登录成功 → 工作台", True, page.url)

            browser.close()

        # ---------- 6) 审计留痕（login_locked / login_unlocked） ----------
        st, audit_locked = http(f"/api/admin/audit-logs?action=login_locked&user={USER_NAME}", token=ui_token)
        check("审计留痕 login_locked ≥1 条",
              st == 200 and audit_locked.get("total", 0) >= 1, str(audit_locked.get("total")))
        st, audit_unlocked = http(f"/api/admin/audit-logs?action=login_unlocked&user={USER_NAME}", token=ui_token)
        check("审计留痕 login_unlocked ≥1 条",
              st == 200 and audit_unlocked.get("total", 0) >= 1, str(audit_unlocked.get("total")))

        check("全程 0 JS error", not js_errors and not page_errors,
              f"js={len(js_errors)} page={len(page_errors)}")
        if js_errors:
            print("  JS errors:", js_errors[:3])
    finally:
        if SELF_MANAGED:
            _stop_servers(procs)
            _db_cleanup()
            print("== 自管模式：端口与临时库已清理 ==")

    print(f"\nRESULT: {len(passed)} passed, {len(failed)} failed")
    for name in failed:
        print("  FAILED:", name)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
