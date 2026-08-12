#!/usr/bin/env python3
"""Run44-A 冒烟：运行详情抽屉加载竞态修复（加载中 Esc 关闭后响应落地重开抽屉 / 旧响应覆盖新内容）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5360/8110，仅动这两个端口），结束清理进程、临时库与预览配置。

覆盖（Run44-A 验收）：
1) 场景3·正常加载回归：点「上次运行」徽标 → 乐观占位 + skeleton → 完整快照落地 → 抽屉显示该运行；
2) 场景1·加载中 Esc 关闭：详情请求 mock 延迟 1.5s，打开后 300ms 按 Esc 关闭，
   响应落地后抽屉不得重开（修复前此断言失败——旧代码 setRunDetail(full) 会把抽屉拉回来）；
3) 场景2·旧响应不覆盖新内容：打开 A（延迟 1.5s）→ Esc → 立即打开 B（延迟 100ms），
   A 的旧响应晚到不得覆盖 B 的内容（标题/内容仍显示运行 B）；
4) 全程 0 JS error；结束清理（冒烟调度/流程/数据源 + 进程 + 隔离库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run44_a_smoke.py
"""
from __future__ import annotations

import json
import os
import re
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
API_PORT = int(os.environ.get("E2E44A_API_PORT", "5360"))
WEB_PORT = int(os.environ.get("E2E44A_WEB_PORT", "8110"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run44A 抽屉竞态冒烟"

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


def _force_close(page, drawer, tries: int = 3) -> None:
    """Esc 强关抽屉（最多 tries 次，等 detached）。失败时静默——断言自会记录。"""
    from playwright.sync_api import TimeoutError as PWTimeout

    for _ in range(tries):
        if drawer.count() == 0:
            return
        page.keyboard.press("Escape")
        try:
            drawer.wait_for(state="detached", timeout=2000)
            return
        except PWTimeout:
            continue


def _wait_run_terminal(sid: int, token: str, timeout: int = 60) -> int | None:
    """轮询调度列表直到该调度最近运行进入终态，返回 last_run_id；超时返回 None。
    （无 GET /api/schedules/{id} 单条端点，列表端点含 last_run_id/last_status。）"""
    for _ in range(timeout):
        st, data = http("/api/schedules", token=token)
        if st == 200:
            items = data if isinstance(data, list) else data.get("items", data)
            s = next((x for x in items if x.get("id") == sid), None)
            if s and s.get("last_run_id") and s.get("last_status") not in ("running", "pending"):
                return s["last_run_id"]
        time.sleep(1)
    return None


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run44a_{stamp}.db")
    ext_db = Path(f"/tmp/datasail_run44a_ext_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d44a-preview.config.ts"
    admin_token = ""
    sched_ids: list[int] = []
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
        env["DATASAIL_JWT_SECRET"] = f"run44a-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 数据源/流程/2 调度 + 立即运行 → 2 条运行 ----------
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
            {"name": f"Run44A-DS-{stamp}", "db_type": "sqlite", "options": {"path": str(ext_db)}},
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
        st, fl = http("/api/flows", "POST", {"name": f"Run44A-Flow-{stamp}", "description": "", "dsl": dsl}, admin_token)
        check("API 建流程 → 201", st == 201 and fl.get("id"), str(st))
        flow_id = fl.get("id", 0)
        st, _ = http(f"/api/flows/{flow_id}/publish", "POST", token=admin_token)
        check("API 发布 v1 → 200", st == 200, str(st))

        run_ids: dict[int, int] = {}  # schedule_id -> last_run_id
        for name in ("甲", "乙"):
            s = http(
                "/api/schedules", "POST",
                {"name": f"Run44A-{name}-{stamp}", "flow_id": flow_id, "version": "v1",
                 "cron": "0 9 * * *", "tz": "Asia/Shanghai", "params": {}, "enabled": True},
                admin_token,
            )[1]
            check(f"API 建调度 {name} → 201", bool(s.get("id")), str(s.get("id")))
            sid = s["id"]
            sched_ids.append(sid)
            st_r, body = http(f"/api/schedules/{sid}/run", "POST", token=admin_token)
            check(f"API 立即运行 #{sid} → ok", st_r == 200 and body.get("ok") is True, str(st_r))
            rid = _wait_run_terminal(sid, admin_token)
            check(f"调度 {name} 运行进入终态（last_run_id 可查）", rid is not None, f"rid={rid}")
            run_ids[sid] = rid or 0
        run_a, run_b = run_ids[sched_ids[0]], run_ids[sched_ids[1]]
        check("两条运行 ID 各异", run_a and run_b and run_a != run_b, f"{run_a}/{run_b}")

        # ---------- 2. UI 三场景 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 详情 GET mock 延迟：runA 1.5s（制造「加载中关闭」窗口），runB 100ms（先落地）。
            # 用 add_init_script 包装 window.fetch 实现延迟——纯页面 JS，不阻塞 playwright
            # 主事件循环（route handler 里 sleep 会把 Esc/点击也排队到响应落地后，竞态窗口被破坏）。
            page.add_init_script(
                "(() => {\n"
                "  const __delay = " + json.dumps({str(run_a): 1500, str(run_b): 100}) + ";\n"
                "  const __orig = window.fetch.bind(window);\n"
                "  window.fetch = async (...args) => {\n"
                "    const url = typeof args[0] === 'string' ? args[0] : args[0].url;\n"
                "    const m = url.match(/\\/api\\/runs\\/(\\d+)$/);\n"
                "    if (m && __delay[m[1]] != null) {\n"
                "      await new Promise((r) => setTimeout(r, __delay[m[1]]));\n"
                "    }\n"
                "    return __orig(...args);\n"
                "  };\n"
                "})();\n"
            )

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector("table.tbl", timeout=10000)

            def badge(sname: str):
                return page.locator("tr", has_text=f"Run44A-{sname}-{stamp}").locator('button[title*="点击查看运行详情"]')

            drawer = page.locator("[data-testid=run-detail-drawer]")
            skeleton = page.locator("[data-testid=run-detail-skeleton]")

            # 场景3·回归：正常打开 → 乐观占位 + skeleton → 完整快照落地 → 显示该运行
            badge("甲").click()
            drawer.wait_for(state="visible", timeout=6000)
            check("场景3 打开 → 抽屉出现（乐观占位）", True)
            check("场景3 加载中 → skeleton 出现", skeleton.count() == 1)
            page.wait_for_selector("text=耗时：", timeout=6000)  # full 快照渲染完成
            check("场景3 加载完 → skeleton 消失 + 标题为运行 A",
                  skeleton.count() == 0 and drawer.locator(f"text=运行详情 #{run_a}").count() == 1,
                  f"#run_a={run_a}")
            _force_close(page, drawer)
            check("场景3 Esc 关闭抽屉", drawer.count() == 0)

            # 场景1·加载中 Esc 关闭：A 延迟 1.5s，打开后 300ms Esc，响应落地后抽屉不得重开
            badge("甲").click()
            drawer.wait_for(state="visible", timeout=6000)
            skeleton.wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(300)
            page.keyboard.press("Escape")
            try:
                drawer.wait_for(state="detached", timeout=5000)
            except Exception:
                pass
            page.wait_for_timeout(2500)  # A 的响应 1.5s 时已落地：修复前 setRunDetail(full) 会重开抽屉
            check("场景1 加载中 Esc 关闭 → 响应落地后抽屉不重开", drawer.count() == 0 and skeleton.count() == 0)
            _force_close(page, drawer)  # bug 版若重开则清场，保证场景2 能继续

            # 场景2·旧响应不覆盖新内容：A(1.5s) → Esc → 立即 B(100ms)，A 晚到不得覆盖 B
            badge("甲").click()
            drawer.wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(300)
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)  # 等抽屉卸载完成
            _force_close(page, drawer)  # 兜底清场：确保点乙时无遮罩拦截
            badge("乙").click()
            drawer.wait_for(state="visible", timeout=6000)
            page.wait_for_timeout(2200)  # B 已落地(0.1s)，A 也已落地(1.5s)且应被丢弃
            page.wait_for_selector("text=耗时：", timeout=6000)
            title_b = drawer.locator(f"text=运行详情 #{run_b}")
            title_a = drawer.locator(f"text=运行详情 #{run_a}")
            check("场景2 抽屉仍显示运行 B（A 旧响应未覆盖）",
                  skeleton.count() == 0 and title_b.count() == 1 and title_a.count() == 0,
                  f"A={run_a} B={run_b}")
            _force_close(page, drawer)
            check("场景2 结束 Esc 关闭抽屉", drawer.count() == 0)

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 3. 清理冒烟数据 ----------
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
        for pth in (db_path, ext_db, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
