#!/usr/bin/env python3
"""Run48-A 冒烟：登录会话行定期清理（user_sessions 无界膨胀治理）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5381/8131，避开 Run47 已用端口），结束清理无残留。

覆盖（Run48-A 验收）：
1) API 前置：GET /api/settings/retention 含 sessions_retention_days 且默认 30；
   PUT 改为 7 回显生效（DB 持久化）；
2) 清理端到端：登录产生会话行 → sqlite 直接拨旧（30 天前）→ POST
   /retention/cleanup → sessions.deleted=1，trigger=manual 自审落审计日志，
   admin 未过期会话行保留（GET /api/auth/sessions 可见）；
3) 0 = 不清理：sessions_retention_days=0 → 再拨旧 → cleanup 返回 skipped，
   旧行保留；
4) UI：设置页「数据保留」tab 出现「会话保留天数」输入（data-testid
   retention-sessions_retention_days），改 5 保存 → 后端 GET 回显 5；
   全程 0 JS error / 0 pageerror；
5) 结束清理（进程 + 临时库含 wal/shm + 预览配置 + 监听端口）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run48_a_smoke.py
（端口可用环境变量 E2E48A_API_PORT / E2E48A_WEB_PORT 覆盖）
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
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E48A_API_PORT", "5381"))
WEB_PORT = int(os.environ.get("E2E48A_WEB_PORT", "8131"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run48A 会话清理冒烟"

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
    my_pid = str(os.getpid())
    for port in PORTS:
        r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
        for pid in r.stdout.split():
            if pid != my_pid:
                subprocess.run(f"kill -9 {pid} 2>/dev/null", shell=True)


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


def _backdate_sessions(db_path: Path, username: str, days: int) -> None:
    """把指定用户全部会话行拨到 N 天前（created_at/last_seen_at 同步拨）。"""
    dt = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S.%f")
    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE user_sessions SET created_at = ?, last_seen_at = ? "
        "WHERE user_id = (SELECT id FROM users WHERE username = ?)",
        (dt, dt, username),
    )
    conn.commit()
    conn.close()


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run48a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d48a-preview.config.ts"

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview 前端 ----------
        if db_path.exists():
            db_path.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "    preview: {\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run48a-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 会话保留设置读写 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200)
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        st, retention = http("/api/settings/retention", token=admin_token)
        check("GET /api/settings/retention 200", st == 200, str(retention)[:120])
        check("默认 sessions_retention_days=30", retention.get("sessions_retention_days") == 30, str(retention.get("sessions_retention_days")))

        st, put = http("/api/settings/retention", "PUT", {"sessions_retention_days": 7}, admin_token)
        check("PUT sessions_retention_days=7 → 回显 7", st == 200 and put.get("sessions_retention_days") == 7, str(put.get("sessions_retention_days")))

        # ---------- 2. 清理端到端：拨旧会话行 → 手动清理 → 过期行删、活跃行留 ----------
        st, _ = http("/api/users", "POST", {"username": "bob", "password": "bob12345"}, admin_token)
        check("创建第二用户 bob", st == 201, str(st))
        _, bob_login = http("/api/auth/login", "POST", {"username": "bob", "password": "bob12345"})
        bob_token = bob_login.get("access_token", "")
        assert bob_token, "bob 登录失败"
        # 此时 user_sessions：admin 登录行 + bob 登录行，均新鲜
        _backdate_sessions(db_path, "bob", days=30)  # 拨 bob 行到 30 天前（保留 7 天 → 过期）
        st, cleanup = http("/api/settings/retention/cleanup", "POST", {}, admin_token)
        check("POST /retention/cleanup 200 且含 sessions 键", st == 200 and "sessions" in cleanup, str(list(cleanup.keys())))
        check("过期会话行被删（sessions.deleted=1）", cleanup.get("sessions", {}).get("deleted") == 1, str(cleanup.get("sessions")))
        st, audits = http("/api/admin/audit-logs?action=cleanup&resource=user_session", token=admin_token)
        items = audits.get("items") or audits.get("results") or []
        if isinstance(audits, list):
            items = audits
        audit_ok = st == 200 and any((i.get("detail") or {}).get("trigger") == "manual" for i in items)
        check("审计落行（cleanup/user_session trigger=manual）", audit_ok, str(items)[:160])
        st, my_sessions = http("/api/auth/sessions", token=admin_token)
        # admin 共登录 2 次（首登 + 改密后重登）→ 2 条活跃会话行全部保留，未被误删
        check("admin 活跃会话保留（GET /api/auth/sessions 仍 2 条）", st == 200 and len(my_sessions) == 2, f"count={len(my_sessions)}")

        # ---------- 3. 0 = 不清理 ----------
        st, put0 = http("/api/settings/retention", "PUT", {"sessions_retention_days": 0}, admin_token)
        check("PUT sessions_retention_days=0 生效", st == 200 and put0.get("sessions_retention_days") == 0, str(put0.get("sessions_retention_days")))
        _, bob_login2 = http("/api/auth/login", "POST", {"username": "bob", "password": "bob12345"})
        assert bob_login2.get("access_token"), "bob 二次登录失败"
        _backdate_sessions(db_path, "bob", days=30)  # 再拨旧（0 天策略下应 skipped）
        st, cleanup0 = http("/api/settings/retention/cleanup", "POST", {}, admin_token)
        sess0 = cleanup0.get("sessions", {})
        check("0 策略下 cleanup skipped", sess0.get("skipped") is True, str(sess0))
        st, bob_sessions = http("/api/auth/sessions", token=bob_token)
        # bob 第一次登录行已在步骤 2 被删；第二次登录行被拨旧后因 0 策略保留 → 剩 1 条
        check("0 策略下过期行保留（bob 会话仍 1 条）", st == 200 and len(bob_sessions) == 1, f"count={len(bob_sessions)}")

        # ---------- 4. UI：数据保留 tab 会话保留输入 + 保存回显 ----------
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
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + "/#/settings")
            page.wait_for_selector("text=数据保留", timeout=10000)
            page.click("text=数据保留")
            page.wait_for_timeout(800)

            sess_input = page.locator('[data-testid="retention-sessions_retention_days"]')
            check("设置页出现「会话保留」输入（data-testid 就位）", sess_input.count() == 1, f"count={sess_input.count()}")
            val0 = sess_input.input_value()
            check("输入回显当前值 0", val0 == "0", f"value={val0}")
            sess_input.fill("5")
            page.click("button:has-text('保存')")
            try:
                page.wait_for_selector("text=数据保留策略已保存", timeout=8000)
                check("保存后 toast「数据保留策略已保存」", True)
            except Exception:
                check("保存后 toast「数据保留策略已保存」", False, "未出现成功 toast")
            st, retention2 = http("/api/settings/retention", token=admin_token)
            check("后端回显 sessions_retention_days=5", st == 200 and retention2.get("sessions_retention_days") == 5, str(retention2.get("sessions_retention_days")))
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
        time.sleep(1)
        # 清理断言：kill 之后端口必须释放、临时库（含 wal/shm）必须删除
        residual = []
        for retry in range(10):
            residual = []
            for port in PORTS:
                r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
                if r.stdout.strip():
                    residual.append(port)
            if not residual:
                break
            time.sleep(1)
        print(f"  {'PASS' if not residual else 'FAIL'} 结束无残留监听（{PORTS[0]}/{PORTS[1]}）  [{residual}]")
        (passed if not residual else failed).append("结束无残留监听")
        for pth in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
        db_gone = not db_path.exists() and not Path(str(db_path) + "-wal").exists() and not Path(str(db_path) + "-shm").exists()
        print(f"  {'PASS' if db_gone else 'FAIL'} 临时库已删除（含 wal/shm）")
        (passed if db_gone else failed).append("临时库已删除")
        if failed:
            print(f"  FAILED {len(failed)}: {failed}")
            return 1


if __name__ == "__main__":
    sys.exit(main())
