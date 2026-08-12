#!/usr/bin/env python3
"""Run51-E E2E 冒烟：结果表大结果分页浏览（RENDER_LIMIT=2000 + 分页条翻页查看全部行）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5385/8135，仅动这两个端口，可用 E2E51E_API_PORT / E2E51E_WEB_PORT 覆盖），
结束清理进程、预览配置与隔离库（含 wal/shm）。

验收覆盖（对照任务卡）：
1) 造数：sql_source mock_rows=2500（Run24-A mock 能力，不建数据源）→ output 流程，
   debug-run 返回 2500 行（API 回读确认）；直写隔离库把该运行 output_preview 扩成 2500 行
   （模拟大结果集快照，API 回读校验，行数据 = debug-run 真实返回记录 → 断言可精确预期）；
2) 运行详情抽屉（ResultTable 消费者之一）：capped → 分页条出现
   （「第 1 / 2 页（共 2500 行，仅渲染前 2000 行）可在搜索/导出中查看完整数据」+ 上一页/下一页
   + 页大小下拉 2000/5000/10000）；第 1 页渲染 2000 行、首行 = 全量第 1 条；第 1 页时「上一页」
   禁用；点「下一页」→ 「第 2 / 2 页」+ 渲染 500 行 + 首行 = 全量第 2001 条（2001+ 行数据
   页面上可见——本卡核心验收），末页「下一页」禁用；返回第 1 页验证「上一页」可用；
3) 搜索/排序变化回第 1 页：第 2 页时搜「city」（2500 全命中）→ 分页条回到「第 1 / 2 页」；
   再搜「city_1」（<2000 命中）→ 分页条消失、仅渲染命中行（全量匹配语义不变）；清除搜索 →
   恢复 2000 行 + 「第 1 / 2 页」；第 2 页时点表头排序 → 回到第 1 页；
4) 页大小下拉：切 5000 → 单页容纳全部 2500 行（「第 1 / 1 页（共 2500 行，仅渲染前 5000 行）」）
   → 恢复 2000；
5) 试运行全屏（ResultFullscreen 复用 ResultTable）：mock 2500 行 debug-run → 全屏 →
   「加载更多」×10（200→2200 行）→ 分页条「第 1 / 2 页（共 2200 行，仅渲染前 2000 行）」→
   下一页首行 = 全量第 2001 条（全屏内同样可翻页看 2001+ 行）→ 搜索命中 < 上限分页条消失；
6) 全程 0 JS error；结束清理（进程/预览配置/隔离库含 wal/shm/流程），复核端口空闲。

用法:
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run51_e_smoke.py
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
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E51E_API_PORT", "5385"))
WEB_PORT = int(os.environ.get("E2E51E_WEB_PORT", "8135"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run51E分页冒烟"
MOCK_ROWS = 2500
RENDER_LIMIT = 2000

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    path = urllib.parse.quote(path, safe="/:?&=%")
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=120) as r:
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


def js_str(v) -> str:
    """镜像前端 cellSearchText：null→''、数值整数化（JS String(99.0)='99'）、对象 JSON、其余 String()。"""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, dict):
        return json.dumps(v)
    return str(v)


def expect_count(records: list[dict], term: str) -> int:
    """前端过滤语义：任意可见列值子串匹配（大小写不敏感）。"""
    t = term.lower()
    return sum(1 for r in records if any(t in js_str(r[k]).lower() for k in ("id", "city", "amount", "note")))


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run51e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d51e-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""
    flow_id = 0
    run_id = 0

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
            f"      '/share': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run51e-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = f"http://127.0.0.1:{API_PORT}"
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

        # ---------- 1. O4 首登改密适配 + 造数：mock 2500 行流程 ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # 清理旧残留（重跑安全）
        _, flows = api("/api/flows", token=token)
        for f in flows:
            if f["name"].startswith(PREFIX + "-"):
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
        _, flows = api("/api/flows?archived=true", token=token)
        for f in flows:
            if f["name"].startswith(PREFIX + "-"):
                api(f"/api/flows/{f['id']}", "DELETE", token=token)

        flow_name = f"{PREFIX}-{stamp}"
        dsl = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "数据查询", "config": {
                    "datasource_id": None,
                    "sql": "SELECT id, city, amount, note FROM big_result",
                    "mock_rows": MOCK_ROWS,
                    "mock_columns": [
                        {"name": "id", "type": "number"},
                        {"name": "city", "type": "string"},
                        {"name": "amount", "type": "number"},
                        {"name": "note", "type": "string"},
                    ],
                }},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
        assert st == 201, (st, f)
        flow_id = f["id"]
        check("API：建流程（mock 2500 行 → 输出）", st == 201, f"flow_id={flow_id}")

        # debug-run：真实返回 2500 行（行数据即后续断言的事实基准）
        st, dr = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
        recs = (dr.get("output") or {}).get("records") if isinstance(dr, dict) else None
        check("API：debug-run 返回 2500 行", st == 200 and len(recs or []) == MOCK_ROWS, f"st={st} rows={len(recs or [])}")
        assert recs is not None and len(recs) == MOCK_ROWS, "debug-run 未返回 2500 行，冒烟无法继续"
        recs = list(recs)
        run_id = dr.get("run_id") if isinstance(dr, dict) else None
        if not run_id:
            _, runs = api(f"/api/runs?flow_id={flow_id}&limit=1", token=token)
            run_id = runs["items"][0]["id"]
        check("API：运行记录生成", bool(run_id), f"run_id={run_id}")

        c_city = expect_count(recs, "city")  # 2500（city_0..city_2499 全含 "city"）
        c_city1 = expect_count(recs, "city_1")  # city_1 + city_10..city_19 → 11 行
        check("预期值自检：city 全命中 2500 / city_1 部分命中", c_city == MOCK_ROWS and 0 < c_city1 < RENDER_LIMIT,
              f"city={c_city} city_1={c_city1}")

        # 直写隔离库：output_preview 扩成 2500 行（模拟大结果集快照，后端只存前 10 行）
        try:
            conn = sqlite3.connect(str(db_path), timeout=10)
            try:
                conn.execute(
                    "UPDATE flow_runs SET output_preview = ? WHERE id = ?",
                    (json.dumps({"records": recs, "total": len(recs)}), run_id),
                )
                conn.commit()
            finally:
                conn.close()
            check("直写隔离库：output_preview 扩成 2500 行", True)
        except sqlite3.Error as e:
            check("直写隔离库：output_preview", False, str(e))
        st, detail = api(f"/api/runs/{run_id}", token=token)
        recs2 = detail.get("output_preview", {}).get("records") if isinstance(detail, dict) else None
        check("API 回读快照 = 2500 行", st == 200 and len(recs2 or []) == MOCK_ROWS, f"st={st} recs={len(recs2 or [])}")

        # ---------- 2. UI：运行详情抽屉分页条 + 翻页可见 2001+ 行 ----------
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
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)

            # ResultTable 定位：筛选带排序按钮的 table（排除 FlowEditorPage 朴素 <table className="tbl">）
            rt = lambda scope=None: (scope if scope is not None else page).locator("table.tbl").filter(
                has=page.locator("thead button[aria-label^='按']")
            )

            # ---- 运行详情抽屉：2500 行大结果集 → 分页条 + 翻页 ----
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
            toolbar = drawer.locator("[data-testid='result-toolbar']")
            stats = drawer.locator("[data-testid='result-stats']")
            bar = drawer.locator("[data-testid='result-render-limit']")
            info = drawer.locator("[data-testid='result-page-info']")
            prev_btn = drawer.locator("[data-testid='result-page-prev']")
            next_btn = drawer.locator("[data-testid='result-page-next']")
            size_sel = drawer.locator("[data-testid='result-page-size']")
            check("抽屉：工具条出现（搜索框 + 统计）", toolbar.count() == 1 and drawer.locator("[data-testid='result-search']").count() == 1)
            n_rows = dtable.locator("tbody tr").count()
            check("抽屉：2500 行仅渲染前 2000 行", n_rows == RENDER_LIMIT, f"rows={n_rows}")
            check("抽屉：首行 = 全量第 1 条记录（保留头部）",
                  dtable.locator("tbody tr").first.locator("td").first.inner_text().strip() == format(recs[0]["id"], ","),
                  f"first={dtable.locator('tbody tr').first.locator('td').first.inner_text().strip()}")
            info_text = info.inner_text() if info.count() else ""
            check("抽屉：分页条出现（第 1 / 2 页（共 2500 行，仅渲染前 2000 行））",
                  bar.count() == 1 and bar.is_visible()
                  and f"第 1 / 2 页（共 {MOCK_ROWS} 行，仅渲染前 {RENDER_LIMIT} 行）" in info_text
                  and "可在搜索/导出中查看完整数据" in info_text, info_text)
            check("抽屉：第 1 页「上一页」禁用、「下一页」可用",
                  prev_btn.is_disabled() and not next_btn.is_disabled(), "")
            opts = size_sel.locator("option").all_inner_texts()
            check("抽屉：页大小下拉 2000/5000/10000（默认 2000）",
                  opts == ["2000 行/页", "5000 行/页", "10000 行/页"] and size_sel.input_value() == str(RENDER_LIMIT),
                  f"opts={opts}")

            # ---- 下一页：第 2 页可见第 2001+ 行（核心验收） ----
            next_btn.click()
            page.wait_for_timeout(400)
            info_text2 = info.inner_text() if info.count() else ""
            n_rows2 = dtable.locator("tbody tr").count()
            first2 = dtable.locator("tbody tr").first.locator("td").first.inner_text().strip()
            check("下一页 → 第 2 / 2 页", "第 2 / 2 页" in info_text2, info_text2)
            check("第 2 页仅渲染剩余 500 行", n_rows2 == MOCK_ROWS - RENDER_LIMIT, f"rows={n_rows2}")
            check("第 2 页首行 = 全量第 2001 条（2001+ 行数据页面上可见）",
                  first2 == format(recs[RENDER_LIMIT]["id"], ","), f"first={first2}")
            check("末页「下一页」禁用、上一页可用", next_btn.is_disabled() and not prev_btn.is_disabled(), "")

            # ---- 回第 1 页（上一页） ----
            prev_btn.click()
            page.wait_for_timeout(400)
            info_text3 = info.inner_text() if info.count() else ""
            check("上一页 → 回到第 1 页（渲染 2000 行）",
                  "第 1 / 2 页" in info_text3 and dtable.locator("tbody tr").count() == RENDER_LIMIT, info_text3)

            # ---- 搜索变化回第 1 页（仍在第 2 页时搜索 → 回到第 1 页） ----
            next_btn.click()
            page.wait_for_timeout(300)
            search = drawer.locator("[data-testid='result-search']")
            search.fill("city")
            page.wait_for_timeout(500)
            info_text4 = info.inner_text() if info.count() else ""
            check("第 2 页时搜索「city」→ 回第 1 页（2500 全命中仍超限）",
                  "第 1 / 2 页" in info_text4 and dtable.locator("tbody tr").count() == RENDER_LIMIT, info_text4)

            # ---- 搜索命中 < 上限 → 分页条消失 + 全量匹配语义不变 ----
            search.fill("city_1")
            page.wait_for_timeout(500)
            n_m = dtable.locator("tbody tr").count()
            check(f"搜索「city_1」命中 {c_city1} 行（全量匹配）→ 分页条消失",
                  n_m == c_city1 and (bar.count() == 0 or not bar.is_visible()), f"rows={n_m} expect={c_city1}")
            check("搜索命中统计联动", stats.inner_text() == f"共 {MOCK_ROWS} 行 · 匹配 {c_city1} 行", stats.inner_text())

            # ---- 清除搜索 → 恢复 2000 行 + 第 1 / 2 页 ----
            drawer.locator("[data-testid='result-search-clear']").click()
            page.wait_for_timeout(500)
            info_text5 = info.inner_text() if info.count() else ""
            check("清除搜索 → 恢复 2000 行渲染 + 分页条第 1 / 2 页",
                  dtable.locator("tbody tr").count() == RENDER_LIMIT and "第 1 / 2 页" in info_text5, info_text5)

            # ---- 排序变化回第 1 页（第 2 页时点表头排序） ----
            next_btn.click()
            page.wait_for_timeout(300)
            check("翻到第 2 页（排序前置）", "第 2 / 2 页" in info.inner_text(), info.inner_text())
            dtable.locator("thead button[aria-label^='按']").first.click()
            page.wait_for_timeout(500)
            info_text6 = info.inner_text() if info.count() else ""
            check("第 2 页时排序 → 回第 1 页", "第 1 / 2 页" in info_text6, info_text6)

            # ---- 页大小下拉：5000 → 单页容纳全部 2500 行 ----
            size_sel.select_option(str(5000))
            page.wait_for_timeout(400)
            info_text7 = info.inner_text() if info.count() else ""
            check("页大小 5000 → 第 1 / 1 页（共 2500 行，仅渲染前 5000 行）单页渲染全部",
                  "第 1 / 1 页" in info_text7 and f"仅渲染前 5000 行" in info_text7
                  and dtable.locator("tbody tr").count() == MOCK_ROWS, info_text7)
            size_sel.select_option(str(RENDER_LIMIT))
            page.wait_for_timeout(400)
            check("页大小恢复 2000 → 回到第 1 / 2 页",
                  "第 1 / 2 页" in info.inner_text() and dtable.locator("tbody tr").count() == RENDER_LIMIT, info.inner_text())

            # ---- 试运行全屏：ResultFullscreen 复用 ResultTable，分段加载超过上限后分页 ----
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.evaluate(
                "(t) => { localStorage.setItem('datasail_token', t);"
                " localStorage.setItem('ds_canvas_hint_seen', '1'); }",
                token,
            )
            page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
            page.wait_for_timeout(800)
            page.get_by_text("试运行", exact=True).first.click()
            page.wait_for_selector('[data-testid="debug-panel"]', timeout=60000)
            page.wait_for_selector('[data-testid="debug-fullscreen-open"]', timeout=30000)
            page.locator('[data-testid="debug-fullscreen-open"]').click()
            fs = page.locator('[data-testid="debug-fullscreen"]')
            fs.wait_for(state="visible", timeout=10000)
            fs_table = rt(fs).first
            fs_table.wait_for(state="visible", timeout=10000)
            page.wait_for_timeout(800)
            check("全屏：初始分段 200 行渲染", fs_table.locator("tbody tr").count() == 200,
                  f"rows={fs_table.locator('tbody tr').count()}")
            # 「加载更多」×10：200 → 2200 行 → ResultTable 分页条生效
            for _ in range(10):
                lm = fs.locator('[data-testid="debug-fullscreen-loadmore"]')
                if lm.count() == 0 or not lm.is_visible():
                    break
                lm.click()
                page.wait_for_timeout(250)
            page.wait_for_timeout(600)
            fs_bar = fs.locator("[data-testid='result-render-limit']")
            fs_info = fs.locator("[data-testid='result-page-info']")
            fs_info_text = fs_info.inner_text() if fs_info.count() else ""
            check("全屏：分段加载至 2200 行后仅渲染 2000 行", fs_table.locator("tbody tr").count() == RENDER_LIMIT,
                  f"rows={fs_table.locator('tbody tr').count()}")
            check("全屏：分页条出现（第 1 / 2 页（共 2200 行，仅渲染前 2000 行））",
                  fs_bar.count() == 1 and fs_bar.is_visible()
                  and f"第 1 / 2 页（共 2200 行，仅渲染前 {RENDER_LIMIT} 行）" in fs_info_text, fs_info_text)
            fs_next = fs.locator("[data-testid='result-page-next']")
            fs_next.click()
            page.wait_for_timeout(400)
            fs_first2 = fs_table.locator("tbody tr").first.locator("td").first.inner_text().strip()
            check("全屏：下一页首行 = 全量第 2001 条（全屏内同样可翻页看 2001+ 行）",
                  fs_first2 == format(recs[RENDER_LIMIT]["id"], ",") and fs_table.locator("tbody tr").count() == 200,
                  f"first={fs_first2}")
            fs_search = fs.locator("[data-testid='result-search']")
            fs_search.fill("city_1")
            page.wait_for_timeout(500)
            check(f"全屏：搜索「city_1」命中 {c_city1} 行 → 分页条消失",
                  fs_table.locator("tbody tr").count() == c_city1
                  and (fs_bar.count() == 0 or not fs_bar.is_visible()),
                  f"rows={fs_table.locator('tbody tr').count()}")
            browser.close()
        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 3. 清理冒烟数据（流程） ----------
        if flow_id:
            api(f"/api/flows/{flow_id}", "DELETE", token=token)
            api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
        st, runs = api("/api/flows", token=token)
        leftover = [f["name"] for f in runs if str(f["id"]) == str(flow_id)]
        check("冒烟流程已清理", not leftover, f"leftover={leftover}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f_ in failed:
                print(f"  FAIL: {f_}")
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
