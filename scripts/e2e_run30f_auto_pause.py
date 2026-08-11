#!/usr/bin/env python3
"""Run30-F E2E 冒烟：调度连续失败自动暂停（熔断）全链路（全新隔离库 + O4 首登改密适配）。

覆盖（验收标准逐条，断言 >= 15）：
1) 全新库首登：admin/admin123 → must_change_password=true → 设置页安全 tab 改密
   （O4 首登改密适配：UI 内改密清标志，继续主流程）；
2) API 构造必失败调度（SQL 引用不存在数据源 999）→ 立即运行 5 次（UI 按钮）
   → 每跑一次 API 侧 consecutive_failures +1、enabled 保持 true（1-4 次）；
3) 第 5 次（=默认阈值 5）→ 自动暂停：列表行显示「自动暂停」徽标
   （tooltip 含失败次数与阈值）+ API 侧 enabled=false / consecutive_failures=5 /
   next_run_at=null + 站内通知 kind=schedule_auto_paused（文案「连续失败 5 次…
   阈值 5…已自动暂停」）+ 审计 action=auto_pause；
4) 手动启用恢复（点击「自动暂停」徽标）→ toast 已启用 + 徽标恢复「启用」+
   API 侧 consecutive_failures=0 / next_run_at 恢复；
5) 阈值配置项：PUT /api/settings/schedule-auto-pause {3} → GET 生效 3（白名单）；
6) 全程 0 JS error；结束清理端口（5300/8050）与临时隔离库。

用法（双模式）：
- 自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5300）+ 前端
  （vite dev :8050，VITE_API_BASE 直连后端），健康检查就绪后跑冒烟，结束自动清理；
  端口 5300/8050 被占用时退出码 2（不自杀他人进程）；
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
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run30f_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run30fPass2026"
JWT_SECRET = "run30f-secret-0123456789abcdef"
SCHED_NAME = "熔断必失败"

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
    if _port_busy(5300) or _port_busy(8050):
        print(f"  FAIL 端口 5300/8050 被占用（{5300 if _port_busy(5300) else 8050}），拒绝启动")
        sys.exit(2)
    time.sleep(1)

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{META_DB}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    b_log = open(f"/tmp/run30f-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5300"  # 前端直连后端（不经代理）
    f_log = open(f"/tmp/run30f-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8050", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run30f-backend-{os.getpid()}.log').read()[-800:]}")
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
        print(f"== Run30-F 自管模式：隔离库 {META_DB}，启动 5300/8050 ==")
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
        print(f"== Run30-F 外部模式：{BASE} / {API} / {META_DB} ==")

    try:
        # ---------- 0) 全新库首登（O4 改密适配前置） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        check("默认登录 200（全新库默认口令）", st == 200, str(st))
        check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)

        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # ---------- 1) O4 首登改密（UI 内完成，清标志后继续主流程） ----------
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", PASSWORD)
            page.click("button:has-text('登录')")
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

        # ---------- 2) 阈值配置项（白名单） ----------
        st, cfg = http("/api/settings/schedule-auto-pause", token=token)
        check("GET 阈值默认 5", st == 200 and cfg.get("schedule_auto_pause_threshold") == 5, str(cfg))
        st, cfg3 = http("/api/settings/schedule-auto-pause", "PUT", {"schedule_auto_pause_threshold": 3}, token)
        check("PUT 阈值 3 生效", st == 200 and cfg3.get("schedule_auto_pause_threshold") == 3, str(cfg3))
        st, cfg7 = http("/api/settings/schedule-auto-pause", "PUT", {"schedule_auto_pause_threshold": 7}, token)
        check("非法值 7 不入白名单回退 3", st == 200 and cfg7.get("schedule_auto_pause_threshold") == 3, str(cfg7))
        st, cfg_r = http("/api/settings/schedule-auto-pause", "PUT", {"schedule_auto_pause_threshold": 5}, token)
        check("阈值复位 5", st == 200 and cfg_r.get("schedule_auto_pause_threshold") == 5, str(cfg_r))

        # ---------- 3) API 构造必失败调度 ----------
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
        st, flow = http("/api/flows", "POST", {"name": "熔断流程", "description": "", "dsl": dsl}, token)
        check("创建必失败流程", st == 201, str(st))
        flow_id = flow.get("id")
        st, _ = http(f"/api/flows/{flow_id}/publish", "POST", token=token)
        check("发布 v1", st == 200, str(st))
        st, sched = http(
            "/api/schedules", "POST",
            {"name": SCHED_NAME, "flow_id": flow_id, "version": "v1", "cron": "*/5 * * * *",
             "params": {}, "enabled": True, "max_retries": 0, "retry_delay_minutes": 5},
            token,
        )
        check("创建必失败调度（enabled=true）", st == 201, str(st))
        sid = sched.get("id")

        # ---------- 4) UI 连续立即运行 5 次 → 自动暂停 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", NEW_PWD)
            page.click("button:has-text('登录')")
            page.wait_for_selector("[data-testid=dashboard-page]", timeout=30000)
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector(f"text={SCHED_NAME}", timeout=30000)
            check("调度列表显示必失败任务", True)

            def api_sched() -> dict:
                st, rows = http("/api/schedules", token=token)
                return next(x for x in rows if x["id"] == sid)

            for i in range(1, 6):
                page.click(f"[data-testid=btn-run-now-{sid}]")
                # 等本次最终失败落库（consecutive_failures == i），超时兜底
                deadline = time.time() + 30
                cur = -1
                while time.time() < deadline:
                    s = api_sched()
                    cur = s.get("consecutive_failures", 0)
                    if cur == i:
                        break
                    time.sleep(1)
                if i < 5:
                    s = api_sched()
                    check(f"第 {i} 次失败：cf={i} 且 enabled 保持 true",
                          cur == i and s.get("enabled") is True, f"cf={cur}")
                else:
                    s = api_sched()
                    check("第 5 次失败（=阈值）→ 自动暂停 enabled=false",
                          cur == 5 and s.get("enabled") is False,
                          f"cf={cur} enabled={s.get('enabled')}")
                    check("暂停后 next_run_at=null", s.get("next_run_at") is None)
                    # 列表刷新后显示「自动暂停」徽标
                    page.wait_for_selector("[data-testid=schedule-auto-paused]", timeout=20000)
                    badge = page.locator("[data-testid=schedule-auto-paused]")
                    check("列表行显示「自动暂停」徽标", badge.text_content() == "自动暂停", badge.text_content() or "")
                    tip = badge.get_attribute("title") or ""
                    check("tooltip 含失败次数与阈值", "连续失败 5 次" in tip and "阈值 5" in tip, tip)

            # ---------- 5) 站内通知 + 审计 ----------
            st, notifs = http("/api/notifications?kind=schedule_auto_paused", token=token)
            hit = [n for n in notifs.get("items", []) if n.get("schedule_id") == sid]
            check("站内通知 kind=schedule_auto_paused", st == 200 and len(hit) >= 1, str(len(hit)))
            check("通知文案「连续失败 5 次…阈值 5…已自动暂停」",
                  hit and "连续失败 5 次" in hit[0].get("body", "") and "阈值 5" in hit[0].get("body", "")
                  and "已自动暂停" in hit[0].get("title", ""), (hit[0].get("title", "") if hit else ""))
            st, audit = http("/api/admin/audit-logs?action=auto_pause", token=token)
            check("审计留痕 action=auto_pause ≥1 条", st == 200 and audit.get("total", 0) >= 1,
                  str(audit.get("total")))

            # ---------- 6) 手动启用恢复（点击徽标）→ 计数清零 ----------
            page.click("[data-testid=schedule-auto-paused]")
            page.wait_for_selector(f"text=已启用「{SCHED_NAME}」", timeout=20000)
            page.wait_for_selector("[data-testid=schedule-auto-paused]", state="detached", timeout=20000)
            s = api_sched()
            check("手动启用后 cf 清零 / enabled=true / next_run_at 恢复",
                  s.get("consecutive_failures") == 0 and s.get("enabled") is True
                  and s.get("next_run_at") is not None, f"cf={s.get('consecutive_failures')}")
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
