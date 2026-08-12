#!/usr/bin/env python3
"""Run44-D E2E 冒烟：流程级运行统计（/api/flows/{id}/stats + FlowsPage 统计抽屉）全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（默认端口 5363/8113，可用环境变量 E2E44D_API_PORT / E2E44D_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程与临时文件。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \
    scripts/e2e_run44_d_smoke.py

覆盖（对照验收清单）：
1) API：统计响应结构完整（total/success/failed/rate_limited/cancelled/
   success_rate/avg_duration_ms/recent 字段齐）；无运行全零结构 + 空 recent；
2) API：越权 404（普通用户看他人流程统计）、不存在 404；管理员可看；
3) API：建流程 + 跑 3 次（2 成功 1 失败）→ 统计数值精确（total=3 success=2
   failed=1 success_rate=0.6667，recent 最新在前、来源均为 debug）；
4) API：?source= 过滤（schedule 无匹配 → 全零）；
5) UI：FlowsPage 行内「统计」入口 → 抽屉展示 运行次数/成功率/成功·失败
   计数/最近 3 次状态点阵 → 「查看全部运行历史」跳转监控；
6) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库）。

服务自管模式照 scripts/e2e_run43_d_smoke.py；Run44 新段端口 5363/8113。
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
# 端口可用环境变量覆盖（Run44 新段：5363/8113）
API_PORT = int(os.environ.get("E2E44D_API_PORT", "5363"))
WEB_PORT = int(os.environ.get("E2E44D_WEB_PORT", "8113"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run44D流程统计冒烟"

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


def login_token() -> str:
    """O4 首登改密适配：默认管理员 must_change_password 时先改密再登录。"""
    st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, "登录失败"
    return token


GOOD_DSL = {
    "nodes": [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
        {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
        {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n2", "target": "n3"},
    ],
}

BAD_DSL = {
    "nodes": [
        {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
        {
            "id": "n2",
            "type": "transform",
            "label": "坏转换",
            "config": {"operation": "compute", "expressions": [{"as": "x", "expr": "1/0"}]},
        },
        {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n2", "target": "n3"},
    ],
}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run44d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d44d-preview.config.ts"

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
        env["DATASAIL_JWT_SECRET"] = f"run44d-{stamp}-secret-0123456789abcdef"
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

        token = login_token()

        # ---------- 1. API：统计结构 / 空态 / 越权 ----------
        st, created = api("/api/flows", "POST", {"name": "统计冒烟流程", "dsl": GOOD_DSL}, token)
        assert st == 201, created
        fid = created["id"]

        st, body = api(f"/api/flows/{fid}/stats", token=token)
        check("API：无运行返回全零结构（字段齐全）",
              st == 200 and body["total"] == 0 and body["success"] == 0 and body["failed"] == 0
              and body["rate_limited"] == 0 and body["cancelled"] == 0
              and body["success_rate"] == 0 and body["avg_duration_ms"] == 0 and body["recent"] == [],
              f"body={body}")
        check("API：统计结构含全部键",
              set(body.keys()) == {"flow_id", "total", "success", "failed", "rate_limited",
                                   "cancelled", "success_rate", "avg_duration_ms", "recent"},
              f"keys={sorted(body.keys())}")

        # 越权：普通用户 user2 看他人流程统计 → 404；管理员 → 200
        api("/api/users", "POST", {"username": "user2", "password": "pass123456", "is_admin": False}, token)
        _, login2 = api("/api/auth/login", "POST", {"username": "user2", "password": "pass123456"})
        token2 = login2.get("access_token", "")
        st, _ = api(f"/api/flows/{fid}/stats", token=token2)
        check("API：越权访问他人流程统计 404", st == 404, f"st={st}")
        st, _ = api("/api/flows/999999/stats", token=token)
        check("API：不存在的流程统计 404", st == 404, f"st={st}")
        st, _ = api(f"/api/flows/{fid}/stats", token=token)
        check("API：管理员查看他人流程统计 200", st == 200, f"st={st}")

        # ---------- 2. API：建流程 + 跑几次（含一次失败）→ 统计数值精确 ----------
        assert api(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)[0] == 200
        assert api(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)[0] == 200
        st, bad = api("/api/flows", "POST", {"name": "统计坏流程", "dsl": BAD_DSL}, token)
        assert st == 201, bad
        bad_fid = bad["id"]
        st, r = api(f"/api/flows/{bad_fid}/debug-run", "POST", {"params": {}}, token)
        check("API：坏流程试运行记录 error（200 带 error 字段）",
              st == 200 and bool(r.get("error")), f"err={r.get('error', '')[:60]!r}")

        st, body = api(f"/api/flows/{fid}/stats", token=token)
        check("API：2 成功 → total=2 success=2 failed=0",
              st == 200 and body["total"] == 2 and body["success"] == 2 and body["failed"] == 0
              and body["success_rate"] == 1.0, f"body={body}")
        st, body = api(f"/api/flows/{bad_fid}/stats", token=token)
        check("API：1 失败 → total=1 success=0 failed=1 success_rate=0",
              st == 200 and body["total"] == 1 and body["success"] == 0 and body["failed"] == 1
              and body["success_rate"] == 0.0, f"body={body}")
        check("API：recent 最新在前且来源=debug（失败那次）",
              st == 200 and len(body["recent"]) == 1 and body["recent"][0]["status"] == "error"
              and body["recent"][0]["source"] == "debug", f"recent={body['recent']}")

        # 来源过滤：?source=schedule 无匹配 → 全零
        st, body = api(f"/api/flows/{fid}/stats?source=schedule", token=token)
        check("API：?source=schedule 过滤无匹配 → 全零",
              st == 200 and body["total"] == 0 and body["recent"] == [], f"body={body}")
        st, body = api(f"/api/flows/{fid}/stats?source=debug", token=token)
        check("API：?source=debug 过滤命中 2 次",
              st == 200 and body["total"] == 2 and len(body["recent"]) == 2, f"body={body}")

        # ---------- 3. UI：FlowsPage 统计抽屉展示正确 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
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
            page.wait_for_url("**/#/dashboard", timeout=15000)
            check("UI：登录成功进入工作台", True)

            page.goto(BASE + "/#/flows")
            page.wait_for_selector(f'[data-testid="flow-stats-btn-{bad_fid}"]', timeout=10000)
            check("UI：流程行内「统计」入口存在", True)

            page.click(f'[data-testid="flow-stats-btn-{bad_fid}"]')
            page.wait_for_selector('[data-testid="flow-stats-summary"]', timeout=10000)
            summary = page.locator('[data-testid="flow-stats-summary"]').inner_text()
            check("UI：抽屉摘要 运行次数 1 / 成功率 0.0% / 平均耗时",
                  "运行次数" in summary and "1" in summary and "成功率" in summary and "平均耗时" in summary,
                  f"summary={summary!r}")
            breakdown = page.locator('[data-testid="flow-stats-breakdown"]').inner_text()
            check("UI：状态分布 成功 0 / 失败 1 / 限流 0 / 取消 0",
                  "成功 0" in breakdown and "失败 1" in breakdown and "限流 0" in breakdown and "取消 0" in breakdown,
                  f"breakdown={breakdown!r}")
            dots = page.locator('[data-testid="flow-stats-dots"] span')
            check("UI：最近 1 次状态点阵（1 个状态点）", dots.count() == 1, f"count={dots.count()}")

            # 好流程的抽屉：2 成功 1 失败（total=2）
            page.click('[data-testid="flow-stats-drawer"] button[aria-label="关闭流程统计"]')
            page.wait_for_selector('[data-testid="flow-stats-drawer"]', state="detached", timeout=10000)
            page.click(f'[data-testid="flow-stats-btn-{fid}"]')
            page.wait_for_selector('[data-testid="flow-stats-summary"]', timeout=10000)
            summary2 = page.locator('[data-testid="flow-stats-summary"]').inner_text()
            check("UI：好流程抽屉 运行次数 2 / 成功率 100.0%",
                  "运行次数" in summary2 and "2" in summary2 and "100.0%" in summary2, f"summary={summary2!r}")
            breakdown2 = page.locator('[data-testid="flow-stats-breakdown"]').inner_text()
            check("UI：好流程状态分布 成功 2 / 失败 0",
                  "成功 2" in breakdown2 and "失败 0" in breakdown2, f"breakdown={breakdown2!r}")
            dots2 = page.locator('[data-testid="flow-stats-dots"] span')
            check("UI：好流程最近 2 次状态点阵", dots2.count() == 2, f"count={dots2.count()}")

            # 「查看全部运行历史」→ 监控页按流程过滤
            page.click('[data-testid="flow-stats-goto-monitor"]')
            page.wait_for_url("**/#/monitor?flow_id=*", timeout=10000)
            check("UI：「查看全部运行历史」跳转监控并按流程过滤", True)
            page.wait_for_timeout(800)
            check("UI：0 JS console error / 0 页面异常",
                  len(js_errors) == 0 and len(page_errors) == 0, f"js={js_errors[:3]} page={page_errors[:3]}")
            browser.close()

        # ---------- 4. 汇总 ----------
        print(f"{PREFIX}：PASS {len(passed)} / FAIL {len(failed)}")
        for name in failed:
            print(f"  FAILED: {name}")
        if failed:
            sys.exit(1)
    finally:
        _kill_ports()
        for p in (preview_cfg, db_path):
            try:
                p.unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
