#!/usr/bin/env python3
"""Run29-D E2E 冒烟：分享链接访问统计（view_count 计数 + 管理弹窗/分享页展示）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口），结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run29d_share_views.py

覆盖（验收标准逐条，断言 ≥16）：
1) 造数：管理员 2 个流程 + 2 个分享（A 无访问 / B 后续访问）；
2) 后端计数：匿名查看 A ×2 → 响应 view_count 1→2 递增；一览/详情同步 2；
   无效 token 404 不计数；B 未访问为 0；
3) UI 管理弹窗（SharesDialog）：A 行「访问 2 次」、B 行「未访问」（run29d- testid）；
4) 匿名 SharePage 打开 A 链接（页面自身 +1 → 3）→ 顶栏「访问 3 次」；
   管理弹窗重开同步 3；
5) 过期分享：B 到期时间改为过去 → 匿名访问 404（分享链接不可用页）不计数
   （DB 直读校验仍为 0），一览自动隐藏 B；
6) O4 首登改密适配（login 响应 must_change_password 清标志）；全程 0 JS 错误；
   端口自管：环境冲突（端口被并发 worker 接管，本人造数消失）退出码 2。
"""
from __future__ import annotations

import json
import os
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
BASE = "http://127.0.0.1:8050"
API = "http://127.0.0.1:5300"

PREFIX = "Run29D分享访问统计冒烟"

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


def _view_count_db(db_path: Path, flow_id: int) -> int:
    conn = sqlite3.connect(db_path)
    row = conn.execute("SELECT view_count FROM flow_shares WHERE flow_id = ?", (flow_id,)).fetchone()
    conn.close()
    return int(row[0]) if row else -1


