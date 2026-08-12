#!/usr/bin/env python3
"""Run52-A E2E 冒烟：SQL 节点执行计划（EXPLAIN）——一键看优化器计划，不再靠猜。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5381/8131，可用环境变量 E2E52A_API_PORT / E2E52A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \
    scripts/e2e_run52_a_smoke.py

覆盖（对照验收清单，断言 22）：
1) API 层（explain 端点契约）：
   - sqlite EXPLAIN QUERY PLAN 返回 4 列 id/parent/notused/detail，
     detail 含「SCAN products」表扫描信息（建表插数后的真实计划）；
   - EXPLAIN 前缀可接受（EXPLAIN / EXPLAIN QUERY PLAN 都 200）；
   - 首 token 非 SELECT（DELETE）422 / 空 sql 422 / 不存在数据源 404 /
     越权 404（普通用户 explain 他人数据源）/ mssql 422 / limit=1 截断 1 行；
2) UI 层（PropertyPanel SQL 节点「执行计划」按钮 + 弹窗表格）：
   - sql-explain-btn 仅 sql 节点且有内容时可用（清空 SQL → 禁用态）；
   - 点击 → 弹窗表格展示计划行，detail 含「SCAN products」；
   - Esc 关闭弹窗；非法 SQL → toast 错误原文（含「写操作关键字」）且弹窗不打开；
   - 恢复合法 SQL 后再次查看 → 弹窗再现（计划行 ≥ 1）；
3) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置）；explain 不产生 FlowRun（流程运行历史保持 0 条）。

服务自管模式照 scripts/e2e_run51_a_smoke.py（同端口约定 5381/8131）。
"""
from __future__ import annotations

