#!/usr/bin/env python3
"""Run54-D E2E 冒烟：测试用例「回归失败项一键重跑」——runAll 失败后汇总条一键重跑。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5384/8134，可用环境变量 E2E54D_API_PORT / E2E54D_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run54_d_smoke.py

覆盖（对照验收清单，断言 24）：
1) API 层（run-all 契约基线）：
   - 建流程 + 4 用例（A/D 期望正确 → 必过，B 值错 / C 行数错 → 必挂）；
   - run-all → total 4 / failed 2（B、C 为失败项，results 每行带 case id）；
   - 运行历史接口可核对重跑前后各用例 run 记录条数（后端 run 记录 +2）。
2) UI 层（FlowEditorPage 用例面板回归汇总条）：
   - 失败 2 项时汇总条旁出现「重跑失败 2 项」按钮（testcases-rerun-failed）；
   - 点击 → 按钮 loading（重跑中…）+ disabled 防连点；
   - 重跑完成：失败项仍失败 → 按钮恢复「重跑失败 2 项」（再次失败仍可用）；
   - 后端 B/C 各 +1 运行记录（合计 +2）；
   - 重跑后失败行仍带「更新期望」内联按钮（Run53-A 联动）→ 采纳 B 期望；
   - 再点重跑 → B 过 C 挂 → 汇总条合并更新为「重跑失败 1 项」；
   - 采纳 C 期望 → 最终重跑 → 4 通过 / 0 失败，汇总条更新、按钮消失。
3) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置）。

服务自管模式照 scripts/e2e_run53_a_smoke.py（端口约定换 5384/8134）。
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
API_PORT = int(os.environ.get("E2E54D_API_PORT", "5384"))
WEB_PORT = int(os.environ.get("E2E54D_WEB_PORT", "8134"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run54D重跑失败项冒烟"
FLOW_NAME_PREFIX = "Run54D流程"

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
    db_path = Path(f"/tmp/datasail_run54_d_{stamp}.db")       # 后端应用库（隔离）
    preview_cfg = ROOT / "frontend" / "d54d-preview.config.ts"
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
        env["DATASAIL_JWT_SECRET"] = f"run54d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 管理员登录 + 建流程 + 存 4 个用例（B/C 期望故意写错） ----------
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
        a_id, b_id, c_id, d_id = c_a.get("id"), c_b.get("id"), c_c.get("id"), c_d.get("id")

        # ---------- 2. API 层：run-all 基线（2 失败，results 带 case id） ----------
        st, all1 = api(f"/api/flows/{flow_id}/testcases/run-all?include_actual=true", "POST", token=admin)
        rows = {x["id"]: x for x in all1.get("results", [])}
        check(
            "API：run-all → total 4 / passed 2 / failed 2（B、C 失败）",
            st == 200
            and all1.get("total") == 4
            and all1.get("passed") == 2
            and all1.get("failed") == 2
            and rows.get(b_id, {}).get("pass") is False
            and rows.get(c_id, {}).get("pass") is False
            and rows.get(a_id, {}).get("pass") is True,
            f"status={st} failed={all1.get('failed')}",
        )
        # 失败项行内带 case id（前端据此逐条重跑）
        check(
            "API：失败行带 case id 与 actual（重跑来源字段齐备）",
            rows.get(b_id, {}).get("id") == b_id and rows.get(b_id, {}).get("actual") == [{"a": 1, "b": 2}, {"a": 3, "b": 4}],
            f"b_id={rows.get(b_id, {}).get('id')}",
        )
        b_hist0, c_hist0 = run_history_count(b_id, admin), run_history_count(c_id, admin)
        check("API：run-all 后 B/C 各有 1 条运行记录（API 层基线）", b_hist0 == 1 and c_hist0 == 1, f"B={b_hist0} C={c_hist0}")

        # ---------- 3. UI 层：一键重跑失败项 ----------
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

            # 一键回归 → 汇总条 2 失败 + 「重跑失败 2 项」按钮
            page.locator("[data-testid=testcases-runall-btn]").click()
            ok_btn = wait_for(page, "[data-testid=testcases-rerun-failed]", timeout=20)
            btn_txt = page.locator("[data-testid=testcases-rerun-failed]").inner_text() if ok_btn else ""
            check("UI：失败 2 项 → 汇总条旁出现「重跑失败 2 项」", ok_btn and "重跑失败 2 项" in btn_txt, f"btn={btn_txt!r}")
            # 重跑基线：UI 一键回归已再跑一轮（每用例 +1），此后点击重跑应恰好每项再 +1
            b_hist1, c_hist1 = run_history_count(b_id, admin), run_history_count(c_id, admin)
            check("UI：一键回归后 B/C 各 +1（重跑基线就位）", b_hist1 == b_hist0 + 1 and c_hist1 == c_hist0 + 1, f"B={b_hist0}→{b_hist1} C={c_hist0}→{c_hist1}")

            # 点击重跑 → loading（重跑中…）且 disabled 防连点
            # el.click()：重跑期间按钮会被 React 重建为 disabled（重跑中…），Playwright
            # 输入管线在元素中途替换时会等待其重新可点并重试（测试假象，真用户连点会被
            # disabled 挡住）；同步 DOM click 恰好派发一次，重跑批也恰好执行一次。
            page.locator("[data-testid=testcases-rerun-failed]").evaluate("(el) => el.click()")
            ok_loading = False
            try:
                page.wait_for_selector("[data-testid=testcases-rerun-failed]:disabled", timeout=3000)
                ok_loading = True
            except Exception:
                pass
            loading_txt = page.locator("[data-testid=testcases-rerun-failed]").inner_text() if page.locator("[data-testid=testcases-rerun-failed]").count() else ""
            check("UI：点击后按钮 loading（重跑中…）+ disabled 防连点", ok_loading and "重跑中" in loading_txt, f"txt={loading_txt!r}")

            # 重跑完成：仍失败 → 按钮恢复「重跑失败 2 项」（再次失败仍可用）
            ok_again = wait_for(page, "[data-testid=testcases-rerun-failed]:not([disabled])", timeout=20)
            again_txt = page.locator("[data-testid=testcases-rerun-failed]").inner_text() if ok_again else ""
            check("UI：重跑后仍失败 → 按钮恢复且可用（再次失败仍可重跑）", ok_again and "重跑失败 2 项" in again_txt, f"btn={again_txt!r}")

            # 后端 run 记录：重跑恰好每项 +1（B/C 合计 +2）
            b_hist2, c_hist2 = run_history_count(b_id, admin), run_history_count(c_id, admin)
            check("API：一键重跑后 B/C 各 +1 运行记录（合计 +2）", b_hist2 == b_hist1 + 1 and c_hist2 == c_hist1 + 1, f"B={b_hist1}→{b_hist2} C={c_hist1}→{c_hist2}")

            # Run53-A 联动：重跑后失败行仍可「更新期望」→ 采纳 B
            ok_baccept = wait_for(page, f"[data-testid=testcases-accept-{b_id}]", timeout=15)
            check("UI：重跑后 B 失败行仍带「更新期望」（Run53-A 联动）", ok_baccept)
            page.locator(f"[data-testid=testcases-accept-{b_id}]").click()
            ok_bconfirm = wait_for(page, f"[data-testid=testcases-accept-row-{b_id}]", timeout=10)
            page.locator(f"[data-testid=testcases-accept-row-{b_id}]").click()
            ok_btoast = wait_for(page, '[role=status]:has-text("已用本次实际输出更新")', timeout=15)
            check("UI：采纳 B 期望成功 toast", ok_bconfirm and ok_btoast, f"confirm={ok_bconfirm} toast={ok_btoast}")

            # 再重跑 → B 过 C 挂 → 汇总条合并更新为「重跑失败 1 项」
            page.wait_for_timeout(600)
            page.locator("[data-testid=testcases-rerun-failed]").evaluate("(el) => el.click()")
            ok_one = wait_for(page, "[data-testid=testcases-rerun-failed]:not([disabled])", timeout=20)
            one_txt = page.locator("[data-testid=testcases-rerun-failed]").inner_text() if ok_one else ""
            check("UI：采纳 B 后再重跑 → 按钮变「重跑失败 1 项」（汇总合并更新）", ok_one and "重跑失败 1 项" in one_txt, f"btn={one_txt!r}")
            sum_txt = page.locator("[data-testid=testcases-runall-summary]").inner_text() if page.locator("[data-testid=testcases-runall-summary]").count() else ""
            check("UI：汇总条同步 3 通过 / 1 失败", "3 通过" in sum_txt and "1 失败" in sum_txt, f"sum={sum_txt!r}")

            # 采纳 C → 最终重跑 → 全绿：按钮消失、汇总条 4 通过 / 0 失败
            ok_caccept = wait_for(page, f"[data-testid=testcases-accept-{c_id}]", timeout=15)
            check("UI：重跑后 C 失败行仍带「更新期望」", ok_caccept)
            page.locator(f"[data-testid=testcases-accept-{c_id}]").click()
            ok_cconfirm = wait_for(page, f"[data-testid=testcases-accept-row-{c_id}]", timeout=10)
            page.locator(f"[data-testid=testcases-accept-row-{c_id}]").click()
            ok_ctoast = wait_for(page, '[role=status]:has-text("已用本次实际输出更新")', timeout=15)
            check("UI：采纳 C 期望成功 toast", ok_cconfirm and ok_ctoast, f"confirm={ok_cconfirm} toast={ok_ctoast}")
            page.wait_for_timeout(600)
            page.locator("[data-testid=testcases-rerun-failed]").evaluate("(el) => el.click()")
            # 全部通过：按钮消失（条件渲染 result.failed > 0）
            ok_gone = False
            deadline = time.time() + 20
            while time.time() < deadline and not ok_gone:
                try:
                    if page.locator("[data-testid=testcases-rerun-failed]").count() == 0:
                        ok_gone = True
                except Exception:
                    pass
                time.sleep(0.2)
            sum_final = page.locator("[data-testid=testcases-runall-summary]").inner_text() if page.locator("[data-testid=testcases-runall-summary]").count() else ""
            check(
                "UI：全绿后汇总条更新且「重跑失败」按钮消失",
                ok_gone and "4 通过" in sum_final and "0 失败" in sum_final,
                f"sum={sum_final!r}",
            )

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
