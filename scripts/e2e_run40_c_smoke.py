#!/usr/bin/env python3
"""Run40-C INTEG 冒烟：调度时区可配置（FlowSchedule.tz）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5326/8076，仅动这两个端口；Run39 各卡 5321-5325/8071-8075 已用过，
本卡从 5326/8076 起），结束清理进程、临时库与预览配置。

覆盖（Run40-C 验收）：
1) API 前置：POST /api/schedules 带 tz=Asia/Tokyo → 201 且 tz 回显、next_run_at
   按 Tokyo 解释（09:00 JST = 00:00 UTC 整点）；非法 tz（Mars/Olympus）→ 422；
   缺省 tz → 默认 Asia/Shanghai；
2) UI 表单：新建弹窗出现「时区」输入框（默认 Asia/Shanghai，datalist 建议）；
3) UI 新建带 tz=America/New_York 调度 → 列表行显示时区徽标与 next_run；
4) UI 编辑回显：重开编辑弹窗时区输入框值 = America/New_York；
5) 全程 0 JS 错误；结束清理（删除冒烟调度 + 进程 + 临时库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run40_c_smoke.py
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
API_PORT = int(os.environ.get("E2E40C_API_PORT", "5326"))
WEB_PORT = int(os.environ.get("E2E40C_WEB_PORT", "8076"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run40C 时区配置冒烟"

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
    db_path = Path(f"/tmp/datasail_run40c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d40c-preview.config.ts"
    admin_token = ""
    sched_ids: list[int] = []  # 冒烟创建的调度，结束前清理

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
        env["DATASAIL_JWT_SECRET"] = f"run40c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 准备流程 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # 建 sqlite 数据源 + 流程 + 发布 v1（调度必须绑定已发布流程）
        ext_db = Path(f"/tmp/datasail_run40c_ext_{stamp}.db")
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
            {"name": f"Run40C-DS-{stamp}", "db_type": "sqlite", "options": {"path": str(ext_db)}},
            admin_token,
        )
        check("API 建 sqlite 数据源 → 201", st == 201 and ds.get("id"), str(st))
        dsl = {
            "nodes": [
                {
                    "id": "n1", "type": "sql_source", "label": "查城市",
                    "config": {"datasource_id": ds["id"], "sql": "SELECT city FROM t", "params": {}},
                },
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, fl = http("/api/flows", "POST", {"name": f"Run40C-Flow-{stamp}", "description": "", "dsl": dsl}, admin_token)
        check("API 建流程 → 201", st == 201 and fl.get("id"), str(st))
        st, _ = http(f"/api/flows/{fl['id']}/publish", "POST", token=admin_token)
        check("API 发布 v1 → 200", st == 200, str(st))

        # ---------- 2. API 前置断言：tz 创建 / 非法 422 / 默认值 ----------
        st, s1 = http(
            "/api/schedules", "POST",
            {"name": f"Run40C-Tokyo-{stamp}", "flow_id": fl["id"], "version": "v1",
             "cron": "0 9 * * *", "tz": "Asia/Tokyo", "params": {}, "enabled": True},
            admin_token,
        )
        check("API 建 tz=Asia/Tokyo 调度 → 201", st == 201 and s1.get("id"), str(st))
        check("API tz 回显 Asia/Tokyo", st == 201 and s1.get("tz") == "Asia/Tokyo", str(s1.get("tz")))
        nxt = s1.get("next_run_at", "")
        tokyo_ok = bool(nxt) and nxt.endswith(":00:00") and nxt[11:13] == "00"  # 09:00 JST = 00:00 UTC
        check("next_run_at 按 Tokyo 解释（00:00 UTC 整点）", tokyo_ok, nxt)
        if st == 201:
            sched_ids.append(s1["id"])

        st_bad, raw_bad = http(
            "/api/schedules", "POST",
            {"name": f"Run40C-Bad-{stamp}", "flow_id": fl["id"], "version": "v1",
             "cron": "0 9 * * *", "tz": "Mars/Olympus", "params": {}, "enabled": True},
            admin_token,
        )
        check("API 非法 tz → 422", st_bad == 422, str(st_bad))

        st_def, s_def = http(
            "/api/schedules", "POST",
            {"name": f"Run40C-Default-{stamp}", "flow_id": fl["id"], "version": "v1",
             "cron": "0 9 * * *", "params": {}, "enabled": True},
            admin_token,
        )
        check("API 缺省 tz → 默认 Asia/Shanghai", st_def == 201 and s_def.get("tz") == "Asia/Shanghai", str(s_def.get("tz")))
        if st_def == 201:
            sched_ids.append(s_def["id"])

        # ---------- 3. UI：新建带时区调度 → 列表时区标注 + next_run ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        ui_name = f"Run40C-UI-{stamp}"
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

            # 新建弹窗：时区输入框存在且默认 Asia/Shanghai
            page.locator("button:has-text('新建定时任务')").first.click()
            page.wait_for_selector("[data-testid=schedule-tz-input]", timeout=5000)
            tz_val = page.locator("[data-testid=schedule-tz-input]").input_value()
            check("表单时区输入框默认 Asia/Shanghai", tz_val == "Asia/Shanghai", tz_val)
            # 非法时区即时标红（datalist 外手动输入）
            page.fill("[data-testid=schedule-tz-input]", "Mars/Olympus")
            page.wait_for_selector("[data-testid=tz-error]", timeout=3000)
            check("非法时区即时标红 tz-error", True)
            page.fill("[data-testid=schedule-tz-input]", "America/New_York")
            page.wait_for_timeout(300)

            # 选流程（版本通常随流程自动带出首个已发布版本 v1）
            page.locator("button:has-text('选择流程…')").first.click()
            page.wait_for_timeout(500)
            page.locator(f"button:has-text('{fl['name']}')").first.click()
            page.wait_for_timeout(500)
            # 版本未自动带出时才手动选（只有一个已发布版本时 loadVersions 自动填 v1）
            if page.locator("button:has-text('选择版本…')").count() > 0:
                page.locator("button:has-text('选择版本…')").first.click()
                page.wait_for_timeout(400)
                page.locator("button:has-text('v1')").first.click()
                page.wait_for_timeout(400)
            page.locator("input[data-testid=schedule-cron-input]").fill("0 9 * * *")
            page.locator("input[placeholder='如：每日订单汇总同步']").fill(ui_name)
            page.locator("button:has-text('创建')").click()
            page.wait_for_selector(f"text=已创建定时任务「{ui_name}」", timeout=6000)
            check("UI 保存成功 toast「已创建定时任务…」", True)

            # 列表行：时区徽标 + next_run 徽标（fmtTime 本地化显示，如 8/12/2026, 9:00:00 PM）
            row = page.locator("tr", has_text=ui_name)
            check("列表行出现 America/New_York 时区徽标", row.locator("[data-testid^=schedule-tz-]").count() > 0 and "America/New_York" in row.inner_text(), "")
            next_badge = row.locator(".badge-blue").first
            check("列表行出现下次运行徽标（next_run 时间）", bool(next_badge.inner_text() and ":" in next_badge.inner_text()), next_badge.inner_text()[:60])

            # API 复核 UI 新建调度的 tz 落库
            st, lst = http("/api/schedules", token=admin_token)
            hit = next((x for x in lst if x["name"] == ui_name), None)
            check("API 复核 UI 新建调度 tz=America/New_York", st == 200 and bool(hit) and hit.get("tz") == "America/New_York", str(hit.get("tz")) if hit else "")
            if hit:
                sched_ids.append(hit["id"])

            # 编辑回显：时区输入框值 = America/New_York
            page.locator("tr", has_text=ui_name).locator("button:has-text('编辑')").click()
            page.wait_for_selector(f"text=编辑定时任务「{ui_name}」", timeout=5000)
            tz_val2 = page.locator("[data-testid=schedule-tz-input]").input_value()
            check("编辑回显时区 America/New_York", tz_val2 == "America/New_York", tz_val2)
            # 关闭弹窗（Esc）
            page.keyboard.press("Escape")
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 清理冒烟数据 ----------
        for sid in sched_ids:
            http(f"/api/schedules/{sid}", "DELETE", token=admin_token)
        check("清理冒烟调度 %d 个" % len(sched_ids), True)
        http(f"/api/flows/{fl['id']}", "DELETE", token=admin_token)
        http(f"/api/datasources/{ds['id']}", "DELETE", token=admin_token)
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
