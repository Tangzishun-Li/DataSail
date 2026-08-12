#!/usr/bin/env python3
"""Run32-F E2E 冒烟：调度累计运行统计（成功率徽标）全链路（全新隔离库 + O4 首登改密适配）。

覆盖（验收标准逐条）：
1) API 侧：有多次运行的调度，列表接口返回 run_count/success_count 且数值与 flow_runs
   实际一致（直查隔离库对比）；
2) UI 侧：状态列下方成功率徽标 —— 100%（2/2）绿 / 0%（0/5）红 / 50%（1/2）琥珀 /
   无运行「—」灰占位，title 悬浮显示累计明细；
3) 与 Run30-F 熔断并存：连续失败 5 次自动暂停的调度，同一单元格同时出现
   「自动暂停」红徽标（schedule-auto-paused）与 0%（0/5）成功率红徽标；
4) 全程 0 JS error；结束清理（删除冒烟资源 + 端口 5300/8050 + 临时隔离库）。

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

# 自管模式端口（可用环境变量覆盖，避免与并行 worker 的 5300/8050 冲突）
BPORT = int(os.environ.get("RUN32F_BPORT", "5300"))
FPORT = int(os.environ.get("RUN32F_FPORT", "8050"))

BASE = sys.argv[1] if len(sys.argv) > 1 else f"http://127.0.0.1:{FPORT}"
API = sys.argv[2] if len(sys.argv) > 2 else f"http://127.0.0.1:{BPORT}"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run32f_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run32fPass2026"
JWT_SECRET = "run32f-secret-0123456789abcdef"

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
    b_log = open(f"/tmp/run32f-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(BPORT), "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = f"http://127.0.0.1:{BPORT}"  # 前端直连本脚本后端（不经代理）
    f_log = open(f"/tmp/run32f-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", str(FPORT), "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run32f-backend-{os.getpid()}.log').read()[-800:]}")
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
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm", EXTERNAL_DB):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


EXTERNAL_DB = f"/tmp/run32f_ext_{int(time.time())}.db"


def _setup_external_db() -> str:
    """冒烟用外部 SQLite 库（customers + tmp_stats 表，好流程查询用）。

    tmp_stats 供调度 D「1 成功 + 1 失败」：先查表成功，drop 表后再查 → 引擎级
    SQL 错误 → error 运行落库（与「流程被删提前 raise 不落库」路径区分）。
    """
    conn = sqlite3.connect(EXTERNAL_DB)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);
        INSERT INTO customers VALUES (1, 'Alice', 1200.0, 'Beijing');
        INSERT INTO customers VALUES (2, 'Bob', 300.0, 'Shanghai');
        CREATE TABLE tmp_stats (id INTEGER PRIMARY KEY, city TEXT, cnt INTEGER);
        INSERT INTO tmp_stats VALUES (1, 'Beijing', 2);
        """
    )
    conn.commit()
    conn.close()
    return EXTERNAL_DB


# ---------- 冒烟主体 ----------

