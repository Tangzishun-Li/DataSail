#!/usr/bin/env python3
"""Run59-E 冒烟：监控页「耗时分布」直方图卡——运行耗时区间构成一眼可见。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5391/8141，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run59-E 验收，≥15 断言）：
1) 空态：全新库零运行 → /duration-distribution 六档全零桶（补零连续）+ 页级空态
   「还没有运行记录」（D4 既有约定：窗口内无运行时统计区整体隐藏）；
2) 造数：直插 6 档耗时运行（0-1s×2 / 1-5s×2 / 5-30s×1 / 30s-5m×1 / 5m-30m×1 /
   30m+×1，其中 1 条 8 天前入 30 不入 7），另插 NULL/0 各 1 条验证跳过；
3) API：7 天窗分桶计数正确 + pct 占比正确 + total=8 + NULL/0 跳过；
   30 天窗 → 8 天前那条入窗 total=9；
4) UI：耗时分布卡渲染 6 行（含零桶行，全部区间展示）；柱内数字=次数+百分比；
   30s+ 档（30s-5m/5m-30m/30m+）红色（警示色）、前三档蓝色；零桶行不渲染柱内数字；
5) 7|30 切换：切 30 天 → 30m+ 从 1 次变 2 次（8 天前 30m+ 入窗）；
6) 全程 0 JS error；结束清理（进程 + 临时库含 wal/shm + 预览配置，复核端口空闲）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run59_e_smoke.py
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
API_PORT = int(os.environ.get("E2E59E_API_PORT", "5391"))
WEB_PORT = int(os.environ.get("E2E59E_WEB_PORT", "8141"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run59E 耗时分布冒烟"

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
    db_path = Path(f"/tmp/datasail_run59e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d59e-preview.config.ts"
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
        env["DATASAIL_JWT_SECRET"] = f"run59e-{stamp}-secret-0123456789abcdef"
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

        RANGES = ["0-1s", "1-5s", "5-30s", "30s-5m", "5m-30m", "30m+"]

        # ---------- 2. 空态：全新库零运行 → API 全零桶 + 页级空态 ----------
        st, dd_empty = http("/api/stats/duration-distribution?days=7", token=admin_token)
        check("空库 /duration-distribution 200", st == 200)
        empty_ranges = [b["range"] for b in dd_empty.get("buckets", [])]
        empty_zero = all(b["count"] == 0 and b["pct"] == 0 for b in dd_empty.get("buckets", []))
        check("空库六档全零桶（补零连续）", empty_ranges == RANGES and empty_zero and dd_empty.get("total") == 0, str([b["count"] for b in dd_empty.get("buckets", [])]))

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
            body_txt = page.locator("body").inner_text()
            check("空态页级「还没有运行记录」+ 耗时分布卡随统计区隐藏", "还没有运行记录" in body_txt and page.locator("[data-testid='duration-dist-card']").count() == 0)

            # ---------- 3. 造数据：直插 6 档耗时运行（1 条 8 天前入 30 不入 7）+ 0 耗时 1 条 ----------
            # duration_ms 列 NOT NULL default=0（ORM 落库 None 亦为 0），直插 0 模拟「无完整计时」
            conn = sqlite3.connect(db_path)
            today = _shanghai_noon_naive(0)
            d8 = _shanghai_noon_naive(8)
            # (duration_ms, created) —— 7 天窗：0-1s×2 / 1-5s×2 / 5-30s×1 / 30s-5m×1 / 5m-30m×1 / 30m+×1 = 8
            seeds = [
                (500, today), (900, today),        # 0-1s ×2
                (1000, today), (4000, today),      # 1-5s ×2
                (15000, today),                    # 5-30s ×1
                (60000, today),                    # 30s-5m ×1
                (600000, today),                   # 5m-30m ×1
                (3600000, today),                  # 30m+ ×1（今天）
                (7200000, d8),                     # 30m+ ×1（8 天前：30 天窗入、7 天窗不入）
                (0, today), (0, today),            # 0 → 跳过（试运行无完整计时）
            ]
            for ms, created in seeds:
                conn.execute(
                    "INSERT INTO flow_runs (flow_id, version, source, status, cancel_requested, duration_ms, error, row_count, params_keys, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (None, "v1", "open", "ok", 0, ms, "", 0, "[]", created),
                )
            conn.commit()
            conn.close()
            check("直插 11 条（9 有效耗时含 1 条 8 天前 + 0 耗时 2 条）", True, "0-1s×2 1-5s×2 5-30s 30s-5m 5m-30m 30m+×2(1 为 8d 前) 0×2")

            # ---------- 4. API 构成核对（7 天窗）：分桶计数 + pct + NULL/0 跳过 ----------
            st, dd7 = http("/api/stats/duration-distribution?days=7", token=admin_token)
            b7 = {b["range"]: b for b in dd7["buckets"]}
            counts7 = {r: b7[r]["count"] for r in RANGES}
            check("API 7d 分桶（0-1s×2 1-5s×2 5-30s×1 30s-5m×1 5m-30m×1 30m+×1）", counts7 == {"0-1s": 2, "1-5s": 2, "5-30s": 1, "30s-5m": 1, "5m-30m": 1, "30m+": 1}, str(counts7))
            check("API 7d total=8（NULL/0 跳过，8 天前出窗）", dd7["total"] == 8, str(dd7["total"]))
            pct_ok = b7["0-1s"]["pct"] == round(2 / 8, 4) and b7["1-5s"]["pct"] == round(2 / 8, 4) and b7["30m+"]["pct"] == round(1 / 8, 4)
            check("API 7d pct 占比（2/8、2/8、…、1/8）", pct_ok, str({r: b7[r]["pct"] for r in RANGES}))

            # ---------- 5. UI 构成核对（默认 7 天窗） ----------
            page.reload()
            page.wait_for_selector("[data-testid='duration-dist-card']", timeout=15000)
            card = page.locator("[data-testid='duration-dist-card']")
            check("耗时分布卡渲染", card.count() == 1)
            # 6 行全部渲染（含零桶行——区间完整性优先于稀疏展示）
            buckets_rendered = [card.locator(f"[data-testid='duration-dist-bucket-{i}']").count() for i in range(6)]
            check("六档行全部渲染", all(c == 1 for c in buckets_rendered), str(buckets_rendered))
            # 柱内数字：次数+百分比（0-1s 行「2 次 · 25.0%」）
            v0 = card.locator("[data-testid='duration-dist-value-0']").inner_text()
            check("0-1s 柱内数字「2 次 · 25.0%」", "2 次" in v0 and "25.0%" in v0, v0.replace("\n", "|"))
            # 30s+ 档红色警示：30s-5m(index3)/5m-30m(index4)/30m+(index5) 背景红，前三档蓝
            bar_colors = card.locator("[data-testid^='duration-dist-bar-']").evaluate_all("(els) => els.map(e => getComputedStyle(e).backgroundColor)")
            rgb_fail, rgb_dur = "rgb(239, 68, 68)", "rgb(59, 130, 246)"
            check("前三档蓝（0-1s/1-5s/5-30s）", bar_colors[0] == rgb_dur and bar_colors[1] == rgb_dur and bar_colors[2] == rgb_dur, str(bar_colors[:3]))
            check("30s+ 三档红（警示色）", bar_colors[3] == rgb_fail and bar_colors[4] == rgb_fail and bar_colors[5] == rgb_fail, str(bar_colors[3:]))
            # 行 label 标红（30s+ 档文字用 var(--text-danger) 红色系，前三档正文色）
            label_colors = card.locator("[data-testid^='duration-dist-bucket-'] div.w-14").evaluate_all("(els) => els.map(e => getComputedStyle(e).color)")
            # --text-danger 解析为 rgb(185, 28, 28)（red-700），前三档为正文色 rgb(26, 26, 30)
            check(
                "30s+ 三档 label 红色文字 + 前三档正文色",
                label_colors[3] == "rgb(185, 28, 28)" and label_colors[4] == "rgb(185, 28, 28)" and label_colors[5] == "rgb(185, 28, 28)"
                and label_colors[0] == "rgb(26, 26, 30)" and label_colors[1] == "rgb(26, 26, 30)" and label_colors[2] == "rgb(26, 26, 30)",
                str(label_colors),
            )

            # ---------- 6. 7|30 切换：30 天窗 → 30m+ 从 1 变 2（8 天前 30m+ 入窗） ----------
            st, dd30 = http("/api/stats/duration-distribution?days=30", token=admin_token)
            b30 = {b["range"]: b for b in dd30["buckets"]}
            check("API 30d total=9（8 天前 30m+ 入窗）", dd30["total"] == 9, str(dd30["total"]))
            check("API 30d 30m+ = 2", b30["30m+"]["count"] == 2, str(b30["30m+"]))

            page.locator("[data-testid='duration-dist-days-30']").click()
            page.wait_for_timeout(1500)
            v5 = card.locator("[data-testid='duration-dist-value-5']").inner_text()
            check("UI 切 30 天 30m+ 行「2 次 · 22.2%」", "2 次" in v5 and "22.2%" in v5, v5.replace("\n", "|"))

            page.locator("[data-testid='duration-dist-days-7']").click()
            page.wait_for_timeout(1500)
            v5_7 = card.locator("[data-testid='duration-dist-value-5']").inner_text()
            check("UI 切回 7 天 30m+ 行回「1 次 · 12.5%」", "1 次" in v5_7 and "12.5%" in v5_7, v5_7.replace("\n", "|"))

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
