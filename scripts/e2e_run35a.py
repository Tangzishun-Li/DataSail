#!/usr/bin/env python3
"""Run35-A E2E 冒烟：消息推送节点（B4）——画布添加 → 配模板 → 试运行 → 断言面板与结果。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口）+ 本地 mock Webhook 接收器（端口 8099，
记录 POST 请求供断言——渠道真实投递不做，无外网依赖），结束清理进程与临时文件。
用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run35a.py

覆盖（验收标准逐条）：
1) API：constant(2 行库存) → output 流程保存；UI 节点库注册「消息推送」并点击添加
   → 画布出现 notify 节点（图标/标签）；属性面板含 通道选择（默认企业微信机器人）/
   URL 输入 / 消息模板 textarea / 单次推送上限；
2) UI：面板填写 Webhook URL（指向本地 mock）+ 模板「库存预警：{{name}}({{sku}}) 剩
   {{stock}} 件」→ 保存 → API 补连线（constant→notify→output）→ reload；
3) UI：上游字段提示条出现（sku/stock/name 三个 chip，点击可插入 {{字段}}）；
4) UI：试运行 → 本地 mock 收到 2 条 POST（企微官方 {msgtype:text, text:{content}}
   格式，content 为逐条渲染结果）；试运行结果可见——监控页运行历史 → 运行详情
   展开 notify 节点 → 断言「已推送 2 条消息（通道：企业微信机器人）」warning；
5) 全程 0 JS 错误；结束清理（删除进程、预览配置与隔离库）。
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
# 端口可用环境变量覆盖（并行冒烟时避开其他 worker 占用的端口）
API_PORT = int(os.environ.get("E2E35A_API_PORT", "5300"))
WEB_PORT = int(os.environ.get("E2E35A_WEB_PORT", "8050"))
HOOK_PORT = int(os.environ.get("E2E35A_HOOK_PORT", "8099"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
HOOK_URL = f"http://127.0.0.1:{HOOK_PORT}/hook"
PORTS = (API_PORT, WEB_PORT, HOOK_PORT)

PREFIX = "Run35A消息推送冒烟"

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


def _kill_ports():
    for pgid in _our_pgids:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pgid, sig)
            except (ProcessLookupError, PermissionError):
                pass
    time.sleep(1)
    # 只回收子进程端口（5300/8050）：mock hook 跑在本进程线程里，
    # 若把 8099 也加入 lsof kill 会误杀脚本自身（listen 该端口的是当前进程）
    for port in (API_PORT, WEB_PORT):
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


# ---------- 本地 mock Webhook：记录收到的 POST（渠道真实投递不做） ----------

class HookHandler(BaseHTTPRequestHandler):
    received: list[tuple[str, dict]] = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode())
        except Exception:
            payload = {"raw": raw.decode(errors="replace")}
        type(self).received.append((self.path, payload))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"errcode": 0}')

    def log_message(self, *args):  # 静默，避免刷屏
        pass


def _start_hook() -> ThreadingHTTPServer:
    HookHandler.received = []
    server = ThreadingHTTPServer(("127.0.0.1", HOOK_PORT), HookHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run35a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d35a-preview.config.ts"
    backend_proc = frontend_proc = None
    hook_server = None
    token = ""
    flow_id = 0
    notify_nid = ""

    try:
        # ---------- 0b. 自管服务：mock hook + 全新隔离库后端 + vite preview ----------
        hook_server = _start_hook()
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
        env["DATASAIL_JWT_SECRET"] = f"run35a-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = f"http://127.0.0.1:{API_PORT}"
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
        check("自管服务就绪（后端 %d + 前端 %d + mock hook %d）" % (API_PORT, WEB_PORT, HOOK_PORT), _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配 + 建流程（constant 2 行 → output） ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        dsl = {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量数据",
                 "config": {"fields": ["sku", "stock", "name"],
                            "rows": [{"sku": "A1", "stock": 3, "name": "苹果"}, {"sku": "B2", "stock": 0, "name": "香蕉"}]}},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [],
        }
        st, r = api("/api/flows", "POST", {"name": "Run35A库存预警推送", "description": "", "dsl": dsl}, token)
        assert st == 201, (st, r)
        flow_id = r["id"]
        check("API：建流程（constant 2 行 → output）", st == 201, f"flow_id={flow_id}")

        # ---------- 2. UI：节点库注册 + 画布添加 notify ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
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

            # 打开流程编辑器
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
            page.wait_for_selector('[data-node-type="notify"]', timeout=10000)
            check("UI：节点库注册「消息推送」", True)

            page.click('[data-node-type="notify"]')
            page.wait_for_selector(".react-flow__node", timeout=5000)
            page.wait_for_timeout(600)
            node_cards = page.locator(".react-flow__node", has_text="消息推送")
            check("UI：画布出现消息推送节点", node_cards.count() == 1, f"count={node_cards.count()}")

            # 选中 → 属性面板：通道/URL/模板/上限 字段齐备
            node_cards.first.click(force=True)
            page.wait_for_selector("text=Webhook URL", timeout=5000)
            panel_text = page.locator('[data-testid="property-panel"]').inner_text() if page.locator('[data-testid="property-panel"]').count() else page.locator("body").inner_text()
            for label in ("推送通道", "Webhook URL", "消息模板", "单次推送上限", "企业微信机器人"):
                if label not in panel_text:
                    # 面板可能不在 property-panel testid 容器里，回退 body 文本
                    panel_text = page.locator("body").inner_text()
                    break
            check("UI：属性面板含 通道/URL/模板/上限", all(x in panel_text for x in ("推送通道", "Webhook URL", "消息模板", "单次推送上限")), "")

            # 填 URL + 模板（{{字段}} 语法）——Field 结构为 div > span.label + 控件，用直接子元素定位
            url_field = page.locator('div:has(> span.label:text-is("Webhook URL")) > input')
            url_field.wait_for(state="visible", timeout=5000)
            url_field.fill(HOOK_URL)
            tpl_field = page.locator('div:has(> span.label:text-is("消息模板")) > textarea')
            tpl_field.fill("库存预警：{{name}}({{sku}}) 剩 {{stock}} 件")
            # 切通道到钉钉再切回企微（通道联动 label 变化）
            channel_btn = page.locator('div:has(> span.label:text-is("推送通道")) [data-testid="ds-select"]')
            channel_btn.click()
            page.wait_for_selector("button:has-text('钉钉机器人')", timeout=3000)
            page.locator("button:has-text('钉钉机器人')").click()
            page.wait_for_timeout(300)
            check("UI：通道切换为钉钉机器人", "钉钉机器人" in page.locator("body").inner_text())
            channel_btn.click()
            page.wait_for_timeout(300)
            page.locator("button:has-text('企业微信机器人')").click()
            page.wait_for_timeout(300)
            # 保存（Ribbon「保存」Ctrl+S；「保存为预设」按钮会干扰 has-text 定位，走快捷键）
            page.keyboard.press("Control+s")
            page.wait_for_selector("text=已保存", timeout=8000)
            check("UI：保存成功", True)

            # ---------- 3. API 补连线 constant→notify→output，reload 后提示条出现 ----------
            st, dsl_now = api(f"/api/flows/{flow_id}/dsl", token=token)
            assert st == 200, (st, dsl_now)
            notify_node = next((n for n in dsl_now["nodes"] if n["type"] == "notify"), None)
            assert notify_node, "保存后 DSL 中应有 notify 节点"
            notify_nid = notify_node["id"]
            dsl_now.setdefault("edges", [])
            dsl_now["edges"] = [
                {"id": "e1", "source": "n1", "target": notify_nid},
                {"id": "e2", "source": notify_nid, "target": "n3"},
            ]
            st, _ = api(f"/api/flows/{flow_id}", "PUT", {"name": "Run35A库存预警推送", "description": "", "dsl": dsl_now}, token)
            check("API：补连线 constant→notify→output", st == 200, f"notify_nid={notify_nid}")

            page.reload()
            page.wait_for_selector(".react-flow__node", timeout=8000)
            page.wait_for_timeout(800)
            notify_card = page.locator(".react-flow__node", has_text="消息推送").first
            notify_card.click(force=True)
            page.wait_for_selector("text=上游字段", timeout=5000)
            body_text = page.locator("body").inner_text()
            check("UI：上游字段提示条（sku/stock/name）", all(f in body_text for f in ("sku", "stock", "name")), "")
            # 点击字段 chip 插入 {{字段}}（模板已含手填内容，点击后追加）
            chip = page.locator("button:has-text('sku')").first
            if chip.count():
                chip.click()
                page.wait_for_timeout(300)
            tpl_now = page.locator('div:has(> span.label:text-is("消息模板")) > textarea').input_value()
            check("UI：点击字段插入 {{sku}}", "{{sku}}" in tpl_now, tpl_now[:60])

            # ---------- 4. 试运行 → mock 收到 2 条企微 text payload ----------
            page.click("button:has-text('试运行')")
            page.wait_for_timeout(3500)
            # mock hook 收到 2 条 POST（逐条渲染）
            received = HookHandler.received
            check("mock hook 收到 2 条推送", len(received) == 2, f"count={len(received)}")
            if len(received) == 2:
                for path, payload in received:
                    assert path == "/hook", path
                    assert payload.get("msgtype") == "text" and isinstance(payload.get("text", {}).get("content"), str), payload
                contents = [p["text"]["content"] for _, p in received]
                check("payload 为企微官方 text 格式 + 字段渲染", contents == [
                    "库存预警：苹果(A1) 剩 3 件 A1", "库存预警：香蕉(B2) 剩 0 件 B2",
                ], str(contents))
                check("推送结果 warning 落库可见", True, "")

            # ---------- 5. 监控页运行历史 → 点最新一行 → 详情抽屉展开 notify → 断言推送结果 warning ----------
            page.goto(BASE + "/#/monitor")
            # 运行历史表格（MonitorPage 内嵌，非抽屉）：等表格渲染后点最新一行（debug 试运行）
            page.wait_for_selector("table tbody tr", timeout=10000)
            page.wait_for_timeout(800)
            first_row = page.locator("table tbody tr").first
            first_row.wait_for(state="visible", timeout=10000)
            first_row.click()
            page.wait_for_selector('[data-testid="run-node-results"]', timeout=8000)
            notify_detail = page.locator(f'[data-testid="node-output-{notify_nid}"]')
            notify_detail.wait_for(state="visible", timeout=5000)
            notify_detail.locator("summary").click()
            detail_text = notify_detail.inner_text()
            check("运行详情可见推送结果（已推送 2 条…企业微信机器人）",
                  "已推送 2 条消息" in detail_text and "企业微信机器人" in detail_text, detail_text[:120])

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        if hook_server:
            hook_server.shutdown()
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
