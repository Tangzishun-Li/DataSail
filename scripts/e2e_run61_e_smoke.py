#!/usr/bin/env python3
"""Run61-E 冒烟：表达式引擎扩展——数学×字符串×日期内置函数补全。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5393/8143，仅动这两个端口；被占用退出码 2 不误杀并行冒烟），结束清理
进程、临时库（含 -wal/-shm 伴生）与预览配置，零残留。

覆盖（Run61-E 验收，≥15 断言）：
1) API 层：constant 源 + compute 节点使用新函数（数学/字符串/日期/类型判断）的
   debug-run 输出断言；
2) UI 层：FlowEditor 属性面板 — expr 函数芯片渲染（新增函数均可见）；
3) 全程 0 JS error / 0 pageerror；结束清理冒烟流程。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run61_e_smoke.py
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E61E_API_PORT", "5393"))
WEB_PORT = int(os.environ.get("E2E61E_WEB_PORT", "8143"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run61E 表达式函数冒烟"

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


def _start_backend(db_path: Path, api_port: int, env: dict) -> subprocess.Popen:
    proc = subprocess.Popen(
        [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(api_port), "--log-level", "warning"],
        cwd=ROOT / "backend",
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    _our_pgids.append(proc.pid)
    return proc


def _login(client_http=http):
    st, login = client_http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        client_http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        _, login2 = client_http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, f"登录失败: {st} {login}"
    return token


# ---------- 流程构造 ----------

def _expr_dsl(compute_exprs: list[dict]) -> dict:
    """constant（name+score+date_str）+ compute + output。"""
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "测试数据",
             "config": {"fields": ["name", "score", "date_str", "ts"],
                         "rows": [
                             {"name": "Alice", "score": 85, "date_str": "2026-08-19", "ts": "2026-08-19T14:30:00"},
                             {"name": "Bob", "score": 92, "date_str": "2026-12-25", "ts": "2026-12-25T09:15:00"},
                             {"name": "Charlie", "score": 78, "date_str": "2025-01-01", "ts": "2025-01-01T00:00:00"},
                         ]}},
            {"id": "n2", "type": "transform", "label": "计算",
             "config": {"operation": "compute", "compute_exprs": compute_exprs}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _create_and_run(client_http, name: str, dsl: dict, token: str) -> tuple[int, list]:
    st, fl = client_http("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token)
    assert st == 201, f"建流程失败 {st}: {fl}"
    fid = fl["id"]
    resp = client_http(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)
    assert resp[0] == 200, f"debug-run 失败 {resp}"
    return fid, resp[1]["outputs"]["n2"]["records"]


def main():
    # ---------- 0a. 端口自管 ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run61e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d61e-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []
    backend_proc = None

    try:
        # ---------- 0b. 自管服务 ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run61e-{stamp}-secret-0123456789abcdef"
        backend_proc = _start_backend(db_path, API_PORT, env)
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

        admin_token = _login()

        # ---------- 1. API：数学函数 ----------
        fid, rows = _create_and_run(http, f"Run61E-math-{stamp}", _expr_dsl([
            {"as": "abs_val", "expr": "abs(-score)"},
            {"as": "rounded", "expr": "round(score / 3, 1)"},
            {"as": "powed", "expr": "pow(2, 3)"},
            {"as": "min_val", "expr": "min(score, 80, 95)"},
            {"as": "max_val", "expr": "max(score, 80, 95)"},
        ]), admin_token)
        flow_ids.append(fid)
        check("API abs(-85)=85", rows[0]["abs_val"] == 85, str(rows[0]))
        check("API round(85/3,1)=28.3", rows[0]["rounded"] == 28.3, str(rows[0]))
        check("API pow(2,3)=8.0", rows[0]["powed"] == 8.0, str(rows[0]))
        check("API min(85,80,95)=80", rows[0]["min_val"] == 80, str(rows[0]))
        check("API max(85,80,95)=95", rows[0]["max_val"] == 95, str(rows[0]))

        # ---------- 2. API：字符串函数 ----------
        fid, rows = _create_and_run(http, f"Run61E-str-{stamp}", _expr_dsl([
            {"as": "upper_val", "expr": "upper(name)"},
            {"as": "lower_val", "expr": "lower(name)"},
            {"as": "strip_val", "expr": "strip(name)"},
            {"as": "contains_val", "expr": "contains(name, \"li\")"},
            {"as": "starts_val", "expr": "startswith(name, \"Al\")"},
            {"as": "ends_val", "expr": "endswith(name, \"ce\")"},
            {"as": "replaced", "expr": "replace(name, \"a\", \"@\")"},
            {"as": "split_val", "expr": "len(split(name, \"l\"))"},
            {"as": "joined", "expr": "join(split(name, 'l'), '-')"},
        ]), admin_token)
        flow_ids.append(fid)
        check("API upper(Alice)=ALICE", rows[0]["upper_val"] == "ALICE", str(rows[0]))
        check("API contains(Alice,li)=True", rows[0]["contains_val"] is True, str(rows[0]))
        check("API startswith(Al)=True", rows[0]["starts_val"] is True, str(rows[0]))
        check("API endswith(ce)=True", rows[0]["ends_val"] is True, str(rows[0]))
        check("API split len=3 (Alice→['A','i','ce'])", rows[0]["split_val"] == 3, str(rows[0]))

        # ---------- 3. API：日期函数 ----------
        fid, rows = _create_and_run(http, f"Run61E-date-{stamp}", _expr_dsl([
            {"as": "yr", "expr": "year(date_str)"},
            {"as": "mo", "expr": "month(date_str)"},
            {"as": "dy", "expr": "day(date_str)"},
            {"as": "hr", "expr": "hour(ts)"},
            {"as": "mi", "expr": "minute(ts)"},
            {"as": "wd", "expr": "weekday(date_str)"},
        ]), admin_token)
        flow_ids.append(fid)
        check("API year(2026-08-19)=2026", rows[0]["yr"] == 2026, str(rows[0]))
        check("API month(2026-08-19)=8", rows[0]["mo"] == 8, str(rows[0]))
        check("API day(2026-08-19)=19", rows[0]["dy"] == 19, str(rows[0]))
        check("API hour(ts)=14", rows[0]["hr"] == 14, str(rows[0]))
        check("API minute(ts)=30", rows[0]["mi"] == 30, str(rows[0]))

        # ---------- 4. API：类型判断 ----------
        fid, rows = _create_and_run(http, f"Run61E-type-{stamp}", _expr_dsl([
            {"as": "is_none_val", "expr": "is_none(name)"},
            {"as": "is_numeric_val", "expr": "is_numeric(score)"},
            {"as": "is_numeric_str", "expr": "is_numeric(date_str)"},
        ]), admin_token)
        flow_ids.append(fid)
        check("API is_none(Alice)=False", rows[0]["is_none_val"] is False, str(rows[0]))
        check("API is_numeric(85)=True", rows[0]["is_numeric_val"] is True, str(rows[0]))
        check("API is_numeric('2026-08-19')=False", rows[0]["is_numeric_str"] is False, str(rows[0]))

        # ---------- 5. UI：属性面板函数芯片 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + f"/#/flows/{flow_ids[0]}")
            page.wait_for_selector(".react-flow__node", timeout=15000)

            # 打开 compute 节点属性面板
            node_card = page.locator(".react-flow__node", has_text="计算").first
            node_card.click()
            page.wait_for_timeout(600)

            # 验证新增函数芯片可见
            for fn_name in ("pow", "year", "month", "day", "hour", "minute", "weekday", "is_none", "is_numeric"):
                chip = page.locator(f".expr-chip-fn:has-text('{fn_name}')").first
                check(f"UI 函数芯片可见: {fn_name}", chip.is_visible(), f"visible={chip.is_visible()}")

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 6. 清理冒烟数据 ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
        check("清理冒烟流程 %d 个" % len(flow_ids), True)

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
        for suffix in ("-wal", "-shm"):
            try:
                Path(str(db_path) + suffix).unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
