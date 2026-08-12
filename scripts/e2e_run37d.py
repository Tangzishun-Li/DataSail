#!/usr/bin/env python3
"""Run37-D E2E 冒烟：过期分享清理（cleanup-expired + SharesDialog 入口）+ last_viewed_at 展示。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口），结束清理进程与临时文件。
用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run37d.py

覆盖（验收标准逐条）：
1) API：建两个分享（都 1 天有效期）→ 流程 A 公开访问一次（view_count=1、
   last_viewed_at 有值）；流程 B 直接把 expires_at 改为过去（等价过期）；
2) UI：流程页点「分享管理」→ SharesDialog 只显示活跃的流程 A（「当前共有 1 个
   活跃分享」），行内「最后访问」显示具体时间（非「—」）；
3) UI：点「清理过期分享」→ 二次确认（文案含「全部已过期」）→ 确认 → toast
   「已清理 1 个过期分享」；
4) API：清理后分享一览仍 1 条（活跃 A 不受影响）；DB 只剩 A 一行（B 已物理删除）；
5) 全程 0 JS 错误；结束清理（删除进程、预览配置与隔离库）。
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
# 端口可用环境变量覆盖（并行冒烟时避开其他 worker 占用的端口）
API_PORT = int(os.environ.get("E2E37D_API_PORT", "5300"))
WEB_PORT = int(os.environ.get("E2E37D_WEB_PORT", "8050"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run37D过期分享清理冒烟"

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
    db_path = Path(f"/tmp/datasail_run37d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d37d-preview.config.ts"
    backend_proc = frontend_proc = None
    admin_token = ""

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
        env["DATASAIL_JWT_SECRET"] = f"run37d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 登录（O4 首登改密适配）+ 建两个分享 ----------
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

        st, flow_a = api("/api/flows", "POST", {"name": "Run37D活跃分享", "description": "run37d", "dsl": {"nodes": [], "edges": []}}, admin_token)
        assert st == 201, (st, flow_a)
        fid_a = flow_a["id"]
        st, flow_b = api("/api/flows", "POST", {"name": "Run37D过期分享", "description": "run37d", "dsl": {"nodes": [], "edges": []}}, admin_token)
        assert st == 201, (st, flow_b)
        fid_b = flow_b["id"]

        st, sa = api(f"/api/flows/{fid_a}/share", "POST", {"expires_days": 1}, admin_token)
        assert st == 200, (st, sa)
        st, sb = api(f"/api/flows/{fid_b}/share", "POST", {"expires_days": 1}, admin_token)
        assert st == 200, (st, sb)

        # 流程 A 公开访问一次：view_count=1 + last_viewed_at 有值
        st, view_a = api(f"/share/{sa['token']}")
        check("API：流程 A 公开访问成功（view_count=1 + last_viewed_at 有值）",
              st == 200 and view_a.get("view_count") == 1 and bool(view_a.get("last_viewed_at")),
              str(view_a.get("last_viewed_at")))
        # 流程 B 直接改库过期（等价时间流逝）
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "UPDATE flow_shares SET expires_at = datetime('now', '-1 minute') WHERE flow_id = ?",
                (fid_b,),
            )
        st, shares = api("/api/shares", token=admin_token)
        check("API：一览只含活跃的流程 A（B 已过期被过滤）",
              st == 200 and [it["flow_id"] for it in shares] == [fid_a] and shares[0]["last_viewed_at"] is not None,
              str([it["flow_id"] for it in shares]))

        # ---------- 2. UI：流程页 → 分享管理 → SharesDialog ----------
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
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)

            # 顶部「分享管理」按钮 → SharesDialog
            page.locator("button:has-text('分享管理')").first.click()
            dlg = page.locator(".modal, [role=dialog]").last
            dlg.wait_for(state="visible", timeout=5000)
            # 等列表加载完成（「加载中…」消失、活跃行渲染）
            dlg.locator("text=当前共有 1 个活跃分享").wait_for(state="visible", timeout=5000)
            dlg_text = dlg.inner_text()
            check("UI：SharesDialog 打开且只显示活跃分享（当前共有 1 个活跃分享）",
                  "分享管理" in dlg_text and "当前共有 1 个活跃分享" in dlg_text, dlg_text[:120])
            # 行内最后访问时间：流程 A 有值（非「—」）
            lv_el = dlg.locator("[data-testid='run37d-last-viewed']").first
            lv_text = lv_el.inner_text()
            check("UI：行内「最后访问」显示具体时间（非「—」）",
                  lv_text.startswith("最后访问 ") and "最后访问 —" not in lv_text, lv_text)
            check("UI：行内访问次数为 1 次", "访问 1 次" in dlg_text, dlg_text[:120])

            # ---------- 3. 清理过期分享：确认弹窗 → 确认 → toast ----------
            dlg.locator("[data-testid='run37d-cleanup-btn']").click()
            confirm = page.locator(".modal, [role=dialog]").last
            confirm.wait_for(state="visible", timeout=5000)
            c_text = confirm.inner_text()
            check("UI：弹出二次确认（标题「清理过期分享」+ 说明含「全部已过期」）",
                  "清理过期分享" in c_text and "全部已过期" in c_text, c_text[:100])
            confirm.locator("button:has-text('清理')").last.click()
            page.locator("div.fixed.bottom-4.right-4", has_text="已清理 1 个过期分享").wait_for(state="visible", timeout=5000)
            toast_text = page.locator("div.fixed.bottom-4.right-4").last.inner_text()
            check("UI：确认后 toast「已清理 1 个过期分享」", "已清理 1 个过期分享" in toast_text, toast_text[:100])

            # ---------- 4. API 复核：一览仍 1 条活跃；DB 只剩 A 一行 ----------
            st, shares2 = api("/api/shares", token=admin_token)
            check("API：清理后一览仍只有活跃的流程 A", st == 200 and [it["flow_id"] for it in shares2] == [fid_a], str(shares2))
            with sqlite3.connect(db_path) as conn:
                rows = conn.execute("SELECT flow_id, expires_at FROM flow_shares ORDER BY flow_id").fetchall()
            check("DB：flow_shares 只剩 A 一行（B 已物理删除）", rows == [(fid_a, None)] or len(rows) == 1 and rows[0][0] == fid_a, str(rows))
            st, audit = api("/api/admin/audit-logs?action=share_cleanup", token=admin_token)
            has_audit = st == 200 and any("share_cleanup" in str(it) for it in audit.get("items", []))
            check("API：审计落库 share_cleanup", has_audit, str(st))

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
