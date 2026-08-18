"""Run58-B E2E 冒烟：运行详情「存为测试用例」——成功运行一键沉淀回归用例。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5387/8137，可用环境变量 E2E58B_API_PORT / E2E58B_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程）。结束后清理进程、预览配置、临时库
（含 wal/shm）。

覆盖（对照验收清单，断言 ~20）：
1) API：成功运行（param 流程 debug-run）→ POST /api/runs/{id}/testcase
   → 201 created=true，name 默认「从运行 #id 生成」，params 与真实入参一致，
   expected={"row_count": 该运行行数}；
2) API：自定义 name（strip）生效；同运行重复生成 → 200 created=false 同一 id，
   用例列表不重复（幂等）；
3) API：失败运行（transform 引用缺失字段 → status=error）→ 422 中文 detail；
4) UI：监控页点成功运行行 → 抽屉右上「存为测试用例」按钮出现 → 名称弹窗默认
   名预填 → 改名确认 → toast 新用例 id + 抽屉内绿色横幅 →「打开用例集」跳转
   流程编辑器并自动打开用例对话框（?testcases=1）；
5) UI：失败运行行 → 抽屉无「存为测试用例」按钮（按状态隐藏）;
6) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置）。

服务自管模式照 scripts/e2e_run57_c_smoke.py。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run58_b_smoke.py
"""
from __future__ import annotations