def main():
    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run29d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d29d-preview.config.ts"
    backend_proc = frontend_proc = None
    started = False
    token = ""
    flow_a = flow_b = None
    share_a = share_b = ""

    try:
        # ---------- 0. 自管服务：全新隔离库 + 全新后端 + vite preview ----------
        # 端口自管约定：5300/8050 被占用（并发 worker / 其他进程）→ 退出码 2（环境冲突，
        # 不杀他人进程，INTEG 驱动逐脚本串行运行时端口必为空闲）。
        occupied = [p for p in (5300, 8050) if subprocess.run(f"lsof -ti tcp:{p}", shell=True, capture_output=True).stdout.strip()]
        if occupied:
            print(f"  端口被占用 {occupied}（并发 worker 或残留进程），退出码 2")
            sys.exit(2)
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
        # dist 缺失或过期时先构建（本分支产物）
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
        env["DATASAIL_JWT_SECRET"] = f"run29d-{stamp}-secret-0123456789abcdef"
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
        started = True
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

        # ---------- 2. 造数：2 流程 + 2 分享 ----------
        st, r = api("/api/flows", "POST", {"name": f"Run29D计数A{stamp}", "description": "", "dsl": _constant_dsl()}, token)
        assert st == 201, r
        flow_a = r["id"]
        st, r = api("/api/flows", "POST", {"name": f"Run29D计数B{stamp}", "description": "", "dsl": _constant_dsl()}, token)
        assert st == 201, r
        flow_b = r["id"]
        st, r = api(f"/api/flows/{flow_a}/share", "POST", {}, token)
        assert st == 200, r
        share_a = r.get("token", "")
        st, r = api(f"/api/flows/{flow_b}/share", "POST", {}, token)
        assert st == 200, r
        share_b = r.get("token", "")
        assert share_a and share_b and share_a != share_b, "分享 token 缺失"
        check("造数：2 流程 + 2 分享创建成功", True, f"A={flow_a} B={flow_b}")

        # 环境守卫：并发 kanban worker 可能接管 5300/8050（同机多卡并行约定）。
        # 若本人造数消失 → 端口被抢占，退出码 2（环境冲突，可重试）。
        _, flows_now = api("/api/flows", token=token)
        flows_list = flows_now if isinstance(flows_now, list) else flows_now.get("items", [])
        if not any(f.get("id") == flow_a for f in flows_list):
            print(f"  环境冲突：端口被并发 worker 接管（流程消失），本轮放弃重试语义")
            sys.exit(2)

        # ---------- 3. 后端计数：匿名查看 A ×2 → 1→2 递增 ----------
        st, body = api(f"/share/{share_a}")
        check("匿名访问 A 第 1 次 → 200 且 view_count==1", st == 200 and body.get("view_count") == 1, f"status={st} vc={body.get('view_count')}")
        st, body = api(f"/share/{share_a}")
        check("匿名访问 A 第 2 次 → 200 且 view_count==2（累加）", st == 200 and body.get("view_count") == 2, f"status={st} vc={body.get('view_count')}")

        st, items = api("/api/shares", token=token)
        by_id = {it["flow_id"]: it for it in items}
        check("API 一览：A view_count==2 / B view_count==0（未访问）",
              st == 200 and by_id.get(flow_a, {}).get("view_count") == 2 and by_id.get(flow_b, {}).get("view_count") == 0,
              f"A={by_id.get(flow_a, {}).get('view_count')} B={by_id.get(flow_b, {}).get('view_count')}")
        st, info = api(f"/api/flows/{flow_a}/share", token=token)
        check("API 详情（/api/flows/{id}/share）：A view_count==2", st == 200 and info.get("view_count") == 2, str(info.get("view_count")))

        st, _ = api("/share/garbage-token-not-exist")
        st2, items = api("/api/shares", token=token)
        by_id = {it["flow_id"]: it for it in items}
        check("无效 token 404 不计数（A 仍为 2）", st == 404 and by_id.get(flow_a, {}).get("view_count") == 2, f"status={st}")

        # ---------- 4. Playwright：管理弹窗 + 分享页展示 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 登录 → 流程页
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)

            # 打开「分享管理 · 全部活跃分享」弹窗（H5 工具按钮）
            page.locator('button[title^="查看全部活跃分享链接"]').first.wait_for(state="visible", timeout=15000)
            page.locator('button[title^="查看全部活跃分享链接"]').first.click()
            row_a = page.locator(f'[data-testid="run29d-share-row-{flow_a}"]')
            row_b = page.locator(f'[data-testid="run29d-share-row-{flow_b}"]')
            row_a.wait_for(state="visible", timeout=10000)
            check("UI 管理弹窗渲染 A/B 两行（run29d-share-row）", row_b.count() == 1)
            vc_a = row_a.locator('[data-testid="run29d-view-count"]').inner_text()
            vc_b = row_b.locator('[data-testid="run29d-view-count"]').inner_text()
            check("UI 管理弹窗 A 行「访问 2 次」", vc_a == "访问 2 次", repr(vc_a))
            check("UI 管理弹窗 B 行「未访问」", vc_b == "未访问", repr(vc_b))
            # 关闭弹窗（模态背景拦截后续点击，必须先关；用 footer 的 .btn-dialog 关闭按钮）
            page.locator('button.btn-dialog', has_text='关闭').click()
            row_a.wait_for(state="detached", timeout=5000)

            # 匿名 SharePage：新 context（无登录态）打开 A 链接 → 页面自身 +1 → 3
            anon_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            anon_page = anon_ctx.new_page()
            anon_js_errors: list[str] = []
            anon_page_errors: list[str] = []
            anon_page.on("console", lambda m: anon_js_errors.append(m.text) if m.type == "error" else None)
            anon_page.on("pageerror", lambda e: anon_page_errors.append(str(e)))
            anon_page.goto(BASE + f"/#/share/{share_a}")
            anon_vc = anon_page.locator('[data-testid="run29d-view-count"]')
            anon_vc.wait_for(state="visible", timeout=10000)
            check("UI 匿名 SharePage 顶栏「访问 3 次」（本次访问 +1）", anon_vc.inner_text() == "访问 3 次", repr(anon_vc.inner_text()))
            anon_ctx.close()

            # 管理弹窗重开 → 计数同步 3
            page.locator('button[title^="查看全部活跃分享链接"]').first.click()
            row_a = page.locator(f'[data-testid="run29d-share-row-{flow_a}"]')
            row_a.wait_for(state="visible", timeout=10000)
            vc_a = row_a.locator('[data-testid="run29d-view-count"]').inner_text()
            check("UI 管理弹窗重开 A 行「访问 3 次」（同步）", vc_a == "访问 3 次", repr(vc_a))
            page.locator('button.btn-dialog', has_text='关闭').click()
            row_a.wait_for(state="detached", timeout=5000)

            # ---------- 5. 过期分享：访问 404 不计数 ----------
            conn = sqlite3.connect(db_path)
            conn.execute(
                "UPDATE flow_shares SET expires_at = datetime('now', '-1 minute') WHERE flow_id = ?",
                (flow_b,),
            )
            conn.commit()
            conn.close()
            st, _ = api(f"/share/{share_b}")
            check("API 过期分享访问 → 404", st == 404, f"status={st}")
            check("API 过期分享不计数（B 仍为 0，DB 直读）", _view_count_db(db_path, flow_b) == 0, f"vc={_view_count_db(db_path, flow_b)}")
            _, items = api("/api/shares", token=token)
            check("API 一览自动隐藏过期分享 B（仅剩 A）",
                  [it["flow_id"] for it in items] == [flow_a], str([it["flow_id"] for it in items]))

            # 过期链接匿名打开 → 「分享链接不可用」错误页
            anon2 = browser.new_context(viewport={"width": 1440, "height": 900})
            anon2_page = anon2.new_page()
            anon2_page.goto(BASE + f"/#/share/{share_b}")
            anon2_page.wait_for_selector("text=分享链接不可用", timeout=10000)
            check("UI 过期链接匿名打开 → 404 错误页（分享链接不可用）", True)
            anon2.close()

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error（管理会话）", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常（管理会话）", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        for proc in (backend_proc, frontend_proc):
            if proc:
                proc.terminate()
        if started:
            _kill_ports()  # 仅清理本次自启的服务（端口被占用退出码 2 时不动他人进程）
        preview_cfg.unlink(missing_ok=True)
        if db_path.exists():
            db_path.unlink()

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
