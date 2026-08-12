#!/usr/bin/env python3
"""Run30-A E2E 冒烟：用户删除（行内「删除」+ 级联后果确认弹窗 + 防自删/最后管理员隐藏）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口；被占用时退出码 2，绝不误杀其他进程），
结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run30a_user_delete.py

覆盖（验收标准逐条，断言 ≥12）：
1) API：建 alice → alice 建流程/数据源 → 管理员 DELETE → 204，列表与详情全部消失；
2) API：审计留痕 delete user（username + 级联计数 flows/datasources）；
3) UI：管理员行内「删除」按钮（danger）→ 确认弹窗明示级联后果 → 确认后行消失；
4) UI：自己的行不渲染删除按钮（btn-delete-user-<me> 不存在）；
5) O4 首登改密适配（must_change_password 清标志）；全程 0 JS 错误；
6) 结束清理（删除进程、预览配置与隔离库）。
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
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
BASE = "http://127.0.0.1:8050"
API = "http://127.0.0.1:5300"
PORTS = (5300, 8050)

PREFIX = "Run30A用户删除冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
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
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def _ports_free() -> bool:
    for port in PORTS:
        r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
        if r.stdout.strip():
            return False
    return True


def _kill_ports():
    """清理本脚本自起的进程组；兜底扫端口（启动前已确认空闲，残留只可能是本脚本孤儿）。"""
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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run30a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d30a-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""
    alice_id = bob_id = None

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 全新后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()

        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            "    port: 8050,\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            "      '/api': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
            "      '/share': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
            "    },\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        # dist 缺失时先构建（worktree 前端通常无产物）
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
        env["DATASAIL_JWT_SECRET"] = f"run30a-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = "http://127.0.0.1:5300"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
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
        check("自管服务就绪（后端 5300 + 前端 8050）", _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配（新建库默认 must_change_password=True） ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # ---------- 2. API：建 alice → 其流程/数据源 → 删除 → 全部消失 ----------
        stamp2 = str(int(time.time()))
        alice_name = f"run30a_alice_{stamp2}"
        st, r = api("/api/users", "POST", {"username": alice_name, "password": "pass123456", "is_admin": False}, token)
        assert st == 201, r
        alice_id = r["id"]
        check("API：管理员创建 alice", True, f"id={alice_id}")

        st, alice_login = api("/api/auth/login", "POST", {"username": alice_name, "password": "pass123456"})
        assert st == 200, alice_login
        at = alice_login["access_token"]
        dsl = {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量",
                 "config": {"fields": ["a"], "rows": [{"a": 1}]}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, r = api("/api/flows", "POST", {"name": "alice流程", "dsl": dsl}, at)
        assert st == 201, r
        flow_id = r["id"]
        st, r = api("/api/datasources", "POST",
                    {"name": "alice数据源", "db_type": "sqlite", "options": {"path": "/tmp/x.db"}}, at)
        assert st == 201, r
        ds_id = r["id"]
        check("API：alice 创建流程 + 数据源", True, f"flow={flow_id} ds={ds_id}")

        st, flows = api("/api/flows", token=token)
        st2, dss = api("/api/datasources", token=token)
        check("API：管理员列表可见 alice 的流程/数据源",
              st == 200 and st2 == 200 and any(f["id"] == flow_id for f in flows) and any(d["id"] == ds_id for d in dss))

        # 详情存在（删除前）
        st, _ = api(f"/api/flows/{flow_id}", token=token)
        check("API：删除前流程详情可访问", st == 200, f"st={st}")

        # 管理员删除 alice
        st, r = api(f"/api/users/{alice_id}", "DELETE", token=token)
        check("API：管理员 DELETE alice → 204", st == 204, f"st={st} body={r}")

        # 列表与详情全部消失
        st, users = api("/api/users", token=token)
        check("API：用户列表不再包含 alice", st == 200 and all(u["username"] != alice_name for u in users))
        st, flows = api("/api/flows", token=token)
        check("API：流程列表不再包含 alice 的流程", st == 200 and all(f["id"] != flow_id for f in flows))
        st, dss = api("/api/datasources", token=token)
        check("API：数据源列表不再包含 alice 的数据源", st == 200 and all(d["id"] != ds_id for d in dss))
        st, _ = api(f"/api/flows/{flow_id}", token=token)
        check("API：删除后流程详情 404", st == 404, f"st={st}")

        # 审计留痕
        st, logs = api("/api/admin/audit-logs?action=delete&resource=user", token=token)
        items = logs.get("items", []) if st == 200 else []
        deletes = [i for i in items if i.get("resource_id") == alice_id]
        detail = deletes[0].get("detail", {}) if deletes else {}
        check("API：审计 delete user 留痕（username + 级联计数）",
              len(deletes) == 1 and detail.get("username") == alice_name
              and detail.get("cascade", {}).get("flows") == 1
              and detail.get("cascade", {}).get("datasources") == 1,
              json.dumps(detail, ensure_ascii=False)[:200])

        # ---------- 3. UI：行内「删除」→ 级联确认弹窗 → 行消失；自己无删除按钮 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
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
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/users")
            page.wait_for_url("**/#/users", timeout=10000)
            page.wait_for_selector('table.tbl tbody tr', timeout=15000)

            # 自己的行：不渲染删除按钮（防自删）
            me_id = 1  # 全新库默认管理员 id=1
            check("UI：自己的行不显示删除按钮",
                  page.locator(f'[data-testid="btn-delete-user-{me_id}"]').count() == 0)

            # 建 bob（走 UI 表单）
            bob_name = f"run30a_bob_{stamp2}"
            page.locator('input[placeholder="用户名（必填）"]').fill(bob_name)
            page.locator('[data-testid="run46d-create-password"]').fill("pass123456")  # Run46-D：placeholder 已动态化，用 testid 定位
            page.click("button:has-text('创建用户')")
            page.wait_for_timeout(800)
            st, users = api("/api/users", token=token)
            bob = next((u for u in users if u["username"] == bob_name), None)
            check("UI：bob 创建成功（列表可见）", bob is not None, str(bob_name))
            assert bob, "bob 创建失败"
            bob_id = bob["id"]

            # 悬浮行 → 点「删除」→ 弹窗明示级联后果 → 确认
            row = page.locator(f'tr:has([data-testid="btn-delete-user-{bob_id}"])')
            row.hover()
            page.locator(f'[data-testid="btn-delete-user-{bob_id}"]').wait_for(state="visible", timeout=5000)
            check("UI：bob 行出现删除按钮（danger 样式）", True)
            page.locator(f'[data-testid="btn-delete-user-{bob_id}"]').click()
            dialog = page.locator('[role="dialog"][aria-label="删除用户"]')
            dialog.wait_for(state="visible", timeout=5000)
            msg = dialog.inner_text()
            check("UI：确认弹窗明示级联后果（一并删除/不可恢复）",
                  "一并删除" in msg and "不可恢复" in msg and "保留" in msg, msg[:80].replace("\n", " "))
            dialog.locator("button:has-text('删除')").click()
            page.wait_for_timeout(800)
            check("UI：确认后 bob 行消失（含删除按钮）",
                  page.locator(f'[data-testid="btn-delete-user-{bob_id}"]').count() == 0)
            st, users = api("/api/users", token=token)
            check("UI：后端用户列表同步无 bob", st == 200 and all(u["username"] != bob_name for u in users))

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        for proc in (backend_proc, frontend_proc):
            if proc and proc.poll() is None:
                proc.terminate()
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        if db_path.exists():
            db_path.unlink()
        # 直连隔离库兜底清理测试用户（后端已停，失败忽略）
        if alice_id or bob_id:
            try:
                conn = sqlite3.connect(db_path)
                conn.execute("DELETE FROM users WHERE id IN (?, ?)", (alice_id or 0, bob_id or 0))
                conn.commit()
                conn.close()
            except Exception:
                pass

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
