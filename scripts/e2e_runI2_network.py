#!/usr/bin/env python3
"""I2 前端请求层健壮性冒烟：超时 / 断网 / 5xx 统一 toast + GET 重试 1 次 + POST 不重试 + 0 JS 错误

架构：故障注入代理 e2e_i2_failproxy.py 监听 9999，默认转发 8000 真后端；vite dev(5175) 以
VITE_PROXY_TARGET=http://127.0.0.1:9999 启动（前端 /api 请求先过代理，可按 path/method 注入
500 / 挂起 / 断连并记录请求日志）。另起一个 vite(5176) 以 VITE_API_BASE=http://127.0.0.1:9001
（无服务端口）驱动「真·网络层断连」场景（连接拒绝 → TypeError → 网络连接失败）。

覆盖（验收标准逐条）：
1) GET /api/flows 注入 500 → toast「服务异常(500)」+ 列表失败态；点重试后代理日志精确 +2（GET 重试 1 次）
2) GET /api/flows 注入挂起 → 15s 超时 toast「请求超时，请稍后重试」；日志精确 +2（每轮尝试独立超时）
3) 停掉代理（后端不可达 → vite 代理 502）→ toast「服务异常(502)」；停后端场景有统一提示且 0 JS error
4) VITE_API_BASE 指向无服务端口（真·断网，连接拒绝 TypeError）→ toast「网络连接失败」
5) POST /api/auth/login 注入 500 → 登录失败且页面提示「服务异常(500)」；日志 POST 精确 +1（非 GET 不重试）
6) 正常模式登录 → /dashboard 渲染；恢复正常后 /flows 可用；全程 0 JS 错误；无数据残留

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runI2_network.py
前置: 后端(8000) 已启动；本脚本自起 failproxy(9999) 与两个 vite(5175/5176)。
"""
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5175"
BASE_DEAD = "http://127.0.0.1:5176"  # apiBase 指向无服务端口（真·断网）
PROXY = "http://127.0.0.1:9999"
DEAD_API = "http://127.0.0.1:9001"
LOG = "/tmp/i2_failproxy_log.json"
FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")
VITE_BIN = os.path.join(FRONTEND_DIR, "node_modules", "vite", "bin", "vite.js")

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def ctl(mode: str, paths: list[str] | None = None, methods: list[str] | None = None, reset: bool = False):
    body = json.dumps({"mode": mode, "paths": paths or [], "methods": methods or [], "reset": reset}).encode()
    req = urllib.request.Request(PROXY + "/__ctl", data=body, method="POST")
    urllib.request.urlopen(req, timeout=5)


def log_hits(method: str, path: str):
    for _ in range(5):  # 容错：写者原子替换期间可能读到旧文件，重试
        try:
            with open(LOG) as f:
                return [h for h in json.load(f) if h["method"] == method and h["path"] == path]
        except (FileNotFoundError, json.JSONDecodeError):
            time.sleep(0.2)
    return []


def start(cmd: list[str], label: str, env: dict | None = None, cwd: str | None = None) -> subprocess.Popen:
    logf = open(f"/tmp/i2_{label}.log", "w")
    # start_new_session：独立进程组，finally 里 killpg 才能连子进程一起回收（npx 包装会漏掉 node 子进程）
    proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, env=env, cwd=cwd, start_new_session=True)
    print(f"  [start] {label} pid={proc.pid} -> /tmp/i2_{label}.log")
    return proc


def stop(proc: subprocess.Popen):
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        proc.wait(timeout=5)
    except Exception:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            pass


def wait_ready(url: str, proc: subprocess.Popen, label: str) -> bool:
    for _ in range(60):
        if proc.poll() is not None:
            check(f"{label} 进程存活", False, "进程提前退出，见 /tmp/i2_*.log")
            return False
        try:
            urllib.request.urlopen(url, timeout=2)
            return True
        except Exception:
            time.sleep(1)
    check(f"{label} 就绪", False)
    return False


