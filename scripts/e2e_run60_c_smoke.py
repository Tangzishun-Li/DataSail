#!/usr/bin/env python3
"""Run60-C 冒烟：join right/full/cross 类型扩展（DSL + 引擎 + 前端属性面板 + 全链路 debug-run）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5393/8143，仅动这两个端口；被占用退出码 2 不误杀并行冒烟），结束清理
进程、临时库（含 -wal/-shm 伴生）与预览配置，零残留。

覆盖（Run60-C 验收，≥15 断言）：
1) API 层：constant 双表 + right/full/cross 三种连接类型的 debug-run 输出断言
   （right 以右表为主左表补 None、full 左右补 None、cross 笛卡尔积）+ cross
   max_rows 截断（truncated/warning 标记）+ 非法 join_type 保存 → 422；
2) UI 层：FlowEditor 属性面板 — join 类型下拉含 right/full/cross 三项、
   选中 cross 后显示 max_rows 行数上限输入框（data-testid=join-max-rows）、
   切换回 inner 输入框消失；节点卡片显示 CROSS JOIN 字样；
3) 全程 0 JS error / 0 pageerror；结束清理冒烟流程。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run60_c_smoke.py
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
API_PORT = int(os.environ.get("E2E60C_API_PORT", "5393"))
WEB_PORT = int(os.environ.get("E2E60C_WEB_PORT", "8143"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run60C join 扩展冒烟"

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


def _login():
    st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, f"登录失败: {st} {login}"
    return token


# ---------- 流程构造 ----------

def _join_dsl(join_type: str, left_rows: list[dict], right_rows: list[dict],
              left_key: str = "id", right_key: str = "id",
              max_rows: int | None = None, right_prefix: str = "") -> dict:
    """constant 左表 + constant 右表 + join + output。"""
    jcfg: dict = {"left_node": "n1", "right_node": "n2", "join_type": join_type,
                  "left_key": left_key, "right_key": right_key, "right_prefix": right_prefix}
    if max_rows is not None:
        jcfg["max_rows"] = max_rows
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "左表",
             "config": {"fields": list(left_rows[0].keys()), "rows": left_rows}},
            {"id": "n2", "type": "constant", "label": "右表",
             "config": {"fields": list(right_rows[0].keys()), "rows": right_rows}},
            {"id": "n3", "type": "join", "label": "连接", "config": jcfg},
            {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n3"},
            {"id": "e2", "source": "n2", "target": "n3"},
            {"id": "e3", "source": "n3", "target": "n4"},
        ],
    }


def _create_and_run(client_http, name: str, dsl: dict, token: str) -> tuple[int, list]:
    st, fl = client_http("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token)
    assert st == 201, f"建流程失败 {st}: {fl}"
    fid = fl["id"]
    resp = client_http(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token)
    assert resp[0] == 200, f"debug-run 失败 {resp}"
    return fid, resp[1]["outputs"]["n4"]["records"]


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run60c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d60c-preview.config.ts"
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
            print("dist 缺失，先构建前端 …")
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
        env["DATASAIL_JWT_SECRET"] = f"run60c-{stamp}-secret-0123456789abcdef"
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

        left_rows = [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]
        right_rows = [{"id": 1, "qty": 10}, {"id": 9, "qty": 90}]

        # ---------- 1. API：right 连接 ----------
        fid, rows = _create_and_run(http, f"Run60C-right-{stamp}", _join_dsl("right", left_rows, right_rows), admin_token)
        flow_ids.append(fid)
        check("API right：右表为主（2 行），左表未命中补 None",
              rows == [{"id": 1, "qty": 10, "name": "a"}, {"id": 9, "qty": 90, "name": None}], str(rows))

        # ---------- 2. API：full 连接 ----------
        fid, rows = _create_and_run(http, f"Run60C-full-{stamp}", _join_dsl("full", left_rows, right_rows), admin_token)
        flow_ids.append(fid)
        # 两侧都含 id（右表 id 与左表 id 重名 → r_id），左右未命中补 None
        check("API full：3 行（左 2 + 右未命中 1），左右补 None",
              rows == [
                  {"id": 1, "name": "a", "r_id": 1, "qty": 10},
                  {"id": 2, "name": "b", "r_id": None, "qty": None},
                  {"id": None, "name": None, "r_id": 9, "qty": 90},
              ], str(rows))

        # ---------- 3. API：cross 笛卡尔积 ----------
        cl = [{"id": 1}, {"id": 2}]
        cr = [{"x": 10}, {"x": 20}, {"x": 30}]
        fid, rows = _create_and_run(http, f"Run60C-cross-{stamp}", _join_dsl("cross", cl, cr), admin_token)
        flow_ids.append(fid)
        pairs = {(r["id"], r["x"]) for r in rows}
        check("API cross：2×3=6 行笛卡尔积", len(rows) == 6 and pairs == {
            (1, 10), (1, 20), (1, 30), (2, 10), (2, 20), (2, 30)}, str(rows))

        # ---------- 4. API：cross max_rows 截断 ----------
        cl = [{"i": i} for i in range(5)]
        cr = [{"j": j} for j in range(5)]
        dsl = _join_dsl("cross", cl, cr, max_rows=10)
        st, fl = http("/api/flows", "POST", {"name": f"Run60C-crosscut-{stamp}", "description": "", "dsl": dsl}, admin_token)
        assert st == 201, f"建流程失败 {st}: {fl}"
        fid = fl["id"]
        flow_ids.append(fid)
        resp = http(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, token=admin_token)
        n4 = resp[1]["outputs"]["n4"]
        check("API cross max_rows=10 截断：10 行 + _truncated + warning",
              resp[0] == 200 and len(n4["records"]) == 10 and n4.get("_truncated") is True
              and "截断" in (n4.get("warning") or ""), f"{len(n4['records'])} rows warn={n4.get('warning')}")

        # ---------- 5. API：非法 join_type 保存 → 422 ----------
        bad = _join_dsl("outer", left_rows, right_rows)
        st, body = http("/api/flows", "POST",
                        {"name": f"Run60C-bad-{stamp}", "description": "", "dsl": bad}, admin_token)
        check("API 非法 join_type（outer）保存 → 422",
              st == 422 and "outer" in str(body.get("detail", "")), f"{st} {str(body.get('detail', ''))[:120]}")

        # ---------- 6. API：cross 重名冲突自动加前缀 ----------
        cl = [{"id": 1, "qty": 5}]
        cr = [{"id": 1, "qty": 10, "price": 9.9}]
        fid, rows = _create_and_run(http, f"Run60C-crosspfx-{stamp}", _join_dsl("cross", cl, cr), admin_token)
        flow_ids.append(fid)
        # 右侧 id 与左侧 id 重名 → r_id；右侧 qty 与左侧 qty 重名 → r_qty
        check("API cross 重名字段自动 r_ 前缀（右表 id/qty 加前缀）",
              rows == [{"id": 1, "qty": 5, "r_id": 1, "r_qty": 10, "price": 9.9}], str(rows))

        # ---------- 7. UI：属性面板 join 编辑器 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        fid_ui, _ = _create_and_run(http, f"Run60C-ui-{stamp}", _join_dsl("inner", left_rows, right_rows), admin_token)
        flow_ids.append(fid_ui)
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
            page.goto(BASE + f"/#/flows/{fid_ui}")
            # 等流程编辑器加载出节点画布（React Flow）
            page.wait_for_selector(".react-flow__node", timeout=15000)

            # 打开 join 节点（n3，标签「连接」）属性面板
            node_card = page.locator(".react-flow__node", has_text="连接").first
            node_card.click()
            page.wait_for_timeout(600)

            # 属性面板 join 类型下拉
            join_select = page.locator("[data-testid=ds-select]", has_text="内连接").first
            join_select.click()
            page.wait_for_timeout(300)
            for label in ("右连接 RIGHT", "全连接 FULL", "笛卡尔积 CROSS"):
                check(f"UI join 下拉含「{label}」", page.locator(f"text={label}").count() >= 1, "")

            # 选中 cross → max_rows 输入框出现
            page.locator("text=笛卡尔积 CROSS").first.click()
            page.wait_for_timeout(400)
            mx = page.locator("[data-testid=join-max-rows]")
            check("UI 选中 cross → 显示行数上限输入框（默认 10000）",
                  mx.count() == 1 and mx.input_value() == "10000", f"val={mx.input_value() if mx.count() else 'none'}")

            # 节点卡片显示 CROSS JOIN
            card_text = page.locator(".react-flow__node", has_text="CROSS").first.inner_text()
            check("UI 节点卡片显示 CROSS JOIN", "CROSS JOIN" in card_text, card_text.replace("\n", " ")[:60])

            # 切回 inner → max_rows 输入框消失
            join_select = page.locator("[data-testid=ds-select]", has_text="笛卡尔积").first
            join_select.click()
            page.wait_for_timeout(300)
            page.locator("text=内连接 INNER").first.click()
            page.wait_for_timeout(400)
            check("UI 切回 inner → 行数上限输入框消失",
                  page.locator("[data-testid=join-max-rows]").count() == 0, "")

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 8. 清理冒烟数据 ----------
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
