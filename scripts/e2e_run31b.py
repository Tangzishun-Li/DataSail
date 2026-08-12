#!/usr/bin/env python3
"""Run31-B E2E 冒烟：审计日志关键词搜索（keyword 与既有筛选 AND 叠加、防抖、清空恢复）。

自管模式（端口 5301/8051 自起自清，绝不动用户 :8000）：全新隔离库 + 全新后端 + vite preview
前端 + O4 首登改密适配。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run31b.py

覆盖（验收逐条，断言 ≥15）：
1) API 造数：建 2+ 条审计记录（创建/发布「星空检索流程」、创建「麦田数据流程」）；
2) UI 审计页顶部关键词搜索「星空」→ 表格恰好 2 行（create+publish），行内容含
   星空检索流程，计数「共 2 条记录」联动；
3) 关键词与既有筛选 AND 叠加：操作=创建 + 关键词「星空」→ 1 行；
4) 无匹配关键词 → 空态「暂无审计记录」+ 共 0 条；
5) 清空按钮恢复全量；重置按钮同时清关键词与其它筛选并恢复全量；
6) 全程 0 JS error；结束清理（进程/隔离库/预览配置）。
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
BASE = "http://127.0.0.1:8051"
API = "http://127.0.0.1:5301"
PORTS = (5301, 8051)

PREFIX = "Run31B审计关键词冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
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
    # ---------- 0a. 端口自管：被占用直接退出码 2 ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run31b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d31b-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""
    flow_ids: list[int] = []

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 全新后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            "    port: 8051,\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            "      '/api': { target: 'http://127.0.0.1:5301', changeOrigin: true },\n"
            "      '/share': { target: 'http://127.0.0.1:5301', changeOrigin: true },\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run31b-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = "http://127.0.0.1:5301"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5301", "--log-level", "warning"],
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
        check("自管服务就绪（后端 5301 + 前端 8051）", _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配（新建库默认 must_change_password=True） ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login)
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # ---------- 2. API 造审计记录：2+ 条（create/publish 星空检索流程、create 麦田数据流程） ----------
        dsl = {
            "nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "sql_source", "label": "查",
                 "config": {"datasource_id": 1, "sql": "SELECT 1 AS x", "params": {}}},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
        }
        stamp2 = str(int(time.time()))
        for name in ("星空检索流程", "麦田数据流程"):
            st, f = api("/api/flows", "POST", {"name": name, "description": "Run31-B 关键词冒烟", "dsl": dsl}, token)
            assert st in (200, 201), f
            flow_ids.append(f["id"])
        st, _ = api(f"/api/flows/{flow_ids[0]}/publish", "POST", token=token)
        assert st in (200, 201)
        st, audits = api("/api/admin/audit-logs?keyword=%E6%98%9F%E7%A9%BA", token=token)  # 星空
        check("API：关键词「星空」命中 2 条审计", st == 200 and audits["total"] == 2, f"total={audits.get('total')}")
        check(
            "API：命中行均为星空检索流程（create+publish）",
            {i["action"] for i in audits["items"]} == {"create", "publish"}
            and all(i["detail"].get("name") == "星空检索流程" for i in audits["items"]),
        )

        # ---------- 3. UI：审计页关键词搜索 ----------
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

            shots = ROOT / "docs" / "screenshots" / "run31-b-audit-search"
            shots.mkdir(parents=True, exist_ok=True)

            page.goto(BASE + "/#/audit-logs")
            page.wait_for_selector("table.tbl tbody tr", timeout=30000)
            page.wait_for_timeout(600)

            def row_count() -> int:
                return page.locator("table.tbl tbody tr").count()

            def footer_text() -> str:
                return page.locator("div.mt-4.flex.items-center.justify-between").inner_text()

            baseline = row_count()
            check("审计页表格有全量记录（baseline）", baseline >= 4, f"rows={baseline}")

            kw = page.locator("[data-testid='audit-keyword-search']")
            # ---- 关键词搜索：星空 → 2 行 ----
            kw.fill("星空")
            page.wait_for_function("document.querySelectorAll('table.tbl tbody tr').length === 2", timeout=8000)
            check("搜索「星空」→ 表格恰好 2 行（create+publish）", row_count() == 2, f"rows={row_count()}")
            texts = [page.locator("table.tbl tbody tr").nth(i).inner_text() for i in range(2)]
            check(
                "命中行内容均为「星空检索流程」",
                all("星空检索流程" in t for t in texts) and all("创建" in t or "发布" in t for t in texts),
                " | ".join(t[:40].replace("\n", "/") for t in texts),
            )
            check("计数联动「共 2 条记录」", "共 2 条记录" in footer_text(), footer_text().replace("\n", " "))
            page.screenshot(path=str(shots / "keyword-2rows.png"))

            # ---- 与既有筛选 AND 叠加：操作=创建 + 关键词「星空」→ 1 行 ----
            page.locator("select").nth(0).select_option("create")
            page.get_by_role("button", name="查询", exact=True).click()
            page.wait_for_function("document.querySelectorAll('table.tbl tbody tr').length === 1", timeout=8000)
            check("AND 叠加：操作=创建 + 星空 → 1 行", row_count() == 1, f"rows={row_count()}")
            check("AND 叠加：计数 共 1 条记录", "共 1 条记录" in footer_text(), footer_text().replace("\n", " "))
            page.screenshot(path=str(shots / "keyword-and-create.png"))

            # ---- 重置：关键词与筛选一并清空，恢复全量 ----
            page.get_by_role("button", name="重置", exact=True).click()
            page.wait_for_function(
                f"document.querySelectorAll('table.tbl tbody tr').length === {baseline}", timeout=8000
            )
            check("重置后恢复全量（关键词+操作筛选均清）", row_count() == baseline, f"rows={row_count()}")

            # ---- 无匹配 → 空态行（暂无审计记录）+ 共 0 条 ----
            kw.fill("zzz不存在的关键词")
            page.wait_for_function("document.querySelectorAll('table.tbl tbody tr').length === 1", timeout=8000)
            check("无匹配 → 表格仅剩空态占位行", row_count() == 1, f"rows={row_count()}")
            check("无匹配 → 空态提示可见", page.get_by_text("暂无审计记录").is_visible())
            check("无匹配 → 计数 共 0 条记录", "共 0 条记录" in footer_text(), footer_text().replace("\n", " "))
            page.screenshot(path=str(shots / "no-match.png"))

            # ---- 清空按钮 → 恢复全量 ----
            page.locator("[data-testid='audit-keyword-clear']").click()
            page.wait_for_function(
                f"document.querySelectorAll('table.tbl tbody tr').length === {baseline}", timeout=8000
            )
            check("清空按钮恢复全量", row_count() == baseline, f"rows={row_count()}")
            check("清空后计数恢复", f"共 {baseline} 条记录" in footer_text(), footer_text().replace("\n", " "))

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
        print("失败项：")
        for f in failed:
            print("  - " + f)
        sys.exit(1)


if __name__ == "__main__":
    main()
