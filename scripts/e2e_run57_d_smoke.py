#!/usr/bin/env python3
"""Run57-D INTEG 冒烟：调度日历「失败红点 + 成功率悬浮」——失败日子一眼可见。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5387/8137，仅动这两个端口），结束清理进程、临时库与预览配置。

覆盖（Run57-D 验收，纯前端零后端改动）：
1) 造数：API 建数据源/流程/调度后，直插 flow_runs source=schedule 的成功/失败
   运行（今日 5 条=3 成功+1 error+1 running；D1 全失败 1 条 error；
   D2 全成功 2 条 ok；D3 混合 1 ok+1 cancelled+1 rate_limited）→ 重启后端；
2) API 断言：calendar 聚合 runs/success 正确 → failed(=runs-success) 前端可算；
   今日 failed=2、D1 全失败 failed=1、D2 无失败 failed=0、D3 failed=2；
3) UI 断言：今日格右上角失败红点徽标「2」+ 悬浮 title「5 次运行 · 成功 3 · 失败 2」；
   D1 全失败日浅红底（data-allfailed）+ 红点「1」；D2 无失败日不渲染红点；
   D3 红点「2」且非全失败；跨月切换回本月红点同步恢复；点调度徽标 → 运行详情
   抽屉（既有逻辑不动）；全程 0 JS error；
4) 结束清理（删除冒烟调度/流程/数据源 + 进程 + 临时库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run57_d_smoke.py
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
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E57D_API_PORT", "5387"))
WEB_PORT = int(os.environ.get("E2E57D_WEB_PORT", "8137"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run57D 调度日历失败红点冒烟"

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


def _start_backend(db_path: Path, api_port: int, env: dict) -> subprocess.Popen:
    proc = subprocess.Popen(
        [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(api_port), "--log-level", "warning"],
        cwd=ROOT / "backend",
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    _our_pgids.append(proc.pid)
    return proc


def _wait_api(timeout: int = 60) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(1)
    return False


def _seed_flow_runs(db_path: Path, flow_id: int, s1: int, s2: int, today: str, d1: str, d2: str, d3: str) -> int:
    """直插 flow_runs（source=schedule）：今日 5 条混合 / D1 全失败 / D2 全成功 / D3 混合。

    返回插入行数。created_at 用各日期 12:00 UTC（func.date 截断稳定，且与前端本地
    「今日」格键对齐）；失败口径 = 非 ok 状态（error/rate_limited/cancelled/running）。
    """
    rows = []
    # 今日（本地日期）：s1 的 3 成功 + 1 error + 1 running → runs=5 success=3 failed=2
    for i, (st, sid) in enumerate(
        [("ok", s1), ("ok", s1), ("ok", s1), ("error", s1), ("running", s1)]
    ):
        rows.append((flow_id, sid, st, f"{today} 12:{i:02d}:00"))
    # D1：s2 单条 error → 全失败 runs=1 success=0 failed=1
    rows.append((flow_id, s2, "error", f"{d1} 12:00:00"))
    # D2：s1 两条 ok → 全成功 runs=2 success=2 failed=0（无红点日）
    rows.append((flow_id, s1, "ok", f"{d2} 12:00:00"))
    rows.append((flow_id, s1, "ok", f"{d2} 12:05:00"))
    # D3：s2 一条 ok + 一条 cancelled + 一条 rate_limited → runs=3 success=1 failed=2
    rows.append((flow_id, s2, "ok", f"{d3} 12:00:00"))
    rows.append((flow_id, s2, "cancelled", f"{d3} 12:10:00"))
    rows.append((flow_id, s2, "rate_limited", f"{d3} 12:20:00"))

    conn = sqlite3.connect(db_path)
    try:
        conn.executemany(
            "INSERT INTO flow_runs (flow_id, version, schedule_id, source, status, cancel_requested,"
            " duration_ms, error, row_count, params_keys, params, output, node_outputs, node_sqls,"
            " node_durations, result_snapshot, request_params_masked, output_preview, created_at)"
            " VALUES (?, 'v1', ?, 'schedule', ?, 0, 1200, '', 0, '[]', '{}', NULL, '{}', NULL,"
            " NULL, NULL, NULL, NULL, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()
    return len(rows)


def _pick_days(month_days: int, today: int) -> list[int]:
    """挑 3 个 != 今日 的固定日期作为 D1/D2/D3。"""
    cands = [d for d in (5, 10, 20, 25) if d != today and 1 <= d <= month_days]
    for d in range(1, month_days + 1):
        if d != today and d not in cands:
            cands.append(d)
        if len(cands) >= 3:
            break
    return cands[:3]


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run57d_{stamp}.db")
    ext_db = Path(f"/tmp/datasail_run57d_ext_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d57d-preview.config.ts"
    admin_token = ""
    sched_ids: list[int] = []
    flow_id = ds_id = 0
    backend_proc = None

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()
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
        env["DATASAIL_JWT_SECRET"] = f"run57d-{stamp}-secret-0123456789abcdef"
        backend_proc = _start_backend(db_path, API_PORT, env)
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

        # ---------- 1. O4 首登改密适配 + 准备数据源/流程 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        conn = sqlite3.connect(ext_db)
        conn.executescript(
            "CREATE TABLE t (id INTEGER PRIMARY KEY, city TEXT);"
            "INSERT INTO t VALUES (1, 'Beijing'), (2, 'Shanghai');"
        )
        conn.commit()
        conn.close()
        st, ds = http(
            "/api/datasources", "POST",
            {"name": f"Run57D-DS-{stamp}", "db_type": "sqlite", "options": {"path": str(ext_db)}},
            admin_token,
        )
        check("API 建 sqlite 数据源 → 201", st == 201 and ds.get("id"), str(st))
        ds_id = ds.get("id", 0)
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
        st, fl = http("/api/flows", "POST", {"name": f"Run57D-Flow-{stamp}", "description": "", "dsl": dsl}, admin_token)
        check("API 建流程 → 201", st == 201 and fl.get("id"), str(st))
        flow_id = fl.get("id", 0)
        st, _ = http(f"/api/flows/{flow_id}/publish", "POST", token=admin_token)
        check("API 发布 v1 → 200", st == 200, str(st))

        # ---------- 2. 建 2 个调度（日历聚合归属；不真实执行，靠直插造数） ----------
        s1 = http(
            "/api/schedules", "POST",
            {"name": f"Run57D-甲-{stamp}", "flow_id": flow_id, "version": "v1",
             "cron": "0 9 * * *", "tz": "Asia/Shanghai", "params": {}, "enabled": True},
            admin_token,
        )[1]
        s2 = http(
            "/api/schedules", "POST",
            {"name": f"Run57D-乙-{stamp}", "flow_id": flow_id, "version": "v1",
             "cron": "30 14 * * *", "tz": "Asia/Shanghai", "params": {}, "enabled": True},
            admin_token,
        )[1]
        check("API 建 2 个调度 → 201", bool(s1.get("id")) and bool(s2.get("id")), f"{s1.get('id')}/{s2.get('id')}")
        sched_ids = [s1["id"], s2["id"]]

        # ---------- 3. 直插 flow_runs 造数 → 重启后端（日历聚合按 UTC 日期截断） ----------
        now = datetime.now()
        month_days = 28 if now.month == 2 else (30 if now.month in (4, 6, 9, 11) else 31)
        today_str = now.strftime("%Y-%m-%d")
        d1s, d2s, d3s = [f"{now.year:04d}-{now.month:02d}-{d:02d}" for d in _pick_days(month_days, now.day)]
        inserted = _seed_flow_runs(db_path, flow_id, s1["id"], s2["id"], today_str, d1s, d2s, d3s)
        check(f"直插 flow_runs source=schedule {inserted} 条（今日5/D1全失败/D2全成功/D3混合）", inserted == 11, f"today={today_str} d1={d1s} d2={d2s} d3={d3s}")

        # 重启后端：确保聚合读到直插数据（同时验证重启后红点数据源一致）
        if backend_proc is not None:
            try:
                os.killpg(backend_proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            backend_proc.wait(timeout=15)
            _our_pgids.remove(backend_proc.pid)
        backend_proc = _start_backend(db_path, API_PORT, env)
        check("重启后端后 API 就绪", _wait_api(), "")
        _, login3 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login3.get("access_token", "")

        # ---------- 4. API 断言：calendar 聚合 + failed(=runs-success) 计算 ----------
        month = now.strftime("%Y-%m")
        st, cal = http(f"/api/schedules/calendar?month={month}", token=admin_token)
        check("API calendar 结构（month 回显 + days 数组）",
              st == 200 and cal.get("month") == month and isinstance(cal.get("days"), list), str(st))
        days = {d["date"]: d for d in cal.get("days", [])}

        today_agg = days.get(today_str)
        check("API 今日聚合 runs=5 / success=3（failed=runs-success=2 前端可算）",
              bool(today_agg) and today_agg["runs"] == 5 and today_agg["success"] == 3
              and (today_agg["runs"] - today_agg["success"]) == 2, str(today_agg))
        d1_agg = days.get(d1s)
        check("API D1 全失败日 runs=1 / success=0（failed=1）",
              bool(d1_agg) and d1_agg["runs"] == 1 and d1_agg["success"] == 0, str(d1_agg))
        d2_agg = days.get(d2s)
        check("API D2 全成功日 runs=2 / success=2（failed=0 无红点）",
              bool(d2_agg) and d2_agg["runs"] == 2 and d2_agg["success"] == 2, str(d2_agg))
        d3_agg = days.get(d3s)
        check("API D3 混合日 runs=3 / success=1（failed=2，cancelled/rate_limited 计非成功态）",
              bool(d3_agg) and d3_agg["runs"] == 3 and d3_agg["success"] == 1, str(d3_agg))
        # 失败口径注释断言：failed 字段不存在（后端零改动，failed 纯前端计算）
        check("API 响应无 failed 字段（纯前端计算口径）",
              all("failed" not in d for d in cal.get("days", [])), "")
        st_bad, _ = http("/api/schedules/calendar?month=2026-13", token=admin_token)
        check("API 非法 month → 422", st_bad == 422, str(st_bad))

        # ---------- 5. UI：切日历 → 红点/悬浮/全失败浅红底/无失败不渲染/跨月同步/点徽标开抽屉 ----------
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
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector("[data-testid=schedule-view-calendar]", timeout=10000)
            page.locator("[data-testid=schedule-view-calendar]").click()
            page.wait_for_selector("[data-testid=schedule-calendar]", timeout=6000)
            check("切日历视图 → 月历网格出现", True)

            def cell(d: str):
                return page.locator(f"[data-testid=calendar-day-{d}]")

            def failed_badge(d: str):
                return cell(d).locator(f"[data-testid=calendar-day-failed-{d}]")

            # 今日：右上角失败红点徽标 = 2 + 悬浮 title「5 次运行 · 成功 3 · 失败 2」
            page.wait_for_selector(f"[data-testid=calendar-day-failed-{today_str}]", timeout=6000)
            b = failed_badge(today_str)
            check("今日格失败红点徽标渲染（failed=2）",
                  b.count() == 1 and b.inner_text().strip() == "2", b.inner_text() if b.count() else "")
            check("今日格悬浮 title「5 次运行 · 成功 3 · 失败 2」",
                  cell(today_str).get_attribute("title") == "5 次运行 · 成功 3 · 失败 2",
                  str(cell(today_str).get_attribute("title")))
            check("今日格非全失败 → 无浅红底标记",
                  (cell(today_str).get_attribute("data-allfailed") or "") != "true", "")

            # D1 全失败：浅红底 + 红点 1
            check("D1 全失败日浅红底（data-allfailed=true）",
                  cell(d1s).get_attribute("data-allfailed") == "true", str(cell(d1s).get_attribute("data-allfailed")))
            check("D1 全失败日红点徽标 = 1",
                  failed_badge(d1s).count() == 1 and failed_badge(d1s).inner_text().strip() == "1", "")

            # D2 全成功：无失败 → 不渲染红点
            check("D2 全成功日不渲染红点（无失败）",
                  failed_badge(d2s).count() == 0 and (cell(d2s).get_attribute("data-allfailed") or "") != "true", "")

            # D3 混合（ok+cancelled+rate_limited）：红点 2、非全失败
            check("D3 混合日红点徽标 = 2（cancelled/rate_limited 计失败）",
                  failed_badge(d3s).count() == 1 and failed_badge(d3s).inner_text().strip() == "2", "")
            check("D3 混合日非全失败 → 无浅红底",
                  (cell(d3s).get_attribute("data-allfailed") or "") != "true", "")

            # 运行次数/成功率小字仍渲染（原有统计行不变）
            stats = cell(today_str).locator("[data-testid=calendar-day-stats]")
            check("今日格运行次数/成功率小字仍在（5 次 · 60%）",
                  stats.count() == 1 and "5 次" in stats.inner_text() and "60%" in stats.inner_text(),
                  stats.inner_text() if stats.count() else "")

            # 跨月切换 → 回本月：红点同步恢复（loadCalendar 重拉）
            page.locator("[data-testid=calendar-prev]").click()
            page.wait_for_timeout(900)
            check("上一月无失败红点（未造数月份）",
                  failed_badge(today_str).count() == 0, "")
            page.locator("[data-testid=calendar-today]").click()
            page.wait_for_selector(f"[data-testid=calendar-day-failed-{today_str}]", timeout=6000)
            check("回到本月 → 今日格失败红点恢复（月度切换同步）",
                  failed_badge(today_str).count() == 1 and failed_badge(today_str).inner_text().strip() == "2", "")

            # 点调度徽标 → 运行详情抽屉（既有逻辑不动；last_run 为直插运行；s1 徽标在今日/ D2 两格均出现，须限定今日格）
            cell(today_str).locator(f"[data-testid=calendar-badge-{sched_ids[0]}]").click()
            page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=6000)
            check("点日历徽标 → 运行详情抽屉打开（点击行为不变）", True)
            page.wait_for_timeout(800)
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=run-detail-drawer]", state="detached", timeout=5000)
            check("Esc 关闭运行详情抽屉", True)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 6. 清理冒烟数据 ----------
        for sid in sched_ids:
            http(f"/api/schedules/{sid}", "DELETE", token=admin_token)
        check("清理冒烟调度 %d 个" % len(sched_ids), True)
        if flow_id:
            http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
        if ds_id:
            http(f"/api/datasources/{ds_id}", "DELETE", token=admin_token)
        try:
            ext_db.unlink()
        except OSError:
            pass

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, preview_cfg, ext_db):
            try:
                pth.unlink()
            except OSError:
                pass
        # sqlite WAL 模式会留下 -wal/-shm 伴生文件，一并清理保证零残留
        for suffix in ("-wal", "-shm"):
            try:
                Path(str(db_path) + suffix).unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
