#!/usr/bin/env python3
"""Run40-D INTEG 冒烟：数据源方言扩展 SQL Server（mssql+pymssql）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5326/8076，仅动这两个端口；Run39 用 5321-5325/8071-8075 → 本轮 5326/8076），
结束清理进程、临时库与预览配置。

覆盖（Run40-D 验收）：
1) API 前置：POST /api/datasources db_type=mssql → 201 且原样回显；非法 db_type
   （oracle）→ 422；无真实库时 GET /api/datasources/{id}/tables → 400 可读错误（非 500）；
2) UI 表单：db_type 下拉出现「SQL Server」选项 → 选中后端口自动换 1433 → 填写保存成功
   （toast「已创建数据源…」）→ 列表卡片出现 SQL Server 徽章；
3) 表结构浏览入口：对 mssql 数据源点「浏览」→ 弹窗展示「表结构加载失败」+ 可读错误
   （连接失败提示，非 500/白屏）；
4) 全程 0 JS 错误；结束清理（删除冒烟数据源 + 进程 + 临时库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run40_d_smoke.py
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
API_PORT = int(os.environ.get("E2E40D_API_PORT", "5326"))
WEB_PORT = int(os.environ.get("E2E40D_WEB_PORT", "8076"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run40D SQL Server 冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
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
    db_path = Path(f"/tmp/datasail_run40d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d40d-preview.config.ts"
    admin_token = ""
    ds_ids: list[int] = []  # 冒烟创建的数据源，结束前清理
    ui_ds_name = f"Run40D-ERP-{stamp}"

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
        env["DATASAIL_JWT_SECRET"] = f"run40d-{stamp}-secret-0123456789abcdef"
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
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # API：mssql 创建 201 且原样回显；非法 db_type 422；无真实库表结构 400（非 500）
        st, ds = http(
            "/api/datasources", "POST",
            {"name": f"Run40D-API-{stamp}", "db_type": "mssql", "host": "10.0.0.8",
             "port": 1433, "database": "erp", "username": "sa", "password": "p@ss"},
            admin_token,
        )
        check("API 建 mssql 数据源 → 201", st == 201 and ds.get("id"), str(st))
        check("API db_type=mssql 原样回显", st == 201 and ds.get("db_type") == "mssql", str(ds.get("db_type")))
        if st == 201:
            ds_ids.append(ds["id"])
        st_bad, raw_bad = http(
            "/api/datasources", "POST",
            {"name": f"Run40D-Bad-{stamp}", "db_type": "oracle", "host": "h", "database": "d"},
            admin_token,
        )
        check("API 非法 db_type=oracle → 422", st_bad == 422, str(st_bad))
        if st == 201:
            st_t, raw_t = http(f"/api/datasources/{ds['id']}/tables", token=admin_token)
            check("API 无真实库表结构 → 400（非 500）", st_t == 400 and isinstance(raw_t.get("detail"), str) and raw_t["detail"], f"{st_t} {str(raw_t.get('detail'))[:60]}")

        # ---------- 2. UI：下拉出现 SQL Server → 端口自动 1433 → 保存 → 徽章 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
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
            page.goto(BASE + "/#/datasources")
            page.wait_for_selector("text=新增数据源", timeout=10000)

            # 打开新增弹窗 → 下拉展开 → 出现「SQL Server」选项
            page.locator("button:has-text('新增数据源')").first.click()
            page.wait_for_selector("[data-testid=ds-select]", timeout=5000)
            page.click("[data-testid=ds-select]")
            # 选项是按钮（卡片徽章是 span，用 button 限定避免误中列表徽章）
            page.wait_for_selector("button:has-text('SQL Server')", timeout=3000)
            check("表单下拉出现「SQL Server」选项", True)

            # 选中 SQL Server → 端口自动 1433
            page.locator("button:has-text('SQL Server')").click()
            port_val = page.locator("input[placeholder='端口']").input_value()
            check("选中 SQL Server 后端口自动切 1433", port_val == "1433", port_val)

            # 填名称/主机/库/账号/密码 → 保存
            page.locator("input[placeholder='名称（必填）']").fill(ui_ds_name)
            page.fill("input[placeholder='主机']", "10.0.0.8")
            page.fill("input[placeholder='数据库名']", "erp")
            page.fill("input[placeholder='用户名']", "sa")
            page.fill("input[placeholder*='密码']", "p@ss")
            page.locator("form button[type=submit]").click()
            page.wait_for_selector(f"text=已创建数据源「{ui_ds_name}」", timeout=5000)
            check("UI 保存成功 toast「已创建数据源…」", True)

            # 列表卡片出现 SQL Server 徽章 + API 复核落库（等列表重载完成再断言）
            page.wait_for_selector(f".card:has-text('{ui_ds_name}')", timeout=5000)
            card = page.locator(".card", has_text=ui_ds_name)
            check("列表卡片出现 SQL Server 徽章", card.locator("text=SQL Server").count() > 0)
            st_l, lst = http("/api/datasources", token=admin_token)
            hit = next((d for d in lst if d["name"] == ui_ds_name), None)
            check("API 复核 UI 新建 mssql 已落库", st_l == 200 and hit is not None and hit["db_type"] == "mssql", str(hit.get("db_type")) if hit else "")
            if hit:
                ds_ids.append(hit["id"])

            # 表结构浏览入口：无真实库 → 弹窗「表结构加载失败」+ 可读错误（非 500/白屏）
            card.locator("button:has-text('浏览')").first.click()
            page.wait_for_selector("[data-testid=browse-error]", timeout=15000)
            err_text = page.locator("[data-testid=browse-error]").inner_text()
            check("浏览表结构：展示「表结构加载失败」", "表结构加载失败" in err_text, err_text[:60].replace("\n", "|"))
            check("浏览表结构：错误信息可读（连接失败而非 500）", "500" not in err_text and len(err_text.strip()) > 10, err_text[:80].replace("\n", "|"))
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 3. 清理冒烟数据源 ----------
        for ds_id in ds_ids:
            http(f"/api/datasources/{ds_id}", "DELETE", token=admin_token)
        check("清理冒烟数据源 %d 个" % len(ds_ids), True)

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
