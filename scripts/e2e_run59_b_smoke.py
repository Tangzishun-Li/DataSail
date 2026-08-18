#!/usr/bin/env python3
"""Run59-B E2E 冒烟：regex_extract + regex_replace 正则表达式函数（引擎 + 前端提示）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5390/8140，可用环境变量 E2E59B_API_PORT / E2E59B_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程）。结束后清理进程、预览配置、临时库
（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run59_b_smoke.py

覆盖（断言 20+）：
1) API：常量 → transform compute（regex_extract 默认 group/group=0/group=1、
   regex_replace 普通/反向引用/与 to_int、coalesce、substr 混合）→ debug-run
   逐字段断言结果正确（含 None 输入、无匹配场景）；
2) UI：画布打开流程 → 选中 transform 节点 → 函数芯片条含 regex_extract/
   regex_replace；表达式输入 `{{` 弹候选下拉（.expr-popup）含两者，输入
   regex 过滤仍可搜到；
3) UI：试运行结果面板成功且含计算字段与正确值；
4) 全程 0 JS error；结束零残留（无监听、临时库含 wal/shm、preview 配置）。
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
API_PORT = int(os.environ.get("E2E59B_API_PORT", "5390"))
WEB_PORT = int(os.environ.get("E2E59B_WEB_PORT", "8140"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run59B正则表达式函数冒烟"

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


def wait_for(page, sel: str, timeout: float = 15.0) -> bool:
    """轮询等待选择器命中（React 状态更新后 DOM 重渲染）。timeout 单位：秒。"""
    deadline = time.time() + timeout
    last = 0
    while time.time() < deadline:
        try:
            c = page.locator(sel).count()
            if c > 0:
                return True
            last = c
        except Exception:
            pass
        time.sleep(0.2)
    print(f"  [dbg] wait {sel} TIMEOUT (last={last})", flush=True)
    return False


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run59b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d59b-preview.config.ts"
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
        env["DATASAIL_JWT_SECRET"] = f"run59b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 2. API：常量 → transform compute（regex 提取/替换）→ 输出 ----------
        rows = [
            {"id": 1, "code": "订单号: A-2026-0001", "phone": "138-1234-5678", "ts": "2026-08-12 10:30:00", "note": None},
            {"id": 2, "code": "订单号: B-2026-0002", "phone": "139-5678-9012", "ts": "2026-08-13 11:45:00", "note": "加急"},
        ]
        dsl = {
            "nodes": [
                {"id": "c1", "type": "constant", "label": "常量", "config": {"rows": rows}},
                {
                    "id": "t1", "type": "transform", "label": "计算", "config": {
                        "operation": "compute",
                        "expressions": [
                            # regex_extract：默认 group=1 / group=0 整个匹配 / group=2 第二组
                            {"as": "order_year", "expr": "regex_extract(code, '(\\\\d{4})', group=0)"},
                            {"as": "area_code", "expr": "regex_extract(phone, '(\\\\d{3})-(\\\\d{4})-(\\\\d{4})', group=1)"},
                            {"as": "mid4", "expr": "regex_extract(phone, '(\\\\d{3})-(\\\\d{4})-(\\\\d{4})', group=2)"},
                            # 无匹配 → None；None 输入 → None；混合 coalesce 兜底
                            {"as": "has_ts", "expr": "regex_extract(ts, '[A-Z]+')"},
                            {"as": "note_num", "expr": "coalesce(regex_extract(note, '(\\\\d+)'), '无编号')"},
                            # regex_replace：普通替换 / 反向引用 \\1 脱敏 / 混合 substr+to_int
                            {"as": "code_dashed", "expr": "regex_replace(code, '[- ]', '_')"},
                            {"as": "phone_masked", "expr": "regex_replace(phone, '(\\\\d{3})-(\\\\d{4})-(\\\\d{4})', '\\\\1****\\\\3')"},
                            {"as": "ts_slash", "expr": "regex_replace(ts, '-', '/')"},
                            {"as": "clean_id", "expr": "to_int(regex_extract(code, '(\\\\d{4})'))"},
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
        flow_name = f"Run59B正则冒烟{stamp}"
        st, flow = api("/api/flows", "POST", {"name": flow_name, "description": "run59b", "dsl": dsl}, admin_token)
        assert st == 201, (st, flow)
        flow_id = flow["id"]

        st, run = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, admin_token)
        check("API：debug-run 200 且无执行错误", st == 200 and not run.get("error"), str(run.get("error"))[:120])
        recs = run.get("node_outputs", {}).get("t1", {}).get("records", [])
        check("API：transform 输出 2 行", len(recs) == 2, f"rows={len(recs)}")
        if len(recs) == 2:
            r1, r2 = recs[0], recs[1]
            check("regex_extract group=0：整匹配 '2026'", r1.get("order_year") == "2026" and r2.get("order_year") == "2026",
                  f"{r1.get('order_year')}/{r2.get('order_year')}")
            check("regex_extract group=1：区号 138/139", r1.get("area_code") == "138" and r2.get("area_code") == "139",
                  f"{r1.get('area_code')}/{r2.get('area_code')}")
            check("regex_extract group=2：中段 1234/5678", r1.get("mid4") == "1234" and r2.get("mid4") == "5678",
                  f"{r1.get('mid4')}/{r2.get('mid4')}")
            check("regex_extract 无匹配 → None（has_ts）", r1.get("has_ts") is None and r2.get("has_ts") is None,
                  f"{r1.get('has_ts')}/{r2.get('has_ts')}")
            check("regex_extract None 输入 + coalesce → '无编号'", r1.get("note_num") == "无编号" and r2.get("note_num") == "无编号",
                  f"{r1.get('note_num')}/{r2.get('note_num')}")
            check("regex_replace 普通替换（-与空格 → _）", r1.get("code_dashed") == "订单号:_A_2026_0001",
                  f"{r1.get('code_dashed')}")
            check("regex_replace 反向引用脱敏 \\1****\\3", r1.get("phone_masked") == "138****5678" and r2.get("phone_masked") == "139****9012",
                  f"{r1.get('phone_masked')}/{r2.get('phone_masked')}")
            check("regex_replace 未命中前缀保持（ts - → /）", r1.get("ts_slash") == "2026/08/12 10:30:00",
                  f"{r1.get('ts_slash')}")
            check("混合：to_int(regex_extract(...)) == 2026/2026", r1.get("clean_id") == 2026 and r2.get("clean_id") == 2026,
                  f"{r1.get('clean_id')}/{r2.get('clean_id')}")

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
            # 选中 transform 节点（限定画布内：节点库 palette 也有同名 data-node-type）
            page.locator('.react-flow__node [data-node-type="transform"]').first.click(force=True)
            ta = page.locator('textarea[data-expr-area="计算表达式"]')
            ta.wait_for(state="visible", timeout=8000)
            check("UI：选中 transform 节点露出「计算表达式」输入区", True)

            # 函数芯片条：regex 新函数名可见
            chip_names = [t.strip() for t in page.locator("button.expr-chip-fn").all_inner_texts()]
            check("UI：函数芯片含 regex_extract", "regex_extract" in chip_names, f"chips={len(chip_names)}")
            check("UI：函数芯片含 regex_replace", "regex_replace" in chip_names, f"chips={len(chip_names)}")

            # 表达式输入框输入 {{ → 候选下拉含 regex 函数（press_sequentially 自带聚焦）
            ta.press_sequentially("{", delay=50)
            page.wait_for_timeout(200)
            ta.press_sequentially("{", delay=50)
            popup = page.locator(".expr-popup")
            try:
                popup.wait_for(state="visible", timeout=4000)
            except Exception:
                ta.press_sequentially("{", delay=50)
                popup.wait_for(state="visible", timeout=4000)
            pt = popup.inner_text()
            check("UI：{{ 弹出候选含 regex_extract()/regex_replace()",
                  "regex_extract()" in pt and "regex_replace()" in pt, pt[:80].replace("\n", " "))
            # 继续输入 regex 过滤 → 仍可搜到两者
            ta.press_sequentially("regex", delay=50)
            page.wait_for_timeout(400)
            pt2 = popup.inner_text()
            check("UI：输入 regex 过滤候选仍含 regex_extract()/regex_replace()",
                  "regex_extract()" in pt2 and "regex_replace()" in pt2, pt2[:80].replace("\n", " "))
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
            # 结果面板预览仅显示前 8 列：order_year(6)/area_code(7)/mid4(8) 在可见范围内
            check("UI：试运行结果面板成功且含 order_year/area_code/mid4 字段",
                  "order_year" in pt3 and "area_code" in pt3 and "mid4" in pt3, pt3[:160].replace("\n", " "))
            check("UI：结果值正确（order_year=2026 / area_code=138/139）",
                  "2026" in pt3 and "138" in pt3, pt3[:160].replace("\n", " "))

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
        for f in (db_path,):
            for suffix in ("", "-wal", "-shm"):
                try:
                    f.with_name(f.name + suffix).unlink()
                except FileNotFoundError:
                    pass

    # ---------- 6. 结束零残留复核 ----------
    time.sleep(0.5)
    residue = [port for port in PORTS if subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True).stdout.strip()]
    db_left = any(db_path.with_name(db_path.name + s).exists() for s in ("", "-wal", "-shm"))
    cfg_left = preview_cfg.exists()
    check("结束零残留（无监听 / 临时库含 wal/shm / preview 配置）", not residue and not db_left and not cfg_left)

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    for name in failed:
        print(f"  FAILED: {name}")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
