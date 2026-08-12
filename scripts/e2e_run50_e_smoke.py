#!/usr/bin/env python3
"""Run50-E 冒烟：SQL 节点 INSERT/UPDATE 模板生成（回写目标表向导）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5386/8136，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run50-E 验收）：
1) UI 模板生成：临时 sqlite 库建 products（id INTEGER PK AUTOINCREMENT, name TEXT,
   price REAL, qty INTEGER）+ logs（无主键）→ API 建数据源 + sql_source 流程 →
   编辑器表结构树：
   - INSERT（默认勾选「排除主键」）：INSERT INTO products (name, price, qty) VALUES ({{p1}}, {{p2}}, {{p3}})
   - 取消勾选 → INSERT 含主键列：INSERT INTO products (id, name, price, qty) VALUES ({{p1}}, {{p2}}, {{p3}}, {{p4}})
   - UPDATE（主键检测）：UPDATE products SET name = {{p1}}, price = {{p2}}, qty = {{p3}} WHERE id = {{pkey}}
   - 无主键表 logs 的 UPDATE：SET 骨架 + 行尾注释 + 面板提示「无主键，请手动补充 WHERE」
   - SELECT 按钮回归：SELECT * FROM products
2) sqlguard 只读口径：含 INSERT 模板的流程创建即 422（「只允许 SELECT 查询语句」）——
   保存/发布/试运行统一拦截（文档口径：模板生成的是可编辑文本，用户在目标库
   客户端执行回写）；拦截零副作用断言（products 仍 0 行）；
3) 模板可执行性：把 {{pN}} 换成实际值后直接对临时 sqlite 库执行（模拟用户在
   目标库客户端回写）→ INSERT 落库断言 → UPDATE 改值再断言；
4) 全程 0 JS error；结束清理（冒烟流程 + 数据源 + 进程 + 临时库含 wal/shm +
   预览配置，并复核 5386/8136 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run50_e_smoke.py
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
API_PORT = int(os.environ.get("E2E50E_API_PORT", "5386"))
WEB_PORT = int(os.environ.get("E2E50E_WEB_PORT", "8136"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run50E INSERT/UPDATE 模板冒烟"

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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run50e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d50e-preview.config.ts"
    admin_token = ""
    flow_ui: int | None = None
    ds_id: int | None = None

    try:
        # ---------- 0b. 准备临时 sqlite 目标库：带主键表 + 无主键表 ----------
        if db_path.exists():
            db_path.unlink()
        conn = sqlite3.connect(db_path)
        conn.executescript(
            """
            CREATE TABLE products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                price REAL,
                qty INTEGER
            );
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
        env["DATASAIL_JWT_SECRET"] = f"run50e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 建数据源 + 建流程 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200)
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        st, ds = http("/api/datasources", "POST", {"name": f"Run50E库-{stamp}", "db_type": "sqlite", "options": {"path": str(db_path)}}, admin_token)
        check("API 创建 sqlite 数据源", st == 201 and ds.get("id"), f"status={st}")
        ds_id = ds.get("id")

        # 空 SQL 流程：UI 模板生成场景（sql_source 需合法只读 SQL 才能保存，模板生成会替换编辑框内容）
        st, fl = http(
            "/api/flows", "POST",
            {"name": f"Run50E模板-{stamp}", "description": "", "dsl": {
                "nodes": [{"id": "n1", "type": "sql_source", "label": "查", "position": {"x": 120, "y": 120},
                           "config": {"datasource_id": ds_id, "sql": "SELECT 1 AS x", "params": {}}}],
                "edges": [],
            }},
            admin_token,
        )
        check("API 建 sql_source 流程（空 SQL）", st == 201 and fl.get("id"), f"status={st}")
        flow_ui = fl.get("id")

        # 含 INSERT 模板的流程：sqlguard 只读口径——保存即拦（build_flow_model 在
        # 建流程/保存/发布/试运行统一校验 SQL 只读，写语句一律 422）
        st, flg = http(
            "/api/flows", "POST",
            {"name": f"Run50E写SQL-{stamp}", "description": "", "dsl": {
                "nodes": [{"id": "n1", "type": "sql_source", "label": "查", "position": {"x": 120, "y": 120},
                           "config": {"datasource_id": ds_id,
                                      "sql": "INSERT INTO products (name, price, qty) VALUES ({{p1}}, {{p2}}, {{p3}})",
                                      "params": {}}}],
                "edges": [],
            }},
            admin_token,
        )
        guard_msg = json.dumps(flg, ensure_ascii=False)
        check("sqlguard 拦截写语句：含 INSERT 模板的流程保存 422 + 只读提示",
              st == 422 and "只允许 SELECT" in guard_msg,
              f"status={st} detail={str(flg)[:110]}")
        conn = sqlite3.connect(db_path)
        n0 = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        conn.close()
        check("拦截零副作用：products 仍 0 行（模板未被偷偷执行）", n0 == 0, f"rows={n0}")

        # ---------- 2. UI：表结构树 → INSERT / UPDATE 模板生成 ----------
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

            page.goto(BASE + f"/#/flows/{flow_ui}")
            page.wait_for_selector('[data-node-type="sql_source"].ds-node-card', timeout=30000)
            page.locator('[data-node-type="sql_source"].ds-node-card').first.click()
            page.wait_for_selector("[data-testid=sql-editor]", timeout=30000)
            # 表结构树随数据源自动加载（节点 config 已带 datasource_id）
            page.wait_for_selector("[data-testid=sql-tpl-insert-products]", timeout=30000)
            check("表结构树出现 products / logs 两表（INSERT/UPDATE 按钮渲染）",
                  page.locator("[data-testid=sql-tpl-insert-products]").count() == 1
                  and page.locator("[data-testid=sql-tpl-update-products]").count() == 1
                  and page.locator("[data-testid=sql-tpl-insert-logs]").count() == 1
                  and page.locator("[data-testid=sql-tpl-update-logs]").count() == 1)

            editor = page.locator("[data-testid=sql-editor]")

            # --- INSERT：默认勾选「排除主键」→ 不含 id ---
            editor.fill("")
            page.click("[data-testid=sql-tpl-insert-products]")
            page.wait_for_timeout(200)
            got = editor.input_value()
            check("INSERT 模板（默认排除主键）：不含 id，{{p1..3}} 占位",
                  got == "INSERT INTO products (name, price, qty) VALUES ({{p1}}, {{p2}}, {{p3}})", got)

            # --- INSERT：取消「排除主键」→ 含主键列 id ---
            editor.fill("")
            page.click("[data-testid=sql-tpl-skip-pk]")  # 取消勾选
            page.click("[data-testid=sql-tpl-insert-products]")
            page.wait_for_timeout(200)
            got = editor.input_value()
            check("INSERT 模板（取消排除主键）：含 id 列，{{p1..4}} 占位",
                  got == "INSERT INTO products (id, name, price, qty) VALUES ({{p1}}, {{p2}}, {{p3}}, {{p4}})", got)
            note = page.locator("[data-testid=sql-tpl-note]").first.inner_text() if page.locator("[data-testid=sql-tpl-note]").count() else ""
            check("INSERT 反馈提示：已插入 + 只读说明", "已插入 INSERT 模板" in note and "sqlguard" in note, note)

            # --- UPDATE：主键检测 → WHERE id = {{pkey}} ---
            editor.fill("")
            page.click("[data-testid=sql-tpl-update-products]")
            page.wait_for_timeout(200)
            got = editor.input_value()
            check("UPDATE 模板（主键检测）：SET 非主键列 + WHERE id = {{pkey}}",
                  got == "UPDATE products SET name = {{p1}}, price = {{p2}}, qty = {{p3}} WHERE id = {{pkey}}", got)

            # --- UPDATE：无主键表 → SET 骨架 + 行尾注释 + 面板提示 ---
            editor.fill("")
            page.click("[data-testid=sql-tpl-update-logs]")
            page.wait_for_timeout(200)
            got = editor.input_value()
            check("UPDATE 模板（无主键表）：SET 骨架 + 行尾注释提示手动补 WHERE",
                  got == "UPDATE logs SET ts = {{p1}}, msg = {{p2}} -- ⚠ 该表无主键，请手动补充 WHERE 条件", got)
            note = page.locator("[data-testid=sql-tpl-note]").first.inner_text() if page.locator("[data-testid=sql-tpl-note]").count() else ""
            check("无主键反馈提示：请手动补充 WHERE", "无主键" in note and "手动补充 WHERE" in note, note)

            # --- SELECT 回归：原按钮不受影响（定位 products 行内的 SELECT 按钮） ---
            editor.fill("")
            page.locator("[data-testid=sql-tpl-insert-products]").locator("..").locator("button").nth(1).click()
            page.wait_for_timeout(200)
            got = editor.input_value()
            check("SELECT 模板回归：SELECT * FROM products", got == "SELECT * FROM products", got)

            browser.close()
        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 3. 模板可执行性：占位符换实际值 → 目标库客户端等价执行 ----------
        conn = sqlite3.connect(db_path)
        # 生成器产出的 INSERT 模板（与 UI 断言同文本）→ 用户替换 {{pN}}
        insert_tpl = "INSERT INTO products (name, price, qty) VALUES ({{p1}}, {{p2}}, {{p3}})"
        insert_sql = insert_tpl.replace("{{p1}}", "'手机'").replace("{{p2}}", "1999").replace("{{p3}}", "3")
        conn.execute(insert_sql)
        conn.commit()
        rows = conn.execute("SELECT id, name, price, qty FROM products").fetchall()
        check("INSERT 模板落地：数据写入目标库（1 行，字段值正确）",
              len(rows) == 1 and rows[0][1:] == ("手机", 1999, 3), f"rows={rows}")

        update_tpl = "UPDATE products SET name = {{p1}}, price = {{p2}}, qty = {{p3}} WHERE id = {{pkey}}"
        update_sql = (update_tpl.replace("{{p1}}", "'平板'").replace("{{p2}}", "2999").replace("{{p3}}", "5").replace("{{pkey}}", str(rows[0][0])))
        conn.execute(update_sql)
        conn.commit()
        rows2 = conn.execute("SELECT id, name, price, qty FROM products").fetchall()
        check("UPDATE 模板落地：按主键改值成功（再查断言）",
              len(rows2) == 1 and rows2[0][1:] == ("平板", 2999, 5), f"rows={rows2}")
        conn.close()

        # ---------- 4. 清理冒烟数据（流程 + 数据源） ----------
        if flow_ui:
            http(f"/api/flows/{flow_ui}", "DELETE", token=admin_token)
            http(f"/api/flows/{flow_ui}/permanent", "DELETE", token=admin_token)
        if ds_id:
            http(f"/api/datasources/{ds_id}", "DELETE", token=admin_token)
        st, runs = http("/api/flows", token=admin_token)
        leftover = [f["name"] for f in runs if str(f["id"]) == str(flow_ui)]
        check("冒烟流程已清理", not leftover, f"leftover={leftover}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        time.sleep(1)
        for pth in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
        ports_free = _ports_free()
        leftovers = [p for p in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg) if p.exists()]
        print(f"  清理复核：端口 {'空闲' if ports_free else '仍被占用!'} 临时文件残留 {[p.name for p in leftovers] or '无'}")
        if not ports_free or leftovers:
            print("  残留告警：清理不彻底，请人工检查")


if __name__ == "__main__":
    sys.exit(main())
