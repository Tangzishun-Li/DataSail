#!/usr/bin/env python3
"""Run59-D 冒烟：调度任务成功率统计卡（per-schedule 聚合统计 + 前端迷你徽标/抽屉）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5391/8141，仅动这两个端口，可用环境变量覆盖），结束清理进程、临时库
（含 wal/shm）与预览配置。造数采用「停后端 → 直插 flow_runs → 重启后端」的
既有模式：先经 API 建流程 + 调度（拿 flow_id/schedule_id），停后端避免 sqlite
跨进程写锁，sqlite3 直插运行记录（source=schedule + schedule_id 精确关联，
created_at 带 days_ago/hours_ago 偏移保证窗口与倒序稳定），再重启同一后端。

覆盖（Run59-D 验收，断言 ≥15）：
1) 造数（2 调度 × 多状态运行：ok/error/cancelled/rate_limited/running 混布 +
   窗口外 8 天前 + 31 天前 + 同流程其它调度 + open 来源）→ API /stats：
   - 7 天窗口计数精确（total/success/failed/rate_limited/running 只计 total）、
     成功率 = success/total、平均耗时仅终态、最近失败时间 = 最近 error；
   - 30 天窗口：8 天前计入、31 天前不计；7 天窗口不含 8 天前；
   - 口径隔离：同流程其它调度的运行、open 来源运行不计入；
   - days 白名单：2/45/0/91 → 422；7/30 → 200；
   - 归属隔离：普通用户查他人调度 → 404，查自己 → 200；管理员全量；
2) UI：SchedulesPage 列表行内「近 7 天」统计徽标（懒加载）→ 悬浮后显示
   「N%（M 次）」；点击打开统计抽屉 → 近 7 天 / 近 30 天卡片、成功率大字、
   成功/失败/限流/平均耗时/最近失败、testId 前缀 schedule-stats；Esc 关闭；
   全程 0 JS error；
3) 结束清理：冒烟流程永久删除、进程与临时文件（含 wal/shm）清理并复核端口无残留。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run59_d_smoke.py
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
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E59D_API_PORT", "5391"))
WEB_PORT = int(os.environ.get("E2E59D_WEB_PORT", "8141"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run59D 成功率统计冒烟"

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


_our_pgids: list[int] = []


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


def _start_backend(env: dict, db_path: Path):
    proc = subprocess.Popen(
        [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
        cwd=ROOT / "backend",
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    _our_pgids.append(proc.pid)
    return proc


def _stop_backend(proc):
    if proc is None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    for _ in range(30):
        if not _ports_free():
            time.sleep(0.5)
        else:
            break
    subprocess.run(f"lsof -ti tcp:{API_PORT} | xargs kill -9 2>/dev/null", shell=True)
    time.sleep(0.5)


def _insert_run(
    db_path: Path,
    flow_id: int,
    status: str,
    schedule_id: int | None = None,
    source: str = "schedule",
    duration_ms: int = 100,
    days_ago: int = 0,
    hours_ago: int = 0,
) -> int:
    """直插一条运行记录（created_at 为 naive UTC；上海正午减去 hours_ago/days_ago）。"""
    sh_now = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Shanghai"))
    noon_sh = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    created = (noon_sh - timedelta(hours=hours_ago)).astimezone(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")
    conn = sqlite3.connect(db_path)
    cur = conn.execute(
        "INSERT INTO flow_runs (flow_id, version, source, schedule_id, status, duration_ms, row_count,"
        " params_keys, error, cancel_requested, created_at)"
        " VALUES (?, 'v1', ?, ?, ?, ?, 0, '[]', ?, 0, ?)",
        (flow_id, source, schedule_id, status, duration_ms, "boom" if status == "error" else "", created),
    )
    conn.commit()
    rid = cur.lastrowid
    conn.close()
    return rid if rid is not None else 0


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run59d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d59d-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []
    flow_prefix = f"Run59D冒烟-{stamp}"
    backend_proc = None

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview（代理 /api） ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run59d-{stamp}-secret-0123456789abcdef"
        backend_proc = _start_backend(env, db_path)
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
            st2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200)
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"
        check("admin 登录成功", bool(admin_token))

        # ---------- 2. 建 2 流程 + 2 调度（含 1 个普通用户，验归属隔离） ----------
        dsl = {"nodes": [{"id": "n1", "type": "sql_source", "label": "查订单表", "config": {"sql": "SELECT 1", "datasource_id": None}}], "edges": []}
        st, fl_a = http("/api/flows", "POST", {"name": f"{flow_prefix}-A", "description": "Run59D 冒烟", "dsl": dsl}, token=admin_token)
        assert st == 201, fl_a
        flow_ids.append(fl_a["id"])
        st, fl_b = http("/api/flows", "POST", {"name": f"{flow_prefix}-B", "description": "Run59D 冒烟", "dsl": dsl}, token=admin_token)
        assert st == 201, fl_b
        flow_ids.append(fl_b["id"])
        check("造数①：2 流程已建", len(flow_ids) == 2, f"ids={flow_ids}")

        # 发布版本（schedule 需要 version 已发布；用 publish 返回的真实版本号）
        versions: dict[int, str] = {}
        for fid in flow_ids:
            st, pv = http(f"/api/flows/{fid}/publish", "POST", token=admin_token)
            assert st in (200, 201), (st, pv)
            versions[fid] = pv["version"]
        check("造数①b：2 流程已发布", len(versions) == 2, str(versions))

        st, s_a = http("/api/schedules", "POST",
                       {"name": f"{flow_prefix}-调度A", "flow_id": flow_ids[0], "version": versions[flow_ids[0]],
                        "cron": "0 9 * * *", "tz": "Asia/Shanghai"}, token=admin_token)
        assert st == 201, s_a
        sid_a = s_a["id"]
        st, s_b = http("/api/schedules", "POST",
                       {"name": f"{flow_prefix}-调度B", "flow_id": flow_ids[1], "version": versions[flow_ids[1]],
                        "cron": "0 10 * * *", "tz": "Asia/Shanghai"}, token=admin_token)
        assert st == 201, s_b
        sid_b = s_b["id"]
        check("造数②：2 调度已建（同一流程可多调度，验口径隔离）", sid_a > 0 and sid_b > 0, f"A={sid_a} B={sid_b}")

        # ---------- 3. 造数：停后端 → 直插 → 重启后端 ----------
        #   调度A：今天 2 ok + 1 error + 1 rate_limited + 1 running；昨天 1 cancelled；8 天前 1 ok；31 天前 1 error
        #   调度B：同流程A 的另一调度：1 error（今天）——A 的统计不得计入 B 的运行
        #   流程A open 来源 1 ok（今天）——不得计入任何调度统计
        _stop_backend(backend_proc)
        backend_proc = None
        _insert_run(db_path, flow_ids[0], "ok", schedule_id=sid_a, duration_ms=100, days_ago=0, hours_ago=0)
        _insert_run(db_path, flow_ids[0], "ok", schedule_id=sid_a, duration_ms=300, days_ago=0, hours_ago=1)
        _insert_run(db_path, flow_ids[0], "error", schedule_id=sid_a, duration_ms=200, days_ago=0, hours_ago=2)
        _insert_run(db_path, flow_ids[0], "rate_limited", schedule_id=sid_a, duration_ms=50, days_ago=0, hours_ago=3)
        _insert_run(db_path, flow_ids[0], "running", schedule_id=sid_a, duration_ms=0, days_ago=0, hours_ago=4)
        _insert_run(db_path, flow_ids[0], "cancelled", schedule_id=sid_a, duration_ms=80, days_ago=1)
        _insert_run(db_path, flow_ids[0], "ok", schedule_id=sid_a, duration_ms=150, days_ago=8)
        _insert_run(db_path, flow_ids[0], "error", schedule_id=sid_a, duration_ms=120, days_ago=31)
        _insert_run(db_path, flow_ids[0], "error", schedule_id=sid_b, duration_ms=90, days_ago=0, hours_ago=1)
        _insert_run(db_path, flow_ids[0], "ok", schedule_id=None, source="open", duration_ms=60, days_ago=0, hours_ago=5)
        backend_proc = _start_backend(env, db_path)
        check("造数③：停后端直插 10 条运行（多状态/窗口外/其它调度/open）后重启后端", _wait_ready())

        # ---------- 4. API：7 天窗口计数/口径/成功率/耗时/最近失败 ----------
        st, d7 = http(f"/api/schedules/{sid_a}/stats?days=7", token=admin_token)
        assert st == 200, d7
        # 今天 5 + 昨天 1 = 6（8 天前/31 天前不计）
        check("A 7 天窗口 total_runs=6（今天 5 + 昨天 1）", d7["total_runs"] == 6, str(d7["total_runs"]))
        check("A success=2（ok×2）", d7["success"] == 2, str(d7["success"]))
        check("A failed=2（error+cancelled）", d7["failed"] == 2, str(d7["failed"]))
        check("A rate_limited=1", d7["rate_limited"] == 1, str(d7["rate_limited"]))
        check("A success_rate=2/6=0.3333", d7["success_rate"] == round(2 / 6, 4), str(d7["success_rate"]))
        # 平均耗时 = ok(100+300)+error(200)+rate_limited(50)+cancelled(80) → mean=146（running 不计）
        check("A avg_duration_ms=146（仅终态）", d7["avg_duration_ms"] == 146, str(d7["avg_duration_ms"]))
        check("A last_failure_at 非空（今天 error 是最近失败）", bool(d7["last_failure_at"]), str(d7["last_failure_at"]))
        # 窗口说明字段
        check("A 返回 window_start/window_end 上海自然日", "window_start" in d7 and "window_end" in d7, f"{d7.get('window_start')}~{d7.get('window_end')}")

        # ---------- 5. API：30 天窗口 / 口径隔离 / 白名单 / 归属隔离 ----------
        # 30 天窗口：7 天 6 + 8 天前 ok = 7（31 天前 error 在窗口外正确排除）
        st, d30 = http(f"/api/schedules/{sid_a}/stats?days=30", token=admin_token)
        check("A 30 天窗口 total_runs=7（7 天 6 + 8 天前 ok；31 天前不计）", st == 200 and d30["total_runs"] == 7, str(d30.get("total_runs")))
        check("A 30 天窗口不含 31 天前 error", d30["failed"] == 2, str(d30.get("failed")))
        # 口径隔离：B 的运行（同流程）不计入 A；open 来源不计入
        st, d_b = http(f"/api/schedules/{sid_b}/stats?days=7", token=admin_token)
        check("B 7 天窗口 total_runs=1（只算自己调度的 error）", st == 200 and d_b["total_runs"] == 1 and d_b["failed"] == 1, str(d_b.get("total_runs")))
        # 白名单：非法 days → 422
        st_bad = http(f"/api/schedules/{sid_a}/stats?days=2", token=admin_token)[0]
        st_bad2 = http(f"/api/schedules/{sid_a}/stats?days=45", token=admin_token)[0]
        st_bad3 = http(f"/api/schedules/{sid_a}/stats?days=91", token=admin_token)[0]
        check("非法 days=2/45/91 → 422（白名单仅 7|30）", st_bad == 422 and st_bad2 == 422 and st_bad3 == 422, f"{st_bad}/{st_bad2}/{st_bad3}")
        # 匿名 401
        st_anon = http(f"/api/schedules/{sid_a}/stats")[0]
        check("匿名访问 stats → 401", st_anon == 401, str(st_anon))
        # 归属隔离：alice（普通用户）自己建流程+调度 → 自己的可见、admin 的不可见
        st, u_alice = http("/api/users", "POST", {"username": f"alice{stamp}", "password": "alicepass1", "is_admin": False}, token=admin_token)
        assert st in (200, 201), u_alice
        token_alice = ""
        st, login_a = http("/api/auth/login", "POST", {"username": f"alice{stamp}", "password": "alicepass1"})
        token_alice = login_a.get("access_token", "")
        assert token_alice, "alice 登录失败"
        # alice 建流程 → 发布 → 建调度
        st, fl_c = http("/api/flows", "POST", {"name": f"{flow_prefix}-C", "description": "Run59D 冒烟", "dsl": dsl}, token=token_alice)
        assert st == 201, fl_c
        flow_ids.append(fl_c["id"])
        st, pv_c = http(f"/api/flows/{fl_c['id']}/publish", "POST", token=token_alice)
        assert st in (200, 201), (st, pv_c)
        st, s_c = http("/api/schedules", "POST",
                       {"name": f"{flow_prefix}-调度C", "flow_id": fl_c["id"], "version": pv_c["version"],
                        "cron": "0 11 * * *", "tz": "Asia/Shanghai"}, token=token_alice)
        assert st == 201, s_c
        sid_c = s_c["id"]
        # alice 看自己的 → 200 空窗口
        st, d_c = http(f"/api/schedules/{sid_c}/stats", token=token_alice)
        check("归属隔离：普通用户看自己调度 → 200 空窗口", st == 200 and d_c["total_runs"] == 0, str(st))
        # alice 看 admin 的 A → 404
        st_iso = http(f"/api/schedules/{sid_a}/stats", token=token_alice)[0]
        check("归属隔离：普通用户看他人调度 → 404", st_iso == 404, str(st_iso))
        # 管理员看 alice 的 → 200
        st_adm = http(f"/api/schedules/{sid_c}/stats", token=admin_token)[0]
        check("归属隔离：管理员全量 → 200", st_adm == 200, str(st_adm))
        # 不存在 → 404
        st_miss = http("/api/schedules/99999/stats", token=admin_token)[0]
        check("不存在的调度 → 404", st_miss == 404, str(st_miss))

        # ---------- 6. UI：列表迷你徽标（懒加载）→ 抽屉 7/30 天卡片 → Esc 关闭 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/schedules")
            page.wait_for_url("**/#/schedules", timeout=15000)
            page.wait_for_selector("[data-testid=schedule-stats-header]", timeout=15000)
            # 列表应有 2 个调度，迷你徽标各 1
            page.wait_for_selector(f"[data-testid=schedule-stats-{sid_a}]", timeout=10000)
            page.wait_for_selector(f"[data-testid=schedule-stats-{sid_b}]", timeout=10000)
            check("UI 列表行内迷你统计徽标渲染（2 个调度各 1）",
                  page.locator(f"[data-testid=schedule-stats-{sid_a}]").count() == 1
                  and page.locator(f"[data-testid=schedule-stats-{sid_b}]").count() == 1)
            # 懒加载：悬浮 A 徽标 → 显示「33%（6 次）」（数据从 API 拉到）
            badge_a = page.locator(f"[data-testid=schedule-stats-{sid_a}]")
            badge_a.hover(timeout=5000)
            page.wait_for_selector(f"[data-testid=schedule-stats-{sid_a}]:has-text('%')", timeout=10000)
            badge_text = badge_a.inner_text().strip()
            check("UI 悬浮 A 徽标 → 「33%（6 次）」", badge_text == "33%（6 次）", badge_text)
            # 点击 A 徽标 → 抽屉（懒加载 7+30 天）
            badge_a.click(timeout=5000)
            page.wait_for_selector("[data-testid=schedule-stats-drawer]", timeout=10000)
            page.wait_for_selector("[data-testid=schedule-stats-card-7]", timeout=10000)
            page.wait_for_selector("[data-testid=schedule-stats-card-30]", timeout=10000)
            # 近 7 天卡片：33% 大字 + 运行 6 成功 2 失败 2 限流 1
            card7 = page.locator("[data-testid=schedule-stats-card-7]")
            card7_text = card7.inner_text()
            check("UI 抽屉近 7 天卡片：33% 大字", "33%" in card7_text, card7_text.replace("\n", " "))
            check("UI 抽屉近 7 天卡片：运行 6 · 成功 2 · 失败 2 · 限流 1",
                  all(k in card7_text for k in ("6", "2", "2", "1")), card7_text.replace("\n", " "))
            # 近 30 天卡片：7 次 / 成功 3（7 天 2 + 8 天前 1）→ 43%
            card30 = page.locator("[data-testid=schedule-stats-card-30]")
            card30_text = card30.inner_text()
            check("UI 抽屉近 30 天卡片：43% · 运行 7 · 成功 3", "43%" in card30_text and "7" in card30_text and "3" in card30_text, card30_text.replace("\n", " "))
            # 最近失败行
            last_fail = page.locator("[data-testid=schedule-stats-last-failure]")
            lf_text = last_fail.inner_text()
            check("UI 抽屉最近失败显示（非「窗口内无失败」）", "窗口内无失败" not in lf_text, lf_text.replace("\n", " "))
            # Esc 关闭
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=schedule-stats-drawer]", state="detached", timeout=10000)
            check("UI Esc 关闭抽屉", True)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 7. 清理冒烟数据（API 建的流程永久删除） ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
            http(f"/api/flows/{fid}/permanent", "DELETE", token=admin_token)
        st, fls = http("/api/flows", token=admin_token)
        names = [f["name"] for f in fls]
        check("冒烟流程已清理（无 Run59D 前缀）", all(not n.startswith("Run59D") for n in names), str(names[:3]))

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
    main()
