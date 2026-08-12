#!/usr/bin/env python3
"""Run33-C E2E 冒烟：通知中心新消息滑入动画 + 未读强调（全新隔离库 + O4 首登改密适配）。

覆盖（验收标准逐条，断言 >= 20）：
① 触发失败运行 → SSE 实时到达（抽屉打开态）新条目：位于列表顶部、带入场动画
   class ds-notif-in（data-fresh=1）、带未读强调 class ds-notif-flash（data-flash=1）；
② 未读强调 class 短暂存在：1.2s 动画播完后由 onAnimationEnd 自动摘除
   （data-flash 1 → 0 / class 消失），入场 class 保留（key=id 重挂载重播语义）；
③ 点「标为已读」→ 高亮立即移除：data-read=true、data-fresh=0、data-flash=0、
   无动画 class、未读红点消失、标题转灰；
④ prefers-reduced-motion（context reduced_motion=reduce）下：首次加载条目与
   SSE 实时到达新条目均无任何动画 class（data-fresh=0 / data-flash=0），直出终态；
⑤ 筛选 tab 切换仍正常：未读 tab 只显示未读条（全读后空态「没有未读通知」）、
   类型 tab 显示该类型、全部 tab 条数正确，全程 0 JS error。

SSE 环形缓冲注意事项：用全新后端 + 全新隔离库（自管模式），无历史事件干扰；
抽屉打开期间新通知才能顶部插入/高亮（与生产行为一致），故触发动作放在
同 context 的第二个页面（schedules 页 run-now），抽屉保持打开接收 SSE。

用法（双模式，同 run31e）：
- 自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5300）+
  前端（vite dev :8050，VITE_API_BASE 直连后端），健康检查就绪后跑冒烟，
  结束自动清理；端口 5300/8050 被占用时退出码 2（不自杀他人进程）。
- 外部模式：传入 [base_url] [api_url] [meta_db]，由 INTEG 驱动脚本接管服务生命周期。

前置: /Users/litz/codespace/DataSail/.venv/bin/python3（playwright + jwt + 后端依赖）；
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
from typing import Any

from playwright.sync_api import sync_playwright

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

BPORT = int(os.environ.get("RUN33C_BPORT", "5300"))
FPORT = int(os.environ.get("RUN33C_FPORT", "8050"))
# 自管模式（无参数）下 BASE/API 跟随端口覆盖；外部模式仍以显式参数为准
BASE = sys.argv[1] if len(sys.argv) > 1 else f"http://127.0.0.1:{FPORT}"
API = sys.argv[2] if len(sys.argv) > 2 else f"http://127.0.0.1:{BPORT}"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run33c_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 BPORT/FPORT 与隔离库）

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run33cPass2026"
JWT_SECRET = "run33c-secret-0123456789abcdef"
FLOW_NAME = "E2E必失败流程33c"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 60) -> tuple[int, dict]:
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
    """按端口击杀占用进程：lsof 给出确切 PID → 逐个 kill（pid 未必是进程组
    组长，killpg 会静默失败留下孤儿；进程组击杀只对 start_new_session 的
    直接子进程（p.pid）有效，见 _stop_servers）。"""
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        for pid in out.stdout.split():
            try:
                os.kill(int(pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                try:
                    os.killpg(int(pid), signal.SIGKILL)
                except Exception:
                    pass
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
    if _port_busy(BPORT) or _port_busy(FPORT):
        print(f"  FAIL 端口 {BPORT}/{FPORT} 被占用（{BPORT if _port_busy(BPORT) else FPORT}），拒绝启动")
        sys.exit(2)
    time.sleep(1)

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{META_DB}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    b_log = open(f"/tmp/run33c-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(BPORT), "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = f"http://127.0.0.1:{BPORT}"  # 前端直连后端（不经代理）
    f_log = open(f"/tmp/run33c-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", str(FPORT), "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run33c-backend-{os.getpid()}.log').read()[-800:]}")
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

def _login_ui(page, username: str, password: str, expect_banner: bool = False):
    """登录：首登（must_change_password）落在 /settings 等横幅，否则等工作台渲染完成。"""
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=30000)
    page.fill("input:not([type=password])", username)
    page.fill("input[type=password]", password)
    page.click("button:has-text('登录')")
    if expect_banner:
        page.wait_for_selector("[data-testid=banner-must-change-password]", timeout=30000)
    else:
        page.wait_for_selector("[data-testid=dashboard-page]", timeout=30000)


def _open_drawer(page):
    page.click("[data-testid=notification-bell]")
    page.wait_for_selector("[data-testid=notification-drawer]", timeout=20000)
    page.wait_for_selector("[data-testid=notification-item]", timeout=20000)


def _trigger_failure(sid: int, token: str, page) -> None:
    """UI 点击 run-now 并等后端落库 schedule_failed 通知（schedule_id=sid）。"""
    page.click(f"[data-testid=btn-run-now-{sid}]")
    deadline = time.time() + 40
    while time.time() < deadline:
        st, notifs = http("/api/notifications?kind=schedule_failed", token=token)
        if st == 200 and any(n.get("schedule_id") == sid for n in notifs.get("items", [])):
            return
        time.sleep(1)
    raise RuntimeError(f"等待调度 {sid} 的 schedule_failed 通知超时")


def main() -> int:
    procs: list[subprocess.Popen] = []
    if SELF_MANAGED:
        print(f"== Run33-C 自管模式：隔离库 {META_DB}，启动 {BPORT}/{FPORT} ==")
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
        print(f"== Run33-C 外部模式：{BASE} / {API} / {META_DB} ==")

    try:
        # ---------- 0) 全新库首登（O4 改密适配前置） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        check("默认登录 200（全新库默认口令）", st == 200, str(st))
        check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)

        js_errors: list[str] = []
        page_errors: list[str] = []

        with sync_playwright() as p:
            # ---------- 1) O4 首登改密（UI 内完成） ----------
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()  # 主页面：通知中心抽屉常开
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            _login_ui(page, "admin", PASSWORD, expect_banner=True)
            page.wait_for_selector("[data-testid=banner-must-change-password]", timeout=30000)
            page.fill("input[placeholder='请输入当前密码']", PASSWORD)
            page.fill("input[placeholder='设置新密码']", NEW_PWD)
            page.fill("input[placeholder='再次输入新密码']", NEW_PWD)
            page.click("button:has-text('修改密码')")
            page.wait_for_selector("text=密码已修改", timeout=20000)
            page.wait_for_selector("[data-testid=banner-must-change-password]", state="detached", timeout=20000)
            check("O4 改密成功、横幅消失", True)

            # API 侧重新登录拿 token（改密后的新密码）
            st, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": NEW_PWD})
            check("改密后 API 登录成功", st == 200, str(st))
            token = login2.get("access_token", "")

            # ---------- 2) API 构造必失败流程 + 三个独立调度（去重按 schedule_id 隔离） ----------
            dsl = {
                "nodes": [
                    {
                        "id": "n1",
                        "type": "sql_source",
                        "label": "查询",
                        "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}},
                    },
                    {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
            }
            st, flow = http("/api/flows", "POST", {"name": FLOW_NAME, "description": "", "dsl": dsl}, token)
            check("创建必失败流程", st == 201, str(st))
            flow_id = flow.get("id")
            st, _ = http(f"/api/flows/{flow_id}/publish", "POST", token=token)
            check("发布 v1", st == 200, str(st))

            sids = {}
            for tag in ("A", "B", "C"):
                st, sched = http(
                    "/api/schedules", "POST",
                    {"name": f"E2E失败任务{tag}", "flow_id": flow_id, "version": "v1",
                     "cron": "*/5 * * * *", "params": {}, "enabled": True,
                     "max_retries": 0, "retry_delay_minutes": 5},
                    token,
                )
                check(f"创建必失败调度 {tag}（enabled=true）", st == 201, str(st))
                sids[tag] = sched.get("id")

            # 触发页（同 context 第二页面）：抽屉打开期间在此页点 run-now，
            # 主页面保持抽屉打开接收 SSE（环形缓冲全新后端无历史事件干扰）
            page2 = ctx.new_page()
            page2.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page2.on("pageerror", lambda e: page_errors.append(str(e)))
            page2.goto(BASE + "/#/schedules")
            page2.wait_for_selector("text=E2E失败任务A", timeout=30000)

            # ---------- 3) 先触发调度 A（抽屉未开，仅产生存量未读） ----------
            _trigger_failure(sids["A"], token, page2)

            # ---------- 4) 打开抽屉（全部 tab）：首次加载条目有入场动画 class ----------
            _open_drawer(page)
            items = page.locator("[data-testid=notification-item]")
            check("① 首次加载：条目带入场动画 class（ds-notif-in / data-fresh=1）",
                  items.first.evaluate(
                      "el => el.classList.contains('ds-notif-in') && el.getAttribute('data-fresh') === '1'"))
            check("① 首次加载无 flash class（flash 仅 SSE 实时到达挂载）",
                  items.first.get_attribute("data-flash") == "0")

            # ---------- 5) 抽屉打开态触发调度 B → SSE 实时到达新条目 ----------
            _trigger_failure(sids["B"], token, page2)
            # 锚定 SSE 回刷完成：条数 1 → 2（B 顶部插入），且首条是新通知
            page.wait_for_function(
                "() => { const list = document.querySelectorAll('[data-testid=notification-item]');"
                " return list.length === 2 && (list[0].textContent || '').includes('执行失败'); }",
                timeout=20000,
            )
            first = page.locator("[data-testid=notification-item]").first
            check("① SSE 新条目位于列表顶部（首条含「执行失败」）",
                  "执行失败" in (first.text_content() or ""))
            check("① SSE 新条目带入场动画 class（ds-notif-in / data-fresh=1）",
                  first.evaluate(
                      "el => el.classList.contains('ds-notif-in') && el.getAttribute('data-fresh') === '1'"))
            # ② flash 短暂存在：先等到挂载（锚定新条目=首条未读），再等播完摘除
            page.wait_for_function(
                "() => { const el = document.querySelector('[data-testid=notification-item]');"
                " return el && el.classList.contains('ds-notif-flash') && el.getAttribute('data-flash') === '1'; }",
                timeout=3000,
            )
            check("① SSE 新条目带未读强调 class（ds-notif-flash / data-flash=1）", True)
            page.wait_for_function(
                "() => { const el = document.querySelector('[data-testid=notification-item]');"
                " return el && !el.classList.contains('ds-notif-flash') && el.getAttribute('data-flash') === '0'; }",
                timeout=6000,
            )
            check("② 未读强调 class 短暂存在后消退（ds-notif-flash 摘除，data-flash=0）", True)
            check("② 入场动画 class 保留（key=id 重挂载重播语义）",
                  first.evaluate(
                      "el => el.classList.contains('ds-notif-in') && el.getAttribute('data-fresh') === '1'"))

            # ---------- 6) 点「标为已读」→ 高亮/入场 class 立即移除 ----------
            first.locator("[data-testid=notification-mark-read]").click()
            page.wait_for_function(
                "() => { const el = document.querySelector('[data-testid=notification-item]');"
                " return el && el.getAttribute('data-read') === 'true'"
                " && el.getAttribute('data-fresh') === '0' && el.getAttribute('data-flash') === '0'"
                " && !el.classList.contains('ds-notif-in') && !el.classList.contains('ds-notif-flash'); }",
                timeout=10000,
            )
            check("③ 已读后高亮移除：data-read=true、data-fresh=0、data-flash=0、无动画 class", True)
            check("③ 已读条目未读红点消失",
                  first.locator("[data-testid=notification-unread-dot]").count() == 0)
            check("③ 已读标题转灰（text-[var(--text-2)]）",
                  "text-[var(--text-2)]" in (first.locator("span.truncate").get_attribute("class") or ""))

            # ---------- 7) 筛选 tab 切换仍正常 ----------
            # 未读 tab：只剩 A 未读
            page.click("[data-testid=notification-tab-unread]")
            page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=notification-item]').length === 1",
                timeout=15000,
            )
            check("⑤ 未读 tab：仅显示未读条 A（B 已读被滤除）", True)
            # A 也标已读 → 空态
            page.locator("[data-testid=notification-mark-read]").first.click()
            page.wait_for_function(
                "() => (document.body.textContent || '').includes('没有未读通知')",
                timeout=15000,
            )
            check("⑤ 未读 tab 全读后空态「没有未读通知」", True)
            # 类型 tab：定时任务失败 → 两条都在
            page.click("[data-testid=notification-tab-schedule_failed]")
            page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=notification-item]').length === 2",
                timeout=15000,
            )
            check("⑤ 类型 tab：定时任务失败显示 A+B 两条", True)
            # 全部 tab：同样两条
            page.click("[data-testid=notification-tab-all]")
            page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=notification-item]').length === 2",
                timeout=15000,
            )
            check("⑤ 全部 tab：A+B 两条（均已读）正常渲染", True)
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=notification-drawer]", state="detached", timeout=10000)

            # ---------- 8) prefers-reduced-motion：无任何动画 class（直出终态） ----------
            ctx2 = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
            page3 = ctx2.new_page()  # reduced-motion 页面：抽屉
            page3.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page3.on("pageerror", lambda e: page_errors.append(str(e)))
            _login_ui(page3, "admin", NEW_PWD)
            page3.goto(BASE + "/#/schedules")
            page3.wait_for_selector("text=E2E失败任务C", timeout=30000)
            _open_drawer(page3)
            rm_items = page3.locator("[data-testid=notification-item]")
            rm_ok = rm_items.count() == 2 and all(
                "ds-notif-in" not in (rm_items.nth(i).get_attribute("class") or "")
                and "ds-notif-flash" not in (rm_items.nth(i).get_attribute("class") or "")
                and rm_items.nth(i).get_attribute("data-fresh") == "0"
                and rm_items.nth(i).get_attribute("data-flash") == "0"
                for i in range(2)
            )
            check("④ reduced-motion：首次加载条目无动画 class（直出终态）", rm_ok,
                  f"n={rm_items.count()}")
            # reduced-motion 下 SSE 实时到达的新条目同样无动画 class
            page4 = ctx2.new_page()  # 触发页（reduced-motion context）
            page4.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page4.on("pageerror", lambda e: page_errors.append(str(e)))
            page4.goto(BASE + "/#/schedules")
            page4.wait_for_selector("text=E2E失败任务C", timeout=30000)
            _trigger_failure(sids["C"], token, page4)
            page3.wait_for_function(
                "() => document.querySelectorAll('[data-testid=notification-item]').length === 3",
                timeout=20000,
            )
            top3 = page3.locator("[data-testid=notification-item]").first
            rm_new_ok = (
                "ds-notif-in" not in (top3.get_attribute("class") or "")
                and "ds-notif-flash" not in (top3.get_attribute("class") or "")
                and top3.get_attribute("data-fresh") == "0"
                and top3.get_attribute("data-flash") == "0"
                and top3.get_attribute("data-read") == "false"
            )
            check("④ reduced-motion：SSE 新条目无动画 class（data-fresh=0 / data-flash=0）", rm_new_ok)
            ctx2.close()

            browser.close()

        check("全程 0 JS error", not js_errors and not page_errors,
              f"js={len(js_errors)} page={len(page_errors)}")
        if js_errors:
            print("  JS errors:", js_errors[:3])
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
