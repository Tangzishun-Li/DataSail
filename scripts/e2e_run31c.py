#!/usr/bin/env python3
"""Run31-C E2E 冒烟：运行历史表头排序（耗时/行数/状态，后端 sort+order 参数）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口；被占用时退出码 2，绝不误杀其他进程），
结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run31c.py

覆盖（验收标准逐条）：
1) API：GET /api/runs?sort=duration_ms&order=desc 生效（造数后断言顺序）；
2) API：非法 sort / order → 422；
3) UI：调度运行历史抽屉（RunHistoryDrawer）默认 id desc（首行=最新运行）；
4) UI：点「耗时」表头 → 降序，首行=最慢（8000 ms）；再点一次 → 升序变序（200 ms 在前）；
5) UI：点「行数」换列 → 按行数降序，首行=3 行那条；▲▼ 指示 aria-label 断言；
6) O4 首登改密适配（must_change_password 清标志）；全程 0 JS 错误；
   结束清理（删除进程、预览配置与隔离库）。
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
BASE = "http://127.0.0.1:8050"
API = "http://127.0.0.1:5300"
PORTS = (5300, 8050)

PREFIX = "Run31C运行历史排序冒烟"
CRON_NEVER = "0 0 29 2 *"  # 闰年 2/29 才触发——测试期间绝不自动触发，只走手动立即运行

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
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
    """清理本脚本自起的进程组；兜底扫端口（启动前已确认空闲，残留只可能是本脚本孤儿）。"""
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


def _dur_text(ms: int) -> str:
    """与 RunHistoryDrawer fmtMs 同款文案：>=1000ms → 'x.x s'，否则 'N ms'。"""
    return f"{(ms / 1000):.1f} s" if ms >= 1000 else f"{ms} ms"


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run31c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d31c-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 全新后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()

        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            "    port: 8050,\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            "      '/api': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
            "      '/share': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
            "    },\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        # dist 缺失时先构建（worktree 前端通常无产物）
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
        env["DATASAIL_JWT_SECRET"] = f"run31c-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = "http://127.0.0.1:5300"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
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
        check("自管服务就绪（后端 5300 + 前端 8050）", _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配（新建库默认 must_change_password=True） ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # ---------- 2. API：sort/order 参数（空库先验 200 与 422） ----------
        st, r = api("/api/runs?sort=duration_ms&order=desc&limit=10", token=token)
        check("API：sort=duration_ms&order=desc 返回 200", st == 200 and "items" in r, str(st))
        st, _ = api("/api/runs?sort=bogus", token=token)
        check("API：非法 sort → 422", st == 422, str(st))
        st, _ = api("/api/runs?order=up", token=token)
        check("API：非法 order → 422", st == 422, str(st))

        # ---------- 3. 造数：流程 + 发布 + 调度 + 立即运行 3 次（不同耗时由 DB 直改受控） ----------
        dsl = {
            "nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ],
        }
        st, flow = api("/api/flows", "POST", {"name": "Run31C排序流程", "description": "", "dsl": dsl}, token)
        assert st == 201, flow
        flow_id = flow.get("id")
        st, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        check("发布流程 v1", st == 200, str(st))
        st, sched = api(
            "/api/schedules", "POST",
            {"name": "Run31C排序任务", "flow_id": flow_id, "version": "v1", "cron": CRON_NEVER,
             "params": {}, "enabled": True, "max_retries": 0, "retry_delay_minutes": 5},
            token,
        )
        assert st == 201, sched
        sid = sched.get("id")
        check("创建调度（cron 闰年 2/29，绝不自动触发）", st == 201, f"sid={sid}")

        run_ids = []
        for i in range(3):
            st, r = api(f"/api/schedules/{sid}/run", "POST", {}, token)
            assert st == 200, r
            st, rows = api(f"/api/runs?schedule_id={sid}&limit=10&sort=id&order=desc", token=token)
            assert st == 200, rows
            run_ids.append(rows["items"][0]["id"])
            check(f"立即运行第 {i + 1} 次落库（source=schedule）", rows["items"][0]["source"] == "schedule", f"id={run_ids[-1]}")
        r1, r2, r3 = run_ids
        # DB 直改受控：创建顺序 r1→r2→r3，耗时 8000/200/5000，行数 3/1/2
        with sqlite3.connect(db_path) as conn:
            for rid, dur, rc in ((r1, 8000, 3), (r2, 200, 1), (r3, 5000, 2)):
                conn.execute("UPDATE flow_runs SET duration_ms = ?, row_count = ? WHERE id = ?", (dur, rc, rid))
        check("DB 直改 3 条运行耗时/行数（8000/200/5000 · 3/1/2）", True)

        # API 侧验证排序（走抽屉同款参数）
        st, rows = api(f"/api/runs?schedule_id={sid}&sort=duration_ms&order=desc&limit=10", token=token)
        order_desc = [x["id"] for x in rows["items"]]
        check("API：耗时降序 = [r1(8000), r3(5000), r2(200)]", order_desc == [r1, r3, r2], str(order_desc))
        st, rows = api(f"/api/runs?schedule_id={sid}&sort=duration_ms&order=asc&limit=10", token=token)
        order_asc = [x["id"] for x in rows["items"]]
        check("API：耗时升序 = [r2(200), r3(5000), r1(8000)]", order_asc == [r2, r3, r1], str(order_asc))

        # ---------- 4. UI：调度页 → 历史抽屉 → 表头排序交互 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=15000)
            page.goto(BASE + "/#/schedules")
            page.wait_for_url("**/#/schedules", timeout=15000)
            page.wait_for_selector(f"[data-testid=btn-run-now-{sid}]", timeout=20000)
            check("UI：调度列表显示 Run31C 任务", True)

            # 打开运行历史抽屉
            row = page.locator(f"tr:has([data-testid=btn-run-now-{sid}])")
            row.locator("button:has-text('历史')").click()
            page.wait_for_selector("[data-testid=run-history-drawer]", timeout=15000)
            page.wait_for_selector(f"[data-testid=run-history-row-{r1}]", timeout=15000)

            first_row_id = lambda: page.locator("[data-testid^=run-history-row-]").first.get_attribute("data-testid")  # noqa: E731
            first_dur = lambda: page.locator("[data-testid^=run-history-row-]").first.locator("td").nth(2).inner_text().strip()  # noqa: E731

            def wait_first(rid: int):
                page.wait_for_function(
                    "id => (document.querySelector('[data-testid^=run-history-row-]')"
                    "?.getAttribute('data-testid') || '') === 'run-history-row-' + id",
                    arg=str(rid),
                    timeout=15000,
                )

            check("抽屉默认 id desc：首行=最新 r3", first_row_id() == f"run-history-row-{r3}", first_row_id())
            check("抽屉首行耗时=5.0 s（5000 ms）", first_dur() == _dur_text(5000), first_dur())
            check("默认无排序列指示（无表头 ▲/▼）", page.locator('[aria-label^="排序指示："]').count() == 0)

            # 点「耗时」→ 降序：首行 = 最慢 r1（8000 ms）
            page.click("[data-testid=run31c-sort-duration]")
            wait_first(r1)
            check("点「耗时」→ 降序：首行=最慢 r1(8000 ms)", first_row_id() == f"run-history-row-{r1}", first_row_id())
            check("首行耗时=8.0 s", first_dur() == _dur_text(8000), first_dur())
            check("耗时降序指示 ▲▼ 存在", page.locator('[aria-label="排序指示：按耗时降序"]').count() == 1)

            # 再点「耗时」→ 升序：首行变 r2（200 ms）
            page.click("[data-testid=run31c-sort-duration]")
            wait_first(r2)
            check("再点「耗时」→ 升序变序：首行=r2(200 ms)", first_row_id() == f"run-history-row-{r2}", first_row_id())
            check("首行耗时=200 ms", first_dur() == _dur_text(200), first_dur())
            check("耗时升序指示存在", page.locator('[aria-label="排序指示：按耗时升序"]').count() == 1)

            # 点「行数」换列 → 行数降序：首行=r1（3 行）
            page.click('[aria-label="按行数排序"]')
            page.wait_for_function(
                "(ids) => { const rows = [...document.querySelectorAll('[data-testid^=run-history-row-]')];"
                " const f = (rows[0] && rows[0].getAttribute('data-testid')) || '';"
                " const s = (rows[1] && rows[1].getAttribute('data-testid')) || '';"
                " return f === 'run-history-row-' + ids[0] && s === 'run-history-row-' + ids[1] && rows.length >= 2; }",
                arg=[r1, r3],
                timeout=15000,
            )
            check("点「行数」换列 → 行数降序：首行=r1(3 行) 次行=r3(2 行)", True)
            check("行数降序指示存在", page.locator('[aria-label="排序指示：按行数降序"]').count() == 1)
            # 耗时列指示应消失（换列后旧列不显示）
            check("换列后耗时指示消失", page.locator('[aria-label^="排序指示：按耗时"]').count() == 0)

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        for proc in (backend_proc, frontend_proc):
            if proc and proc.poll() is None:
                proc.terminate()
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        if db_path.exists():
            db_path.unlink()

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
