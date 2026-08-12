#!/usr/bin/env python3
"""Run J2 E2E 冒烟：发现新版本弹窗 + 一键前往下载（更新体验务实版）。

覆盖（全链路，本地 mock UPDATE_URL，不依赖 GitHub 网络）：
1) API：/api/meta/updates 返回 latest_version + release_notes + download_url（自托管 JSON 透传）；
2) API：同一 URL 换成 GitHub Releases 形态（tag_name）→ 502「缺少 latest_version」（按 URL 识别，防御错配）；
3) Web：关于弹窗 →「检查更新」发现新版本 v9.9.9 →「发现新版本」弹窗断言
   新版本号 / 当前版本 1.3.0 / 更新说明摘要 /「前往下载」按钮；
4) 点击「前往下载」→ Web 降级 window.open（注入钩子捕获 URL == download_url）；
5) 更新源切回当前版本 1.3.0 →「检查更新」Toast「已是最新」（无新版本行为与现状一致）；
6) 全程 0 JS error；结束清理（mock 线程 / 后端 / vite / 临时库）。

端口：mock / 后端 / vite 均取系统空闲端口（并行会话可能占用固定端口，撞端口会静默连到僵尸后端）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runJ2_updates.py
"""
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.sync_api import sync_playwright

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(REPO, "backend")
FRONTEND_DIR = os.path.join(REPO, "frontend")
VITE_BIN = os.path.join(FRONTEND_DIR, "node_modules", "vite", "bin", "vite.js")
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"


