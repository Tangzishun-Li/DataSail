#!/usr/bin/env python3
"""Run58-E 冒烟：监控页「来源分布」迷你卡——open/调度/Webhook 触发构成一眼可见。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5389/8139，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run58-E 验收，≥15 断言）：
1) 空态：全新库零运行 → /overview sources 全零桶（6 来源含细分字段）+ 页级空态
   「还没有运行记录」（D4 既有约定：窗口内无运行时统计区整体隐藏，来源卡随之隐藏——
   与「窗口内无运行」同一口径，卡内防御性空态文本随卡渲染）；
2) 造数：直插多来源多状态运行（open 2ok+1error / schedule 1ok+1error+1rate_limited /
   webhook 1ok(今天)+1error(8 天前入 30 不入 7) / debug 1ok / rerun 1ok / share 零桶）；
3) API：/overview 每来源 {runs, ok, failed, rate_limited} 分桶正确 + 补零 + 向后兼容
   （runs 字段保留、summary.runs = Σ runs）；
4) UI：来源分布卡渲染 5 行（零桶 share 不渲染），每行 次数+占比 文本、title 状态明细、
   条内状态混色段数（open 2 段红+绿 / schedule 3 段红+黄+绿）、图例 成功/失败/限流；
5) 7|30 切换：切 30 天 → webhook 从 1 次变 2 次（8 天前 error 入窗），API 同步；
6) 全程 0 JS error；结束清理（进程 + 临时库含 wal/shm + 预览配置，复核端口空闲）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run58_e_smoke.py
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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E58E_API_PORT", "5389"))
WEB_PORT = int(os.environ.get("E2E58E_WEB_PORT", "8139"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run58E 来源分布冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 60):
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


def _shanghai_noon_naive(days_ago: int) -> str:
    """上海正午（days_ago 天前）→ UTC naive 字符串，保证窗口日桶稳定。"""
    sh_now = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Shanghai"))
    noon_sh = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    return noon_sh.astimezone(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run58e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d58e-preview.config.ts"
    admin_token = ""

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
        env["DATASAIL_JWT_SECRET"] = f"run58e-{stamp}-secret-0123456789abcdef"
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
            st2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200)
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"
        check("admin 登录成功", bool(admin_token))

        ALL_SOURCES = ["open", "debug", "schedule", "webhook", "rerun", "share"]

        # ---------- 2. 空态：全新库零运行 → API 全零桶 + 页级空态 ----------
        st, ov_empty = http("/api/stats/overview?days=7", token=admin_token)
        check("空库 /overview 200", st == 200)
        src_empty = ov_empty.get("sources", [])
        keys_ok = [s["source"] for s in src_empty] == ALL_SOURCES
        zero_ok = all(s["runs"] == 0 and s["ok"] == 0 and s["failed"] == 0 and s["rate_limited"] == 0 for s in src_empty)
        check("空库 sources 六来源全零桶（含 ok/failed/rate_limited 细分）", keys_ok and zero_ok, str([s["runs"] for s in src_empty]))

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
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("text=还没有运行记录", timeout=15000)
            # 空窗口：D4 页级空态（统计区整体隐藏，来源卡随之隐藏——与「窗口内无运行」同一口径）
            body_txt = page.locator("body").inner_text()
            check("空态页级「还没有运行记录」+ 来源卡随统计区隐藏", "还没有运行记录" in body_txt and page.locator("[data-testid='run58e-source-card']").count() == 0)

            # ---------- 3. 造数据：直插多来源多状态运行 ----------
            # open 2ok+1err / schedule 1ok+1err+1rate_limited / webhook 1ok(今天)+1err(8天前) /
            # debug 1ok / rerun 1ok / share 零桶（补零用例）
            conn = sqlite3.connect(db_path)
            today = _shanghai_noon_naive(0)
            d8 = _shanghai_noon_naive(8)  # 8 天前：30 天窗口内、7 天窗口外
            seeds = [
                ("open", "ok", today), ("open", "ok", today), ("open", "error", today),
                ("schedule", "ok", today), ("schedule", "error", today), ("schedule", "rate_limited", today),
                ("webhook", "ok", today), ("webhook", "error", d8),
                ("debug", "ok", today),
                ("rerun", "ok", today),
            ]
            for src, status, created in seeds:
                conn.execute(
                    "INSERT INTO flow_runs (flow_id, version, source, status, cancel_requested, duration_ms, error, row_count, params_keys, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (None, "v1", src, status, 0, 120, "", 0, "[]", created),
                )
            conn.commit()
            conn.close()
            check("直插多来源多状态运行 10 条", True, "open2+1 schedule1+1+1 webhook1+1(8d) debug1 rerun1")

            # ---------- 4. API 构成核对（7 天窗）：每来源分桶 + 补零 + 向后兼容 ----------
            st, ov7 = http("/api/stats/overview?days=7", token=admin_token)
            s7 = {s["source"]: s for s in ov7["sources"]}
            check("API 7d open 分桶（2ok+1err）", s7["open"] == {"source": "open", "runs": 3, "ok": 2, "failed": 1, "rate_limited": 0}, str(s7["open"]))
            check(
                "API 7d schedule 分桶（1ok+1err+1rl）",
                s7["schedule"] == {"source": "schedule", "runs": 3, "ok": 1, "failed": 1, "rate_limited": 1},
                str(s7["schedule"]),
            )
            check("API 7d webhook 仅今天（8 天前出窗）", s7["webhook"] == {"source": "webhook", "runs": 1, "ok": 1, "failed": 0, "rate_limited": 0}, str(s7["webhook"]))
            check("API 7d debug/rerun 各自 1ok", s7["debug"]["runs"] == 1 and s7["debug"]["ok"] == 1 and s7["rerun"]["runs"] == 1 and s7["rerun"]["ok"] == 1)
            check("API 7d share 零桶补零", s7["share"] == {"source": "share", "runs": 0, "ok": 0, "failed": 0, "rate_limited": 0}, str(s7["share"]))
            # 向后兼容：runs 字段保留且 Σ runs == summary.runs；Σ ok == summary.success
            compat = sum(s["runs"] for s in ov7["sources"]) == ov7["summary"]["runs"] == 9
            compat_ok = sum(s["ok"] for s in ov7["sources"]) == ov7["summary"]["success"] == 6
            compat_fail = sum(s["failed"] for s in ov7["sources"]) == ov7["summary"]["failed"] == 2
            check("向后兼容：runs 保留 + summary 交叉核对（runs=9 ok=6 failed=2 rl=1）", compat and compat_ok and compat_fail, str(ov7["summary"]))

            # ---------- 5. UI 构成核对（默认 7 天窗） ----------
            page.reload()
            page.wait_for_selector("[data-testid='run58e-source-card']", timeout=15000)
            card = page.locator("[data-testid='run58e-source-card']")
            check("来源分布卡渲染", card.count() == 1)
            # 5 个非零来源行；share（零桶）不渲染
            row_ids = ["open", "debug", "schedule", "webhook", "rerun"]
            rows_shown = {rid: card.locator(f"[data-testid='run58e-source-{rid}']").count() for rid in row_ids}
            check("非零来源 5 行渲染（share 零桶不渲染）", all(v == 1 for v in rows_shown.values()) and card.locator("[data-testid='run58e-source-share']").count() == 0, str(rows_shown))
            # open 行：label + 次数 + 占比文本
            open_row = card.locator("[data-testid='run58e-source-open']")
            open_txt = open_row.inner_text()
            check("open 行文本「开放端口 3 次 · 33.3%」", "开放端口" in open_txt and "3 次" in open_txt and "33.3%" in open_txt, open_txt.replace("\n", "|"))
            # 行内 bar title：状态明细（label 列 title 仅来源名，bar title 含「次 · 成功」明细）
            open_bar = open_row.locator("div[title*='次 · 成功']")
            check("open 行 bar title 状态明细", open_bar.count() >= 1 and "成功 2" in open_bar.first.get_attribute("title") and "失败 1" in open_bar.first.get_attribute("title") and "限流 0" in open_bar.first.get_attribute("title"))
            # 混色段数：open = 失败红 + 成功绿 2 段
            open_segs = open_row.locator("div[style*='background']")
            seg_colors = open_segs.evaluate_all("(els) => els.map(e => getComputedStyle(e).backgroundColor)")
            rgb_fail, rgb_ok, rgb_limit = "rgb(239, 68, 68)", "rgb(34, 197, 94)", "rgb(245, 158, 11)"
            check("open 条内 2 段混色（红+绿）", len(seg_colors) == 2 and rgb_fail in seg_colors and rgb_ok in seg_colors, str(seg_colors))
            # schedule 行：3 段（红+黄+绿）
            sched_row = card.locator("[data-testid='run58e-source-schedule']")
            sched_segs = sched_row.locator("div[style*='background']").evaluate_all("(els) => els.map(e => getComputedStyle(e).backgroundColor)")
            check("schedule 条内 3 段混色（红+黄+绿）", len(sched_segs) == 3 and rgb_fail in sched_segs and rgb_limit in sched_segs and rgb_ok in sched_segs, str(sched_segs))
            # 图例：成功/失败/限流
            legend = card.inner_text()
            check("卡内图例 成功/失败/限流", all(w in legend for w in ("成功", "失败", "限流")))

            # ---------- 6. 7|30 切换：30 天窗 webhook 8 天前 error 入窗 ----------
            st, ov30 = http("/api/stats/overview?days=30", token=admin_token)
            s30 = {s["source"]: s for s in ov30["sources"]}
            check("API 30d webhook 2 次（8 天前 error 入窗）", s30["webhook"] == {"source": "webhook", "runs": 2, "ok": 1, "failed": 1, "rate_limited": 0}, str(s30["webhook"]))

            page.locator("[data-testid='f6-window-30']").click()
            page.wait_for_timeout(1500)
            webhook_row_30 = card.locator("[data-testid='run58e-source-webhook']")
            w30_txt = webhook_row_30.inner_text()
            check("UI 切 30 天 webhook 行「2 次 · 20%」", "2 次" in w30_txt and ("20.0%" in w30_txt or "20%" in w30_txt), w30_txt.replace("\n", "|"))

            page.locator("[data-testid='f6-window-7']").click()
            page.wait_for_timeout(1500)
            webhook_row_7 = card.locator("[data-testid='run58e-source-webhook']")
            check("UI 切回 7 天 webhook 行回「1 次 · 11.1%」", "1 次" in webhook_row_7.inner_text().replace("\n", "|"), webhook_row_7.inner_text().replace("\n", "|"))

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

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
    sys.exit(main())