#!/usr/bin/env python3
"""Run56-E 冒烟：运行详情节点「定位」→ 编辑器画布居中高亮（查完直接改）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5386/8136，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run56-E 验收）：
1) Webhook 触发运行 → node_outputs 落库（n1/n2 两节点摘要）；
2) 监控页运行详情抽屉「节点结果」区每行出现「定位」按钮（node-locate-n1/n2）；
3) 点「定位」→ 跳转编辑器 /flows/:id?focus=n1 → 画布加载后 n1 节点自动选中高亮
   （.react-flow__node[data-id=n1].selected）+ toast「已定位节点」；URL focus 参数处理完被清除；
4) 编辑器内重复触发：编辑器内打开运行详情 → 点「定位」→ 不重载页面（URL 无 focus 参数、无整页刷新）
   + 节点选中；
5) 无效 node_id（focus=nonexistent）→ toast 降级提示 + URL 参数清除 + 画布正常渲染（不白屏）；
6) 流程不可达（/flows/999999?focus=n1）→ LoadError「流程加载失败」+ toast，不白屏；
7) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm，并复核 5386/8136 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run56_e_smoke.py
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
API_PORT = int(os.environ.get("E2E56E_API_PORT", "5386"))
WEB_PORT = int(os.environ.get("E2E56E_WEB_PORT", "8136"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run56E 节点定位冒烟"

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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run56e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d56e-preview.config.ts"
    admin_token = ""
    flow_id = 0
    flow_prefix = f"Run56E冒烟-{stamp}"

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
        env["DATASAIL_JWT_SECRET"] = f"run56e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 登录 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200)
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"
        check("admin 登录成功", bool(admin_token))

        # ---------- 2. 造数据：双节点流程（constant → output）发布 + Webhook 触发 ----------
        rows = [{"id": i, "name": f"用户{i}", "city": "杭州" if i % 2 else "上海"} for i in range(1, 6)]
        dsl = {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["id", "name", "city"], "rows": rows}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, fl = http("/api/flows", "POST", {"name": flow_prefix, "description": "Run56E 冒烟", "dsl": dsl}, token=admin_token)
        assert st == 201, fl
        flow_id = fl["id"]
        st, _ = http(f"/api/flows/{flow_id}/publish", "POST", {}, token=admin_token)
        check("流程创建并发布", st == 200, f"flow_id={flow_id}")
        st, w = http(f"/api/flows/{flow_id}/webhook", "POST", {}, token=admin_token)
        assert st == 200, w
        st, _ = http(w["url"], "POST", {"page": 1})
        check("Webhook 触发运行成功", st == 200, f"status={st}")
        time.sleep(1.5)
        st, runs = http(f"/api/runs?flow_id={flow_id}&limit=1", token=admin_token)
        assert st == 200 and runs.get("items"), runs
        run_id = runs["items"][0]["id"]
        st, detail = http(f"/api/runs/{run_id}", token=admin_token)
        no = detail.get("node_outputs") or {}
        check("运行 node_outputs 含 n1/n2 摘要", "n1" in no and "n2" in no, f"run_id={run_id}")
        check("n1 摘要行数/字段正确", no.get("n1", {}).get("row_count") == 5 and len(no.get("n1", {}).get("schema", [])) == 3)

        # ---------- 3. UI：监控页抽屉定位按钮 + 跳转编辑器居中高亮 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            # 监控页：打开运行详情抽屉 → 节点结果区定位按钮
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector('[data-testid="recent-runs"] tbody tr', timeout=15000)
            page.locator(f'[data-testid="recent-runs"] tr:has-text("{flow_prefix}")').first.click(timeout=10000)
            page.wait_for_selector('[data-testid="run-detail-drawer"]', timeout=10000)
            page.wait_for_selector('[data-testid="run-node-results"]', timeout=10000)
            locate_n1 = page.locator('[data-testid="node-locate-n1"]')
            locate_n2 = page.locator('[data-testid="node-locate-n2"]')
            check("抽屉节点结果区出现「定位」按钮 n1", locate_n1.count() == 1)
            check("抽屉节点结果区出现「定位」按钮 n2", locate_n2.count() == 1)

            # 点 n1 定位 → 跳转编辑器 ?focus=n1
            locate_n1.click()
            page.wait_for_url(f"**/#/flows/{flow_id}?focus=n1", timeout=10000)
            check("点定位跳转编辑器并携带 ?focus=n1", True, page.url)
            # 画布加载 → 节点选中高亮 + toast
            page.wait_for_selector(f'.react-flow__node[data-id="n1"].selected', timeout=15000)
            check("画布节点 n1 自动选中高亮", page.locator(f'.react-flow__node[data-id="n1"].selected').count() == 1)
            page.wait_for_selector("text=已定位节点", timeout=8000)
            check("toast 提示「已定位节点」", page.locator("text=已定位节点").count() > 0)
            # URL 参数处理完被清除
            page.wait_for_function(
                "() => !window.location.hash.includes('focus=')", timeout=8000
            )
            check("URL focus 参数已清除（避免刷新重复触发）", "focus=" not in page.url, page.url)

            # ---------- 4. 编辑器内重复触发：不重载页面 ----------
            # 编辑器内打开调用记录 → 运行行 → 详情抽屉
            page.get_by_role("button", name="调用记录", exact=True).click()
            page.wait_for_selector("text=最近 50 次", timeout=10000)
            page.locator('[role="dialog"] tr:has-text("成功")').first.click(timeout=10000)
            page.wait_for_selector('[data-testid="run-detail-drawer"]', timeout=10000)
            page.wait_for_selector('[data-testid="node-locate-n1"]', timeout=10000)
            url_before = page.url
            page.locator('[data-testid="node-locate-n1"]').click()
            page.wait_for_timeout(1200)
            check("编辑器内点定位不重载（URL 无 focus 参数）", "focus=" not in page.url and page.url == url_before, f"{url_before} -> {page.url}")
            page.wait_for_selector(f'.react-flow__node[data-id="n1"].selected', timeout=10000)
            check("编辑器内定位后节点 n1 仍选中高亮", page.locator(f'.react-flow__node[data-id="n1"].selected').count() == 1)

            # ---------- 5. 无效 node_id 优雅降级 ----------
            page.goto(BASE + f"/#/flows/{flow_id}?focus=nonexistent")
            page.wait_for_selector(f'.react-flow__node[data-id="n1"]', timeout=15000)
            page.wait_for_selector("text=画布中不存在节点", timeout=8000)
            check("无效 node_id → toast 降级提示", page.locator("text=画布中不存在节点").count() > 0)
            page.wait_for_function("() => !window.location.hash.includes('focus=')", timeout=8000)
            check("无效 node_id → URL 参数已清除", "focus=" not in page.url, page.url)
            check("无效 node_id → 画布正常渲染（不白屏）", page.locator(f'.react-flow__node[data-id="n2"]').count() == 1)

            # ---------- 6. 流程不可达降级（不白屏） ----------
            page.goto(BASE + "/#/flows/999999?focus=n1")
            page.wait_for_selector("text=流程加载失败", timeout=15000)
            check("流程不可达 → LoadError「流程加载失败」显示（不白屏）",
                  page.locator("text=流程加载失败").count() > 0)
            check("流程不可达 → 画布区有重试按钮", page.get_by_role("button", name="重试").count() > 0)

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 7. 清理冒烟数据（UI/API 建的流程永久删除） ----------
        http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
        http(f"/api/flows/{flow_id}/permanent", "DELETE", token=admin_token)
        st, fls = http("/api/flows", token=admin_token)
        names = [f["name"] for f in fls]
        check("冒烟流程已清理（无 Run56E 前缀）", all(not n.startswith("Run56E") for n in names), str(names[:3]))

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        time.sleep(1)
        for pth in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
        ports_free = _ports_free()
        leftovers = [p for p in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg) if p.exists()]
        print(f"  清理复核：端口 {'空闲' if ports_free else '仍被占用!'} 临时文件残留 {[p.name for p in leftovers] or '无'}")
        if not ports_free or leftovers:
            print("  残留告警：清理不彻底，请人工检查")


if __name__ == "__main__":
    sys.exit(main())
