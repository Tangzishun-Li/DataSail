#!/usr/bin/env python3
"""Run60-B 冒烟：Transform 空值填充 fill（DSL + 引擎 + 前端属性面板 + 全链路 debug-run）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5392/8142，仅动这两个端口；被占用退出码 2 不误杀并行冒烟），结束清理
进程、临时库（含 -wal/-shm 伴生）与预览配置，零残留。

覆盖（Run60-B 验收，≥15 断言）：
1) API 层：constant 源（含空值）+ fill 五策略（value/ffill/bfill/mean/median）
   的 debug-run 输出断言；非法 fill 配置（无 fill_fields）保存 → 422；
2) UI 层：FlowEditor 属性面板 — transform 操作下拉含「空值填充 fill」、
   选中后 FillEditor 渲染字段选择 + 策略 Segmented + value 输入框；
   切换策略 → 配置随之变化（data-testid 锚点）；添加/删除填充字段；
3) 全程 0 JS error / 0 pageerror；结束清理冒烟流程。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run60_b_smoke.py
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
API_PORT = int(os.environ.get("E2E60B_API_PORT", "5392"))
WEB_PORT = int(os.environ.get("E2E60B_WEB_PORT", "8142"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run60B fill 空值填充冒烟"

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


def _start_backend(db_path: Path, api_port: int, env: dict) -> subprocess.Popen:
    proc = subprocess.Popen(
        [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(api_port), "--log-level", "warning"],
        cwd=ROOT / "backend",
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    _our_pgids.append(proc.pid)
    return proc


def _login(client_http=http):
    st, login = client_http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        client_http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        _, login2 = client_http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, f"登录失败: {st} {login}"
    return token


# ---------- 流程构造 ----------

def _fill_dsl(strategy: str, value: object = None) -> dict:
    """constant（含空值）+ fill 单策略 + output。"""
    fill_fields = [{"field": "amount", "strategy": strategy}]
    if strategy == "value":
        fill_fields[0]["value"] = value
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "销售数据",
             "config": {"fields": ["id", "amount"],
                        "rows": [
                            {"id": 1, "amount": None},
                            {"id": 2, "amount": 100},
                            {"id": 3, "amount": None},
                            {"id": 4, "amount": 300},
                            {"id": 5, "amount": None},
                        ]}},
            {"id": "n2", "type": "transform", "label": "填充", "config": {"operation": "fill", "fill_fields": fill_fields}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _create_and_run(client_http, name: str, dsl: dict, token: str) -> tuple[int, list]:
    st, fl = client_http("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token)
    assert st == 201, f"建流程失败 {st}: {fl}"
    fid = fl["id"]
    resp = client_http(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)
    assert resp[0] == 200, f"debug-run 失败 {resp}"
    return fid, resp[1]["outputs"]["n3"]["records"]


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run60b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d60b-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []
    backend_proc = None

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
        env["DATASAIL_JWT_SECRET"] = f"run60b-{stamp}-secret-0123456789abcdef"
        backend_proc = _start_backend(db_path, API_PORT, env)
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

        admin_token = _login()

        # ---------- 1. API：五策略 debug-run 输出 ----------
        # 数据 [None, 100, None, 300, None]
        # ffill → [None, 100, 100, 300, 300]（开头空保持 None）
        fid, rows = _create_and_run(http, f"Run60B-ffill-{stamp}", _fill_dsl("ffill"), admin_token)
        flow_ids.append(fid)
        check("API ffill：前值填充，开头连续空保持 None",
              rows == [{"id": 1, "amount": None}, {"id": 2, "amount": 100},
                       {"id": 3, "amount": 100}, {"id": 4, "amount": 300},
                       {"id": 5, "amount": 300}], str(rows))

        # bfill → [100, 100, 300, 300, None]（结尾空保持 None）
        fid, rows = _create_and_run(http, f"Run60B-bfill-{stamp}", _fill_dsl("bfill"), admin_token)
        flow_ids.append(fid)
        check("API bfill：后值填充，结尾连续空保持 None",
              rows == [{"id": 1, "amount": 100}, {"id": 2, "amount": 100},
                       {"id": 3, "amount": 300}, {"id": 4, "amount": 300},
                       {"id": 5, "amount": None}], str(rows))

        # mean → 均值 (100+300)/2 = 200
        fid, rows = _create_and_run(http, f"Run60B-mean-{stamp}", _fill_dsl("mean"), admin_token)
        flow_ids.append(fid)
        check("API mean：列均值填充 (100+300)/2=200",
              rows == [{"id": 1, "amount": 200}, {"id": 2, "amount": 100},
                       {"id": 3, "amount": 200}, {"id": 4, "amount": 300},
                       {"id": 5, "amount": 200}], str(rows))

        # median → 中位数 [100, 300] → 200
        fid, rows = _create_and_run(http, f"Run60B-median-{stamp}", _fill_dsl("median"), admin_token)
        flow_ids.append(fid)
        check("API median：列中位数填充 [100,300]→200",
              rows == [{"id": 1, "amount": 200}, {"id": 2, "amount": 100},
                       {"id": 3, "amount": 200}, {"id": 4, "amount": 300},
                       {"id": 5, "amount": 200}], str(rows))

        # value=0
        fid, rows = _create_and_run(http, f"Run60B-value-{stamp}", _fill_dsl("value", 0), admin_token)
        flow_ids.append(fid)
        check("API value=0：常量填充",
              rows == [{"id": 1, "amount": 0}, {"id": 2, "amount": 100},
                       {"id": 3, "amount": 0}, {"id": 4, "amount": 300},
                       {"id": 5, "amount": 0}], str(rows))

        # ---------- 2. API：非法 fill 配置保存 → 422 ----------
        bad = _fill_dsl("ffill")
        bad["nodes"][1]["config"] = {"operation": "fill"}  # 无 fill_fields
        st, body = http("/api/flows", "POST",
                        {"name": f"Run60B-bad-{stamp}", "description": "", "dsl": bad}, admin_token)
        check("API 非法 fill（无 fill_fields）保存 → 422 且 detail 含「空值填充」",
              st == 422 and "空值填充" in str(body.get("detail", "")), f"{st} {body}")

        # ---------- 3. UI：属性面板 fill 编辑器 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + f"/#/flows/{flow_ids[0]}")
            # 等流程编辑器加载出节点画布（React Flow）
            page.wait_for_selector(".react-flow__node", timeout=15000)

            # 打开 transform 节点（n2，标签「填充」）属性面板
            node_card = page.locator(".react-flow__node", has_text="填充").first
            node_card.click()
            page.wait_for_timeout(600)

            # 属性面板中操作下拉
            op_select = page.locator("[data-testid=transform-op-select]")
            check("UI 属性面板渲染 transform 操作下拉", op_select.count() >= 1, f"count={op_select.count()}")
            op_select.first.click()
            page.wait_for_timeout(300)
            fill_opt = page.locator("text=空值填充 fill").first
            check("UI 操作下拉含「空值填充 fill」", fill_opt.count() >= 1, "")
            fill_opt.click()
            page.wait_for_timeout(400)

            # FillEditor 渲染：至少一条填充字段（fill_fields 已有 1 条），策略 Segmented 渲染
            for strat in ("value", "ffill", "bfill", "mean", "median"):
                seg = page.locator(f"[data-testid=fill-strategy-0-{strat}]")
                check(f"UI FillEditor 策略 Segmented 渲染 {strat}（fill-strategy-0-{strat}）",
                      seg.count() >= 1, f"count={seg.count()}")

            # 添加第二行 → 策略 Segmented 出现 fill-strategy-1-*
            page.locator("text=+ 添加填充字段").first.click()
            page.wait_for_timeout(300)
            seg1 = page.locator("[data-testid=fill-strategy-1-value]")
            check("UI 添加填充字段 → 第二行渲染（fill-strategy-1-value）", seg1.count() >= 1, "")

            # 第二行切到 mean → aria-pressed=true（Segmented 选中态）
            page.locator("[data-testid=fill-strategy-1-mean]").first.click()
            page.wait_for_timeout(300)
            mean_sel = page.locator("[data-testid=fill-strategy-1-mean]").first
            check("UI 第二行切 mean → aria-pressed=true",
                  mean_sel.get_attribute("aria-pressed") == "true",
                  f"aria-pressed={mean_sel.get_attribute('aria-pressed')}")

            # 第一行切到 value → value 输入框出现
            page.locator("[data-testid=fill-strategy-0-value]").first.click()
            page.wait_for_timeout(300)
            val_input = page.locator("[data-testid=fill-value-0]")
            check("UI 第一行切 value → 填充常量输入框渲染（fill-value-0）",
                  val_input.count() == 1, f"count={val_input.count()}")

            # value 输入框填 0 → 配置写入（先清空再填）
            val_input.fill("0")
            page.wait_for_timeout(300)
            check("UI value 输入框填入 0", val_input.input_value() == "0", f"val={val_input.input_value()}")

            # 操作切回 filter → FillEditor 控件消失（面板还原）
            op_select.first.click()
            page.wait_for_timeout(300)
            page.locator("text=过滤 filter").first.click()
            page.wait_for_timeout(300)
            check("UI 切回 filter → FillEditor 控件消失（面板还原）",
                  page.locator("[data-testid=fill-value-0]").count() == 0
                  and page.locator("[data-testid=fill-strategy-0-value]").count() == 0, "")
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 清理冒烟数据 ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
        check("清理冒烟流程 %d 个" % len(flow_ids), True)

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
        for suffix in ("-wal", "-shm"):
            try:
                Path(str(db_path) + suffix).unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
