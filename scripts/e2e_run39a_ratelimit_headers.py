#!/usr/bin/env python3
"""Run39-A E2E 冒烟：开放端口限流响应头规范化（429 Retry-After + X-RateLimit 全量）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（默认端口 5319/8059，可用环境变量 E2E39A_API_PORT / E2E39A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程与临时文件。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \
    scripts/e2e_run39a_ratelimit_headers.py

覆盖（对照验收清单，断言 ≥10）：
1) 限流短路：rate_limit_per_minute=1 的 Key 首次调用 200（X-RateLimit-Limit=1、
   X-RateLimit-Remaining=0），第二次 429——断言响应头
   Retry-After 为数字 ≥0、X-RateLimit-Limit 存在、X-RateLimit-Remaining=0、
   X-DataSail-Run-Id 保留（限流记录照旧落库 status=rate_limited）；
2) 成功响应头：limit=60 Key 调用 200 → X-RateLimit-Limit=60、Remaining=59；
3) 白名单拒绝 403：allow_ips 限定 Key（来源不匹配）→ 403 且回显
   X-RateLimit-Limit/Remaining（peek 不消耗额度）；
4) 全程 0 JS console error / 0 页面异常（打开文档页验证渲染不炸）；
5) 结束清理（进程、预览配置、隔离库）。

限流短路先例：scripts/e2e_monitor.py 的「1/min Key 第二次 429」模式；
服务自管模式照 scripts/e2e_run35f_notify_on_failure.py。
"""
from __future__ import annotations

