#!/usr/bin/env python3
"""Run53-E 冒烟：节点库常用优先——组内使用次数降序 + 分组「常用」徽标 + 复制粘贴不计数。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5385/8135，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run53-E 验收）：
1) 初始：输入/处理/输出三组保持 NODE_META 声明原序，无分组「常用」徽标，
   localStorage 无 ds-node-usage-v1；
2) 计数：点击 数据查询(SQL)×2 + 输出×1 → 画布 4 节点（含空白模板开始节点），
   localStorage ds-node-usage-v1 = {sql_source:2, output:1} → 组内实时重排
   （输入组 sql_source 第一 / 输出组 output 第一 / 处理组无记录顺序不变），
   输入/输出组标题出现「常用」徽标、处理组无；
3) 复制粘贴不计数：Ctrl+C / Ctrl+V 复制画布节点 → 节点数 +1 但计数不变；
4) 持久化：刷新页面排序保持（localStorage）；清空统计 → 回默认序 + key 移除 + 徽标消失；
5) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm，并复核
   5385/8135 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run53_e_smoke.py
"""
from __future__ import annotations

import json
import os
import re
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
API_PORT = int(os.environ.get("E2E53E_API_PORT", "5385"))
WEB_PORT = int(os.environ.get("E2E53E_WEB_PORT", "8135"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run53E 节点库常用优先冒烟"

passed: list[str] = []
failed: list[str] = []

# 声明原序（NODE_META 定义顺序，前端排序的稳定基线）
INPUT_ORDER = ["start", "sql_source", "http_source", "csv_source", "excel_source", "constant"]
PROCESS_ORDER = ["join", "union", "transform", "script", "branch", "validate", "window", "subflow", "notify", "note"]
OUTPUT_ORDER = ["chart", "output"]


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


def _group_types(page, cat: str) -> list[str]:
    """节点库某分组内当前 [data-node-type] 顺序（渲染序）。"""
    return page.evaluate(
        f"Array.from(document.querySelectorAll('[data-testid=palette-group-{cat}] [data-node-type]')).map(e => e.getAttribute('data-node-type'))"
    )


def _palette_item(page, ntype: str):
    return page.locator(f"[data-testid=node-palette] [data-node-type={ntype}]")


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run53e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d53e-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []
    flow_name = f"Run53E冒烟-{stamp}"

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
        env["DATASAIL_JWT_SECRET"] = f"run53e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 登录 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"
        check("admin 登录成功", bool(admin_token))

        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})  # 全新上下文 → localStorage 干净
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            # ---------- 2. 新建空白流程（带开始节点）进入编辑器 ----------
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("button:has-text('新建流程')", timeout=15000)
            page.locator("button:has-text('新建流程')").first.click()
            page.wait_for_selector("#create-flow-name", timeout=8000)
            page.locator("#create-flow-name").fill(flow_name)
            page.locator("button:has-text('创建并打开')").click()
            page.wait_for_url("**/#/flows/*", timeout=10000)
            m = re.search(r"#/flows/(\d+)", page.url)
            assert m, f"未跳转到流程编辑器: {page.url}"
            flow_ids.append(int(m.group(1)))
            page.wait_for_selector("[data-testid=node-palette]", timeout=15000)
            page.wait_for_selector(".react-flow__node", timeout=15000)
            check(
                "新建空白流程 → 编辑器：节点库可见 + 画布含开始节点",
                page.locator(".react-flow__node").count() >= 1,
                f"flow_id={m.group(1)}",
            )

            # ---------- 3. 初始状态：三组声明原序 + 无计数 + 无「常用」徽标 ----------
            raw0 = page.evaluate("localStorage.getItem('ds-node-usage-v1')")
            check("初始 localStorage 无 ds-node-usage-v1", raw0 is None or raw0 == "null" or raw0 == "", f"raw={raw0}")
            check("初始输入组声明原序", _group_types(page, "input") == INPUT_ORDER, str(_group_types(page, "input")))
            check("初始处理组声明原序", _group_types(page, "process") == PROCESS_ORDER, str(_group_types(page, "process")))
            check("初始输出组声明原序", _group_types(page, "output") == OUTPUT_ORDER, str(_group_types(page, "output")))
            badge0 = page.locator("[data-testid^=palette-group-common-]").count()
            check("初始无分组「常用」徽标", badge0 == 0, f"badges={badge0}")

            # ---------- 4. 点击添加：SQL×2 + 输出×1 → 计数 + 组内实时重排 + 徽标 ----------
            _palette_item(page, "sql_source").click()
            page.wait_for_timeout(250)  # 等组内上浮动画/重排稳定后再点第二次
            _palette_item(page, "sql_source").click()
            page.wait_for_timeout(250)
            _palette_item(page, "output").click()
            page.wait_for_timeout(300)
            check(
                "点击 SQL×2 + 输出×1 → 画布 4 节点（含开始）",
                page.locator(".react-flow__node").count() == 4,
                f"count={page.locator('.react-flow__node').count()}",
            )
            raw1 = page.evaluate("localStorage.getItem('ds-node-usage-v1')")
            usage1 = json.loads(raw1) if raw1 else {}
            check(
                "localStorage ds-node-usage-v1 结构正确（sql_source=2, output=1）",
                usage1.get("sql_source") == 2 and usage1.get("output") == 1 and len(usage1) == 2,
                str(usage1),
            )
            in1 = _group_types(page, "input")
            out1 = _group_types(page, "output")
            check(
                "输入组实时重排：sql_source 置顶，其余保持原序",
                len(in1) == len(INPUT_ORDER)
                and in1[:1] == ["sql_source"]
                and in1[1:] == [t for t in INPUT_ORDER if t != "sql_source"],
                str(in1),
            )
            check(
                "输出组实时重排：output 置顶",
                len(out1) == len(OUTPUT_ORDER)
                and out1[:1] == ["output"]
                and out1[1:] == [t for t in OUTPUT_ORDER if t != "output"],
                str(out1),
            )
            check("处理组无记录顺序不变", _group_types(page, "process") == PROCESS_ORDER, str(_group_types(page, "process")))
            badge_ok = (
                page.locator("[data-testid=palette-group-common-input]").count() == 1
                and page.locator("[data-testid=palette-group-common-output]").count() == 1
                and page.locator("[data-testid=palette-group-common-process]").count() == 0
            )
            check("「常用」徽标：输入/输出组有、处理组无", badge_ok)

            # ---------- 5. 复制粘贴不计数：选中画布节点 Ctrl+C / Ctrl+V ----------
            page.locator(".react-flow__node [data-node-type=sql_source]").first.click()
            page.wait_for_timeout(200)
            page.keyboard.press("Control+c")
            page.wait_for_timeout(200)
            page.keyboard.press("Control+v")
            page.wait_for_timeout(300)
            check(
                "复制粘贴 → 画布节点 +1（5 个）",
                page.locator(".react-flow__node").count() == 5,
                f"count={page.locator('.react-flow__node').count()}",
            )
            raw2 = page.evaluate("localStorage.getItem('ds-node-usage-v1')")
            usage2 = json.loads(raw2) if raw2 else {}
            check(
                "复制粘贴不计数：ds-node-usage-v1 仍 sql_source=2, output=1",
                usage2.get("sql_source") == 2 and usage2.get("output") == 1 and len(usage2) == 2,
                str(usage2),
            )

            # ---------- 6. 刷新页面：排序保持（localStorage 持久化） ----------
            page.reload()
            page.wait_for_selector("[data-testid=node-palette]", timeout=15000)
            page.wait_for_timeout(300)
            in2 = _group_types(page, "input")
            out2 = _group_types(page, "output")
            check(
                "刷新后输入组排序保持：sql_source 仍置顶",
                len(in2) == len(INPUT_ORDER)
                and in2[:1] == ["sql_source"]
                and in2[1:] == [t for t in INPUT_ORDER if t != "sql_source"],
                str(in2),
            )
            check(
                "刷新后输出组排序保持：output 仍置顶",
                len(out2) == len(OUTPUT_ORDER)
                and out2[:1] == ["output"]
                and out2[1:] == [t for t in OUTPUT_ORDER if t != "output"],
                str(out2),
            )
            check("刷新后处理组顺序不变", _group_types(page, "process") == PROCESS_ORDER, str(_group_types(page, "process")))
            raw3 = page.evaluate("localStorage.getItem('ds-node-usage-v1')")
            usage3 = json.loads(raw3) if raw3 else {}
            check(
                "刷新后计数持久化（sql_source=2, output=1）",
                usage3.get("sql_source") == 2 and usage3.get("output") == 1,
                str(usage3),
            )

            # ---------- 7. 清空统计：回默认序 + key 移除 + 徽标消失 ----------
            page.locator("[data-testid=clear-usage]").click()
            page.wait_for_timeout(300)
            in3 = _group_types(page, "input")
            out3 = _group_types(page, "output")
            check(
                "清空统计 → 输入组回声明原序",
                in3 == INPUT_ORDER,
                str(in3),
            )
            check(
                "清空统计 → 输出组回声明原序",
                out3 == OUTPUT_ORDER,
                str(out3),
            )
            check("清空统计 → 处理组仍原序", _group_types(page, "process") == PROCESS_ORDER)
            raw4 = page.evaluate("localStorage.getItem('ds-node-usage-v1')")
            check("清空统计 → ds-node-usage-v1 已移除", raw4 is None or raw4 == "null", f"raw={raw4}")
            badge4 = page.locator("[data-testid^=palette-group-common-]").count()
            check("清空统计 → 「常用」徽标全部消失", badge4 == 0, f"badges={badge4}")

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 8. 清理冒烟数据（UI 建的流程永久删除） ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
            http(f"/api/flows/{fid}/permanent", "DELETE", token=admin_token)
        st, fls = http("/api/flows", token=admin_token)
        names = [f["name"] for f in fls]
        check("冒烟流程已清理（无 Run53E 前缀）", all(not n.startswith("Run53E") for n in names), str(names[:3]))

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        time.sleep(1)
        for pth in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
        ports_free = _ports_free()
        leftovers = [p for p in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg) if p.exists()]
        print(f"  清理复核：端口 {'空闲' if ports_free else '仍被占用!'} 临时文件残留 {[p.name for p in leftovers] or '无'}")
        if not ports_free or leftovers:
            print("  残留告警：清理不彻底，请人工检查")


if __name__ == "__main__":
    sys.exit(main())
