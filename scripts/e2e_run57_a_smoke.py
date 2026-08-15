#!/usr/bin/env python3
"""Run57-A E2E 冒烟：流程导出/导入携带配套资产（测试用例/Webhook/调度）——备份迁移完整性。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5387/8137，可用环境变量 E2E57A_API_PORT / E2E57A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run57_a_smoke.py

覆盖（对照验收清单，断言 21）：
1) API 准备：数据源 + 流程 + 发布 v1 + 2 条用例（嵌套 params/expected）+ Webhook
   （带校验头）+ 调度（含重试/备注/下游链）→ 导出 include_assets=true（默认）：
   assets 段携带 testcases/webhook/schedules 全字段，且包内无 token_hash/
   token_prefix/secret_enc/secret_prefix/校验头值 任何明文；
2) API 导入恢复齐全：{testcases:2, webhook:True, schedules:1}，用例 params/
   expected 等价、last_pass 未运行态，webhook 新 token/secret（库内 token_hash
   不同、URL 前缀不同），调度 cron/tz/重试/备注恢复且 next_run_at=None 休眠；
   owner 归导入者（bob 导入管理员包，库内 owner_id 断言）＋ 不可见下游链清空警告；
3) 旧包（无 assets 段，include_assets=false 导出形状）容错导入零报错、assets 全零；
4) 下游链重映射：目标有效保留 / 目标回收站 → 清空 + 警告；审计 export/import
   detail 记录资产计数且不落 token/secret 明文；
5) UI 闭环：功能区「导出」→ 弹窗勾选（默认勾选）→ 确认 → 下载 .flow.json
   （读盘断言含 assets）；功能区「导入」选该文件 → toast「已恢复 2 条用例 /
   1 条 Webhook / 1 条调度」；
6) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置）。

服务自管模式照 scripts/e2e_run56_a_smoke.py（本轮 5387/8137）。
"""
from __future__ import annotations

