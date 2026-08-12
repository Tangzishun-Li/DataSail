#!/usr/bin/env python3
"""Run33-E 试运行执行中画布反馈 E2E 冒烟（运行态视觉：遮罩/进度条/节点即时上色/呼吸高亮）。

验收覆盖（对照 Run33-E 卡）：
0) 自管模式（无参数）：清 5300/8050 端口 → 全新隔离库 + 全新后端 + vite dev +
   O4 首登改密适配（API admin123→admin123 清 must_change_password）；
   慢速 HTTP 桩服务（5310，/slow 睡 3.5s）——执行中视觉是瞬态，快流程断言不可靠，
   桩服务把运行窗口拉长到可断言区间；
1) ① 触发试运行 → running 期间出现运行态视觉：[data-testid=run-overlay] +
   [data-testid=run-progress-bar]（断言 data-testid）；
2) 需求增强：节点级即时反馈——当前执行节点呼吸高亮（.ds-node-running，1.6s 循环 CSS）
   + 已成功节点即时上色（ok 绿边 rgba(34,197,94,0.55)，着色规则与结果回填一致）；
3) ② 运行结束：运行态动画清除（overlay/progress 卸载、全画布无 .ds-node-running）、
   结果着色正确（ok 绿边 / skipped 灰点 + 「已跳过」角标，与 Run32-C 一致）；
4) ③ 失败流程：跑完不残留运行态（overlay/progress 卸载、无呼吸高亮）+ 失败节点红边
   rgba(239,68,68,0.55) + toast「试运行失败」；
5) ④ reduced-motion（Playwright reduced_motion=reduce）：运行视觉仍在，但进度条与
   呼吸动画被禁用（computed animation-name === none）；
6) ⑤ Run21 试运行叠加开关（runResultOn）：视图 tab 关闭「试运行结果」→ 运行中遮罩/
   进度条仍在（运行态指示不归叠加开关管），节点实时着色关闭（绿边不出现）；结束后
   同样不着色；重新打开 → 恢复着色；
7) 全程 0 JS error；结束清理：删流程/删临时库/停桩服务/清端口。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run33e_run_anim.py
"""
import http.server
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

# 脚本所在仓库根（worktree 自测时 = 本 worktree；INTEG 合并到 main 后 = 主树）：
# 后端必须从脚本同源的树启动，否则会加载无本卡端点的旧代码。
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = f"{ROOT}/.venv/bin/python3" if os.path.exists(f"{ROOT}/.venv/bin/python3") else "/Users/litz/codespace/DataSail/.venv/bin/python3"
SELF_MANAGE = len(sys.argv) < 2  # 无参数 → 自管（起服务/清端口/建库）

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else ""

SLOW_PORT = 5310
SLOW_SECONDS = 3.5

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def api2(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    code, body = api(path, method, body, token)
    return code, body


def wait_http(url: str, want: str = "200", tries: int = 180) -> str:
    for _ in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if str(r.status) == want:
                    return str(r.status)
        except Exception:
            pass
        time.sleep(1)
    return "timeout"


def kill_port(port: int):
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10).stdout.strip()
        for pid in out.splitlines():
            os.kill(int(pid), signal.SIGKILL)
    except Exception:
        pass


def o4_adapt(token: str) -> tuple[bool, dict]:
    """O4 首登改密适配：admin123→admin123 清 must_change_password（不吊销 token）。"""
    code, body = api("/api/me/password", "POST",
                     {"old_password": "admin123", "new_password": "admin123"}, token=token)
    return code == 200, body


class SlowHandler(http.server.BaseHTTPRequestHandler):
    """/slow 睡 SLOW_SECONDS 后返回 JSON 数组（拉长试运行窗口供瞬态断言）。"""

    def do_GET(self):  # noqa: N802
        time.sleep(SLOW_SECONDS)
        body = b'[{"amount": 100}, {"amount": 200}]'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # 静默
        pass


