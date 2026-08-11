#!/usr/bin/env python3
"""Run28-E E2E 冒烟：运行历史关键词筛选（MonitorPage 关键词框 + 后端 q 参数 ILIKE）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口），结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run28e_error_filter.py

覆盖（验收标准逐条，断言 ≥14）：
1) 造数：管理员 2 个流程（成功 1 条 ok + 失败 2 条 error，error 文本直改受控
   含固定关键词 connect / CONNECT / disk 50%_full 字面特殊字符）；
2) 后端 q：命中 error（大小写不敏感）/ 不命中 / 与 status 叠加 / 与 flow_id 叠加 /
   % _ 转义 / 空串全量 / 流程名命中；
3) UI：关键词框输入 connect → 只出 3 条目标行 → 与状态=失败叠加只出 2 条 →
   清空按钮恢复该状态全量 3 条 → 状态复位 4 条全回 → 特殊字符 50%_f 只出 1 条；
4) O4 首登改密适配（login 响应 must_change_password 清标志）；全程 0 JS 错误；
   结束清理（删流程级联删运行）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
BASE = "http://127.0.0.1:8050"
API = "http://127.0.0.1:5300"

PREFIX = "Run28E关键词冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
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
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def _kill_ports():
    for port in (5300, 8050):
        subprocess.run(f"lsof -ti tcp:{port} | xargs kill -9 2>/dev/null", shell=True)
    time.sleep(1)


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


def _constant_dsl() -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _fail_dsl() -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "script", "label": "脚本", "config": {"expressions": [{"as": "boom", "expr": "1/0"}]}},
            {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
            {"id": "e3", "source": "n3", "target": "n4"},
        ],
    }


def _runs_of(token: str, q: str = "", status: str = "", flow_id: int | None = None) -> list[dict]:
    params: dict[str, str] = {"limit": "500"}
    if q:
        params["q"] = q
    if status:
        params["status"] = status
    if flow_id is not None:
        params["flow_id"] = str(flow_id)
    qs = "&".join(f"{k}={urllib.parse.quote(v)}" for k, v in params.items())
    _, r = api(f"/api/runs?{qs}", token=token)
    return r.get("items", [])


def main():
    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run28e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d28e-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""
    flow_a = flow_b = None
    r1 = r2 = r3 = r4 = None

    try:
        # ---------- 0. 自管服务：全新隔离库 + 全新后端 + vite preview ----------
        _kill_ports()
        if db_path.exists():
            db_path.unlink()

        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            "    port: 8050,\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            "      '/api': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
            "      '/share': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
            "    },\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        # dist 缺失时先构建（主树 INTEG 环境通常已有产物）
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
        env["DATASAIL_JWT_SECRET"] = f"run28e-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = "http://127.0.0.1:5300"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
            cwd=ROOT / "backend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        frontend_proc = subprocess.Popen(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            cwd=ROOT / "frontend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        check("自管服务就绪（后端 5300 + 前端 8050）", _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配（新建库默认 must_change_password=True） ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # ---------- 2. 造数：成功 1 + 失败 2（error 受控含 connect）+ 直插特殊字符 1 ----------
        # 流程名刻意不含 error 关键词（connect）：q=connect 纯靠 error 文本命中，
        # 流程名匹配单测用 beta（BetaFlow，error 文本不含 beta）
        st, r = api("/api/flows", "POST", {"name": "AlphaFlow", "description": "", "dsl": _constant_dsl()}, token)
        assert st == 201, r
        flow_a = r["id"]
        st, r = api("/api/flows", "POST", {"name": "BetaFlow", "description": "", "dsl": _fail_dsl()}, token)
        assert st == 201, r
        flow_b = r["id"]

        before = {x["id"] for x in _runs_of(token)}
        api(f"/api/flows/{flow_a}/debug-run", "POST", {"params": {}}, token)
        api(f"/api/flows/{flow_b}/debug-run", "POST", {"params": {}}, token)
        api(f"/api/flows/{flow_b}/debug-run", "POST", {"params": {}}, token)
        after = {x["id"] for x in _runs_of(token)}
        new_ids = sorted(after - before)
        assert len(new_ids) == 3, f"应产生 3 条运行: {new_ids}"
        r1, r2, r3 = new_ids
        # error 文本直改受控（r1 为 ok 行但 error 含 connect，供状态叠加用例）
        conn = sqlite3.connect(db_path)
        conn.execute("UPDATE flow_runs SET error = ? WHERE id = ?", ("connect ignored", r1))
        conn.execute("UPDATE flow_runs SET error = ? WHERE id = ?", ("connect timeout to db1", r2))
        conn.execute("UPDATE flow_runs SET error = ? WHERE id = ?", ("CONNECT reset", r3))
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
        cur = conn.execute(
            "INSERT INTO flow_runs (flow_id, version, source, status, duration_ms, row_count,"
            " params_keys, error, cancel_requested, created_at) VALUES (?, ?, 'debug', 'error', 0, 0, '[]', ?, 0, ?)",
            (flow_a, "draft", "disk 50%_full", now),
        )
        conn.commit()
        r4 = cur.lastrowid
        conn.close()
        check("造数：4 条运行（1 ok + 3 error，error 受控）", len(_runs_of(token)) == 4, f"r1={r1} r2={r2} r3={r3} r4={r4}")

        # ---------- 3. 后端 q 参数（验收口径：error 匹配） ----------
        got = {x["id"] for x in _runs_of(token, q="connect")}
        check("API q=connect → 3 条（大小写不敏感覆盖 CONNECT）", got == {r1, r2, r3}, str(sorted(got)))
        got = {x["id"] for x in _runs_of(token, q="connect", status="error")}
        check("API q + status=error 叠加 → 2 条", got == {r2, r3}, str(sorted(got)))
        got = {x["id"] for x in _runs_of(token, q="connect", flow_id=flow_b)}
        check("API q + flow_id 叠加 → 2 条", got == {r2, r3}, str(sorted(got)))
        got = {x["id"] for x in _runs_of(token, q="50%_f")}
        check("API q=50%_f 特殊字符转义 → 1 条", got == {r4}, str(sorted(got)))
        got = {x["id"] for x in _runs_of(token, q="nonexistent-xyz")}
        check("API q 不命中 → 0 条", got == set(), str(got))
        got = {x["id"] for x in _runs_of(token, q="")}
        check("API q 空串 → 全量 4 条", len(got) == 4, str(len(got)))
        got = {x["id"] for x in _runs_of(token, q="beta")}
        check("API q 流程名命中（加分项，BetaFlow）→ 2 条", got == {r2, r3}, str(sorted(got)))
        # ---------- 4. Playwright：UI 关键词筛选 ----------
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
            page.goto(BASE + "/#/monitor")
            page.wait_for_url("**/#/monitor", timeout=10000)
            kw_input = page.locator('[data-testid="run28e-keyword"]')
            kw_input.wait_for(state="visible", timeout=15000)
            check("UI 关键词输入框渲染（run28e-keyword）", True)
            page.wait_for_selector(f'[data-testid="run-check-{r1}"]', timeout=15000)
            check("UI 运行历史 4 行全渲染", all(page.locator(f'[data-testid="run-check-{rid}"]').count() == 1 for rid in (r1, r2, r3, r4)))

            # 4a. 关键词 connect（防抖 300ms 即时应用）→ 只出 3 条目标行
            kw_input.fill("connect")
            page.wait_for_selector(f'[data-testid="run-check-{r4}"]', state="detached", timeout=5000)
            page.wait_for_timeout(200)
            visible = [rid for rid in (r1, r2, r3, r4) if page.locator(f'[data-testid="run-check-{rid}"]').count() == 1]
            check("UI 关键词 connect → 只出 3 条（r4 隐藏）", visible == [r1, r2, r3], str(visible))
            check("UI 清空按钮出现", page.locator('[data-testid="run28e-keyword-clear"]').count() == 1)

            # 4b. 与状态=失败叠加 → 只出 2 条（r1 ok 隐藏）
            sels = page.locator('[data-testid="ds-select"]')
            sels.nth(0).click()
            page.get_by_role("button", name="失败", exact=True).first.click()
            page.wait_for_selector(f'[data-testid="run-check-{r1}"]', state="detached", timeout=5000)
            page.wait_for_timeout(200)
            visible = [rid for rid in (r1, r2, r3, r4) if page.locator(f'[data-testid="run-check-{rid}"]').count() == 1]
            check("UI 关键词 + 状态=失败叠加 → 只出 2 条", visible == [r2, r3], str(visible))

            # 4c. 清空关键词 → 该状态全量 3 条（清空按钮消失）
            page.click('[data-testid="run28e-keyword-clear"]')
            page.wait_for_selector(f'[data-testid="run-check-{r4}"]', timeout=5000)
            page.wait_for_timeout(200)
            visible = [rid for rid in (r1, r2, r3, r4) if page.locator(f'[data-testid="run-check-{rid}"]').count() == 1]
            check("UI 清空关键词 → 状态=失败下恢复 3 条", visible == [r2, r3, r4], str(visible))
            check("UI 清空按钮随关键词消失", page.locator('[data-testid="run28e-keyword-clear"]').count() == 0)

            # 4d. 状态复位全部 → 4 条全回
            sels.nth(0).click()
            page.get_by_role("button", name="全部状态", exact=True).first.click()
            page.wait_for_selector(f'[data-testid="run-check-{r1}"]', timeout=5000)
            page.wait_for_timeout(200)
            visible = [rid for rid in (r1, r2, r3, r4) if page.locator(f'[data-testid="run-check-{rid}"]').count() == 1]
            check("UI 状态复位 → 4 条全回", visible == [r1, r2, r3, r4], str(visible))

            # 4e. 特殊字符 50%_f → 只出 r4 一条
            kw_input.fill("50%_f")
            page.wait_for_selector(f'[data-testid="run-check-{r1}"]', state="detached", timeout=5000)
            page.wait_for_timeout(200)
            visible = [rid for rid in (r1, r2, r3, r4) if page.locator(f'[data-testid="run-check-{rid}"]').count() == 1]
            check("UI 特殊字符 50%_f → 只出 1 条", visible == [r4], str(visible))

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        for proc in (backend_proc, frontend_proc):
            if proc:
                proc.terminate()
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        if db_path.exists():
            db_path.unlink()
        # 清理流程（级联删运行）——后端可能已退出，失败忽略
        if token and flow_a:
            api(f"/api/flows/{flow_a}", "DELETE", token=token)
            api(f"/api/flows/{flow_a}/permanent", "DELETE", token=token)
        if token and flow_b:
            api(f"/api/flows/{flow_b}", "DELETE", token=token)
            api(f"/api/flows/{flow_b}/permanent", "DELETE", token=token)

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
