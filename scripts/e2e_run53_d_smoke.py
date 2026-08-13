#!/usr/bin/env python3
"""Run53-D E2E 冒烟：表数据预览搜索过滤 + 加载更多——预览区关键词过滤与分档扩容。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5384/8134，可用环境变量 E2E53D_API_PORT / E2E53D_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run53_d_smoke.py

覆盖（对照验收清单，断言 21）：
1) API 准备：独立「业务库」夹具（customers 4 行含大小写 / big_tbl 120 行
   供分档扩容 / wc 表含 %/_ 与反斜杠特殊字符 / empty_tbl 空表）→ 建数据源；
2) API 契约：keyword 命中过滤 + 过滤后 total；大小写不敏感；% 通配符转义
   按字面量（搜「100%」不误伤）；空串=不过滤；无命中 rows=[] total=0；
   keyword 201 字 422；limit 501 422；未登录 401；预览不落运行历史
   （stats.overview summary.runs 不增）；
3) UI：浏览弹窗 → 预览 customers → 搜索框出现：
   - 输入「ali」→ 防抖后表格只剩 Alice + 「匹配 1 行 · 前 1 行」；
   - × 清空 → 复原「共 4 行 · 前 4 行」Bob 回显；
   - 输入「zzz」→ 无结果空态「没有匹配的数据」+ 「清除搜索」按钮点击复原；
   - 搜索中「加载更多」不出现（禁用防语义混乱）；
   - Esc 清空复原；
   - big_tbl：加载更多 50 → 200 → 全部 120 行 + 按钮隐藏（到量即藏）；
4) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含
   wal/shm、preview 配置）。

服务自管模式照 scripts/e2e_run52_b_smoke.py（5382/8132；本轮 5384/8134）。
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
API_PORT = int(os.environ.get("E2E53D_API_PORT", "5384"))
WEB_PORT = int(os.environ.get("E2E53D_WEB_PORT", "8134"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run53D预览搜索冒烟"
DS_NAME_PREFIX = "Run53D库"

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
    db_path = Path(f"/tmp/datasail_run53d_{stamp}.db")       # 后端应用库（隔离）
    fx_path = Path(f"/tmp/datasail_run53d_fx_{stamp}.db")    # 「业务库」夹具
    preview_cfg = ROOT / "frontend" / "d53d-preview.config.ts"
    ds_id: int | None = None

    try:
        # ---------- 0b. 准备临时业务 sqlite 库：常规表 + 120 行大表 + 通配符字符表 + 空表 ----------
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
            INSERT INTO customers VALUES (4, 'alice2', 50.0, 'Guangzhou');
            CREATE TABLE big_tbl (id INTEGER PRIMARY KEY, label TEXT);
            CREATE TABLE wc (id INTEGER PRIMARY KEY, code TEXT, note TEXT);
            INSERT INTO wc VALUES (1, '100%', 'alpha');
            INSERT INTO wc VALUES (2, '50%_off', 'beta');
            INSERT INTO wc VALUES (3, 'x\\y', 'gamma');
            INSERT INTO wc VALUES (4, 'plain', '100%');
            CREATE TABLE empty_tbl (id INTEGER PRIMARY KEY, label TEXT);
            """
        )
        # big_tbl：120 行（label = 'row-0001'…'row-0120'）——供「加载更多」50 → 200 分档
        conn.executemany(
            "INSERT INTO big_tbl (id, label) VALUES (?, ?)",
            [(i, f"row-{i:04d}") for i in range(1, 121)],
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
        env["DATASAIL_JWT_SECRET"] = f"run53d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 2. API 契约：keyword 过滤 / 转义 / 校验 / 不落历史 ----------
        st, pv = api(f"/api/datasources/{ds_id}/tables/customers/preview?keyword=ali", token=admin)
        check(
            "API：keyword=ali 命中 2 行 + total=2（过滤后口径）",
            st == 200
            and [r[1] for r in pv["rows"]] == ["Alice", "alice2"]
            and pv["total"] == 2,
            f"status={st} total={pv.get('total')}",
        )

        st, pv = api(f"/api/datasources/{ds_id}/tables/customers/preview?keyword=ALICE", token=admin)
        check("API：keyword 大小写不敏感（ALICE 同样命中）", st == 200 and pv["total"] == 2, f"status={st}")

        st, pv = api(f"/api/datasources/{ds_id}/tables/wc/preview?keyword=100%25", token=admin)
        check(
            "API：% 通配符转义——搜「100%」只命中字面含 100% 的 2 行",
            st == 200 and [r[0] for r in pv["rows"]] == [1, 4] and pv["total"] == 2,
            f"status={st} rows={pv.get('rows')}",
        )

        st, pv = api(f"/api/datasources/{ds_id}/tables/customers/preview?keyword=", token=admin)
        check("API：空串 keyword = 不过滤（4 行全量）", st == 200 and pv["total"] == 4 and len(pv["rows"]) == 4, f"status={st}")

        st, pv = api(f"/api/datasources/{ds_id}/tables/customers/preview?keyword=zzz不存在", token=admin)
        check("API：无命中 rows=[] + total=0（前端渲染「清除搜索」空态）", st == 200 and pv["rows"] == [] and pv["total"] == 0, f"status={st}")

        st, _ = api(f"/api/datasources/{ds_id}/tables/customers/preview?keyword={'x' * 201}", token=admin)
        check("API：keyword 201 字超长 → 422", st == 422, f"status={st}")

        st, _ = api(f"/api/datasources/{ds_id}/tables/customers/preview?limit=501", token=admin)
        check("API：limit=501 超上限（500）→ 422", st == 422, f"status={st}")

        st, _ = api(f"/api/datasources/{ds_id}/tables/customers/preview?keyword=ali")
        check("API：未登录带 keyword 预览 → 401", st == 401, f"status={st}")

        st, stats0 = api("/api/stats/overview?days=7", token=admin)
        runs0 = stats0["summary"]["runs"]
        api(f"/api/datasources/{ds_id}/tables/customers/preview?keyword=ali", token=admin)
        api(f"/api/datasources/{ds_id}/tables/big_tbl/preview?limit=200", token=admin)
        st, stats1 = api("/api/stats/overview?days=7", token=admin)
        check("API：预览（含 keyword/大 limit）不落运行历史——stats.runs 不增", st == 200 and stats1["summary"]["runs"] == runs0, f"{runs0}→{stats1['summary']['runs']}")

        # ---------- 3. UI：预览区搜索过滤 + 清空复原 + 无结果空态 + 加载更多分档 ----------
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

            # 打开 customers 预览 → 搜索框存在
            page.click('[data-testid="preview-customers"]', timeout=30000)
            page.wait_for_selector("[data-testid=preview-table]", timeout=30000)
            check("UI：预览区出现搜索框（preview-search-input）", page.locator("[data-testid=preview-search-input]").count() == 1)

            # 输入「ali」→ 防抖后过滤：表格只剩 Alice/alice2，「匹配 2 行 · 前 2 行」
            page.fill("[data-testid=preview-search-input]", "ali")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('匹配 2 行')",
                timeout=30000,
            )
            table_txt = page.locator("[data-testid=preview-table]").inner_text()
            total_txt = page.locator("[data-testid=preview-total]").inner_text()
            check(
                "UI：搜索「ali」→ 表格只剩 Alice/alice2 + 匹配 2 行",
                "Alice" in table_txt and "alice2" in table_txt and "Bob" not in table_txt and "Carol" not in table_txt
                and total_txt.strip() == "匹配 2 行 · 前 2 行",
                f"table={table_txt[:120]!r} total={total_txt.strip()!r}",
            )
            check("UI：搜索中「加载更多」按钮不出现（禁用防语义混乱）", page.locator("[data-testid=preview-load-more]").count() == 0)

            # × 清空 → 复原「共 4 行 · 前 4 行」Bob 回显
            page.click("[data-testid=preview-search-clear]", timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('共 4 行')",
                timeout=30000,
            )
            table_txt = page.locator("[data-testid=preview-table]").inner_text()
            total_txt = page.locator("[data-testid=preview-total]").inner_text()
            check(
                "UI：× 清空搜索 → 复原全量（Bob 回显 + 共 4 行）",
                "Bob" in table_txt and total_txt.strip() == "共 4 行 · 前 4 行",
                f"total={total_txt.strip()!r}",
            )

            # 无结果空态：「清除搜索」按钮点击复原
            page.fill("[data-testid=preview-search-input]", "zzz不存在")
            page.wait_for_selector("[data-testid=preview-search-empty]", timeout=30000)
            empty_txt = page.locator("[data-testid=preview-search-empty]").inner_text()
            check("UI：无结果空态「没有匹配的数据」+ 清除搜索按钮", "没有匹配的数据" in empty_txt and "清除搜索" in empty_txt, f"empty={empty_txt[:80]!r}")
            page.click("[data-testid=preview-search-reset]", timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('共 4 行')",
                timeout=30000,
            )
            check("UI：空态「清除搜索」点击 → 复原全量", True)

            # Esc 清空复原
            page.fill("[data-testid=preview-search-input]", "bob")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('匹配 1 行')",
                timeout=30000,
            )
            page.press("[data-testid=preview-search-input]", "Escape")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('共 4 行')",
                timeout=30000,
            )
            check("UI：Esc 清空搜索 → 复原全量", page.locator("[data-testid=preview-search-input]").input_value() == "")

            # 加载更多：big_tbl 120 行 → 50 行起步 → 点击 → 200 档全量 + 按钮隐藏
            page.click('[data-testid="preview-big_tbl"]', timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('前 50 行')",
                timeout=30000,
            )
            total_txt = page.locator("[data-testid=preview-total]").inner_text()
            btn_txt = page.locator("[data-testid=preview-load-more]").inner_text()
            check(
                "UI：big_tbl 预览起步 50 行 + 「加载更多（当前 50 行 → 200 行）」",
                total_txt.strip() == "共 120 行 · 前 50 行" and "50 行 → 200 行" in btn_txt,
                f"total={total_txt.strip()!r} btn={btn_txt!r}",
            )
            page.click("[data-testid=preview-load-more]", timeout=30000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=preview-total]') && document.querySelector('[data-testid=preview-total]').innerText.includes('前 120 行')",
                timeout=30000,
            )
            total_txt = page.locator("[data-testid=preview-total]").inner_text()
            btn_gone = page.locator("[data-testid=preview-load-more]").count() == 0
            table_rows = page.locator("[data-testid=preview-table] tbody tr").count()
            check(
                "UI：加载更多 → 200 档全量 120 行 + 按钮隐藏（到量即藏）",
                total_txt.strip() == "共 120 行 · 前 120 行" and btn_gone and table_rows == 120,
                f"total={total_txt.strip()!r} rows={table_rows}",
            )

            # 关闭预览区
            page.click("[data-testid=preview-close]", timeout=30000)
            ok_close = wait_for_count(page, "[data-testid=preview-section]", 0)
            check("UI：「关闭」按钮收起预览区", ok_close)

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