def start_slow_server() -> http.server.ThreadingHTTPServer:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", SLOW_PORT), SlowHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def dsl_a() -> dict:
    """慢成功流：n1 慢查(3.5s) → n2 慢查(3.5s) → n3 禁用(跳过) → n4 输出。"""
    slow = {"method": "GET", "url": f"http://127.0.0.1:{SLOW_PORT}/slow",
            "headers": {}, "body": "", "params": {}, "data_path": "", "timeout": 10}
    return {
        "nodes": [
            {"id": "n1", "type": "http_source", "label": "慢查A", "config": dict(slow), "position": {"x": 80, "y": 120}},
            {"id": "n2", "type": "http_source", "label": "慢查B", "config": dict(slow), "position": {"x": 340, "y": 120}},
            {"id": "n3", "type": "transform", "label": "禁用跳", "disabled": True,
             "config": {"operation": "filter", "rules": [{"expr": "amount > 50"}]}, "position": {"x": 600, "y": 120}},
            {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 860, "y": 120}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
            {"id": "e3", "source": "n3", "target": "n4"},
        ],
    }


def dsl_b() -> dict:
    """慢成功后失败流：n1 慢查(3.5s) → n2 坏端口(立即失败) → n3 输出（不执行）。"""
    slow = {"method": "GET", "url": f"http://127.0.0.1:{SLOW_PORT}/slow",
            "headers": {}, "body": "", "params": {}, "data_path": "", "timeout": 10}
    bad = {"method": "GET", "url": "http://127.0.0.1:9/bad",
           "headers": {}, "body": "", "params": {}, "data_path": "", "timeout": 5}
    return {
        "nodes": [
            {"id": "n1", "type": "http_source", "label": "慢查", "config": dict(slow), "position": {"x": 80, "y": 120}},
            {"id": "n2", "type": "http_source", "label": "坏端口", "config": dict(bad), "position": {"x": 340, "y": 120}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 600, "y": 120}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


# ---------- Playwright 辅助 ----------

def new_page(browser, reduced_motion: str | None = None):
    kw = {"viewport": {"width": 1440, "height": 900}}
    if reduced_motion:
        kw["reduced_motion"] = reduced_motion
    ctx = browser.new_context(**kw)
    page = ctx.new_page()
    page.set_default_timeout(90000)
    page.set_default_navigation_timeout(180000)
    js_errors: list[str] = []
    page_errors: list[str] = []
    page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    page.on("pageerror", lambda e: page_errors.append(str(e)))
    return ctx, page, js_errors, page_errors


def goto(page, url: str):
    for attempt in (1, 2):
        try:
            page.goto(url, timeout=120000, wait_until="domcontentloaded")
            return
        except Exception as e:
            print(f"  [goto] attempt {attempt} failed: {str(e)[:120]}")
            page.wait_for_timeout(5000)
    raise RuntimeError(f"goto {url} failed twice")


def ui_login(page):
    goto(page, BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=30000)
    page.locator("input:not([type=password])").fill("admin")
    page.locator("input[type=password]").fill("admin123")
    page.click("button[type=submit], button:has-text('登录')")
    page.wait_for_url("**/#/dashboard", timeout=30000)


def open_flow(page, flow_id: int):
    goto(page, f"{BASE}/#/flows/{flow_id}")
    page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=30000)


def click_run(page):
    page.locator("button:has-text('试运行')").first.click()


def node_style(page, nid: str) -> str:
    """节点卡片的 inline style（着色=borderColor 直写 inline；React 序列化带空格：
    rgba(34, 197, 94, 0.55)=绿 / rgba(239, 68, 68, 0.55)=红）。"""
    return page.locator(f'.react-flow__node[data-id="{nid}"] .ds-node-card').get_attribute("style") or ""


# 运行态着色专有片段（带 alpha 0.55，区别于节点类型强调色 0.25——output 节点强调色也是绿）
GREEN = "34, 197, 94, 0.55"
RED = "239, 68, 68, 0.55"


def wait_node_style(page, nid: str, fragment: str, timeout: int = 15000):
    page.wait_for_function(
        "([id, frag]) => document.querySelector(`.react-flow__node[data-id=\"${id}\"] .ds-node-card`)?.getAttribute('style')?.includes(frag) === true",
        arg=[nid, fragment], timeout=timeout)


def main():
    stamp = str(int(time.time()))[-6:]
    meta_db = META_DB or f"/tmp/datasail_run33e_{stamp}.db"
    dev_cfg = f"{ROOT}/frontend/d33e-dev.config.ts"
    procs: list[subprocess.Popen] = []
    slow_srv = None
    token = ""
    flow_a = flow_b = None

    try:
        # ============ 0. 自管：桩服务 + 全新后端(5300) + vite dev(8050)，O4 适配 ============
        if SELF_MANAGE:
            print(f"== 自管模式：meta_db={meta_db} ==")
            for port in (5300, 8050):
                kill_port(port)
            time.sleep(1)
            slow_srv = start_slow_server()
            check("桩服务：5310 /slow 就绪", True)
            with open(dev_cfg, "w") as f:
                f.write("import { defineConfig } from 'vite'\n"
                        "import react from '@vitejs/plugin-react'\n"
                        "import tailwindcss from '@tailwindcss/vite'\n"
                        "export default defineConfig({\n"
                        "  cacheDir: '.vite-cache-d33e',\n"
                        "  plugins: [react(), tailwindcss()],\n"
                        "  server: { port: 8050, host: '127.0.0.1', strictPort: true,\n"
                        "    proxy: { '/api': { target: 'http://127.0.0.1:5300', changeOrigin: true },\n"
                        "             '/share': { target: 'http://127.0.0.1:5300', changeOrigin: true } } },\n"
                        "})\n")
            env = dict(os.environ)
            env["DATASAIL_DATABASE_URL"] = f"sqlite:///{meta_db}"
            env["DATASAIL_JWT_SECRET"] = f"run33e-secret-{stamp}-0123456789abcdef"
            env.pop("PYTHONPATH", None)
            procs.append(subprocess.Popen(
                [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
                cwd=f"{ROOT}/backend", env=env,
                stdout=open("/tmp/d33e-backend.log", "w"), stderr=subprocess.STDOUT))
            procs.append(subprocess.Popen(
                [f"{ROOT}/frontend/node_modules/.bin/vite", "dev", "--config", "d33e-dev.config.ts"],
                cwd=f"{ROOT}/frontend",
                env={**os.environ, "VITE_PROXY_TARGET": "http://127.0.0.1:5300"},
                stdout=open("/tmp/d33e-frontend.log", "w"), stderr=subprocess.STDOUT))
            b = wait_http("http://127.0.0.1:5300/api/health")
            f = wait_http("http://127.0.0.1:8050/")
            check("自管：后端 5300 就绪", b == "200", f"b={b}")
            check("自管：前端 8050 就绪", f == "200", f"f={f}")
            if b != "200" or f != "200":
                print("  终止：服务未就绪，见 /tmp/d33e-backend.log /tmp/d33e-frontend.log")
                sys.exit(1)

        # ============ 1. 登录 + O4 适配 + 造数 ============
        code, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("API：admin 登录", code == 200 and bool(token), f"code={code}")
        if SELF_MANAGE:
            ok, body = o4_adapt(token)
            check("O4：首登改密适配（admin123→admin123）", ok, f"code={body}")
        else:
            o4_adapt(token)

        _, fa = api2("/api/flows", "POST", {"name": f"Run33E慢流{stamp}", "dsl": dsl_a()}, token=token)
        _, fb = api2("/api/flows", "POST", {"name": f"Run33E坏流{stamp}", "dsl": dsl_b()}, token=token)
        flow_a = fa.get("id")
        flow_b = fb.get("id")
        check("造数：慢成功流 + 坏流", bool(flow_a) and bool(flow_b), f"a={flow_a} b={flow_b}")
        if not (flow_a and flow_b):
            print("  终止：造数失败")
            sys.exit(1)

        with sync_playwright() as p:
            browser = p.chromium.launch()

            # ============ 2. 常规上下文：成功流运行中反馈 + 结束着色 ============
            ctx, page, js_errors, page_errors = new_page(browser)
            ui_login(page)
            open_flow(page, flow_a)

            click_run(page)
            # ① running 期间运行态视觉（断言 data-testid）
            page.wait_for_selector("[data-testid=run-overlay]", state="visible", timeout=8000)
            check("① 运行中：遮罩 [data-testid=run-overlay] 可见", True)
            page.wait_for_selector("[data-testid=run-progress-bar]", state="visible", timeout=5000)
            check("① 运行中：进度条 [data-testid=run-progress-bar] 可见", True)
            # 增强：当前执行节点呼吸高亮（n1 睡 3.5s 窗口内必然出现）
            page.wait_for_selector('.react-flow__node[data-id="n1"] .ds-node-running', state="visible", timeout=8000)
            check("增强：当前执行节点 n1 呼吸高亮（.ds-node-running）", True)
            # 增强：n1 完成后即时上色（绿边）→ 呼吸高亮转移到 n2
            wait_node_style(page, "n1", GREEN, timeout=15000)
            check("增强：已成功节点 n1 即时上色（ok 绿边）", True)
            page.wait_for_selector('.react-flow__node[data-id="n2"] .ds-node-running', state="visible", timeout=5000)
            check("增强：呼吸高亮转移到当前执行节点 n2", True)
            # ② 运行结束：运行态动画清除 + 结果着色正确（ok 绿 / skipped 灰点 + 已跳过角标）
            page.wait_for_selector("[data-testid=run-overlay]", state="detached", timeout=20000)
            check("② 结束：遮罩卸载", True)
            page.wait_for_selector("[data-testid=run-progress-bar]", state="detached", timeout=5000)
            check("② 结束：进度条卸载", True)
            page.wait_for_function("document.querySelectorAll('.ds-node-running').length === 0", timeout=5000)
            check("② 结束：全画布无呼吸高亮", True)
            check("② 结果：n1/n2 绿边", GREEN in node_style(page, "n1") and GREEN in node_style(page, "n2"))
            n3_dot = page.locator('.react-flow__node[data-id="n3"] .ds-pulse-dot').evaluate(
                "el => getComputedStyle(el).backgroundColor")
            n3_badge = page.locator('.react-flow__node[data-id="n3"]').inner_text()
            check("② 结果：n3 skipped 灰点 + 「已跳过」角标",
                  "156, 163, 175" in n3_dot and "已跳过" in n3_badge, f"dot={n3_dot}")
            check("② 结果：n4 绿边", GREEN in node_style(page, "n4"))
            check("② 结果：无残留运行态（红边不存在）", RED not in node_style(page, "n1"))

            # ============ 3. 失败流：不残留运行态 ============
            open_flow(page, flow_b)
            click_run(page)
            page.wait_for_selector("[data-testid=run-overlay]", state="visible", timeout=8000)
            check("③ 失败流：运行中遮罩可见（n1 慢查窗口）", True)
            page.wait_for_selector("[data-testid=run-overlay]", state="detached", timeout=20000)
            check("③ 失败流：结束后遮罩卸载", True)
            page.wait_for_selector("[data-testid=run-progress-bar]", state="detached", timeout=5000)
            check("③ 失败流：进度条卸载", True)
            page.wait_for_function("document.querySelectorAll('.ds-node-running').length === 0", timeout=5000)
            check("③ 失败流：无呼吸高亮残留", True)
            check("③ 失败流：n1 绿边（已成功）", GREEN in node_style(page, "n1"))
            check("③ 失败流：n2 红边（失败）", RED in node_style(page, "n2"))
            toasts = [t.inner_text() for t in page.locator('[role="status"]').all()]
            check("③ 失败流：toast「试运行失败」", any("试运行失败" in t for t in toasts), "; ".join(toasts[:2]))
            check("③ 失败流：n3 未执行无着色", GREEN not in node_style(page, "n3") and RED not in node_style(page, "n3"))

            # ============ 4. ⑤ Run21 叠加开关（runResultOn）兼容 ============
            open_flow(page, flow_a)
            page.locator("button:text-is('视图')").click()
            page.wait_for_selector("button:has-text('试运行结果 开')", timeout=5000)
            page.locator("button:has-text('试运行结果 开')").click()
            page.wait_for_selector("button:has-text('试运行结果 关')", timeout=5000)
            check("⑤ 叠加开关：视图 tab 关闭「试运行结果」", True)
            page.locator("button:text-is('运行')").click()
            click_run(page)
            # 运行态指示不受叠加开关管（遮罩/进度条仍在）
            page.wait_for_selector("[data-testid=run-overlay]", state="visible", timeout=8000)
            check("⑤ 关叠加：运行中遮罩仍在", True)
            # 实时着色被关闭：等 n1 完成窗口（>3.5s）后 n1 仍无绿边、无呼吸高亮
            page.wait_for_timeout(4200)
            check("⑤ 关叠加：n1 完成窗口内无实时绿边", GREEN not in node_style(page, "n1"),
                  node_style(page, "n1")[:80])
            check("⑤ 关叠加：无呼吸高亮", page.locator(".ds-node-running").count() == 0)
            page.wait_for_selector("[data-testid=run-overlay]", state="detached", timeout=20000)
            check("⑤ 关叠加：结束后遮罩卸载", True)
            check("⑤ 关叠加：结束后不着色（无绿边）", GREEN not in node_style(page, "n1"))
            # 重新打开 → 恢复着色
            page.locator("button:text-is('视图')").click()
            page.locator("button:has-text('试运行结果 关')").click()
            page.wait_for_selector("button:has-text('试运行结果 开')", timeout=5000)
            page.locator("button:text-is('运行')").click()
            click_run(page)
            page.wait_for_selector("[data-testid=run-overlay]", state="detached", timeout=20000)
            check("⑤ 开叠加：重新运行后恢复着色（n1 绿边）", GREEN in node_style(page, "n1"))

            check("全程 0 JS error（常规上下文）", len(js_errors) == 0, "; ".join(js_errors[:3]))
            check("全程 0 pageerror（常规上下文）", len(page_errors) == 0, "; ".join(page_errors[:3]))
            ctx.close()

            # ============ 5. ④ reduced-motion：视觉在、动画禁用 ============
            ctx2, page2, js2, pe2 = new_page(browser, reduced_motion="reduce")
            ui_login(page2)
            open_flow(page2, flow_a)
            click_run(page2)
            page2.wait_for_selector("[data-testid=run-overlay]", state="visible", timeout=8000)
            check("④ reduced-motion：遮罩可见", True)
            anim = page2.evaluate(
                "getComputedStyle(document.querySelector('.ds-run-progress-indicator')).animationName")
            check("④ reduced-motion：进度条动画禁用（animation-name=none）", anim == "none", anim)
            page2.wait_for_selector('.react-flow__node[data-id="n1"] .ds-node-running', state="visible", timeout=8000)
            anim2 = page2.evaluate(
                "getComputedStyle(document.querySelector('.react-flow__node[data-id=\"n1\"] .ds-node-running')).animationName")
            check("④ reduced-motion：呼吸高亮动画禁用（animation-name=none）", anim2 == "none", anim2)
            page2.wait_for_selector("[data-testid=run-overlay]", state="detached", timeout=20000)
            check("④ reduced-motion：结束后遮罩卸载", True)
            check("④ reduced-motion：0 JS error", len(js2) == 0, "; ".join(js2[:3]))
            check("④ reduced-motion：0 pageerror", len(pe2) == 0, "; ".join(pe2[:3]))
            ctx2.close()
            browser.close()

    finally:
        # ============ 6. 清理 ============
        try:
            if token:
                for fid in (flow_a, flow_b):
                    if fid:
                        code, _ = api(f"/api/flows/{fid}", "DELETE", token=token)
                        check(f"清理临时流程 #{fid}", code in (200, 204), f"code={code}")
        except Exception as e:
            print(f"  清理警告：{e}")
        if slow_srv:
            try:
                slow_srv.shutdown()
            except Exception:
                pass
        for path in (meta_db if SELF_MANAGE else None, dev_cfg if SELF_MANAGE else None):
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except Exception:
                    pass
        for proc in procs:
            try:
                proc.terminate()
            except Exception:
                pass
        if SELF_MANAGE:
            time.sleep(1)
            for port in (5300, 8050):
                kill_port(port)

    print(f"\n===== Run33-E 试运行执行中画布反馈冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
