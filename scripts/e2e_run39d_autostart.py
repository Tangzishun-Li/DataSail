#!/usr/bin/env python3
"""Run39-D E2E：桌面端开机自启开关（AboutDialog「开机自启」Toggle，Tauri autostart 桥接）

覆盖（验收标准）：
- Web 端（无 __TAURI__）：关于弹窗不渲染 run39d 卡片；getAutostart/setAutostart 优雅降级返回 null；
- 桌面端（注入 __TAURI__ mock）：卡片渲染；get_autostart 无参调用形状正确；进入时加载态
  （开关禁用 + 「正在读取当前状态…」）→ 就绪后展示真实状态；切换 → set_autostart 收到
  {enabled: bool} 参数形状、开关随回读状态对齐 + 成功 toast；切换失败 → toast 报错 + 开关回滚；
  状态读取失败 → toast + 开关禁用（重新打开可重试）。
- 全程无 JS 报错。（Rust 侧 launchd/注册表副作用真机不验，仅验桥接参数形状。）

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run39d_autostart.py
自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5314）+ 前端
（vite dev :8064，--host 127.0.0.1），结束清理。端口可用 RUN39D_BPORT/FPORT 覆盖。
自管模式另需 frontend/node_modules（worktree 下可软链主树 node_modules）。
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

BPORT = int(os.environ.get("RUN39D_BPORT", "5314"))
FPORT = int(os.environ.get("RUN39D_FPORT", "8064"))

BASE = f"http://127.0.0.1:{FPORT}"
API = f"http://127.0.0.1:{BPORT}"
META_DB = f"/tmp/datasail_run39d_{int(time.time())}.db"

PASSWORD = "admin123"
NEW_PWD = "Run39dPass2026"
JWT_SECRET = "run39d-secret-0123456789abcdef"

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
                os.killpg(int(pid), signal.SIGKILL)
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
    b_log = open(f"/tmp/run39d-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(BPORT), "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = API
    f_log = open(f"/tmp/run39d-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", str(FPORT), "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run39d-backend-{os.getpid()}.log').read()[-800:]}")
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


# ---------- 桌面端 mock：__TAURI__.core.invoke ----------
# get_autostart 记录调用形状（应无参数）；set_autostart 记录 {enabled} 并模拟持久化回读。
# 行为开关：__taGetDelay=进入加载态延迟；__taMode=failGet/failSet 注入失败。
TAURI_MOCK_JS = f"""
window.__taCalls = [];
window.__taMode = 'ok';
window.__taGetDelay = 0;
window.__taAutostart = false;
window.__TAURI__ = {{
  core: {{
    invoke: async (cmd, args) => {{
      if (cmd === 'get_api_base') return '{API}';
      if (cmd === 'get_autostart') {{
        window.__taCalls.push({{ cmd, args: args === undefined ? null : args }});
        if (window.__taGetDelay) await new Promise(r => setTimeout(r, window.__taGetDelay));
        if (window.__taMode === 'failGet') throw new Error('mock 读取开机自启状态失败');
        return window.__taAutostart;
      }}
      if (cmd === 'set_autostart') {{
        window.__taCalls.push({{ cmd, args: args === undefined ? null : args }});
        if (window.__taMode === 'failSet') throw new Error('mock 写入开机自启失败');
        window.__taAutostart = args.enabled;
        return window.__taAutostart;
      }}
      throw new Error('unknown cmd: ' + cmd);
    }}
  }}
}};
"""


def main() -> int:
    procs: list[subprocess.Popen] = []
    print(f"== Run39-D 自管模式：隔离库 {META_DB}，启动 {BPORT}/{FPORT} ==")
    if not os.path.exists(os.path.join(WORKTREE, "frontend", "node_modules")):
        print("  FAIL frontend/node_modules 缺失（自管模式需要；可软链主树 node_modules）")
        return 1
    procs = _start_servers()
    if not _wait_ready():
        print("  FAIL 服务健康检查超时（后端/api/health 或前端 / 未就绪）")
        _stop_servers(procs)
        return 1
    print("  INFO 后端 + 前端就绪")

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

            def close_about(page):
                page.click("button:has-text('关闭')")
                page.wait_for_selector("text=关于 DataSail 数帆", state="detached", timeout=20000)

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

            # ---------- 1) Web 端（无 Tauri）：run39d 卡片不渲染 + 桥接降级 null ----------
            pw = new_page()
            ui_login(pw)
            open_about(pw)
            card_count = pw.locator("[data-testid=run39d-autostart-card]").count()
            check("Web 端关于弹窗不渲染开机自启卡片", card_count == 0, f"count={card_count}")
            degraded = pw.evaluate(
                """async () => {
                  const m = await import('/src/api/client.ts');
                  const g = await m.getAutostart();
                  const s = await m.setAutostart(true);
                  return { g, s };
                }"""
            )
            check(
                "Web 端 getAutostart/setAutostart 优雅降级返回 null",
                degraded == {"g": None, "s": None},
                str(degraded),
            )
            pw.close()

            # ---------- 2) 桌面端（mock Tauri）：卡片渲染 + 加载态 + 切换 + 失败回滚 ----------
            pd = new_page(init_script=TAURI_MOCK_JS)
            ui_login(pd)
            open_about(pd)
            card = pd.locator("[data-testid=run39d-autostart-card]")
            check("桌面端关于弹窗渲染开机自启卡片", card.count() == 1)
            toggle = pd.locator("[data-testid=run39d-autostart-toggle] [role=switch]")
            check("开机自启开关渲染且初始为关", toggle.count() == 1 and toggle.get_attribute("aria-checked") == "false")

            # 2a) get_autostart 调用形状：无参数；返回 false → 文案为未启用
            # （dev 下 React StrictMode 会双调用挂载 effect，读操作幂等无害，断言 ≥1 次且均为无参）
            pd.wait_for_selector("text=当前未启用开机自启", timeout=15000)
            calls = pd.evaluate("() => window.__taCalls")
            get_calls = [c for c in calls if c["cmd"] == "get_autostart"]
            check(
                "get_autostart 以无参形状调用并返回 false",
                len(get_calls) >= 1 and all(c["args"] is None for c in get_calls),
                str(get_calls),
            )
            check("开关可用（非加载/失败态）", toggle.get_attribute("aria-disabled") != "true")

            # 2b) 进入加载态：延迟 get_autostart → 开关禁用 + 「正在读取当前状态…」
            pd.evaluate("() => { window.__taGetDelay = 800; window.__taCalls = []; }")
            close_about(pd)
            open_about(pd)
            pd.wait_for_selector("text=正在读取当前状态…", timeout=10000)
            check("加载态开关禁用", toggle.get_attribute("aria-disabled") == "true")
            pd.wait_for_selector("text=当前未启用开机自启", timeout=15000)
            check("加载完成后展示真实状态（未启用）", toggle.get_attribute("aria-checked") == "false")
            pd.evaluate("() => { window.__taGetDelay = 0; }")

            # 2c) 开启：点击开关 → set_autostart 收到 {enabled: true} → 开关随回读状态对齐 + 成功 toast
            pd.click("[data-testid=run39d-autostart-toggle] [role=switch]")
            pd.wait_for_selector("text=已开启开机自启", timeout=15000)
            calls = pd.evaluate("() => window.__taCalls")
            set_calls = [c for c in calls if c["cmd"] == "set_autostart"]
            check(
                "set_autostart 收到 {enabled: true} 参数形状",
                len(set_calls) == 1 and set_calls[0]["args"] == {"enabled": True},
                str(set_calls),
            )
            check("开启后开关为开", toggle.get_attribute("aria-checked") == "true")
            pd.wait_for_selector("text=登录系统后自动启动 DataSail", timeout=10000)
            check("开启后说明文案更新", True)

            # 2d) 切换失败：set_autostart reject → toast 报错 + 开关回滚（仍为开）
            pd.evaluate("() => { window.__taMode = 'failSet'; window.__taCalls = []; }")
            pd.click("[data-testid=run39d-autostart-toggle] [role=switch]")
            pd.wait_for_selector("text=mock 写入开机自启失败", timeout=15000)
            calls = pd.evaluate("() => window.__taCalls")
            set_calls = [c for c in calls if c["cmd"] == "set_autostart"]
            check("失败路径 set_autostart 收到 {enabled: false}", set_calls[-1]["args"] == {"enabled": False}, str(set_calls))
            check("切换失败开关回滚为开", toggle.get_attribute("aria-checked") == "true")
            pd.evaluate("() => { window.__taMode = 'ok'; }")

            # 2e) 状态读取失败：get_autostart reject → toast + 开关禁用 + 失败文案
            pd.evaluate("() => { window.__taMode = 'failGet'; window.__taCalls = []; }")
            close_about(pd)
            open_about(pd)
            pd.wait_for_selector("text=mock 读取开机自启状态失败", timeout=15000)
            pd.wait_for_selector("text=读取状态失败，开关已禁用", timeout=10000)
            check("读取失败开关禁用", toggle.get_attribute("aria-disabled") == "true")
            pd.close()

        check("无 JS 报错", len(js_errors) == 0 and len(page_errors) == 0,
              f"console={js_errors[:2]} pageerror={page_errors[:2]}")
    finally:
        _db_cleanup()
        _stop_servers(procs)

    ok = len(failed) == 0
    print(f"\nRun39-D 结果: {len(passed)} passed, {len(failed)} failed")
    for name in failed:
        print(f"  FAILED: {name}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
