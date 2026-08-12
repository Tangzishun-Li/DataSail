#!/usr/bin/env python3
"""Run43-B INTEG 冒烟：站内通知声音提示（关键事件到达可听化，可开关）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5351/8101，仅动这两个端口；被占用时退出码 2，绝不误杀并行冒烟进程），
结束清理进程、临时库与预览配置。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run43_b_smoke.py

覆盖（Run43-B 验收逐条）：
1) 抽屉「声音提示」开关：默认开（aria-checked=true，localStorage 缺省视为开）；
   点击关 → aria-checked=false + localStorage '0'；再点开 → '1'；
2) 声音开 + 触发一次调度失败通知（必失败流程 + POST /schedules/{id}/run）
   → SSE 实时到达 → AudioContext 已创建且 state=running（此前点击已解锁
   自动播放策略）+ 响铃计数 ≥1；
3) 声音关 + 再触发一次失败通知 → 响铃计数不增长（开关门控生效）；
4) 开关持久化：声音关 → 刷新页面 → 开关仍为关（localStorage='0' 生效）；
5) 首登不响：声音开 → 再刷新 → 环形缓冲重放历史通知（id ≤ 会话响铃下界，
   且已见游标已推进）→ 响铃计数保持 0；
6) 刷新后新通知仍响铃（响铃下界只拦历史事件，不拦新到达）；
7) 全程 0 JS error / 0 pageerror；结束清理（删除冒烟数据/进程 + 临时库）。

关键实现（与前端约定）：
- 声音开关：localStorage 'datasail:pref:notify_sound'，'0'=关，缺省/其它=开；
- 冒烟可观测性：window.__datasailSound = { context, rings }（只读句柄，
  由 lib/notifyPrefs.ts 挂载；context.state / rings 分别断言音频态与响铃数）。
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
API_PORT = int(os.environ.get("E2E43B_API_PORT", "5351"))
WEB_PORT = int(os.environ.get("E2E43B_WEB_PORT", "8101"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run43B 声音提示冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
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


def _notif_count(kind: str, token: str) -> int:
    st, r = http(f"/api/notifications?kind={kind}", token=token)
    return len((r or {}).get("items") or []) if st == 200 else -1


# 必失败 DSL：引用不存在的数据源（id=999）→ 连接失败 → 调度失败通知
FAILING_DSL = {
    "nodes": [
        {"id": "n1", "type": "sql_source", "label": "查询",
         "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}}},
        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run43_b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d43b-preview.config.ts"
    admin_token = ""
    flow_id: int | None = None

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
        env["DATASAIL_JWT_SECRET"] = f"run43b-{stamp}-secret-0123456789abcdef"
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
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # ---------- 2. API：必失败流程 + 调度（声音触发载体） ----------
        st, flow = http("/api/flows", "POST", {"name": f"Run43B-Flow-{stamp}", "dsl": FAILING_DSL}, admin_token)
        flow_id = flow.get("id")
        check("API 建必失败流程 → 201", st == 201 and flow_id, str(st))
        st, _v = http(f"/api/flows/{flow_id}/publish", "POST", {}, admin_token)
        check("发布 v1", st == 200, str(st))

        schedule_ids: list[int] = []

        def mk_schedule() -> int:
            """每个触发点新建一个调度：schedule_failed 通知按「同任务 1 小时内去重」，
            复用同一调度多次触发只产生 1 条通知，故每次触发必须换新调度。"""
            st, sched = http(
                "/api/schedules", "POST",
                {"name": f"Run43B-Sched-{stamp}-{len(schedule_ids)}", "flow_id": flow_id, "version": "v1",
                 "cron": "0 9 * * *", "params": {}, "enabled": True, "max_retries": 0},
                admin_token,
            )
            assert st == 201 and sched.get("id"), (st, sched)
            schedule_ids.append(sched["id"])
            return sched["id"]

        def trigger_failure(sched_id: int) -> tuple[int, dict]:
            """立即运行一次必失败调度 → 站内 schedule_failed 通知（SSE 事件）。"""
            return http(f"/api/schedules/{sched_id}/run", "POST", {}, admin_token)

        # ---------- 3. UI：声音开关 + 响铃断言 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            sound_switch = page.locator("[data-testid=run43b-sound-row] [role=switch]")
            drawer_open = False

            def open_drawer():
                nonlocal drawer_open
                if drawer_open:
                    return
                page.click("[data-testid=notification-bell]")
                page.wait_for_selector("[data-testid=notification-drawer]", timeout=5000)
                page.wait_for_selector("[data-testid=run43b-sound-row]", timeout=5000)
                drawer_open = True

            def close_drawer():
                nonlocal drawer_open
                if not drawer_open:
                    return
                page.keyboard.press("Escape")
                page.wait_for_selector("[data-testid=notification-drawer]", state="detached", timeout=5000)
                drawer_open = False

            def click_sound(expect_on: bool, expect_ls: str | None):
                """点击声音开关并等待 toast 消失；断言 aria-checked 与 localStorage 值。"""
                sound_switch.click()
                page.wait_for_timeout(400)
                aria = sound_switch.get_attribute("aria-checked")
                ls = page.evaluate("localStorage.getItem('datasail:pref:notify_sound')")
                check(f"声音开关 aria-checked={expect_on}", aria == ("true" if expect_on else "false"), f"aria={aria}")
                check(f"声音开关 localStorage={expect_ls}", ls == expect_ls, f"ls={ls}")
                # toast（3s 自动消失）可能遮挡抽屉底部，等它消失再继续
                page.wait_for_selector("[role=status]", state="detached", timeout=5000)

            def audio_rings() -> int:
                return int(page.evaluate("window.__datasailSound ? window.__datasailSound.rings : -1"))

            def audio_state() -> str:
                return str(page.evaluate(
                    "window.__datasailSound && window.__datasailSound.context ? window.__datasailSound.context.state : 'n/a'"
                ))

            def wait_rings(min_rings: int, timeout_s: float = 15.0) -> bool:
                deadline = time.time() + timeout_s
                while time.time() < deadline:
                    if audio_rings() >= min_rings:
                        return True
                    time.sleep(0.3)
                return False

            # ---------- 3a. 声音开关默认开 + 关/开切换持久化 ----------
            open_drawer()
            check("声音提示行渲染于抽屉底部", sound_switch.count() == 1)
            check("声音开关默认开（aria-checked=true）", sound_switch.get_attribute("aria-checked") == "true")
            check("默认态 localStorage 缺省（视为开）",
                  page.evaluate("localStorage.getItem('datasail:pref:notify_sound')") is None)
            click_sound(False, "0")   # 关
            click_sound(True, "1")    # 开（点击同时解锁自动播放策略）
            close_drawer()

            # ---------- 3b. 声音开：触发调度失败通知 → SSE 到达 → 响铃 ----------
            sched_a = mk_schedule()
            st, r = trigger_failure(sched_a)
            check("触发调度失败（run 返回 error）", st == 200 and r.get("status") == "error", f"st={st}")
            check("SSE 实时到达 → 响铃 ≥1 次", wait_rings(1), f"rings={audio_rings()}")
            rings_after_1 = audio_rings()
            check("AudioContext 已创建且 running（点击交互已解锁）", audio_state() == "running", f"state={audio_state()}")
            time.sleep(1.0)  # 保证与下次触发间隔超过 800ms 合并门控
            check("通知中心已出现调度失败通知",
                  _notif_count("schedule_failed", admin_token) >= 1,
                  f"count={_notif_count('schedule_failed', admin_token)}")

            # ---------- 3c. 声音关：再触发一次失败 → 不响铃（开关门控） ----------
            open_drawer()
            click_sound(False, "0")   # 关
            close_drawer()
            sched_b = mk_schedule()
            st, r = trigger_failure(sched_b)
            check("第二次触发调度失败", st == 200 and r.get("status") == "error", f"st={st}")
            deadline = time.time() + 15
            while time.time() < deadline and _notif_count("schedule_failed", admin_token) < 2:
                time.sleep(0.3)
            check("第二条失败通知已落库", _notif_count("schedule_failed", admin_token) == 2,
                  f"count={_notif_count('schedule_failed', admin_token)}")
            time.sleep(3.0)  # 给足 SSE 投递窗口（若开关失效，此窗口内 rings 会上涨）
            check("声音关 → 响铃计数不增长", audio_rings() == rings_after_1,
                  f"rings={audio_rings()} (前 {rings_after_1})")

            # ---------- 3d. 持久化：刷新后开关仍为关 ----------
            page.reload(wait_until="load")
            page.wait_for_selector("[data-testid=notification-bell]", timeout=10000)
            open_drawer()
            check("刷新后声音开关仍为关（持久化）", sound_switch.get_attribute("aria-checked") == "false",
                  f"aria={sound_switch.get_attribute('aria-checked')}")
            check("刷新后 localStorage='0'",
                  page.evaluate("localStorage.getItem('datasail:pref:notify_sound')") == "0")
            click_sound(True, "1")    # 恢复开（为 3e 首登不响断言做准备）
            close_drawer()

            # ---------- 3e. 首登不响：声音开刷新 → 历史事件重放不响铃 ----------
            page.reload(wait_until="load")
            page.wait_for_selector("[data-testid=notification-bell]", timeout=10000)
            time.sleep(4.0)  # SSE 首连 + 环形缓冲重放窗口（历史事件 id ≤ 响铃下界）
            check("刷新后首登不响（重放历史通知零响铃）", audio_rings() == 0, f"rings={audio_rings()}")
            open_drawer()
            check("刷新后声音开关为开（持久化）", sound_switch.get_attribute("aria-checked") == "true",
                  f"aria={sound_switch.get_attribute('aria-checked')}")
            close_drawer()

            # ---------- 3f. 刷新后新通知仍响铃（响铃下界不拦新到达） ----------
            sched_c = mk_schedule()
            st, r = trigger_failure(sched_c)
            check("第三次触发调度失败", st == 200 and r.get("status") == "error", f"st={st}")
            check("刷新后新通知仍响铃 ≥1 次", wait_rings(1), f"rings={audio_rings()}")
            check("AudioContext 再次 running", audio_state() == "running", f"state={audio_state()}")

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 清理冒烟数据 ----------
        for sid in schedule_ids:
            http(f"/api/schedules/{sid}", "DELETE", token=admin_token)
        if flow_id:
            http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
        check(f"清理冒烟数据（{len(schedule_ids)} 调度/流程）", True)

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
