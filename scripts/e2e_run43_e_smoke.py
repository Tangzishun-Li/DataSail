#!/usr/bin/env python3
"""Run43-E INTEG 冒烟：调度日历视图（月历展示运行分布与下次运行）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5354/8104，仅动这两个端口），结束清理进程、临时库与预览配置。

覆盖（Run43-E 验收）：
1) API 前置：GET /api/schedules/calendar?month=YYYY-MM 结构正确（month 回显 /
   days 按日聚合 / next_runs 落点）；非法 month → 422；
2) UI 视图切换：顶部「列表 / 日历」Segmented，切到日历出现月历网格（周一~周日列头）；
3) UI 本月格子：建 2 个调度 + 立即运行 → 今日格子出现 2 个调度徽标（颜色点 + 名称截断）
   与「2 次 · 成功率 100%」小字；
4) UI 徽标点击：点今日格子徽标 → 运行详情抽屉打开（复用 last_run_id 跳转逻辑）；
5) UI 跨月切换：上一月 → 空月提示（无运行且无落点）；「回到本月」→ 恢复本月视图；
6) 全程 0 JS 错误；结束清理（删除冒烟调度/流程/数据源 + 进程 + 临时库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run43_e_smoke.py
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E43E_API_PORT", "5354"))
WEB_PORT = int(os.environ.get("E2E43E_WEB_PORT", "8104"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run43E 调度日历冒烟"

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
    db_path = Path(f"/tmp/datasail_run43e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d43e-preview.config.ts"
    admin_token = ""
    sched_ids: list[int] = []  # 冒烟创建的调度，结束前清理
    flow_id = ds_id = 0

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
        env["DATASAIL_JWT_SECRET"] = f"run43e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 准备数据源/流程 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        ext_db = Path(f"/tmp/datasail_run43e_ext_{stamp}.db")
        import sqlite3

        conn = sqlite3.connect(ext_db)
        conn.executescript(
            "CREATE TABLE t (id INTEGER PRIMARY KEY, city TEXT);"
            "INSERT INTO t VALUES (1, 'Beijing'), (2, 'Shanghai');"
        )
        conn.commit()
        conn.close()
        st, ds = http(
            "/api/datasources", "POST",
            {"name": f"Run43E-DS-{stamp}", "db_type": "sqlite", "options": {"path": str(ext_db)}},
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
        st, fl = http("/api/flows", "POST", {"name": f"Run43E-Flow-{stamp}", "description": "", "dsl": dsl}, admin_token)
        check("API 建流程 → 201", st == 201 and fl.get("id"), str(st))
        flow_id = fl.get("id", 0)
        st, _ = http(f"/api/flows/{flow_id}/publish", "POST", token=admin_token)
        check("API 发布 v1 → 200", st == 200, str(st))

        # ---------- 2. API 前置断言：calendar 端点结构 + 空月 + 非法 month ----------
        this_month = time.strftime("%Y-%m")
        today = time.strftime("%Y-%m-%d")
        st, cal = http(f"/api/schedules/calendar?month={this_month}", token=admin_token)
        check("API calendar 结构（month 回显 + days/next_runs 空数组）",
              st == 200 and cal.get("month") == this_month and cal.get("days") == [] and cal.get("next_runs") == [], str(st))
        st_bad, _ = http("/api/schedules/calendar?month=2026-13", token=admin_token)
        check("API 非法 month → 422", st_bad == 422, str(st_bad))

        # ---------- 3. 建 2 个调度 + 立即运行（今日产生运行记录） ----------
        s1 = http(
            "/api/schedules", "POST",
            {"name": f"Run43E-甲-{stamp}", "flow_id": flow_id, "version": "v1",
             "cron": "0 9 * * *", "tz": "Asia/Shanghai", "params": {}, "enabled": True},
            admin_token,
        )[1]
        s2 = http(
            "/api/schedules", "POST",
            {"name": f"Run43E-乙-{stamp}", "flow_id": flow_id, "version": "v1",
             "cron": "30 14 * * *", "tz": "Asia/Shanghai", "params": {}, "enabled": True},
            admin_token,
        )[1]
        check("API 建 2 个调度 → 201", bool(s1.get("id")) and bool(s2.get("id")), f"{s1.get('id')}/{s2.get('id')}")
        sched_ids = [s1["id"], s2["id"]]
        for sid in sched_ids:
            st_r, body = http(f"/api/schedules/{sid}/run", "POST", token=admin_token)
            check(f"API 立即运行 #{sid} → ok", st_r == 200 and body.get("ok") is True, str(st_r))
        # 日历今日格子：2 次运行、2 个 schedule_ids、成功率 100%
        st, cal = http(f"/api/schedules/calendar?month={this_month}", token=admin_token)
        today_agg = next((d for d in cal.get("days", []) if d["date"] == today), None)
        check("API 今日聚合 runs=2 / success=2 / schedule_ids 2 个",
              st == 200 and bool(today_agg) and today_agg["runs"] == 2 and today_agg["success"] == 2
              and sorted(today_agg["schedule_ids"]) == sorted(sched_ids),
              str(today_agg))
        # next_run 落点：2 个启用调度都应有（每天 cron → 明天或今天，均在当月或次月，至少 >0 条）
        check("API next_runs 含 2 个调度落点", st == 200 and len(cal.get("next_runs", [])) == 2,
              str([n["schedule_id"] for n in cal.get("next_runs", [])]))

        # ---------- 4. UI：切日历视图 → 本月格子徽标/次数 → 点徽标开抽屉 → 跨月空态 → 回到本月 ----------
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
            page.wait_for_selector("text=定时任务", timeout=10000)

            # 视图切换 Segmented 存在，默认列表；切到日历
            # （顶部导航也有「定时任务」字样，须等调度页专属元素才算页就绪）
            page.wait_for_selector("[data-testid=schedule-view-calendar]", timeout=6000)
            check("视图切换 Segmented（列表/日历）存在", page.locator("[data-testid=schedule-view-list]").count() > 0
                  and page.locator("[data-testid=schedule-view-calendar]").count() > 0)
            page.locator("[data-testid=schedule-view-calendar]").click()
            page.wait_for_selector("[data-testid=schedule-calendar]", timeout=6000)
            check("切日历视图 → 月历网格出现", True)

            # 周一~周日列头 + 今日高亮格
            grid_text = page.locator("[data-testid=schedule-calendar]").inner_text()
            for w in ("周一", "周二", "周三", "周四", "周五", "周六", "周日"):
                if w not in grid_text:
                    check(f"列头 {w} 存在", False)
                    break
            else:
                check("周列头（周一~周日）齐全", True)
            today_cell = page.locator(f"[data-testid=calendar-day-{today}]")
            check("今日格子存在（今日高亮）", today_cell.count() == 1)

            # 今日格子：2 个调度徽标 + 次数/成功率小字
            check("今日格子 2 个调度徽标", today_cell.locator("[data-testid^=calendar-badge-]").count() == 2)
            stats = today_cell.locator("[data-testid=calendar-day-stats]")
            check("今日格子运行次数/成功率小字", stats.count() == 1 and "2 次" in stats.inner_text() and "100%" in stats.inner_text(),
                  stats.inner_text() if stats.count() else "")

            # 点徽标 → 运行详情抽屉（复用 last_run_id 跳转逻辑）
            page.locator(f"[data-testid=calendar-badge-{sched_ids[0]}]").click()
            page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=6000)
            page.wait_for_selector("text=运行详情", timeout=6000)
            check("点日历徽标 → 运行详情抽屉打开", True)
            # 等抽屉数据加载完再关（openRunDetail 拉全量期间按 Esc 会在响应落地后重开抽屉——先等稳定再关）
            page.wait_for_timeout(800)
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=run-detail-drawer]", state="detached", timeout=5000)
            check("Esc 关闭运行详情抽屉", True)

            # 跨月：上一月 → 空月提示（无运行且无落点）
            page.locator("[data-testid=calendar-prev]").click()
            page.wait_for_timeout(900)
            page.wait_for_selector("[data-testid=calendar-empty]", timeout=6000)
            check("上一月 → 空月提示出现", True)
            check("非本月时出现「回到本月」", page.locator("[data-testid=calendar-today]").count() == 1)

            # 回到本月 → 今日格子徽标恢复
            page.locator("[data-testid=calendar-today]").click()
            page.wait_for_timeout(900)
            today_cell2 = page.locator(f"[data-testid=calendar-day-{today}]")
            check("回到本月 → 今日格子徽标恢复",
                  today_cell2.locator("[data-testid^=calendar-badge-]").count() == 2)

            # 切回列表视图：列表行仍在（行为不变）
            page.locator("[data-testid=schedule-view-list]").click()
            page.wait_for_selector("table.tbl", timeout=6000)
            check("切回列表视图 → 表格仍在（列表行为不变）", page.locator("tr", has_text=f"Run43E-甲-{stamp}").count() == 1)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 5. 清理冒烟数据 ----------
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
        for pth in (db_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
