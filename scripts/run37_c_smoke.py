#!/usr/bin/env python3
"""Run37-C E2E 冒烟：Webhook 投递详情 payload 回显（请求体快照 + 详情弹窗）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口），结束清理进程与临时文件。
用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/run37_c_smoke.py

覆盖（Run37-C 验收）：
1) API：成功触发一次投递（本地 mock 接收器 POST payload）→ 落库含 request_body
   （payload 原样 JSON 快照）+ ip；详情端点回读完整记录（request_body /
   response_snippet / response_status / ip / created_at）；列表端点保持轻量
   （items 不含 request_body / ip）；
2) API：失败投递同样落 request_body + 响应片段（1s/5s/30s 退避 4 次尝试，
   详情回读失败片段非空）；
3) UI：流程编辑器 → Webhook 弹窗 → 投递条目「详情」→ 弹窗显示请求体
   （JSON 格式化，含 payload 内容）与响应片段（原文）+ 复制按钮；
4) 全程 0 JS 错误；结束清理（进程、隔离库、数据文件、预览配置）。
"""
from __future__ import annotations

import json
import os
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
API_PORT = int(os.environ.get("E2E37C_API_PORT", "5300"))
WEB_PORT = int(os.environ.get("E2E37C_WEB_PORT", "8050"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run37C 投递详情冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 150):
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
            return e.code, json.loads(e.read() or b"null")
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


def _setup_flow(client, admin_token: str, *, dsl: dict, name: str) -> tuple[int, str]:
    st, r = api("/api/flows", "POST", {"name": name, "dsl": dsl}, admin_token)
    assert st == 201, (st, r)
    flow_id = r["id"]
    st, _ = api(f"/api/flows/{flow_id}/publish", "POST", {}, admin_token)
    assert st == 200, st
    st, r = api(f"/api/flows/{flow_id}/webhook", "POST", {"with_secret": False}, admin_token)
    assert st == 200 and r.get("url"), (st, r)
    return flow_id, r["url"]


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run37c_{stamp}.db")
    data_file = Path(f"/tmp/datasail_run37c_{stamp}_data.db")
    preview_cfg = ROOT / "frontend" / "d37c-preview.config.ts"
    backend_proc = frontend_proc = None
    admin_token = ""
    success_flow_id = fail_flow_id = 0
    success_delivery_id = fail_delivery_id = 0

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run37c-{stamp}-secret-0123456789abcdef"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            cwd=ROOT / "backend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(backend_proc.pid)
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

        # ---------- 1. O4 首登改密适配 + 登录 ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # ---------- 2. 成功流程：sqlite 数据源（有表）+ 流程 + webhook ----------
        st, ds = api("/api/datasources", "POST", {"name": "冒烟库", "db_type": "sqlite", "options": {"path": str(data_file)}}, admin_token)
        assert st == 201, (st, ds)
        ds_id = ds["id"]
        conn = sqlite3.connect(str(data_file))
        try:
            conn.execute("CREATE TABLE t1 (x INTEGER, y TEXT)")
            conn.execute("INSERT INTO t1 VALUES (1, 'a'), (2, 'b')")
            conn.commit()
        finally:
            conn.close()
        dsl_ok = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查", "config": {"datasource_id": ds_id, "sql": "SELECT * FROM t1", "params": {}}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        success_flow_id, url_ok = _setup_flow(api, admin_token, dsl=dsl_ok, name=f"Run37C成功-{stamp}")
        check("API：成功流程 + 发布 + Webhook 就绪", True, f"flow={success_flow_id}")

        # ---------- 3. 本地 mock 接收器触发一次投递（payload 原样 JSON） ----------
        payload = {"city": "Beijing", "seq": 42, "note": "对接方排查"}
        t0 = time.time()
        st, r = api(url_ok, "POST", payload, timeout=150)
        dur = time.time() - t0
        check("API：触发成功投递（本地 mock 接收器）", st == 200, f"status={st} dur={dur:.1f}s")

        st, rows = api(f"/api/flows/{success_flow_id}/webhook/deliveries", token=admin_token)
        assert st == 200, st
        items = rows["items"]
        assert len(items) == 1, items
        success_delivery_id = items[0]["id"]
        check("API：成功投递落库 1 条", items[0]["status"] == "success", f"id={success_delivery_id}")
        check("API：列表端点保持轻量（不含 request_body/ip）", "request_body" not in items[0] and "ip" not in items[0])

        # ---------- 4. 详情端点回读完整记录 ----------
        st, d = api(f"/api/flows/{success_flow_id}/webhook/deliveries/{success_delivery_id}", token=admin_token)
        assert st == 200, (st, d)
        check("API：详情回读 request_body 与 payload 一致", json.loads(d["request_body"]) == payload, f"body={d['request_body'][:60]}")
        check("API：详情回读 ip / response_status / created_at", bool(d["ip"]) and d["response_status"] == 200 and bool(d["created_at"]), f"ip={d.get('ip')}")
        check("API：成功投递 response_snippet 为空串", d["response_snippet"] == "")

        # ---------- 5. 失败投递同样落 request_body + 响应片段（4 次尝试 ~40s） ----------
        dsl_fail = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查", "config": {"datasource_id": ds_id, "sql": "SELECT * FROM t_missing", "params": {}}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        fail_flow_id, url_fail = _setup_flow(api, admin_token, dsl=dsl_fail, name=f"Run37C失败-{stamp}")
        t0 = time.time()
        st, r = api(url_fail, "POST", {"city": "Guangzhou"}, timeout=150)
        dur = time.time() - t0
        check("API：触发失败运行（同步 4 次尝试后返回 400）", st == 400, f"status={st} dur={dur:.0f}s")
        st, rows = api(f"/api/flows/{fail_flow_id}/webhook/deliveries", token=admin_token)
        items = rows["items"]
        assert len(items) == 4, items
        fail_delivery_id = items[0]["id"]
        st, d = api(f"/api/flows/{fail_flow_id}/webhook/deliveries/{fail_delivery_id}", token=admin_token)
        assert st == 200, st
        check("API：失败投递详情含请求体快照", json.loads(d["request_body"]) == {"city": "Guangzhou"})
        check("API：失败投递详情响应片段非空", bool(d["response_snippet"]), d["response_snippet"][:50])

        # ---------- 6. UI：投递条目「详情」→ 弹窗显示请求体（JSON 格式化）+ 响应片段 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            check("UI：admin 登录成功", True)

            # 成功投递 → 详情弹窗：请求体 JSON 格式化 + IP + 复制按钮
            page.goto(BASE + f"/#/flows/{success_flow_id}")
            page.wait_for_selector("button:has-text('Webhook')", timeout=15000)
            page.click("button:has-text('Webhook')")
            page.wait_for_selector(f".ds-modal-in [data-testid='delivery-detail-{success_delivery_id}']", timeout=10000)
            check("UI：投递条目出现「详情」按钮", True)
            page.click(f"[data-testid='delivery-detail-{success_delivery_id}']")
            page.wait_for_selector("[data-testid='delivery-detail-modal']", timeout=10000)
            body = page.locator("[data-testid='delivery-detail-body']")
            body_txt = body.inner_text()
            check("UI：详情弹窗请求体为格式化 JSON（含 payload 字段）", '"city": "Beijing"' in body_txt and '"seq": 42' in body_txt, body_txt[:60].replace("\n", " "))
            check("UI：详情弹窗显示调用方 IP", page.locator("[data-testid='delivery-detail-ip']").inner_text().strip() != "—")
            check("UI：详情弹窗显示投递时间", page.locator("[data-testid='delivery-detail-time']").inner_text().strip() != "")
            check("UI：详情弹窗有「复制请求体」按钮", page.locator("[data-testid='delivery-detail-copy-body']").count() == 1)
            check("UI：成功投递响应片段占位提示", "成功投递无响应片段" in page.locator("[data-testid='delivery-detail-snippet']").inner_text())

            # 失败投递 → 详情弹窗：响应片段原文 + 请求体
            page.goto(BASE + f"/#/flows/{fail_flow_id}")
            page.wait_for_selector("button:has-text('Webhook')", timeout=15000)
            page.click("button:has-text('Webhook')")
            page.wait_for_selector(f".ds-modal-in [data-testid='delivery-detail-{fail_delivery_id}']", timeout=10000)
            page.click(f"[data-testid='delivery-detail-{fail_delivery_id}']")
            page.wait_for_selector("[data-testid='delivery-detail-modal']", timeout=10000)
            snippet = page.locator("[data-testid='delivery-detail-snippet']").inner_text()
            check("UI：失败详情弹窗响应片段为原文（非占位）", snippet and "成功投递无响应片段" not in snippet, snippet[:50])
            fail_body = page.locator("[data-testid='delivery-detail-body']").inner_text()
            check("UI：失败详情弹窗请求体同样回显", '"city": "Guangzhou"' in fail_body)

            real = [e for e in js_errors + page_errors if "favicon" not in e.lower()]
            check("全程 0 JS error", len(real) == 0, "; ".join(real[:3]))
            browser.close()

    except Exception as e:
        failed.append(f"异常中断: {e}")
        raise
    finally:
        _kill_ports()
        for f in (db_path, data_file, preview_cfg):
            try:
                f.unlink()
            except OSError:
                pass

    print(f"\n{PREFIX}：{len(passed)} PASS / {len(failed)} FAIL")
    for f in failed:
        print("  FAIL " + f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
