#!/usr/bin/env python3
"""Run55-E E2E 冒烟：结果表「导出当前视图」CSV（所见即所导）——筛选/排序/列显隐/截断提示全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5385/8135，仅动这两个端口，可用 E2E55E_API_PORT / E2E55E_WEB_PORT 覆盖），
结束清理进程、预览配置与隔离库（含 wal/shm）。

验收覆盖（对照任务卡）：
1) 造数：sql_source mock_rows=2500 → output 流程，debug-run 返回 2500 行；直写隔离库把
   该运行 output_preview 扩成 2500 行（模拟大结果集快照，行数据 = debug-run 真实返回）；
2) 运行详情抽屉预览表（ResultTable + exportVisible）：工具条「导出当前 2000 行」按钮
   （data-testid=result-export-visible）与截断提示「当前仅已加载 2000 行」（result-export-hint）
   并存；点击导出 → 下载 result_filtered_run-detail-preview.csv：utf-8-sig BOM、表头 =
   4 个可见列、数据行 = 2000（仅当前已加载行，非全量 2500）、首行 = 全量第 1 条；
3) 搜索「city_1」（11 行命中）→ 按钮文案「导出当前 11 行」+ 截断提示消失 → 导出 CSV
   行数 = 可见行数 11、逐行内容与前端 formatCell 口径一致；
4) 空结果搜索（zzz 无命中）→ 按钮禁用；清除搜索恢复；
5) 表头排序（amount 降序）→ 导出 CSV 顺序与排序一致（首行 = 全量最大 amount 行，
   全序列逐行比对镜像排序）；
6) 列显隐：隐藏 note 列 → 导出 CSV 表头 3 列（隐藏列不导出）→ 恢复；
7) 与后端全量导出并存：抽屉「导出全量 ▾ → 导出 CSV」仍可用（run_{id}.csv 下载，
   快照 4 列全量行，与新按钮互不影响）；
8) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm + 预览配置），
   复核 5385/8135 无残留监听。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run55_e_smoke.py
"""
from __future__ import annotations

import csv
import io
import json
import math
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
API_PORT = int(os.environ.get("E2E55E_API_PORT", "5385"))
WEB_PORT = int(os.environ.get("E2E55E_WEB_PORT", "8135"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run55E导出冒烟"
MOCK_ROWS = 2500
RENDER_LIMIT = 2000
COLS = ("id", "city", "amount", "note")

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


# ---------- 前端 formatCell 口径镜像（ResultTable.tsx）：null→'—'、整数千分位、对象 JSON、其余 String() ----------
def fmt_cell(v) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)) and math.isfinite(float(v)):
        n = float(v)
        if n.is_integer():
            return f"{int(n):,}"
        return f"{n:,.6f}".rstrip("0").rstrip(".")
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    return str(v)


# ---------- 前端行内搜索镜像：任意可见列值子串匹配（大小写不敏感，数值 String() 无千分位） ----------
def js_str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    return str(v)


def filter_recs(recs: list[dict], term: str) -> list[dict]:
    t = term.lower()
    return [r for r in recs if any(t in js_str(r.get(k)).lower() for k in COLS)]


# ---------- 前端排序镜像：数值按数值比、空值恒排最后、稳定排序（functools.cmp_to_key 精确镜像 JS 比较器） ----------
from functools import cmp_to_key


def sort_recs(recs: list[dict], key: str, desc: bool = False) -> list[dict]:
    def cmp(a: dict, b: dict) -> int:
        va, vb = a.get(key), b.get(key)
        a_empty = va is None
        b_empty = vb is None
        if a_empty and b_empty:
            return 0
        if a_empty:
            return 1
        if b_empty:
            return -1
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            c = va - vb
        else:
            ca, cb = str(va), str(vb)
            c = -1 if ca < cb else (1 if ca > cb else 0)
        sign = -1 if c < 0 else (1 if c > 0 else 0)
        return sign * (-1 if desc else 1)

    return sorted(recs, key=cmp_to_key(cmp))  # 稳定：等值保持原顺序（与 JS Array.sort 一致）


