#!/usr/bin/env python3
"""Run47-D E2E 冒烟：流程版本数上限与自动清理 全链路（管理端配置 → 发布/回滚同步裁剪 → 存量收敛 → UI 回显）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5375/8125，可用环境变量 E2E47D_API_PORT / E2E47D_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程、预览配置与临时库
（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run47_d_smoke.py

覆盖（对照验收清单，断言 ≥20）：
1) API：默认保留数 50（GET /api/settings/flow-version-keep）；
2) API：管理员调 10 生效 / 调 9（低于最小 10）422 不落库；
3) API：发布第 11 个版本时最旧版本被删——发 12 版只剩最新 10 行（v3..v12），
   最新版本（v12）不误删且 current_version 指向它；
4) API：回滚发布（回滚 v3 → v13）同样裁剪——只剩最新 10 行（v4..v13）；
5) API：存量库超限懒性收敛——直插 60 行（v100..v159）后发布 v160，版本表
   自动收敛到最新 10 行（v151..v160），无需迁移脚本；
6) API：策略变更落 update/setting 审计（key=flow_version_keep_count）；
7) UI：设置页「数据保留」tab 管理员可见版本保留数输入（回显 10）→ 改 15 保存
   → toast + API 回读 15（持久化）；
8) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库含 wal/shm）。

服务自管模式照 scripts/e2e_run46_d_smoke.py（5373/8123 上一轮；本轮 5375/8125）。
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
API_PORT = int(os.environ.get("E2E47D_API_PORT", "5375"))
WEB_PORT = int(os.environ.get("E2E47D_WEB_PORT", "8125"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run47D版本上限冒烟"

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


def admin_login() -> str:
    """管理员登录（O4 首登改密适配：改同密码后重登，返回正式 token）。"""
    st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        st, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, f"管理员登录失败 {login}"
    return token


def _make_flow_dsl() -> dict:
    """无外部数据源依赖的常量→输出 DSL（发布/回滚均可，避免建数据源）。"""
    return {
        "nodes": [
            {
                "id": "c1",
                "type": "constant",
                "label": "常量",
                "config": {
                    "fields": ["name", "value"],
                    "rows": [{"name": "alpha", "value": 1}, {"name": "beta", "value": 2}],
                },
            },
            {"id": "o1", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "c1", "target": "o1"}],
    }


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run47d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d47d-preview.config.ts"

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
        env["DATASAIL_JWT_SECRET"] = f"run47d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 管理员登录 + 默认保留数 ----------
        admin = admin_login()
        st, keep = api("/api/settings/flow-version-keep", "GET", token=admin)
        check("API：默认保留数 50", st == 200 and keep.get("flow_version_keep_count") == 50, f"{keep}")

        # ---------- 2. 配置生效 + 下限校验 ----------
        st, keep = api("/api/settings/flow-version-keep", "PUT", {"flow_version_keep_count": 10}, admin)
        check("API：调成 10 生效（回显持久化）", st == 200 and keep.get("flow_version_keep_count") == 10, f"{keep}")
        st, body = api("/api/settings/flow-version-keep", "PUT", {"flow_version_keep_count": 9}, admin)
        check("API：低于最小 10 → 422 不落库", st == 422, f"{body}")
        st, keep = api("/api/settings/flow-version-keep", "GET", token=admin)
        check("API：非法值未落库（仍为 10）", st == 200 and keep.get("flow_version_keep_count") == 10, f"{keep}")

        # ---------- 3. 建流程 + 发 12 版：第 11 版起最旧被删 ----------
        st, flow = api("/api/flows", "POST", {"name": "版本上限冒烟", "dsl": _make_flow_dsl()}, admin)
        assert st == 201, f"建流程失败 {st} {flow}"
        flow_id = flow["id"]
        for i in range(12):
            st, r = api(f"/api/flows/{flow_id}/publish", "POST", token=admin)
            assert st == 200, f"第 {i + 1} 次发布失败 {st} {r}"
        st, vs = api(f"/api/flows/{flow_id}/versions", "GET", token=admin)
        nums = sorted(int(v["version"][1:]) for v in vs)
        check("API：发 12 版只剩最新 10 行（v3..v12）", st == 200 and nums == list(range(3, 13)), f"{nums}")
        st, f = api(f"/api/flows/{flow_id}", "GET", token=admin)
        check("API：最新版本 v12 不误删且 current_version 指向它", f.get("current_version") == "v12", f"current={f.get('current_version')}")

        # ---------- 4. 回滚发布同样裁剪（回滚 v3 → v13） ----------
        st, r = api(f"/api/flows/{flow_id}/rollback/v3", "POST", token=admin)
        check("API：回滚发布 v13 成功", st == 200 and r.get("version") == "v13", f"{r}")
        st, vs = api(f"/api/flows/{flow_id}/versions", "GET", token=admin)
        nums = sorted(int(v["version"][1:]) for v in vs)
        check("API：回滚发布后只剩最新 10 行（v4..v13）", st == 200 and nums == list(range(4, 14)), f"{nums}")

        # ---------- 5. 存量库超限懒性收敛（直插 60 行 → 发布 v160 自动收敛到 10 行） ----------
        conn = sqlite3.connect(db_path)
        cur = conn.execute("SELECT dsl FROM flow_versions WHERE flow_id = ? LIMIT 1", (flow_id,))
        dsl_json = cur.fetchone()[0]
        for n in range(100, 160):
            conn.execute(
                "INSERT INTO flow_versions (flow_id, version, dsl, created_at, note) VALUES (?, ?, ?, datetime('now'), NULL)",
                (flow_id, f"v{n}", dsl_json),
            )
        conn.execute("UPDATE flows SET current_version = 'v159' WHERE id = ?", (flow_id,))
        conn.commit()
        conn.close()
        st, r = api(f"/api/flows/{flow_id}/publish", "POST", token=admin)
        check("API：存量 60 行后发布 v160 成功", st == 200 and r.get("version") == "v160", f"{r}")
        st, vs = api(f"/api/flows/{flow_id}/versions", "GET", token=admin)
        nums = sorted(int(v["version"][1:]) for v in vs)
        check("API：存量超限随发布自动收敛（最新 10 行 v151..v160）", st == 200 and nums == list(range(151, 161)), f"{nums}")

        # ---------- 6. 审计留痕 ----------
        st, audit = api("/api/admin/audit-logs?action=update&resource=setting", token=admin)
        hit = any(
            d.get("key") == "flow_version_keep_count" and d.get("value") == 10 and d.get("requested") == 10
            for i in audit.get("items", [])
            if (d := i.get("detail"))
        ) if st == 200 else False
        check("API：配置变更落 update/setting 审计（key=flow_version_keep_count）", hit, f"status={st}")

        # ---------- 7. UI：设置页「数据保留」tab 回显 + 改 15 保存 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.add_init_script(f"localStorage.setItem('datasail_token', {json.dumps(admin)})")
            page.goto(BASE + "/#/settings")
            page.locator('[data-testid="settings-tab-retention"]').wait_for(state="visible", timeout=10000)
            page.locator('[data-testid="settings-tab-retention"]').click()
            keep_input = page.locator('[data-testid="retention-flow-version-keep"]')
            keep_input.wait_for(state="visible", timeout=10000)
            check("UI：数据保留 tab 版本保留数输入回显 10", keep_input.input_value() == "10", keep_input.input_value())
            keep_input.fill("15")
            page.get_by_role("button", name="保存").first.click()
            page.wait_for_selector("text=数据保留策略已保存", timeout=10000)
            check("UI：保存成功（toast）", True)
            st, keep = api("/api/settings/flow-version-keep", "GET", token=admin)
            check("UI：保存后 API 回读 15（持久化生效）", st == 200 and keep.get("flow_version_keep_count") == 15, f"{keep}")
            # 发布一次验证新上限生效：当前 10 行 ≤ 15 不触发删除，v161 保留（不误删未超限数据）
            st, r = api(f"/api/flows/{flow_id}/publish", "POST", token=admin)
            st, vs = api(f"/api/flows/{flow_id}/versions", "GET", token=admin)
            nums = sorted(int(v["version"][1:]) for v in vs)
            check(
                "API：新上限 15 立即生效（11 行未超限不裁剪，v161 保留）",
                st == 200 and r.get("version") == "v161" and len(nums) == 11 and nums[-1] == 161,
                f"len={len(nums)}",
            )
            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            browser.close()

        # ---------- 8. 汇总 ----------
        print(f"{PREFIX}：PASS {len(passed)} / FAIL {len(failed)}")
        for name in failed:
            print(f"  FAILED: {name}")
        if failed:
            sys.exit(1)
    finally:
        _kill_ports()
        try:
            preview_cfg.unlink()
        except FileNotFoundError:
            pass
        # 临时库含 wal/shm 一并清理（SQLite WAL 模式下 -wal/-shm 同生命周期）
        for suffix in ("", "-wal", "-shm"):
            try:
                db_path.with_name(db_path.name + suffix).unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
