#!/usr/bin/env python3
"""Run57-C E2E 冒烟：transform「随机抽样 sample」操作——固定种子可复现 / pct 比例 / 非法 422 / 前端面板。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5387/8137，可用环境变量 E2E57C_API_PORT / E2E57C_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程）。结束后清理进程、预览配置、临时库（含 wal/shm）。

覆盖（对照验收清单，断言 21）：
1) API：mock 流程 + sample(n=5, seed=42) debug-run → 恰 5 行且来自源数据；固定 seed 复跑结果一致；
2) API：pct=10 的 20 行 mock → 恰 2 行（ceil）；
3) API：不固定 seed 两次结果不同（每次随机）；
4) API：非法配置保存流程 → 422 带 detail（缺 n/pct；n=-1）；
5) UI：流程编辑器 transform 操作下拉含「随机抽样 sample」选项，选中后面板出现
   行数/比例/随机种子 三个输入；
6) UI：前端校验——n/pct 都空 → 红框错误提示；填 n=3 seed=42 → 错误消失；
   pct=150 → 越界提示；修正后保存成功（toast 已保存）；
7) API 复核：UI 保存后 transform 配置（sample/n=3/seed=42）已落库；
8) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、preview 配置）。

服务自管模式照 scripts/e2e_run56_c_smoke.py。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run57_c_smoke.py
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
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E57C_API_PORT", "5387"))
WEB_PORT = int(os.environ.get("E2E57C_WEB_PORT", "8137"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run57C随机抽样冒烟"
DS_NAME_PREFIX = "Run57C库"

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


def sample_flow(name: str, transform_cfg: dict) -> dict:
    """mock 数据源（20 行 id/city）+ transform + output 的流程 DSL。"""
    return {
        "name": name,
        "description": "",
        "dsl": {
            "nodes": [
                {
                    "id": "n1", "type": "sql_source", "label": "示例",
                    "config": {
                        "datasource_id": None, "mock_rows": 20,
                        "mock_columns": [
                            {"name": "id", "type": "number"},
                            {"name": "city", "type": "string"},
                        ],
                        "sql": "SELECT id, city FROM t", "params": {},
                    },
                },
                {"id": "n2", "type": "transform", "label": "转换", "config": transform_cfg},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ],
        },
    }


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2 ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run57c_{stamp}.db")       # 后端应用库（隔离）
    fx_path = Path(f"/tmp/datasail_run57c_fx_{stamp}.db")    # 「业务库」夹具（本次未用，占位保持自管惯例）
    preview_cfg = ROOT / "frontend" / "d57c-preview.config.ts"
    flow_ids: list[int] = []

    try:
        # ---------- 0b. 准备临时 sqlite 库 + preview 配置 ----------
        for p in (db_path, fx_path):
            if p.exists():
                p.unlink()
        conn = sqlite3.connect(fx_path)
        conn.executescript(
            "CREATE TABLE t (id INTEGER PRIMARY KEY, city TEXT);"
            "INSERT INTO t VALUES (1, 'Beijing'), (2, 'Shanghai');"
        )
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
        env["DATASAIL_JWT_SECRET"] = f"run57c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 2. API：固定 seed 可复现 ----------
        st, fl = api("/api/flows", "POST", sample_flow(f"Run57C-FlowA-{stamp}", {"operation": "sample", "n": 5, "seed": 42}), admin)
        check("API 创建流程 A（sample n=5 seed=42）", st == 201 and fl.get("id"), f"status={st}")
        flow_a = fl.get("id")
        flow_ids.append(flow_a)

        def debug_run(fid: int) -> dict:
            resp = api(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, admin)
            assert resp[0] == 200, f"debug-run 失败 status={resp[0]} {resp[1]}"
            return resp[1]

        first = debug_run(flow_a)
        out1 = first["outputs"]["n3"]["records"]
        src_ids = {r["id"] for r in first["node_outputs"]["n1"]["records"]}
        check("API A：sample(n=5) 输出恰 5 行", len(out1) == 5, f"rows={len(out1)}")
        check("API A：抽样行均来自源数据（子集无重复）",
              {r["id"] for r in out1} <= src_ids and len({r["id"] for r in out1}) == 5, f"ids={[r['id'] for r in out1]}")

        second = debug_run(flow_a)
        out2 = second["outputs"]["n3"]["records"]
        check("API A：固定 seed=42 复跑结果一致（可复现）",
              [r["id"] for r in out2] == [r["id"] for r in out1], f"a={[r['id'] for r in out1]} b={[r['id'] for r in out2]}")

        # ---------- 3. API：pct 比例（ceil） ----------
        st, fl = api("/api/flows", "POST", sample_flow(f"Run57C-FlowB-{stamp}", {"operation": "sample", "pct": 10, "seed": 9}), admin)
        check("API 创建流程 B（sample pct=10 seed=9）", st == 201 and fl.get("id"), f"status={st}")
        flow_b = fl.get("id")
        flow_ids.append(flow_b)
        out_b = debug_run(flow_b)["outputs"]["n3"]["records"]
        check("API B：20 行 mock 的 pct=10 → 恰 2 行（ceil(2.0)=2）", len(out_b) == 2, f"rows={len(out_b)}")

        # ---------- 4. API：不固定 seed 每次随机 ----------
        st, fl = api("/api/flows", "POST", sample_flow(f"Run57C-FlowC-{stamp}", {"operation": "sample", "n": 3}), admin)
        check("API 创建流程 C（sample n=3 无 seed）", st == 201 and fl.get("id"), f"status={st}")
        flow_c = fl.get("id")
        flow_ids.append(flow_c)
        c1 = [r["id"] for r in debug_run(flow_c)["outputs"]["n3"]["records"]]
        c2 = [r["id"] for r in debug_run(flow_c)["outputs"]["n3"]["records"]]
        check("API C：不固定 seed 两次结果不同（每次随机）", c1 != c2, f"a={c1} b={c2}")

        # ---------- 5. API：非法参数保存 422 带 detail ----------
        st, body = api("/api/flows", "POST", sample_flow(f"Run57C-Bad1-{stamp}", {"operation": "sample"}), admin)
        check("API：sample 缺 n/pct 保存 → 422 带 detail",
              st == 422 and "随机抽样" in str(body.get("detail", "")), f"status={st} detail={body.get('detail')}")
        st, body = api("/api/flows", "POST", sample_flow(f"Run57C-Bad2-{stamp}", {"operation": "sample", "n": -1}), admin)
        check("API：sample n=-1 保存 → 422 带 detail",
              st == 422 and "非负整数" in str(body.get("detail", "")), f"status={st} detail={body.get('detail')}")
        st, body = api("/api/flows", "POST", sample_flow(f"Run57C-Bad3-{stamp}", {"operation": "sample", "pct": 120}), admin)
        check("API：sample pct=120 保存 → 422 带 detail",
              st == 422 and "0-100" in str(body.get("detail", "")), f"status={st} detail={body.get('detail')}")

        # ---------- 6. UI：操作下拉 + 参数面板 + 前端校验 + 保存 ----------
        # 流程 D：transform 初始为 filter（合法），UI 里切到 sample 验证下拉与面板
        st, fl = api("/api/flows", "POST", sample_flow(f"Run57C-FlowD-{stamp}", {"operation": "filter", "rules": [{"expr": "id > 0"}]}), admin)
        check("API 创建流程 D（初始 filter）", st == 201 and fl.get("id"), f"status={st}")
        flow_d = fl.get("id")
        flow_ids.append(flow_d)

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
            page.goto(BASE + f"/#/flows/{flow_d}", timeout=120000)
            page.wait_for_selector(f'.react-flow__node[data-id="n2"]', timeout=60000)

            # 选中 transform 节点 → 属性面板出现操作下拉
            page.click(f'.react-flow__node[data-id="n2"]', timeout=30000)
            page.wait_for_selector("[data-testid=transform-op-select]", timeout=30000)
            check("UI：点击 transform 节点 → 属性面板操作下拉可见", True)

            # 下拉选项含「随机抽样 sample」
            page.click("[data-testid=transform-op-select]", timeout=30000)
            page.wait_for_selector("text=随机抽样 sample", timeout=30000)
            check("UI：操作下拉含「随机抽样 sample」选项", page.locator("button:has-text('随机抽样 sample')").count() >= 1, "")
            page.click("button:has-text('随机抽样 sample')", timeout=30000)

            # 选 sample 后面板出现三个输入
            page.wait_for_selector("[data-testid=sample-n]", timeout=30000)
            check("UI：选「随机抽样」后面板出现 行数/比例/种子 三个输入",
                  page.locator("[data-testid=sample-n]").count() == 1
                  and page.locator("[data-testid=sample-pct]").count() == 1
                  and page.locator("[data-testid=sample-seed]").count() == 1, "")

            # 前端校验：n/pct 都空 → 错误提示（切到 sample 后 n/pct 缺省为空）
            page.wait_for_selector("[data-testid=sample-error]", timeout=10000)
            check("UI：n/pct 都空 → 前端校验错误提示出现",
                  "至少填写一个" in page.locator("[data-testid=sample-error]").inner_text(), "")

            # 填 n=3 seed=42 → 错误消失
            page.fill("[data-testid=sample-n]", "3", timeout=30000)
            page.fill("[data-testid=sample-seed]", "42", timeout=30000)
            page.wait_for_selector("[data-testid=sample-error]", state="detached", timeout=10000)
            check("UI：填 n=3 + seed=42 → 校验错误消失", True)

            # pct=150 → 越界提示
            page.fill("[data-testid=sample-pct]", "150", timeout=30000)
            page.wait_for_selector("[data-testid=sample-error]", timeout=10000)
            check("UI：pct=150 → 越界提示（0-100）",
                  "0-100" in page.locator("[data-testid=sample-error]").inner_text(), "")

            # 清掉 pct 恢复合法 → 保存成功（保存按钮在「文件」ribbon tab 下）
            page.fill("[data-testid=sample-pct]", "", timeout=30000)
            page.wait_for_selector("[data-testid=sample-error]", state="detached", timeout=10000)
            page.click("[data-testid=ribbon-tab-file]", timeout=30000)
            page.wait_for_selector("[data-testid=ribbon-save]", timeout=30000)
            page.click("[data-testid=ribbon-save]", timeout=30000)
            page.wait_for_selector("text=已保存", timeout=30000)
            check("UI：修正后保存成功（toast 已保存）", True)

            check("全程 0 JS console error / 0 页面异常",
                  not js_errors and not page_errors, f"js={js_errors[:3]} page={page_errors[:3]}")
            browser.close()

        # ---------- 7. API 复核：UI 保存的 sample 配置已落库 ----------
        st, dsl_body = api(f"/api/flows/{flow_d}/dsl", token=admin)
        cfg = next((n["config"] for n in dsl_body.get("nodes", []) if n["id"] == "n2"), {})
        check("API 复核：UI 保存后 transform 配置 = sample n=3 seed=42 已落库",
              cfg.get("operation") == "sample" and cfg.get("n") == 3 and cfg.get("seed") == 42,
              f"cfg={cfg}")

        # ---------- 8. 清理：删除冒烟流程 ----------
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

    print(f"\n{PREFIX}：{len(passed)} passed / {len(failed)} failed")
    if failed:
        print("  FAILED:", " | ".join(failed))
        sys.exit(1)
    print("  ALL PASS")


if __name__ == "__main__":
    main()