import json
import os
import select
import signal
import sqlite3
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
API_PORT = int(os.environ.get("E2E52A_API_PORT", "5381"))
WEB_PORT = int(os.environ.get("E2E52A_WEB_PORT", "8131"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run52A执行计划冒烟"
DS_NAME_PREFIX = "Run52A库"
FLOW_NAME_PREFIX = "Run52A计划"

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


def wait_for(page, sel: str, timeout: float = 15.0) -> bool:
    """轮询等待选择器出现（React 状态更新后 DOM 重渲染）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run52a_{stamp}.db")       # 后端应用库（隔离）
    fx_path = Path(f"/tmp/datasail_run52a_fx_{stamp}.db")    # 「业务库」夹具：独立文件
    preview_cfg = ROOT / "frontend" / "d52a-preview.config.ts"
    ds_id: int | None = None
    mssql_ds_id: int | None = None
    flow_id: int | None = None

    try:
        # ---------- 0b. 准备临时业务 sqlite 库：products 表 + 数据（EXPLAIN 计划要能扫到它） ----------
        for p in (db_path, fx_path):
            if p.exists():
                p.unlink()
        conn = sqlite3.connect(fx_path)
        conn.executescript(
            """
            CREATE TABLE products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                price REAL
            );
            INSERT INTO products (name, price) VALUES ('键盘', 299.0), ('鼠标', 99.0), ('显示器', 1299.0), ('笔记本', 5999.0);
            """
        )
        conn.commit()
        conn.close()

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
        env["DATASAIL_JWT_SECRET"] = f"run52a-{stamp}-secret-0123456789abcdef"
        backend_log: list[str] = []
        frontend_log: list[str] = []

        def _spawn(cmd, cwd):
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            _our_pgids.append(proc.pid)
            return proc

        backend_proc = _spawn(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            ROOT / "backend",
        )
        frontend_proc = _spawn(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            ROOT / "frontend",
        )
        time.sleep(6)
        if backend_proc.poll() is not None:
            print(f"[dbg] backend exited rc={backend_proc.returncode} early", flush=True)
            r, _, _ = select.select([backend_proc.stdout], [], [], 2) if backend_proc.stdout else (None, None, None)
            if r:
                print("[dbg] backend stderr:", os.read(backend_proc.stdout.fileno(), 65536).decode("utf-8", "replace")[:3000], flush=True)
        ready = _wait_ready()
        for log, proc in ((backend_log, backend_proc), (frontend_log, frontend_proc)):
            if proc.stdout is None:
                continue
            try:
                r, _, _ = select.select([proc.stdout], [], [], 2)
                if r:
                    log.append(os.read(proc.stdout.fileno(), 65536).decode("utf-8", "replace"))
            except Exception:
                pass
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), ready, f"db={db_path.name}")
        if not ready:
            print("  [backend log]", " | ".join(backend_log)[-1500:])
            print("  [frontend log]", " | ".join(frontend_log)[-1500:])

        # ---------- 1. 管理员登录 + 建 sqlite 数据源 + 建 sql_source 流程 ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        ds_name = f"{DS_NAME_PREFIX}-{stamp}"
        st, ds = api("/api/datasources", "POST", {"name": ds_name, "db_type": "sqlite", "options": {"path": str(fx_path)}}, admin)
        check("API 创建 sqlite 数据源（products 库）", st == 201 and ds.get("id"), f"status={st}")
        ds_id = ds.get("id")

        st, fl = api(
            "/api/flows", "POST",
            {"name": f"{FLOW_NAME_PREFIX}-{stamp}", "description": "", "dsl": {
                "nodes": [{"id": "n1", "type": "sql_source", "label": "查产品", "position": {"x": 120, "y": 120},
                           "config": {"datasource_id": ds_id, "sql": "SELECT * FROM products WHERE price > 100", "params": {}}}],
                "edges": [],
            }},
            admin,
        )
        check("API 建 sql_source 流程", st == 201 and fl.get("id"), f"status={st}")
        flow_id = fl.get("id")

        # ---------- 2. API 层：explain 端点契约 ----------
        st, plan = api(f"/api/datasources/{ds_id}/explain", "POST", {"sql": "SELECT * FROM products WHERE price > 100"}, admin)
        detail_all = "\n".join(str(r[3]) for r in plan.get("rows", [])) if st == 200 else ""
        check(
            "explain：200 + 4 列 id/parent/notused/detail",
            st == 200 and plan.get("columns") == ["id", "parent", "notused", "detail"] and len(plan.get("rows", [])) >= 1,
            f"status={st}",
        )
        check("explain：detail 含表扫描信息（SCAN products）", "SCAN products" in detail_all, f"detail={detail_all[:80]!r}")

        for sql in ("EXPLAIN SELECT * FROM products", "EXPLAIN QUERY PLAN SELECT * FROM products"):
            st2, _ = api(f"/api/datasources/{ds_id}/explain", "POST", {"sql": sql}, admin)
            check(f"explain：EXPLAIN 前缀可接受（{sql.split()[0:2]!r}）", st2 == 200, f"status={st2}")

        st, _ = api(f"/api/datasources/{ds_id}/explain", "POST", {"sql": "DELETE FROM products WHERE price > 100"}, admin)
        check("explain：首 token 非 SELECT（DELETE）→ 422", st == 422, f"status={st}")
        st, _ = api(f"/api/datasources/{ds_id}/explain", "POST", {"sql": "   "}, admin)
        check("explain：空 sql → 422", st == 422, f"status={st}")
        st, _ = api(f"/api/datasources/99999/explain", "POST", {"sql": "SELECT 1"}, admin)
        check("explain：不存在数据源 → 404", st == 404, f"status={st}")

        # 越权：普通用户 alice explain 管理员的库 → 404
        api("/api/users", "POST", {"username": "alice", "password": "pw123456"}, admin)
        st, login2 = api("/api/auth/login", "POST", {"username": "alice", "password": "pw123456"})
        alice = login2.get("access_token", "")
        st, _ = api(f"/api/datasources/{ds_id}/explain", "POST", {"sql": "SELECT 1"}, alice)
        check("explain：越权（他人数据源）→ 404", st == 404 and bool(alice), f"status={st}")

        # mssql：无直接等价 → 422（创建即返回，不要求连接成功）
        st, mds = api("/api/datasources", "POST", {"name": "Run52A-mssql", "db_type": "mssql", "host": "127.0.0.1", "port": 1433, "database": "x", "username": "sa", "password": "x"}, admin)
        mssql_ds_id = mds.get("id") if st == 201 else None
        st, mres = api(f"/api/datasources/{mssql_ds_id}/explain", "POST", {"sql": "SELECT 1"}, admin)
        check("explain：mssql → 422 提示不支持", st == 422 and "EXPLAIN" in str(mres.get("detail", "")), f"status={st} detail={mres.get('detail','')[:50]!r}")

        st, plan1 = api(f"/api/datasources/{ds_id}/explain", "POST", {"sql": "SELECT * FROM products", "limit": 1}, admin)
        check("explain：limit=1 → 只返回 1 行", st == 200 and len(plan1.get("rows", [])) == 1, f"status={st} rows={len(plan1.get('rows', []))}")

        # explain 不落运行历史：流程运行次数仍为 0（无 FlowRun 行）
        st2, stats = api(f"/api/flows/{flow_id}/stats", token=admin)
        check("explain：不产生运行历史（流程 stats 总运行数 = 0）", st2 == 200 and stats.get("total") == 0, f"stats={stats.get('total')}")

        # ---------- 3. UI 层：SQL 节点「执行计划」按钮 + 弹窗 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.set_default_timeout(60000)
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(admin)})")
            page.goto(BASE + f"/#/flows/{flow_id}", timeout=120000)
            page.wait_for_selector('[data-node-type="sql_source"].ds-node-card', timeout=60000)
            page.locator('[data-node-type="sql_source"].ds-node-card').first.click()
            page.wait_for_selector("[data-testid=sql-editor]", timeout=60000)
            page.wait_for_selector("[data-testid=sql-explain-btn]", timeout=30000)

            btn = page.locator("[data-testid=sql-explain-btn]")
            check("UI：执行计划按钮存在（仅 sql 节点渲染）", btn.count() == 1)
            check("UI：SQL 有内容 → 按钮可用", not btn.is_disabled())

            # 点击 → 弹窗表格展示计划行，detail 含表扫描信息
            btn.click()
            ok = wait_for(page, "[data-testid=explain-dialog]", timeout=20)
            dlg = page.locator("[data-testid=explain-dialog]")
            txt = dlg.inner_text() if dlg.count() else ""
            row_n = page.locator("[data-testid=explain-row]").count()
            check("UI：点击执行计划 → 弹窗表格出现（列头 + 计划行）", ok and row_n >= 1 and "detail" in txt, f"rows={row_n}")
            check("UI：计划行含对应表名（SCAN products）", ok and "SCAN products" in txt, f"txt={txt[:100]!r}")

            # Esc 关闭弹窗（React Flow 全局 Escape 会顺带取消节点选中，需重新点选节点）
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
            check("UI：Esc 关闭弹窗", page.locator("[data-testid=explain-dialog]").count() == 0)
            page.locator('[data-node-type="sql_source"].ds-node-card').first.click()
            page.wait_for_selector("[data-testid=sql-editor]", timeout=30000)

            # 清空 SQL → 按钮禁用态
            page.fill("[data-testid=sql-editor]", "")
            page.wait_for_timeout(300)
            check("UI：清空 SQL → 按钮禁用", btn.is_disabled())

            # 非法 SQL → toast 错误原文且弹窗不打开
            page.fill("[data-testid=sql-editor]", "DELETE FROM products WHERE price > 100")
            page.wait_for_timeout(300)
            check("UI：填非法 SQL → 按钮恢复可用", not btn.is_disabled())
            btn.click()
            # 轮询等待 sqlguard 422 的 toast 错误原文（首 token 非 SELECT → 「只允许 SELECT 查询语句」；
            # 页面上可能同时有其他 toast，按文本精确定位）
            kw_toast = '[role=status]:has-text("只允许 SELECT 查询语句")'
            toast_ok = wait_for(page, kw_toast, timeout=10)
            toast_txt = page.locator(kw_toast).first.inner_text() if toast_ok else ""
            check(
                "UI：非法 SQL → toast 错误原文（只允许 SELECT 查询语句）且弹窗不打开",
                toast_ok and page.locator("[data-testid=explain-dialog]").count() == 0,
                f"toast={toast_txt[:80]!r}",
            )

            # 恢复合法 SQL → 再次查看 → 弹窗再现
            page.fill("[data-testid=sql-editor]", "SELECT * FROM products WHERE price > 100")
            page.wait_for_timeout(300)
            check("UI：恢复合法 SQL → 按钮可用", not btn.is_disabled())
            btn.click()
            ok2 = wait_for(page, "[data-testid=explain-dialog]", timeout=20)
            txt2 = page.locator("[data-testid=explain-dialog]").inner_text() if page.locator("[data-testid=explain-dialog]").count() else ""
            check("UI：再次执行计划 → 弹窗再现且含表名", ok2 and "SCAN products" in txt2, f"txt2={txt2[:100]!r}")

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            if page_errors or js_errors:
                print(f"  [dbg] UI 期间 js={js_errors[:4]} page={page_errors[:4]}", flush=True)
            browser.close()

        # ---------- 4. 清理冒烟数据（流程 + 数据源） + 结束零残留复核 ----------
        if flow_id:
            api(f"/api/flows/{flow_id}", "DELETE", token=admin)
            api(f"/api/flows/{flow_id}/permanent", "DELETE", token=admin)
        if ds_id:
            api(f"/api/datasources/{ds_id}", "DELETE", token=admin)
        if mssql_ds_id:
            api(f"/api/datasources/{mssql_ds_id}", "DELETE", token=admin)
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        for p in (db_path, fx_path):
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass
        time.sleep(0.5)
        residue = [port for port in PORTS if subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True).stdout.strip()]
        db_left = any(
            p.with_name(p.name + s).exists()
            for p in (db_path, fx_path)
            for s in ("", "-wal", "-shm")
        )
        cfg_left = preview_cfg.exists()
        check("结束零残留（无监听 / 临时库含 wal/shm / preview 配置）", not residue and not db_left and not cfg_left)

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
        for p in (db_path, fx_path):
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    main()
