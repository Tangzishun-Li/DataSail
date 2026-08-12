#!/usr/bin/env python3
"""Run34-B E2E：桌面端后端地址可视化配置（AboutDialog 内「后端地址设置」区块）

覆盖：
- Web 端（无 __TAURI__）：关于弹窗不渲染 run34b 卡片；setApiBase 优雅降级返回 false；
- 桌面端（注入 __TAURI__ mock）：卡片渲染；测试连接成功=绿字 / 失败=红字+详情 / 非法输入=红字；
  保存 → toast「需重启应用生效」+ mock 捕获 set_api_base 调用参数；测试失败后保存触发二次确认。
- 全程无 JS 报错。

自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5300）+ 前端
（vite dev :8050，--host 127.0.0.1），结束清理。端口可用 RUN34B_BPORT/FPORT 覆盖。
自管模式另需 frontend/node_modules（worktree 下可软链主树 node_modules）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run34b_backend_addr.py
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

from playwright.sync_api import sync_playwright

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

# 自管模式端口（可用环境变量覆盖，避免与并行 worker 的 5300/8050 冲突）
BPORT = int(os.environ.get("RUN34B_BPORT", "5300"))
FPORT = int(os.environ.get("RUN34B_FPORT", "8050"))

BASE = sys.argv[1] if len(sys.argv) > 1 else f"http://127.0.0.1:{FPORT}"
API = sys.argv[2] if len(sys.argv) > 2 else f"http://127.0.0.1:{BPORT}"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run34b_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

PASSWORD = "admin123"
# O4 首登改密：前端拦截新旧密码相同，故改为独立新密码（与 Run33 同模式）
NEW_PWD = "Run34bPass2026"
JWT_SECRET = "run34b-secret-0123456789abcdef"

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
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}


# ---------- 自管模式：进程生命周期 ----------

def _port_busy(port: int) -> bool:
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        return bool(out.stdout.strip())
    except Exception:
        return False


def _kill_port(port: int):
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        for pid in out.stdout.split():
            try:
                os.killpg(int(pid), signal.SIGKILL)  # 进程组级击杀（npx 子进程树）
            except ProcessLookupError:
                pass
            except PermissionError:
                os.kill(int(pid), signal.SIGKILL)
    except Exception:
        pass


def _port_free(port: int, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=5)
            if not out.stdout.strip():
                return True
        except Exception:
            return True
        time.sleep(0.5)
    return False


def _start_servers() -> list[subprocess.Popen]:
    if _port_busy(BPORT) or _port_busy(FPORT):
        print(f"  FAIL 端口 {BPORT}/{FPORT} 被占用（{BPORT if _port_busy(BPORT) else FPORT}），拒绝启动")
        sys.exit(2)
    time.sleep(1)

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{META_DB}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    b_log = open(f"/tmp/run34b-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(BPORT), "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = f"http://127.0.0.1:{BPORT}"  # 前端直连本脚本后端（不经代理）
    f_log = open(f"/tmp/run34b-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", str(FPORT), "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run34b-backend-{os.getpid()}.log').read()[-800:]}")
    return [backend, frontend]


def _wait_ready(timeout: int = 150) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=3) as r:
                b_ok = r.status == 200
        except Exception:
            b_ok = False
        try:
            with urllib.request.urlopen(BASE + "/", timeout=3) as r:
                f_ok = r.status == 200
        except Exception:
            f_ok = False
        if b_ok and f_ok:
            return True
        time.sleep(1)
    return False


def _stop_servers(procs: list[subprocess.Popen]):
    for p in procs:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except Exception:
            pass
    time.sleep(2)
    for p in procs:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except Exception:
            pass
    _kill_port(BPORT)
    _kill_port(FPORT)
    _port_free(BPORT)
    _port_free(FPORT)


def _db_cleanup():
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm"):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


# ---------- 冒烟主体 ----------

# 桌面端 mock：__TAURI__.core.invoke —— get_api_base 指向自管后端（模拟桌面端连可用后端），
# set_api_base 记录调用参数（模拟写盘成功），便于断言前端传参与成功路径。
TAURI_MOCK_JS = f"""
window.__setApiBaseCalls = [];
window.__TAURI__ = {{
  core: {{
    invoke: async (cmd, args) => {{
      if (cmd === 'get_api_base') return 'http://127.0.0.1:{BPORT}';
      if (cmd === 'set_api_base') {{ window.__setApiBaseCalls.push(args); return undefined; }}
      throw new Error('unknown cmd: ' + cmd);
    }}
  }}
}};
"""


def main() -> int:
    procs: list[subprocess.Popen] = []
    if SELF_MANAGED:
        print(f"== Run34-B 自管模式：隔离库 {META_DB}，启动 {BPORT}/{FPORT} ==")
        if not os.path.exists(os.path.join(WORKTREE, "frontend", "node_modules")):
            print("  FAIL frontend/node_modules 缺失（自管模式需要；可软链主树 node_modules）")
            return 1
        procs = _start_servers()
        if not _wait_ready():
            print("  FAIL 服务健康检查超时（后端/api/health 或前端 / 未就绪）")
            _stop_servers(procs)
            return 1
        print("  INFO 后端 + 前端就绪")
    else:
        print(f"== Run34-B 外部模式：{BASE} / {API} / {META_DB} ==")

    try:
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()

            def new_page(init_script: str | None = None):
                ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                if init_script:
                    ctx.add_init_script(init_script)
                page = ctx.new_page()
                page.set_default_timeout(90000)
                page.set_default_navigation_timeout(180000)
                page.on(
                    "console",
                    lambda m: js_errors.append(m.text)
                    if m.type == "error" and "Failed to load resource" not in m.text
                    else None,
                )
                page.on("pageerror", lambda e: page_errors.append(str(e)))
                return page

            def goto(page, url: str):
                for attempt in (1, 2):
                    try:
                        page.goto(url, timeout=120000, wait_until="domcontentloaded")
                        return
                    except Exception as e:
                        print(f"  [goto] attempt {attempt} failed: {str(e)[:120]}")
                        page.wait_for_timeout(5000)
                raise RuntimeError(f"goto {url} failed twice")

            def ui_login(page, password: str = NEW_PWD):
                goto(page, BASE + "/#/login")
                page.wait_for_selector("button:has-text('登录')", timeout=60000)
                page.wait_for_selector("input[type=password]", timeout=10000)
                page.fill("input:not([type=password])", "admin")
                page.fill("input[type=password]", password)
                page.click("button:has-text('登录')")
                page.wait_for_url("**/#/dashboard", timeout=30000)

            def open_about(page):
                page.click("button[title='版本信息与更新检查']")
                page.wait_for_selector("text=关于 DataSail 数帆", timeout=20000)

            # ---------- 0) O4 首登改密（UI 内完成，清标志后供两个场景复用） ----------
            page0 = new_page()
            goto(page0, BASE + "/#/login")
            page0.wait_for_selector("button:has-text('登录')", timeout=60000)
            page0.wait_for_selector("input[type=password]", timeout=10000)
            page0.fill("input:not([type=password])", "admin")
            page0.fill("input[type=password]", PASSWORD)
            page0.click("button:has-text('登录')")
            page0.wait_for_url("**/#/settings**", timeout=30000)
            page0.wait_for_selector("[data-testid=banner-must-change-password]", timeout=30000)
            page0.fill("input[placeholder='请输入当前密码']", PASSWORD)
            page0.fill("input[placeholder='设置新密码']", NEW_PWD)
            page0.fill("input[placeholder='再次输入新密码']", NEW_PWD)
            page0.click("button:has-text('修改密码')")
            page0.wait_for_selector("text=密码已修改", timeout=20000)
            page0.wait_for_selector("[data-testid=banner-must-change-password]", state="detached", timeout=20000)
            page0.close()
            check("O4 改密成功、横幅消失", True)

            # ---------- 1) Web 端（无 Tauri）：设置项不渲染 + setApiBase 优雅降级 false ----------
            pw = new_page()
            ui_login(pw)
            open_about(pw)
            card_count = pw.locator("[data-testid=run34b-backend-addr-card]").count()
            check("Web 端关于弹窗不渲染后端地址设置卡", card_count == 0, f"count={card_count}")
            degraded = pw.evaluate(
                "async () => { const m = await import('/src/api/client.ts'); "
                "return await m.setApiBase('http://127.0.0.1:9'); }"
            )
            check("Web 端 setApiBase 优雅降级返回 false", degraded is False, f"got={degraded}")
            pw.close()

            # ---------- 2) 桌面端（mock Tauri）：卡片渲染 + 测试连接绿/红 + 保存 ----------
            pd = new_page(init_script=TAURI_MOCK_JS)
            ui_login(pd)
            open_about(pd)
            card = pd.locator("[data-testid=run34b-backend-addr-card]")
            check("桌面端关于弹窗渲染后端地址设置卡", card.count() == 1)
            check("当前生效地址展示为 mock 后端地址", "127.0.0.1:%d" % BPORT in card.inner_text())

            # 2a) 测试连接成功（自管后端可达）→ 绿字
            pd.fill("[data-testid=run34b-backend-addr-input]", f"http://127.0.0.1:{BPORT}/")
            pd.click("[data-testid=run34b-test-btn]")
            pd.wait_for_selector("[data-testid=run34b-test-status]:has-text('连接成功')", timeout=15000)
            st = pd.locator("[data-testid=run34b-test-status]")
            cls = st.get_attribute("class") or ""
            check("测试连接成功显示绿色状态", "text-[var(--text-ok)]" in cls, cls[:80])

            # 2b) 测试连接失败（无服务端口，拒绝连接）→ 红字 + 详情
            pd.fill("[data-testid=run34b-backend-addr-input]", "http://127.0.0.1:59999")
            pd.click("[data-testid=run34b-test-btn]")
            pd.wait_for_selector("[data-testid=run34b-test-status]:has-text('连接失败')", timeout=15000)
            cls = pd.locator("[data-testid=run34b-test-status]").get_attribute("class") or ""
            detail = pd.locator("[data-testid=run34b-test-status]").inner_text()
            check("测试连接失败显示红色状态", "text-red-500" in cls, cls[:80])
            check("测试连接失败带错误详情", "无法访问该地址" in detail, detail[:80])

            # 2c) 非法输入（无 scheme）→ 红字（前端即时校验）
            pd.fill("[data-testid=run34b-backend-addr-input]", "127.0.0.1:8000")
            pd.click("[data-testid=run34b-test-btn]")
            pd.wait_for_selector("[data-testid=run34b-test-status]:has-text('http:// 或 https://')", timeout=10000)
            check("非法地址即时校验红字提示", True)

            # 2d) 测试失败后保存 → 二次确认（dialog 接受）→ toast 重启生效 + mock 收到调用
            dialogs: list[str] = []

            def on_dialog(d):
                dialogs.append(d.message)
                d.accept()

            pd.on("dialog", on_dialog)
            pd.fill("[data-testid=run34b-backend-addr-input]", "http://127.0.0.1:59999")
            pd.click("[data-testid=run34b-test-btn]")
            pd.wait_for_selector("[data-testid=run34b-test-status]:has-text('连接失败')", timeout=15000)
            pd.click("[data-testid=run34b-save-btn]")
            pd.wait_for_selector("text=后端地址已保存，重启应用后生效", timeout=15000)
            check("测试失败保存触发二次确认", any("连接测试未通过" in m for m in dialogs), str(dialogs))
            calls = pd.evaluate("() => window.__setApiBaseCalls")
            check("set_api_base 收到规范化地址（尾部 / 已去）", calls == [{"base": "http://127.0.0.1:59999"}], str(calls))
            check("保存后显示『已保存，重启应用后生效』提示", pd.locator("text=已保存，重启应用后生效").count() >= 1)

            # 2e) 正常保存路径（无二次确认）：连得上的地址直接保存
            dialogs.clear()
            pd.fill("[data-testid=run34b-backend-addr-input]", f"http://127.0.0.1:{BPORT}")
            pd.click("[data-testid=run34b-save-btn]")
            pd.wait_for_timeout(600)
            check("可达地址保存不弹二次确认", len(dialogs) == 0, str(dialogs))
            calls = pd.evaluate("() => window.__setApiBaseCalls")
            check("正常保存调用 set_api_base", calls[-1] == {"base": f"http://127.0.0.1:{BPORT}"}, str(calls))
            pd.close()

        check("无 JS 报错", len(js_errors) == 0 and len(page_errors) == 0,
              f"console={js_errors[:2]} pageerror={page_errors[:2]}")
    finally:
        _db_cleanup()
        if SELF_MANAGED:
            _stop_servers(procs)

    ok = len(failed) == 0
    print(f"\nRun34-B 结果: {len(passed)} passed, {len(failed)} failed")
    for name in failed:
        print(f"  FAILED: {name}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
