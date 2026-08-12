#!/usr/bin/env python3
"""Run39-E INTEG 冒烟：数据源连接超时可视化配置（options.connect_timeout）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5309/8059，仅动这两个端口；Run37-E 5307/8057 → Run38-E 5308/8058 → Run39-E 5309/8059），
结束清理进程、临时库与预览配置。

覆盖（Run39-E 验收）：
1) API 前置：POST /api/datasources options.connect_timeout=45 → 201 且 options 原样回显；
   非法值 0 / 999 → 422（schema 1-300 正整数校验）；
2) UI 表单「高级」折叠区渲染：默认收起，点击展开出现「连接超时（秒，留空默认）」输入框；
3) UI 新增数据源填 45 保存 → 列表 API 复核 options.connect_timeout == 45（落库正确）；
4) UI 编辑回显：重新打开编辑弹窗，展开高级区输入框值 = 45；
5) 全程 0 JS 错误；结束清理（删除冒烟数据源 + 进程 + 临时库）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run39e.py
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
API_PORT = int(os.environ.get("E2E39E_API_PORT", "5309"))
WEB_PORT = int(os.environ.get("E2E39E_WEB_PORT", "8059"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run39E 超时配置冒烟"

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
    db_path = Path(f"/tmp/datasail_run39e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d39e-preview.config.ts"
    admin_token = ""
    ds_ids: list[int] = []  # 冒烟创建的数据源，结束前清理
    ui_ds_name = f"{PREFIX}-{stamp}"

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
        env["DATASAIL_JWT_SECRET"] = f"run39e-{stamp}-secret-0123456789abcdef"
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
            # 复用 run37_a 同款处理：先清 O4 标志再重登
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # API：合法值 201 且 options 原样落库；非法值 422
        st, ds = http(
            "/api/datasources", "POST",
            {"name": f"Run39E-API-{stamp}", "db_type": "mysql", "host": "127.0.0.1",
             "database": "db", "options": {"connect_timeout": 45}},
            admin_token,
        )
        check("API 建数据源 connect_timeout=45 → 201", st == 201 and ds.get("id"), str(st))
        check("API options.connect_timeout 原样落库", st == 201 and ds.get("options", {}).get("connect_timeout") == 45, str(ds.get("options"))[:80])
        if st == 201:
            ds_ids.append(ds["id"])
        for bad in (0, 999):
            st_bad, raw_bad = http(
                "/api/datasources", "POST",
                {"name": f"Run39E-Bad-{stamp}", "db_type": "mysql", "options": {"connect_timeout": bad}},
                admin_token,
            )
            check(f"API 非法 connect_timeout={bad} → 422", st_bad == 422, str(st_bad))

        # ---------- 2. UI：表单高级区渲染 + 新增保存 + 编辑回显 ----------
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

            # 打开新增弹窗 → 高级区默认收起 → 展开 → 填超时
            page.locator("button:has-text('新增数据源')").first.click()
            page.wait_for_selector("[data-testid=ds-advanced-toggle]", timeout=5000)
            check("表单高级区默认收起（面板不可见）", page.locator("[data-testid=ds-advanced-panel]").count() == 0)
            page.click("[data-testid=ds-advanced-toggle]")
            page.wait_for_selector("[data-testid=ds-advanced-panel]", timeout=3000)
            panel_text = page.locator("[data-testid=ds-advanced-panel]").inner_text()
            check("高级区展开：连接超时（秒，留空默认）", "连接超时" in panel_text and "留空默认" in panel_text, panel_text[:80].replace("\n", "|"))

            # 填名称 + 超时 45 → 保存
            page.locator("input[placeholder='名称（必填）']").fill(ui_ds_name)
            page.fill("[data-testid=ds-connect-timeout]", "45")
            page.locator("form button[type=submit]").click()
            page.wait_for_selector(f"text=已创建数据源「{ui_ds_name}」", timeout=5000)
            check("UI 保存成功 toast「已创建数据源…」", True)

            # 列表 API 复核：options.connect_timeout == 45
            st, lst = http("/api/datasources", token=admin_token)
            hit = next((d for d in lst if d["name"] == ui_ds_name), None)
            check("API 复核 UI 新建数据源已落库", st == 200 and hit is not None, str(st))
            check("保存后 options.connect_timeout == 45", bool(hit) and hit["options"].get("connect_timeout") == 45, str(hit.get("options"))[:80] if hit else "")
            if hit:
                ds_ids.append(hit["id"])

            # 编辑回显：重新打开编辑弹窗 → 展开高级区 → 输入框值 = 45
            page.locator(".card", has_text=ui_ds_name).locator("button:has-text('编辑')").click()
            page.wait_for_selector(f"text=编辑数据源「{ui_ds_name}」", timeout=5000)
            # 展开态是组件内存状态：新建时已展开则编辑弹窗直接可见（无需再点）
            if page.locator("[data-testid=ds-advanced-panel]").count() == 0:
                page.click("[data-testid=ds-advanced-toggle]")
            page.wait_for_selector("[data-testid=ds-advanced-panel]", timeout=3000)
            val = page.locator("[data-testid=ds-connect-timeout]").input_value()
            check("编辑回显 connect_timeout=45", val == "45", val)
            # 清空 = 留空默认：删掉值再保存，options 不再含 connect_timeout
            page.fill("[data-testid=ds-connect-timeout]", "")
            page.locator("form button[type=submit]").click()
            page.wait_for_selector("text=已保存", timeout=5000)
            _, lst2 = http("/api/datasources", token=admin_token)
            hit2 = next((d for d in lst2 if d["name"] == ui_ds_name), None)
            check("清空超时保存后 options 不含 connect_timeout", bool(hit2) and "connect_timeout" not in (hit2.get("options") or {}), str(hit2.get("options"))[:80] if hit2 else "")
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