def main() -> int:
    procs: list[subprocess.Popen] = []
    if SELF_MANAGED:
        print(f"== Run32-F 自管模式：隔离库 {META_DB}，启动 {BPORT}/{FPORT} ==")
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
        print(f"== Run32-F 外部模式：{BASE} / {API} / {META_DB} ==")

    schedule_ids: list[int] = []
    flow_ids: list[int] = []
    js_errors: list[str] = []
    page_errors: list[str] = []
    try:
        # ---------- 0) 全新库首登（O4 改密适配前置） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        check("默认登录 200（全新库默认口令）", st == 200, str(st))
        check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)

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
            page.wait_for_selector("button:has-text('登录')", timeout=60000)
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", PASSWORD)
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/settings**", timeout=30000)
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

        # ---------- 2) API 准备：外部库 + 流程 + 调度 ----------
        _setup_external_db()
        st, ds = http(
            "/api/datasources", "POST",
            {"name": "Run32F外部库", "db_type": "sqlite", "options": {"path": EXTERNAL_DB}},
            token,
        )
        check("建外部数据源 201", st == 201, str(st))

        def _make_flow(name: str, good: bool, table: str = "customers") -> int:
            if good:
                dsl = {
                    "nodes": [
                        {
                            "id": "n1", "type": "sql_source", "label": "查询",
                            "config": {
                                "datasource_id": ds["id"],
                                "sql": f"SELECT city, cnt FROM {table} WHERE city = 'Beijing'"
                                if table == "tmp_stats"
                                else "SELECT name, city FROM customers WHERE city = 'Beijing'",
                                "params": {},
                            },
                        },
                        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                    ],
                    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
                }
            else:
                dsl = {
                    "nodes": [
                        {
                            "id": "n1", "type": "sql_source", "label": "查询",
                            "config": {"datasource_id": 999, "sql": "SELECT 1", "params": {}},
                        },
                        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                    ],
                    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
                }
            st, f = http("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token)
            assert st == 201, (st, f)
            st, _ = http(f"/api/flows/{f['id']}/publish", "POST", {}, token)
            assert st == 200
            flow_ids.append(f["id"])
            return f["id"]

        def _make_schedule(flow_id: int, name: str) -> int:
            st, s = http(
                "/api/schedules", "POST",
                {
                    "name": name, "flow_id": flow_id, "version": "v1",
                    "cron": "0 9 * * *", "params": {}, "enabled": True,
                },
                token,
            )
            assert st == 201, (st, s)
            schedule_ids.append(s["id"])
            return s["id"]

        def _run_now(sid: int) -> dict:
            st, r = http(f"/api/schedules/{sid}/run", "POST", {}, token)
            return r if st in (200, 400) else {"_st": st}

        flow_good = _make_flow("Run32F好流程", good=True)
        flow_d = _make_flow("Run32F混合流程", good=True, table="tmp_stats")
        flow_bad = _make_flow("Run32F坏流程", good=False)

        sid_a = _make_schedule(flow_good, "Run32F-全成功")  # 2 成功 → 100%（2/2）绿
        sid_b = _make_schedule(flow_bad, "Run32F-熔断")     # 5 失败 → 自动暂停 + 0%（0/5）红
        sid_c = _make_schedule(flow_good, "Run32F-零运行")  # 0 运行 → 「—」占位
        sid_d = _make_schedule(flow_d, "Run32F-混合")       # 1 成功 + 1 失败 → 50%（1/2）琥珀

        # 调度 A：2 次成功
        r1, r2 = _run_now(sid_a), _run_now(sid_a)
        check("调度A 两次运行均成功", r1.get("ok") is True and r2.get("ok") is True, f"{r1.get('status')}/{r2.get('status')}")

        # 调度 B：连续 5 次失败 → 自动暂停（Run30-F 熔断）
        for i in range(5):
            http(f"/api/schedules/{sid_b}/run", "POST", {}, token)
        st, s_b = http("/api/schedules", token=token)
        b_row = next(x for x in s_b if x["id"] == sid_b)
        check("调度B 第5次失败触发自动暂停", b_row["enabled"] is False and b_row["consecutive_failures"] == 5,
              f"enabled={b_row['enabled']} cf={b_row['consecutive_failures']}")

        # 调度 D：1 成功（查 tmp_stats）→ drop 表 → 1 引擎级失败（error 落库）
        ok_d = _run_now(sid_d)
        check("调度D 第一次运行成功", ok_d.get("ok") is True, str(ok_d.get("status")))
        conn = sqlite3.connect(EXTERNAL_DB)
        try:
            conn.execute("DROP TABLE tmp_stats")
            conn.commit()
        finally:
            conn.close()
        st, fail_d = http(f"/api/schedules/{sid_d}/run", "POST", {}, token)
        check("调度D 第二次运行失败（引擎 SQL 错误落 error）",
              st == 200 and fail_d.get("status") == "error" and fail_d.get("ok") is False,
              f"st={st} status={fail_d.get('status')}")

        # ---------- 3) API 侧断言：列表接口聚合与 flow_runs 实际一致 ----------
        st, rows = http("/api/schedules", token=token)
        by_id = {x["id"]: x for x in rows}

        def _actual(sid: int) -> tuple[int, int]:
            conn = sqlite3.connect(META_DB)
            try:
                total = conn.execute(
                    "SELECT COUNT(*) FROM flow_runs WHERE source='schedule' AND schedule_id=?", (sid,)
                ).fetchone()[0]
                ok = conn.execute(
                    "SELECT COUNT(*) FROM flow_runs WHERE source='schedule' AND schedule_id=? AND status='ok'", (sid,)
                ).fetchone()[0]
                return total, ok
            finally:
                conn.close()
        for sid, exp in ((sid_a, (2, 2)), (sid_b, (5, 0)), (sid_c, (0, 0)), (sid_d, (2, 1))):
            got = (by_id[sid]["run_count"], by_id[sid]["success_count"])
            check(f"调度{sid} 列表聚合与 flow_runs 一致 {exp}",
                  got == exp and _actual(sid) == exp, f"got={got} actual={_actual(sid)}")
        check("列表接口含 4 条调度", len(by_id) == 4, str(len(by_id)))

        # ---------- 4) UI：成功率徽标四态 + 熔断并存 ----------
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
            page.wait_for_selector("button:has-text('登录')", timeout=60000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", NEW_PWD)
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)
            page.wait_for_selector("[data-testid=dashboard-page]", timeout=30000)

            page.goto(BASE + "/#/schedules")
            page.wait_for_selector(f"[data-testid=schedule-success-rate-{sid_a}]", timeout=30000)

            # 全成功 → 100%（2/2）绿
            el_a = page.locator(f"[data-testid=schedule-success-rate-{sid_a}]")
            check("调度A 徽标 100%（2/2）", el_a.inner_text() == "100%（2/2）", el_a.inner_text())
            check("调度A 徽标绿色", "badge-green" in (el_a.get_attribute("class") or ""))
            check("调度A tooltip 明细",
                  "累计运行 2 次 · 成功 2 次" in (el_a.get_attribute("title") or ""),
                  (el_a.get_attribute("title") or "")[:60])

            # 熔断并存：自动暂停徽标 + 0%（0/5）红
            row_b = page.locator(f"tr:has([data-testid=schedule-success-rate-{sid_b}])")
            check("调度B 行含自动暂停徽标", row_b.locator("[data-testid=schedule-auto-paused]").count() == 1)
            check("调度B 自动暂停文案", "自动暂停" in row_b.locator("[data-testid=schedule-auto-paused]").inner_text())
            el_b = page.locator(f"[data-testid=schedule-success-rate-{sid_b}]")
            check("调度B 徽标 0%（0/5）", el_b.inner_text() == "0%（0/5）", el_b.inner_text())
            check("调度B 徽标红色", "badge-red" in (el_b.get_attribute("class") or ""))
            check("调度B tooltip 失败明细",
                  "累计运行 5 次 · 成功 0 次 · 失败 5 次" in (el_b.get_attribute("title") or ""),
                  (el_b.get_attribute("title") or "")[:60])

            # 零运行 → 「—」占位
            el_c = page.locator(f"[data-testid=schedule-success-rate-{sid_c}]")
            check("调度C 零运行占位 —", el_c.inner_text() == "—", el_c.inner_text())
            check("调度C 占位无徽章色", "badge" not in (el_c.get_attribute("class") or ""))
            check("调度C tooltip 从未运行", "从未运行" in (el_c.get_attribute("title") or ""))

            # 混合 → 50%（1/2）琥珀
            el_d = page.locator(f"[data-testid=schedule-success-rate-{sid_d}]")
            check("调度D 徽标 50%（1/2）", el_d.inner_text() == "50%（1/2）", el_d.inner_text())
            check("调度D 徽标琥珀", "badge-amber" in (el_d.get_attribute("class") or ""))

        # ---------- 5) 清理冒烟资源 ----------
        for sid in schedule_ids:
            http(f"/api/schedules/{sid}", "DELETE", token=token)
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=token)
        check("冒烟资源清理完成", True)

        # ---------- 6) 0 JS error ----------
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
              f"console={js_errors[:3]} pageerror={page_errors[:3]}")

    finally:
        _stop_servers(procs)
        _db_cleanup()

    n_pass, n_fail = len(passed), len(failed)
    print(f"\nRun32-F E2E: {n_pass}/{n_pass + n_fail} 通过")
    if failed:
        print("失败项:", failed)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
