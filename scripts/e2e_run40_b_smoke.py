#!/usr/bin/env python3
"""Run40-B INTEG 冒烟：AI 运行调优建议（健康诊断）——监控页运行历史行 / 运行详情入口 → 弹窗展示建议。

自管模式（无需外部服务）：本脚本自己启动
  1) mock OpenAI 兼容 LLM 服务（返回预设调优建议 JSON，端口 8099）；
  2) 全新隔离库后端（AI_API_KEY/AI_BASE_URL/AI_MODEL 指向 mock）；
  3) vite preview 前端（端口 8076；本轮约定 API 5326+/WEB 8076+，避开 5300-5325/8050-8075 与用户 :8000/:8777）。
结束清理进程、临时库与预览配置。

覆盖（Run40-B 验收）：
1) API 前置：POST /api/ai/optimize-suggest（真实后端 + mock LLM）→ 200 且
   analysis / suggestions[{text,node_id}] / node_ids / runs_analyzed 结构正确；
   无运行历史流程 → 200 可解释空结果（runs_analyzed=0）；
2) UI 监控页运行历史行「AI 优化」按钮 → 弹窗展示分析文案 + 建议列表 + 一键复制全部；
3) UI 运行详情弹窗「AI 优化建议」按钮 → 同样弹窗可用；
4) 全程 0 JS 错误；结束清理（删除冒烟流程/运行 + 进程 + 临时库 + mock LLM）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run40_b_smoke.py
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
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E40B_API_PORT", "5326"))
WEB_PORT = int(os.environ.get("E2E40B_WEB_PORT", "8076"))
LLM_PORT = int(os.environ.get("E2E40B_LLM_PORT", "8099"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT, LLM_PORT)

PREFIX = "Run40B AI 调优建议冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 60):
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


# ---------- mock LLM：OpenAI 兼容 /chat/completions（预设调优建议 JSON） ----------

LLM_ANALYSIS = "近 2 次试运行均成功，平均耗时约 50ms；流程仅常量+输出两个节点，当前无性能瓶颈。"
LLM_SUGGESTIONS = [
    {"text": "输出节点只保留 name/amount 两列，减少序列化与传输开销。", "node_id": "n2"},
    {"text": "流程稳定后可发布并开启结果缓存，相同参数组合在 TTL 内复用查询结果。", "node_id": "n1"},
    {"text": "如需处理更大数据量，可在输出前加 limit 节点控制返回行数。"},
]
LLM_CALLS: list[dict] = []


class _LlMHandler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            body = {}
        LLM_CALLS.append({"path": self.path, "model": body.get("model")})
        content = json.dumps(
            {"analysis": LLM_ANALYSIS, "suggestions": LLM_SUGGESTIONS}, ensure_ascii=False
        )
        resp = json.dumps({"choices": [{"message": {"content": content}}]}, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)

    def log_message(self, *args):  # 静音
        pass


class _StaticProxyHandler(BaseHTTPRequestHandler):
    """前端静态服务 + /api 反向代理（替代 vite preview——本机 8GB 内存紧张，
    node 进程 ~200MB 是冒烟峰值的主要推手，python 线程 ~20MB 可控）。"""

    protocol_version = "HTTP/1.1"  # SSE 等流式响应需要 keep-alive
    root = ROOT / "frontend" / "dist"
    api_target = f"http://127.0.0.1:{API_PORT}"

    def _proxy_api(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else None
        req = urllib.request.Request(self.api_target + self.path, method=self.command, data=body)
        for h in ("Content-Type", "Authorization"):
            if self.headers.get(h):
                req.add_header(h, self.headers[h])
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                self.send_response(r.status)
                ct = r.headers.get("Content-Type")
                if ct:
                    self.send_header("Content-Type", ct)
                cl = r.headers.get("Content-Length")
                if cl:
                    self.send_header("Content-Length", cl)
                self.end_headers()
                # 流式转发（SSE /api/events 永不结束，不能整块 read() 等 EOF）
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        break
        except urllib.error.HTTPError as e:
            data = e.read()
            self.send_response(e.code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/api/"):
            return self._proxy_api()
        import mimetypes

        p = self.path.split("?")[0]
        if p in ("", "/"):
            p = "/index.html"
        f = self.root / p.lstrip("/")
        if not f.exists() or not f.is_file():
            f = self.root / "index.html"  # SPA fallback
        data = f.read_bytes()
        ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):  # noqa: N802
        self._proxy_api()

    def log_message(self, *args):  # 静音
        pass


def _ports_free() -> bool:
    for port in PORTS:
        r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
        if r.stdout.strip():
            return False
    return True


def _kill_ports():
    """清理占用的端口进程。

    注意：mock LLM（8099）与前端（8076）都在本进程内（线程），lsof 会列出
    本进程自己的 PID——必须排除自身，否则 finally 清理会把自己 kill -9 掉
    （本机曾因此出现「每次跑都在同一处 Killed: 9」的假死现象）。
    """
    me = str(os.getpid())
    for pgid in _our_pgids:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pgid, sig)
            except (ProcessLookupError, PermissionError):
                pass
    time.sleep(1)
    for port in PORTS:
        r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
        for pid in r.stdout.split():
            if pid.strip() and pid.strip() != me:
                subprocess.run(f"kill -9 {pid}", shell=True)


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


SMOKE_DSL = {
    "nodes": [
        {"id": "n1", "type": "constant", "label": "常量数据", "config": {"fields": ["name", "amount"], "rows": [{"name": "A", "amount": 100}]}},
        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
}


def main():
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run40b_{stamp}.db")
    admin_token = ""
    flow_id: int | None = None
    flow_name = f"{PREFIX}-{stamp}"
    llm_server: ThreadingHTTPServer | None = None
    frontend_httpd: ThreadingHTTPServer | None = None

    try:
        # ---------- 0a. mock LLM 服务（线程内跑，脚本退出即随进程回收） ----------
        llm_server = ThreadingHTTPServer(("127.0.0.1", LLM_PORT), _LlMHandler)
        threading.Thread(target=llm_server.serve_forever, daemon=True).start()
        check("mock LLM 服务就绪（端口 %d）" % LLM_PORT, True)

        # ---------- 0b. 自管服务：全新隔离库后端（AI 指向 mock）+ 轻量前端（python 静态+代理，省 node ~200MB） ----------
        if db_path.exists():
            db_path.unlink()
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
        env["DATASAIL_JWT_SECRET"] = f"run40b-{stamp}-secret-0123456789abcdef"
        env["AI_API_KEY"] = "smoke-test-key"
        env["AI_BASE_URL"] = f"http://127.0.0.1:{LLM_PORT}/v1"
        env["AI_MODEL"] = "smoke-fake-model"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            cwd=ROOT / "backend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(backend_proc.pid)
        frontend_httpd = ThreadingHTTPServer(("127.0.0.1", WEB_PORT), _StaticProxyHandler)
        threading.Thread(target=frontend_httpd.serve_forever, daemon=True).start()
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配 + 造数：建流程 → 试运行 2 次 → 发布 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        st, fl = http("/api/flows", "POST", {"name": flow_name, "description": "Run40B 冒烟", "dsl": SMOKE_DSL}, admin_token)
        check("API 建流程 → 201", st in (200, 201) and fl.get("id"), str(st))
        flow_id = fl.get("id")
        assert flow_id, "流程创建失败"
        for i in range(2):
            st2, run = http(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, admin_token)
            check(f"API 试运行 #{i+1} → 200 且落运行记录", st2 == 200 and run.get("run_id"), str(st2))
        st3, pub = http(f"/api/flows/{flow_id}/publish", "POST", {}, admin_token)
        check("API 发布流程 → 返回版本号", st3 == 200 and pub.get("version"), str(pub.get("version")))

        # ---------- 2. API 前置：optimize-suggest 真实链路（后端 + mock LLM） ----------
        st4, sug = http("/api/ai/optimize-suggest", "POST", {"flow_id": flow_id, "version": "draft"}, admin_token)
        ok_shape = (
            st4 == 200
            and isinstance(sug.get("analysis"), str) and len(sug["analysis"]) > 10
            and isinstance(sug.get("suggestions"), list) and len(sug["suggestions"]) == 3
            and all(isinstance(s["text"], str) and "node_id" in s for s in sug["suggestions"])
            and sug.get("node_ids") == ["n2", "n1"]
            and sug.get("runs_analyzed") == 2
        )
        check("API optimize-suggest 结构正确（analysis/suggestions/node_ids/runs_analyzed）", ok_shape, str(sug)[:120])
        check("mock LLM 收到调用（Bearer 头由后端注入）", len(LLM_CALLS) >= 1, f"calls={len(LLM_CALLS)}")

        # 无运行历史的流程 → 200 可解释空结果（不调 LLM）
        st5, empty_flow = http("/api/flows", "POST", {"name": f"{PREFIX}-empty-{stamp}", "description": "", "dsl": SMOKE_DSL}, admin_token)
        if st5 in (200, 201):
            calls_before = len(LLM_CALLS)
            st6, sug2 = http("/api/ai/optimize-suggest", "POST", {"flow_id": empty_flow["id"]}, admin_token)
            check(
                "API 无历史 → 200 空结果（可解释文案 + runs_analyzed=0，未调 LLM）",
                st6 == 200 and "暂无运行历史" in sug2.get("analysis", "") and sug2.get("runs_analyzed") == 0 and len(LLM_CALLS) == calls_before,
                str(sug2.get("analysis"))[:60],
            )

        # ---------- 3. UI：监控页运行历史行按钮 → 弹窗展示建议 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            # 本机 8GB 内存紧张（常有并发会话跑 Playwright）：限制渲染器 V8 堆上限，
            # 控制冒烟峰值；监控页 + 弹窗在此上限内完全够用。
            browser = p.chromium.launch(args=["--js-flags=--max-old-space-size=256"])
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("[data-testid=run28e-keyword]", timeout=15000)
            page.wait_for_timeout(1500)  # 等运行历史加载

            # 运行历史行出现「AI 优化」按钮（关联流程的行；无 Key 时隐藏——本冒烟已配 Key 故必现）
            row_btn = page.locator(f"[data-testid=run-ai-optimize-{flow_id}], [data-testid^=run-ai-optimize-]").first
            page.wait_for_selector("[data-testid^=run-ai-optimize-]", timeout=10000)
            check("监控页运行历史行出现「AI 优化」按钮", row_btn.is_visible())

            # 点击 → 弹窗加载完成 → 分析文案 + 建议列表 + 复制全部
            row_btn.click()
            page.wait_for_selector("[data-testid=ai-optimize-dialog]", timeout=8000)
            page.wait_for_selector("[data-testid=ai-optimize-dialog] .label", timeout=15000)
            page.wait_for_function(
                "() => !document.querySelector('[data-testid=ai-optimize-loading]')",
                timeout=20000,
            )
            dlg_text = page.locator("[data-testid=ai-optimize-dialog]").inner_text()
            check("弹窗展示运行分析文案", LLM_ANALYSIS[:12] in dlg_text, dlg_text[:50].replace("\n", " "))
            check("弹窗展示建议列表（3 条）", all(t in dlg_text for t in ("输出节点只保留", "结果缓存", "limit 节点")))
            check("建议行带 node_id 徽标（n2/n1）", "n2" in dlg_text and "n1" in dlg_text)
            check("一键复制全部按钮存在", page.locator("[data-testid=ai-optimize-copy-all]").count() == 1)
            # 复制全部（授予剪贴板权限后点击，校验 toast 反馈）
            try:
                ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
            except Exception:
                pass
            page.locator("[data-testid=ai-optimize-copy-all]").click()
            page.wait_for_selector("text=已复制全部建议", timeout=5000)
            check("复制全部建议 → toast「已复制全部建议」", True)
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

            # ---------- 4. UI：运行详情抽屉「AI 优化建议」入口 ----------
            # 整页重载释放第一个弹窗的渲染器堆内存（本机 8GB 内存紧张，控制峰值）
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("[data-testid=run28e-keyword]", timeout=15000)
            page.wait_for_timeout(1500)
            # 「最近运行」行 → 打开 S2 运行详情抽屉（右侧滑出；抽屉内也有 AI 优化建议入口）
            recent_row = page.locator("tr", has_text=flow_name).first
            recent_row.click()
            page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=8000)
            drawer_btn = page.locator("[data-testid=run-ai-optimize]")
            page.wait_for_selector("[data-testid=run-ai-optimize]", timeout=8000)
            check("运行详情抽屉出现「AI 优化建议」按钮", drawer_btn.is_visible())
            drawer_btn.click()
            page.wait_for_selector("[data-testid=ai-optimize-dialog]", timeout=8000)
            page.wait_for_function(
                "() => !document.querySelector('[data-testid=ai-optimize-loading]')",
                timeout=20000,
            )
            dlg_text2 = page.locator("[data-testid=ai-optimize-dialog]").inner_text()
            check("详情抽屉入口 → 弹窗展示建议（基于最近 2 次运行）", LLM_ANALYSIS[:12] in dlg_text2 and "基于最近 2 次运行" in dlg_text2)
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            browser.close()

        check("全程 0 JS 错误 / 0 页面异常", not js_errors and not page_errors, f"js={len(js_errors)} page={len(page_errors)}")

        # ---------- 5. 清理：删除冒烟流程（级联运行） ----------
        if flow_id:
            st_del, _ = http(f"/api/flows/{flow_id}", "DELETE", {}, admin_token)
            check("清理冒烟流程", st_del in (200, 204), str(st_del))

    finally:
        if llm_server is not None:
            llm_server.shutdown()
        if frontend_httpd is not None:
            frontend_httpd.shutdown()
        _kill_ports()
        if db_path.exists():
            db_path.unlink()

    print(f"\n{PREFIX}：PASS {len(passed)} / FAIL {len(failed)}")
    for f in failed:
        print(f"  FAIL {f}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
