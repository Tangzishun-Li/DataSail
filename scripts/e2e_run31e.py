#!/usr/bin/env python3
"""Run31-E E2E 冒烟：通知偏好设置 + 浏览器系统通知（全新隔离库 + O4 首登改密适配）。

覆盖（验收标准逐条，断言 >= 20）：
1) 设置页「通知」tab：四种类型开关（默认全开）+「系统通知提醒」开关；
2) 首次开启系统通知 → 请求 Notification 权限（Playwright context 预授权）→
   开关置位 + hint「已授权」+ localStorage notify_system=1；
3) 授权后触发一条失败通知（必失败调度 run-now → schedule_failed）→ 断言浏览器
   Notification 事件收到（title=类型文案「定时任务失败」、body 含流程名），
   铃铛角标 = 1，抽屉列表可见该条；
4) 关闭「定时任务失败」类型开关 → localStorage kinds 持久化 → 该类型新通知
   （第二个调度失败）不再出现：无浏览器 Notification、角标不涨、抽屉列表过滤
   （空态「暂无通知」）、该类型 tab 隐藏；重新开启 → 角标恢复 2、tab 恢复；
5) 权限被拒场景（未 grantPermissions 的新 context）：开关禁用（aria-disabled）
   + hint 显示「浏览器已拒绝通知权限」（静默降级）；
6) 全程 0 JS error；结束清理端口（5303/8053）与临时隔离库。

用法（双模式，同 run30f）：
- 自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5303）+ 前端
  （vite dev :8053，VITE_API_BASE 直连后端），健康检查就绪后跑冒烟，结束自动清理；
  端口 5303/8053 被占用时退出码 2（不自杀他人进程）；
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

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8053"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5303"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run31e_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5303/8053 与隔离库）

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run31ePass2026"
JWT_SECRET = "run31e-secret-0123456789abcdef"
FLOW_NAME = "E2E必失败流程31e"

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
    if _port_busy(5303) or _port_busy(8053):
        print(f"  FAIL 端口 5303/8053 被占用（{5303 if _port_busy(5303) else 8053}），拒绝启动")
        sys.exit(2)
    time.sleep(1)

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{META_DB}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    b_log = open(f"/tmp/run31e-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5303", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5303"  # 前端直连后端（不经代理）
    f_log = open(f"/tmp/run31e-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8053", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run31e-backend-{os.getpid()}.log').read()[-800:]}")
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
    _kill_port(5303)
    _kill_port(8053)
    _port_free(5303)
    _port_free(8053)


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


def _open_notify_tab(page):
    """顶栏「设置」→ 左导航「通知」tab。"""
    page.click("a[href='#/settings']")
    page.wait_for_selector("[data-testid=settings-tab-notify]", timeout=30000)
    page.click("[data-testid=settings-tab-notify]")
    page.wait_for_selector("[data-testid=run31e-notify-card]", timeout=30000)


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
        print(f"== Run31-E 自管模式：隔离库 {META_DB}，启动 5303/8053 ==")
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
        print(f"== Run31-E 外部模式：{BASE} / {API} / {META_DB} ==")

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
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, permissions=["notifications"])
            page = ctx.new_page()
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            # 无头 Chromium 的 Notification 构造不产生 Playwright page 事件（1.62 Python
            # 无 notification 事件），用 init script 包装构造器捕获调用（title/body 与真实一致）
            page.add_init_script(
                """
                window.__ds_notif_events = []
                if (typeof Notification !== 'undefined') {
                  const Orig = window.Notification
                  function Wrapped(title, opts) {
                    window.__ds_notif_events.push({ title: String(title), body: (opts && opts.body) || '' })
                    try { return new Orig(title, opts) } catch (e) { return { close: function(){}, onclick: null } }
                  }
                  Wrapped.permission = Orig.permission
                  Wrapped.requestPermission = Orig.requestPermission
                  window.Notification = Wrapped
                }
                """
            )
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

            # ---------- 2) API 构造必失败流程 + 两个独立调度（去重按 schedule_id 隔离） ----------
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
            for tag in ("A", "B"):
                st, sched = http(
                    "/api/schedules", "POST",
                    {"name": f"E2E失败任务{tag}", "flow_id": flow_id, "version": "v1",
                     "cron": "*/5 * * * *", "params": {}, "enabled": True,
                     "max_retries": 0, "retry_delay_minutes": 5},
                    token,
                )
                check(f"创建必失败调度 {tag}（enabled=true）", st == 201, str(st))
                sids[tag] = sched.get("id")

            # ---------- 3) 设置页「通知」tab：类型开关默认全开 ----------
            _open_notify_tab(page)
            kind_switches = [
                page.locator(f"[data-testid=run31e-notify-kind-{k}] [role=switch]")
                for k in ("schedule_failed", "schedule_auto_paused", "run_failed", "key_expiring")
            ]
            check("四种类型开关齐备且默认全开",
                  all(s.count() == 1 and s.get_attribute("aria-checked") == "true" for s in kind_switches))

            # ---------- 4) 开启「系统通知提醒」→ 权限已授权（context 预授权）→ 置位 ----------
            sys_switch = page.locator("[data-testid=run31e-notify-system-card] [role=switch]")
            sys_switch.click()
            page.wait_for_selector("text=系统通知已开启，新通知将弹出系统提醒", timeout=20000)
            check("开启系统通知：开关置位 + hint 已授权",
                  sys_switch.get_attribute("aria-checked") == "true"
                  and "已授权" in page.locator("[data-testid=run31e-notify-system-hint]").text_content())
            st_ls = page.evaluate("() => localStorage.getItem('datasail:pref:notify_system')")
            check("偏好持久化 notify_system=1（localStorage）", st_ls == "1", st_ls or "")

            # ---------- 5) 触发失败通知 A → 浏览器 Notification 构造被捕获 ----------
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector("text=E2E失败任务A", timeout=30000)
            _trigger_failure(sids["A"], token, page)
            page.wait_for_function("() => (window.__ds_notif_events || []).length === 1", timeout=20000)
            ev = page.evaluate("() => window.__ds_notif_events[0]")
            check("浏览器 Notification 收到（title=类型文案「定时任务失败」）",
                  ev["title"] == "定时任务失败", ev["title"] or "")
            check("Notification body=内容摘要（含流程名与 cron）",
                  FLOW_NAME in ev["body"] and "*/5 * * * *" in ev["body"], ev["body"][:80])
            check("铃铛角标 = 1（未读 1 条）",
                  page.locator("[data-testid=notification-badge]").text_content() == "1")
            # 抽屉列表可见该条（类型开关开启时站内正常展示）
            page.click("[data-testid=notification-bell]")
            page.wait_for_selector("[data-testid=notification-drawer]", timeout=20000)
            page.wait_for_selector("[data-testid=notification-item]", timeout=20000)
            items = page.locator("[data-testid=notification-item]")
            check("抽屉列表显示失败通知 1 条（标题含「执行失败」）",
                  items.count() == 1 and "执行失败" in (items.first.text_content() or ""))
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=notification-drawer]", state="detached", timeout=10000)

            # ---------- 6) 关闭「定时任务失败」类型开关 → 持久化 + 过滤生效 ----------
            _open_notify_tab(page)
            page.click("[data-testid=run31e-notify-kind-schedule_failed] [role=switch]")
            page.wait_for_selector("text=站内「定时任务失败」通知已关闭", timeout=20000)
            st_kinds = page.evaluate("() => localStorage.getItem('datasail:pref:notify_kinds')")
            kinds_obj = json.loads(st_kinds) if st_kinds else {}
            check("偏好持久化 kinds：schedule_failed=false（localStorage）",
                  kinds_obj.get("schedule_failed") is False, st_kinds or "")
            # 偏好事件 → 即时重算：该类型未读不计 → 角标消失
            page.wait_for_selector("[data-testid=notification-badge]", state="detached", timeout=20000)
            check("关闭类型后铃铛角标消失（未读不计该类型）", True)

            # ---------- 7) 触发失败通知 B（同类型，不同调度）→ 不弹系统通知、不显示 ----------
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector("text=E2E失败任务B", timeout=30000)
            fired_before = len(page.evaluate("() => window.__ds_notif_events"))
            _trigger_failure(sids["B"], token, page)
            time.sleep(6)  # 若会弹，SSE 送达 ~1s 内即触发；等足窗口断言无新构造
            fired_after = len(page.evaluate("() => window.__ds_notif_events"))
            check(f"关闭类型后新通知不弹系统通知（构造数不变 {fired_before}）",
                  fired_after == fired_before, str(fired_after))
            check("角标仍不出现（该类型新通知不计数）",
                  page.locator("[data-testid=notification-badge]").count() == 0)
            # 抽屉：列表过滤（空态）+ 该类型 tab 隐藏
            page.click("[data-testid=notification-bell]")
            page.wait_for_selector("[data-testid=notification-drawer]", timeout=20000)
            page.wait_for_selector("text=暂无通知", timeout=20000)
            check("抽屉空态「暂无通知」（关闭类型的新通知不显示）", True)
            check("「定时任务失败」类型 tab 已隐藏",
                  page.locator("[data-testid=notification-tab-schedule_failed]").count() == 0)
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=notification-drawer]", state="detached", timeout=10000)

            # ---------- 8) 重新开启 → 角标恢复 2（A+B 未读）、tab 恢复 ----------
            _open_notify_tab(page)
            page.click("[data-testid=run31e-notify-kind-schedule_failed] [role=switch]")
            page.wait_for_selector("text=站内「定时任务失败」通知已开启", timeout=20000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=notification-badge]')?.textContent === '2'",
                timeout=20000,
            )
            check("重新开启后角标恢复 2（A+B 未读重新计数）", True)
            page.click("[data-testid=notification-bell]")
            page.wait_for_selector("[data-testid=notification-drawer]", timeout=20000)
            check("重新开启后类型 tab 恢复显示",
                  page.locator("[data-testid=notification-tab-schedule_failed]").count() == 1)
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=notification-drawer]", state="detached", timeout=10000)

            # ---------- 9) 权限被拒场景：未授权 context → 开关禁用 + 原因提示 ----------
            ctx2 = browser.new_context(viewport={"width": 1440, "height": 900})  # 无 notifications 权限
            page2 = ctx2.new_page()
            page2.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page2.on("pageerror", lambda e: page_errors.append(str(e)))
            _login_ui(page2, "admin", NEW_PWD)
            _open_notify_tab(page2)
            # 权限态异步解析（Permissions API）：等 hint 落到被拒文案再断言
            page2.wait_for_selector("text=浏览器已拒绝通知权限", timeout=15000)
            hint2 = page2.locator("[data-testid=run31e-notify-system-hint]").text_content()
            sw2 = page2.locator("[data-testid=run31e-notify-system-card] [role=switch]")
            check("权限被拒：hint 显示「浏览器已拒绝通知权限」", "浏览器已拒绝通知权限" in (hint2 or ""), hint2 or "")
            check("权限被拒：系统通知开关禁用（aria-disabled）",
                  sw2.get_attribute("aria-disabled") == "true")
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