import json
import os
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
# 端口可用环境变量覆盖（并行冒烟时避开其他 worker 占用的端口）
API_PORT = int(os.environ.get("E2E39A_API_PORT", "5319"))
WEB_PORT = int(os.environ.get("E2E39A_WEB_PORT", "8059"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run39A限流响应头冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api_full(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    """请求后端，返回 (status, json, headers)。HTTPError 也带响应头（429 断言用）。

    headers 键统一转小写（urllib 的 HTTPMessage 会把响应头名按段首字母大写化，
    如 X-RateLimit-Limit → X-Ratelimit-Limit；小写化后按名查找不受大小写影响）。
    """
    path = urllib.parse.quote(path, safe="/:?&=%")
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {}), {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        try:
            return e.code, (json.loads(e.read() or b"null")), {k.lower(): v for k, v in e.headers.items()}
        except Exception:
            return e.code, {}, {k.lower(): v for k, v in e.headers.items()}


def hget(headers: dict, name: str, default: str = ""):
    """响应头大小写不敏感取值（HTTP/1.1 头名不区分大小写）。"""
    return headers.get(name.lower(), default)


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    st, j, _ = api_full(path, method, body, token)
    return st, j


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


CONST_DSL = {
    "nodes": [
        {
            "id": "n1",
            "type": "constant",
            "label": "常量",
            "config": {
                "fields": ["city", "amount"],
                "rows": [
                    {"city": "Beijing", "amount": 100},
                    {"city": "Shanghai", "amount": 200},
                ],
            },
        },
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
    db_path = Path(f"/tmp/datasail_run39a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d39a-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 后端 + vite preview ----------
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
            f"      '/share': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            "    },\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        # dist 缺失时先构建（worktree 前端通常无产物）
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
        env["DATASAIL_JWT_SECRET"] = f"run39a-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = f"http://127.0.0.1:{API_PORT}"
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

        # ---------- 1. O4 首登改密适配 ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        if login.get("must_change_password"):
            api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            token = login2.get("access_token", "")
        assert token, "登录失败"

        # ---------- 2. 造数：常量流程 + 发布 v1 + 三把 Key ----------
        st, f = api("/api/flows", "POST", {"name": "Run39A限流头流程", "dsl": CONST_DSL}, token)
        assert st == 201, (st, f)
        flow_id = f["id"]
        st, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        assert st == 200, st

        st, k1 = api("/api/apikeys", "POST", {"name": "Run39A限流Key", "flow_id": flow_id, "rate_limit_per_minute": 1}, token)
        assert st == 201, (st, k1)
        st, k60 = api("/api/apikeys", "POST", {"name": "Run39A满额Key", "flow_id": flow_id, "rate_limit_per_minute": 60}, token)
        assert st == 201, (st, k60)
        st, kw = api("/api/apikeys", "POST", {"name": "Run39A白名单Key", "flow_id": flow_id, "rate_limit_per_minute": 60, "allow_ips": ["10.99.0.0/16"]}, token)
        assert st == 201, (st, kw)
        check("造数：流程 v1 + 限流Key(1/min) + 满额Key(60/min) + 白名单Key", True)

        # ---------- 3. 限流短路：1/min Key 第一次 200、第二次 429 + 响应头全量 ----------
        st1, j1, h1 = api_full(f"/api/open/{flow_id}/v1", "POST", {"x": 1}, token=k1["key"])
        check("限流Key 首次调用 200", st1 == 200, f"status={st1}")
        check("成功响应头 X-RateLimit-Limit=1", hget(h1, "X-RateLimit-Limit") == "1", str(hget(h1, "X-RateLimit-Limit")))
        check("成功响应头 X-RateLimit-Remaining=0", hget(h1, "X-RateLimit-Remaining") == "0", str(hget(h1, "X-RateLimit-Remaining")))

        st2, j2, h2 = api_full(f"/api/open/{flow_id}/v1", "POST", {"x": 1}, token=k1["key"])
        check("限流Key 第二次 429", st2 == 429, f"status={st2}")
        retry_after = hget(h2, "Retry-After")
        check("429 头 Retry-After 为数字 ≥0", retry_after.isdigit() and int(retry_after) >= 0, f"Retry-After={retry_after!r}")
        check("429 头 X-RateLimit-Limit=1", hget(h2, "X-RateLimit-Limit") == "1", str(hget(h2, "X-RateLimit-Limit")))
        check("429 头 X-RateLimit-Remaining=0", hget(h2, "X-RateLimit-Remaining") == "0", str(hget(h2, "X-RateLimit-Remaining")))
        run_id = hget(h2, "X-DataSail-Run-Id")
        check("429 头 X-DataSail-Run-Id 保留", run_id.isdigit() and int(run_id) > 0, f"run_id={run_id}")

        st, runs = api(f"/api/runs?flow_id={flow_id}&status=rate_limited", token=token)
        check("限流记录落库 status=rate_limited", st == 200 and len(runs.get("items", [])) >= 1,
              f"total={runs.get('total')}")

        # ---------- 4. 成功响应头：60/min Key → Limit=60 / Remaining=59 ----------
        st3, j3, h3 = api_full(f"/api/open/{flow_id}/v1", "POST", {"x": 1}, token=k60["key"])
        check("满额Key 调用 200", st3 == 200, f"status={st3}")
        check("成功响应头 X-RateLimit-Limit=60", hget(h3, "X-RateLimit-Limit") == "60", str(hget(h3, "X-RateLimit-Limit")))
        check("成功响应头 X-RateLimit-Remaining=59", hget(h3, "X-RateLimit-Remaining") == "59", str(hget(h3, "X-RateLimit-Remaining")))

        # ---------- 5. 白名单拒绝 403：回显 X-RateLimit-Limit/Remaining ----------
        st4, j4, h4 = api_full(f"/api/open/{flow_id}/v1", "POST", {"x": 1}, token=kw["key"])
        check("白名单Key 来源不匹配 403", st4 == 403 and j4.get("detail") == "来源 IP 不在白名单", f"status={st4}")
        check("403 头 X-RateLimit-Limit=60", hget(h4, "X-RateLimit-Limit") == "60", str(hget(h4, "X-RateLimit-Limit")))
        check("403 头 X-RateLimit-Remaining=60（拒绝不消耗额度）", hget(h4, "X-RateLimit-Remaining") == "60", str(hget(h4, "X-RateLimit-Remaining")))

        # ---------- 6. UI：文档页渲染（错误码小节含新内容）+ 0 JS error ----------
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
            page.goto(BASE + "/#/docs")
            page.wait_for_selector("text=错误码", timeout=15000)
            has_retry = page.locator("text=Retry-After").count() >= 1
            check("UI：文档页错误码小节渲染 Retry-After 语义", has_retry)
            has_example = page.locator("text=退避重试示例").count() >= 1
            check("UI：文档页渲染退避重试示例", has_example)

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        for proc in (backend_proc, frontend_proc):
            if proc and proc.poll() is None:
                proc.terminate()
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        if db_path.exists():
            db_path.unlink()

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
