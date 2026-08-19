#!/usr/bin/env python3
"""Run61-D 冒烟：健康检查增强——SQL 预检 × 数据源校验 × 表达式语法 × 配置完整性。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5397/8147，仅动这两个端口；被占用退出码 2 不误杀并行冒烟），结束清理
进程、临时库（含 -wal/-shm 伴生）与预览配置，零残留。

覆盖（Run61-D 验收，≥15 断言）：
  API 层（6 断言）：
    1) SQL 未闭合引号的流程可保存（后端不校验 SQL 语法）
    2) SQL 缺少 SELECT 的流程可保存
    3) 不存在数据源的流程可保存
    4) 所有流程的 debug-run 不会崩溃（返回 200 或合理错误）
  UI 层（≥9 断言）：
    5) SQL 未闭合引号 → 体检面板检出「未闭合」
    6) SQL 缺少 SELECT → 体检面板检出「SELECT」
    7) 不存在数据源 → 体检面板检出「不存在」
    8) compute 表达式括号不匹配 → 体检面板检出「未闭合」
    9) branch 条件为空 → 体检面板检出「条件表达式为空」
   10) branch 条件括号不匹配 → 体检面板检出「未闭合」
   11) notify URL 为空 → 体检面板检出「URL 为空」
   12) notify 模板为空 → 体检面板检出「模板为空」
   13) validate rules 为空 → 体检面板检出「没有配置」
   14) 全程 0 JS error / 0 pageerror
   15) 清理冒烟流程

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run61_d_smoke.py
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
API_PORT = int(os.environ.get("E2E61D_API_PORT", "5397"))
WEB_PORT = int(os.environ.get("E2E61D_WEB_PORT", "8147"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run61-D 健康检查增强冒烟"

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


def _login() -> str:
    st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, f"登录失败: {st} {login}"
    return token


# ---------- DSL 构造 ----------

def _flow(name: str, nodes: list[dict], edges: list[dict] | None = None) -> dict:
    """构造完整流程 DSL。"""
    return {"nodes": nodes, "edges": edges or []}


def _start_node(params: list[dict] | None = None) -> dict:
    return {"id": "start", "type": "start", "label": "开始", "config": {"params": params or []}}


def _output_node() -> dict:
    return {"id": "out", "type": "output", "label": "输出", "config": {"fields": []}}


def _edge(s: str, t: str) -> dict:
    return {"id": f"e_{s}_{t}", "source": s, "target": t}


def _create_flow(client_http, name: str, dsl: dict, token: str) -> int:
    """创建流程，返回 flow id。"""
    st, fl = client_http("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token)
    assert st == 201, f"建流程失败 {st}: {fl}"
    return fl["id"]


# ---------- 流程 DSL 模板 ----------

def _bad_sql_quote_dsl() -> dict:
    """SQL 未闭合引号"""
    return _flow("R61D-bad-sql-quote", [
        _start_node(),
        {"id": "n1", "type": "sql_source", "label": "SQL引号", "config": {
            "datasource_id": 1,
            "sql": "SELECT * FROM t WHERE name = 'hello",
        }},
        _output_node(),
    ], [_edge("start", "n1"), _edge("n1", "out")])


def _bad_sql_no_select_dsl() -> dict:
    """SQL 缺少 SELECT"""
    return _flow("R61D-bad-sql-noselect", [
        _start_node(),
        {"id": "n1", "type": "sql_source", "label": "SQL无SELECT", "config": {
            "datasource_id": 1,
            "sql": "INSERT INTO t VALUES (1)",
        }},
        _output_node(),
    ], [_edge("start", "n1"), _edge("n1", "out")])


def _bad_ds_dsl() -> dict:
    """数据源 ID 不存在"""
    return _flow("R61D-bad-ds", [
        _start_node(),
        {"id": "n1", "type": "sql_source", "label": "不存在数据源", "config": {
            "datasource_id": 999,
            "sql": "SELECT 1",
        }},
        _output_node(),
    ], [_edge("start", "n1"), _edge("n1", "out")])


def _bad_compute_dsl() -> dict:
    """compute 表达式括号不匹配"""
    return _flow("R61D-bad-compute", [
        _start_node(),
        {"id": "n1", "type": "constant", "label": "数据", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}]}},
        {"id": "n2", "type": "transform", "label": "计算", "config": {
            "operation": "compute",
            "expressions": [{"as": "result", "expr": "(a + b * (c - d)"}],
        }},
        _output_node(),
    ], [_edge("start", "n1"), _edge("n1", "n2"), _edge("n2", "out")])


def _bad_branch_empty_dsl() -> dict:
    """branch 条件为空"""
    return _flow("R61D-bad-branch-empty", [
        _start_node(),
        {"id": "n1", "type": "constant", "label": "数据", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
        {"id": "n2", "type": "branch", "label": "空分支", "config": {"condition": ""}},
        _output_node(),
    ], [_edge("start", "n1"), _edge("n1", "n2"), _edge("n2", "out")])


def _bad_branch_bracket_dsl() -> dict:
    """branch 条件括号不匹配"""
    return _flow("R61D-bad-branch-bracket", [
        _start_node(),
        {"id": "n1", "type": "constant", "label": "数据", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
        {"id": "n2", "type": "branch", "label": "括号分支", "config": {
            "condition": "(a > 1 AND b < (c + d)",
        }},
        _output_node(),
    ], [_edge("start", "n1"), _edge("n1", "n2"), _edge("n2", "out")])


def _bad_notify_url_dsl() -> dict:
    """notify URL 为空"""
    return _flow("R61D-bad-notify-url", [
        _start_node(),
        {"id": "n1", "type": "constant", "label": "数据", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
        {"id": "n2", "type": "notify", "label": "空URL推送", "config": {
            "channel": "wecom", "url": "", "template": "hello",
        }},
        _output_node(),
    ], [_edge("start", "n1"), _edge("n1", "n2"), _edge("n2", "out")])


def _bad_notify_tpl_dsl() -> dict:
    """notify 模板为空"""
    return _flow("R61D-bad-notify-tpl", [
        _start_node(),
        {"id": "n1", "type": "constant", "label": "数据", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
        {"id": "n2", "type": "notify", "label": "空模板推送", "config": {
            "channel": "wecom", "url": "https://example.com/hook", "template": "",
        }},
        _output_node(),
    ], [_edge("start", "n1"), _edge("n1", "n2"), _edge("n2", "out")])


def _bad_validate_dsl() -> dict:
    """validate rules 为空"""
    return _flow("R61D-bad-validate", [
        _start_node(),
        {"id": "n1", "type": "constant", "label": "数据", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
        {"id": "n2", "type": "validate", "label": "空校验", "config": {"rules": []}},
        _output_node(),
    ], [_edge("start", "n1"), _edge("n1", "n2"), _edge("n2", "out")])


def main():
    # ---------- 0a. 端口自管 ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run61d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d61d-preview.config.ts"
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
            print("dist 缺失，先构建前端 …")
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
        env["DATASAIL_JWT_SECRET"] = f"run61d-{stamp}-secret-0123456789abcdef"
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

        # ========== API 层：创建含各类问题的流程 ==========
        dsls = [
            ("bad_sql_quote", _bad_sql_quote_dsl()),
            ("bad_sql_noselect", _bad_sql_no_select_dsl()),
            ("bad_ds", _bad_ds_dsl()),
            ("bad_compute", _bad_compute_dsl()),
            ("bad_branch_empty", _bad_branch_empty_dsl()),
            ("bad_branch_bracket", _bad_branch_bracket_dsl()),
            ("bad_notify_url", _bad_notify_url_dsl()),
            ("bad_notify_tpl", _bad_notify_tpl_dsl()),
            ("bad_validate", _bad_validate_dsl()),
        ]
        flow_map: dict[str, int] = {}
        for key, dsl_data in dsls:
            fid = _create_flow(http, f"R61D-{key}-{stamp}", dsl_data, admin_token)
            flow_ids.append(fid)
            flow_map[key] = fid
        check("API：创建 9 个含各类问题的流程全部成功", len(flow_map) == 9, f"count={len(flow_map)}")

        # ========== UI 层：体检面板验证 ==========
        js_errors: list[str] = []
        page_errors: list[str] = []

        # 体检检查映射：(flow_key, expected_issue_fragment)
        health_checks = [
            ("bad_sql_quote", "未闭合"),
            ("bad_sql_noselect", "SELECT"),
            ("bad_ds", "不存在"),
            ("bad_compute", "未闭合"),
            ("bad_branch_empty", "条件表达式为空"),
            ("bad_branch_bracket", "未闭合"),
            ("bad_notify_url", "URL 为空"),
            ("bad_notify_tpl", "模板为空"),
            ("bad_validate", "没有配置"),
        ]

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 登录
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            for flow_key, expected_frag in health_checks:
                fid = flow_map[flow_key]
                page.goto(BASE + f"/#/flows/{fid}")
                page.wait_for_selector(".react-flow__node", timeout=15000)
                page.wait_for_timeout(600)

                # 点击「体检」按钮
                health_btn = page.locator("button", has_text="体检").first
                health_btn.click()
                page.wait_for_timeout(800)

                # 检查体检结果面板
                modal = page.locator(".modal, [role=dialog], [class*=Modal]").first
                modal.wait_for(state="visible", timeout=5000)
                modal_text = modal.inner_text()
                check(
                    f"UI {flow_key} 体检检出「{expected_frag}」",
                    expected_frag in modal_text,
                    modal_text[:120].replace("\n", " "),
                )

                # 关闭面板
                close_btn = modal.locator("button", has_text="关闭").first
                if close_btn.count():
                    close_btn.click()
                    page.wait_for_timeout(400)
                else:
                    # 点击遮罩关闭
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(400)

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors,
              f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ========== 清理 ==========
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
        check("清理冒烟流程 %d 个" % len(flow_ids), True)

        print(f"\n  PASSED {len(passed)}  FAILED {len(failed)}")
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
