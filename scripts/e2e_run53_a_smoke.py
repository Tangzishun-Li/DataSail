#!/usr/bin/env python3
"""Run53-A E2E 冒烟：测试用例「采纳本次运行结果为期望」——回归失败后一键更新期望。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5381/8131，可用环境变量 E2E53A_API_PORT / E2E53A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run53_a_smoke.py

覆盖（对照验收清单，断言 23）：
1) API 层（accept-actual 契约）：
   - run?include_actual=true 响应带 actual（实际记录列表）；
   - run-all?include_actual=true 每行带 actual；
   - accept-actual 成功 → {updated:true, expected:{records,count}}，格式与
     _compare 期望一致（重跑 PASS 闭环）；
   - 从未运行 → 409；越权（他人用例）→ 404；未登录 → 401；
2) UI 层（FlowEditorPage 用例面板）：
   - 单用例「运行」失败 → 「运行结果」区出现「更新期望（采用本次实际输出）」；
   - 点击 → 二次确认（确认覆盖期望）→ toast 成功 → 用例列表期望行数刷新；
   - 再运行 → PASS（按钮消失）；
   - 一键回归：失败行带「更新期望」内联按钮，采纳后重跑全绿；
3) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置）。

服务自管模式照 scripts/e2e_run52_a_smoke.py（同端口约定 5381/8131）。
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
API_PORT = int(os.environ.get("E2E53A_API_PORT", "5381"))
WEB_PORT = int(os.environ.get("E2E53A_WEB_PORT", "8131"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run53A采纳期望冒烟"
FLOW_NAME_PREFIX = "Run53A流程"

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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run53a_{stamp}.db")       # 后端应用库（隔离）
    preview_cfg = ROOT / "frontend" / "d53a-preview.config.ts"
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
        env["DATASAIL_JWT_SECRET"] = f"run53a-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 管理员登录 + 建流程 + 存两个用例（期望故意写错） ----------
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

        # 用例 A：期望 1 行（实际 2 行 → 必失败）
        st, case_a = api(
            f"/api/flows/{flow_id}/testcases", "POST",
            {"name": "A-错误期望", "params": {}, "expected": {"records": [{"a": 1, "b": 2}], "count": 1}},
            admin,
        )
        check("API 存用例 A（期望 1 行，实际将 2 行）", st == 201 and case_a.get("id"), f"status={st}")
        # 用例 B：期望 2 行但值错（第 1 行 b=99 → 必失败）
        st, case_b = api(
            f"/api/flows/{flow_id}/testcases", "POST",
            {"name": "B-值不符", "params": {}, "expected": {"records": [{"a": 1, "b": 99}, {"a": 3, "b": 4}], "count": 2}},
            admin,
        )
        check("API 存用例 B（第 1 行 b 值错）", st == 201 and case_b.get("id"), f"status={st}")
        a_id, b_id = case_a.get("id"), case_b.get("id")

        # ---------- 2. API 层：include_actual / accept-actual 契约 ----------
        st, run1 = api(f"/api/testcases/{a_id}/run?include_actual=true", "POST", token=admin)
        check(
            "API：run?include_actual=true 带 actual（实际 2 行记录）",
            st == 200 and run1.get("pass") is False and run1.get("actual") == [{"a": 1, "b": 2}, {"a": 3, "b": 4}],
            f"status={st}",
        )

        st, acc = api(f"/api/testcases/{a_id}/accept-actual", "POST", token=admin)
        check(
            "API：accept-actual → {updated, expected:{records,count}}",
            st == 200 and acc.get("updated") is True and acc.get("expected") == {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2},
            f"status={st}",
        )
        # 采纳后重跑 → PASS（闭环）
        st, run2 = api(f"/api/testcases/{a_id}/run", "POST", token=admin)
        check("API：采纳后重跑 PASS（闭环）", st == 200 and run2.get("pass") is True, f"status={st} pass={run2.get('pass')}")

        # 从未运行的新用例 → 409
        st, c3 = api(
            f"/api/flows/{flow_id}/testcases", "POST",
            {"name": "C-从不运行", "params": {}, "expected": {"records": [], "count": 0}},
            admin,
        )
        st, acc409 = api(f"/api/testcases/{c3.get('id')}/accept-actual", "POST", token=admin)
        check("API：从未运行 accept-actual → 409 中文 detail", st == 409 and "没有可采纳" in str(acc409.get("detail", "")), f"status={st}")
        # C 仅用于 409 演示，删掉避免后续 run-all 全绿断言被它干扰
        api(f"/api/testcases/{c3.get('id')}", "DELETE", token=admin)

        # 未登录 401；越权 404
        st, _ = api(f"/api/testcases/{a_id}/accept-actual", "POST")
        check("API：未登录 accept-actual → 401", st == 401, f"status={st}")
        api("/api/users", "POST", {"username": "alice53a", "password": "pw123456"}, admin)
        st, login2 = api("/api/auth/login", "POST", {"username": "alice53a", "password": "pw123456"})
        alice = login2.get("access_token", "")
        st, _ = api(f"/api/testcases/{a_id}/accept-actual", "POST", token=alice)
        check("API：越权（他人用例）accept-actual → 404", st == 404 and bool(alice), f"status={st}")

        # run-all?include_actual=true：每行带 actual
        st, all1 = api(f"/api/flows/{flow_id}/testcases/run-all?include_actual=true", "POST", token=admin)
        rows = {x["id"]: x for x in all1.get("results", [])}
        check(
            "API：run-all?include_actual=true 每行带 actual（A 通过 B 失败）",
            st == 200
            and rows.get(a_id, {}).get("pass") is True
            and rows.get(b_id, {}).get("pass") is False
            and rows.get(b_id, {}).get("actual") == [{"a": 1, "b": 2}, {"a": 3, "b": 4}],
            f"status={st}",
        )

        # ---------- 3. UI 层：单用例运行失败 → 更新期望 → 再运行 PASS ----------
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
            # 用例面板打开，等待列表加载（用例 B 行可见即列表就绪）
            ok_panel = wait_for(page, f"[data-testid=testcases-run-{b_id}]", timeout=20)
            check("UI：用例面板打开（列表出现运行按钮）", ok_panel)

            # 单用例运行 A（期望已在上一步 API 采纳 → 当前应 PASS；用 B 演示失败闭环）
            page.locator(f"[data-testid=testcases-run-{b_id}]").click()
            ok_res = wait_for(page, "[data-testid=testcases-lastrun-result]", timeout=20)
            res_txt = page.locator("[data-testid=testcases-lastrun-result]").inner_text() if page.locator("[data-testid=testcases-lastrun-result]").count() else ""
            btn_accept = page.locator("[data-testid=testcases-accept-single]")
            check(
                "UI：运行 B 失败 → 运行结果区出现 +「更新期望（采用本次实际输出）」",
                ok_res and "✗" in res_txt and btn_accept.count() == 1 and "更新期望" in res_txt,
                f"txt={res_txt[:80]!r}",
            )

            # 二次确认：点击「更新期望」→ 出现「确认覆盖期望」
            btn_accept.click()
            ok_confirm = wait_for(page, "[data-testid=testcases-accept-confirm]", timeout=10)
            confirm_txt = page.locator("[data-testid=testcases-accept-confirm]").inner_text() if ok_confirm else ""
            check("UI：点击更新期望 → 二次确认（确认覆盖期望）", ok_confirm and "确认" in confirm_txt, f"confirm={confirm_txt!r}")

            # 确认 → toast 成功 → 按钮消失（采纳后隐藏）
            page.locator("[data-testid=testcases-accept-confirm]").click()
            ok_toast = wait_for(page, '[role=status]:has-text("已用本次实际输出更新")', timeout=15)
            toast_txt = page.locator('[role=status]:has-text("已用本次实际输出更新")').first.inner_text() if ok_toast else ""
            check("UI：确认 → toast 成功（已用本次实际输出更新…）", ok_toast and "已用本次实际输出更新" in toast_txt, f"toast={toast_txt[:60]!r}")
            page.wait_for_timeout(500)
            check("UI：采纳后「更新期望」按钮消失", page.locator("[data-testid=testcases-accept-single]").count() == 0)

            # 再运行 B → PASS（闭环），按钮不出现
            page.locator(f"[data-testid=testcases-run-{b_id}]").click()
            ok_repass = wait_for(page, "[data-testid=testcases-lastrun-result]:has-text('✓')", timeout=20)
            res_txt2 = page.locator("[data-testid=testcases-lastrun-result]").inner_text() if page.locator("[data-testid=testcases-lastrun-result]").count() else ""
            check(
                "UI：再运行 B → PASS（运行结果区 ✓，更新期望按钮消失）",
                ok_repass and page.locator("[data-testid=testcases-accept-single]").count() == 0,
                f"txt={res_txt2[:60]!r}",
            )

            # ---------- 4. UI 层：一键回归失败行「更新期望」内联按钮 → 采纳 → 全绿 ----------
            # 再造一个失败用例 D（期望行数错），回归时失败行应带按钮
            st, c_d = api(
                f"/api/flows/{flow_id}/testcases", "POST",
                {"name": "D-行数错", "params": {}, "expected": {"records": [{"a": 1, "b": 2}], "count": 1}},
                admin,
            )
            d_id = c_d.get("id")
            # 面板列表不会自动感知 API 侧新用例：跑一次 A（通过）触发 load() 刷新列表
            page.locator(f"[data-testid=testcases-run-{a_id}]").click()
            ok_drow = wait_for(page, f"[data-testid=testcases-run-{d_id}]", timeout=15)
            check("UI：跑 A 刷新列表后 D 行出现", ok_drow)
            page.locator("[data-testid=testcases-runall-btn]").click()
            ok_drow = wait_for(page, f"[data-testid=testcases-accept-{d_id}]", timeout=20)
            d_btn = page.locator(f"[data-testid=testcases-accept-{d_id}]")
            check("UI：一键回归 → 失败行（D）带「更新期望」内联按钮", ok_drow and d_btn.count() == 1, f"btn={d_btn.count()}")

            # 内联二次确认 → 采纳 → toast
            d_btn.click()
            ok_dconfirm = wait_for(page, f"[data-testid=testcases-accept-row-{d_id}]", timeout=10)
            page.locator(f"[data-testid=testcases-accept-row-{d_id}]").click()
            ok_dtoast = wait_for(page, '[role=status]:has-text("已用本次实际输出更新")', timeout=15)
            check("UI：回归失败行 → 内联确认 → 采纳成功 toast", ok_dconfirm and ok_dtoast, f"confirm={ok_dconfirm} toast={ok_dtoast}")
            page.wait_for_timeout(500)

            # 再回归 → 全绿（A/B/D 均通过）
            page.locator("[data-testid=testcases-runall-btn]").click()
            ok_allgreen = wait_for(page, '[role=status]:has-text("回归完成：3/3 通过")', timeout=20)
            check("UI：采纳后再次一键回归 → 3/3 全绿", ok_allgreen)
            # 失败行按钮全部消失（3 行均通过，无 accept 按钮）
            page.wait_for_timeout(600)
            check("UI：全绿后无「更新期望」按钮残留", page.locator("[data-testid^=testcases-accept-]").count() == 0)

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