def main():
    if os.path.exists(LOG):
        os.remove(LOG)

    # ============ 0. 起故障代理 + vite(5175, 代理指向 failproxy) + vite(5176, apiBase 指向死端口) ============
    proxy_proc = start(
        [sys.executable, os.path.join(os.path.dirname(__file__), "e2e_i2_failproxy.py"), "9999", "http://127.0.0.1:8000", LOG],
        "failproxy",
    )
    time.sleep(1)
    vite_proc = start(
        ["node", VITE_BIN, "--host", "127.0.0.1", "--port", "5175", "--strictPort"],
        "vite",
        env={**os.environ, "VITE_PROXY_TARGET": "http://127.0.0.1:9999"},
        cwd=FRONTEND_DIR,
    )
    vite_dead_proc = start(
        ["node", VITE_BIN, "--host", "127.0.0.1", "--port", "5176", "--strictPort"],
        "vite_dead",
        env={**os.environ, "VITE_API_BASE": DEAD_API},
        cwd=FRONTEND_DIR,
    )
    procs = [proxy_proc, vite_proc, vite_dead_proc]
    try:
        if not wait_ready(BASE + "/", vite_proc, "vite(5175)"):
            sys.exit(1)
        if not wait_ready(BASE_DEAD + "/", vite_dead_proc, "vite(5176)"):
            sys.exit(1)

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            # 故障注入场景下浏览器会为预期的 500/502 响应输出 "Failed to load resource" 控制台日志
            # （这是注入本身，不是 JS 错误）；真实 JS 错误以 pageerror + 其余 console error 为准
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # ============ 1. 正常模式：登录 → /dashboard（全链路经代理转发） ============
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.wait_for_selector('[data-testid="dashboard-page"]', timeout=10000)
            check("正常模式：登录成功落地 /dashboard", "#/dashboard" in page.url)
            check("正常模式：代理已转发请求（日志非空）", len(log_hits("GET", "/api/auth/me")) >= 1)

            # ============ 2. GET 注入 500：统一 toast「服务异常(500)」+ 重试 1 次（点击驱动，精确计数） ============
            ctl("500", paths=["/api/flows"], methods=["GET"])
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("text=服务异常(500)", timeout=10000)
            check("GET 500 → toast「服务异常(500)」", page.locator("text=服务异常(500)").count() >= 1)
            page.wait_for_selector('[data-testid="load-error"]', timeout=5000)
            check("GET 500 → 列表失败态(load-error)", page.locator('[data-testid="load-error"]').count() == 1)
            before = len(log_hits("GET", "/api/flows"))
            page.click('[data-testid="retry-btn"]')
            page.wait_for_timeout(2500)  # 重试 500 + 退避 500ms 落定
            after = log_hits("GET", "/api/flows")
            check("GET 失败重试 1 次（点击重试后日志精确 +2）", len(after) - before == 2, f"+{len(after) - before}")

            # ============ 3. GET 注入挂起：15s 超时 toast + 每轮尝试独立超时（精确 +2） ============
            ctl("hang", paths=["/api/flows"], methods=["GET"])
            before = len(log_hits("GET", "/api/flows"))
            page.click('[data-testid="retry-btn"]')
            page.wait_for_selector("text=请求超时，请稍后重试", timeout=45000)
            check("GET 挂起 → toast「请求超时，请稍后重试」", page.locator("text=请求超时，请稍后重试").count() >= 1)
            after = log_hits("GET", "/api/flows")
            check("超时场景同样重试 1 次（日志精确 +2）", len(after) - before == 2, f"+{len(after) - before}")

            # ============ 4. 停代理（后端不可达 → vite 代理 502）：统一 5xx 提示 ============
            stop(proxy_proc)
            page.reload()  # 已在 /#/flows：goto 同 URL 是 same-document 导航不重载，必须 reload
            page.wait_for_selector("text=服务异常(502)", timeout=15000)
            check("停后端 → toast「服务异常(502)」", page.locator("text=服务异常(502)").count() >= 1)
            check("停后端 → 失败态含统一文案", "服务异常(502)" in (page.locator('[data-testid="load-error"]').inner_text() if page.locator('[data-testid="load-error"]').count() else ""))

            # ============ 5. 真·断网：apiBase 指向无服务端口（连接拒绝 TypeError）→ 「网络连接失败」 ============
            ctx2 = browser.new_context(viewport={"width": 1440, "height": 900})
            page2 = ctx2.new_page()
            page2.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page2.on("pageerror", lambda e: page_errors.append(str(e)))
            page2.goto(BASE_DEAD + "/#/login")
            page2.wait_for_selector("input[type=password]", timeout=10000)
            # 种子登录态：token 来自真后端（场景 1 登录所得），绕过后端不可达时的登录步骤，直达 /flows 触发列表加载
            real_token = page.evaluate("localStorage.getItem('datasail_token') || ''")
            page2.evaluate(
                """(t) => {
                    localStorage.setItem('datasail_token', t);
                    localStorage.setItem('datasail_me', JSON.stringify({id: 1, username: 'admin', is_admin: true}));
                }""",
                real_token,
            )
            page2.goto(BASE_DEAD + "/#/flows")
            page2.wait_for_selector("text=网络连接失败", timeout=15000)
            check("真·断网（连接拒绝）→ toast「网络连接失败」", page2.locator("text=网络连接失败").count() >= 1)
            ctx2.close()

            # ============ 6. 重启代理：POST 注入 500 → 不重试（精确 +1） ============
            proxy_proc = start(
                [sys.executable, os.path.join(os.path.dirname(__file__), "e2e_i2_failproxy.py"), "9999", "http://127.0.0.1:8000", LOG],
                "failproxy2",
            )
            procs[0] = proxy_proc
            time.sleep(1)
            # 重启后先 reset 清空旧进程残留日志，保证 before=0 计数基准干净
            ctl("500", paths=["/api/auth/login"], methods=["POST"], reset=True)
            before = len(log_hits("POST", "/api/auth/login"))
            ctx3 = browser.new_context(viewport={"width": 1440, "height": 900})
            page3 = ctx3.new_page()
            page3.goto(BASE + "/#/login")
            page3.wait_for_selector("input[type=password]", timeout=10000)
            page3.locator("input:not([type=password])").fill("admin")
            page3.locator("input[type=password]").fill("admin123")
            page3.click("button[type=submit], button:has-text('登录')")
            page3.wait_for_selector("text=服务异常(500)", timeout=10000)
            check("POST 500 → 登录失败且提示「服务异常(500)」", page3.locator("text=服务异常(500)").count() >= 1)
            after = log_hits("POST", "/api/auth/login")
            check("POST 不重试（日志精确 +1）", len(after) - before == 1, f"+{len(after) - before}")
            ctx3.close()

            # ============ 7. 恢复正常模式：应用仍可用 + 0 JS 错误 ============
            ctl("normal")
            page.reload()  # 同上：同 URL 需 reload 触发真实重载
            page.wait_for_selector("text=新建流程", timeout=10000)
            check("恢复正常模式：/flows 可用", "新建流程" in page.locator("body").inner_text())
            page.wait_for_timeout(500)
            check("全程 0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
            check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))

            browser.close()
    finally:
        for proc in procs:
            stop(proc)

    print(f"\n结果：{len(passed)} 通过 / {len(failed)} 失败")
    if failed:
        print("失败项：", "；".join(failed))
        sys.exit(1)
    print("I2 请求层健壮性冒烟全部通过 ✓")


if __name__ == "__main__":
    main()
