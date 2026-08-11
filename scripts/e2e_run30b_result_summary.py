#!/usr/bin/env python3
"""Run30-B E2E 冒烟：结果表格数值列汇总行（合计/均值/最小/最大/计数，随行内搜索过滤联动）。

自管模式（端口 5300/8050 自起自清，绝不动用户 :8000）：全新隔离库 + 全新后端 + vite preview
前端 + O4 首登改密适配。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run30b_result_summary.py

覆盖（验收逐条，断言 ≥25）：
1) 运行详情抽屉响应预览表（30 行，直写隔离库 output_preview 扩全量）：
   汇总行出现（tfoot [data-testid=result-summary]，吸底 sticky）；
2) 列自动判型：id/amount（number）→ 合计/均值/最小/最大/计数与 Python 手算一致；
   price（TEXT 字符串数字，含 ""/"N/A"/null 混排）→ 仅可解析数值纳入（count/sum 手算）；
   city/note 非数值列 → 仅计数（null/空串视为空）；
3) 随搜索过滤联动：搜「深圳」→ 匹配 7 行，amount/price/city 汇总按 7 行重算；
   无匹配 → 汇总行隐藏；清除 → 恢复 30 行数值；
4) 列显隐联动：隐藏 amount 列 → 对应汇总格消失；重置 → 恢复；
5) 全屏模式（FlowEditorPage debug-fullscreen 浮层复用 ResultTable）：
   试运行后开全屏 → 汇总行存在且数值与 30 行手算一致；Esc 关闭；
6) 全程 0 JS error；结束清理（进程/预览配置/隔离库/数据源库文件）。
"""
from __future__ import annotations

import json
import math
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
BASE = "http://127.0.0.1:8050"
API = "http://127.0.0.1:5300"
PORTS = (5300, 8050)

PREFIX = "Run30B结果汇总冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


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


# ---------------- 测试数据：30 行确定性数据（与前端 parseNumeric 同一判型口径） ----------------
NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def parse_num(v):
    """镜像前端 parseNumeric：number 纳入；字符串数字按可解析纳入；NaN/空串/非数字串跳过。"""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v if math.isfinite(v) else None
    if isinstance(v, str):
        s = v.strip()
        if s == "":
            return None
        if not NUM_RE.fullmatch(s):
            return None
        n = float(s)
        return n if math.isfinite(n) else None
    return None


def price_for(i: int):
    """price 列混排："" / "N/A" / None / 整数字符串 / 小数字符串。"""
    m = i % 5
    if m == 1:
        return ""  # 空串跳过
    if m == 2:
        return "N/A"  # 非数字串跳过
    if m == 3:
        return None  # null 跳过
    if m == 4:
        return str(i * 3)  # 整数字符串 "12"
    return f"{i * 1.5:.2f}"  # 小数字符串 "4.50"


ROWS: list[dict] = []
for i in range(1, 31):
    ROWS.append(
        {
            "id": i,
            "city": ["深圳", "上海", "北京", "广州"][i % 4],
            "amount": (i * 37) % 9000 + 1,
            "price": price_for(i),
            "note": f"备注{i}" if i % 10 != 0 else None,  # 每 10 行一个空值
        }
    )


def col_stats(subset: list[dict], key: str) -> dict:
    parsed = [parse_num(r[key]) for r in subset]
    parsed = [p for p in parsed if p is not None]
    non_empty = sum(1 for r in subset if r[key] not in (None, ""))
    if not parsed:
        return {"numeric": False, "count": non_empty}
    total = sum(parsed)
    return {
        "numeric": True,
        "count": len(parsed),
        "sum": total,
        "avg": total / len(parsed),
        "min": min(parsed),
        "max": max(parsed),
    }


ALL_STATS = {k: col_stats(ROWS, k) for k in ("id", "city", "amount", "price", "note")}
SZ_ROWS = [r for r in ROWS if r["city"] == "深圳"]
SZ_STATS = {k: col_stats(SZ_ROWS, k) for k in ("id", "city", "amount", "price", "note")}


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


