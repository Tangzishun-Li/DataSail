#!/usr/bin/env python3
"""Run30-C E2E 冒烟：Cmd+K 全局检索「打开流程」全链路（全新隔离库 + O4 首登改密适配）。

覆盖（验收标准逐条，断言 >= 15）：
1) 全新库首登：admin/admin123 → must_change_password=true → UI 改密清标志（O4 适配）；
2) API 建 2 个流程（订单数据统计 / 客户流失分析，空画布 DSL）；
3) Cmd+K 打开全局面板 → 输入关键字「订单」→ 仅命中名称匹配的流程，
   条目展示「名称 + #id + 更新于 …」（截断适配面板宽度由样式保证）；
4) Enter 执行 → 跳转正确编辑器页（/#/flows/{id}，名称输入框回显）；
5) 编辑器内同样可用（面板全局）：输入 id「2」→ 命中 #2（id 匹配）→ 点击跳转；
6) 空关键字显示全部 + 最近打开置顶（kbd「最近」，localStorage 最多 5 条去重倒序）；
7) 懒加载 + 30s 缓存：两次打开面板 /api/flows 列表请求仅 1 次；
8) 无匹配显示空态文案；全程 0 JS error；结束清理端口（5300/8050）与临时隔离库。

用法（双模式）：
- 自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5300）+ 前端
  （vite dev :8050，VITE_API_BASE 直连后端），健康检查就绪后跑冒烟，结束自动清理；
- 外部模式：传入 [base_url] [api_url] [meta_db]，由 INTEG 驱动脚本接管服务生命周期。

前置: /Users/litz/codespace/DataSail/.venv/bin/python3（playwright + jwt + 后端依赖）；
自管模式另需 frontend/node_modules（worktree 下可软链主树 node_modules）。
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run30c_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run30cPass2026"
JWT_SECRET = "run30c-secret-0123456789abcdef"

FLOW1 = "订单数据统计"
FLOW2 = "客户流失分析"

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
    """轮询等待端口释放（lsof 无输出 = 已释放）。"""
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
    # 端口被占 → 退出码 2（不自杀他人进程，由 INTEG/人工清理）
    if _port_busy(5300) or _port_busy(8050):
        print(f"  FAIL 端口 5300/8050 被占用（{5300 if _port_busy(5300) else 8050}），拒绝启动")
        sys.exit(2)
    time.sleep(1)

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{META_DB}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    b_log = open(f"/tmp/run30c-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5300"  # 前端直连后端（不经代理）
    f_log = open(f"/tmp/run30c-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8050", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run30c-backend-{os.getpid()}.log').read()[-800:]}")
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
    _kill_port(5300)
    _kill_port(8050)
    _port_free(5300)
    _port_free(8050)


def _db_cleanup():
    """清理隔离库残留（幂等：INTEG 外部模式下由驱动脚本传库路径复用）。"""
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm"):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


# ---------- 冒烟主体 ----------

def main() -> int:
    procs: list[subprocess.Popen] = []
    if SELF_MANAGED:
        print(f"== Run30-C 自管模式：隔离库 {META_DB}，启动 5300/8050 ==")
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
        print(f"== Run30-C 外部模式：{BASE} / {API} / {META_DB} ==")

    try:
        # ---------- 0) 全新库首登（O4 改密适配前置） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        check("默认登录 200（全新库默认口令）", st == 200, str(st))
        check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)
        ui_token = login.get("access_token", "")

        # ---------- 1) 建 2 个流程（API，空画布 DSL） ----------
        st, f1 = http("/api/flows", "POST", {"name": FLOW1, "description": "Run30-C 冒烟流程一", "dsl": {"nodes": [], "edges": []}}, ui_token)
        check("API 建流程 1（订单数据统计）201", st == 201, str(st))
        st, f2 = http("/api/flows", "POST", {"name": FLOW2, "description": "Run30-C 冒烟流程二", "dsl": {"nodes": [], "edges": []}}, ui_token)
        check("API 建流程 2（客户流失分析）201", st == 201, str(st))
        f1_id, f2_id = f1.get("id"), f2.get("id")
        check("两个流程 id 相邻（1/2 递增）", f1_id == 1 and f2_id == 2, f"#{f1_id} #{f2_id}")

        js_errors: list[str] = []
        page_errors: list[str] = []
        # 仅统计面板开启窗口内发起的 /api/flows 列表请求（Dashboard 统计、编辑器子流程候选等
        # 页面自身请求是既有行为，与本卡无关，不纳入面板缓存断言）
        flow_list_reqs: list[str] = []
        palette_open = {"v": False}

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            # 与 W1/29 冒烟同口径：过滤浏览器级「Failed to load resource」网络噪声，真实 JS 错误全量计数
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on(
                "request",
                lambda r: flow_list_reqs.append(f"{r.url} @{page.url}")
                if palette_open["v"] and r.url.rstrip("/") == API + "/api/flows"
                else None,
            )

            # ---------- 2) O4 首登改密（UI 内完成，清标志后继续主流程） ----------
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", PASSWORD)
            page.click("button:has-text('登录')")
            page.wait_for_selector("[data-testid=banner-must-change-password]", timeout=30000)
            check("O4 首登跳转设置页安全 tab（强制改密横幅出现）", True, page.url)
            page.fill("input[placeholder='请输入当前密码']", PASSWORD)
            page.fill("input[placeholder='设置新密码']", NEW_PWD)
            page.fill("input[placeholder='再次输入新密码']", NEW_PWD)
            page.click("button:has-text('修改密码')")
            page.wait_for_selector("text=密码已修改", timeout=20000)
            page.wait_for_selector("[data-testid=banner-must-change-password]", state="detached", timeout=20000)
            check("O4 改密成功、横幅消失", True)

            # 改密后停留在设置页 → 显式进入工作台再开始面板流程
            page.goto(BASE + "/#/dashboard")
            page.wait_for_selector("[data-testid=dashboard-page]", timeout=30000)
            # 等 Dashboard 自身 flowApi.list（卡片统计）落定，避免计入面板归属窗口
            page.wait_for_timeout(1500)

            # ---------- 3) Cmd+K 全局面板：关键字命中 + 条目展示 ----------
            palette_open["v"] = True  # 面板归属窗口开始（仅统计本窗口内 /api/flows 请求）
            page.keyboard.press("Meta+k")
            page.wait_for_selector("[data-testid=cmd-palette-input]", timeout=10000)
            check("Cmd+K 打开全局面板（工作台内）", True)

            page.fill("[data-testid=cmd-palette-input]", "订单")
            page.wait_for_selector(f"[data-testid=cmd-palette-item]:has-text('{FLOW1}')", timeout=10000)
            items = page.locator("[data-testid=cmd-palette-item]").all_text_contents()
            check("输入「订单」→ 命中 订单数据统计", any(FLOW1 in t for t in items), str(items))
            check("输入「订单」→ 不命中 客户流失分析", not any(FLOW2 in t for t in items))
            hit = next(t for t in items if FLOW1 in t)
            check("条目展示 名称 + #id + 更新时间", f"#{f1_id} · 更新于" in hit, hit)

            # ---------- 4) Enter → 跳转正确编辑器页 ----------
            page.keyboard.press("Enter")
            palette_open["v"] = False  # 面板同步关闭（编辑器自身请求不计入归属窗口）
            page.wait_for_selector("input[placeholder='流程名称']", timeout=30000)
            check("Enter → 跳转编辑器页 URL", f"/#/flows/{f1_id}" in page.url, page.url)
            # 路由复用同组件实例，名称回显在流程 fetch 落定后才更新 → 等值而非等元素
            page.wait_for_function(
                f"() => document.querySelector('input[placeholder=\"流程名称\"]')?.value === {json.dumps(FLOW1)}",
                timeout=30000,
            )
            name_val = page.input_value("input[placeholder='流程名称']")
            check("编辑器名称输入框回显正确流程", name_val == FLOW1, name_val)
            c1 = len(flow_list_reqs)
            check("首次打开面板触发流程列表加载（dev StrictMode 双跑 ≤2 次）", 1 <= c1 <= 2, f"+{c1}")
            # 等编辑器自身 flowApi.list（B5 子流程候选）落定，避免计入下一归属窗口
            page.wait_for_timeout(1500)

            # ---------- 5) 编辑器内同样可用：id 匹配 + 点击跳转 ----------
            palette_open["v"] = True
            page.keyboard.press("Meta+k")
            page.wait_for_selector("[data-testid=cmd-palette-input]", timeout=10000)
            page.fill("[data-testid=cmd-palette-input]", str(f2_id))
            page.wait_for_selector(f"[data-testid=cmd-palette-item]:has-text('{FLOW2}')", timeout=10000)
            items2 = page.locator("[data-testid=cmd-palette-item]").all_text_contents()
            check("编辑器内 Cmd+K 可用", True, page.url)
            check("输入 id「2」→ 命中 #2（id 匹配）", any(FLOW2 in t and f"#{f2_id}" in t for t in items2), str(items2))
            check("30s 缓存：第 2 次打开面板不再请求 /api/flows", len(flow_list_reqs) == c1, f"+{len(flow_list_reqs) - c1}")
            # 点击而非 Enter
            page.locator(f"[data-testid=cmd-palette-item]:has-text('{FLOW2}')").first.click()
            palette_open["v"] = False  # 面板同步关闭（编辑器自身请求不计入归属窗口）
            page.wait_for_selector("input[placeholder='流程名称']", timeout=30000)
            check("点击 → 跳转第二个流程编辑器", f"/#/flows/{f2_id}" in page.url, page.url)
            page.wait_for_function(
                f"() => document.querySelector('input[placeholder=\"流程名称\"]')?.value === {json.dumps(FLOW2)}",
                timeout=30000,
            )
            check("编辑器名称输入框回显 #2 流程", page.input_value("input[placeholder='流程名称']") == FLOW2)
            # 等编辑器自身 flowApi.list（B5 子流程候选）落定，避免计入下一归属窗口
            page.wait_for_timeout(1500)

            # ---------- 6) 空关键字：显示全部 + 最近打开置顶 + localStorage 记忆 ----------
            palette_open["v"] = True
            page.keyboard.press("Meta+k")
            page.wait_for_selector("[data-testid=cmd-palette-input]", timeout=10000)
            page.wait_for_selector(f"[data-testid=cmd-palette-item]:has-text('{FLOW1}')", timeout=10000)
            all_items = page.locator("[data-testid=cmd-palette-item]").all_text_contents()
            check("空关键字 → 两条流程均显示（全部）",
                  any(FLOW1 in t for t in all_items) and any(FLOW2 in t for t in all_items), str(all_items))
            first_flow_item = next((t for t in all_items if FLOW2 in t), "")
            check("最近打开置顶（首条带「最近」kbd）", "最近" in first_flow_item, first_flow_item)
            recents_raw = page.evaluate("localStorage.getItem('datasail:recentFlows')") or "[]"
            try:
                recents = json.loads(recents_raw)
                recents_ok = [r.get("id") for r in recents][:2] == [f2_id, f1_id]
            except Exception:
                recents_ok = False
            check("localStorage 最近打开 = [2, 1]（去重置顶倒序）", recents_ok, recents_raw)
            check("30s 缓存：第 3 次打开面板仍不请求 /api/flows", len(flow_list_reqs) == c1, f"+{len(flow_list_reqs) - c1}")

            # ---------- 7) 无匹配空态 ----------
            page.fill("[data-testid=cmd-palette-input]", "zzz不存在的关键字")
            page.wait_for_selector("text=无匹配结果", timeout=10000)
            check("无匹配 → 空态文案", True)
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=cmd-palette-input]", state="detached", timeout=10000)
            palette_open["v"] = False

            browser.close()

        # ---------- 8) 落库复核（可选交叉验证） ----------
        conn = sqlite3.connect(META_DB, timeout=10)
        rows = conn.execute("SELECT id, name FROM flows ORDER BY id").fetchall()
        conn.close()
        check("隔离库落库 2 条流程", [(r[0], r[1]) for r in rows] == [(f1_id, FLOW1), (f2_id, FLOW2)], str(rows))

        check("全程 0 JS error", not js_errors and not page_errors,
              f"js={len(js_errors)} page={len(page_errors)}")
        print("  FLOW_LIST_REQS:", flow_list_reqs)
        if js_errors:
            print("  JS errors:", js_errors[:3])
        if page_errors:
            print("  PAGE errors:", page_errors[:3])
    finally:
        if SELF_MANAGED:
            _stop_servers(procs)
            _db_cleanup()
            print("== 自管模式：端口与临时库已清理 ==")

    print(f"\nRESULT: {len(passed)} passed, {len(failed)} failed")
    for name in failed:
        print("  FAILED:", name)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
