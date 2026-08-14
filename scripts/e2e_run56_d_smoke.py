#!/usr/bin/env python3
"""Run56-D E2E 冒烟：测试用例「执行选中（N）」——勾选部分用例逐条执行，想跑哪个跑哪个。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5386/8136，可用环境变量 E2E56D_API_PORT / E2E56D_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run56_d_smoke.py

覆盖（对照验收清单，断言 25）：
1) API 层（run-all 契约基线）：
   - 建流程 + 5 用例（A/D/E 期望正确 → 必过，B 值错 / C 行数错 → 必挂）；
   - run-all → total 5 / failed 2（B、C），results 每行带 case id 与 actual。
2) UI 层（FlowEditorPage 用例面板批量工具条「执行选中」）：
   - 未勾选时按钮隐藏（验收：未勾选 → 隐藏）；
   - 勾选 B+D → 「执行选中（2）」出现（与批量删除共享选中态）；
   - 点击 → 按钮 loading「执行中…」+ disabled 防连点；
   - 完成 → 按钮消失（load 清空选中）、汇总条 1 通过 / 1 失败 共 2 个；
   - 后端 B/D 各 +1 运行记录，A/C/E 不增（只跑选中项）；
   - 失败行 B 仍带「更新期望」（Run53-A 路径带 actual）→ 采纳成功；
   - 搜索「B」→ 全选 → 「执行选中（1）」→ 只跑可见选中行（B +1，其余不增）；
   - 清搜索全选 5 个 → 执行 → 全跑（各 +1），汇总 4 通过 / 1 失败（等价部分回归）；
   - 采纳 C → 全选再执行 → 5 通过 / 0 失败，「重跑失败」按钮消失；
3) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置）。

服务自管模式照 scripts/e2e_run54_d_smoke.py（端口约定换 5386/8136）。
"""
from __future__ import annotations

