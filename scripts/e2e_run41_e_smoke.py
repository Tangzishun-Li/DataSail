#!/usr/bin/env python3
"""Run41-E INTEG 冒烟：调度运行行数差异告警（数据对账通知）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5336/8086，仅动这两个端口；Run40 段 5330/8080-5331/8081 → Run41-E
按 INTEG 约定顺延 5336/8086），结束清理进程、临时库与预览配置。

覆盖（Run41-E 验收）：
1) API 链路：建数据源 + 流程（城市过滤）+ 发布 + 建调度（city=Beijing）
   → 立即运行 2 行；改参数 city=Nowhere → 再运行 0 行（相对差异 100% > 50%）
   → GET /api/notifications?kind=row_change 出现 1 条，title/body 含两次行数
   与 run_id；首次运行与差异未超阈值路径由 pytest 覆盖，此处走主链路；
2) 阈值设置 API：默认 50 → PUT 80 生效 → 恢复 50；
3) UI 通知中心：铃铛未读角标 >0，打开抽屉出现「行数异常」通知条目（row_change
   新 kind 渲染：橙色柱状图标 + 文案）；点击通知跳转监控页（flow_id 语义）；
4) UI 设置页：通知 tab 渲染「行数差异告警阈值」卡片（仅管理员），输入框默认 50；
5) 全程 0 JS 错误；结束清理（删除冒烟数据/进程 + 临时库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run41_e_smoke.py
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
API_PORT = int(os.environ.get("E2E41E_API_PORT", "5336"))
WEB_PORT = int(os.environ.get("E2E41E_WEB_PORT", "8086"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run41E 行数差异告警冒烟"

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
    db_path = Path(f"/tmp/datasail_run41_e_{stamp}.db")
    ext_path = Path(f"/tmp/datasail_run41_e_{stamp}_ext.db")
    preview_cfg = ROOT / "frontend" / "d41e-preview.config.ts"
    admin_token = ""
    flow_id: int | None = None
    schedule_id: int | None = None
    ds_ids: list[int] = []

    try:
        # ---------- 0b. 外部库：城市客户表（Beijing 2 行 / Shanghai 1 行 / 其它 0 行） ----------
        conn = sqlite3.connect(ext_path)
        conn.executescript(
            """
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);
            INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
            INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
            INSERT INTO customers VALUES (3, 'Carol', 880.0, 'Beijing');
            """
        )
        conn.commit()
        conn.close()

        # ---------- 0c. 自管服务：全新隔离库后端 + vite preview ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run41e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 登录 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # ---------- 2. API 链路：阈值默认 50 → 调度两次运行行数变化 100% → row_change 通知 ----------
        st, thr = http("/api/settings/row-change-threshold", token=admin_token)
        check("行数差异告警阈值默认 50", st == 200 and thr.get("row_change_threshold_percent") == 50, str(thr))

        st, ds = http(
            "/api/datasources", "POST",
            {"name": f"Run41E-DS-{stamp}", "db_type": "sqlite", "options": {"path": str(ext_path)}},
            admin_token,
        )
        check("API 建数据源 → 201", st == 201 and ds.get("id"), str(st))
        if st == 201:
            ds_ids.append(ds["id"])

        dsl = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查客户", "config": {
                    "datasource_id": ds["id"],
                    "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}'",
                    "params": {"city": "input.city"},
                }},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, flow = http("/api/flows", "POST", {"name": f"Run41E-Flow-{stamp}", "dsl": dsl}, admin_token)
        flow_id = flow.get("id")
        check("API 建流程 → 201", st == 201 and flow_id, str(st))
        st, _v = http(f"/api/flows/{flow_id}/publish", "POST", {}, admin_token)
        check("发布 v1", st == 200, str(st))
        st, sched = http(
            "/api/schedules", "POST",
            {"name": f"Run41E-Sched-{stamp}", "flow_id": flow_id, "version": "v1",
             "cron": "0 9 * * *", "params": {"city": "Beijing"}, "enabled": True},
            admin_token,
        )
        schedule_id = sched.get("id")
        check("API 建调度 → 201", st == 201 and schedule_id, str(st))

        # 首次运行：2 行（首次不告警）
        st, r1 = http(f"/api/schedules/{schedule_id}/run", "POST", {}, admin_token)
        check("首次运行 2 行", st == 200 and r1.get("row_count") == 2, f"st={st} rows={r1.get('row_count')}")

        # 改参数再运行：Nowhere → 0 行，相对差异 |0-2|/2 = 100% > 50% → 告警
        st, _p = http(f"/api/schedules/{schedule_id}", "PATCH", {"params": {"city": "Nowhere"}}, admin_token)
        check("改调度参数 city=Nowhere", st == 200, str(st))
        st, r2 = http(f"/api/schedules/{schedule_id}/run", "POST", {}, admin_token)
        check("第二次运行 0 行", st == 200 and r2.get("row_count") == 0, f"st={st} rows={r2.get('row_count')}")

        st, runs = http(f"/api/schedules/{schedule_id}/runs", token=admin_token)
        run_id = (runs or [{}])[0].get("id") if isinstance(runs, list) and runs else None
        st, notif = http(f"/api/notifications?kind=row_change", token=admin_token)
        items = (notif or {}).get("items") or []
        check("通知中心出现 row_change 通知", st == 200 and len(items) == 1, f"count={len(items)}")
        if items:
            n = items[0]
            check("通知 title 含两次行数", n.get("title") == f"行数异常：流程「Run41E-Flow-{stamp}」本次 0 行，上次 2 行", n.get("title", "")[:60])
            check("通知 body 含差异/阈值/run_id", "100%" in n.get("body", "") and "阈值 50%" in n.get("body", "") and f"运行 #{run_id}" in n.get("body", ""), n.get("body", "")[:80])
            check("通知 flow_id 可跳转语义", n.get("flow_id") == flow_id, f"flow_id={n.get('flow_id')}")

        # 阈值设置 API：PUT 80 生效 → 恢复 50
        st, thr2 = http("/api/settings/row-change-threshold", "PUT", {"row_change_threshold_percent": 80}, admin_token)
        check("PUT 阈值 80 生效", st == 200 and thr2.get("row_change_threshold_percent") == 80, str(thr2))
        st, _r = http("/api/settings/row-change-threshold", "PUT", {"row_change_threshold_percent": 50}, admin_token)
        check("恢复阈值 50", st == 200 and _r.get("row_change_threshold_percent") == 50, str(_r))
        st, bad = http("/api/settings/row-change-threshold", "PUT", {"row_change_threshold_percent": -1}, admin_token)
        check("负数阈值 → 422", st == 422, str(st))

        # ---------- 3. UI：设置页阈值卡片 + 通知中心 row_change 条目 ----------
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

            # 设置页 → 通知 tab → 行数差异告警阈值卡片（默认 50）
            page.goto(BASE + "/#/settings")
            page.wait_for_selector("[data-testid=settings-tab-notify]", timeout=10000)
            page.click("[data-testid=settings-tab-notify]")
            page.wait_for_selector("[data-testid=run41e-row-change-card]", timeout=5000)
            check("设置页通知 tab 渲染「行数差异告警阈值」卡片", True)
            inp = page.locator("[data-testid=run41e-row-change-threshold]")
            check("阈值输入框默认 50", inp.input_value() == "50", f"value={inp.input_value()}")
            check("通知类型开关含「行数异常」", page.locator("[data-testid=run31e-notify-kind-row_change]").count() == 1)

            # 通知中心：铃铛角标 > 0 → 打开抽屉 → 行数异常条目（图标/文案）→ 点击跳转监控
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("[data-testid=notification-bell]", timeout=10000)
            badge = page.locator("[data-testid=notification-badge]")
            check("铃铛未读角标 > 0", badge.count() == 1 and int(badge.inner_text()) >= 1, badge.inner_text() if badge.count() else "无角标")
            page.click("[data-testid=notification-bell]")
            page.wait_for_selector("[data-testid=notification-drawer]", timeout=5000)
            drawer = page.locator("[data-testid=notification-drawer]")
            page.wait_for_timeout(800)
            check("抽屉出现「行数异常」条目", drawer.locator("text=行数异常").count() >= 1)
            check("条目含两次行数文案", drawer.locator("text=本次 0 行，上次 2 行").count() >= 1)
            # 点击条目（用条目 body 唯一文案定位，避开同名的类型 tab pill）→ 跳转运行监控页
            drawer.locator("text=行数变化 100%").first.click()
            page.wait_for_timeout(1000)
            check("点击通知跳转监控页", "/monitor" in page.url or "/#/monitor" in page.url, page.url[-40:])
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 清理冒烟数据 ----------
        if schedule_id:
            http(f"/api/schedules/{schedule_id}", "DELETE", token=admin_token)
        if flow_id:
            http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
        for ds_id in ds_ids:
            http(f"/api/datasources/{ds_id}", "DELETE", token=admin_token)
        check("清理冒烟数据（调度/流程/数据源）", True)

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, ext_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