def free_port() -> int:
    """向系统要一个空闲端口（bind 0 后释放；并发会话撞端口的概率极低）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


MOCK_PORT = free_port()
API_PORT = free_port()
WEB_PORT = free_port()
MOCK_URL = f"http://127.0.0.1:{MOCK_PORT}/updates.json"
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    """带 3 次重试的 API 调用：网络异常与「上游瞬时失败」(502 检查更新失败) 重试；
    格式类 502/其他状态直接返回（负例断言依赖原样状态码）。"""
    last: Exception | None = None
    for attempt in range(3):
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
            code, detail = e.code, json.loads(e.read() or b"null").get("detail", "")
            if code == 502 and "检查更新失败" in str(detail):  # 高负载下 mock 线程饥饿导致的上游超时
                last = Exception(f"502 {detail}")
                time.sleep(2)
                continue
            return code, {"detail": detail}
        except Exception as exc:  # 超时/连接被拒等瞬时错误：重试
            last = exc
            time.sleep(2)
    raise last  # type: ignore[misc]


# ---------- 本地 mock 更新源：payload 可随时翻转（GitHub 不可达时的解析验证通道） ----------
mock_payload: dict = {}


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/updates.json":
            self.send_response(404)
            self.end_headers()
            return
        raw = json.dumps(mock_payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):  # 静默
        pass


def start_mock() -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", MOCK_PORT), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def start(cmd: list[str], label: str, env: dict | None = None, cwd: str | None = None) -> subprocess.Popen:
    logf = open(f"/tmp/j2_{label}.log", "w")
    proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, env=env, cwd=cwd, start_new_session=True)
    print(f"  [start] {label} pid={proc.pid} -> /tmp/j2_{label}.log")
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
    # 180s：并行 kanban 会话 + 僵尸进程较多时本机负载高，后端冷启动可能超过 60s
    for _ in range(180):
        if proc.poll() is not None:
            check(f"{label} 进程存活", False, "进程提前退出，见 /tmp/j2_*.log")
            return False
        try:
            urllib.request.urlopen(url, timeout=2)
            # 响应后再观察 1s：uvicorn 可能在 app 启动完成之后才 bind 失败退出
            #（端口被并行会话占用时会出现「响应正常但进程已死」的假就绪）
            time.sleep(1)
            if proc.poll() is not None:
                check(f"{label} 进程存活", False, "响应后进程退出（多半是端口被占用），见 /tmp/j2_*.log")
                return False
            return True
        except Exception:
            time.sleep(1)
    check(f"{label} 就绪", False)
    return False


def wait_vite_optimized(proc: subprocess.Popen) -> bool:
    """vite --force 冷启动会在首个页面请求后重新优化全部依赖（本机约 25s），
    期间模块请求 504「Outdated Optimize Dep」，页面会半残。轮询入口模块直到
    200（优化完成），再驱动浏览器。"""
    for _ in range(120):
        if proc.poll() is not None:
            check("vite 进程存活", False, "优化期间退出，见 /tmp/j2_vite.log")
            return False
        try:
            urllib.request.urlopen(BASE + "/src/main.tsx", timeout=5)
            time.sleep(1)
            return True
        except Exception:
            time.sleep(1)
    check("vite 依赖优化完成", False, "120s 超时，见 /tmp/j2_vite.log")
    return False


def main():
    stamp = str(int(time.time()))
    ext_db = f"/private/tmp/ds_j2_updates_{stamp}.db"
    mock_server = start_mock()
    # 初始更新源：新版本（自托管 JSON 形态，含 release_notes / download_url）
    mock_payload.update(
        {
            "latest_version": "9.9.9",
            "release_notes": "J2 冒烟更新说明\n- 发现新版本弹窗\n- 一键前往下载",
            "download_url": f"http://127.0.0.1:{MOCK_PORT}/download/DataSail-9.9.9.dmg",
        }
    )

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.update(
        {
            "DATASAIL_DATABASE_URL": f"sqlite:///{ext_db}",
            "DATASAIL_JWT_SECRET": "test-secret",
            "DATASAIL_UPDATE_URL": MOCK_URL,
        }
    )
    backend_proc = start(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT)],
        "backend",
        env=env,
        cwd=BACKEND_DIR,
    )
    vite_proc = start(
        ["node", VITE_BIN, "--host", "127.0.0.1", "--port", str(WEB_PORT), "--strictPort", "--force"],
        "vite",
        env={**os.environ, "VITE_PROXY_TARGET": API},
        cwd=FRONTEND_DIR,
    )
    try:
        if not wait_ready(API + "/api/meta", backend_proc, "backend") or not wait_ready(BASE + "/", vite_proc, "vite"):
            sys.exit(1)
        if not wait_vite_optimized(vite_proc):
            sys.exit(1)

        # 僵尸守卫：确认没有撞端口连到并行会话的僵尸后端——此刻 /api/meta/updates 必须
        # 由本脚本的后端（带 UPDATE_URL）应答 200，否则立即失败而不是静默连错进程
        probe_status, probe_body = api("/api/meta/updates")
        if probe_status != 200 or probe_body.get("latest_version") != "9.9.9":
            check("后端带 UPDATE_URL 启动（非僵尸）", False, f"收到 {probe_status} {probe_body.get('detail', '')}，疑似端口被并行会话占用")
            sys.exit(1)

        # ============ 1. API：自托管 JSON 透传 release_notes / download_url ============
        mock_payload.update(
            {
                "latest_version": "9.9.9",
                "release_notes": "J2 冒烟更新说明\n- 发现新版本弹窗\n- 一键前往下载",
                "download_url": f"http://127.0.0.1:{MOCK_PORT}/download/DataSail-9.9.9.dmg",
            }
        )
        status, body = api("/api/meta/updates")
        check("API 返回新版本 9.9.9", status == 200 and body.get("latest_version") == "9.9.9", str(body.get("latest_version")))
        check("API 透传 release_notes", "J2 冒烟更新说明" in body.get("release_notes", ""))
        check("API 透传 download_url", body.get("download_url", "").endswith("DataSail-9.9.9.dmg"))

        # ============ 2. API：GitHub Releases 形态打到普通 URL → 按 URL 识别，502 防御 ============
        mock_payload.clear()
        mock_payload.update({"tag_name": "v9.9.9", "body": "github shape", "assets": []})
        status, body = api("/api/meta/updates")
        check("GitHub 形态错配普通 URL → 502 缺 latest_version", status == 502 and "latest_version" in body.get("detail", ""), f"{status} {body.get('detail', '')}")

        # 还原为自托管 JSON 形态（后续浏览器流程用）
        mock_payload.clear()
        mock_payload.update(
            {
                "latest_version": "9.9.9",
                "release_notes": "J2 冒烟更新说明\n- 发现新版本弹窗\n- 一键前往下载",
                "download_url": f"http://127.0.0.1:{MOCK_PORT}/download/DataSail-9.9.9.dmg",
            }
        )

        # ============ 3-5. 浏览器：发现新版本弹窗 + 前往下载 + 已是最新 Toast ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            # 本机并行 kanban 会话负载极高（load avg 可达 100+），所有等待都放宽
            ctx.set_default_timeout(90000)
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            # 登录 → 流程页（「关于」按钮在顶部导航）
            page.goto(BASE + "/#/login", wait_until="domcontentloaded")
            page.wait_for_selector("input[type=password]", timeout=60000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=60000)
            page.goto(BASE + "/#/flows", wait_until="domcontentloaded")
            page.wait_for_url("**/#/flows", timeout=60000)

            page.click("button:has-text('关于')")
            page.wait_for_selector("text=关于 DataSail 数帆", timeout=60000)

            # 发现新版本 → 弹窗（以更新弹窗独有的「新版本号」行作锚点；「发现新版本」字样
            # 也出现在关于弹窗底部的说明文案里，不能直接当锚点）
            page.click("button:has-text('检查更新')")
            page.wait_for_selector("text=新版本号", timeout=60000)
            # 更新弹窗嵌套渲染在关于弹窗内部：外层 .ds-modal-in 也会因后代文本匹配 has_text
            #（count==2），用 .last() 取最上层弹窗（更新弹窗本体）
            upd = page.locator(".ds-modal-in", has_text="新版本号").last
            check("发现新版本弹窗出现（叠加于关于弹窗之上）", page.locator(".ds-modal-in").count() == 2 and upd.count() == 1)
            check("弹窗展示新版本号 v9.9.9", upd.locator("text=9.9.9").count() >= 1)
            check("弹窗展示当前版本 1.3.0", upd.locator("text=1.3.0").count() >= 1)
            check("弹窗展示更新说明摘要", upd.locator("text=J2 冒烟更新说明").count() == 1)
            check("弹窗有「前往下载」按钮", upd.locator("button:has-text('前往下载')").count() == 1)

            # 点击「前往下载」→ Web 降级 window.open（钩子捕获 URL）
            page.evaluate(
                "() => { window.__opened = []; window.open = (u) => { window.__opened.push(u); return null; } }"
            )
            upd.locator("button:has-text('前往下载')").click()
            page.wait_for_timeout(300)
            opened = page.evaluate("() => window.__opened")
            check("前往下载 → window.open(download_url)", opened == [f"http://127.0.0.1:{MOCK_PORT}/download/DataSail-9.9.9.dmg"], str(opened))

            # 稍后再说 → 更新弹窗关闭，关于弹窗仍在
            upd.locator("button:has-text('稍后再说')").click()
            page.wait_for_timeout(300)
            check("稍后再说关闭更新弹窗", page.locator("text=新版本号").count() == 0)
            check("关于弹窗仍打开", page.locator("text=关于 DataSail 数帆").count() == 1)

            # 更新源切回当前版本 → Toast「已是最新」（无新版本行为与现状一致）
            mock_payload.clear()
            mock_payload.update({"latest_version": "1.3.0", "release_notes": "same"})
            page.click("button:has-text('检查更新')")
            page.wait_for_selector(".ds-toast-in:has-text('已是最新')", timeout=60000)
            check("无新版本 Toast「已是最新」", True)
            check("无新版本不弹窗", page.locator("text=新版本号").count() == 0)

            # 关闭关于弹窗 + 0 JS error（排除 favicon）
            page.click("button:has-text('关闭')")
            page.wait_for_timeout(200)
            check("关于弹窗可关闭", page.locator("text=关于 DataSail 数帆").count() == 0)
            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()

        # ============ 6. 清理 ============
        try:
            sqlite3.connect(ext_db).close()
            os.remove(ext_db)
        except OSError:
            pass
        print("  [cleanup] 临时库已删", ext_db)
    finally:
        stop(vite_proc)
        stop(backend_proc)
        mock_server.shutdown()

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
