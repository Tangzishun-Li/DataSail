#!/usr/bin/env python3
"""Run54-B E2E 冒烟：测试用例「编辑」入口——改名/改参数/改期望（PATCH /api/testcases/{id}）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5382/8132，可用环境变量 E2E54B_API_PORT / E2E54B_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \
    scripts/e2e_run54_b_smoke.py

覆盖（对照验收清单，断言 24）：
1) UI 层（FlowEditorPage TestCasesDialog 行内「编辑」按钮）：
   - 行内编辑按钮出现（data-testid=testcases-edit-{id}）；
   - 弹窗打开：名称预填 / 参数 JSON 预填 / 期望 JSON 预填（null 期望显示为空）；
   - 改名保存 → toast 成功 → 列表刷新显示新名；
   - 改参数保存 → 行内参数列更新；改期望保存 → 「期望行数」列更新；
   - 非法参数 JSON / 非法期望 JSON → 拦截提示（弹窗不关）；
   - 空期望保存 = 清空期望（行内显示「—」，API expected=null）；
   - 取消不落库（改完名点取消 → API 名称未变）；
2) 数据完整性：编辑不改 last_pass/last_run_at（先运行→绿徽标，改名保存后
   API 断言两字段原值保留 + 行内徽标仍在）；
3) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置）。

服务自管模式照 scripts/e2e_run53_a_smoke.py（端口约定 5382/8132）。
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
API_PORT = int(os.environ.get("E2E54B_API_PORT", "5382"))
WEB_PORT = int(os.environ.get("E2E54B_WEB_PORT", "8132"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run54B编辑用例冒烟"
FLOW_NAME_PREFIX = "Run54B流程"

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


def wait_gone(page, sel: str, timeout: float = 10.0) -> bool:
    """轮询等待选择器消失（弹窗关闭等）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if page.locator(sel).count() == 0:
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
    db_path = Path(f"/tmp/datasail_run54_b_{stamp}.db")   # 后端应用库（隔离）
    preview_cfg = ROOT / "frontend" / "d54b-preview.config.ts"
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
        env["DATASAIL_JWT_SECRET"] = f"run54b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 管理员登录 + 建流程 + 存用例 E1（期望与实际一致 → 运行应 PASS） ----------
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

        # 用例 E1：期望与常量节点实际输出一致（2 行）→ 运行应 PASS
        st, c1 = api(
            f"/api/flows/{flow_id}/testcases", "POST",
            {"name": "E1-默认参数", "params": {"city": "广州"},
             "expected": {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}},
            admin,
        )
        check("API 存用例 E1（参数 city=广州，期望 2 行）", st == 201 and c1.get("id"), f"status={st}")
        e1 = c1.get("id")

        def list_cases() -> dict:
            st, rows = api(f"/api/flows/{flow_id}/testcases", token=admin)
            return {r["id"]: r for r in rows} if st == 200 else {}

        # ---------- 2. UI 层：行内「编辑」按钮 + 编辑弹窗打开预填 ----------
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
            ok_edit = wait_for(page, f"[data-testid=testcases-edit-{e1}]", timeout=20)
            check("UI：用例面板打开（行内出现「编辑」按钮）", ok_edit)

            row = f"tr:has([data-testid=testcases-edit-{e1}])"
            # 编辑弹窗打开：名称/参数/期望预填
            page.locator(f"[data-testid=testcases-edit-{e1}]").click()
            ok_name = wait_for(page, "[data-testid=testcases-edit-name]", timeout=10)
            name_val = page.locator("[data-testid=testcases-edit-name]").input_value() if ok_name else ""
            params_val = page.locator("[data-testid=testcases-edit-params]").input_value() if ok_name else ""
            expected_val = page.locator("[data-testid=testcases-edit-expected]").input_value() if ok_name else ""
            check(
                "UI：编辑弹窗打开（名称预填 E1-默认参数）",
                ok_name and name_val == "E1-默认参数",
                f"name={name_val!r}",
            )
            check(
                "UI：参数/期望 JSON 预填（city=广州 + records 2 行）",
                ok_name and '"city"' in params_val and '"广州"' in params_val and '"records"' in expected_val and '"count": 2' in expected_val,
                f"params={params_val[:40]!r} expected={expected_val[:40]!r}",
            )

            # 改名保存 → toast 成功 → 弹窗关闭 → 列表刷新显示新名
            page.locator("[data-testid=testcases-edit-name]").fill("E1-改名后")
            page.locator("[data-testid=testcases-edit-save]").click()
            ok_toast = wait_for(page, '[role=status]:has-text("已更新用例")', timeout=15)
            ok_closed = wait_gone(page, "[data-testid=testcases-edit-name]", timeout=8)
            ok_newname = wait_for(page, f"{row} td:nth-child(2):has-text('E1-改名后')", timeout=15)
            rows_now = list_cases()
            api_name_ok = rows_now.get(e1, {}).get("name") == "E1-改名后"
            check("UI：改名保存 → toast 成功 + 弹窗关闭 + 列表刷新显示新名", ok_toast and ok_closed and ok_newname)
            check("API：PATCH 后 name 已改为 E1-改名后", api_name_ok, f"name={rows_now.get(e1, {}).get('name')!r}")

            # ---------- 3. 编辑不改 last_pass/last_run_at ----------
            # 先运行 E1（期望与实一致 → PASS 绿徽标），记下 last_pass/last_run_at
            page.locator(f"[data-testid=testcases-run-{e1}]").click()
            ok_res = wait_for(page, "[data-testid=testcases-lastrun-result]:has-text('✓')", timeout=20)
            page.wait_for_timeout(800)  # 等 load() 完成徽标刷新
            before = list_cases().get(e1, {})
            badge_txt = page.locator(f"{row} td:nth-child(5)").inner_text() if page.locator(f"{row}").count() else ""
            check("UI：运行 E1 → PASS（行内绿徽标「通过」）", ok_res and "通过" in badge_txt, f"badge={badge_txt[:30]!r}")
            # 再编辑改名保存
            page.locator(f"[data-testid=testcases-edit-{e1}]").click()
            wait_for(page, "[data-testid=testcases-edit-name]", timeout=10)
            page.locator("[data-testid=testcases-edit-name]").fill("E1-改名又改")
            page.locator("[data-testid=testcases-edit-save]").click()
            wait_for(page, '[role=status]:has-text("已更新用例")', timeout=15)
            page.wait_for_timeout(800)
            after = list_cases().get(e1, {})
            kept = before.get("last_pass") == after.get("last_pass") and before.get("last_run_at") == after.get("last_run_at")
            badge_txt2 = page.locator(f"{row} td:nth-child(5)").inner_text() if page.locator(f"{row}").count() else ""
            check(
                "UI+API：编辑改名后 last_pass/last_run_at 保留（结果记录不被重置）",
                kept and "通过" in badge_txt2 and after.get("name") == "E1-改名又改",
                f"pass={after.get('last_pass')} run_at={after.get('last_run_at')}",
            )

            # ---------- 4. 改参数保存 → 行内参数列更新 ----------
            page.locator(f"[data-testid=testcases-edit-{e1}]").click()
            wait_for(page, "[data-testid=testcases-edit-params]", timeout=10)
            page.locator("[data-testid=testcases-edit-params]").fill(json.dumps({"city": "上海", "limit": 5}, ensure_ascii=False, indent=2))
            page.locator("[data-testid=testcases-edit-save]").click()
            ok_toast2 = wait_for(page, '[role=status]:has-text("已更新用例")', timeout=15)
            page.wait_for_timeout(800)
            params_cell = page.locator(f"{row} td:nth-child(3)").inner_text() if page.locator(f"{row}").count() else ""
            rows_now = list_cases()
            check(
                "UI：改参数保存 → 行内参数列更新（city, limit 键）",
                ok_toast2 and "city" in params_cell and "limit" in params_cell,
                f"cell={params_cell[:40]!r}",
            )
            check(
                "API：params 已更新为 {city:上海, limit:5}",
                rows_now.get(e1, {}).get("params") == {"city": "上海", "limit": 5},
                f"params={rows_now.get(e1, {}).get('params')!r}",
            )

            # ---------- 5. 改期望保存 → 「期望行数」列更新 ----------
            page.locator(f"[data-testid=testcases-edit-{e1}]").click()
            wait_for(page, "[data-testid=testcases-edit-expected]", timeout=10)
            page.locator("[data-testid=testcases-edit-expected]").fill(json.dumps({"records": [{"a": 1, "b": 2}], "count": 1}, ensure_ascii=False, indent=2))
            page.locator("[data-testid=testcases-edit-save]").click()
            wait_for(page, '[role=status]:has-text("已更新用例")', timeout=15)
            page.wait_for_timeout(800)
            exp_cell = page.locator(f"{row} td:nth-child(4)").inner_text() if page.locator(f"{row}").count() else ""
            rows_now = list_cases()
            check(
                "UI：改期望保存 → 「期望行数」列更新为 1",
                exp_cell.strip() == "1",
                f"cell={exp_cell!r}",
            )
            check(
                "API：expected 已更新为 1 行记录",
                rows_now.get(e1, {}).get("expected", {}).get("count") == 1,
                f"expected={str(rows_now.get(e1, {}).get('expected'))[:60]!r}",
            )

            # ---------- 6. 非法 JSON 被拦截提示（弹窗不关） ----------
            page.locator(f"[data-testid=testcases-edit-{e1}]").click()
            wait_for(page, "[data-testid=testcases-edit-params]", timeout=10)
            page.locator("[data-testid=testcases-edit-params]").fill('{"city": "上海", ')
            page.locator("[data-testid=testcases-edit-save]").click()
            ok_err = wait_for(page, "[data-testid=testcases-edit-err]:has-text('参数 JSON 解析失败')", timeout=10)
            still_open = page.locator("[data-testid=testcases-edit-params]").count() == 1
            check("UI：非法参数 JSON → 拦截提示（参数 JSON 解析失败），弹窗未关", ok_err and still_open, f"err={ok_err}")
            page.locator("[data-testid=testcases-edit-cancel]").click()
            wait_for(page, "[data-testid=testcases-edit-params]", timeout=8) is False

            page.locator(f"[data-testid=testcases-edit-{e1}]").click()
            wait_for(page, "[data-testid=testcases-edit-expected]", timeout=10)
            page.locator("[data-testid=testcases-edit-expected]").fill('[{"a": 1},')
            page.locator("[data-testid=testcases-edit-save]").click()
            ok_err2 = wait_for(page, "[data-testid=testcases-edit-err]:has-text('期望 JSON 解析失败')", timeout=10)
            check("UI：非法期望 JSON → 拦截提示（期望 JSON 解析失败）", ok_err2, f"err={ok_err2}")
            page.locator("[data-testid=testcases-edit-cancel]").click()

            # ---------- 7. 空期望保存 = 清空期望（行内「—」+ API expected=null） ----------
            page.locator(f"[data-testid=testcases-edit-{e1}]").click()
            wait_for(page, "[data-testid=testcases-edit-expected]", timeout=10)
            page.locator("[data-testid=testcases-edit-expected]").fill("")
            page.locator("[data-testid=testcases-edit-save]").click()
            wait_for(page, '[role=status]:has-text("已更新用例")', timeout=15)
            page.wait_for_timeout(800)
            exp_cell2 = page.locator(f"{row} td:nth-child(4)").inner_text() if page.locator(f"{row}").count() else ""
            rows_now = list_cases()
            check("UI：清空期望保存 → 「期望行数」列显示 —（无期望）", exp_cell2.strip() == "—", f"cell={exp_cell2!r}")
            check("API：expected == null 落库（留空=清空期望）", rows_now.get(e1, {}).get("expected") is None, f"expected={rows_now.get(e1, {}).get('expected')!r}")

            # ---------- 8. 编辑弹窗取消不落库 ----------
            page.locator(f"[data-testid=testcases-edit-{e1}]").click()
            wait_for(page, "[data-testid=testcases-edit-name]", timeout=10)
            page.locator("[data-testid=testcases-edit-name]").fill("E1-应被取消")
            page.locator("[data-testid=testcases-edit-cancel]").click()
            page.wait_for_timeout(500)
            rows_now = list_cases()
            check(
                "UI+API：编辑弹窗取消不落库（名称保持 E1-改名又改）",
                page.locator("[data-testid=testcases-edit-name]").count() == 0 and rows_now.get(e1, {}).get("name") == "E1-改名又改",
                f"name={rows_now.get(e1, {}).get('name')!r}",
            )

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            if page_errors or js_errors:
                print(f"  [dbg] UI 期间 js={js_errors[:4]} page={page_errors[:4]}", flush=True)
            browser.close()

        # ---------- 9. 清理冒烟数据（流程） + 结束零残留复核 ----------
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

        # ---------- 10. 汇总 ----------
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
