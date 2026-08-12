#!/usr/bin/env python3
"""Run41-C INTEG 冒烟：开放端口用户维度限流阈值可视化配置。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5334/8084，仅动这两个端口；Run40 段 5326-5331/8076-8081 已用，
本轮顺延 5334+/8084+，避开用户 :8000/:8777），结束清理进程、临时库与预览配置。

覆盖（Run41-C 验收）：
1) API 前置：GET /api/settings/user-rate-limit 初始回落默认 60；
2) UI 设置页「安全」区块出现「开放端口用户限流」数字输入（默认 60）+
   「次/分钟」后缀 + 保存按钮；填 3 保存 → toast → API 复核落库 3；
3) 保存即生效：用户维度（JWT）连续调用开放端口 3 次 200（Limit=3），
   第 4 次 429 且 X-RateLimit-Limit=3 / Remaining=0 / Retry-After 数字 / run_id 保留；
4) API Key 维度不受影响：Key（limit=1）第 1 次 200（Limit=1）、第 2 次 429；
5) 非法值 0/-1/10001/非数字 → 422 且不落库（GET 仍回显 3）；
6) UI 恢复默认 60 → toast → API 复核 → 用户维度调用恢复放行（Limit=60）；
7) 全程 0 JS error / 0 pageerror；结束清理（进程 + 临时库 + 预览配置）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run41_c_smoke.py
（端口可用环境变量 E2E41C_API_PORT / E2E41C_WEB_PORT 覆盖）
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
API_PORT = int(os.environ.get("E2E41C_API_PORT", "5334"))
WEB_PORT = int(os.environ.get("E2E41C_WEB_PORT", "8084"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run41C 用户限流冒烟"
KEY = "user_rate_limit_per_minute"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def hget(headers: dict, name: str) -> str:
    """响应头大小写不敏感取值（urllib 原样保留 wire 大小写，Starlette 常发小写）。"""
    for k, v in headers.items():
        if k.lower() == name.lower():
            return v or ""
    return ""


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {}), dict(r.headers)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null"), dict(e.headers)
        except Exception:
            return e.code, {}, dict(e.headers)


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


def _flow_dsl() -> dict:
    return {
        "nodes": [
            {
                "id": "n1",
                "type": "sql_source",
                "label": "查客户",
                "config": {
                    "datasource_id": 1,
                    "sql": "SELECT name FROM customers WHERE city = '{{city}}'",
                    "params": {"city": "input.city"},
                },
            },
            {
                "id": "n2",
                "type": "output",
                "label": "输出",
                "config": {"mapping": {"count": {"type": "count", "node": "n1"}}},
            },
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run41c_{stamp}.db")
    ext_path = Path(f"/tmp/datasail_run41c_ext_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d41c-preview.config.ts"

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()
        if not ext_path.exists():
            import sqlite3

            conn = sqlite3.connect(ext_path)
            conn.executescript(
                "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);"
                "INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');"
                "INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');"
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
        env["DATASAIL_JWT_SECRET"] = f"run41c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + API 前置断言 ----------
        st, login, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # API 前置：GET 回落默认 60
        st, body, _ = http("/api/settings/user-rate-limit", token=admin_token)
        check("GET user-rate-limit 回落默认 60", st == 200 and body.get(KEY) == 60, str(body))

        # 建数据源 + 流程 + 发布 v1（供开放端口用户维度调用）
        st, _, _ = http(
            "/api/datasources", "POST",
            {"name": "库", "db_type": "sqlite", "options": {"path": str(ext_path)}},
            admin_token,
        )
        assert st in (200, 201), f"建数据源失败 {st}"
        st, fbody, _ = http("/api/flows", "POST", {"name": "客户查询", "dsl": _flow_dsl()}, admin_token)
        flow_id = fbody["id"]
        st, _, _ = http(f"/api/flows/{flow_id}/publish", "POST", token=admin_token)
        assert st == 200, f"发布失败 {st}"
        # Key 维度对照：limit=1
        st, kbody, _ = http(
            "/api/apikeys", "POST",
            {"name": "限流Key", "flow_id": flow_id, "rate_limit_per_minute": 1},
            admin_token,
        )
        raw_key = kbody["key"]

        # ---------- 2. UI：默认 60 → 填 3 保存 → toast → API 复核 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []

        def open_user_call(token: str):
            return http(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, token)

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + "/#/settings?tab=security")
            page.wait_for_selector('[data-testid="run41c-user-rate-limit"]', timeout=10000)

            inp = page.locator('[data-testid="run41c-user-rate-limit"]')
            check("设置页出现「开放端口用户限流」输入框", inp.count() == 1)
            check("默认值 60 回显", inp.input_value() == "60", inp.input_value())
            suffix_ok = False
            try:
                suffix_ok = "次/分钟" in inp.locator("xpath=..").inner_text()
            except Exception:
                pass
            check("「次/分钟」后缀同布局", suffix_ok)
            check(
                "既有安全区项仍完整（会话时长/失败锁定）",
                page.locator('[data-testid="run28d-session-ttl"]').count() == 1
                and page.locator('[data-testid="run29a-fail-limit"]').count() == 1,
            )

            # 填 3 → 保存 → toast「…已设为 3 次/分钟…」
            inp.fill("3")
            page.click("button:has-text('保存')")
            try:
                page.wait_for_selector("text=开放端口用户限流已设为 3 次/分钟", timeout=8000)
                check("保存成功 toast 提示", True)
            except Exception:
                check("保存成功 toast 提示", False, "未出现 toast")

            st, body3, _ = http("/api/settings/user-rate-limit", token=admin_token)
            check("API 复核 UI 保存值 3", st == 200 and body3.get(KEY) == 3, str(body3.get(KEY)))

            # ---------- 3. 保存即生效：用户维度连续调用，第 4 次 429 + 头正确 ----------
            ok3 = True
            for i in range(3):
                stc, _, hdrs = open_user_call(admin_token)
                if stc != 200 or hget(hdrs, "X-RateLimit-Limit") != "3":
                    ok3 = False
            check("配置 3 → 前 3 次用户维度调用 200（Limit=3）", ok3)
            st4, _, h4 = open_user_call(admin_token)
            check(
                "第 4 次 429 + X-RateLimit-Limit=3 / Remaining=0",
                st4 == 429 and hget(h4, "X-RateLimit-Limit") == "3" and hget(h4, "X-RateLimit-Remaining") == "0",
                f"st={st4}",
            )
            retry_after = hget(h4, "Retry-After")
            check("429 带 Retry-After 数字", retry_after.isdigit() and int(retry_after) >= 0, retry_after)
            run_id = hget(h4, "X-DataSail-Run-Id")
            check("429 带 run_id 头", run_id.isdigit(), run_id)

            # ---------- 4. API Key 维度不受影响 ----------
            stk1, _, hk1 = http(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, raw_key)
            check("Key 维度（limit=1）第 1 次 200（Limit=1）", stk1 == 200 and hget(hk1, "X-RateLimit-Limit") == "1", f"st={stk1}")
            stk2, _, hk2 = http(f"/api/open/{flow_id}/v1", "POST", {"city": "Beijing"}, raw_key)
            check("Key 维度第 2 次 429（走各自 limit=1）", stk2 == 429 and hget(hk2, "X-RateLimit-Limit") == "1", f"st={stk2}")

            # ---------- 5. 非法值 422 且不落库 ----------
            bads = [0, -1, 10001, "abc"]
            all422 = True
            for b in bads:
                stb, _, _ = http("/api/settings/user-rate-limit", "PUT", {KEY: b}, admin_token)
                if stb != 422:
                    all422 = False
            check("非法值 0/-1/10001/非数字 → 422", all422)
            st, body5, _ = http("/api/settings/user-rate-limit", token=admin_token)
            check("非法值不落库（GET 仍回显 3）", st == 200 and body5.get(KEY) == 3, str(body5.get(KEY)))

            # ---------- 6. UI 恢复默认 60 → 用户维度恢复放行 ----------
            inp.fill("60")
            page.click("button:has-text('保存')")
            try:
                page.wait_for_selector("text=开放端口用户限流已设为 60 次/分钟", timeout=8000)
                check("恢复默认 toast 提示", True)
            except Exception:
                check("恢复默认 toast 提示", False, "未出现 toast")
            st, body6, _ = http("/api/settings/user-rate-limit", token=admin_token)
            check("API 复核恢复 60", st == 200 and body6.get(KEY) == 60, str(body6.get(KEY)))
            # 用户维度计数已被 3 次消耗，恢复 60 后调用放行（Limit=60）
            st7, _, h7 = open_user_call(admin_token)
            check("恢复默认后用户维度调用放行（Limit=60）", st7 == 200 and hget(h7, "X-RateLimit-Limit") == "60", f"st={st7}")

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, ext_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