import json
import os
import select
import signal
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
API_PORT = int(os.environ.get("E2E56D_API_PORT", "5386"))
WEB_PORT = int(os.environ.get("E2E56D_WEB_PORT", "8136"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run56D执行选中冒烟"
FLOW_NAME_PREFIX = "Run56D流程"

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
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, (json.loads(e.read() or b"null"))
        except Exception:
            return e.code, {}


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


def admin_login() -> str:
    """管理员登录（O4 首登改密适配：改同密码后重登，返回正式 token）。"""
    st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        st, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, f"管理员登录失败 {login}"
    return token


def wait_for(page, sel: str, timeout: float = 15.0) -> bool:
    """轮询等待选择器出现（React 状态更新后 DOM 重渲染）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def run_history_count(case_id: int, token: str) -> int:
    st, hist = api(f"/api/testcases/{case_id}/runs?limit=50", token=token)
    if st != 200:
        return -1
    return len(hist) if isinstance(hist, list) else len(hist.get("runs", []))


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run56_d_{stamp}.db")       # 后端应用库（隔离）
    preview_cfg = ROOT / "frontend" / "d56d-preview.config.ts"
    flow_id: int | None = None

    try:
        # ---------- 0b. 临时 preview 配置 + 建库 ----------
        for p in (db_path,):
            if p.exists():
                p.unlink()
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
        env["DATASAIL_JWT_SECRET"] = f"run56d-{stamp}-secret-0123456789abcdef"
        backend_log: list[str] = []
        frontend_log: list[str] = []

        def _spawn(cmd, cwd):
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            _our_pgids.append(proc.pid)
            return proc

        backend_proc = _spawn(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            ROOT / "backend",
        )
        frontend_proc = _spawn(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            ROOT / "frontend",
        )
        time.sleep(6)
        if backend_proc.poll() is not None:
            print(f"[dbg] backend exited rc={backend_proc.returncode} early", flush=True)
            r, _, _ = select.select([backend_proc.stdout], [], [], 2) if backend_proc.stdout else (None, None, None)
            if r:
                print("[dbg] backend stderr:", os.read(backend_proc.stdout.fileno(), 65536).decode("utf-8", "replace")[:3000], flush=True)
        ready = _wait_ready()
        for log, proc in ((backend_log, backend_proc), (frontend_log, frontend_proc)):
            if proc.stdout is None:
                continue
            try:
                r, _, _ = select.select([proc.stdout], [], [], 2)
                if r:
                    log.append(os.read(proc.stdout.fileno(), 65536).decode("utf-8", "replace"))
            except Exception:
                pass
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), ready, f"db={db_path.name}")
        if not ready:
            print("  [backend log]", " | ".join(backend_log)[-1500:])
            print("  [frontend log]", " | ".join(frontend_log)[-1500:])

        # ---------- 1. 管理员登录 + 建流程 + 存 5 个用例（B/C 期望故意写错） ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        st, fl = api(
            "/api/flows", "POST",
            {"name": f"{FLOW_NAME_PREFIX}-{stamp}", "description": "", "dsl": {
                "nodes": [
                    {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}},
                    {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
            }},
            admin,
        )
        check("API 建流程（常量 2 行 → 输出）", st == 201 and fl.get("id"), f"status={st}")
        flow_id = fl.get("id")

        # A：期望正确 → 必过
        st, c_a = api(
            f"/api/flows/{flow_id}/testcases", "POST",
            {"name": "A-期望正确", "params": {}, "expected": {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}},
            admin,
        )
        check("API 存用例 A（期望正确 → 必过）", st == 201 and c_a.get("id"), f"status={st}")
        # B：第 1 行 b=99 → 必失败
        st, c_b = api(
            f"/api/flows/{flow_id}/testcases", "POST",
            {"name": "B-值不符", "params": {}, "expected": {"records": [{"a": 1, "b": 99}, {"a": 3, "b": 4}], "count": 2}},
            admin,
        )
        check("API 存用例 B（第 1 行 b 值错 → 必失败）", st == 201 and c_b.get("id"), f"status={st}")
        # C：期望 1 行（实际 2 行）→ 必失败
        st, c_c = api(
            f"/api/flows/{flow_id}/testcases", "POST",
            {"name": "C-行数错", "params": {}, "expected": {"records": [{"a": 1, "b": 2}], "count": 1}},
            admin,
        )
        check("API 存用例 C（期望 1 行 → 必失败）", st == 201 and c_c.get("id"), f"status={st}")
        # D：期望正确 → 必过
        st, c_d = api(
            f"/api/flows/{flow_id}/testcases", "POST",
            {"name": "D-期望正确2", "params": {}, "expected": {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}},
            admin,
        )
        check("API 存用例 D（期望正确 → 必过）", st == 201 and c_d.get("id"), f"status={st}")
        # E：期望正确 → 必过
        st, c_e = api(
            f"/api/flows/{flow_id}/testcases", "POST",
            {"name": "E-期望正确3", "params": {}, "expected": {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}},
            admin,
        )
        check("API 存用例 E（期望正确 → 必过）", st == 201 and c_e.get("id"), f"status={st}")
        a_id, b_id, c_id, d_id, e_id = c_a.get("id"), c_b.get("id"), c_c.get("id"), c_d.get("id"), c_e.get("id")

        # ---------- 2. API 层：run-all 基线（2 失败，results 带 case id 与 actual） ----------
        st, all1 = api(f"/api/flows/{flow_id}/testcases/run-all?include_actual=true", "POST", token=admin)
        rows = {x["id"]: x for x in all1.get("results", [])}
        check(
            "API：run-all → total 5 / passed 3 / failed 2（B、C 失败）",
            st == 200
            and all1.get("total") == 5
            and all1.get("passed") == 3
            and all1.get("failed") == 2
            and rows.get(b_id, {}).get("pass") is False
            and rows.get(c_id, {}).get("pass") is False
            and rows.get(a_id, {}).get("pass") is True,
            f"status={st} failed={all1.get('failed')}",
        )
        check(
            "API：失败行带 case id 与 actual（执行选中后「更新期望」来源字段齐备）",
            rows.get(b_id, {}).get("id") == b_id and rows.get(b_id, {}).get("actual") == [{"a": 1, "b": 2}, {"a": 3, "b": 4}],
            f"b_id={rows.get(b_id, {}).get('id')}",
        )
        # 基线：run-all 后每用例各有 1 条运行记录（后续增量以「+1」判定）
        hist_base = {cid: run_history_count(cid, admin) for cid in (a_id, b_id, c_id, d_id, e_id)}
        check("API：run-all 后 5 用例各有 1 条运行记录（基线）", all(v == 1 for v in hist_base.values()), f"base={hist_base}")

        # ---------- 3. UI 层：执行选中（N） ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.set_default_timeout(60000)
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(admin)})")
            page.goto(BASE + f"/#/flows/{flow_id}", timeout=120000)
            page.wait_for_selector('[data-testid="ribbon-testcases"]', timeout=60000)
            page.locator('[data-testid="ribbon-testcases"]').first.click()
            ok_panel = wait_for(page, f"[data-testid=testcases-run-{d_id}]", timeout=20)
            check("UI：用例面板打开（列表出现运行按钮）", ok_panel)

            # 未勾选 → 「执行选中」按钮隐藏（验收点 1）
            check(
                "UI：未勾选时「执行选中」按钮隐藏",
                page.locator("[data-testid=testcases-run-selected]").count() == 0,
            )

            # 勾选 B + D → 「执行选中（2）」出现（与批量删除共享选中态）
            page.locator(f"[data-testid=testcases-check-{b_id}]").click()
            page.locator(f"[data-testid=testcases-check-{d_id}]").click()
            page.wait_for_timeout(300)
            sel_txt = page.locator("[data-testid=testcases-run-selected]").inner_text() if page.locator("[data-testid=testcases-run-selected]").count() else ""
            del_txt = page.locator("[data-testid=testcases-batch-delete-btn]").inner_text()
            check(
                "UI：勾选 B+D → 「执行选中（2）」出现（批量删除（2）联动同选中态）",
                "执行选中（2）" in sel_txt and "（2）" in del_txt,
                f"run={sel_txt!r} del={del_txt!r}",
            )

            # 点击 → loading（执行中…）+ disabled 防连点（同 Run54-D 手法：同步 DOM click 恰派发一次）
            page.locator("[data-testid=testcases-run-selected]").evaluate("(el) => el.click()")
            ok_loading = False
            try:
                page.wait_for_selector("[data-testid=testcases-run-selected]:disabled", timeout=3000)
                ok_loading = True
            except Exception:
                pass
            loading_txt = page.locator("[data-testid=testcases-run-selected]").inner_text() if page.locator("[data-testid=testcases-run-selected]").count() else ""
            check("UI：点击后按钮 loading（执行中…）+ disabled 防连点", ok_loading and "执行中" in loading_txt, f"txt={loading_txt!r}")

            # 完成：toast + 按钮消失（load 清空选中）
            ok_toast = wait_for(page, '[role=status]:has-text("执行完成")', timeout=20)
            ok_gone = False
            deadline = time.time() + 20
            while time.time() < deadline and not ok_gone:
                try:
                    if page.locator("[data-testid=testcases-run-selected]").count() == 0:
                        ok_gone = True
                except Exception:
                    pass
                time.sleep(0.2)
            check("UI：执行完成 toast + 按钮消失（选中已清空）", ok_toast and ok_gone, f"toast={ok_toast} gone={ok_gone}")

            # 只跑了选中项：B/D 各 +1，A/C/E 不增
            h_after = {cid: run_history_count(cid, admin) for cid in (a_id, b_id, c_id, d_id, e_id)}
            check(
                "API：执行选中只跑 B/D（各 +1，A/C/E 不增）",
                h_after[b_id] == hist_base[b_id] + 1 and h_after[d_id] == hist_base[d_id] + 1
                and h_after[a_id] == hist_base[a_id] and h_after[c_id] == hist_base[c_id] and h_after[e_id] == hist_base[e_id],
                f"B {hist_base[b_id]}→{h_after[b_id]} D {hist_base[d_id]}→{h_after[d_id]} A/C/E={h_after[a_id]},{h_after[c_id]},{h_after[e_id]}",
            )

            # 汇总条更新：1 通过 / 1 失败 共 2 个（B 失败、D 通过）
            sum_txt = page.locator("[data-testid=testcases-runall-summary]").inner_text() if page.locator("[data-testid=testcases-runall-summary]").count() else ""
            check("UI：汇总条更新 1 通过 / 1 失败 共 2 个", "1 通过" in sum_txt and "1 失败" in sum_txt and "共 2 个" in sum_txt, f"sum={sum_txt!r}")

            # Run53-A 联动：失败行 B 带「更新期望」（执行选中带 actual）→ 采纳
            ok_baccept = wait_for(page, f"[data-testid=testcases-accept-{b_id}]", timeout=15)
            check("UI：执行选中后 B 失败行带「更新期望」（Run53-A 路径）", ok_baccept)
            page.locator(f"[data-testid=testcases-accept-{b_id}]").click()
            ok_bconfirm = wait_for(page, f"[data-testid=testcases-accept-row-{b_id}]", timeout=10)
            page.locator(f"[data-testid=testcases-accept-row-{b_id}]").click()
            ok_btoast = wait_for(page, '[role=status]:has-text("已用本次实际输出更新")', timeout=15)
            check("UI：采纳 B 期望成功 toast", ok_bconfirm and ok_btoast, f"confirm={ok_bconfirm} toast={ok_btoast}")

            # 与搜索/筛选叠加：搜索「B」→ 全选 → 执行选中（1）→ 只跑可见选中行
            page.locator("[data-testid=testcases-search]").fill("B")
            ok_bonly = wait_for(page, f"[data-testid=testcases-filter-count]:has-text('1 / 共 5 个')", timeout=10)
            page.locator("[data-testid=testcases-select-all]").click()
            page.wait_for_timeout(300)
            sel1_txt = page.locator("[data-testid=testcases-run-selected]").inner_text() if page.locator("[data-testid=testcases-run-selected]").count() else ""
            check("UI：搜索「B」全选 → 「执行选中（1）」（只执行可见选中行）", ok_bonly and "执行选中（1）" in sel1_txt, f"filter={ok_bonly} btn={sel1_txt!r}")
            page.locator("[data-testid=testcases-run-selected]").evaluate("(el) => el.click()")
            ok_toast2 = wait_for(page, '[role=status]:has-text("执行完成")', timeout=20)
            deadline = time.time() + 20
            while time.time() < deadline:
                try:
                    if page.locator("[data-testid=testcases-run-selected]").count() == 0:
                        break
                except Exception:
                    pass
                time.sleep(0.2)
            h_search = {cid: run_history_count(cid, admin) for cid in (a_id, b_id, c_id, d_id, e_id)}
            check(
                "API：筛选态执行选中只跑可见行（B +1，A/C/D/E 不增）",
                ok_toast2 and h_search[b_id] == h_after[b_id] + 1
                and h_search[a_id] == h_after[a_id] and h_search[c_id] == h_after[c_id]
                and h_search[d_id] == h_after[d_id] and h_search[e_id] == h_after[e_id],
                f"B {h_after[b_id]}→{h_search[b_id]} others={h_search[a_id]},{h_search[c_id]},{h_search[d_id]},{h_search[e_id]}",
            )
            # 清搜索 → 全量 5 行可见
            page.locator("[data-testid=testcases-search-clear]").click()
            ok_all5 = wait_for(page, f"[data-testid=testcases-run-{e_id}]", timeout=10)

            # 全选 → 执行选中（5）→ 全跑（等价部分回归）；B 已采纳期望 → 4 通过 / 1 失败
            page.locator("[data-testid=testcases-select-all]").click()
            page.wait_for_timeout(300)
            sel5_txt = page.locator("[data-testid=testcases-run-selected]").inner_text() if page.locator("[data-testid=testcases-run-selected]").count() else ""
            check("UI：全选 5 个 → 「执行选中（5）」（等价部分回归入口）", ok_all5 and "执行选中（5）" in sel5_txt, f"all5={ok_all5} btn={sel5_txt!r}")
            page.locator("[data-testid=testcases-run-selected]").evaluate("(el) => el.click()")
            ok_toast3 = wait_for(page, '[role=status]:has-text("执行完成")', timeout=25)
            sum2_txt = ""
            deadline = time.time() + 25
            while time.time() < deadline:
                try:
                    if page.locator("[data-testid=testcases-run-selected]").count() == 0:
                        sum2_txt = page.locator("[data-testid=testcases-runall-summary]").inner_text()
                        break
                except Exception:
                    pass
                time.sleep(0.2)
            h_all = {cid: run_history_count(cid, admin) for cid in (a_id, b_id, c_id, d_id, e_id)}
            check(
                "API：全选执行 → 5 个全跑（各 +1）",
                ok_toast3 and all(h_all[cid] == h_search[cid] + 1 for cid in (a_id, b_id, c_id, d_id, e_id)),
                f"h={h_all}",
            )
            check(
                "UI：汇总条 4 通过 / 1 失败（B 已采纳 → 等价部分回归）",
                "4 通过" in sum2_txt and "1 失败" in sum2_txt and "共 5 个" in sum2_txt,
                f"sum={sum2_txt!r}",
            )

            # 采纳 C → 全选再执行 → 全绿：汇总 5 通过 / 0 失败，「重跑失败」按钮消失
            ok_caccept = wait_for(page, f"[data-testid=testcases-accept-{c_id}]", timeout=15)
            check("UI：全选执行后 C 失败行带「更新期望」", ok_caccept)
            page.locator(f"[data-testid=testcases-accept-{c_id}]").click()
            ok_cconfirm = wait_for(page, f"[data-testid=testcases-accept-row-{c_id}]", timeout=10)
            page.locator(f"[data-testid=testcases-accept-row-{c_id}]").click()
            ok_ctoast = wait_for(page, '[role=status]:has-text("已用本次实际输出更新")', timeout=15)
            page.wait_for_timeout(600)
            page.locator("[data-testid=testcases-select-all]").click()
            page.wait_for_timeout(300)
            page.locator("[data-testid=testcases-run-selected]").evaluate("(el) => el.click()")
            ok_final = wait_for(page, '[role=status]:has-text("执行完成")', timeout=25)
            sum_final = ""
            rerun_gone = False
            deadline = time.time() + 25
            while time.time() < deadline:
                try:
                    if page.locator("[data-testid=testcases-run-selected]").count() == 0:
                        sum_final = page.locator("[data-testid=testcases-runall-summary]").inner_text()
                        if page.locator("[data-testid=testcases-rerun-failed]").count() == 0:
                            rerun_gone = True
                        break
                except Exception:
                    pass
                time.sleep(0.2)
            check(
                "UI：全绿后汇总 5 通过 / 0 失败，「重跑失败」按钮消失",
                ok_final and ok_cconfirm and ok_ctoast and "5 通过" in sum_final and "0 失败" in sum_final and rerun_gone,
                f"sum={sum_final!r} rerun_gone={rerun_gone}",
            )
            # 通过行不再渲染「更新期望」（acceptedIds + pass=true 双条件）
            ok_baccept_gone = page.locator(f"[data-testid=testcases-accept-{b_id}]").count() == 0
            check("UI：B（已采纳且通过）不再显示「更新期望」", ok_baccept_gone)

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            if page_errors or js_errors:
                print(f"  [dbg] UI 期间 js={js_errors[:4]} page={page_errors[:4]}", flush=True)
            browser.close()

        # ---------- 5. 清理冒烟数据（流程） + 结束零残留复核 ----------
        if flow_id:
            api(f"/api/flows/{flow_id}", "DELETE", token=admin)
            api(f"/api/flows/{flow_id}/permanent", "DELETE", token=admin)
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        for p in (db_path,):
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass
        time.sleep(0.5)
        residue = [port for port in PORTS if subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True).stdout.strip()]
        db_left = any(
            p.with_name(p.name + s).exists()
            for p in (db_path,)
            for s in ("", "-wal", "-shm")
        )
        cfg_left = preview_cfg.exists()
        check("结束零残留（无监听 / 临时库含 wal/shm / preview 配置）", not residue and not db_left and not cfg_left)

        # ---------- 6. 汇总 ----------
        print(f"{PREFIX}：PASS {len(passed)} / FAIL {len(failed)}")
        for name in failed:
            print(f"  FAILED: {name}")
        if failed:
            sys.exit(1)
    finally:
        _kill_ports()
        try:
            preview_cfg.unlink()
        except FileNotFoundError:
            pass
        for p in (db_path,):
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    main()
