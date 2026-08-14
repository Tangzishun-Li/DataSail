#!/usr/bin/env python3
"""Run56-C E2E 冒烟：调度列表表头排序——名称 / 下次运行 / 上次运行 三态循环（升序→降序→取消）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5384/8134，可用环境变量 E2E56C_API_PORT / E2E56C_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程）。结束后清理进程、预览配置、临时库（含 wal/shm）。

覆盖（对照验收清单，断言 20）：
1) 前置夹具：数据源 + 流程发布 v1 + 5 个调度（名称 Alpha/Bravo/Charlie/Delta/Echo）；
   直接改隔离库构造 next_run_at（Delta 最新、Echo 无下次运行）与 flow_runs
   （Alpha=error 最新、Charlie=rate_limited、Delta=running、Bravo=ok 最老、Echo 从未运行）；
2) UI 三态循环：点「名称」表头 升序（▲ + aria 当前升序）→ 降序（▼）→ 取消
   （回插入序 + 无指示）；
3) 下次运行排序：升序按 next_run_at（无下次运行的 Echo 恒排最后）；降序时 Echo 仍最后；
4) 上次运行排序：升序 error 优先（Alpha 首行、从未运行的 Echo 末行）；降序 ok 优先、Echo 仍末行；
5) 搜索+排序叠加：搜索「bravo」过滤 1 行；清空恢复 5 行；搜索「a」+ 名称升序 → 过滤结果内有序；
6) 刷新保持：设「下次运行」升序 → reload → 排序保持 + localStorage datasail:schedules_sort 已写；
7) 日历视图不受影响：切日历无排序表头/无报错；切回列表排序仍保持；
8) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、preview 配置）。

服务自管模式照 scripts/e2e_run54_c_smoke.py。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run56_c_smoke.py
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
API_PORT = int(os.environ.get("E2E56C_API_PORT", "5384"))
WEB_PORT = int(os.environ.get("E2E56C_WEB_PORT", "8134"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run56C调度列表排序冒烟"
DS_NAME_PREFIX = "Run56C库"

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
    """轮询等待选择器命中数达到 n（React 状态更新后 DOM 重渲染）。"""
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
    # ---------- 0a. 端口自管：被占用直接退出码 2 ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run56c_{stamp}.db")       # 后端应用库（隔离）
    fx_path = Path(f"/tmp/datasail_run56c_fx_{stamp}.db")    # 「业务库」夹具
    preview_cfg = ROOT / "frontend" / "d56c-preview.config.ts"

    try:
        # ---------- 0b. 准备临时业务 sqlite 库 + preview 配置 ----------
        for p in (db_path, fx_path):
            if p.exists():
                p.unlink()
        conn = sqlite3.connect(fx_path)
        conn.executescript(
            "CREATE TABLE t (id INTEGER PRIMARY KEY, city TEXT);"
            "INSERT INTO t VALUES (1, 'Beijing'), (2, 'Shanghai');"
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
        env["DATASAIL_JWT_SECRET"] = f"run56c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 管理员登录 + 数据源 + 流程发布 ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        ds_name = f"{DS_NAME_PREFIX}-{stamp}"
        st, ds = api("/api/datasources", "POST", {"name": ds_name, "db_type": "sqlite", "options": {"path": str(fx_path)}}, admin)
        check("API 创建 sqlite 数据源（业务夹具库）", st == 201 and ds.get("id"), f"status={st}")
        ds_id = ds.get("id")

        dsl = {
            "nodes": [
                {
                    "id": "n1", "type": "sql_source", "label": "查城市",
                    "config": {"datasource_id": ds_id, "sql": "SELECT city FROM t", "params": {}},
                },
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, fl = api("/api/flows", "POST", {"name": f"Run56C-Flow-{stamp}", "description": "", "dsl": dsl}, admin)
        check("API 创建流程", st == 201 and fl.get("id"), f"status={st}")
        flow_id = fl.get("id")
        st, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=admin)
        check("API 发布流程 v1", st == 200, f"status={st}")

        # ---------- 2. 建 5 个调度（名称序与运行状态交错，便于排序断言） ----------
        # 名称插入序：Alpha Bravo Charlie Delta Echo（默认序 = 插入序，三态取消可区分）
        # next_run_at：Alpha=01:00, Bravo=02:00, Charlie=03:00, Delta=04:00, Echo=NULL（无下次运行）
        # last_run（flow_runs，直接写隔离库）：Alpha=error(最新), Charlie=rate_limited,
        #   Delta=running, Bravo=ok(最老), Echo=从未运行
        sched_ids: dict[str, int] = {}
        for i, name in enumerate(["Alpha", "Bravo", "Charlie", "Delta", "Echo"]):
            st, sc = api(
                "/api/schedules", "POST",
                {"name": name, "flow_id": flow_id, "version": "v1",
                 "cron": f"{5 + i} 9 * * *", "tz": "Asia/Shanghai", "params": {}, "enabled": True},
                admin,
            )
            assert st == 201 and sc.get("id"), f"建调度 {name} 失败 status={st} {sc}"
            sched_ids[name] = sc["id"]
        check("API 创建 5 个调度（Alpha/Bravo/Charlie/Delta/Echo）", len(sched_ids) == 5, f"ids={sched_ids}")

        # 直接改隔离应用库：next_run_at 确定性 + flow_runs 造 last_run 状态
        conn = sqlite3.connect(db_path)
        next_map = {"Alpha": "2026-08-20 01:00:00", "Bravo": "2026-08-20 02:00:00",
                    "Charlie": "2026-08-20 03:00:00", "Delta": "2026-08-20 04:00:00", "Echo": None}
        for name, ts in next_map.items():
            conn.execute("UPDATE flow_schedules SET next_run_at=? WHERE id=?",
                         (ts, sched_ids[name]))
        run_seed = [
            # (schedule name, status, created_at, duration_ms)
            ("Alpha", "error", "2026-08-18 10:00:00", 1800),
            ("Charlie", "rate_limited", "2026-08-17 10:00:00", 1200),
            ("Delta", "running", "2026-08-16 10:00:00", 900),
            ("Bravo", "ok", "2026-08-15 10:00:00", 600),
        ]
        for name, status, created, dur in run_seed:
            conn.execute(
                "INSERT INTO flow_runs (flow_id, version, schedule_id, source, status,"
                " cancel_requested, duration_ms, error, row_count, params_keys, created_at)"
                " VALUES (?, 'v1', ?, 'schedule', ?, 0, ?, '', 0, '[]', ?)",
                (flow_id, sched_ids[name], status, dur, created),
            )
        conn.commit()
        conn.close()

        # API 复核：Echo 无下次运行 + 从未运行；Alpha error 优先数据在
        st, lst = api("/api/schedules", token=admin)
        lst_rows = lst if isinstance(lst, list) else lst.get("items", [])
        by_name = {r["name"]: r for r in lst_rows if r["name"] in sched_ids}
        check(
            "API 列表：Echo 无 next_run_at + 从未运行（last_status None）",
            by_name["Echo"].get("next_run_at") is None and by_name["Echo"].get("last_status") is None,
            f"echo={by_name.get('Echo')}",
        )
        check(
            "API 列表：Alpha 上次运行为 error、Bravo 为 ok（排序输入正确）",
            by_name["Alpha"].get("last_status") == "error" and by_name["Bravo"].get("last_status") == "ok",
            f"alpha={by_name['Alpha'].get('last_status')} bravo={by_name['Bravo'].get('last_status')}",
        )

        # ---------- 3. UI：三态循环 / 三列排序语义 / 搜索叠加 / 刷新保持 / 日历不受影响 ----------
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
            page.goto(BASE + "/#/schedules", timeout=120000)
            page.wait_for_selector("[data-testid=schedule-sort-name]", timeout=60000)
            page.wait_for_function(
                "() => document.querySelectorAll('tbody tr').length === 5",
                timeout=30000,
            )

            def names() -> list[str]:
                """读取表格第一列（名称列）全部行文本。"""
                return page.evaluate(
                    "() => Array.from(document.querySelectorAll('table.tbl tbody tr'))"
                    ".map(tr => (tr.querySelector('td:nth-child(2)')?.textContent || '').trim())"
                )

            def has_indicator(label: str) -> bool:
                return page.locator(f'[aria-label="{label}"]').count() > 0

            def sort_btn_label(testid: str) -> str | None:
                """排序表头按钮的 aria-label（button 在 th 内，th 上无 aria-label）。"""
                return page.locator(f"[data-testid={testid}] button").get_attribute("aria-label")

            initial_names = names()
            check("UI：列表 5 行 + 三个可排序表头存在",
                  len(initial_names) == 5
                  and page.locator("[data-testid=schedule-sort-name]").count() == 1
                  and page.locator("[data-testid=schedule-sort-next-run]").count() == 1
                  and page.locator("[data-testid=schedule-sort-last-run]").count() == 1,
                  f"initial={initial_names}")
            check("UI：初始无排序指示（未点过任何表头）",
                  not has_indicator("排序指示：按名称升序") and not has_indicator("排序指示：按名称降序"), "")

            # --- 三态循环：名称 升序→降序→取消 ---
            page.click("[data-testid=schedule-sort-name]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按名称升序"]', timeout=30000)
            btn_label = sort_btn_label("schedule-sort-name")
            check("UI：点名称 → 升序（Alpha 首行 + ▲ + aria 当前升序）",
                  names() == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"] and btn_label == "按名称排序，当前升序",
                  f"names={names()} aria={btn_label!r}")

            page.click("[data-testid=schedule-sort-name]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按名称降序"]', timeout=30000)
            check("UI：再点名称 → 降序（Echo 首行 + ▼）",
                  names() == ["Echo", "Delta", "Charlie", "Bravo", "Alpha"], f"names={names()}")

            page.click("[data-testid=schedule-sort-name]", timeout=30000)
            page.wait_for_function(
                "() => !document.querySelector('[aria-label^=\"排序指示：按名称\"]')",
                timeout=30000,
            )
            check("UI：三击名称 → 取消（回后端默认序 + 无指示）",
                  names() == initial_names, f"names={names()} initial={initial_names}")

            # --- 下次运行：升序按 next_run_at，无下次运行的恒排最后；降序仍最后 ---
            page.click("[data-testid=schedule-sort-next-run]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按下次运行升序"]', timeout=30000)
            check("UI：下次运行升序（Alpha→Delta 时间序，Echo 无下次运行排最后）",
                  names() == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"], f"names={names()}")

            page.click("[data-testid=schedule-sort-next-run]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按下次运行降序"]', timeout=30000)
            check("UI：下次运行降序（Delta 首行；无下次运行的 Echo 仍最后）",
                  names() == ["Delta", "Charlie", "Bravo", "Alpha", "Echo"], f"names={names()}")

            # --- 上次运行：升序 error 优先、从未运行排最后；降序 ok 优先、从未运行仍最后 ---
            page.click("[data-testid=schedule-sort-last-run]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按上次运行升序"]', timeout=30000)
            check("UI：上次运行升序（error 的 Alpha 首行；rate_limited→running→ok；从未运行的 Echo 末行）",
                  names() == ["Alpha", "Charlie", "Delta", "Bravo", "Echo"], f"names={names()}")

            page.click("[data-testid=schedule-sort-last-run]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按上次运行降序"]', timeout=30000)
            check("UI：上次运行降序（ok 的 Bravo 首行；从未运行的 Echo 仍末行）",
                  names() == ["Bravo", "Delta", "Charlie", "Alpha", "Echo"], f"names={names()}")

            # --- 搜索 + 排序叠加（先过滤后排序） ---
            page.click("[data-testid=schedule-sort-name]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按名称升序"]', timeout=30000)
            page.fill("[data-testid=schedule-search]", "bravo", timeout=30000)
            page.wait_for_function(
                "() => document.querySelectorAll('table.tbl tbody tr').length === 1",
                timeout=30000,
            )
            check("UI：搜索「bravo」过滤为 1 行（服务端过滤）", names() == ["Bravo"], f"names={names()}")

            page.fill("[data-testid=schedule-search]", "a", timeout=30000)
            page.wait_for_function(
                "() => document.querySelectorAll('table.tbl tbody tr').length === 4",
                timeout=30000,
            )
            # 名称升序在过滤结果内仍生效：Alpha < Bravo < Charlie < Delta（Echo 被过滤掉）
            check("UI：搜索「a」过滤 4 行 + 名称升序叠加生效（Alpha/Bravo/Charlie/Delta）",
                  names() == ["Alpha", "Bravo", "Charlie", "Delta"], f"names={names()}")

            page.fill("[data-testid=schedule-search]", "", timeout=30000)
            page.wait_for_function(
                "() => document.querySelectorAll('table.tbl tbody tr').length === 5",
                timeout=30000,
            )
            check("UI：清空搜索恢复 5 行（名称升序仍生效）",
                  names() == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"], f"names={names()}")

            # --- 刷新保持（localStorage datasail:schedules_sort） ---
            # 当前为「名称升序」：点 next-run 四次 = asc → desc → 取消 → asc
            for _ in range(4):
                page.click("[data-testid=schedule-sort-next-run]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按下次运行升序"]', timeout=30000)
            stored = page.evaluate("() => localStorage.getItem('datasail:schedules_sort')")
            check("UI：localStorage datasail:schedules_sort 已持久化排序状态",
                  stored is not None and "next_run_at" in stored and "asc" in stored, f"stored={stored!r}")

            page.reload(timeout=60000)
            page.wait_for_selector("[data-testid=schedule-sort-next-run]", timeout=60000)
            page.wait_for_selector('[aria-label="排序指示：按下次运行升序"]', timeout=30000)
            page.wait_for_function(
                "() => document.querySelectorAll('table.tbl tbody tr').length === 5",
                timeout=30000,
            )
            check("UI：刷新后排序保持（下次运行升序 + ▲ 指示 + 行序不变）",
                  names() == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"], f"names={names()}")

            # --- 日历视图不受影响：切换日历 → 无排序表头；切回列表排序仍在 ---
            page.click("[data-testid=schedule-view-calendar]", timeout=30000)
            page.wait_for_selector("[data-testid=schedule-calendar]", timeout=30000)
            check("UI：日历视图正常渲染且无排序表头按钮",
                  page.locator("[data-testid=schedule-sort-name]").count() == 0
                  and page.locator("[data-testid=schedule-calendar]").count() == 1, "")
            page.click("[data-testid=schedule-view-list]", timeout=30000)
            page.wait_for_selector('[aria-label="排序指示：按下次运行升序"]', timeout=30000)
            check("UI：切回列表视图排序保持（下次运行升序）",
                  names() == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"], f"names={names()}")

            check("全程 0 JS console error / 0 页面异常",
                  not js_errors and not page_errors,
                  f"js={js_errors[:3]} page={page_errors[:3]}")
            browser.close()

        # ---------- 4. 清理：删除冒烟资源（调度→流程→数据源） ----------
        for sid in sched_ids.values():
            api(f"/api/schedules/{sid}", "DELETE", token=admin)
        st, _ = api(f"/api/flows/{flow_id}", "DELETE", token=admin)
        st2, _ = api(f"/api/datasources/{ds_id}", "DELETE", token=admin)
        check("清理：删除调度/流程/数据源（API 均成功）",
              st in (200, 204) and st2 in (200, 204), f"flow={st} ds={st2}")

    finally:
        _kill_ports()
        for p in (db_path, fx_path):
            for suffix in ("", "-wal", "-shm"):
                q = Path(str(p) + suffix)
                if q.exists():
                    q.unlink()
        if preview_cfg.exists():
            preview_cfg.unlink()
        time.sleep(0.5)

    print(f"\n{PREFIX}：{len(passed)} passed / {len(failed)} failed")
    if failed:
        print("  FAILED:", " | ".join(failed))
        sys.exit(1)
    print("  ALL PASS")


if __name__ == "__main__":
    main()
