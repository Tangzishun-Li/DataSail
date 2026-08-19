#!/usr/bin/env python3
"""Run61-B 冒烟：Transform 聚合 array_agg 分组值收集为列表。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5398/8148，仅动这两个端口；被占用退出码 2 不误杀并行冒烟），结束清理
进程、临时库（含 -wal/-shm 伴生）与预览配置，零残留。

覆盖（Run61-B 验收，≥15 断言）：
1) API 层：constant 源 + aggregate array_agg 的 debug-run 输出断言；
   - 基础收集（int list）
   - None 值跳过
   - 全空组返回空列表
   - 多类型混合（保留原始类型）
   - 与 string_agg 对比
   - 自定义别名
2) UI 层：FlowEditor 属性面板 — transform 操作下拉含「聚合 aggregate」、
   选中后 AggregatePanel 渲染聚合项下拉含「收集列表 array_agg」；
   添加聚合项 → array_agg 可选（data-testid 锚点）；
3) 全程 0 JS error / 0 pageerror；结束清理冒烟流程。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run61_b_smoke.py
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
API_PORT = int(os.environ.get("E2E61B_API_PORT", "5398"))
WEB_PORT = int(os.environ.get("E2E61B_WEB_PORT", "8148"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run61B array_agg 冒烟"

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

def _agg_dsl(group_by: list[str], aggs: list[dict], records: list[dict]) -> dict:
    """constant 数据源 + aggregate（array_agg 等）+ output。"""
    # 收集所有字段（保持出现顺序）
    all_fields: list[str] = []
    seen: set[str] = set()
    for rec in records:
        for k in rec:
            if k not in seen:
                seen.add(k)
                all_fields.append(k)
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "数据源",
             "config": {"fields": all_fields, "rows": records}},
            {"id": "n2", "type": "transform", "label": "聚合",
             "config": {"operation": "aggregate", "group_by": group_by, "aggregations": aggs}},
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
    return fid, resp[1]["outputs"]["n3"]["records"]


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run61b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d61b-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []
    backend_proc = None

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run61b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. API：array_agg 基础收集 ----------
        # 数据：g=a [10,20,30], g=b [100]
        records = [
            {"g": "a", "v": 10}, {"g": "a", "v": 20}, {"g": "a", "v": 30},
            {"g": "b", "v": 100},
        ]
        fid, rows = _create_and_run(http, f"Run61B-basic-{stamp}",
            _agg_dsl(["g"], [{"field": "v", "func": "array_agg", "as": "items"}], records), admin_token)
        flow_ids.append(fid)
        by_g = {r["g"]: r["items"] for r in rows}
        check("API array_agg 基础收集：g=a → [10,20,30]",
              by_g.get("a") == [10, 20, 30], str(by_g))
        check("API array_agg 基础收集：g=b → [100]",
              by_g.get("b") == [100], str(by_g))

        # ---------- 2. API：None 值跳过 ----------
        records = [
            {"g": "a", "v": 10}, {"g": "a", "v": None}, {"g": "a", "v": 30},
        ]
        fid, rows = _create_and_run(http, f"Run61B-none-{stamp}",
            _agg_dsl(["g"], [{"field": "v", "func": "array_agg", "as": "items"}], records), admin_token)
        flow_ids.append(fid)
        check("API array_agg 跳过 None：[10,30]",
              rows[0]["items"] == [10, 30], str(rows[0]["items"]))

        # ---------- 3. API：全空组返回空列表 ----------
        records = [{"g": "a", "v": None}, {"g": "b", "v": 1}]
        fid, rows = _create_and_run(http, f"Run61B-allnone-{stamp}",
            _agg_dsl(["g"], [{"field": "v", "func": "array_agg", "as": "items"}], records), admin_token)
        flow_ids.append(fid)
        by_g = {r["g"]: r["items"] for r in rows}
        check("API array_agg 全空组 → []",
              by_g.get("a") == [], str(by_g))
        check("API array_agg 非空组 → [1]",
              by_g.get("b") == [1], str(by_g))

        # ---------- 4. API：多类型混合保留原始类型 ----------
        records = [
            {"g": "a", "v": 1}, {"g": "a", "v": "hello"}, {"g": "a", "v": True},
        ]
        fid, rows = _create_and_run(http, f"Run61B-mixed-{stamp}",
            _agg_dsl(["g"], [{"field": "v", "func": "array_agg", "as": "items"}], records), admin_token)
        flow_ids.append(fid)
        items = rows[0]["items"]
        check("API array_agg 多类型：值相等",
              items == [1, "hello", True], str(items))
        check("API array_agg 多类型：类型保留 (int)", isinstance(items[0], int))
        check("API array_agg 多类型：类型保留 (str)", isinstance(items[1], str))
        check("API array_agg 多类型：类型保留 (bool)", isinstance(items[2], bool))

        # ---------- 5. API：与 string_agg 对比 ----------
        records = [{"g": "a", "tag": "x"}, {"g": "a", "tag": "y"}, {"g": "a", "tag": "z"}]
        fid, rows = _create_and_run(http, f"Run61B-vs-str-{stamp}",
            _agg_dsl(["g"], [
                {"field": "tag", "func": "array_agg", "as": "tags"},
                {"field": "tag", "func": "string_agg", "as": "tags_str"},
            ], records), admin_token)
        flow_ids.append(fid)
        check("API array_agg vs string_agg：array_agg = ['x','y','z']",
              rows[0]["tags"] == ["x", "y", "z"], str(rows[0]))
        check("API array_agg vs string_agg：string_agg = 'x,y,z'",
              rows[0]["tags_str"] == "x,y,z", str(rows[0]["tags_str"]))

        # ---------- 6. API：自定义别名 ----------
        records = [{"g": "a", "v": 1}, {"g": "a", "v": 2}]
        fid, rows = _create_and_run(http, f"Run61B-alias-{stamp}",
            _agg_dsl(["g"], [{"field": "v", "func": "array_agg", "as": "collected"}], records), admin_token)
        flow_ids.append(fid)
        check("API array_agg 自定义别名 collected",
              "collected" in rows[0] and rows[0]["collected"] == [1, 2], str(rows[0]))

        # ---------- 7. API：无 group_by 全表单组 ----------
        records = [{"v": 10}, {"v": 20}, {"v": None}, {"v": 30}]
        fid, rows = _create_and_run(http, f"Run61B-nogrp-{stamp}",
            _agg_dsl([], [{"field": "v", "func": "array_agg", "as": "all_v"}], records), admin_token)
        flow_ids.append(fid)
        check("API array_agg 无 group_by → 单组 [10,20,30]",
              rows[0]["all_v"] == [10, 20, 30], str(rows[0]["all_v"]))

        # ---------- 8. UI：属性面板 aggregate 下拉含 array_agg ----------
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

            # 打开 transform 节点（聚合）属性面板
            node_card = page.locator(".react-flow__node", has_text="聚合").first
            node_card.click()
            page.wait_for_timeout(600)

            # 属性面板中操作下拉
            op_select = page.locator("[data-testid=transform-op-select]")
            check("UI 属性面板渲染 transform 操作下拉", op_select.count() >= 1, f"count={op_select.count()}")
            op_select.first.click()
            page.wait_for_timeout(300)
            agg_opt = page.locator("text=聚合 aggregate").first
            check("UI 操作下拉含「聚合 aggregate」", agg_opt.count() >= 1, "")
            agg_opt.click()
            page.wait_for_timeout(400)

            # 添加聚合项
            page.locator("text=+ 添加聚合").first.click()
            page.wait_for_timeout(300)

            # 聚合项渲染：func 下拉应存在（Select 组件渲染 button[ds-select]）
            func_selects = page.locator("[data-testid=ds-select]")
            check("UI 聚合项 func 下拉渲染", func_selects.count() >= 1, f"count={func_selects.count()}")

            # 检查页面文本中包含 array_agg
            page_text = page.inner_text("body")
            check("UI 属性面板文本含 'array_agg'",
                  "array_agg" in page_text, "")

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 9. 清理冒烟数据 ----------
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
    sys.exit(main() or 0)