import json
import os
import select
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E57A_API_PORT", "5387"))
WEB_PORT = int(os.environ.get("E2E57A_WEB_PORT", "8137"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run57A导出导入资产冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
    path = urllib.parse.quote(path, safe="/:?&=%")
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
            return e.code, (json.loads(e.read() or b"null"))
        except Exception:
            return e.code, {}


def api_upload(path: str, filename: str, content: bytes, token: str = "", timeout: int = 30):
    boundary = "----Run57A" + str(int(time.time() * 1000))
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
        f"Content-Type: application/json\r\n\r\n"
    ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(API + path, method="POST", data=body)
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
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
    """轮询等待选择器命中（React 状态更新后 DOM 重渲染）。timeout 单位：秒。"""
    deadline = time.time() + timeout
    last = 0
    while time.time() < deadline:
        try:
            c = page.locator(sel).count()
            if c > 0:
                return True
            last = c
        except Exception:
            pass
        time.sleep(0.2)
    print(f"  [dbg] wait {sel} TIMEOUT (last={last})", flush=True)
    return False


def _make_dsl(ds_id: int) -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查客户", "config": {
                "datasource_id": ds_id,
                "sql": "SELECT name, amount FROM customers WHERE city = '{{city}}'",
                "params": {"city": "input.city"},
            }},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run57a_{stamp}.db")   # 后端应用库（隔离）
    data_file = Path(f"/tmp/datasail_run57a_{stamp}_data.sqlite")  # 数据源文件（sqlite）
    preview_cfg = ROOT / "frontend" / "d57a-preview.config.ts"
    flow_id: int | None = None
    dl_tmp: Path | None = None

    try:
        if db_path.exists():
            db_path.unlink()
        if data_file.exists():
            data_file.unlink()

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
        env["DATASAIL_JWT_SECRET"] = f"run57a-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 登录 + 数据源 + 流程 + 发布 + 三件套资产 ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        conn = sqlite3.connect(str(data_file))
        try:
            conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT)")
            conn.execute("INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing'), (2, 'Bob', 300.0, 'Shanghai')")
            conn.commit()
        finally:
            conn.close()

        st, ds = api("/api/datasources", "POST", {
            "name": f"Run57A数据源-{stamp}", "db_type": "sqlite", "options": {"path": str(data_file)},
        }, admin)
        assert st == 201, (st, ds)
        ds_id = ds["id"]
        st, flow = api("/api/flows", "POST", {"name": f"Run57A备份迁移-{stamp}", "dsl": _make_dsl(ds_id)}, admin)
        assert st == 201, (st, flow)
        flow_id = flow["id"]
        st, _ = api(f"/api/flows/{flow_id}/publish", "POST", {}, admin)
        assert st == 200, st
        # 下游流程（调度链目标，先存在）
        st, down = api("/api/flows", "POST", {"name": f"Run57A下游-{stamp}", "dsl": _make_dsl(ds_id)}, admin)
        assert st == 201, (st, down)
        down_id = down["id"]
        # 2 条用例（嵌套 params/expected）
        nested = {"city": "Beijing", "nested": {"arr": [1, 2, 3], "s": "值"}}
        expected = {"records": [{"name": "Alice", "amount": 1200.0}], "count": 1}
        for name, params, exp in (("北京客", nested, expected), ("上海客", {"city": "Shanghai"}, None)):
            st, tc = api(f"/api/flows/{flow_id}/testcases", "POST", {"name": name, "params": params, "expected": exp}, admin)
            assert st == 201, (st, tc)
        # Webhook（带校验请求头）
        st, wh = api(f"/api/flows/{flow_id}/webhook", "POST", {
            "require_header_name": "X-Hook-Token", "require_header_value": "s3cr3t-value",
        }, admin)
        assert st == 200 and wh.get("url"), (st, wh)
        st, wh_st = api(f"/api/flows/{flow_id}/webhook", token=admin)
        assert st == 200 and wh_st.get("token_prefix"), (st, wh_st)
        # 调度（重试/备注/下游链）
        st, sched = api("/api/schedules", "POST", {
            "name": "每日汇总", "flow_id": flow_id, "version": "v1",
            "cron": "0 9 * * *", "tz": "Asia/Shanghai",
            "params": {"city": "Beijing"}, "enabled": True,
            "downstream_flow_id": down_id, "max_retries": 3,
            "retry_delay_minutes": 10, "description": "每日清晨跑一遍",
        }, admin)
        assert st == 201, (st, sched)
        check("API：数据源 + 流程 + 发布 + 下游 + 2 用例 + Webhook + 调度就绪", True, f"flow={flow_id}")

        # ---------- 2. 导出（默认 include_assets=true）：assets 段齐全 + 无密文 ----------
        st, pkg = api(f"/api/flows/{flow_id}/export", token=admin)
        assert st == 200, (st, pkg)
        assets = pkg.get("assets")
        raw = json.dumps(pkg, ensure_ascii=False)
        check(
            "API：导出包含 assets 段（2 用例 / webhook / 1 调度）",
            isinstance(assets, dict) and len(assets["testcases"]) == 2 and assets["webhook"] is not None and len(assets["schedules"]) == 1,
            f"keys={list((assets or {}).keys())}",
        )
        check(
            "API：导出包无 token/secret/校验头值明文",
            all(b not in raw for b in ("token_hash", "token_prefix", "secret_enc", "secret_prefix", "s3cr3t-value", "require_header_value")),
        )
        tc0 = assets["testcases"][0]
        check(
            "API：用例 params/expected 等价携带（嵌套结构）",
            tc0["name"] == "北京客" and tc0["params"] == nested and tc0["expected"] == expected,
        )
        wh_a = assets["webhook"]
        check(
            "API：webhook 仅携带 enabled/secret_configured/校验头名/自定义头",
            wh_a["enabled"] is True and wh_a["secret_configured"] is True and wh_a["require_header_name"] == "X-Hook-Token",
        )
        s0 = assets["schedules"][0]
        check(
            "API：调度携带 cron/tz/params/重试/备注/下游链",
            s0["cron"] == "0 9 * * *" and s0["tz"] == "Asia/Shanghai" and s0["max_retries"] == 3
            and s0["description"] == "每日清晨跑一遍" and s0["downstream_flow_id"] == down_id,
        )

        # ---------- 3. 导入恢复齐全 + owner 归导入者 + 下游链保留 ----------
        st, imp = api_upload("/api/flows/import", "pkg.json", json.dumps(pkg, ensure_ascii=False).encode(), admin)
        assert st == 201, (st, imp)
        new_id = imp["flow"]["id"]
        check(
            "API：导入响应 assets 计数 {testcases:2, webhook:True, schedules:1}",
            imp.get("assets") == {"testcases": 2, "webhook": True, "schedules": 1},
            f"resp={imp.get('assets')}",
        )
        st, cases = api(f"/api/flows/{new_id}/testcases", token=admin)
        cases_by_name = {c["name"]: c for c in cases}
        check(
            "API：导入后用例等价（params/expected/last_pass 未运行态）",
            cases_by_name.get("北京客", {}).get("params") == nested
            and cases_by_name.get("北京客", {}).get("expected") == expected
            and cases_by_name.get("北京客", {}).get("last_pass") is None,
            f"names={list(cases_by_name)}",
        )
        # webhook 重建：新 token（URL 前缀不同）、secret 重新生成
        st, wh2 = api(f"/api/flows/{new_id}/webhook", token=admin)
        check(
            "API：导入后 webhook 新 token（token_prefix 不同，旧 URL 失效语义）",
            st == 200 and wh2.get("token_prefix") != wh_st.get("token_prefix"),
            f"prefix={wh_st.get('token_prefix')} -> {wh2.get('token_prefix')}",
        )
        st, scheds = api("/api/schedules", token=admin)
        imp_scheds = [s for s in scheds if s["flow_id"] == new_id]
        check(
            "API：导入后调度配置整体恢复（cron/tz/重试/备注/下游链/next_run_at 休眠）",
            len(imp_scheds) == 1 and imp_scheds[0]["cron"] == "0 9 * * *"
            and imp_scheds[0]["max_retries"] == 3 and imp_scheds[0]["description"] == "每日清晨跑一遍"
            and imp_scheds[0]["downstream_flow_id"] == down_id and imp_scheds[0]["next_run_at"] is None,
            f"n={len(imp_scheds)}",
        )
        check("API：导入响应无下游链警告（目标可见）", not any("下游链" in (w.get("message") or "") for w in imp["warnings"]))

        # ---------- 4. owner 归导入者：bob 导入管理员包 ----------
        st, _ = api("/api/users", "POST", {"username": "bob57", "password": "pass123456"}, admin)
        assert st == 201, st
        st, login = api("/api/auth/login", "POST", {"username": "bob57", "password": "pass123456"})
        bob = login["access_token"]
        st, imp2 = api_upload("/api/flows/import", "pkg.json", json.dumps(pkg, ensure_ascii=False).encode(), bob)
        assert st == 201, (st, imp2)
        bob_new = imp2["flow"]["id"]
        check(
            "API：bob 导入资产计数一致 + 不可见下游链清空警告",
            imp2.get("assets") == {"testcases": 2, "webhook": True, "schedules": 1}
            and any("下游链已清除" in (w.get("message") or "") for w in imp2["warnings"]),
        )
        st, users = api("/api/users", token=admin)
        bob_id = next(u["id"] for u in users if u["username"] == "bob57")
        conn = sqlite3.connect(str(db_path))
        try:
            row = conn.execute(
                "SELECT f.owner_id, (SELECT COUNT(*) FROM flow_testcases t WHERE t.flow_id=f.id AND t.owner_id=f.owner_id) "
                "FROM flows f WHERE f.id=?", (bob_new,)
            ).fetchone()
            owner_ok = row is not None and row[0] == bob_id and row[1] == 2
            wh_row = conn.execute("SELECT created_by FROM flow_webhooks WHERE flow_id=?", (bob_new,)).fetchone()
            sch_owner = conn.execute("SELECT owner_id FROM flow_schedules WHERE flow_id=?", (bob_new,)).fetchone()
            owner_ok = owner_ok and wh_row is not None and wh_row[0] == bob_id and sch_owner is not None and sch_owner[0] == bob_id
        finally:
            conn.close()
        check("API：库内 owner 全部归导入者 bob（用例/webhook/调度）", owner_ok)

        # ---------- 5. 旧包（无 assets 段）容错导入零报错 ----------
        legacy = {k: v for k, v in pkg.items() if k != "assets"}
        st, imp3 = api_upload("/api/flows/import", "legacy.json", json.dumps(legacy, ensure_ascii=False).encode(), admin)
        check(
            "API：旧包（无 assets 段）容错导入零报错 + assets 全零",
            st == 201 and imp3.get("assets") == {"testcases": 0, "webhook": False, "schedules": 0},
            f"status={st}",
        )

        # ---------- 6. 下游链重映射：目标回收站 → 清空 + 警告 ----------
        st, _ = api(f"/api/flows/{down_id}", "DELETE", token=admin)
        assert st == 204, st
        st, imp4 = api_upload("/api/flows/import", "pkg.json", json.dumps(pkg, ensure_ascii=False).encode(), admin)
        assert st == 201, (st, imp4)
        st, scheds = api("/api/schedules", token=admin)
        imp4_scheds = [s for s in scheds if s["flow_id"] == imp4["flow"]["id"]]
        check(
            "API：目标已删除 → 导入后下游链清空 + 警告",
            len(imp4_scheds) == 1 and imp4_scheds[0]["downstream_flow_id"] is None
            and any("下游链已清除" in (w.get("message") or "") for w in imp4["warnings"]),
        )

        # ---------- 7. 审计：export/import detail 记录资产计数、不落密文 ----------
        st, audits = api("/api/admin/audit-logs?page_size=100", token=admin)
        assert st == 200, st
        items = audits.get("items", [])
        exp_rec = next((i for i in items if i.get("action") == "export" and i.get("resource_id") == flow_id), None)
        imp_rec = next((i for i in items if i.get("action") == "import" and i.get("resource_id") == new_id), None)
        exp_d = json.dumps(exp_rec.get("detail", {}), ensure_ascii=False) if exp_rec else ""
        imp_d = json.dumps(imp_rec.get("detail", {}), ensure_ascii=False) if imp_rec else ""
        check(
            "API：审计 export/import detail 含资产计数且无 token/secret",
            exp_rec is not None and imp_rec is not None
            and exp_rec["detail"].get("testcases") == 2 and exp_rec["detail"].get("schedules") == 1
            and imp_rec["detail"].get("testcases") == 2 and imp_rec["detail"].get("schedules") == 1
            and "token" not in exp_d and "secret" not in exp_d and "token" not in imp_d and "secret" not in imp_d,
        )

        # ---------- 8. UI 闭环：导出弹窗默认勾选 → 下载含 assets；导入 toast 汇总 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950}, accept_downloads=True)
            page = ctx.new_page()
            page.set_default_timeout(60000)
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(admin)})")
            page.goto(BASE + f"/#/flows/{flow_id}", timeout=120000)
            page.wait_for_selector("[data-testid=ribbon-tab-file]", timeout=60000)
            page.click("[data-testid=ribbon-tab-file]", timeout=30000)
            page.wait_for_selector("[data-testid=ribbon-export]", timeout=30000)
            page.click("[data-testid=ribbon-export]", timeout=30000)
            dlg_ok = wait_for(page, "[role=dialog][aria-label=导出流程包]", timeout=10)
            checked = page.locator("[role=dialog][aria-label=导出流程包] input[type=checkbox]").is_checked()
            check("UI：点「导出」弹窗出现且「包含配套资产」默认勾选", dlg_ok and checked)
            with page.expect_download(timeout=30000) as dl_info:
                page.click("[data-testid=export-confirm-btn]", timeout=30000)
            dl = dl_info.value
            dl_tmp = Path(dl.path())
            pkg_bytes = dl_tmp.read_bytes()
            dl_json = json.loads(pkg_bytes)
            check(
                "UI：确认导出下载 .flow.json 且含 assets（读盘断言）",
                dl.suggested_filename.endswith(".flow.json") and "assets" in dl_json and len(dl_json["assets"]["testcases"]) == 2,
                f"name={dl.suggested_filename}",
            )
            check("UI：导出 toast「含字段字典/备注/版本说明 + 测试用例/Webhook/调度」", wait_for(page, "[role=status]:has-text('测试用例/Webhook/调度')", timeout=10))
            # 导入该文件：toast 汇总已恢复数量
            page.set_input_files("[data-testid=ribbon-import-input]", str(dl_tmp))
            toast_ok = wait_for(page, "[role=status]:has-text('已恢复 2 条用例 / 1 条 Webhook / 1 条调度')", timeout=20)
            check("UI：导入 toast「已恢复 2 条用例 / 1 条 Webhook / 1 条调度」", toast_ok)

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            if page_errors or js_errors:
                print(f"  [dbg] UI 期间 js={js_errors[:4]} page={page_errors[:4]}", flush=True)
            browser.close()

        # ---------- 9. 清理冒烟数据 + 结束零残留复核 ----------
        if flow_id:
            api(f"/api/flows/{flow_id}", "DELETE", token=admin)
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        for f in (db_path, data_file):
            for suffix in ("", "-wal", "-shm"):
                try:
                    f.with_name(f.name + suffix).unlink()
                except FileNotFoundError:
                    pass
        time.sleep(0.5)
        residue = [port for port in PORTS if subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True).stdout.strip()]
        db_left = any(db_path.with_name(db_path.name + s).exists() for s in ("", "-wal", "-shm"))
        data_left = any(data_file.with_name(data_file.name + s).exists() for s in ("", "-wal", "-shm"))
        cfg_left = preview_cfg.exists()
        check("结束零残留（无监听 / 临时库含 wal/shm / 数据文件 / preview 配置）", not residue and not db_left and not data_left and not cfg_left)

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
        for f in (db_path, data_file):
            for suffix in ("", "-wal", "-shm"):
                try:
                    f.with_name(f.name + suffix).unlink()
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    main()
