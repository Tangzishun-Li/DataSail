#!/usr/bin/env python3
"""Run30-E E2E 冒烟：分享链接访问码保护（设码 → 公开页输码 → 看到流程 → 错码被拒）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口），结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run30e_share_access_code.py

覆盖（验收标准逐条，断言 ≥20）：
1) 造数：管理员 2 个流程（A 设访问码 / B 无码对照）；
2) 后端语义：无码分享直接 200；设码后无码访问 → need_code（200 + token_prefix，不计数）；
   错码 → 401（不计数）；对码 → 200 正常返回流程视图（view_count +1 且仅成功查看计数）；
   PATCH 编辑：清除码后免码可读 / 补设码后需输码；
3) UI ShareDialog：生成时设码 → 「已设访问码」徽标（run30e-has-code-badge）；
4) UI 匿名 SharePage：设码链接打开 → 访问码输入框（run30e-code-input）→ 错码提示
   （run30e-code-error）→ 对码 → 看到流程节点卡片；无码分享链接照常直接打开；
5) O4 首登改密适配（login 响应 must_change_password 清标志）；全程 0 JS 错误；
   端口自管：环境冲突（端口被并发 worker 接管，本人造数消失）退出码 2。
"""
from __future__ import annotations

import json
import os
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

PREFIX = "Run30E访问码保护冒烟"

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


