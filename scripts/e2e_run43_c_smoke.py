#!/usr/bin/env python3
"""Run43-C INTEG 冒烟：结果表首列冻结（横向滚动锁首列对照行身份）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5352/8102，避开 Run42 已用 5336-5348/8086-8098 段与用户 :8000/:8777；
按本轮约定 5352/8102 自管），结束清理进程、临时库与预览配置。

覆盖（Run43-C 验收）：
1) 大结果集（60 行 × 10 列，直写隔离库 output_preview）在运行详情抽屉渲染，
   10 列表头可见，容器真实横向滚动（scrollWidth > clientWidth）；
2) 首列冻结生效：首列 th = sticky + left 0px + z-index 4（角部双 sticky），
   次列 th left=auto 仅 z3；首行首列 td = sticky + left 0px + z1，次列 td 非 sticky；
   汇总行（tfoot）首列同样吸左（z3）；
3) 横向滚动（scrollLeft=400）后：首列表头与首列单元格仍贴容器左缘（±2px），
   第 3 列（amount）已滚出视口左侧——「这一行是哪个订单」不丢；
4) 列显隐隐藏首列（id）→ 冻结自动解除（新首列 city th left=auto）；
   重置默认 → 冻结恢复（id th left=0px）；
5) auto 触发条件：隐藏到可见列 <6（5 列仍超容器宽）→ 冻结解除（列数条件）；
   重置 → 恢复；
6) 全程 0 JS error / 0 pageerror；结束清理（进程 + 临时库 + 预览配置 + 冒烟流程）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run43_c_smoke.py
（端口可用环境变量 E2E43C_API_PORT / E2E43C_WEB_PORT 覆盖）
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
API_PORT = int(os.environ.get("E2E43C_API_PORT", "5352"))
WEB_PORT = int(os.environ.get("E2E43C_WEB_PORT", "8102"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)
SHOTS = ROOT / "docs" / "screenshots" / "run43-c-freeze"

PREFIX = "Run43C 首列冻结冒烟"

# ---- 大结果集 60 行 × 10 列：确定性数据（与 Run25C 同款，amount 为横向滚出断言靶）----
COLS = ["id", "city", "amount", "note", "cat", "created_at", "source", "status", "tags", "score"]
ROWS: list[dict] = []
for i in range(1, 61):
    ROWS.append(
        {
            "id": i,
            "city": ["深圳", "上海", "北京", "广州"][i % 4],
            "amount": (i * 37) % 9000 + 1,
            "note": f"备注{i}" if i % 10 != 0 else None,
            "cat": ["APPLE", "banana", "Cherry", "DATE"][i % 4],
            "created_at": f"2026-08-{i % 28 + 1:02d}T10:{i % 60:02d}:00Z",
            "source": ["schedule", "webhook", "open"][i % 3],
            "status": "ok" if i % 3 else "failed",
            "tags": f"tag{i % 5}",
            "score": i * 0.5,
        }
    )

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
            return r.status, (json.loads(raw) if raw else {}), dict(r.headers)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null"), dict(e.headers)
        except Exception:
            return e.code, {}, dict(e.headers)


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


def _list_of(resp, what: str) -> list:
    if isinstance(resp, list):
        return resp
    print(f"  WARN 清理 {what}: 期望 list 实际 {type(resp).__name__}: {str(resp)[:200]}")
    return []


def seed(db_path: Path) -> tuple:
    """数据源(60 行宽表) + sql_source→输出 流程 + 发布 + 试运行。返回 (token, flow_id, run_id, flow_name)。"""
    _, login, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        _, login2, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, "登录失败"
    stamp = str(int(time.time()))[-6:]
    flow_name = f"Run43C首列冻结冒烟-{stamp}"
    # 清理旧残留（重跑安全）
    for f in _list_of(http("/api/flows", token=token)[1], "flows"):
        if isinstance(f, dict) and f.get("name", "").startswith("Run43C首列冻结冒烟-"):
            http(f"/api/flows/{f['id']}", "DELETE", token=token)
    for d in _list_of(http("/api/datasources", token=token)[1], "datasources"):
        if isinstance(d, dict) and d.get("name") == "Run43C首列冻结库":
            http(f"/api/datasources/{d['id']}", "DELETE", token=token)
    # 数据源：60 行宽表
    ds_db = Path(f"/tmp/datasail_run43c_src_{stamp}.db")
    conn = sqlite3.connect(ds_db)
    conn.execute(
        "CREATE TABLE wide_stats (id INTEGER, city TEXT, amount REAL, note TEXT, cat TEXT, "
        "created_at TEXT, source TEXT, status TEXT, tags TEXT, score REAL)"
    )
    for r in ROWS:
        conn.execute(
            "INSERT INTO wide_stats VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (r["id"], r["city"], r["amount"], r["note"], r["cat"], r["created_at"], r["source"], r["status"], r["tags"], r["score"]),
        )
    conn.commit()
    conn.close()
    _, ds_row, _ = http("/api/datasources", "POST", {"name": "Run43C首列冻结库", "db_type": "sqlite", "options": {"path": str(ds_db)}}, token)
    ds_id = ds_row["id"]
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查宽表", "config": {"datasource_id": ds_id, "sql": "SELECT * FROM wide_stats ORDER BY id", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f, _ = http("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    http(f"/api/flows/{flow_id}/publish", "POST", token=token)
    st, dr, _ = http(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token)
    run_id = dr.get("run_id") if isinstance(dr, dict) else None
    if not run_id:
        _, runs, _ = http(f"/api/runs?flow_id={flow_id}&limit=1", token=token)
        run_id = runs["items"][0]["id"] if runs.get("items") else None
    assert flow_id and run_id, f"预置失败 st={st} dr={dr}"
    return token, flow_id, run_id, flow_name, ds_db


def inflate_snapshots(meta_db: Path, run_id: int) -> bool:
    """直写隔离库：output_preview（UI 渲染 {records,total}）扩成 60 行 × 10 列。"""
    try:
        conn = sqlite3.connect(meta_db, timeout=10)
        try:
            conn.execute(
                "UPDATE flow_runs SET output_preview = ?, result_snapshot = ? WHERE id = ?",
                (
                    json.dumps({"records": ROWS, "total": len(ROWS)}),
                    json.dumps({"rows": ROWS, "columns": COLS, "row_count": len(ROWS), "complete": True}),
                    run_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error as e:
        print("  FAIL inflate_snapshots:", e)
        return False
    return True


# ---------- Playwright UI 断言 ----------

def _table_info(page) -> dict:
    """抽屉内 ResultTable 关键单元格的计算样式 + 容器几何。返回 dict 供断言。"""
    return page.evaluate(
        """() => {
      const scope = document.querySelector('[data-testid="run-detail-drawer"]');
      if (!scope) return { error: 'no drawer' };
      const table = [...scope.querySelectorAll('table.tbl')].find(
        (t) => t.querySelector('thead button[aria-label^="按"]')
      );
      if (!table) return { error: 'no result table' };
      const cont = table.closest('div.overflow-auto');
      const ths = table.querySelectorAll('thead th');
      const firstRow = table.querySelector('tbody tr');
      const tds = firstRow ? firstRow.querySelectorAll('td') : [];
      const foot = table.querySelector('tfoot');
      const th0 = ths[0], th1 = ths[1], td0 = tds[0], td1 = tds[1];
      const s = (el) => {
        if (!el) return null;
        const cs = getComputedStyle(el);
        return { pos: cs.position, left: cs.left, z: cs.zIndex, text: (el.innerText || '').slice(0, 12) };
      };
      return {
        thCount: ths.length,
        th0: s(th0), th1: s(th1),
        td0: s(td0), td1: s(td1),
        footTd0: foot ? s(foot.querySelector('td')) : null,
        cont: cont
          ? {
              scrollW: cont.scrollWidth, clientW: cont.clientWidth,
              left: cont.getBoundingClientRect().left,
            }
          : null,
      };
    }"""
    )


def _scroll_and_measure(page, scroll_left: int) -> dict:
    return page.evaluate(
        """([sl]) => {
      const scope = document.querySelector('[data-testid="run-detail-drawer"]');
      const table = [...scope.querySelectorAll('table.tbl')].find(
        (t) => t.querySelector('thead button[aria-label^="按"]')
      );
      const cont = table.closest('div.overflow-auto');
      cont.scrollLeft = sl;
      const cr = cont.getBoundingClientRect();
      const firstTh = table.querySelector('thead th');
      const firstTd = table.querySelector('tbody td');
      const amountTh = table.querySelectorAll('thead th')[2];
      const footTd0 = table.querySelector('tfoot td');
      const b = (el) => (el ? el.getBoundingClientRect() : null);
      return {
        scrollLeft: cont.scrollLeft,
        contLeft: cr.left,
        firstThLeft: b(firstTh).left, firstThRight: b(firstTh).right,
        firstTdLeft: b(firstTd).left,
        amountThLeft: b(amountTh).left, amountThRight: b(amountTh).right,
        footTd0Left: b(footTd0).left,
      };
    }""",
        [scroll_left],
    )


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run43c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d43c-preview.config.ts"
    flow_id: int | None = None
    admin_token = ""
    ds_db: Path | None = None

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
        env["DATASAIL_JWT_SECRET"] = f"run43c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 预置流程 ----------
        _, login, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        admin_token, flow_id, run_id, flow_name, ds_db = seed(db_path)
        check("预置流程并发布 + 试运行", bool(flow_id and run_id), f"flow_id={flow_id} run_id={run_id}")
        check("快照注入（output_preview 60 行 × 10 列）", inflate_snapshots(db_path, run_id), f"run_id={run_id}")
        st, detail, _ = http(f"/api/runs/{run_id}", token=admin_token)
        recs = detail.get("output_preview", {}).get("records") if isinstance(detail, dict) else None
        check("API 回读快照 = 60 行", st == 200 and len(recs or []) == 60, f"st={st} recs={len(recs or [])}")

        # ---------- 2. UI：抽屉结果表首列冻结 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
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

            # 冻结生效（等待 RO 测量完成：轮询首列 th 变 sticky+left 0）
            def _frozen_js() -> str:
                return (
                    "(() => {"
                    "const scope = document.querySelector('[data-testid=\"run-detail-drawer\"]');"
                    "if (!scope) return false;"
                    "const table = [...scope.querySelectorAll('table.tbl')].find(t => t.querySelector('thead button[aria-label^=\"按\"]'));"
                    "if (!table) return false;"
                    "const th0 = table.querySelector('thead th');"
                    "if (!th0) return false;"
                    "const cs = getComputedStyle(th0);"
                    "return cs.position === 'sticky' && cs.left === '0px';"
                    "})()"
                )

            page.wait_for_function(_frozen_js(), timeout=8000)
            info = _table_info(page)

            check("抽屉结果表 10 列表头", info.get("thCount") == 10, f"th={info.get('thCount')}")
            check("横向滚动真实存在（scrollWidth>clientWidth）",
                  bool(info.get("cont")) and info["cont"]["scrollW"] > info["cont"]["clientW"],
                  f"scrollW={info.get('cont', {}).get('scrollW')} clientW={info.get('cont', {}).get('clientW')}")
            check("首列表头冻结：sticky + left 0px + z4（角部双 sticky）",
                  info["th0"]["pos"] == "sticky" and info["th0"]["left"] == "0px" and info["th0"]["z"] == "4",
                  f"{info['th0']}")
            check("次列表头未冻结：left auto + z3",
                  info["th1"]["left"] == "auto" and info["th1"]["z"] == "3", f"{info['th1']}")
            check("首行首列单元格冻结：sticky + left 0px + z1",
                  info["td0"] and info["td0"]["pos"] == "sticky" and info["td0"]["left"] == "0px" and info["td0"]["z"] == "1",
                  f"{info['td0']}")
            check("次列单元格未冻结（static）",
                  info["td1"] and info["td1"]["pos"] == "static", f"{info['td1']}")
            check("汇总行首列吸左（tfoot 角部 z3）",
                  bool(info["footTd0"]) and info["footTd0"]["left"] == "0px" and info["footTd0"]["z"] == "3",
                  f"{info['footTd0']}")

            os.makedirs(SHOTS, exist_ok=True)
            page.screenshot(path=str(SHOTS / "freeze-before-scroll.png"))

            # ---------- 3. 横向滚动后：首列仍在，第 3 列滚出 ----------
            m = _scroll_and_measure(page, 400)
            check("容器已横向滚动", m["scrollLeft"] >= 390, f"scrollLeft={m['scrollLeft']}")
            check("滚动后首列表头仍贴容器左缘（±2px）",
                  abs(m["firstThLeft"] - m["contLeft"]) <= 2, f"th.left={m['firstThLeft']:.1f} cont.left={m['contLeft']:.1f}")
            check("滚动后首行首列单元格仍贴容器左缘（±2px）",
                  abs(m["firstTdLeft"] - m["contLeft"]) <= 2, f"td.left={m['firstTdLeft']:.1f}")
            check("滚动后汇总行首列仍贴容器左缘（±2px）",
                  abs(m["footTd0Left"] - m["contLeft"]) <= 2, f"foot.left={m['footTd0Left']:.1f}")
            check("第 3 列（amount）已滚出容器左缘",
                  m["amountThLeft"] < m["contLeft"] - 50, f"amount.left={m['amountThLeft']:.1f}")
            page.screenshot(path=str(SHOTS / "freeze-after-scroll.png"))

            # ---------- 4. 列显隐隐藏首列 → 冻结解除 ----------
            drawer.locator("[data-testid='result-col-toggle']").click()
            panel = page.locator("[data-testid='result-col-settings']")
            panel.wait_for(state="visible", timeout=5000)
            panel.locator('label[data-col-key="id"]').click()  # 隐藏首列 id
            page.wait_for_timeout(400)

            page.wait_for_function(
                "(() => {"
                "const scope = document.querySelector('[data-testid=\"run-detail-drawer\"]');"
                "if (!scope) return false;"
                "const table = [...scope.querySelectorAll('table.tbl')].find(t => t.querySelector('thead button[aria-label^=\"按\"]'));"
                "if (!table) return false;"
                "const th0 = table.querySelector('thead th');"
                "if (!th0) return false;"
                "return getComputedStyle(th0).left === 'auto';"
                "})()",
                timeout=8000,
            )
            info2 = _table_info(page)
            check("隐藏首列后冻结解除：新首列 city th left=auto",
                  info2["th0"]["left"] == "auto" and info2["th0"]["z"] == "3",
                  f"{info2['th0']}")
            check("隐藏首列后表头 9 列", info2.get("thCount") == 9, f"th={info2.get('thCount')}")
            # 面板保持打开（Esc 会连抽屉一起关，禁用）

            # ---------- 5. 重置默认 → 冻结恢复 ----------
            page.locator("[data-testid='result-col-reset']").click()
            page.wait_for_timeout(400)

            def _refrozen_js() -> str:
                return (
                    "(() => {"
                    "const scope = document.querySelector('[data-testid=\"run-detail-drawer\"]');"
                    "if (!scope) return false;"
                    "const table = [...scope.querySelectorAll('table.tbl')].find(t => t.querySelector('thead button[aria-label^=\"按\"]'));"
                    "if (!table) return false;"
                    "const th0 = table.querySelector('thead th');"
                    "if (!th0) return false;"
                    "const cs = getComputedStyle(th0);"
                    "return cs.left === '0px' && cs.zIndex === '4';"
                    "})()"
                )

            page.wait_for_function(_refrozen_js(), timeout=8000)
            info3 = _table_info(page)
            check("重置默认后冻结恢复：id th left=0px + z4",
                  info3["th0"]["left"] == "0px" and info3["th0"]["z"] == "4", f"{info3['th0']}")
            check("重置默认后表头 10 列", info3.get("thCount") == 10, f"th={info3.get('thCount')}")
            # 面板保持打开

            # ---------- 6. auto 触发条件：可见列 <6 即使仍超容器也解除 ----------
            for key in ["city", "amount", "note", "cat", "created_at"]:
                panel.locator(f'label[data-col-key="{key}"]').click()
            page.wait_for_timeout(400)

            page.wait_for_function(
                "(() => {"
                "const scope = document.querySelector('[data-testid=\"run-detail-drawer\"]');"
                "if (!scope) return false;"
                "const table = [...scope.querySelectorAll('table.tbl')].find(t => t.querySelector('thead button[aria-label^=\"按\"]'));"
                "if (!table) return false;"
                "const ths = table.querySelectorAll('thead th');"
                "if (ths.length !== 5) return false;"
                "return getComputedStyle(ths[0]).left === 'auto';"
                "})()",
                timeout=8000,
            )
            info4 = _table_info(page)
            check("可见 5 列（仍超容器宽）→ 冻结解除（列数 <6）",
                  info4["thCount"] == 5 and info4["th0"]["left"] == "auto",
                  f"th={info4['thCount']} th0={info4['th0']}")
            check("5 列时容器仍横向滚动（宽 700 > 容器）",
                  bool(info4.get("cont")) and info4["cont"]["scrollW"] > info4["cont"]["clientW"],
                  f"scrollW={info4.get('cont', {}).get('scrollW')} clientW={info4.get('cont', {}).get('clientW')}")
            page.locator("[data-testid='result-col-reset']").click()
            page.wait_for_function(_refrozen_js(), timeout=8000)
            info5 = _table_info(page)
            check("再重置 → 冻结恢复（id th left=0px + z4）",
                  info5["th0"]["left"] == "0px" and info5["th0"]["z"] == "4", f"{info5['th0']}")

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        if flow_id is not None and admin_token:
            try:
                http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
            except Exception:
                pass
        _kill_ports()
        for pth in (db_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
        if ds_db is not None:
            try:
                ds_db.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
