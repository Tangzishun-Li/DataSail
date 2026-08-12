#!/usr/bin/env python3
"""Run38-C E2E 冒烟：表达式内置函数库（contains/coalesce/format_date 等）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5303/8053，仅动这两个端口），结束清理进程与临时文件。
用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run38c_expr_functions.py

覆盖（验收标准逐条）：
1) API：常量节点（含 None/日期串/状态串）→ transform compute 用
   contains/coalesce/format_date 各一个 → debug-run → 逐字段断言结果正确；
2) UI：画布打开该流程，选中 transform 节点 → 函数芯片条含新函数名；
   表达式输入框输入 `{{` 弹出候选下拉（.expr-popup）含新函数名，输入 co 过滤后
   仍可搜到 contains/coalesce；Escape 关闭；
3) UI：点「试运行」（体检拦截则忽略继续）→ 试运行结果面板成功且含计算字段与值；
4) 全程 0 JS error；结束清理（删除冒烟流程、杀进程、删预览配置与隔离库）。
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
# 端口可用环境变量覆盖（并行冒烟时避开其他 worker 占用的端口）
API_PORT = int(os.environ.get("E2E38C_API_PORT", "5303"))
WEB_PORT = int(os.environ.get("E2E38C_WEB_PORT", "8053"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run38C表达式函数库冒烟"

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


_our_pgids: list[int] = []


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
    db_path = Path(f"/tmp/datasail_run38c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d38c-preview.config.ts"
    backend_proc = frontend_proc = None
    admin_token = ""
    flow_id = None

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
        env["DATASAIL_JWT_SECRET"] = f"run38c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 登录（O4 首登改密适配） ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # ---------- 2. API：常量 → transform compute（contains/coalesce/format_date）→ 输出 ----------
        rows = [
            {"id": 1, "status": "已发货", "note": None, "order_date": "2026-08-01"},
            {"id": 2, "status": "待发货", "note": "加急", "order_date": "2026-08-05"},
        ]
        dsl = {
            "nodes": [
                {"id": "c1", "type": "constant", "label": "常量", "config": {"rows": rows}},
                {
                    "id": "t1", "type": "transform", "label": "计算", "config": {
                        "operation": "compute",
                        "expressions": [
                            {"as": "is_shipped", "expr": "contains(status, '已')"},
                            {"as": "note_filled", "expr": "coalesce(note, '无备注')"},
                            {"as": "order_date_cn", "expr": "format_date(order_date, '%Y年%m月%d日')"},
                        ],
                    },
                },
                {"id": "o1", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [
                {"id": "e1", "source": "c1", "target": "t1"},
                {"id": "e2", "source": "t1", "target": "o1"},
            ],
        }
        flow_name = f"Run38C表达式冒烟{stamp}"
        st, flow = api("/api/flows", "POST", {"name": flow_name, "description": "run38c", "dsl": dsl}, admin_token)
        assert st == 201, (st, flow)
        flow_id = flow["id"]

        st, run = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, admin_token)
        check("API：debug-run 200 且无执行错误", st == 200 and not run.get("error"), str(run.get("error"))[:120])
        recs = run.get("node_outputs", {}).get("t1", {}).get("records", [])
        check("API：transform 输出 2 行", len(recs) == 2, f"rows={len(recs)}")
        if len(recs) == 2:
            r1, r2 = recs[0], recs[1]
            check("contains：已发货 → is_shipped=True；待发货 → False",
                  r1.get("is_shipped") is True and r2.get("is_shipped") is False,
                  f"{r1.get('is_shipped')}/{r2.get('is_shipped')}")
            check("coalesce：note=None → '无备注'；note=加急 → '加急'",
                  r1.get("note_filled") == "无备注" and r2.get("note_filled") == "加急",
                  f"{r1.get('note_filled')}/{r2.get('note_filled')}")
            check("format_date：2026-08-01 → '2026年08月01日'",
                  r1.get("order_date_cn") == "2026年08月01日" and r2.get("order_date_cn") == "2026年08月05日",
                  f"{r1.get('order_date_cn')}/{r2.get('order_date_cn')}")

        # ---------- 3. UI：画布打开流程 → transform 节点芯片 + {{ 弹窗候选 ----------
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
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)
            page.wait_for_selector("button:has-text('新建流程')", timeout=10000)

            # 打开 API 建好的流程编辑器
            page.click(f"text={flow_name}")
            page.wait_for_selector(".react-flow__node", timeout=10000)
            page.wait_for_timeout(800)
            # 选中 transform 节点（限定画布内：节点库 palette 也有同名 data-node-type）→ 属性面板「计算表达式」输入区
            page.locator('.react-flow__node [data-node-type="transform"]').first.click(force=True)
            ta = page.locator('textarea[data-expr-area="计算表达式"]')
            ta.wait_for(state="visible", timeout=8000)
            check("UI：选中 transform 节点露出「计算表达式」输入区", True)

            # 函数芯片条：新函数名全部可见
            chip_names = [t.strip() for t in page.locator("button.expr-chip-fn").all_inner_texts()]
            for fn in ("contains", "coalesce", "format_date", "date_add", "substr", "to_int", "not_empty"):
                check(f"UI：函数芯片含 {fn}", fn in chip_names, f"chips={len(chip_names)}")

            # 表达式输入框输入 {{ → 候选下拉含新函数名（press_sequentially 自带聚焦，
            # 等价真实键入；失败重试一次——追加的 {{ 不影响触发匹配）
            ta.press_sequentially("{{", delay=50)
            popup = page.locator(".expr-popup")
            try:
                popup.wait_for(state="visible", timeout=4000)
            except Exception:
                ta.press_sequentially("{{", delay=50)
                popup.wait_for(state="visible", timeout=4000)
            pt = popup.inner_text()
            check("UI：{{ 弹出候选含 coalesce/contains/format_date",
                  "coalesce" in pt and "contains" in pt and "format_date" in pt, pt[:80].replace("\n", " "))
            # 继续输入 co 过滤 → 仍可搜到 contains/coalesce（候选以 () 标注函数）
            ta.press_sequentially("co", delay=50)
            page.wait_for_timeout(400)
            if popup.count() == 0:
                page.keyboard.press("Backspace")
                page.keyboard.press("Backspace")
                page.wait_for_timeout(200)
                ta.press_sequentially("co", delay=50)
                page.wait_for_timeout(400)
            pt2 = popup.inner_text()
            check("UI：输入 co 过滤候选仍含 contains()/coalesce()",
                  "contains()" in pt2 and "coalesce()" in pt2, pt2[:80].replace("\n", " "))
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)

            # ---------- 4. UI 试运行：体检拦截则忽略继续 → 结果面板成功且含计算字段 ----------
            page.click("button:has-text('试运行')")
            try:
                page.locator("text=体检结果").wait_for(state="visible", timeout=4000)
                page.click("button:has-text('忽略并继续试运行')")
            except Exception:
                pass
            panel = page.locator('[data-testid="debug-panel"]')
            panel.locator("text=成功").wait_for(state="visible", timeout=20000)
            pt3 = panel.inner_text()
            check("UI：试运行结果面板成功且含 is_shipped/note_filled/order_date_cn 字段",
                  "is_shipped" in pt3 and "note_filled" in pt3 and "order_date_cn" in pt3, pt3[:120].replace("\n", " "))
            check("UI：结果值正确（无备注 / 2026年08月01日）",
                  "无备注" in pt3 and "2026年08月01日" in pt3, pt3[:120].replace("\n", " "))

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()

        # ---------- 5. 清理：删冒烟流程 ----------
        if flow_id:
            st, _ = api(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
            check("清理：冒烟流程已删除", st in (200, 204), str(st))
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
