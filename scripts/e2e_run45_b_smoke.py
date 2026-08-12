#!/usr/bin/env python3
"""Run45-B 冒烟：开放端口调试台多语言调用示例（curl/Python/JavaScript 三语言 tab 一键复制）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5366/8116，仅动这两个端口），结束清理进程、临时库与预览配置。

覆盖（Run45-B 验收）：
1) 打开某流程调试台 → 断言三 tab 存在（lang-tab-curl/python/js），默认选中 curl；
2) curl 输出与改动前模板逐字符一致（回归保护：URL/鉴权头/Content-Type/-d body 全串比对）；
3) 切 Python tab：代码含 requests.post + X-API-Key 头 + 同 URL + json= 参数体 + timeout；
   复制按钮 →「✓ 已复制」反馈 + 剪贴板内容与展示代码逐字符一致；
4) 切 JS tab：代码含 fetch + 同 URL + method/headers/body + await + .then/.catch 错误处理；
   复制状态互不干扰（Python 已复制 → JS 按钮仍为「复制」）；
5) GET 场景（查询输出）：切 GET → 三语均带 params/query 串
   （curl/js URL 带 ?city=Beijing&min_amount=0，python 用 params={...}）；
6) 全程 0 JS error；结束清理（删除冒烟流程/数据源 + 进程 + 临时库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run45_b_smoke.py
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
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E45B_API_PORT", "5366"))
WEB_PORT = int(os.environ.get("E2E45B_WEB_PORT", "8116"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run45B 多语言调用示例冒烟"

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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run45b_{stamp}.db")
    jwt_secret = f"run45b-{stamp}-secret-0123456789abcdef"
    preview_cfg = ROOT / "frontend" / "d45b-preview.config.ts"
    admin_token = ""
    flow_id = ds_id = 0
    ext_db = Path(f"/tmp/datasail_run45b_ext_{stamp}.db")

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
        env["DATASAIL_JWT_SECRET"] = jwt_secret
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

        # ---------- 1. O4 首登改密适配 + 准备数据源/带 start 参数流程 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        ext_db = Path(f"/tmp/datasail_run45b_ext_{stamp}.db")
        conn = sqlite3.connect(ext_db)
        conn.executescript(
            "CREATE TABLE t (id INTEGER PRIMARY KEY, city TEXT, amount REAL);"
            "INSERT INTO t VALUES (1, 'Beijing', 88.5), (2, 'Shanghai', 12.0);"
        )
        conn.commit()
        conn.close()
        st, ds = http(
            "/api/datasources", "POST",
            {"name": f"Run45B-DS-{stamp}", "db_type": "sqlite", "options": {"path": str(ext_db)}},
            admin_token,
        )
        check("API 建 sqlite 数据源 → 201", st == 201 and ds.get("id"), str(st))
        ds_id = ds.get("id", 0)
        dsl = {
            "nodes": [
                {
                    "id": "s1", "type": "start", "label": "开始",
                    "config": {
                        "params": [
                            {"name": "city", "type": "string", "required": True, "default": None, "description": "城市"},
                            {"name": "min_amount", "type": "float", "required": False, "default": 0, "description": "最低金额"},
                        ]
                    },
                },
                {
                    "id": "n1", "type": "sql_source", "label": "查城市",
                    "config": {"datasource_id": ds_id, "sql": "SELECT city, amount FROM t WHERE city = '{{city}}' AND amount >= {{min_amount}}", "params": {}},
                },
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "s1", "target": "n1"}, {"id": "e2", "source": "n1", "target": "n2"}],
        }
        st, fl = http("/api/flows", "POST", {"name": f"Run45B-Flow-{stamp}", "description": "", "dsl": dsl}, admin_token)
        check("API 建流程（start 带 city/min_amount 参数）→ 201", st == 201 and fl.get("id"), str(st))
        flow_id = fl.get("id", 0)
        st, _ = http(f"/api/flows/{flow_id}/publish", "POST", token=admin_token)
        check("API 发布 v1 → 200", st == 200, str(st))

        # ---------- 2. UI：调试台三语言 tab + 复制 + GET 场景 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        open_url = f"{BASE}/api/open/{flow_id}/v1"
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + "/#/apikeys")
            page.wait_for_selector("text=打开调试台", timeout=10000)
            page.click("text=打开调试台")
            page.wait_for_selector("text=在线调试台", timeout=10000)

            # 等参数表单（openapi 文档加载完成后渲染）+ 示例代码生成
            page.wait_for_selector('input[placeholder="城市"]', timeout=10000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=debug-example-code]')?.textContent?.length > 0",
                timeout=10000,
            )

            # --- 2.1 三 tab 存在 + 默认 curl ---
            for tid in ("lang-tab-curl", "lang-tab-python", "lang-tab-js"):
                check(f"三 tab 存在：{tid}", page.locator(f"[data-testid={tid}]").count() == 1)
            check("默认选中 curl（aria-pressed）",
                  page.locator("[data-testid=lang-tab-curl]").get_attribute("aria-pressed") == "true")

            # 填 city 参数 → parsed = {city: Beijing, min_amount: 0}
            page.fill('input[placeholder="城市"]', "Beijing")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=debug-example-code]')?.textContent?.includes('Beijing')",
                timeout=5000,
            )

            # --- 2.2 curl 回归保护：与改动前模板逐字符一致 ---
            token = page.evaluate("localStorage.getItem('datasail_token')") or ""
            expected_curl = (
                f"curl -X POST '{open_url}' \\\n"
                f"  -H 'Authorization: Bearer {token}' \\\n"
                "  -H 'Content-Type: application/json' \\\n"
                "  -d '{\"city\":\"Beijing\",\"min_amount\":0}'"
            )
            curl_text = page.locator("[data-testid=debug-example-code]").inner_text()
            check("curl tab：与改动前输出逐字符一致（URL/鉴权/body 全串）", curl_text == expected_curl,
                  f"len={len(curl_text)} vs {len(expected_curl)}")

            # --- 2.3 Python tab：requests.post + X-API-Key + 同 URL + json= + timeout ---
            page.click("[data-testid=lang-tab-python]")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=debug-example-code]')?.textContent?.includes('requests.post')",
                timeout=5000,
            )
            py_text = page.locator("[data-testid=debug-example-code]").inner_text()
            py_checks = {
                "Python：requests.post": "requests.post(" in py_text,
                "Python：X-API-Key 头": f"'X-API-Key': '{token}'," in py_text,
                "Python：同 URL": open_url in py_text,
                "Python：json= 参数体": 'json={"city": "Beijing", "min_amount": 0},' in py_text,
                "Python：timeout=30": "timeout=30," in py_text,
                "Python：import requests": py_text.startswith("import requests"),
            }
            for name, ok in py_checks.items():
                check(name, ok)

            # 复制 → 反馈 + 剪贴板与展示逐字符一致
            page.click("[data-testid=debug-copy-example-python]")
            page.wait_for_timeout(300)
            btn_py = page.locator("[data-testid=debug-copy-example-python]")
            check("Python 复制按钮反馈「✓ 已复制」", "已复制" in btn_py.inner_text(), btn_py.inner_text())
            clip = page.evaluate("navigator.clipboard.readText()")
            check("Python：剪贴板内容与展示代码逐字符一致", clip == py_text, f"clip_len={len(clip)}")

            # --- 2.4 JS tab：fetch + 同 URL + await + .then/.catch；复制状态互不干扰 ---
            page.click("[data-testid=lang-tab-js]")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=debug-example-code]')?.textContent?.includes('fetch(')",
                timeout=5000,
            )
            js_text = page.locator("[data-testid=debug-example-code]").inner_text()
            js_checks = {
                "JS：fetch + 同 URL": f"fetch('{open_url}', {{" in js_text,
                "JS：method POST": "method: 'POST'," in js_text,
                "JS：X-API-Key 头": f"'X-API-Key': '{token}'," in js_text,
                "JS：body JSON.stringify": 'body: JSON.stringify({"city":"Beijing","min_amount":0}),' in js_text,
                "JS：await 读响应": ".then(async (resp) => {" in js_text and "const data = await resp.json()" in js_text,
                "JS：.catch 错误处理": ".catch((err) => console.error('调用失败：', err))" in js_text,
            }
            for name, ok in js_checks.items():
                check(name, ok)
            btn_js = page.locator("[data-testid=debug-copy-example-js]")
            check("JS 复制按钮独立状态（Python 已复制 → JS 仍为「复制」）",
                  "已复制" not in btn_js.inner_text(), btn_js.inner_text())
            page.click("[data-testid=debug-copy-example-js]")
            page.wait_for_timeout(300)
            check("JS 复制按钮反馈「✓ 已复制」", "已复制" in btn_js.inner_text(), btn_js.inner_text())

            # --- 2.5 GET 场景：三语均带 params/query 串 ---
            page.click("[data-testid=debug-method-GET]")
            page.wait_for_timeout(400)
            page.click("[data-testid=lang-tab-curl]")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=debug-example-code]')?.textContent?.includes('?city=Beijing&min_amount=0')",
                timeout=5000,
            )
            curl_get = page.locator("[data-testid=debug-example-code]").inner_text()
            check("GET curl：URL 带 query 串", "?city=Beijing&min_amount=0" in curl_get and curl_get.startswith("curl '"))
            page.click("[data-testid=lang-tab-python]")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=debug-example-code]')?.textContent?.includes('requests.get')",
                timeout=5000,
            )
            py_get = page.locator("[data-testid=debug-example-code]").inner_text()
            check("GET Python：params= 字典带参数", "requests.get(" in py_get and 'params={"city": "Beijing", "min_amount": 0},' in py_get)
            page.click("[data-testid=lang-tab-js]")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=debug-example-code]')?.textContent?.includes(\"method: 'GET'\")",
                timeout=5000,
            )
            js_get = page.locator("[data-testid=debug-example-code]").inner_text()
            check("GET JS：URL 带 query 串 + method GET", "?city=Beijing&min_amount=0" in js_get and "method: 'GET'," in js_get)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 3. 清理：删除冒烟流程/数据源 ----------
        st, _ = http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
        check("清理：删除冒烟流程", st in (200, 204), str(st))
        st, _ = http(f"/api/datasources/{ds_id}", "DELETE", token=admin_token)
        check("清理：删除冒烟数据源", st in (200, 204), str(st))

    finally:
        _kill_ports()
        for p in (db_path, ext_db, preview_cfg):
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        print(f"{PREFIX}：临时库与预览配置已清理")

    total = len(passed) + len(failed)
    print(f"\nSMOKE_TOTAL={total} PASS={len(passed)} FAIL={len(failed)}")
    if failed:
        print("FAILED:", " | ".join(failed))
        sys.exit(1)
    print("SMOKE_TOTAL_FAIL=0")


if __name__ == "__main__":
    sys.exit(main())
