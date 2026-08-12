#!/usr/bin/env python3
"""Run38-A E2E 冒烟：HTTP 数据源分页抓取（offset/cursor/next_url + 面板配置 + 试运行）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5312/8062，仅动这两个端口）+ 进程内 mock 分页接口（随机端口），
结束清理进程与临时文件。
用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run38a_pagination.py

覆盖（Run38-A 验收）：
1) API 预置：3 个 HTTP 分页流程（offset 8 条 3+3+2 / cursor 两页 / next_url 两页）
   指向本脚本的 mock 分页接口 → 发布 → 试运行 → 行数 = 各页之和；
2) offset 流程：mock 接口收到 3 次请求（offset=0/3/6&limit=3），行序拼接正确；
3) cursor 流程：第二轮请求带 cursor=c1；next_url 流程：第二轮请求直接用
   mock 返回的下一页完整 URL；
4) UI 冒烟：打开 offset 流程画布 → 点击 HTTP 节点 → 「分页抓取」折叠区 →
   模式下拉选 offset → 页大小 3 → 试运行 → 结果面板「共 8 行」；
   面板配置自动保存回 DSL（GET /api/flows/{id}/dsl 复核 pagination/page_size）；
5) 全程 0 JS error；结束清理（进程、隔离库、预览配置、mini server）。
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
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E38A_API_PORT", "5312"))
WEB_PORT = int(os.environ.get("E2E38A_WEB_PORT", "8062"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run38A 分页冒烟"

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
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read(), dict(e.headers)
        except Exception:  # noqa: BLE001
            return e.code, b"", {}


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
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1)
    return False


# ---------- mock 分页接口（offset / cursor / next_url 三套端点） ----------

ALL_ITEMS = [{"id": i, "name": f"item{i}"} for i in range(8)]
MINI_HITS: list[str] = []  # 收到的请求 path（含查询串）


class MiniHandler(BaseHTTPRequestHandler):
    def _send(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: C901
        MINI_HITS.append(self.path)
        q = parse_qs(urlsplit(self.path).query)
        path = urlsplit(self.path).path
        if path == "/api/items":
            # offset 分页：8 条数据，默认每页 3 条
            offset = int(q.get("offset", ["0"])[0])
            limit = int(q.get("limit", ["3"])[0])
            return self._send(ALL_ITEMS[offset:offset + limit])
        if path == "/api/cursor":
            cur = q.get("cursor", [""])[0]
            if not cur:
                return self._send({"items": [{"id": 1}, {"id": 2}], "next_cursor": "c1"})
            if cur == "c1":
                return self._send({"items": [{"id": 3}], "next_cursor": ""})
            return self._send({"items": [], "next_cursor": ""})
        if path == "/api/next":
            if q.get("p", [""])[0] == "":
                port = self.server.server_address[1]
                return self._send({"items": [{"id": 1}], "next_url": f"http://127.0.0.1:{port}/api/next?p=2"})
            return self._send({"items": [{"id": 2}]})
        return self._send({"error": "not found"})

    def log_message(self, *args):  # 静默
        pass


def main():
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run38a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d38a-preview.config.ts"
    admin_token = ""
    mini = None

    try:
        # ---------- 0a. 进程内 mock 分页接口 ----------
        mini = ThreadingHTTPServer(("127.0.0.1", 0), MiniHandler)
        mini_port = mini.server_address[1]
        threading.Thread(target=mini.serve_forever, daemon=True).start()
        check("mock 分页接口就绪", mini_port > 0, f"port={mini_port}")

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
        env["DATASAIL_JWT_SECRET"] = f"run38a-{stamp}-secret-0123456789abcdef"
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
        st, raw, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        login = json.loads(raw or b"{}")
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密", st2 == 200 and json.loads(raw2 or b"{}").get("ok") is True, str(raw2[:80]))
            _, raw2b, _ = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = json.loads(raw2b or b"{}").get("access_token", "")
        assert admin_token, "登录失败"

        # ---------- 2. 三个分页流程（offset / cursor / next_url）→ 发布 → 试运行 ----------
        def make_flow(name: str, http_cfg: dict) -> int:
            dsl = {
                "nodes": [
                    {
                        "id": "n1", "type": "http_source", "label": "HTTP",
                        "position": {"x": 40, "y": 120},
                        "config": {"url": f"http://127.0.0.1:{mini_port}/api/items", "timeout": 10, **http_cfg},
                    },
                    {"id": "n2", "type": "output", "label": "输出", "position": {"x": 240, "y": 120}, "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
            }
            st, raw, _ = http("/api/flows", "POST", {"name": f"{PREFIX}-{name}-{stamp}", "description": "", "dsl": dsl}, admin_token)
            flow = json.loads(raw or b"{}")
            fid = flow.get("id", -1)
            check(f"API 建流程 {name} 201", st == 201 and fid > 0, str(st))
            http(f"/api/flows/{fid}/publish", "POST", {}, admin_token)
            return fid

        def debug_count(fid: int) -> int:
            st, raw, _ = http(f"/api/flows/{fid}/debug-run", "POST", {"params": {}}, admin_token)
            dbg = json.loads(raw or b"{}")
            assert st == 200, f"debug-run {st}: {raw[:200]}"
            return dbg.get("output", {}).get("count", -1)

        fid_offset = make_flow("offset", {})  # 分页配置留空，由 UI 面板操作写入（测 patchCfg 链路）
        fid_cursor = make_flow("cursor", {"pagination": "cursor", "data_path": "items", "url": f"http://127.0.0.1:{mini_port}/api/cursor"})
        fid_next = make_flow("next_url", {"pagination": "next_url", "data_path": "items", "url": f"http://127.0.0.1:{mini_port}/api/next"})

        MINI_HITS.clear()
        check("offset 初始（无分页配置）单页 3 行", debug_count(fid_offset) == 3)
        check("offset 初始仅 1 次请求（none 模式）", len([h for h in MINI_HITS if "/api/items" in h]) == 1)

        MINI_HITS.clear()
        check("cursor 试运行行数 = 两页之和 3", debug_count(fid_cursor) == 3)
        cursor_hits = [h for h in MINI_HITS if "/api/cursor" in h]
        check("cursor 两轮请求、第二轮带 cursor=c1", len(cursor_hits) == 2 and "cursor=c1" in cursor_hits[1], str(cursor_hits))

        MINI_HITS.clear()
        check("next_url 试运行行数 = 两页之和 2", debug_count(fid_next) == 2)
        next_hits = [h for h in MINI_HITS if "/api/next" in h]
        check("next_url 第二轮直接用返回的完整 URL（?p=2）", len(next_hits) == 2 and next_hits[1].endswith("/api/next?p=2"), str(next_hits))

        # ---------- 3. UI 冒烟：面板配置 offset 模式 → 试运行 → 共 8 行 ----------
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

            # 打开 offset 流程画布，点击 HTTP 节点
            page.goto(BASE + f"/#/flows/{fid_offset}")
            page.wait_for_selector(".react-flow__node", timeout=10000)
            page.locator(".react-flow__node").first.click()
            page.wait_for_selector('[data-testid="ds-section-分页抓取"]', timeout=10000)
            check("面板出现「分页抓取」折叠区", True)

            # 展开折叠区（Section 内容区是 header 的兄弟节点，用 + div 定位）
            page.click('[data-testid="ds-section-分页抓取"]')
            page.wait_for_timeout(300)
            sec_content = '[data-testid="ds-section-分页抓取"] + div'
            page.locator(f'{sec_content} [data-testid="ds-select"]').first.click()
            page.locator('button:has-text("偏移 offset")').first.click()
            page.wait_for_timeout(300)
            # 页大小输入（offset 区第一个 input）填 3
            size_input = page.locator(f'{sec_content} input.input').first
            size_input.fill("3")
            page.wait_for_timeout(200)

            # 试运行（运行前 ensureSaved 落库）→ 等 DSL 落库 → 等调试台「输出 8 条」
            page.locator("button:has-text('试运行')").first.click()
            saved = False
            last_cfg: dict = {}
            for _ in range(20):
                st, raw, _ = http(f"/api/flows/{fid_offset}/dsl", token=admin_token)
                dsl = json.loads(raw or b"{}") if st == 200 else {}
                last_cfg = next((n.get("config", {}) for n in dsl.get("nodes", []) if n.get("id") == "n1"), {})
                if last_cfg.get("pagination") == "offset" and last_cfg.get("page_size") == 3:
                    saved = True
                    break
                time.sleep(0.3)
            check("面板配置自动保存（pagination=offset, page_size=3）", saved, json.dumps(last_cfg, ensure_ascii=False)[:160])
            panel_text = ""
            for _ in range(30):
                try:
                    panel_text = page.locator('[data-testid="debug-panel"]').inner_text()
                except Exception:  # noqa: BLE001
                    panel_text = ""
                if "输出 8 条" in panel_text:
                    break
                time.sleep(0.5)
            check("UI 试运行结果行数 = 两页之和（输出 8 条）", "输出 8 条" in panel_text, panel_text[:120].replace("\n", "|"))
            browser.close()

        # ---------- 4. API 复核（面板配置落库后引擎循环拉取一致性） ----------
        MINI_HITS.clear()
        check("UI 配置后 debug-run 行数 = 3+3+2 = 8", debug_count(fid_offset) == 8)
        offsets = [urllib.parse.parse_qs(urllib.parse.urlsplit(h).query).get("offset", [""])[0] for h in MINI_HITS if "/api/items" in h]
        check("offset mock 收到 3 次请求（offset=0/3/6）", offsets == ["0", "3", "6"], str(offsets))
        limits = {urllib.parse.parse_qs(urllib.parse.urlsplit(h).query).get("limit", [""])[0] for h in MINI_HITS if "/api/items" in h}
        check("offset 每轮带 limit=3", limits == {"3"}, str(limits))
        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        if mini is not None:
            mini.shutdown()
            mini.server_close()
        _kill_ports()
        for pth in (db_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
