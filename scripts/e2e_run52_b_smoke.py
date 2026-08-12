#!/usr/bin/env python3
"""Run52-B E2E 冒烟：数据源表数据预览——浏览弹窗每表「预览」按钮 → 嵌入预览区。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5382/8132，可用环境变量 E2E52B_API_PORT / E2E52B_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run52_b_smoke.py

覆盖（对照验收清单，断言 18）：
1) API 准备：独立「业务库」夹具（与应用库分离：customers 3 行 / typed_tbl
   含 datetime+blob / empty_tbl 空表 / "order detail" 特殊表名）→ 建数据源；
2) API 契约：preview 返回列头/行/总行数；datetime→字符串、blob→字符串；
   空表 rows=[] total=0；limit=201→422；表名不在白名单→422；不存在数据源→404；
3) UI：数据源页「浏览表结构」弹窗：
   - 每表行有「预览」小按钮（data-testid=preview-{table}，含空格表名）；
   - 点预览 → 嵌入预览区出现：列头 + 数据行（Alice）+「共 3 行 · 前 3 行」；
   - 弹窗内切换：点 typed_tbl 预览 → 内容直接换成 datetime 字符串行；点
     empty_tbl → 「表为空」空态 + 共 0 行；再点回 customers → Alice 回显；
   - 「关闭」按钮收起预览区；再点预览可重新打开；
4) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含
   wal/shm、preview 配置）。

服务自管模式照 scripts/e2e_run51_a_smoke.py（5381/8131；本轮 5382/8132）。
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
API_PORT = int(os.environ.get("E2E52B_API_PORT", "5382"))
WEB_PORT = int(os.environ.get("E2E52B_WEB_PORT", "8132"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run52B表预览冒烟"
DS_NAME_PREFIX = "Run52B库"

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
    db_path = Path(f"/tmp/datasail_run52b_{stamp}.db")       # 后端应用库（隔离）
    fx_path = Path(f"/tmp/datasail_run52b_fx_{stamp}.db")    # 「业务库」夹具
    preview_cfg = ROOT / "frontend" / "d52b-preview.config.ts"
    ds_id: int | None = None

    try:
        # ---------- 0b. 准备临时业务 sqlite 库：常规表 + 特殊表名 + 空表 + 类型多样表 ----------
        for p in (db_path, fx_path):
            if p.exists():
                p.unlink()
        conn = sqlite3.connect(fx_path)
        conn.executescript(
            """
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, amount REAL, city TEXT);
            INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
            INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
            INSERT INTO customers VALUES (3, 'Carol', 880.0, 'Beijing');
            CREATE TABLE "order detail" (order_id INTEGER PRIMARY KEY, note TEXT);
            INSERT INTO "order detail" VALUES (1, 'x');
            CREATE TABLE empty_tbl (id INTEGER PRIMARY KEY, label TEXT);
            CREATE TABLE typed_tbl (id INTEGER PRIMARY KEY, ts DATETIME, blob_col BLOB);
            INSERT INTO typed_tbl VALUES (1, '2024-06-01 10:20:30', x'616263');
            INSERT INTO typed_tbl VALUES (2, '2024-06-02 11:22:33', x'646566');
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
        env["DATASAIL_JWT_SECRET"] = f"run52b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 管理员登录 + 建 sqlite 数据源 ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        ds_name = f"{DS_NAME_PREFIX}-{stamp}"
        st, ds = api("/api/datasources", "POST", {"name": ds_name, "db_type": "sqlite", "options": {"path": str(fx_path)}}, admin)
        check("API 创建 sqlite 数据源（4 表库）", st == 201 and ds.get("id"), f"status={st}")
        ds_id = ds.get("id")

        # ---------- 2. API 契约：预览端点 ----------
        st, pv = api(f"/api/datasources/{ds_id}/tables/customers/preview", token=admin)
        check(
            "API：customers 预览 200 + 列头/3 行/共 3 行",
            st == 200
            and [c["name"] for c in pv["columns"]] == ["id", "name", "amount", "city"]
            and pv["total"] == 3
            and pv["rows"] == [[1, "Alice", 1200.0, "Beijing"], [2, "Bob", 300.0, "Shanghai"], [3, "Carol", 880.0, "Beijing"]],
            f"status={st} total={pv.get('total')}",
        )

        st, pv = api(f"/api/datasources/{ds_id}/tables/typed_tbl/preview", token=admin)
        check(
            "API：typed_tbl 预览 datetime→字符串、blob→字符串",
            st == 200
            and pv["rows"][0][1] == "2024-06-01 10:20:30"
            and pv["rows"][0][2] == "abc"
            and pv["total"] == 2,
            f"row0={pv.get('rows', [None])[0]}",
        )

        st, pv = api(f"/api/datasources/{ds_id}/tables/empty_tbl/preview", token=admin)
        check("API：空表预览 rows=[] total=0", st == 200 and pv["rows"] == [] and pv["total"] == 0, f"status={st}")

        st, _ = api(f"/api/datasources/{ds_id}/tables/customers/preview?limit=201", token=admin)
        check("API：limit=201 超上限 → 422", st == 422, f"status={st}")

        st, _ = api(f"/api/datasources/{ds_id}/tables/users/preview", token=admin)
        check("API：表名不在白名单 → 422", st == 422, f"status={st}")

        st, _ = api("/api/datasources/999/tables/customers/preview", token=admin)
        check("API：不存在数据源 → 404", st == 404, f"status={st}")

        # ---------- 3. UI：浏览弹窗 → 预览按钮 → 嵌入预览区 → 切换/空态/关闭 ----------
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
            page.goto(BASE + "/#/datasources", timeout=120000)
            page.wait_for_selector(f"text={ds_name}", timeout=60000)
            page.click('button:has-text("浏览")', timeout=30000)
            page.wait_for_selector("[data-testid=browse-tables]", timeout=60000)

            # 每表行预览按钮存在（含特殊表名「order detail」）
            btns = {
                "customers": page.locator('[data-testid="preview-customers"]').count(),
                "order detail": page.locator('[data-testid="preview-order detail"]').count(),
                "empty_tbl": page.locator('[data-testid="preview-empty_tbl"]').count(),
                "typed_tbl": page.locator('[data-testid="preview-typed_tbl"]').count(),
            }
            check("UI：每表行有「预览」按钮（含空格表名）", all(v == 1 for v in btns.values()), str(btns))

            # 预览区初始不存在
            check("UI：预览区初始未渲染", page.locator("[data-testid=preview-section]").count() == 0)

            # 点 customers 预览 → 嵌入预览区：列头 + 数据行 + 共 N 行
            page.click('[data-testid="preview-customers"]', timeout=30000)
            page.wait_for_selector("[data-testid=preview-section]", timeout=30000)
            page.wait_for_selector("[data-testid=preview-table]", timeout=30000)
            total_txt = page.locator("[data-testid=preview-total]").inner_text()
            table_txt = page.locator("[data-testid=preview-table]").inner_text()
            check(
                "UI：预览区出现列头 + 数据行（Alice/Bob/Carol）",
                "Alice" in table_txt and "Bob" in table_txt and "Carol" in table_txt and "name" in table_txt and "amount" in table_txt,
                f"table={table_txt[:100]!r}",
            )
            check("UI：「共 N 行 · 前 N 行」提示正确", total_txt.strip() == "共 3 行 · 前 3 行", f"total={total_txt.strip()!r}")

            # 弹窗内切换表：点 typed_tbl → 内容直接切换（datetime 字符串行）
            page.click('[data-testid="preview-typed_tbl"]', timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-table]') && document.querySelector('[data-testid=preview-table]').innerText.includes('2024-06-01 10:20:30')",
                timeout=30000,
            )
            section_txt = page.locator("[data-testid=preview-section]").inner_text()
            total_txt2 = page.locator("[data-testid=preview-total]").inner_text()
            check(
                "UI：切换 typed_tbl → datetime 字符串 + blob 解码 + 共 2 行",
                "预览数据：typed_tbl" in section_txt
                and "2024-06-01 10:20:30" in section_txt
                and "abc" in section_txt
                and total_txt2.strip() == "共 2 行 · 前 2 行",
                f"total={total_txt2.strip()!r}",
            )

            # 切换空表 → 「表为空」空态 + 共 0 行
            page.click('[data-testid="preview-empty_tbl"]', timeout=30000)
            page.wait_for_function(
                "() => { const s = document.querySelector('[data-testid=preview-section]'); return s && s.innerText.includes('表为空') }",
                timeout=30000,
            )
            section_txt = page.locator("[data-testid=preview-section]").inner_text()
            total_txt3 = page.locator("[data-testid=preview-total]").inner_text()
            check(
                "UI：切换 empty_tbl → 「表为空」空态 + 共 0 行",
                "表为空" in section_txt and total_txt3.strip() == "共 0 行 · 前 0 行",
                f"total={total_txt3.strip()!r}",
            )
            check("UI：空表无数据表格渲染", page.locator("[data-testid=preview-table]").count() == 0)

            # 再切回 customers → Alice 回显（双向切换刷新）
            page.click('[data-testid="preview-customers"]', timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-table]') && document.querySelector('[data-testid=preview-table]').innerText.includes('Alice')",
                timeout=30000,
            )
            check("UI：再切回 customers → Alice 回显（切换刷新生效）", True)

            # 关闭按钮 → 预览区收起；再点预览可重新打开
            page.click("[data-testid=preview-close]", timeout=30000)
            ok_close = wait_for_count(page, "[data-testid=preview-section]", 0)
            check("UI：「关闭」按钮收起预览区", ok_close)
            page.click('[data-testid="preview-customers"]', timeout=30000)
            ok_reopen = wait_for_count(page, "[data-testid=preview-table]", 1)
            check("UI：重新点预览可再次打开", ok_reopen)

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            if page_errors or js_errors:
                print(f"  [dbg] UI 期间 js={js_errors[:4]} page={page_errors[:4]}", flush=True)
            browser.close()

        # ---------- 4. 清理冒烟数据 + 结束零残留复核 ----------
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
