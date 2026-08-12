#!/usr/bin/env python3
"""Run34-E E2E 冒烟：运行详情错误一键复制（节点错误/运行错误）+ 调试台「复制响应」。

验收覆盖（对照 Run34-E 卡）：
0) 自管模式（无参数）：清 5300/8050 → 全新隔离库 + 后端 + vite dev +
   O4 首登改密适配（admin123→admin123 清 must_change_password）；
1) API 层：坏 SQL 流程（sql_source 查 missing_table_xyz）debug-run 失败落库——
   运行详情 error 与 node_outputs.n1.error 均含坏表名；发布后开放端口调用
   返回 400 {"detail": 含坏表名}；
2) 监控页打开运行详情抽屉（坏运行）：
   - 运行级错误块 [data-testid=run-detail-error] 出现「复制错误」按钮
     [data-testid=run-error-copy]；点击 → 剪贴板内容含错误文本
     （或按钮短暂变「已复制 ✓」反馈）；
   - 展开失败节点 n1 → [data-testid=node-error-n1] 展示节点错误，
     [data-testid=node-error-copy-n1] 可点；点击 → 剪贴板含错误全文（或反馈）；
3) 成功运行抽屉：无运行级错误块、无 node-error-* 复制按钮（空错误不显示按钮）；
4) 调试台（API Key 页「打开调试台」，坏流程 id 最新自动选中）：
   调用 → 响应区出现 [data-testid=debug-copy-response]；点击 → 剪贴板含原始
   JSON（或按钮「已复制 ✓」反馈）；
5) 全程 0 JS error / pageerror；结束清理（删流程/数据源/临时库/数据文件/停服务）。

用法（双模式，与 e2e_run32b 一致）：
- 自管模式（默认，无参数）：自行启动隔离库后端（uvicorn :5300）+ 前端
  （vite dev :8050，VITE_API_BASE 直连后端），健康检查就绪后跑冒烟，结束自动清理；
- 外部模式：传入 [base_url] [api_url] [meta_db] [data_db]，由 INTEG 驱动脚本接管。

前置: /Users/litz/codespace/DataSail/.venv/bin/python3（playwright + 后端依赖）；
自管模式另需 frontend/node_modules（worktree 下可软链主树 node_modules）。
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
from typing import Any

from playwright.sync_api import sync_playwright

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run34e_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）
DATA_DB = sys.argv[4] if len(sys.argv) > 4 else f"/tmp/datasail_run34e_data_{int(time.time())}.db"

PASSWORD = "admin123"
JWT_SECRET = "run34e-secret-0123456789abcdef"

BAD_TABLE = "missing_table_xyz"
FLOW_BAD = "Run34E-坏SQL流程"
FLOW_OK = "Run34E-好SQL流程"
DS_NAME = "Run34E冒烟SQLite"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 60) -> tuple[int, Any]:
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
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}


# ---------- 自管模式：进程生命周期 ----------

def _port_busy(port: int) -> bool:
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        return bool(out.stdout.strip())
    except Exception:
        return False


def _kill_port(port: int):
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        for pid in out.stdout.split():
            try:
                os.killpg(int(pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                os.kill(int(pid), signal.SIGKILL)
    except Exception:
        pass


def _port_free(port: int, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=5)
            if not out.stdout.strip():
                return True
        except Exception:
            return True
        time.sleep(0.5)
    return False


def _make_data_db() -> bool:
    """预置数据源真实库：orders 表（好 SQL 流程成功执行依赖真实查询）。"""
    try:
        conn = sqlite3.connect(DATA_DB, timeout=10)
        conn.executescript(
            """
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                amount REAL,
                status TEXT
            );
            INSERT INTO orders (id, user_id, amount, status) VALUES
                (1, 1, 199.5, 'PAID'),
                (2, 2, 150.0, 'PAID'),
                (3, 3, 500.0, 'REFUNDED');
            """
        )
        conn.commit()
        conn.close()
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL 预置数据文件失败: {exc}")
        return False


def _start_servers() -> list[subprocess.Popen]:
    if _port_busy(5300) or _port_busy(8050):
        print(f"  FAIL 端口 5300/8050 被占用（{5300 if _port_busy(5300) else 8050}），拒绝启动")
        sys.exit(2)
    time.sleep(1)

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{META_DB}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    b_log = open(f"/tmp/run34e-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5300"
    f_log = open(f"/tmp/run34e-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8050", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出，日志尾部：\n{open(f'/tmp/run34e-backend-{os.getpid()}.log').read()[-800:]}")
    return [backend, frontend]


def _wait_ready(timeout: int = 150) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=3) as r:
                b_ok = r.status == 200
        except Exception:
            b_ok = False
        try:
            with urllib.request.urlopen(BASE + "/", timeout=3) as r:
                f_ok = r.status == 200
        except Exception:
            f_ok = False
        if b_ok and f_ok:
            return True
        time.sleep(1)
    return False


def _stop_servers(procs: list[subprocess.Popen]):
    for p in procs:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except Exception:
            pass
    time.sleep(2)
    for p in procs:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except Exception:
            pass
    _kill_port(5300)
    _kill_port(8050)
    _port_free(5300)
    _port_free(8050)


def _cleanup():
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm", DATA_DB, DATA_DB + "-wal", DATA_DB + "-shm"):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


def dsl_flow(sql: str, ds_id: int) -> dict:
    """sql_source（坏/好 SQL 二选一）→ output。"""
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查数",
                "config": {"datasource_id": ds_id, "sql": sql, "params": {}},
            },
            {
                "id": "n2",
                "type": "output",
                "label": "输出",
                "config": {"fields": []},
            },
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


# ---------- Playwright 辅助 ----------

def new_page(browser):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
    except Exception:
        pass  # 权限授予失败 → 断言走按钮反馈分支
    page = ctx.new_page()
    page.set_default_timeout(30000)
    js_errors: list[str] = []
    page_errors: list[str] = []
    page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    page.on("pageerror", lambda e: page_errors.append(str(e)))
    return ctx, page, js_errors, page_errors


def ui_login(page):
    page.goto(BASE + "/#/login", wait_until="domcontentloaded")
    page.wait_for_selector("input[type=password]", timeout=30000)
    page.locator("input:not([type=password])").fill("admin")
    page.locator("input[type=password]").fill(PASSWORD)
    page.click("button:has-text('登录')")
    page.wait_for_url("**/#/dashboard", timeout=30000)


def read_clipboard(page) -> str | None:
    try:
        return page.evaluate("navigator.clipboard.readText()")
    except Exception:
        return None


def assert_copy_feedback(page, btn, expected_substr: str, label: str):
    """点击复制按钮 → 优先断言剪贴板内容，剪贴板不可读时退回按钮「已复制 ✓」反馈。"""
    btn.click()
    page.wait_for_timeout(400)
    clip = read_clipboard(page)
    if clip is not None:
        check(label + "（剪贴板内容）", expected_substr in clip, clip[:100].replace("\n", "\\n"))
    else:
        txt = btn.inner_text()
        check(label + "（按钮反馈）", "已复制" in txt, txt)


# ---------- 冒烟主体 ----------

def main() -> int:
    procs: list[subprocess.Popen] = []
    token = ""
    bad_id = ok_id = ds_id = None
    try:
        if SELF_MANAGED:
            if not _make_data_db():
                return 1
            procs = _start_servers()
            if not _wait_ready():
                print("  FAIL 服务未就绪（150s 超时）")
                return 1
        else:
            if not os.path.exists(META_DB):
                print(f"  FAIL 元数据库不存在: {META_DB}")
                return 1

        # ---- 登录（O4：全新库默认管理员首登改密适配） ----
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        assert st == 200, f"登录失败: {st} {login}"
        token = login["access_token"]
        if login.get("must_change_password"):
            st, _ = http("/api/me/password", "POST", {"old_password": PASSWORD, "new_password": PASSWORD}, token)
            assert st == 200, f"改密适配失败: {st}"
        check("登录（O4 首登改密适配）", bool(token))

        # ---- 清理旧残留 ----
        _, flows = http("/api/flows", token=token)
        for f in flows:
            if f["name"].startswith("Run34E"):
                http(f"/api/flows/{f['id']}", "DELETE", token=token)
                http(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)

        # ---- 1) 数据源 + 两流程（好流程先建、坏流程后建——流程列表 id 倒序，
        #      调试台「打开调试台」自动选中最新 = 坏流程） ----
        st, ds = http("/api/datasources", "POST", {"name": DS_NAME, "db_type": "sqlite", "options": {"path": DATA_DB}}, token)
        assert st in (200, 201), f"建数据源失败: {st} {ds}"
        ds_id = ds["id"]
        check("建 SQLite 数据源", True, f"ds_id={ds_id}")

        st, f = http("/api/flows", "POST", {"name": FLOW_OK, "description": "", "dsl": dsl_flow("SELECT * FROM orders", ds_id)}, token)
        assert st == 201, f"建好流程失败: {st} {f}"
        ok_id = f["id"]
        st, f = http("/api/flows", "POST", {"name": FLOW_BAD, "description": "", "dsl": dsl_flow(f"SELECT * FROM {BAD_TABLE}", ds_id)}, token)
        assert st == 201, f"建坏流程失败: {st} {f}"
        bad_id = f["id"]
        check("建流程（好 SQL + 坏 SQL）", bool(ok_id) and bool(bad_id), f"ok={ok_id} bad={bad_id}")

        # ---- 2) 坏流程 debug-run 失败 → 运行级 error 落库；节点错误在响应内联回显 ----
        # （debug 路径 node_outputs 只存成功帧，失败节点 status/error 在响应 node_errors 回显；
        #   落库的失败节点摘要属于全量运行路径——见第 4 步 open 运行详情断言）
        st, dbg = http(f"/api/flows/{bad_id}/debug-run", "POST", {"params": {}}, token)
        assert st == 200, f"坏流程试运行失败: {st} {dbg}"
        check("坏流程试运行返回 error", bool(dbg.get("error")), (dbg.get("error") or "")[:80])
        check("试运行响应 node_errors.n1 含坏表名",
              BAD_TABLE in str((dbg.get("node_errors") or {}).get("n1", "")),
              str((dbg.get("node_errors") or {}).get("n1", ""))[:80])
        _, runs = http("/api/runs?source=debug&limit=5", token=token)
        bad_run = next((r for r in runs["items"] if r["flow_id"] == bad_id), None)
        assert bad_run, "未找到坏流程的试运行记录"
        _, detail = http(f"/api/runs/{bad_run['id']}", token=token)
        check("运行详情 error 含坏表名", BAD_TABLE in (detail.get("error") or ""), (detail.get("error") or "")[:80])

        # ---- 3) 好流程 debug-run 成功（抽屉空错误对照） ----
        st, dbg_ok = http(f"/api/flows/{ok_id}/debug-run", "POST", {"params": {}}, token)
        assert st == 200 and not dbg_ok.get("error"), f"好流程试运行失败: {st} {dbg_ok}"
        check("好流程试运行成功（无 error）", True)

        # ---- 4) 发布坏流程 + 开放端口调用 → 400 {"detail": 含坏表名}；
        #      open 运行 node_outputs 落库失败节点摘要（抽屉节点错误块的数据源） ----
        st, _ = http(f"/api/flows/{bad_id}/publish", "POST", {}, token)
        assert st == 200, f"发布失败: {st}"
        st, resp = http(f"/api/open/{bad_id}/v1", token=token)
        check("开放端口坏 SQL 调用 400 + detail 含坏表名",
              st == 400 and BAD_TABLE in str(resp.get("detail", "")), f"st={st} {str(resp.get('detail',''))[:80]}")
        _, runs2 = http("/api/runs?source=open&limit=1", token=token)
        open_run = runs2["items"][0]
        _, odetail = http(f"/api/runs/{open_run['id']}", token=token)
        n1 = (odetail.get("node_outputs") or {}).get("n1") or {}
        check("open 运行 node_outputs.n1 status=error", n1.get("status") == "error", str(n1.get("status")))
        check("open 运行 node_outputs.n1 error 含坏表名",
              BAD_TABLE in (n1.get("error") or ""), (n1.get("error") or "")[:80])

        # ---- 5) UI 断言 ----
        ui_failures: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx, page, js_errors, page_errors = new_page(browser)
            ui_login(page)

            # ---- 5a. 坏运行抽屉：运行级错误复制 + 节点错误复制 ----
            # （行列表 id 倒序，.first = 最新 open 运行——其 node_outputs 含失败节点摘要，
            #   抽屉节点错误块的数据源与第 4 步 API 断言一致）
            page.goto(BASE + "/#/monitor", wait_until="domcontentloaded")
            page.wait_for_selector('[data-testid="recent-runs"] tbody tr', timeout=15000)
            page.locator(f'[data-testid="recent-runs"] tr:has-text("{FLOW_BAD}")').first.click(timeout=10000)
            page.wait_for_selector('[data-testid="run-detail-drawer"]', timeout=15000)
            page.wait_for_selector('[data-testid="run-detail-error"]', timeout=15000)
            err_text = page.locator('[data-testid="run-detail-error"]').inner_text()
            check("抽屉：运行级错误块展示", "错误：" in err_text and BAD_TABLE in err_text, err_text[:80])

            btn_run_err = page.locator('[data-testid="run-error-copy"]')
            check("抽屉：运行级错误带「复制错误」按钮", btn_run_err.is_visible())
            assert_copy_feedback(page, btn_run_err, BAD_TABLE, "抽屉：点击复制运行级错误")

            # 展开失败节点 n1 → 节点错误块 + 复制按钮
            page.locator('[data-testid="node-output-n1"] summary').click()
            page.wait_for_selector('[data-testid="node-error-n1"]', timeout=10000)
            node_err_text = page.locator('[data-testid="node-error-n1"]').inner_text()
            check("抽屉：节点错误块展示", "节点错误：" in node_err_text and BAD_TABLE in node_err_text, node_err_text[:80])
            btn_node_err = page.locator('[data-testid="node-error-copy-n1"]')
            check("抽屉：节点错误带复制按钮", btn_node_err.is_visible())
            assert_copy_feedback(page, btn_node_err, BAD_TABLE, "抽屉：点击复制节点错误")

            # 复制反馈 1.5s 后复位（按钮回到「复制」态）
            page.wait_for_timeout(1700)
            check("抽屉：复制按钮 1.5s 复位", "复制" in btn_run_err.inner_text() and "已复制" not in btn_run_err.inner_text(),
                  btn_run_err.inner_text())
            page.keyboard.press("Escape")
            page.wait_for_selector('[data-testid="run-detail-drawer"]', state="detached", timeout=10000)

            # ---- 5b. 好运行抽屉：无错误块、无复制按钮（空错误不显示） ----
            page.locator(f'[data-testid="recent-runs"] tr:has-text("{FLOW_OK}")').first.click(timeout=10000)
            page.wait_for_selector('[data-testid="run-detail-drawer"]', timeout=15000)
            page.wait_for_selector('[data-testid="node-output-n1"]', timeout=15000)
            page.locator('[data-testid="node-output-n1"] summary').click()
            page.wait_for_timeout(500)
            check("好运行抽屉：无运行级错误块", page.locator('[data-testid="run-detail-error"]').count() == 0)
            check("好运行抽屉：无节点错误块/复制按钮",
                  page.locator('[data-testid="node-error-n1"]').count() == 0
                  and page.locator('[data-testid^="node-error-copy-"]').count() == 0)
            page.keyboard.press("Escape")
            page.wait_for_selector('[data-testid="run-detail-drawer"]', state="detached", timeout=10000)

            # ---- 5c. 调试台：调用坏流程 → 响应区「复制响应」 ----
            page.goto(BASE + "/#/apikeys", wait_until="domcontentloaded")
            page.locator("button:has-text('打开调试台')").click()
            # 调试台根部：z-[100] 遮罩且含「在线调试台」标题
            drawer = page.locator(
                "xpath=//div[contains(concat(' ', normalize-space(@class), ' '), ' z-[100] ')][.//*[contains(text(),'在线调试台')]]"
            )
            drawer.wait_for(state="visible", timeout=15000)
            # 坏流程最新（id 倒序）自动选中；断言流程选择器已显示坏流程名
            # （用 z-[100] 遮罩内的 ds-select 限定调试台，避开 API Key 表单的选择器）
            flow_sel = drawer.locator('[data-testid="ds-select"]').nth(0)
            page.wait_for_function(
                "(label) => { const root = document.evaluate("
                "\"//div[contains(concat(' ', normalize-space(@class), ' '), ' z-[100] ')]\", "
                "document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue; "
                "const sels = root ? root.querySelectorAll('[data-testid=ds-select]') : []; "
                "return sels.length >= 1 && sels[0].innerText.includes(label); }",
                arg=FLOW_BAD, timeout=15000)
            check("调试台：自动选中坏流程", FLOW_BAD in flow_sel.inner_text(), flow_sel.inner_text()[:60])
            # 调用（无 start 参数，直接执行坏 SQL → HTTP 400 JSON 响应）
            call_btn = page.locator("button:text-is('▶ 调用')")
            page.wait_for_function(
                "() => { const b = [...document.querySelectorAll('button')]"
                ".find(x => x.textContent.trim().startsWith('▶ 调用')); return !!b && !b.disabled }",
                timeout=15000)
            call_btn.click()
            page.wait_for_selector('[data-testid="debug-copy-response"]', state="visible", timeout=20000)
            resp_pre = drawer.locator("pre").first.inner_text()
            check("调试台：响应展示错误 JSON", "detail" in resp_pre and BAD_TABLE in resp_pre, resp_pre[:100].replace("\n", "\\n"))
            btn_resp = page.locator('[data-testid="debug-copy-response"]')
            assert_copy_feedback(page, btn_resp, BAD_TABLE, "调试台：点击复制响应（原始 JSON）")
            # 复制反馈复位
            page.wait_for_timeout(1700)
            check("调试台：复制按钮 1.5s 复位", "复制" in btn_resp.inner_text() and "已复制" not in btn_resp.inner_text(),
                  btn_resp.inner_text())
            ctx.close()
            browser.close()

        check("全程 0 JS error / console error", len(js_errors) == 0 and len(page_errors) == 0,
              "; ".join((js_errors + page_errors)[:3]))
        ui_failures = js_errors + page_errors

        # ---- 清理：删流程（级联清运行）+ 数据源 ----
        for fid in (bad_id, ok_id):
            if fid:
                http(f"/api/flows/{fid}", "DELETE", token=token)
                http(f"/api/flows/{fid}/permanent", "DELETE", token=token)
        if ds_id:
            http(f"/api/datasources/{ds_id}", "DELETE", token=token)
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            gone = conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id IN (?, ?)", (bad_id, ok_id)).fetchone()[0]
        finally:
            conn.close()
        check("清理：流程删除级联清运行", gone == 0)

        print(f"\nRun34E 冒烟完成：{len(passed)} passed / {len(failed)} failed")
        if failed:
            print("失败项：", "；".join(failed))
            return 1
        return 0
    finally:
        if procs:
            _stop_servers(procs)
        if SELF_MANAGED:
            _cleanup()


if __name__ == "__main__":
    sys.exit(main())
