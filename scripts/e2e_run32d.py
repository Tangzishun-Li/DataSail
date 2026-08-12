#!/usr/bin/env python3
"""Run32-D E2E 冒烟：开放端口调用审计落库（IP/Key/状态/耗时 + 节流防暴涨）+ 审计页渲染。

自管模式（端口 5304/8054 自起自清，绝不动用户 :8000）：全新隔离库 + 全新后端 + vite preview
前端 + O4 首登改密适配。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run32d.py

覆盖（验收逐条）：
1) API Key 调一次开放端口 execute 成功 → audit_logs 新增一条 open_execute，
   detail 含 IP/Key 名称与 id/status=success/耗时 ms/version，resource_id=flow_id；
2) 错误 Key 调用失败 → open_auth_fail 一条（含 IP）；
3) 高频连调 4 次 → open_execute 仅 1 条（节流生效，同 Key+flow 每分钟最多 1 条）；
4) openapi.json 文档访问 → open_doc 一条；
5) UI 审计页：新 action 渲染中文标签「开放端口调用」，筛选下拉含新类型，详情可见
   status/duration_ms；全程 0 JS error；结束清理（进程/隔离库/预览配置）。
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
BASE = "http://127.0.0.1:8054"
API = "http://127.0.0.1:5304"
PORTS = (5304, 8054)

PREFIX = "Run32D开放端口审计冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", headers: dict | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2 ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run32d_{stamp}.db")
    ext = Path(f"/tmp/datasail_run32d_ext_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d32d-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 全新后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            "    port: 8054,\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            "      '/api': { target: 'http://127.0.0.1:5304', changeOrigin: true },\n"
            "      '/share': { target: 'http://127.0.0.1:5304', changeOrigin: true },\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run32d-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = "http://127.0.0.1:5304"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5304", "--log-level", "warning"],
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
        check("自管服务就绪（后端 5304 + 前端 8054）", _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配 ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login)
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # ---------- 2. 造数据：数据源 + 流程 + 发布 v1 + API Key ----------
        dsl = {
            "nodes": [
                {
                    "id": "n1", "type": "sql_source", "label": "查客户",
                    "config": {
                        "datasource_id": 1,
                        "sql": "SELECT name, amount FROM customers WHERE city = '{{city}}' AND amount >= {{min_amount}}",
                        "params": {"city": "input.city", "min_amount": "input.min_amount"},
                    },
                },
                {
                    "id": "n2", "type": "output", "label": "输出",
                    "config": {"fields": [{"field": "name", "as": "customerName"}, {"field": "amount", "as": "total"}]},
                },
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        ext = Path(f"/tmp/datasail_run32d_ext_{stamp}.db")
        import sqlite3

        conn = sqlite3.connect(ext)
        conn.executescript(
            "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);"
            "INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing'), (2, 'Bob', 300.0, 'Shanghai');"
        )
        conn.commit()
        conn.close()

        st, _ = api("/api/datasources", "POST",
                    {"name": "库", "db_type": "sqlite", "options": {"path": str(ext)}}, token)
        assert st in (200, 201), f"datasource {st}"
        st, f = api("/api/flows", "POST", {"name": "开放审计流程", "description": "Run32-D 冒烟", "dsl": dsl}, token)
        assert st in (200, 201), f"flow {st}"
        flow_id = f["id"]
        st, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        assert st in (200, 201), f"publish {st}"
        st, k = api("/api/apikeys", "POST",
                    {"name": "冒烟key", "flow_id": flow_id, "rate_limit_per_minute": 60}, token)
        assert st in (200, 201), f"apikey {st}"
        raw_key = k["key"]
        kh = {"Authorization": f"Bearer {raw_key}"}
        check("API 造数就绪（数据源/流程/发布/Key）", True)

        # ---------- 3. 开放端口调用：成功 / 鉴权失败 / 高频节流 / 文档 ----------
        body = {"city": "Beijing", "min_amount": 100}
        st, _ = api(f"/api/open/{flow_id}/v1", "POST", body, headers=kh)
        check("① Key 调 execute 成功 200", st == 200, f"st={st}")
        st, _ = api(f"/api/open/{flow_id}/v1", "POST", body, headers={"Authorization": "Bearer ds_live_wrong_key"})
        check("② 错误 Key 调用被拒 401", st == 401, f"st={st}")
        for i in range(3):
            st, _ = api(f"/api/open/{flow_id}/v1", "POST", body, headers=kh)
            assert st == 200, f"高频第{i}次 st={st}"
        st, _ = api(f"/api/open/{flow_id}/v1/openapi.json", headers=kh)
        check("④ openapi.json 文档访问 200", st == 200, f"st={st}")

        # ---------- 4. API 断言 audit_logs ----------
        st, aud = api("/api/admin/audit-logs?action=open_execute", token=token)
        check("审计接口：open_execute 命中 1 条（4 次调用节流为 1）",
              st == 200 and aud["total"] == 1, f"total={aud.get('total')}")
        row = aud["items"][0]
        d = row["detail"]
        check("① 审计行：resource=open/flow_id 归属",
              row["resource_type"] == "open" and row["resource_id"] == flow_id)
        check("① 审计行：IP/key_id/key_name/status/耗时/version 齐备",
              d.get("ip") == "127.0.0.1"
              and d.get("key_id") == k["id"]
              and d.get("key_name") == "冒烟key"
              and d.get("status") == "success"
              and isinstance(d.get("duration_ms"), int)
              and d.get("version") == "v1",
              f"detail={json.dumps(d, ensure_ascii=False)[:200]}")
        check("① 审计行：Key 调用不归属用户（user_id 空）", row["user_id"] is None)

        st, aud = api("/api/admin/audit-logs?action=open_auth_fail", token=token)
        check("② 鉴权失败审计 1 条（含 IP）",
              st == 200 and aud["total"] == 1 and aud["items"][0]["detail"].get("ip") == "127.0.0.1"
              and aud["items"][0]["detail"].get("reason"),
              f"detail={json.dumps(aud['items'][0]['detail'], ensure_ascii=False)}")

        st, aud = api("/api/admin/audit-logs?action=open_doc", token=token)
        check("④ 文档访问审计 1 条（open_doc）", st == 200 and aud["total"] == 1, f"total={aud.get('total')}")

        # ---------- 5. UI：审计页渲染新 action ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)

            page.goto(BASE + "/#/audit-logs")
            page.wait_for_selector("table.tbl tbody tr", timeout=30000)
            page.wait_for_timeout(600)

            # 操作筛选下拉包含新类型「开放端口调用」
            opts = page.locator("select").nth(0).locator("option").all_inner_texts()
            check("⑤ UI：操作筛选下拉含「开放端口调用」", "开放端口调用" in opts, "/".join(opts))
            page.locator("select").nth(0).select_option("open_execute")
            page.get_by_role("button", name="查询", exact=True).click()
            page.wait_for_function(
                "document.querySelectorAll('table.tbl tbody tr').length === 1", timeout=8000
            )
            txt = page.locator("table.tbl tbody tr").nth(0).inner_text()
            check("⑤ UI：筛选 open_execute → 1 行，标签与详情可见",
                  "开放端口调用" in txt and "开放端口" in txt
                  and "status=success" in txt and "duration_ms" in txt and "冒烟key" in txt,
                  txt[:120].replace("\n", "/"))
            page.screenshot(path=str(ROOT / "docs" / "screenshots" / "run32-d-open-audit" / "audit-row.png"))
            # 资源类型列显示「开放端口」
            page.locator("select").nth(0).select_option("")
            page.locator("select").nth(1).select_option("open")
            page.get_by_role("button", name="查询", exact=True).click()
            page.wait_for_function(
                "document.querySelectorAll('table.tbl tbody tr').length >= 1", timeout=8000
            )
            txt2 = page.locator("table.tbl tbody tr").nth(0).inner_text()
            check("⑤ UI：资源筛选 open → 行含「开放端口」资源标签", "开放端口" in txt2, txt2[:80].replace("\n", "/"))

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("⑤ 全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("⑤ 全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        for proc in (backend_proc, frontend_proc):
            if proc and proc.poll() is None:
                proc.terminate()
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        for p in (db_path, ext):
            if p.exists():
                p.unlink()

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        print("失败项：")
        for f in failed:
            print("  - " + f)
        sys.exit(1)


if __name__ == "__main__":
    main()
