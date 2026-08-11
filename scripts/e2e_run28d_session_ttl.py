#!/usr/bin/env python3
"""Run28-D E2E 冒烟：登录会话时长可配置全链路（全新隔离库 + O4 首登改密适配）。

覆盖（验收标准逐条，断言 >= 12）：
1) 默认登录正常：新库 admin/admin123 登录 → must_change_password=true → 跳转安全 tab
   （O4 首登改密适配：UI 内改密清标志，同时自然落在会话时长下拉所在的 tab）；
2) 管理端改 15min：设置页「登录会话时长」下拉默认 24 小时 → 改为 15 分钟 →
   toast 确认 + GET /api/settings/session 落库 15；
3) 新 token 验证：改后新登录签发的 token exp≈15min（解码断言）；
4) 旧 token 仍有效：改动前签发的 token 调 /api/auth/me 仍 200（exp 自然过期，不踢人）；
5) 非法值被拒：PUT 白名单外值（999）→ 200 回退当前生效值 15 不落库；PUT 0 → 422；
6) 全程 0 JS error；结束清理端口（5300/8050）与临时隔离库。

用法（双模式）：
- 自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5300）+ 前端
  （vite dev :8050，/api 代理到 5300），健康检查就绪后跑冒烟，结束自动清理；
- 外部模式：传入 [base_url] [api_url] [meta_db]，由 INTEG 驱动脚本接管服务生命周期
  （沿用 run27 冒烟约定：逐脚本全新隔离库 + 全新后端，端口 5300/8050）。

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
from datetime import datetime, timezone

import jwt
from playwright.sync_api import sync_playwright

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run28d_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run28dPass2026"
JWT_SECRET = "run28d-secret-0123456789abcdef"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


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


def token_exp_minutes(token: str) -> float:
    """解码 exp 距现在的分钟数（不校验签名/过期，只读 exp）。"""
    payload = jwt.decode(token, options={"verify_signature": False})
    exp = datetime.fromtimestamp(payload["exp"], tz=timezone.utc)
    return (exp - datetime.now(timezone.utc)).total_seconds() / 60


# ---------- 自管模式：进程生命周期 ----------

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
    _kill_port(5300)
    _kill_port(8050)
    _port_free(5300)
    _port_free(8050)
    time.sleep(1)

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{META_DB}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    b_log = open(f"/tmp/run28d-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_PROXY_TARGET"] = "http://127.0.0.1:5300"
    f_log = open(f"/tmp/run28d-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8050", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run28d-backend-{os.getpid()}.log').read()[-800:]}")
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
        print(f"== Run28-D 自管模式：隔离库 {META_DB}，启动 5300/8050 ==")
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
        print(f"== Run28-D 外部模式：{BASE} / {API} / {META_DB} ==")

    try:
        # ---------- 1) 默认登录正常 + O4 首登改密适配 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        check("默认登录 200（全新库默认口令）", st == 200, str(st))
        check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)
        ui_token = login.get("access_token", "")
        check("默认 token 签发 exp≈24h（1440 分钟）", 1430 <= token_exp_minutes(ui_token) <= 1450,
              f"{token_exp_minutes(ui_token):.0f}min")

        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", PASSWORD)
            page.click("button:has-text('登录')")

            # O4：首登强制改密 → 跳设置页安全 tab（以横幅出现为准，URL 仅作参考）
            page.wait_for_selector("[data-testid=banner-must-change-password]", timeout=30000)
            check("O4 首登跳转设置页安全 tab（强制改密横幅出现）", True, page.url)
            # 改密（admin123 → Run28dPass2026）：清首登标志，继续主流程
            page.fill("input[placeholder='请输入当前密码']", PASSWORD)
            page.fill("input[placeholder='设置新密码']", NEW_PWD)
            page.fill("input[placeholder='再次输入新密码']", NEW_PWD)
            page.click("button:has-text('修改密码')")
            page.wait_for_selector("text=密码已修改", timeout=20000)
            page.wait_for_selector("[data-testid=banner-must-change-password]", state="detached", timeout=20000)
            check("O4 改密成功、横幅消失", True)

            # ---------- 2) 管理端改 15min ----------
            page.wait_for_selector("[data-testid=run28d-session-ttl-card]", timeout=20000)
            check("安全 tab「登录会话时长」卡片可见（仅管理员）", True)
            page.wait_for_function(
                "() => { const s = document.querySelector('[data-testid=run28d-session-ttl]'); return s && !s.disabled; }",
                timeout=20000,
            )
            check("下拉默认值 = 24 小时（1440）",
                  page.input_value("[data-testid=run28d-session-ttl]") == "1440",
                  page.input_value("[data-testid=run28d-session-ttl]"))
            page.select_option("[data-testid=run28d-session-ttl]", "15")
            page.wait_for_selector("text=登录会话时长已设为「15 分钟」", timeout=20000)
            check("改 15 分钟 → toast 确认", True)
            check("下拉回显 15 分钟",
                  page.input_value("[data-testid=run28d-session-ttl]") == "15",
                  page.input_value("[data-testid=run28d-session-ttl]"))
            # 说明文案（验收：「修改后新登录生效，现有会话不受影响」）
            card_text = page.text_content("[data-testid=run28d-session-ttl-card]") or ""
            check("说明文案含「修改后新登录生效」", "修改后新登录生效" in card_text)
            check("说明文案含「现有会话不受影响」", "现有会话不受影响" in card_text)

            # 落库验证（GET 与直读隔离库）
            st, sess = http("/api/settings/session", token=ui_token)
            check("GET /api/settings/session = 15", st == 200 and sess.get("session_ttl_minutes") == 15, str(sess))
            conn = sqlite3.connect(META_DB, timeout=10)
            row = conn.execute("SELECT value FROM app_settings WHERE key='session_ttl_minutes'").fetchone()
            conn.close()
            check("DB app_settings 落库 = '15'", row is not None and row[0] == "15", str(row))

            # 旧 token（改动前签发，24h 档）仍有效：调受保护接口
            st, me = http("/api/auth/me", token=ui_token)
            check("旧 token（改动前签发）调 /api/auth/me 仍 200", st == 200 and me.get("username") == "admin", str(st))
            check("旧 token exp 仍是 ~24h（不被踢）", 1400 <= token_exp_minutes(ui_token) <= 1500,
                  f"{token_exp_minutes(ui_token):.0f}min")
            browser.close()

        # ---------- 3) 新 token 验证（15min 档，新密码登录） ----------
        st, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": NEW_PWD})
        check("改后新登录 200（新密码）", st == 200, str(st))
        new_token = login2.get("access_token", "")
        check("新 token exp≈15 分钟", 13 <= token_exp_minutes(new_token) <= 17,
              f"{token_exp_minutes(new_token):.1f}min")

        # ---------- 4) 非法值被拒（回退不落库） ----------
        st, bad = http("/api/settings/session", "PUT", {"session_ttl_minutes": 999}, ui_token)
        check("PUT 白名单外值 999 → 200 回退", st == 200 and bad.get("session_ttl_minutes") == 15, str(bad))
        st, sess = http("/api/settings/session", token=ui_token)
        check("非法值后 GET 仍 = 15（未落库）", sess.get("session_ttl_minutes") == 15, str(sess))
        conn = sqlite3.connect(META_DB, timeout=10)
        row = conn.execute("SELECT value FROM app_settings WHERE key='session_ttl_minutes'").fetchone()
        conn.close()
        check("非法值未覆盖 DB（仍 '15'）", row is not None and row[0] == "15", str(row))
        st, _ = http("/api/settings/session", "PUT", {"session_ttl_minutes": 0}, ui_token)
        check("PUT 0 → 422（schema 拦截非正数）", st == 422, str(st))

        # ---------- 5) 越权：普通用户 403 ----------
        st, u = http("/api/users", "POST", {"username": "bob28d", "password": "bob123456", "is_admin": False}, ui_token)
        if st == 201:
            _, bob_login = http("/api/auth/login", "POST", {"username": "bob28d", "password": "bob123456"})
            bob_token = bob_login.get("access_token", "")
            st_get = http("/api/settings/session", token=bob_token)[0]
            st_put = http("/api/settings/session", "PUT", {"session_ttl_minutes": 60}, bob_token)[0]
            check("普通用户 GET 403", st_get == 403, str(st_get))
            check("普通用户 PUT 403", st_put == 403, str(st_put))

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