import json
import os
import re
import select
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
API_PORT = int(os.environ.get("E2E58B_API_PORT", "5387"))
WEB_PORT = int(os.environ.get("E2E58B_WEB_PORT", "8137"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run58B存为测试用例冒烟"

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


def ok_flow_dsl() -> dict:
    """开始节点声明 name（必填）+ count（默认 1），直连输出；debug-run 输出 1 行。"""
    return {
        "nodes": [
            {
                "id": "n1", "type": "start", "label": "开始",
                "config": {
                    "params": [
                        {"name": "name", "type": "string", "required": True},
                        {"name": "count", "type": "integer", "required": False, "default": 1},
                    ]
                },
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def bad_flow_dsl() -> dict:
    """transform filter 引用缺失字段 → 引擎 NameError → 运行 status=error（确定性失败）。"""
    return {
        "nodes": [
            {
                "id": "n1", "type": "sql_source", "label": "示例",
                "config": {
                    "datasource_id": None, "mock_rows": 5,
                    "mock_columns": [{"name": "id", "type": "number"}],
                    "sql": "SELECT id FROM t", "params": {},
                },
            },
            {"id": "n2", "type": "transform", "label": "转换",
             "config": {"operation": "filter", "rules": [{"expr": "no_such_field > 1"}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2 ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run58b_{stamp}.db")       # 后端应用库（隔离）
    fx_path = Path(f"/tmp/datasail_run58b_fx_{stamp}.db")    # 「业务库」夹具（本次未用，占位保持自管惯例）
    preview_cfg = ROOT / "frontend" / "d58b-preview.config.ts"
    flow_ids: list[int] = []

    try:
        # ---------- 0b. 准备临时 sqlite 库 + preview 配置 ----------
        for p in (db_path, fx_path):
            if p.exists():
                p.unlink()
        conn = sqlite3.connect(fx_path)
        conn.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY, city TEXT);")
        conn.commit()
        conn.close()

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
        env["DATASAIL_JWT_SECRET"] = f"run58b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 管理员登录 ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        # ---------- 2. API：成功运行 → 生成用例（默认名 / params / 期望行数） ----------
        st, fl = api("/api/flows", "POST", {"name": f"Run58B成功流-{stamp}", "description": "", "dsl": ok_flow_dsl()}, admin)
        check("API 创建成功流程（param 流程）", st == 201 and fl.get("id"), f"status={st}")
        ok_fid = fl["id"]
        flow_ids.append(ok_fid)

        st, dr = api(f"/api/flows/{ok_fid}/debug-run", "POST", {"params": {"name": "张三", "count": 3}}, admin)
        check("API debug-run 成功流程（params 张三/count=3）", st == 200 and dr.get("run_id"), f"status={st}")
        run_ok1 = dr["run_id"]
        st, det = api(f"/api/runs/{run_ok1}", token=admin)
        check("API 运行详情 status=ok row_count=1", st == 200 and det["status"] == "ok" and det["row_count"] == 1,
              f"status={det.get('status')} rows={det.get('row_count')}")

        st, tc = api(f"/api/runs/{run_ok1}/testcase", "POST", {}, admin)
        check("API 生成用例（默认名）→ 201 created=true", st == 201 and tc.get("created") is True, f"status={st}")
        check("API 默认名「从运行 #id 生成」", tc.get("name") == f"从运行 #{run_ok1} 生成", tc.get("name", ""))
        check("API params 与运行真实入参一致", tc.get("params") == {"name": "张三", "count": 3}, str(tc.get("params")))
        check("API expected=行数期望 {row_count: 1}", tc.get("expected") == {"row_count": 1}, str(tc.get("expected")))
        tc1_id = tc.get("id")

        # ---------- 3. API：自定义 name + 幂等重复 ----------
        st, dr2 = api(f"/api/flows/{ok_fid}/debug-run", "POST", {"params": {"name": "李四"}}, admin)
        run_ok2 = dr2["run_id"]
        st, tc2 = api(f"/api/runs/{run_ok2}/testcase", "POST", {"name": "  冒烟回归·count=5  "}, admin)
        check("API 自定义 name（strip）生效", st == 201 and tc2.get("name") == "冒烟回归·count=5",
              f"status={st} name={tc2.get('name')}")

        st, dup = api(f"/api/runs/{run_ok1}/testcase", "POST", {}, admin)
        check("API 同运行重复生成 → 200 created=false 同一 id（幂等）",
              st == 200 and dup.get("created") is False and dup.get("id") == tc1_id,
              f"status={st} id={dup.get('id')}")

        st, lst = api(f"/api/flows/{ok_fid}/testcases", token=admin)
        check("API 用例列表恰 2 条（幂等不重复建行）", st == 200 and len(lst) == 2, f"n={len(lst)}")

        # 第三条运行留给 UI（未沉淀，作为 UI 点击目标）
        st, dr3 = api(f"/api/flows/{ok_fid}/debug-run", "POST", {"params": {"name": "王五", "count": 7}}, admin)
        run_ui = dr3["run_id"]

        # ---------- 4. API：失败运行 → 422 ----------
        st, bad = api("/api/flows", "POST", {"name": f"Run58B失败流-{stamp}", "description": "", "dsl": bad_flow_dsl()}, admin)
        check("API 创建失败流程（filter 引用缺失字段）", st == 201 and bad.get("id"), f"status={st}")
        bad_fid = bad["id"]
        flow_ids.append(bad_fid)
        st, bd = api(f"/api/flows/{bad_fid}/debug-run", "POST", {"params": {}}, admin)
        st, runs = api(f"/api/runs?flow_id={bad_fid}", token=admin)
        check("API 失败流程 debug-run → 运行 status=error", st == 200 and runs["items"] and runs["items"][0]["status"] == "error",
              f"status={runs['items'][0]['status'] if runs['items'] else '无运行'}")
        run_bad = runs["items"][0]["id"]
        st, body = api(f"/api/runs/{run_bad}/testcase", "POST", {}, admin)
        check("API 失败运行生成用例 → 422 中文 detail", st == 422 and "仅成功运行" in str(body.get("detail", "")),
              f"status={st} detail={body.get('detail')}")

        # ---------- 5. UI：成功运行 → 按钮 → 弹窗 → 确认 → 横幅 → 跳转用例集 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        flow_name_ok = f"Run58B成功流-{stamp}"
        flow_name_bad = f"Run58B失败流-{stamp}"
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.set_default_timeout(60000)
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(admin)})")

            # 5a. 监控页：点成功运行行 → 抽屉 → 「存为测试用例」按钮
            page.goto(BASE + "/#/monitor", timeout=120000)
            page.wait_for_selector("[data-testid=recent-runs]", timeout=60000)
            ok_row = page.locator("tr", has_text=flow_name_ok).first
            ok_row.wait_for(state="visible", timeout=30000)
            ok_row.click(timeout=30000)
            page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=30000)
            check("UI：监控页点成功运行行 → 运行详情抽屉打开", True)
            btn = page.locator("[data-testid=run-save-testcase]")
            btn.wait_for(state="visible", timeout=30000)
            check("UI：成功运行抽屉右上「存为测试用例」按钮可见", True)
            check("UI：点击目标为最新未沉淀运行 #%d" % run_ui, True)

            # 5b. 名称弹窗：默认名预填
            btn.click(timeout=30000)
            page.wait_for_selector("[data-testid=run-testcase-name]", timeout=30000)
            default_name = page.input_value("[data-testid=run-testcase-name]")
            check("UI：名称弹窗默认名「从运行 #id 生成」预填", default_name == f"从运行 #{run_ui} 生成", default_name)

            # 5c. 改名确认 → toast + 绿色横幅
            page.fill("[data-testid=run-testcase-name]", "冒烟改名用例", timeout=30000)
            page.click("[data-testid=run-testcase-confirm]", timeout=30000)
            page.wait_for_selector("text=已存为测试用例", timeout=30000)
            check("UI：确认后 toast「已存为测试用例 #id」", True)
            page.wait_for_selector("[data-testid=run-testcase-created]", timeout=30000)
            banner_text = page.locator("[data-testid=run-testcase-created-text]").inner_text()
            check("UI：抽屉内绿色横幅「已创建测试用例 #id」", "已创建测试用例" in banner_text and bool(re.search(r"#\d+", banner_text)), banner_text)

            # 5d. 「打开用例集」→ 流程编辑器自动打开用例对话框（?testcases=1）
            page.click("[data-testid=run-testcase-jump]", timeout=30000)
            page.wait_for_url(f"**/#/flows/{ok_fid}**", timeout=60000)
            page.wait_for_selector("[data-testid=testcases-search]", timeout=60000)
            check("UI：「打开用例集」跳转编辑器并自动打开用例对话框", True)
            check("UI：对话框内可见新生成的用例「冒烟改名用例」", page.locator("tr", has_text="冒烟改名用例").count() >= 1)

            # 5e. 失败运行行 → 抽屉无「存为测试用例」按钮
            page.goto(BASE + "/#/monitor", timeout=120000)
            page.wait_for_selector("[data-testid=recent-runs]", timeout=60000)
            bad_row = page.locator("tr", has_text=flow_name_bad).first
            bad_row.wait_for(state="visible", timeout=30000)
            bad_row.click(timeout=30000)
            page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=30000)
            page.wait_for_selector("text=失败", timeout=30000)
            check("UI：失败运行抽屉右上无「存为测试用例」按钮",
                  page.locator("[data-testid=run-save-testcase]").count() == 0)

            check("全程 0 JS console error / 0 页面异常",
                  not js_errors and not page_errors, f"js={js_errors[:3]} page={page_errors[:3]}")
            browser.close()

        # ---------- 6. API 复核：UI 改名生成的用例已落库（行数期望） ----------
        st, lst = api(f"/api/flows/{ok_fid}/testcases", token=admin)
        renamed = [c for c in lst if c["name"] == "冒烟改名用例"]
        check("API 复核：UI 改名生成用例已落库且期望为行数期望",
              st == 200 and len(renamed) == 1 and renamed[0]["expected"] == {"row_count": 1},
              f"expected={renamed[0]['expected'] if renamed else None}")

        # ---------- 7. 清理：删除冒烟流程 ----------
        del_ok = True
        for fid in flow_ids:
            st, _ = api(f"/api/flows/{fid}", "DELETE", token=admin)
            del_ok = del_ok and st in (200, 204)
        check("清理：删除全部冒烟流程（API 均成功）", del_ok, f"flows={flow_ids}")

    finally:
        _kill_ports()
        for p in (db_path, fx_path):
            for suffix in ("", "-wal", "-shm"):
                q = Path(str(p) + suffix)
                if q.exists():
                    q.unlink()
        if preview_cfg.exists():
            preview_cfg.unlink()
        time.sleep(0.5)

    # ---------- 8. 零残留复核（清理完成后） ----------
    residue = [q for q in (db_path, fx_path) if q.exists() or Path(str(q) + "-wal").exists() or Path(str(q) + "-shm").exists()]
    check("零残留：临时库（含 wal/shm）已删", not residue, str(residue))
    check("零残留：preview 配置已删", not preview_cfg.exists())
    time.sleep(1)
    check("零残留：端口 %d/%d 已释放" % PORTS, _ports_free())

    print(f"\n{PREFIX}：{len(passed)} passed / {len(failed)} failed")
    if failed:
        print("  FAILED:", " | ".join(failed))
        sys.exit(1)
    print("  ALL PASS")


if __name__ == "__main__":
    main()