def parse_csv_bytes(raw: bytes) -> list[list[str]]:
    """utf-8-sig 解码 + RFC 4180 解析（前端 \r\n 行尾）。"""
    text = raw.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text)))


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run55e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d55e-preview.config.ts"
    token = ""
    flow_id = 0
    run_id = 0
    js_errors: list[str] = []
    page_errors: list[str] = []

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
        env["DATASAIL_JWT_SECRET"] = f"run55e-{stamp}-secret-0123456789abcdef"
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
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200)
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            token = login2.get("access_token", "")
        assert token, "登录失败"
        check("admin 登录成功", bool(token))

        # 清理旧残留（重跑安全）
        _, flows = http("/api/flows", token=token)
        for f in flows:
            if f["name"].startswith(PREFIX + "-"):
                http(f"/api/flows/{f['id']}", "DELETE", token=token)
        _, flows = http("/api/flows?archived=true", token=token)
        for f in flows:
            if f["name"].startswith(PREFIX + "-"):
                http(f"/api/flows/{f['id']}", "DELETE", token=token)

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
        st, f = http("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
        assert st == 201, (st, f)
        flow_id = f["id"]
        check("API：建流程（mock 2500 行 → 输出）", st == 201, f"flow_id={flow_id}")

        # debug-run：真实返回 2500 行（行数据即后续断言的事实基准）
        st, dr = http(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
        recs = (dr.get("output") or {}).get("records") if isinstance(dr, dict) else None
        check("API：debug-run 返回 2500 行", st == 200 and len(recs or []) == MOCK_ROWS, f"st={st} rows={len(recs or [])}")
        assert recs is not None and len(recs) == MOCK_ROWS, "debug-run 未返回 2500 行，冒烟无法继续"
        recs = list(recs)
        run_id = dr.get("run_id") if isinstance(dr, dict) else None
        if not run_id:
            _, runs = http(f"/api/runs?flow_id={flow_id}&limit=1", token=token)
            run_id = runs["items"][0]["id"]
        check("API：运行记录生成", bool(run_id), f"run_id={run_id}")

        c_city1 = len(filter_recs(recs, "city_1"))
        # 子串匹配：city_1 + city_10..19 + city_100..199 + city_1000..1999 = 1+10+100+1000 = 1111
        check("预期值自检：city_1 命中 1111 行（1+10+100+1000 段）", c_city1 == 1111, f"hits={c_city1}")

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
        st, detail = http(f"/api/runs/{run_id}", token=token)
        recs2 = detail.get("output_preview", {}).get("records") if isinstance(detail, dict) else None
        check("API 回读快照 = 2500 行", st == 200 and len(recs2 or []) == MOCK_ROWS, f"st={st} recs={len(recs2 or [])}")
        assert recs2 is not None and len(recs2) == MOCK_ROWS, "快照回读异常，冒烟无法继续"

        # ---------- 2. UI：运行详情抽屉预览表「导出当前视图」全链路 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950}, accept_downloads=True)
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_url("**/#/dashboard", timeout=30000)

            # ResultTable 定位：筛选带排序按钮的 table.tbl
            rt = lambda scope=None: (scope if scope is not None else page).locator("table.tbl").filter(
                has=page.locator("thead button[aria-label^='按']")
            )

            # ---- 打开运行详情抽屉 ----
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
            export_btn = drawer.locator("[data-testid='result-export-visible']")
            export_hint = drawer.locator("[data-testid='result-export-hint']")
            toolbar = drawer.locator("[data-testid='result-toolbar']")
            search = drawer.locator("[data-testid='result-search']")
            stats = drawer.locator("[data-testid='result-stats']")

            check("预览表工具条出现", toolbar.count() == 1)
            check("工具条含「导出当前视图」按钮（result-export-visible）", export_btn.count() == 1)
            n_rows = dtable.locator("tbody tr").count()
            check("2500 行仅渲染前 2000 行（RENDER_LIMIT）", n_rows == RENDER_LIMIT, f"rows={n_rows}")
            btn_text = export_btn.inner_text().strip()
            check("按钮文案「导出当前 2000 行」（capped 仅已加载行）", btn_text == f"导出当前 {RENDER_LIMIT} 行", btn_text)
            check("截断提示「当前仅已加载 2000 行」", export_hint.count() == 1
                  and export_hint.inner_text().strip() == f"当前仅已加载 {RENDER_LIMIT} 行", export_hint.inner_text().strip() if export_hint.count() else "missing")

            # ---- 导出 1：capped 场景（2000 行）----
            with page.expect_download() as dl:
                export_btn.click()
            d1 = dl.value
            fname1 = d1.suggested_filename
            check("下载文件名 result_filtered_run-detail-preview.csv", fname1 == "result_filtered_run-detail-preview.csv", fname1)
            p1 = d1.path()
            with open(p1, "rb") as fh:
                raw1 = fh.read()
            rows1 = parse_csv_bytes(raw1)
            check("CSV 带 utf-8-sig BOM", raw1.startswith(b"\xef\xbb\xbf"))
            check("CSV 表头 = 4 个可见列（id/city/amount/note）", rows1[0] == list(COLS), str(rows1[0]))
            check("CSV 数据行 = 2000（仅当前已加载行，非全量 2500）", len(rows1) - 1 == RENDER_LIMIT, f"lines={len(rows1) - 1}")
            exp_first = [fmt_cell(recs[0][k]) for k in COLS]
            check("CSV 首行 = 全量第 1 条记录", rows1[1] == exp_first, str(rows1[1]))
            # 逐行全比对（前 2000 行按原始顺序）
            all_ok = all(rows1[i + 1] == [fmt_cell(recs[i][k]) for k in COLS] for i in range(RENDER_LIMIT))
            check("CSV 前 2000 行逐行内容与 formatCell 口径一致", all_ok)

            # ---- 导出 2：搜索后（所见即所导）----
            search.fill("city_1")
            page.wait_for_timeout(500)
            btn_text2 = export_btn.inner_text().strip()
            check("搜索 city_1 后按钮文案「导出当前 N 行」", btn_text2 == f"导出当前 {c_city1} 行", btn_text2)
            check("命中 < 上限 → 截断提示消失", export_hint.count() == 0 or not export_hint.is_visible())
            check("搜索统计联动", stats.inner_text() == f"共 {MOCK_ROWS} 行 · 匹配 {c_city1} 行", stats.inner_text())
            with page.expect_download() as dl:
                export_btn.click()
            p2 = dl.value.path()
            with open(p2, "rb") as fh:
                raw2 = fh.read()
            rows2 = parse_csv_bytes(raw2)
            exp2 = filter_recs(recs, "city_1")
            check("搜索后导出：行数 = 可见行数（匹配 1111 行）", len(rows2) - 1 == c_city1, f"lines={len(rows2) - 1}")
            check("搜索后导出：表头仍 4 列", rows2[0] == list(COLS))
            ok2 = all(rows2[i + 1] == [fmt_cell(exp2[i][k]) for k in COLS] for i in range(c_city1))
            check("搜索后导出：逐行内容 = 匹配行（过滤后顺序）", ok2)

            # ---- 导出 3：空结果禁用 ----
            search.fill("zzz_no_match_zzz")
            page.wait_for_timeout(500)
            check("空结果 → 导出按钮禁用", export_btn.is_disabled())
            drawer.locator("[data-testid='result-search-clear']").click()
            page.wait_for_timeout(500)
            check("清除搜索 → 按钮恢复可用", not export_btn.is_disabled())

            # ---- 导出 4：排序后顺序一致（amount 降序）----
            head_btns = dtable.locator("thead button[aria-label^='按']")
            head_btns.nth(2).click()  # amount 升序
            page.wait_for_timeout(300)
            head_btns.nth(2).click()  # amount 降序
            page.wait_for_timeout(500)
            sorted_all = sort_recs(recs, "amount", desc=True)
            first_cells = dtable.locator("tbody tr").first.locator("td").all_inner_texts()
            first_cells = [c.strip() for c in first_cells]
            exp_top = [fmt_cell(sorted_all[0][k]) for k in COLS]
            check("排序后表格首行 = 镜像排序首行（amount 降序）", first_cells == exp_top,
                  f"got={first_cells} expect={exp_top}")
            with page.expect_download() as dl:
                export_btn.click()
            p3 = dl.value.path()
            with open(p3, "rb") as fh:
                raw3 = fh.read()
            rows3 = parse_csv_bytes(raw3)
            check("排序后导出：行数仍 2000（capped）", len(rows3) - 1 == RENDER_LIMIT)
            bad3 = next((i for i in range(RENDER_LIMIT)
                         if rows3[i + 1] != [fmt_cell(sorted_all[i][k]) for k in COLS]), None)
            check("排序后导出：全序列与镜像排序一致", bad3 is None,
                  f"first_mismatch={bad3} got={rows3[(bad3 or 0) + 1] if bad3 is not None else ''} "
                  f"expect={[fmt_cell(sorted_all[bad3][k]) for k in COLS] if bad3 is not None else ''}")

            # ---- 导出 5：列显隐（隐藏列不导出；面板 portal 到 body，需 page 级定位；
            #      关面板用列设置按钮二次点击——Escape 会连抽屉一起关闭）----
            drawer.locator("[data-testid='result-col-toggle']").click()
            page.wait_for_selector("[data-testid='result-col-settings']", timeout=5000)
            note_check = page.locator("label[data-col-key='note'] input[data-testid='result-col-check']")
            check("列设置面板列出 note 列", note_check.count() == 1)
            note_check.click()
            page.wait_for_timeout(300)
            drawer.locator("[data-testid='result-col-toggle']").click()  # 二次点击关闭面板
            page.wait_for_timeout(200)
            with page.expect_download() as dl:
                export_btn.click()
            p4 = dl.value.path()
            with open(p4, "rb") as fh:
                raw4 = fh.read()
            rows4 = parse_csv_bytes(raw4)
            check("隐藏 note 后导出：表头 3 列（隐藏列不导出）", rows4[0] == ["id", "city", "amount"], str(rows4[0]))
            check("隐藏 note 后导出：每行 3 个字段", all(len(r) == 3 for r in rows4[1:]))
            # 恢复 note 列
            drawer.locator("[data-testid='result-col-toggle']").click()
            page.wait_for_selector("[data-testid='result-col-settings']", timeout=5000)
            page.locator("label[data-col-key='note'] input[data-testid='result-col-check']").click()
            drawer.locator("[data-testid='result-col-toggle']").click()
            page.wait_for_timeout(300)

            # ---- 导出 6：与后端全量导出并存（抽屉「导出全量」下拉）----
            drawer.locator("[data-testid='run-export-btn']").click()
            page.wait_for_selector("[data-testid='run-export-csv']", timeout=5000)
            with page.expect_download() as dl:
                page.locator("[data-testid='run-export-csv']").click()
            d5 = dl.value
            fname5 = d5.suggested_filename
            check("后端全量导出并存：下载 run_{id}.csv", fname5 == f"run_{run_id}.csv", fname5)
            with open(d5.path(), "rb") as fh:
                raw5 = fh.read()
            rows5 = parse_csv_bytes(raw5)
            check("后端全量导出：表头 4 列快照（不受前端列显隐影响）", rows5[0] == list(COLS), str(rows5[0]))
            check("后端全量导出：BOM 存在且行数 > 0", raw5.startswith(b"\xef\xbb\xbf") and len(rows5) >= 2,
                  f"lines={len(rows5) - 1}")
            check("导出入口并存：预览表新按钮仍在", export_btn.count() == 1 and export_btn.is_visible())

            browser.close()
        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 3. 清理冒烟数据（UI/API 建的流程永久删除） ----------
        if flow_id:
            http(f"/api/flows/{flow_id}", "DELETE", token=token)
            http(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
        st, fls = http("/api/flows", token=token)
        names = [f["name"] for f in fls]
        check("冒烟流程已清理（无 Run55E 前缀）", all(not n.startswith("Run55E") for n in names), str(names[:3]))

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
