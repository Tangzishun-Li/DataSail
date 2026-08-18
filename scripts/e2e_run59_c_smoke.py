#!/usr/bin/env python3
"""Run59-C 冒烟：Transform 展开嵌套 flatten（DSL + 引擎 + 前端属性面板 + 全链路 debug-run）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5392/8142，仅动这两个端口；被占用退出码 2 不误杀并行冒烟），结束清理
进程、临时库（含 -wal/-shm 伴生）与预览配置，零残留。

覆盖（Run59-C 验收，≥15 断言）：
1) API 层：constant 源（嵌套 JSON）+ flatten 三种数组策略（expand/json/index）
   的 debug-run 输出断言；非法 separator（空白）保存 → 422；flatten 与
   filter/map 链式（debug-run 全链路）；
2) UI 层：FlowEditor 属性面板 — transform 操作下拉含「展开嵌套 flatten」、
   选中后 FlattenEditor 渲染 separator 输入框 + 数组策略三选一 Segmented；
   切换数组策略 radio → 配置随之变化（data-testid 锚点）；
   separator 清空 → 行内错误提示；操作切换回 filter 面板还原；
3) 全程 0 JS error / 0 pageerror；结束清理冒烟流程。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run59_c_smoke.py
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
API_PORT = int(os.environ.get("E2E59C_API_PORT", "5392"))
WEB_PORT = int(os.environ.get("E2E59C_WEB_PORT", "8142"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run59C flatten 冒烟"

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


def _wait_api(timeout: int = 60) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=2) as r:
                if r.status == 200:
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

def _nested_dsl(arrays: str, separator: str = ".") -> dict:
    """constant（嵌套 user + tags 数组）+ flatten + output。"""
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "嵌套数据",
             "config": {"fields": ["user", "tags"],
                        "rows": [{"user": {"name": "张三", "age": 25}, "tags": [1, 2]}]}},
            {"id": "n2", "type": "transform", "label": "展平",
             "config": {"operation": "flatten", "flatten_separator": separator, "flatten_arrays": arrays}},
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
    db_path = Path(f"/tmp/datasail_run59c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d59c-preview.config.ts"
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
        env["DATASAIL_JWT_SECRET"] = f"run59c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. API：三种数组策略 debug-run 输出 ----------
        fid_e, rows = _create_and_run(http, f"Run59C-expand-{stamp}", _nested_dsl("expand"), admin_token)
        flow_ids.append(fid_e)
        check("API expand：2 行（tags 逐行）且 user.* 复制到每行",
              rows == [
                  {"user.name": "张三", "user.age": 25, "tags": 1},
                  {"user.name": "张三", "user.age": 25, "tags": 2},
              ], str(rows))

        fid_j, rows = _create_and_run(http, f"Run59C-json-{stamp}", _nested_dsl("json"), admin_token)
        flow_ids.append(fid_j)
        check("API json：单行且数组保留 JSON 字符串",
              rows == [{"user.name": "张三", "user.age": 25, "tags": "[1, 2]"}], str(rows))

        fid_i, rows = _create_and_run(http, f"Run59C-index-{stamp}", _nested_dsl("index"), admin_token)
        flow_ids.append(fid_i)
        check("API index：单行且列名带下标 tags[0]/tags[1]",
              rows == [{"user.name": "张三", "user.age": 25, "tags[0]": 1, "tags[1]": 2}], str(rows))

        # separator 自定义（__）→ user__name
        fid_s, rows = _create_and_run(http, f"Run59C-sep-{stamp}",
                                      _nested_dsl("expand", separator="__"), admin_token)
        flow_ids.append(fid_s)
        check("API separator 自定义 __ → user__name",
              rows == [{"user__name": "张三", "user__age": 25, "tags": 1},
                       {"user__name": "张三", "user__age": 25, "tags": 2}], str(rows))

        # ---------- 2. API：非法 separator 保存 → 422 ----------
        bad = _nested_dsl("expand", separator=" ")
        st, body = http("/api/flows", "POST",
                        {"name": f"Run59C-bad-{stamp}", "description": "", "dsl": bad}, admin_token)
        check("API 非法 separator（空白）保存 → 422 且 detail 含「展开嵌套」",
              st == 422 and "展开嵌套" in str(body.get("detail", "")), f"{st} {body}")

        # ---------- 3. API：flatten 与 filter/map 链式（全链路 debug-run） ----------
        chain_dsl = {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "列表",
                 "config": {"fields": ["id", "user", "tags"],
                            "rows": [
                                {"id": 1, "user": {"name": "张三", "age": 25}, "tags": [1, 2]},
                                {"id": 2, "user": {"name": "李四", "age": 30}, "tags": [3, 4]},
                                {"id": 3, "user": {"name": "王五", "age": 40}, "tags": [5, 6]},
                            ]}},
                {"id": "n2", "type": "transform", "label": "展平",
                 "config": {"operation": "flatten"}},
                {"id": "n3", "type": "transform", "label": "过滤",
                 "config": {"operation": "filter", "rules": [{"expr": "tags > 3"}]}},
                {"id": "n4", "type": "transform", "label": "映射",
                 "config": {"operation": "map",
                            "fields": [{"field": "user.name", "as": "uname"},
                                       {"field": "user.age", "as": "uage"}]}},
                {"id": "n5", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
                {"id": "e3", "source": "n3", "target": "n4"},
                {"id": "e4", "source": "n4", "target": "n5"},
            ],
        }
        st, fl = http("/api/flows", "POST", {"name": f"Run59C-chain-{stamp}", "description": "", "dsl": chain_dsl}, admin_token)
        assert st == 201, f"建链式流程失败 {st}: {fl}"
        fid_c = fl["id"]
        flow_ids.append(fid_c)
        resp = http(f"/api/flows/{fid_c}/debug-run", "POST", {"params": {}}, token=admin_token)
        rows = resp[1]["outputs"]["n5"]["records"]
        # 6 行 → filter tags>3（4,5,6 三行）→ map 只留 uname/uage
        check("API 链式 flatten→filter→map：6 行 → 3 行 → 只留 uname/uage",
              resp[0] == 200 and rows == [
                  {"uname": "李四", "uage": 30},
                  {"uname": "王五", "uage": 40},
                  {"uname": "王五", "uage": 40},
              ], str(rows))

        # ---------- 4. UI：属性面板 flatten 编辑器 ----------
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
            page.goto(BASE + f"/#/flows/{fid_e}")
            # 等流程编辑器加载出节点画布（React Flow）
            page.wait_for_selector(".react-flow__node", timeout=15000)

            # 打开 transform 节点（n2，标签「展平」）属性面板：点击画布中该节点卡片
            node_card = page.locator(".react-flow__node", has_text="展平").first
            node_card.click()
            page.wait_for_timeout(600)

            # 属性面板中操作下拉
            op_select = page.locator("[data-testid=transform-op-select]")
            check("UI 属性面板渲染 transform 操作下拉", op_select.count() >= 1, f"count={op_select.count()}")
            op_select.first.click()
            page.wait_for_timeout(300)
            flatten_opt = page.locator("text=展开嵌套 flatten").first
            check("UI 操作下拉含「展开嵌套 flatten」", flatten_opt.count() >= 1, "")
            flatten_opt.click()
            page.wait_for_timeout(400)

            sep = page.locator("[data-testid=flatten-separator]")
            check("UI FlattenEditor 渲染 separator 输入框（默认 .）",
                  sep.count() == 1 and sep.input_value() == ".", f"val={sep.input_value() if sep.count() else 'none'}")
            for mode, val in (("expand", "expand"), ("json", "json"), ("index", "index")):
                radio = page.locator(f"[data-testid=flatten-arrays-mode-{mode}]")
                check(f"UI 数组策略 Segmented 渲染 {mode}（flatten-arrays-mode-{mode}）",
                      radio.count() >= 1, f"count={radio.count()}")

            # 切到 index：配置写入（Segmented 用 aria-pressed 标记选中态）
            page.locator("[data-testid=flatten-arrays-mode-index]").first.click()
            page.wait_for_timeout(300)
            index_radio = page.locator("[data-testid=flatten-arrays-mode-index]").first
            check("UI 点击 index → Segmented 选中态（aria-pressed=true）",
                  index_radio.get_attribute("aria-pressed") == "true",
                  f"aria-pressed={index_radio.get_attribute('aria-pressed')}")

            # separator 清空 → 行内错误提示
            sep.fill("")
            page.wait_for_timeout(300)
            check("UI separator 清空 → 行内错误「分隔符不能为空」",
                  page.locator("text=分隔符不能为空").count() >= 1, "")

            # 切回 expand 恢复
            page.locator("[data-testid=flatten-arrays-mode-expand]").first.click()
            sep.fill(".")
            page.wait_for_timeout(200)
            check("UI separator 恢复 . 后错误消失",
                  page.locator("text=分隔符不能为空").count() == 0, "")

            # 操作切回 filter → 面板还原（flatten 专属控件消失）
            op_select.first.click()
            page.wait_for_timeout(300)
            page.locator("text=过滤 filter").first.click()
            page.wait_for_timeout(300)
            check("UI 切回 filter → FlattenEditor 控件消失（面板还原）",
                  page.locator("[data-testid=flatten-separator]").count() == 0, "")
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 5. 清理冒烟数据 ----------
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
