#!/usr/bin/env python3
"""Run51-A E2E 冒烟：表结构树搜索过滤（SQL 节点表树 + 数据源页浏览弹窗双入口）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5381/8131，可用环境变量 E2E51A_API_PORT / E2E51A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \
    scripts/e2e_run51_a_smoke.py

覆盖（对照验收清单，断言 20）：
1) API 准备：独立「业务库」夹具（与应用库分离，9 表：混合大小写表名
   OrderDetails、字段名 email/metric_name 供「字段命中」场景）→ 建数据源 +
   sql_source 流程；
2) UI-A SQL 节点表结构树（PropertyPanel schema-tree）：
   - 9 表全量渲染 + 搜索框存在；
   - 大写 ORDER → 3 表命中（user_orders/orders/OrderDetails，大小写不敏感），
     非命中表隐藏；
   - 字段名 email → 仅 UserProfiles 表保留（列命中），展开后仅 email 列可见、
     name 列隐藏（字段过滤生效）；
   - 表名 UserProfiles → 全列展示且主键图标保留（列类型/主键标识不丢）；
   - Esc 清空复原 9 表；无结果空态 + 「清空」按钮复原 9 表；
3) UI-B 数据源页「浏览表结构」弹窗：
   - 9 表卡全量；order → 3 表卡（大小写不敏感）；字段 metric → 仅
     analytics_daily，展开后仅 metric_name 行（类型/可空标识保留）；
   - 无结果空态 + 清空搜索复原 9 表；Esc 复原 9 表（输入框 Esc 只清搜索
     不关弹窗，Run51-A 语义）；
4) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含
   wal/shm、preview 配置）。

服务自管模式照 scripts/e2e_run50_e_smoke.py（5386/8136；本轮 5381/8131）。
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
API_PORT = int(os.environ.get("E2E51A_API_PORT", "5381"))
WEB_PORT = int(os.environ.get("E2E51A_WEB_PORT", "8131"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run51A表搜索冒烟"
DS_NAME_PREFIX = "Run51A库"
FLOW_NAME_PREFIX = "Run51A搜索"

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


def wait_for_count(page, sel: str, n: int, timeout: float = 15.0) -> bool:
    """轮询等待选择器命中数达到 n（React 状态更新后 DOM 重渲染）。timeout 单位：秒。"""
    deadline = time.time() + timeout
    last = -1
    while time.time() < deadline:
        try:
            c = page.locator(sel).count()
            if c == n:
                return True
            if c != last:
                last = c
                print(f"  [dbg] wait {sel} count={c} (want {n})", flush=True)
        except Exception:
            pass
        time.sleep(0.2)
    print(f"  [dbg] wait {sel} TIMEOUT (want {n}, last={last})", flush=True)
    return False


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run51a_{stamp}.db")       # 后端应用库（隔离）
    fx_path = Path(f"/tmp/datasail_run51a_fx_{stamp}.db")    # 「业务库」夹具：独立文件，避免与后端自身表混在一起
    preview_cfg = ROOT / "frontend" / "d51a-preview.config.ts"
    ds_id: int | None = None
    flow_id: int | None = None

    try:
        # ---------- 0b. 准备临时业务 sqlite 库：9 张表（混合大小写表名 + 独特字段名） ----------
        # 注意：与 DATASAIL_DATABASE_URL 应用库分开，表树只呈现这 9 张业务表。
        for p in (db_path, fx_path):
            if p.exists():
                p.unlink()
        conn = sqlite3.connect(fx_path)
        conn.executescript(
            """
            CREATE TABLE UserProfiles (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, email TEXT);
            CREATE TABLE user_orders (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, total REAL);
            CREATE TABLE orders (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, status TEXT);
            CREATE TABLE OrderDetails (id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, product_id INTEGER, qty INTEGER);
            CREATE TABLE products (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, price REAL);
            CREATE TABLE product_categories (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, parent_id INTEGER);
            CREATE TABLE analytics_daily (id INTEGER PRIMARY KEY AUTOINCREMENT, dt TEXT, metric_name TEXT);
            CREATE TABLE audit_trail (id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, actor TEXT);
            CREATE TABLE logs (ts TEXT, msg TEXT);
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
        env["DATASAIL_JWT_SECRET"] = f"run51a-{stamp}-secret-0123456789abcdef"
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
        # 早期诊断：6 秒后先看一眼后端是否存活（避免 _wait_ready 空转 120 次）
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
                    # read1 语义：只取已到达的数据，绝不等待 EOF（存活进程的管道不会 EOF）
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
        check("API 创建 sqlite 数据源（9 表库）", st == 201 and ds.get("id"), f"status={st}")
        ds_id = ds.get("id")

        st, fl = api(
            "/api/flows", "POST",
            {"name": f"{FLOW_NAME_PREFIX}-{stamp}", "description": "", "dsl": {
                "nodes": [{"id": "n1", "type": "sql_source", "label": "查", "position": {"x": 120, "y": 120},
                           "config": {"datasource_id": ds_id, "sql": "SELECT 1 AS x", "params": {}}}],
                "edges": [],
            }},
            admin,
        )
        check("API 建 sql_source 流程（表结构树随 config.datasource_id 加载）", st == 201 and fl.get("id"), f"status={st}")
        flow_id = fl.get("id")

        # ---------- 2. UI-A：SQL 节点表结构树搜索过滤（PropertyPanel schema-tree） ----------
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
            # 表结构树随数据源自动加载
            page.wait_for_selector("[data-testid=sql-tpl-insert-UserProfiles]", timeout=30000)

            tree_ins = page.locator('[data-testid=schema-tree] [data-testid^="sql-tpl-insert-"]')
            check(
                "UI-A：表结构树全量渲染 9 张表 + 搜索框存在",
                tree_ins.count() == 9
                and page.locator("[data-testid=sql-table-search]").count() == 1,
                "count=%d" % tree_ins.count(),
            )

            # 大写关键词 → 大小写不敏感命中 3 表
            page.fill("[data-testid=sql-table-search]", "ORDER")
            ok = wait_for_count(page, '[data-testid=schema-tree] [data-testid^="sql-tpl-insert-"]', 3)
            hit3 = (
                page.locator("[data-testid=sql-tpl-insert-user_orders]").count() == 1
                and page.locator("[data-testid=sql-tpl-insert-orders]").count() == 1
                and page.locator("[data-testid=sql-tpl-insert-OrderDetails]").count() == 1
            )
            check("UI-A：大写 ORDER → 3 表命中（大小写不敏感）", ok and hit3)
            check(
                "UI-A：非命中表隐藏（UserProfiles / products / logs 消失）",
                page.locator("[data-testid=sql-tpl-insert-UserProfiles]").count() == 0
                and page.locator("[data-testid=sql-tpl-insert-products]").count() == 0
                and page.locator("[data-testid=sql-tpl-insert-logs]").count() == 0,
            )

            # 字段名搜索：email 仅命中 UserProfiles（列命中，表保留）
            page.fill("[data-testid=sql-table-search]", "email")
            ok = wait_for_count(page, '[data-testid=schema-tree] [data-testid^="sql-tpl-insert-"]', 1)
            check(
                "UI-A：字段名 email → 仅 UserProfiles 表保留（列命中）",
                ok and page.locator('[data-testid=schema-tree] [data-testid=sql-tpl-insert-UserProfiles]').count() == 1,
            )
            # 展开 UserProfiles（自动展开的是 API 首表，未必是它）：列过滤生效——仅 email 列可见，name/id 列隐藏
            up_toggle = page.locator('[data-testid=schema-tree] [data-testid=sql-tpl-insert-UserProfiles]').locator("..").locator("button").first
            if "▸" in up_toggle.inner_text():
                up_toggle.click()
                page.wait_for_timeout(300)
            tree_txt = page.locator("[data-testid=schema-tree]").inner_text()
            check(
                "UI-A：字段过滤展开后仅 email 列可见（name 列隐藏）",
                "email" in tree_txt and "name" not in tree_txt and "id" not in tree_txt,
                f"tree={tree_txt[:120]!r}",
            )

            # 表名搜索 UserProfiles → 全列展示且主键图标保留（列类型/主键标识不丢）
            page.fill("[data-testid=sql-table-search]", "UserProfiles")
            ok = wait_for_count(page, '[data-testid=schema-tree] [data-testid^="sql-tpl-insert-"]', 1)
            up_toggle = page.locator('[data-testid=schema-tree] [data-testid=sql-tpl-insert-UserProfiles]').locator("..").locator("button").first
            if "▸" in up_toggle.inner_text():
                up_toggle.click()
                page.wait_for_timeout(300)
            tree_txt = page.locator("[data-testid=schema-tree]").inner_text()
            pk_icons = page.locator('[data-testid=schema-tree] [aria-label="主键"]').count()
            check(
                "UI-A：表名 UserProfiles → 全列展示且主键标识保留",
                ok and "email" in tree_txt and "name" in tree_txt and "id" in tree_txt and pk_icons == 1,
                f"pk_icons={pk_icons}",
            )

            # Esc 清空复原 9 表
            page.keyboard.press("Escape")
            ok = wait_for_count(page, '[data-testid=schema-tree] [data-testid^="sql-tpl-insert-"]', 9)
            check("UI-A：Esc 清空搜索 → 9 表全回", ok, "count=%d" % page.locator('[data-testid=schema-tree] [data-testid^="sql-tpl-insert-"]').count())

            # 无结果空态 + 「清空」按钮复原
            page.fill("[data-testid=sql-table-search]", "zzz_none")
            ok = wait_for_count(page, "[data-testid=sql-table-search-empty]", 1)
            empty_txt = page.locator("[data-testid=sql-table-search-empty]").inner_text()
            page.click("[data-testid=sql-table-search-empty] button")
            ok2 = wait_for_count(page, '[data-testid=schema-tree] [data-testid^="sql-tpl-insert-"]', 9)
            check(
                "UI-A：无结果空态提示 + 「清空」按钮复原 9 表",
                ok and "无匹配表" in empty_txt and ok2,
                f"empty={empty_txt[:60]!r}",
            )

            # ---------- 3. UI-B：数据源页「浏览表结构」弹窗搜索过滤 ----------
            page.goto(BASE + "/#/datasources", timeout=120000)
            page.wait_for_selector(f"text={ds_name}", timeout=60000)
            page.click('button:has-text("浏览")', timeout=30000)
            page.wait_for_selector("[data-testid=browse-tables]", timeout=60000)
            check(
                "UI-B：浏览弹窗全量 9 表卡",
                page.locator('[data-testid^="browse-table-"]').count() == 9,
                "count=%d" % page.locator('[data-testid^="browse-table-"]').count(),
            )

            # 小写 order → 3 表卡（大小写不敏感）
            page.fill("[data-testid=browse-search-input]", "order")
            ok = wait_for_count(page, '[data-testid^="browse-table-"]', 3)
            hit3b = (
                page.locator("[data-testid=browse-table-user_orders]").count() == 1
                and page.locator("[data-testid=browse-table-orders]").count() == 1
                and page.locator("[data-testid=browse-table-OrderDetails]").count() == 1
                and page.locator("[data-testid=browse-table-UserProfiles]").count() == 0
            )
            check("UI-B：order → 3 表卡、UserProfiles 隐藏（大小写不敏感）", ok and hit3b)

            # 字段名 metric → 仅 analytics_daily；展开后仅 metric_name 行（类型/可空保留）
            page.fill("[data-testid=browse-search-input]", "metric")
            ok = wait_for_count(page, '[data-testid^="browse-table-"]', 1)
            page.locator("[data-testid=browse-table-analytics_daily] button").first.click()
            card_txt = page.locator("[data-testid=browse-table-analytics_daily]").inner_text()
            check(
                "UI-B：字段 metric → 仅 analytics_daily；展开后仅 metric_name 行（类型/可空保留）",
                ok and "metric_name" in card_txt and "TEXT" in card_txt and "可空" in card_txt and "INTEGER" not in card_txt,
                f"card={card_txt[:120]!r}",
            )

            # 无结果空态 + 清空搜索复原
            page.fill("[data-testid=browse-search-input]", "no_such_xyz")
            ok = wait_for_count(page, "[data-testid=browse-search-empty]", 1)
            page.click("[data-testid=browse-search-empty] button")  # 清空搜索
            ok2 = wait_for_count(page, '[data-testid^="browse-table-"]', 9)
            check("UI-B：无结果空态 + 「清空搜索」复原 9 表", ok and ok2)

            # Esc 复原
            page.fill("[data-testid=browse-search-input]", "products")
            page.keyboard.press("Escape")
            ok = wait_for_count(page, '[data-testid^="browse-table-"]', 9)
            check("UI-B：Esc 清空搜索 → 9 表全回", ok, "count=%d" % page.locator('[data-testid^="browse-table-"]').count())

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