def near(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-6 * max(1.0, abs(b))


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2 ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run30b_{stamp}.db")
    data_db = Path(f"/tmp/datasail_run30b_data_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d30b-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""
    flow_id = 0

    try:
        # ---------- 0b. 数据源库：30 行 ----------
        if data_db.exists():
            data_db.unlink()
        conn = sqlite3.connect(data_db)
        conn.execute("CREATE TABLE stats (id INTEGER, city TEXT, amount INTEGER, price TEXT, note TEXT)")
        for r in ROWS:
            conn.execute(
                "INSERT INTO stats VALUES (?, ?, ?, ?, ?)",
                (r["id"], r["city"], r["amount"], r["price"], r["note"]),
            )
        conn.commit()
        conn.close()

        # ---------- 0c. 自管服务：全新隔离库 + 全新后端 + vite preview ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run30b-{stamp}-secret-0123456789abcdef"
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
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login)
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # ---------- 2. API：数据源 + 流程 + 发布 + 试运行 ----------
        stamp2 = str(int(time.time()))
        flow_name = f"B汇总冒烟-{stamp2}"
        st, ds_row = api(
            "/api/datasources",
            "POST",
            {"name": "B汇总冒烟库", "db_type": "sqlite", "options": {"path": str(data_db)}},
            token,
        )
        assert st in (200, 201), ds_row
        ds_id = ds_row["id"]
        dsl = {
            "nodes": [
                {
                    "id": "n1",
                    "type": "sql_source",
                    "label": "查数据",
                    "config": {
                        "datasource_id": ds_id,
                        "sql": "SELECT id, city, amount, price, note FROM stats ORDER BY id",
                        "params": {},
                    },
                },
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, f = api("/api/flows", "POST", {"name": flow_name, "description": "Run30-B 汇总冒烟", "dsl": dsl}, token)
        assert st in (200, 201), f
        flow_id = f["id"]
        st, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        assert st in (200, 201)
        st, dr = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
        assert st == 200, dr
        run_id = dr.get("run_id") if isinstance(dr, dict) else None
        if not run_id:
            _, runs = api(f"/api/runs?flow_id={flow_id}&limit=1", token=token)
            run_id = runs["items"][0]["id"]
        check("API：流程创建+发布+试运行产生运行记录", bool(run_id), f"flow_id={flow_id} run_id={run_id}")

        # 快照扩全量：直写隔离库 output_preview → 30 行（后端默认只存前 10 行）
        conn = sqlite3.connect(db_path, timeout=10)
        try:
            conn.execute(
                "UPDATE flow_runs SET output_preview = ? WHERE id = ?",
                (json.dumps({"records": ROWS, "total": len(ROWS)}), run_id),
            )
            conn.commit()
        finally:
            conn.close()
        st, detail = api(f"/api/runs/{run_id}", token=token)
        recs = detail.get("output_preview", {}).get("records") if isinstance(detail, dict) else None
        check("API：快照注入后回读 = 30 行", st == 200 and len(recs or []) == 30, f"st={st} recs={len(recs or [])}")

        # ---------- 3. UI：运行详情抽屉汇总行 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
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
            page.wait_for_url("**/#/dashboard", timeout=30000)

            shots = ROOT / "docs" / "screenshots" / "run30-b-result-summary"
            shots.mkdir(parents=True, exist_ok=True)

            rt = lambda scope=None: (scope if scope is not None else page).locator("table.tbl").filter(
                has=page.locator("thead button[aria-label^='按']")
            )

            # ---- 抽屉：打开运行详情 ----
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("[data-testid='recent-runs']", timeout=30000)
            page.wait_for_timeout(1500)
            recent = page.locator("[data-testid='recent-runs']")
            rrows = recent.locator("tbody tr")
            idx = [i for i in range(rrows.count()) if flow_name in rrows.nth(i).inner_text()]
            check("最近运行列表找到本流程运行行", len(idx) >= 1, f"idx={idx}")
            rrows.nth(idx[0]).click()
            drawer = page.locator("[data-testid='run-detail-drawer']")
            drawer.wait_for(state="visible", timeout=8000)
            drawer.get_by_text("响应预览", exact=False).wait_for(state="visible", timeout=8000)
            page.wait_for_timeout(800)

            dtable = rt(drawer).first
            summary = drawer.locator("[data-testid='result-summary']")
            summary.wait_for(state="visible", timeout=8000)
            check("抽屉：数值汇总行（tfoot）出现", summary.count() == 1)
            sticky = summary.locator("td").first.evaluate(
                "() => { const el = document.querySelector('[data-testid=\\\"result-summary\\\"] td'); return el ? getComputedStyle(el).position : '' }"
            )
            check("抽屉：汇总行吸底固定（sticky）", sticky == "sticky", f"position={sticky}")

            def sum_cell(key: str):
                return drawer.locator(f"[data-testid='result-summary-{key}']")

            def cell_ok(key: str, exp: dict, subset_name: str) -> bool:
                cell = sum_cell(key)
                cell.wait_for(state="visible", timeout=5000)
                numeric = cell.get_attribute("data-numeric")
                count = int(cell.get_attribute("data-count") or "-1")
                if not exp["numeric"]:
                    ok = numeric == "0" and count == exp["count"] and cell.get_attribute("data-sum") is None
                    return ok
                vals = {
                    "data-sum": float(cell.get_attribute("data-sum")),
                    "data-avg": float(cell.get_attribute("data-avg")),
                    "data-min": float(cell.get_attribute("data-min")),
                    "data-max": float(cell.get_attribute("data-max")),
                }
                return (
                    numeric == "1"
                    and count == exp["count"]
                    and near(vals["data-sum"], exp["sum"])
                    and near(vals["data-avg"], exp["avg"])
                    and near(vals["data-min"], exp["min"])
                    and near(vals["data-max"], exp["max"])
                )

            # 全量 30 行手算对照
            for key in ("id", "city", "amount", "price", "note"):
                check(f"抽屉：{key} 列汇总与手算一致（30 行）", cell_ok(key, ALL_STATS[key], "all"))
            amt_text = sum_cell("amount").inner_text()
            check(
                "抽屉：汇总单元格文案含 合计/均值/最小/最大/计数",
                all(k in amt_text for k in ("合计", "均值", "最小", "最大", "计数")),
                amt_text.replace("\n", " "),
            )
            page.screenshot(path=str(shots / "drawer-summary.png"))

            # ---- 搜索过滤联动：深圳 7 行 ----
            search = drawer.locator("[data-testid='result-search']")
            stats = drawer.locator("[data-testid='result-stats']")
            search.fill("深圳")
            page.wait_for_timeout(500)
            check("抽屉：搜索深圳匹配 7 行", dtable.locator("tbody tr").count() == 7)
            check("抽屉：统计联动 共 30 行 · 匹配 7 行", stats.inner_text() == "共 30 行 · 匹配 7 行", stats.inner_text())
            for key in ("amount", "price", "city"):
                check(f"抽屉：过滤后 {key} 汇总按 7 行重算", cell_ok(key, SZ_STATS[key], "sz"))
            page.screenshot(path=str(shots / "drawer-filtered-summary.png"))

            # ---- 无匹配：汇总行隐藏 ----
            search.fill("zzz不存在")
            page.wait_for_timeout(500)
            check("抽屉：无匹配行时汇总行隐藏", drawer.locator("[data-testid='result-summary']").count() == 0)
            # ---- 清除：恢复 30 行 + 汇总恢复 ----
            drawer.locator("[data-testid='result-search-clear']").click()
            page.wait_for_timeout(500)
            check("抽屉：清除搜索后汇总行恢复", drawer.locator("[data-testid='result-summary']").count() == 1)
            check(
                "抽屉：清除后 amount 汇总恢复 30 行数值",
                cell_ok("amount", ALL_STATS["amount"], "all"),
            )

            # ---- 列显隐联动：隐藏 amount → 汇总格消失；重置 → 恢复 ----
            drawer.locator("table.tbl th", has_text="amount").first.click(button="right")
            page.locator("[data-testid='head-menu-hide']").wait_for(state="visible", timeout=5000)
            page.locator("[data-testid='head-menu-hide']").click()
            page.wait_for_timeout(500)
            check(
                "抽屉：隐藏 amount 列后对应汇总格消失",
                drawer.locator("[data-testid='result-summary-amount']").count() == 0
                and drawer.locator("[data-testid='result-summary']").count() == 1,
            )
            drawer.locator("[data-testid='result-col-toggle']").click()
            page.locator("[data-testid='result-col-reset']").wait_for(state="visible", timeout=5000)
            page.locator("[data-testid='result-col-reset']").click()
            page.wait_for_timeout(500)
            check(
                "抽屉：列设置重置后 amount 汇总格恢复",
                drawer.locator("[data-testid='result-summary-amount']").count() == 1,
            )
            # Esc 关面板（抽屉同键位也关）→ 关抽屉，进全屏段
            page.keyboard.press("Escape")
            drawer.wait_for(state="hidden", timeout=5000)
            page.wait_for_timeout(400)

            # ---- 全屏模式：试运行 → 全屏浮层复用 ResultTable，汇总行一致 ----
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_timeout(2500)
            page.get_by_text("试运行", exact=True).first.click()
            page.wait_for_selector('[data-testid="debug-fullscreen-open"]', timeout=20000)
            page.wait_for_timeout(600)
            page.locator('[data-testid="debug-fullscreen-open"]').click()
            page.wait_for_selector('[data-testid="debug-fullscreen"]', timeout=15000)
            fs = page.locator('[data-testid="debug-fullscreen"]')
            fs_summary = fs.locator("[data-testid='result-summary']")
            fs_summary.wait_for(state="visible", timeout=8000)
            check("全屏：汇总行出现（复用 ResultTable）", fs_summary.count() == 1)
            fs_rows = fs.locator("table.tbl tbody tr").count()
            check("全屏：30 行全量渲染", fs_rows == 30, f"rows={fs_rows}")
            fs_amt = fs.locator("[data-testid='result-summary-amount']")
            fs_sum = float(fs_amt.get_attribute("data-sum"))
            fs_cnt = int(fs_amt.get_attribute("data-count"))
            check(
                "全屏：amount 汇总与手算一致（sum/count）",
                near(fs_sum, ALL_STATS["amount"]["sum"]) and fs_cnt == ALL_STATS["amount"]["count"],
                f"sum={fs_sum} count={fs_cnt}",
            )
            page.screenshot(path=str(shots / "fullscreen-summary.png"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
            check("全屏：Esc 关闭", page.locator('[data-testid="debug-fullscreen"]').count() == 0)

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
        for p in (db_path, data_db):
            if p.exists():
                p.unlink()

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        print("失败项:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
