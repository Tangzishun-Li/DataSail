#!/usr/bin/env python3
"""Run57-E 冒烟：运行历史「失败原因」列——扫一眼知道为什么挂，不用逐个点开。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5387/8137，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run57-E 验收）：
1) 造数：失败运行带多行 error（首行>40 字符）、失败运行空 error、成功运行；
2) 列表接口每行已含 error 字段（后端 Run28-E 起可搜不可见的缺口）；
3) UI 运行历史表新增「失败原因」列：失败行显示 error 首行 + 视觉截断 + title 悬浮全文；
4) 空 error 失败行与非失败行（ok）显示灰「—」；
5) 点击失败原因单元格 → 打开运行详情并定位错误块（错误文本可见）；
6) CSV 导出：表头含「失败原因」+ 单元格含 error 全文（引号/换行转义）；
7) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm，并复核 5387/8137 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run57_e_smoke.py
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
API_PORT = int(os.environ.get("E2E57E_API_PORT", "5387"))
WEB_PORT = int(os.environ.get("E2E57E_WEB_PORT", "8137"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run57E 失败原因列冒烟"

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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run57e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d57e-preview.config.ts"
    admin_token = ""
    flow_id = 0
    flow_prefix = f"Run57E冒烟-{stamp}"

    # 造数用错误文本：首行 >40 字符（触发截断）+ 第二行（title 全文可见）
    ERR_LONG_FIRST = "SQL 执行失败: 表 ds_orders 不存在 (no such table) 请检查数据源或建表语句"
    ERR_SECOND = "detail: Traceback ... sqlite3.OperationalError: no such table: ds_orders"
    ERR_FULL = ERR_LONG_FIRST + "\n" + ERR_SECOND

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
        env["DATASAIL_JWT_SECRET"] = f"run57e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 2. 造数据：发布流程 → Webhook 触发成功运行；直插失败运行（多行 error / 空 error） ----------
        rows = [{"id": i, "name": f"用户{i}", "city": "杭州" if i % 2 else "上海"} for i in range(1, 6)]
        dsl = {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["id", "name", "city"], "rows": rows}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, fl = http("/api/flows", "POST", {"name": flow_prefix, "description": "Run57E 冒烟", "dsl": dsl}, token=admin_token)
        assert st == 201, fl
        flow_id = fl["id"]
        st, _ = http(f"/api/flows/{flow_id}/publish", "POST", {}, token=admin_token)
        check("流程创建并发布", st == 200, f"flow_id={flow_id}")
        st, w = http(f"/api/flows/{flow_id}/webhook", "POST", {}, token=admin_token)
        assert st == 200, w
        st, _ = http(w["url"], "POST", {"page": 1})
        check("Webhook 触发成功运行", st == 200, f"status={st}")
        time.sleep(1.5)

        # 直插两条失败运行（模拟历史失败记录；flow_id 复用已发布流程便于流程名展示）
        # 注意：cancel_requested 等列仅 Python 侧有默认值，直插须显式给全 NOT NULL 列
        conn = sqlite3.connect(db_path)
        now = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
        conn.execute(
            "INSERT INTO flow_runs (flow_id, version, source, status, cancel_requested, duration_ms, error, row_count, params_keys, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (flow_id, "v1", "schedule", "error", 0, 3200, ERR_FULL, 0, "[]", now),
        )
        err_run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO flow_runs (flow_id, version, source, status, cancel_requested, duration_ms, error, row_count, params_keys, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (flow_id, "v1", "schedule", "error", 0, 1500, "", 0, "[]", now),
        )
        empty_run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
        conn.close()
        check("直插失败运行（多行 error / 空 error）", err_run_id > 0 and empty_run_id > 0, f"err={err_run_id} empty={empty_run_id}")

        # 列表接口：每行已含 error 字段（Run28-E 起后端即返回）
        st, runs = http(f"/api/runs?limit=50", token=admin_token)
        items = runs.get("items", [])
        err_row = next((r for r in items if r["id"] == err_run_id), None)
        empty_row = next((r for r in items if r["id"] == empty_run_id), None)
        check("列表接口 error 字段存在（多行 error 原文）", bool(err_row) and err_row["error"] == ERR_FULL)
        check("列表接口 error 字段存在（空 error）", bool(empty_row) and empty_row["error"] == "")

        # ---------- 3. UI：失败原因列渲染/截断/title/灰— ----------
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
            page.wait_for_selector("table.tbl tbody tr", timeout=15000)
            # 表头含「失败原因」
            head_cells = page.locator("table.tbl thead th").all_inner_texts()
            check("表头含「失败原因」列", any("失败原因" in t for t in head_cells), str(head_cells))

            err_cell = page.locator(f'[data-testid="run57e-error-{err_run_id}"]')
            check("失败行原因单元格渲染", err_cell.count() == 1)
            check("单元格仅显示 error 首行（按换行截取）", err_cell.inner_text().strip() == ERR_LONG_FIRST, err_cell.inner_text()[:60])
            check("单元格 title 悬浮全文（含第二行）", err_cell.get_attribute("title") == ERR_FULL)
            # 视觉截断：文本被 CSS truncate（scrollWidth > clientWidth）
            truncated = err_cell.evaluate("(el) => el.scrollWidth > el.clientWidth")
            check("长首行视觉截断生效（truncate + 省略号）", truncated)

            # 空 error 失败行 / 成功行 → 灰「—」（行单元格序：1复选框 2时间 3流程 4来源 5版本 6状态 7失败原因 8耗时）
            err_empty_cell = page.locator(f'tr:has([data-testid="run-check-{empty_run_id}"]) td:nth-child(7)')
            check("空 error 失败行显示灰「—」", err_empty_cell.inner_text().strip() == "—")
            # 成功行：找状态为「成功」的行中的失败原因单元格
            ok_rows = page.locator("table.tbl tbody tr:has(.badge-green)")
            check("成功行存在（对照样本）", ok_rows.count() >= 1)
            ok_err_cell = ok_rows.first.locator("td:nth-child(7)")
            check("非失败行失败原因显示灰「—」", ok_err_cell.inner_text().strip() == "—")

            # 点击失败原因单元格 → 打开运行详情（等详情加载完成，错误块可见，定位错误）
            err_cell.click()
            page.wait_for_selector('[role="dialog"]', timeout=10000)
            page.wait_for_selector('[role="dialog"]:has-text("错误：")', timeout=10000)
            dlg_text = page.locator('[role="dialog"]').inner_text()
            check("点击原因单元格打开运行详情", "运行详情" in dlg_text)
            # 详情错误块为既有 div 文案（HTML 折叠换行为空格），断言两行内容均在即可证全文可见可复制
            check(
                "详情内错误块展示全文（可复制）",
                ERR_LONG_FIRST in dlg_text and ERR_SECOND in dlg_text,
                f"len={len(dlg_text)}",
            )
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

            # ---------- 4. CSV 导出含 error 列 ----------
            with page.expect_download(timeout=20000) as dl_info:
                page.locator("button:has-text('导出 CSV')").first.click()
            dl = dl_info.value
            csv_path = dl.path()
            csv_text = Path(csv_path).read_text(encoding="utf-8-sig", errors="replace")
            header_line = csv_text.split("\r\n")[0]
            check("CSV 表头含「失败原因」", "失败原因" in header_line, header_line)
            check("CSV 单元格含 error 全文（含第二行）", ERR_FULL in csv_text, f"len={len(csv_text)}")

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 5. 清理冒烟数据（UI/API 建的流程永久删除 + 直插运行随库删除） ----------
        http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
        http(f"/api/flows/{flow_id}/permanent", "DELETE", token=admin_token)
        st, fls = http("/api/flows", token=admin_token)
        names = [f["name"] for f in fls]
        check("冒烟流程已清理（无 Run57E 前缀）", all(not n.startswith("Run57E") for n in names), str(names[:3]))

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