def main():
    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run30e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d30e-preview.config.ts"
    backend_proc = frontend_proc = None
    started = False
    token = ""
    flow_a = flow_b = None
    share_a = share_b = ""

    try:
        # ---------- 0. 自管服务：全新隔离库 + 全新后端 + vite preview ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run30e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 2. 造数：2 流程 + 2 分享（A 设码 / B 无码） ----------
        st, r = api("/api/flows", "POST", {"name": f"Run30E设码A{stamp}", "description": "", "dsl": _constant_dsl()}, token)
        assert st == 201, r
        flow_a = r["id"]
        st, r = api("/api/flows", "POST", {"name": f"Run30E无码B{stamp}", "description": "", "dsl": _constant_dsl()}, token)
        assert st == 201, r
        flow_b = r["id"]
        st, r = api(f"/api/flows/{flow_a}/share", "POST", {"access_code": "run30e-pass"}, token)
        assert st == 200, r
        share_a = r.get("token", "")
        st, r = api(f"/api/flows/{flow_b}/share", "POST", {}, token)
        assert st == 200, r
        share_b = r.get("token", "")
        assert share_a and share_b and share_a != share_b, "分享 token 缺失"
        check("造数：A 设码分享 + B 无码分享创建成功", True, f"A={flow_a} B={flow_b}")

        # 环境守卫：并发 kanban worker 可能接管 5300/8050（同机多卡并行约定）。
        _, flows_now = api("/api/flows", token=token)
        flows_list = flows_now if isinstance(flows_now, list) else flows_now.get("items", [])
        if not any(f.get("id") == flow_a for f in flows_list):
            print("  环境冲突：端口被并发 worker 接管（流程消失），本轮放弃重试语义")
            sys.exit(2)

        # ---------- 3. 后端语义：need_code / 错码 401 / 对码 200 + 计数语义 ----------
        st, body = api(f"/share/{share_b}")
        check("B 无码分享直接 200（行为不变，无 need_code）", st == 200 and "need_code" not in body, f"status={st}")

        st, body = api(f"/share/{share_a}")
        check("A 设码分享未带码 → 200 + need_code + token_prefix", st == 200 and body.get("need_code") is True and body.get("token_prefix") == share_a[:8], str(body))

        st, body = api(f"/share/{share_a}?code=wrong-code")
        check("A 错码 → 401 + detail 访问码错误", st == 401 and body.get("detail") == "访问码错误", f"status={st}")

        st, body = api(f"/share/{share_a}?code=run30e-pass")
        check("A 对码 → 200 返回流程视图（name + dsl.nodes）", st == 200 and body.get("name", "").startswith("Run30E设码A") and len(body.get("dsl", {}).get("nodes", [])) == 3, f"status={st}")

        st, info = api(f"/api/flows/{flow_a}/share", token=token)
        check("view_count 仅成功查看计数（need_code/错码后仍为 1）", st == 200 and info.get("view_count") == 1, f"vc={info.get('view_count')}")
        st, info = api(f"/api/flows/{flow_b}/share", token=token)
        check("B 无码分享 view_count == 1（直接访问已计）", st == 200 and info.get("view_count") == 1, f"vc={info.get('view_count')}")
        st, info = api(f"/api/flows/{flow_a}/share", token=token)
        check("详情携带 has_access_code（A 为 True，且无 hash/明文泄露）", st == 200 and info.get("has_access_code") is True and "access_code_hash" not in info, str(info.get("has_access_code")))

        # PATCH 编辑：清除码 → 免码可读
        st, info = api(f"/api/flows/{flow_a}/share", "PATCH", {"access_code": ""}, token)
        check("PATCH 清除访问码 → has_access_code False", st == 200 and info.get("has_access_code") is False, str(info))
        st, body = api(f"/share/{share_a}")
        check("清除码后免码可读（token 不变）", st == 200 and "need_code" not in body, f"status={st}")
        # PATCH 补设码 → 恢复闸门
        st, info = api(f"/api/flows/{flow_a}/share", "PATCH", {"access_code": "run30e-pass"}, token)
        check("PATCH 补设访问码 → 恢复闸门", st == 200 and info.get("has_access_code") is True, str(info))
        st, body = api(f"/share/{share_a}")
        check("补设码后无码访问再次 need_code", st == 200 and body.get("need_code") is True, str(body))

        # ---------- 4. Playwright：ShareDialog 徽标 + 匿名 SharePage 输码流程 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # 登录 → 流程页 → 打开 A 流程的分享管理弹窗 → 已设访问码徽标
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)

            # 打开 A 流程的分享管理（流程页 → 编辑器 Ribbon：先切「文件」标签，再点「分享链接管理」）
            row = page.locator(f'text=Run30E设码A{stamp}')
            row.wait_for(state="visible", timeout=15000)
            row.click()
            page.wait_for_url(f"**/#/flows/{flow_a}", timeout=10000)
            page.locator('button:has-text("文件")').first.wait_for(state="visible", timeout=10000)
            page.locator('button:has-text("文件")').first.click()
            share_btn = page.locator('button:has-text("分享链接管理")').first
            share_btn.wait_for(state="visible", timeout=10000)
            share_btn.click()
            badge = page.locator('[data-testid="run30e-has-code-badge"]')
            badge.wait_for(state="visible", timeout=10000)
            check("UI ShareDialog 当前分享行显示「已设访问码」徽标", badge.count() == 1)
            # 访问码输入框 + 「清除访问码」按钮（已设码 + 留空）
            clear_btn = page.locator('[data-testid="run30e-save-access-code"]')
            clear_btn.wait_for(state="visible", timeout=5000)
            check("UI ShareDialog 提供访问码编辑区（清除按钮文案）", clear_btn.inner_text() == "清除访问码", repr(clear_btn.inner_text()))
            page.locator('button.btn-dialog', has_text='关闭').click()
            badge.wait_for(state="detached", timeout=5000)

            # 匿名 SharePage：设码链接 → 输码框 → 错码 → 对码 → 流程卡片
            anon_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            anon_page = anon_ctx.new_page()
            anon_js_errors: list[str] = []
            anon_page_errors: list[str] = []
            anon_page.on("console", lambda m: anon_js_errors.append(m.text) if m.type == "error" else None)
            anon_page.on("pageerror", lambda e: anon_page_errors.append(str(e)))

            anon_page.goto(BASE + f"/#/share/{share_a}")
            code_input = anon_page.locator('[data-testid="run30e-code-input"]')
            code_input.wait_for(state="visible", timeout=10000)
            check("UI 匿名 SharePage 设码链接 → 渲染访问码输入框", True)

            # 错码 → 错误提示（URL 不变）
            anon_page.fill('[data-testid="run30e-code-input"]', "bad-code")
            anon_page.click('[data-testid="run30e-code-submit"]')
            err = anon_page.locator('[data-testid="run30e-code-error"]')
            err.wait_for(state="visible", timeout=10000)
            check("UI 错码 → 显示「访问码错误，请重新输入」", "访问码错误" in err.inner_text(), repr(err.inner_text()))
            check("UI 错码后仍在输码页（URL token 不变）", "/share/" + share_a in anon_page.url)

            # 对码 → 看到流程节点卡片
            anon_page.fill('[data-testid="run30e-code-input"]', "run30e-pass")
            anon_page.click('[data-testid="run30e-code-submit"]')
            anon_page.wait_for_selector("text=常量", timeout=10000)
            check("UI 对码 → 渲染流程视图（节点卡片可见）", anon_page.locator("text=输出").count() >= 1)
            anon_ctx.close()

            # 匿名 SharePage：无码链接直接打开（行为不变）
            anon2 = browser.new_context(viewport={"width": 1440, "height": 900})
            anon2_page = anon2.new_page()
            anon2_page.goto(BASE + f"/#/share/{share_b}")
            anon2_page.wait_for_selector("text=常量", timeout=10000)
            check("UI 匿名 SharePage 无码链接直接打开（无输码框）", anon2_page.locator('[data-testid="run30e-code-input"]').count() == 0)
            anon2.close()

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error（管理会话）", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常（管理会话）", len(page_errors) == 0, "; ".join(page_errors[:3]))
            # 匿名会话：故意输错码会触发一次预期的 401 资源错误（浏览器 console 必打），
            # 应用侧已通过 run30e-code-error 正常提示；其余 console error 必须为 0。
            anon_real = [e for e in anon_js_errors if "ERR_CONNECTION_REFUSED" not in e and "401" not in e]
            check("全程 0 JS console error（匿名会话，剔除预期 401 错码请求）", len(anon_real) == 0, "; ".join(anon_real[:3]))
            check("全程 0 页面异常（匿名会话）", len(anon_page_errors) == 0, "; ".join(anon_page_errors[:3]))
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
