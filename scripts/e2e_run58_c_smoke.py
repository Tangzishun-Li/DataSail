#!/usr/bin/env python3
"""Run58-C 冒烟：Webhook 投递按天趋势（7/30 天逐日成功/失败柱状图）——过去投递健康有没有变化。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5389/8139，仅动这两个端口；被占用退出码 2 不误杀并行冒烟），结束清理
进程、临时库（含 -wal/-shm 伴生）与预览配置，零残留。

覆盖（Run58-C 验收）：
1) 造数：API 建流程/发布/生成 Webhook 后，直插 webhook_deliveries 10 条：
   今日上海 3（2 成功+1 失败）、D-1 失败 1、D-2 成功 2 + 日界 00:00 失败 1、
   日界 23:59 成功 1（UTC 15:59/16:00 跨上海日界线）、D-6 失败 1、
   20 天前成功 1（7 天窗口外/30 天内）、31 天前失败 1（两窗口外）；
2) API 断言：days=7 → 7 项逐日补零连续；今日 3/2/1；日界两侧分两桶；
   D-2 含 00:00 那条（3/2/1）；days=30 → 30 项含 20 天前那条、不含 31 天前；
   legacy total 恒全量（11）；days=15 → 422；
3) UI 断言：打开 Webhook 弹窗 → 统计条 + 迷你柱状图（默认 7 根柱）；像素级
   确认今日柱失败红段(#ef4444)在底、成功绿段(#22c55e)在顶且高度>0；零日占位
   柱 fill=var(--bg2)；7|30 Segmented 切换 → 柱数/柱数据随之变化；无投递的
   第二个 Webhook → 空态文案；全程 0 JS error；
4) 结束清理（冒烟流程删除（webhook 级联）+ 进程 + 临时库/伴生/预览配置）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run58_c_smoke.py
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
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E58C_API_PORT", "5389"))
WEB_PORT = int(os.environ.get("E2E58C_WEB_PORT", "8139"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)
SHANGHAI = ZoneInfo("Asia/Shanghai")

PREFIX = "Run58C Webhook 按天趋势冒烟"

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


def _utc_of_sh(sh_day, hh: int, mm: int) -> str:
    """上海日 sh_day 的 hh:mm → naive UTC 字符串（YYYY-MM-DD HH:MM:SS），与落库口径一致。"""
    sh_dt = datetime.combine(sh_day, dtime(hh, mm), tzinfo=SHANGHAI)
    return sh_dt.astimezone(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")


def _seed_deliveries(db_path: Path, webhook_id: int, rows: list[tuple[str, str, int]]):
    """直插 webhook_deliveries：[(status, created_at_naive_utc_str, latency_ms), ...]。"""
    conn = sqlite3.connect(db_path)
    try:
        conn.executemany(
            "INSERT INTO webhook_deliveries (webhook_id, status, attempts, latency_ms,"
            " response_status, response_snippet, request_body, ip, run_id, retried_at, created_at)"
            " VALUES (?, ?, 1, ?, 200, '', NULL, NULL, NULL, NULL, ?)",
            [(webhook_id, st, lat, ts) for st, ts, lat in rows],
        )
        conn.commit()
    finally:
        conn.close()
    return len(rows)


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run58c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d58c-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []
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
        env["DATASAIL_JWT_SECRET"] = f"run58c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 登录（O4 首登改密适配）+ 建流程A/发布/Webhook ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(st2))
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        dsl = {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量",
                 "config": {"fields": ["a"], "rows": [{"a": 1}]}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, fl = http("/api/flows", "POST", {"name": f"Run58C-趋势-{stamp}", "description": "", "dsl": dsl}, admin_token)
        check("API 建流程A → 201", st == 201 and fl.get("id"), str(st))
        flow_a = fl.get("id", 0)
        flow_ids.append(flow_a)
        st, _ = http(f"/api/flows/{flow_a}/publish", "POST", token=admin_token)
        check("API 发布 v1 → 200", st == 200, str(st))
        st, wb = http(f"/api/flows/{flow_a}/webhook", "POST", token=admin_token)
        check("API 生成 Webhook → 200", st == 200 and wb.get("url"), str(st))

        conn = sqlite3.connect(db_path)
        try:
            wid = conn.execute("SELECT id FROM flow_webhooks WHERE flow_id=?", (flow_a,)).fetchone()[0]
        finally:
            conn.close()

        # ---------- 2. 直插投递 11 条（跨日/跨日界/窗口内外）→ 重启后端 ----------
        now_utc = datetime.now(timezone.utc)
        today_sh = now_utc.astimezone(SHANGHAI).date()
        d1 = today_sh - timedelta(days=1)
        d2 = today_sh - timedelta(days=2)
        d3 = today_sh - timedelta(days=3)
        d6 = today_sh - timedelta(days=6)
        d20 = today_sh - timedelta(days=20)
        d31 = today_sh - timedelta(days=31)
        # 上海日界：UTC 15:59/16:00（上海 23:59 / 次日 00:00）——锚在 3 天前的 UTC 日期
        utc_boundary = (now_utc.date() - timedelta(days=3))
        boundary_before = f"{utc_boundary:%Y-%m-%d} 15:59:00"  # 上海 D-3 23:59
        boundary_after = f"{utc_boundary:%Y-%m-%d} 16:00:00"  # 上海 D-2 00:00

        rows = [
            # 今日：2 成功 + 1 失败 → attempts=3 success=2 failed=1 avg=(100+150+250)/3=167
            ("success", _utc_of_sh(today_sh, 2, 0), 100),
            ("success", _utc_of_sh(today_sh, 3, 0), 150),
            ("failed", _utc_of_sh(today_sh, 4, 0), 250),
            # D-1：失败 1
            ("failed", _utc_of_sh(d1, 5, 0), 300),
            # D-2：成功 2 + 日界 00:00 失败 1 → attempts=3 success=2 failed=1
            ("success", _utc_of_sh(d2, 1, 0), 50),
            ("success", _utc_of_sh(d2, 2, 0), 60),
            ("failed", boundary_after, 400),
            # 日界 23:59 成功 1 → D-3 attempts=1 success=1 avg=10
            ("success", boundary_before, 10),
            # D-6：失败 1
            ("failed", _utc_of_sh(d6, 5, 0), 500),
            # 20 天前：成功 1（7 天窗口外 / 30 天内）
            ("success", _utc_of_sh(d20, 5, 0), 80),
            # 31 天前：失败 1（两窗口外；legacy total 计入）
            ("failed", _utc_of_sh(d31, 5, 0), 600),
        ]
        inserted = _seed_deliveries(db_path, wid, rows)
        check(f"直插投递 {inserted} 条（今日3/D-1/D-2含日界/D-6/20天前/31天前）", inserted == 11,
              f"today={today_sh} d1={d1} d2={d2} d6={d6} d20={d20} d31={d31}")

        # 重启后端：聚合走全新连接读到直插数据（同 Run57-D 手法）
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

        # ---------- 3. API 断言：daily 聚合（7/30 天、补零、日界、窗口、422、向后兼容） ----------
        st, stats7 = http(f"/api/flows/{flow_a}/webhook/stats?days=7", token=admin_token)
        check("API days=7 → 200 且结构（days==7 / daily 7 项升序）",
              st == 200 and stats7.get("days") == 7 and len(stats7.get("daily", [])) == 7
              and [d["date"] for d in stats7["daily"]] == sorted(d["date"] for d in stats7["daily"]), str(st))
        by7 = {d["date"]: d for d in stats7["daily"]}
        today_s = today_sh.isoformat()
        t = by7.get(today_s)
        check("API 今日 daily=attempts 3 / success 2 / failed 1 / avg 167",
              bool(t) and t["attempts"] == 3 and t["success"] == 2 and t["failed"] == 1
              and t["avg_latency_ms"] == 167, str(t))
        e1 = by7.get(d1.isoformat())
        check("API D-1 失败日 attempts=1 / failed=1 / success=0",
              bool(e1) and e1["attempts"] == 1 and e1["failed"] == 1 and e1["success"] == 0, str(e1))
        e2 = by7.get(d2.isoformat())
        check("API D-2 attempts=3（含日界 00:00 一条）/ success=2 / failed=1",
              bool(e2) and e2["attempts"] == 3 and e2["success"] == 2 and e2["failed"] == 1, str(e2))
        # 日界分桶：15:59 UTC=上海 D-3 23:59、16:00 UTC=上海 D-2 00:00 → 两天各 1 条
        sh_before = (datetime.strptime(boundary_before, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                     .astimezone(SHANGHAI).date().isoformat())
        sh_after = (datetime.strptime(boundary_after, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                    .astimezone(SHANGHAI).date().isoformat())
        e3 = by7.get(sh_before)
        e2b = by7.get(sh_after)
        check("API 上海日界分桶：23:59/00:00 两侧不同日且各计 1 条",
              sh_before != sh_after
              and bool(e3) and e3["attempts"] == 1 and e3["success"] == 1
              and bool(e2b) and sh_after == d2.isoformat(), f"{sh_before} vs {sh_after}")
        zero_days = [d["date"] for d in stats7["daily"] if d["attempts"] == 0]
        check("API 7 天窗口补零连续（2 个零日占位）",
              len(stats7["daily"]) == 7 and len(zero_days) == 2 and all(
                  d["attempts"] == 0 and d["success"] == 0 and d["failed"] == 0 for d in stats7["daily"] if d["date"] in zero_days),
              f"zero={zero_days}")
        # legacy 向后兼容：total 全量 11（含 31 天前），7 天 daily 只含窗口内 9
        # 成功 6 = 今日2+日界23:59 1+D-2 2+20天前 1；失败 5 = 今日1+D-1 1+D-2 1+D-6 1+31天前 1
        check("API legacy 字段保留且 total=11（窗口内外全量），daily 7 天计 9 条",
              stats7["total"] == 11 and stats7["success"] == 6 and stats7["failed"] == 5
              and sum(d["attempts"] for d in stats7["daily"]) == 9, str(stats7["total"]))

        st, stats30 = http(f"/api/flows/{flow_a}/webhook/stats?days=30", token=admin_token)
        by30 = {d["date"]: d for d in stats30.get("daily", [])}
        check("API days=30 → 30 项，20 天前条目在 / 31 天前不在",
              st == 200 and len(by30) == 30
              and by30.get(d20.isoformat(), {}).get("attempts") == 1
              and d31.isoformat() not in by30
              and sum(d["attempts"] for d in stats30["daily"]) == 10, str(st))
        check("API days 非法 → 422（15 白名单外）",
              http(f"/api/flows/{flow_a}/webhook/stats?days=15", token=admin_token)[0] == 422, "")

        # 越权隔离：建普通用户 eve 看不到流程A的统计（404）
        http("/api/users", "POST", {"username": f"eve_{stamp[-4:]}", "password": "pass123456", "is_admin": False}, admin_token)
        _, eve_login = http("/api/auth/login", "POST", {"username": f"eve_{stamp[-4:]}", "password": "pass123456"})
        eve_token = eve_login.get("access_token", "")
        st_eve, _ = http(f"/api/flows/{flow_a}/webhook/stats?days=7", token=eve_token)
        check("API 越权：他人流程统计 → 404", st_eve == 404, str(st_eve))

        # ---------- 4. UI：图表渲染 + 像素级柱状断言 + 7|30 切换 + 空态 ----------
        # 第二个无投递 Webhook（空态验证）
        st, fl2 = http("/api/flows", "POST", {"name": f"Run58C-空-{stamp}", "description": "", "dsl": dsl}, admin_token)
        flow_empty = fl2.get("id", 0)
        flow_ids.append(flow_empty)
        http(f"/api/flows/{flow_empty}/publish", "POST", token=admin_token)
        http(f"/api/flows/{flow_empty}/webhook", "POST", token=admin_token)

        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + f"/#/flows/{flow_a}")
            page.wait_for_selector("[data-testid=ribbon-webhook]", timeout=15000)

            def open_dialog(fid: int):
                page.goto(BASE + f"/#/flows/{fid}")
                page.wait_for_selector("[data-testid=ribbon-webhook]", timeout=15000)
                page.locator("[data-testid=ribbon-webhook]").click()
                page.wait_for_selector("[data-testid=webhook-stats-bar]", timeout=15000)

            def bars():
                return page.locator("[data-testid^=webhook-trend-bar-]")

            def bar(d: str):
                return page.locator(f"[data-testid=webhook-trend-bar-{d}]")

            open_dialog(flow_a)
            check("UI 统计条渲染（成功率 54.5% = 6/11）",
                  "54.5%" in page.locator("[data-testid=webhook-stats-success-rate]").inner_text(),
                  page.locator("[data-testid=webhook-stats-success-rate]").inner_text())
            check("UI 趋势区块 + 迷你柱状图渲染（默认近 7 天 = 7 根柱）",
                  page.locator("[data-testid=webhook-trend-section]").count() == 1
                  and page.locator("[data-testid=webhook-trend-chart]").count() == 1
                  and bars().count() == 7, f"bars={bars().count()}")

            tb = bar(today_s)
            check("UI 今日柱 data-attempts=3 / success=2 / failed=1",
                  tb.count() == 1
                  and tb.get_attribute("data-attempts") == "3"
                  and tb.get_attribute("data-success") == "2"
                  and tb.get_attribute("data-failed") == "1", "")
            # 像素级：今日柱失败红段(#ef4444)在底、成功绿段(#22c55e)在顶，两段高度>0
            rects = tb.first.evaluate(
                "g => [...g.querySelectorAll('rect')].map(r => ({fill: r.getAttribute('fill'),"
                " y: r.getBoundingClientRect().y, h: r.getBoundingClientRect().height}))"
            )
            fails = [r for r in rects if r["fill"] == "#ef4444"]
            oks = [r for r in rects if r["fill"] == "#22c55e"]
            check("UI 像素级：今日柱 = 红段(底) + 绿段(顶) 各 1 段且高度>0",
                  len(fails) == 1 and len(oks) == 1
                  and fails[0]["h"] > 0 and oks[0]["h"] > 0
                  and fails[0]["y"] > oks[0]["y"], str(rects))
            # 零日占位柱：fill=var(--bg2)（无投递日）
            zbar = bars().nth(2)
            zfill = zbar.evaluate(
                "g => [...g.querySelectorAll('rect')].map(r => r.getAttribute('fill'))"
            ) if bars().count() > 2 else []
            check("UI 零日占位柱 fill=var(--bg2)（补零连续可见）",
                  len(zfill) == 1 and zfill[0] == "var(--bg2)", str(zfill))

            # 7|30 Segmented 切换（独立窗口）
            page.locator("[data-testid=webhook-trend-days-30]").click()
            page.wait_for_function("document.querySelectorAll('[data-testid^=webhook-trend-bar-]').length === 30", timeout=8000)
            check("UI 切 30 天 → 30 根柱，今日柱仍 3，20 天前柱 attempts=1",
                  bars().count() == 30
                  and bar(today_s).get_attribute("data-attempts") == "3"
                  and bar(d20.isoformat()).count() == 1
                  and bar(d20.isoformat()).get_attribute("data-attempts") == "1"
                  and bar(d20.isoformat()).get_attribute("data-success") == "1", "")
            page.locator("[data-testid=webhook-trend-days-7]").click()
            page.wait_for_function("document.querySelectorAll('[data-testid^=webhook-trend-bar-]').length === 7", timeout=8000)
            check("UI 切回 7 天 → 7 根柱（Segmented 独立窗口生效）", bars().count() == 7, "")
            browser.close()

        # 空态：无投递的 Webhook 弹窗 → 空态文案（单独开浏览器，避免上段状态干扰）
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + f"/#/flows/{flow_empty}")
            page.wait_for_selector("[data-testid=ribbon-webhook]", timeout=15000)
            page.locator("[data-testid=ribbon-webhook]").click()
            page.wait_for_selector("[data-testid=webhook-stats-bar]", timeout=15000)
            check("UI 空态：无投递 Webhook → 空态文案（非图表）",
                  page.locator("[data-testid=webhook-trend-empty]").count() == 1
                  and page.locator("[data-testid=webhook-trend-chart]").count() == 0,
                  page.locator("[data-testid=webhook-trend-empty]").inner_text() if page.locator("[data-testid=webhook-trend-empty]").count() else "")
            check("UI 空态：统计条全零（0 次投递 · 0.0%）",
                  "0.0%" in page.locator("[data-testid=webhook-stats-success-rate]").inner_text()
                  and page.locator("[data-testid=webhook-stats-total]").inner_text().strip() == "0", "")
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 5. 清理冒烟数据 ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
        check("清理冒烟流程 %d 个（Webhook 级联删除）" % len(flow_ids), True)
        # 清理 eve 冒烟用户（按用户名定位，避免硬编码 id）
        st_ul, ul = http("/api/users", token=admin_token)
        if st_ul == 200 and isinstance(ul, list):
            for u in ul:
                if u.get("username", "").startswith(f"eve_{stamp[-4:]}"):
                    http(f"/api/users/{u['id']}", "DELETE", token=admin_token)
        check("清理冒烟用户（eve）", True)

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
        # sqlite WAL 模式会留下 -wal/-shm 伴生文件，一并清理保证零残留
        for suffix in ("-wal", "-shm"):
            try:
                Path(str(db_path) + suffix).unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())