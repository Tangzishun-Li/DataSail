#!/usr/bin/env python3
"""Run36-D E2E 冒烟：审计日志手动清理（后端 DELETE /api/admin/audit-logs + 前端「清理」弹窗）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口），结束清理进程与临时文件。
用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/run36_d_smoke.py

覆盖（Run36-D 验收）：
1) API：无条件删除 → 422（防误清空）；before<after 空窗口 → 422；无效时间 → 422；
2) API：按 action=login 删除 → 返回 {deleted: K}，列表减少 K，删除后落一条
   audit_purge 自审（含 deleted + 条件 + 操作者）；
3) API：再次同条件删除 → deleted=0（无匹配也留痕）；
4) UI：审计日志页「清理」按钮 → 弹窗（无条件时提示 + 确认按钮禁用）→
   选操作=登录 → 预估条数出现 → 勾选二次确认 → 确认清理 → toast + 列表刷新；
5) 全程 0 JS 错误；结束清理（进程、隔离库、预览配置）。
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
API_PORT = int(os.environ.get("E2E36D_API_PORT", "5300"))
WEB_PORT = int(os.environ.get("E2E36D_WEB_PORT", "8050"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run36D 审计清理冒烟"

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
    db_path = Path(f"/tmp/datasail_run36d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d36d-preview.config.ts"
    backend_proc = frontend_proc = None
    admin_token = ""
    n_before = 0
    n_login = 0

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
        env["DATASAIL_JWT_SECRET"] = f"run36d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 造审计数据 ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert admin_token, "登录失败"

        # 造数据：建 bob 用户 + bob 登录 + 建流程 → 审计含 login×2（admin+bob）、create_user、create_flow
        st, r = api("/api/users", "POST", {"username": "bob", "password": "bob123456"}, admin_token)
        assert st == 201, (st, r)
        st, _ = api("/api/auth/login", "POST", {"username": "bob", "password": "bob123456"})
        assert st == 200, st
        dsl = {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, r = api("/api/flows", "POST", {"name": f"Run36D审计冒烟-{stamp}", "dsl": dsl}, admin_token)
        assert st == 201, (st, r)
        st, logs = api("/api/admin/audit-logs?page_size=100", token=admin_token)
        assert st == 200, st
        n_before = logs["total"]
        # login 条数 = bob 1 次 + admin 至少 1 次（O4 首登改密适配会多一次重登）
        n_login = sum(1 for it in logs["items"] if it["action"] == "login")
        check("API：造数后审计含 login 与建流程等", n_login >= 2 and n_before >= 4, f"total={n_before} login={n_login}")

        # ---------- 2. 拒绝路径：无条件 422 / 空窗口 422 / 无效时间 422 ----------
        st, r = api("/api/admin/audit-logs", "DELETE", {}, admin_token)
        check("API：无条件删除 → 422 防误清空", st == 422 and "条件" in str(r.get("detail", "")), str(r.get("detail")))
        st, r = api("/api/admin/audit-logs?before=2026-08-01&after=2026-08-02", "DELETE", {}, admin_token)
        check("API：before<after 空窗口 → 422", st == 422, str(r.get("detail")))
        st, r = api("/api/admin/audit-logs?before=not-a-date", "DELETE", {}, admin_token)
        check("API：无效时间 → 422 带 detail", st == 422 and bool(r.get("detail")), str(r.get("detail")))

        # ---------- 3. 按 action=login 删除 → deleted=2 + audit_purge 自审 ----------
        st, r = api("/api/admin/audit-logs?action=login", "DELETE", {}, admin_token)
        check("API：按 action=login 删除 → deleted=2", st == 200 and r.get("deleted") == n_login, f"deleted={r.get('deleted')}")
        st, logs = api("/api/admin/audit-logs?page_size=100", token=admin_token)
        assert st == 200, st
        after_total = logs["total"]
        # 删除后落 audit_purge 自审 +1（自审在删除之后写入，不被本轮删除）
        check("API：列表减少 login 条数（含自审 +1）", after_total == n_before - n_login + 1, f"{n_before}→{after_total}")
        purge_rows = [it for it in logs["items"] if it["action"] == "audit_purge"]
        check("API：删除后落 audit_purge 自审", len(purge_rows) == 1, f"n={len(purge_rows)}")
        d0 = purge_rows[0]["detail"]
        check("API：自审 detail 含 deleted+条件+操作者", d0.get("deleted") == n_login and "login" in str(d0) and d0.get("username") == "admin", str(d0))
        st, r = api("/api/admin/audit-logs?action=login", "DELETE", {}, admin_token)
        check("API：无匹配再删 → deleted=0 且仍留痕", st == 200 and r.get("deleted") == 0, f"deleted={r.get('deleted')}")
        st, logs = api("/api/admin/audit-logs?action=audit_purge", token=admin_token)
        check("API：audit_purge 留痕 2 条（含 deleted=0）", logs["total"] == 2, f"total={logs.get('total')}")

        # ---------- 4. UI：清理弹窗（无条件禁用 → 条件+预估 → 勾选确认 → toast+刷新） ----------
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

            page.goto(BASE + "/#/audit-logs")
            page.wait_for_selector("[data-testid='audit-purge-open']", timeout=15000)
            check("UI：审计日志页可见「清理」按钮", True)
            page.click("[data-testid='audit-purge-open']")
            page.wait_for_selector("[data-testid='audit-purge-estimate']", timeout=5000)
            est0 = page.locator("[data-testid='audit-purge-estimate']").inner_text()
            check("UI：无条件时提示需至少一个条件", "至少指定一个条件" in est0, est0)
            confirm_btn = page.locator("[data-testid='audit-purge-confirm']")
            check("UI：无条件时确认按钮禁用", confirm_btn.is_disabled())

            # 选操作=登录 → 预估条数（300ms 防抖后）
            page.select_option("[data-testid='audit-purge-action']", "login")
            page.wait_for_selector("text=将删除约", timeout=8000)
            est1 = page.locator("[data-testid='audit-purge-estimate']").inner_text()
            n_est = 0
            import re
            m = re.search(r"约 (\d+) 条", est1)
            if m:
                n_est = int(m.group(1))
            check("UI：选登录后预估条数出现", n_est > 0, est1)
            check("UI：有条件后确认按钮仍禁用（未勾选）", confirm_btn.is_disabled())
            page.click("[data-testid='audit-purge-confirm-check']")
            check("UI：勾选二次确认后按钮可用", confirm_btn.is_enabled())
            page.click("[data-testid='audit-purge-confirm']")
            page.wait_for_selector("text=已清理", timeout=10000)
            check("UI：清理成功 toast", True)

            # 列表刷新：登录行已清（页面重新加载后第一页无 login 行）
            page.wait_for_timeout(1500)
            login_rows = page.locator("tbody tr", has_text="登录")
            check("UI：列表刷新后无 login 行残留", login_rows.count() == 0, f"n={login_rows.count()}")

            real = [e for e in js_errors + page_errors if "favicon" not in e.lower()]
            check("全程 0 JS error", len(real) == 0, "; ".join(real[:3]))
            browser.close()

    except Exception as e:
        failed.append(f"异常中断: {e}")
        raise
    finally:
        _kill_ports()
        for f in (db_path, preview_cfg):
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
