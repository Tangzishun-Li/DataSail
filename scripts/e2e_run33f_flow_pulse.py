#!/usr/bin/env python3
"""Run33-F E2E 冒烟：列表页 T3 动效统一接入（StaggerRows / Stagger 覆盖 Schedules/DataSources/Users/AuditLogs/Files）。

覆盖（验收标准逐条，断言 >= 30）：
1) 全新库首登：admin/admin123 → must_change_password=true → UI 改密清标志（O4 适配）；
2) 造数：2 流程（发布 v1）+ 3 定时任务（2 启用 1 暂停）+ 3 数据源（SQLite 真库，可测连接）
   + 3 用户 + 1 文件资产（CSV）+ 审计行 > 20（翻页用，login/建删操作叠加）；
3) 每页首载入场动画 class/样式存在（五页逐一断言）：
   - 表格页（Schedules/Users/AuditLogs/Files）：tbody tr 带 ds-fade-in 类 + inline
     animation-delay（首行 0s、次行 0.04s）+ animation-fill-mode: backwards（StaggerRows 注入）；
   - 数据源卡片页：Stagger 包装层（grid）子元素带 ds-fade-in + 级联 delay（40ms 步进）；
4) 筛选/翻页后条目重新入场：给首行打 data-probe 标记 → 搜索/筛选/翻页后首行是新 DOM 节点
   （tbody key 随 id 集合变化重挂载，probe 消失 = 确认重挂载重播）；
5) prefers-reduced-motion：reduced 上下文下 computed animation-duration ≈ 0.01ms、
   animation-delay 0ms（CSS media query !important 压平），行立即可见无动画；
6) 各页原功能回归：调度搜索 + 状态筛选、用户角色筛选、审计翻页、数据源测试连接 + 批量选择、
   文件预览弹窗；
7) 全程 0 JS error；结束清理（流程软删+永久删 / 调度 / 数据源 / 文件资产 API 删，
   直连隔离库删测试用户 + 相关审计行 + 临时库文件）。

用法（双模式）：
- 自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5300）+ 前端
  （vite dev :8050，VITE_API_BASE 直连后端），健康检查就绪后跑冒烟，结束自动清理端口与临时库；
- 外部模式：传入 [base_url] [api_url] [meta_db]，由 INTEG 驱动脚本接管服务生命周期。

前置: /Users/litz/codespace/DataSail/.venv/bin/python3（playwright + 后端依赖）；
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
from typing import Any

from playwright.sync_api import sync_playwright

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run33f_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

PASSWORD = "admin123"
NEW_PWD = "Run33fPass2026"
JWT_SECRET = "run33f-abcdef1234567890"
CRON_NEVER = "0 0 29 2 *"  # 闰年 2/29 才触发——测试期间绝不自动触发

# SQLite 数据源真实数据文件（测连接 + 卡片健康徽标断言依赖）
DATA_DB = f"/tmp/datasail_run33f_data_{int(time.time())}.db"
CSV_FILE = f"/tmp/datasail_run33f_upload_{int(time.time())}.csv"
CSV_FILE2 = f"/tmp/datasail_run33f_upload2_{int(time.time())}.csv"

FLOW_DSL = {
    "nodes": [
        {"id": "n1", "type": "start", "label": "开始", "position": {"x": 40, "y": 200}, "config": {"params": []}},
        {"id": "n2", "type": "constant", "label": "常量", "position": {"x": 300, "y": 200}, "config": {"fields": ["x"], "rows": [{"x": 1}]}},
        {"id": "n3", "type": "output", "label": "输出", "position": {"x": 560, "y": 200}, "config": {"fields": []}},
    ],
    "edges": [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n2", "target": "n3"},
    ],
}

PREFIX = "Run33F"
FLOW_NAMES = ["Run33F流程甲", "Run33F流程乙"]
SCHED_NAMES = ["Run33F任务A", "Run33F任务B", "Run33F任务C"]
DS_NAMES = ["Run33F源甲", "Run33F源乙", "Run33F源丙"]
USER_NAMES = ["动效甲", "动效乙", "动效丙"]

passed: list[str] = []
failed: list[str] = []
_our_pgids: list[int] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 60) -> tuple[int, Any]:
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


def upload_csv(token: str, filename: str) -> tuple[int, Any]:
    """multipart 上传 CSV 文件资产，返回 (status, body)。"""
    with open(CSV_FILE if filename == "run33f.csv" else CSV_FILE2, "rb") as f:
        content = f.read()
    boundary = "----run33fboundary"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
        f"Content-Type: text/csv\r\n\r\n"
    ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(API + "/api/files", method="POST", data=body)
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {}


# ---------- 自管模式：进程生命周期（沿用 run31c/run32a 约定） ----------


def _port_busy(port: int) -> bool:
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
        return bool(out.stdout.strip())
    except Exception:
        return False


def _kill_ports():
    for port in (5300, 8050):
        try:
            out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True, timeout=10)
            for pid in out.stdout.split():
                try:
                    os.killpg(int(pid), signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    try:
                        os.kill(int(pid), signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
        except Exception:
            pass


def _start_servers() -> list[subprocess.Popen]:
    if _port_busy(5300) or _port_busy(8050):
        print("  FAIL 端口 5300/8050 被占用，拒绝启动")
        sys.exit(2)
    time.sleep(1)
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{META_DB}"
    env["DATASAIL_JWT_SECRET"] = JWT_SECRET
    b_log = open(f"/tmp/run33f-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    _our_pgids.append(backend.pid)
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5300"  # 前端直连后端（不经代理）
    f_log = open(f"/tmp/run33f-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8050", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    _our_pgids.append(frontend.pid)
    time.sleep(2)
    if backend.poll() is not None:
        tail = open(f"/tmp/run33f-backend-{os.getpid()}.log").read()[-800:]
        raise RuntimeError(f"后端启动即退出，日志尾部：\n{tail}")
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
    _kill_ports()
    for port in (5300, 8050):
        for _ in range(8):
            if not _port_busy(port):
                break
            time.sleep(0.5)


def _cleanup_files():
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm", DATA_DB, DATA_DB + "-wal", DATA_DB + "-shm",
                 CSV_FILE, CSV_FILE2):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


# ---------- 动效断言辅助 ----------


def row_anim_info(page) -> list[dict]:
    """首屏表格行动画信息：class 含 ds-fade-in 的行 → (delay, fillMode)。"""
    return page.evaluate(
        """() => Array.from(document.querySelectorAll('tbody tr'))
            .filter(tr => tr.className.includes('ds-fade-in'))
            .slice(0, 4)
            .map(tr => {
                const cs = getComputedStyle(tr);
                return { delay: cs.animationDelay, fill: cs.animationFillMode, dur: cs.animationDuration };
            })"""
    )


def probe_first_row(page) -> bool:
    """给首行打 data-probe 标记（重挂载后标记消失 = 确认重新入场）。"""
    return page.evaluate(
        """() => {
            const r = document.querySelector('tbody tr.ds-fade-in');
            if (!r) return false;
            r.setAttribute('data-probe', '1');
            return true;
        }"""
    )


def probe_survived(page) -> bool:
    return page.evaluate(
        """() => {
            const r = document.querySelector('tbody tr.ds-fade-in');
            return r ? r.getAttribute('data-probe') === '1' : false;
        }"""
    )


def assert_row_anim(page, name: str, expect_delay_2: str = "0.04s"):
    """表格页断言：ds-fade-in 行存在 + 首行 0s / 次行 40ms 级联 + fill-mode backwards。"""
    info = row_anim_info(page)
    check(f"{name}：表格行带 ds-fade-in 入场类", len(info) >= 2, f"rows={len(info)}")
    check(
        f"{name}：级联延迟（首行 0s、次行 {expect_delay_2}）",
        len(info) >= 2 and info[0]["delay"] == "0s" and info[1]["delay"] == expect_delay_2,
        str(info[:2]),
    )
    check(f"{name}：fill-mode backwards（延迟期间保持透明起始帧）",
          len(info) >= 1 and info[0]["fill"] == "backwards", str(info[0]) if info else "none")


# ---------- 冒烟主体 ----------


def _cleanup_remote(token: str, sched_ids: list[int], flow_ids: list[int], ds_ids: list[int], file_ids: list[Any]):
    """API 清理冒烟资源（成功/异常路径都调用；token 缺失时静默跳过）。"""
    if not token:
        return
    for sid in sched_ids:
        api(f"/api/schedules/{sid}", "DELETE", token=token)
    for fid in flow_ids:
        api(f"/api/flows/{fid}", "DELETE", token=token)
        api(f"/api/flows/{fid}/permanent", "DELETE", token=token)
    for did in ds_ids:
        api(f"/api/datasources/{did}", "DELETE", token=token)
    for fid in file_ids:
        if fid:
            api(f"/api/files/{fid}?force=1", "DELETE", token=token)
    # 用户无删除 API：直连隔离库删测试用户 + 相关审计行
    if os.path.exists(META_DB):
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            conn.execute("DELETE FROM audit_logs WHERE user_id IN (SELECT id FROM users WHERE username IN (%s))"
                         % ",".join("?" * len(USER_NAMES)), USER_NAMES)
            conn.execute("DELETE FROM users WHERE username IN (%s)" % ",".join("?" * len(USER_NAMES)), USER_NAMES)
            conn.commit()
            left = conn.execute("SELECT COUNT(*) FROM users WHERE username IN (%s)" % ",".join("?" * len(USER_NAMES)),
                                USER_NAMES).fetchone()[0]
            check("清理测试用户", left == 0, f"left={left}")
        except sqlite3.Error as e:
            check("清理测试用户", False, str(e))
        finally:
            conn.close()


def main() -> int:
    procs: list[subprocess.Popen] = []
    browser = None
    token = ""
    sched_ids: list[int] = []
    flow_ids: list[int] = []
    ds_ids: list[int] = []
    file_ids: list[Any] = []
    if SELF_MANAGED:
        print(f"== Run33-F 自管模式：隔离库 {META_DB}，启动 5300/8050 ==")
        if not os.path.exists(os.path.join(WORKTREE, "frontend", "node_modules")):
            print("  FAIL frontend/node_modules 缺失（自管模式需要；可软链主树 node_modules）")
            return 1
        # 预置 SQLite 数据文件 + CSV 上传文件
        conn = sqlite3.connect(DATA_DB, timeout=10)
        conn.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT); INSERT INTO t VALUES (1, 'a'), (2, 'b');")
        conn.commit()
        conn.close()
        with open(CSV_FILE, "w") as f:
            f.write("id,name\n1,张三\n2,李四\n")
        with open(CSV_FILE2, "w") as f:
            f.write("id,name\n1,王五\n2,赵六\n")
        procs = _start_servers()
        if not _wait_ready():
            print("  FAIL 服务健康检查超时（后端/api/health 或前端 / 未就绪）")
            _stop_servers(procs)
            return 1
        print("  INFO 后端 + 前端就绪")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.set_default_timeout(60000)
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # ---------- 0) 全新库首登（O4 改密适配） ----------
            st, login = api("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
            check("默认登录 200（全新库默认口令）", st == 200, str(st))
            check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill(PASSWORD)
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/settings**", timeout=60000)
            page.wait_for_selector("[data-testid=banner-must-change-password]", timeout=30000)
            page.fill("input[placeholder='请输入当前密码']", PASSWORD)
            page.fill("input[placeholder='设置新密码']", NEW_PWD)
            page.fill("input[placeholder='再次输入新密码']", NEW_PWD)
            page.click("button:has-text('修改密码')")
            page.wait_for_selector("text=密码已修改", timeout=20000)
            page.wait_for_selector("[data-testid=banner-must-change-password]", state="detached", timeout=20000)
            check("O4 首登改密成功、横幅消失", True)
            token = page.evaluate("localStorage.getItem('datasail_token') || ''")
            check("admin 登录成功并拿到 token", bool(token), f"token_len={len(token)}")

            # ---------- 1) API 造数 ----------
            flow_ids: list[int] = []
            for name in FLOW_NAMES:
                st, f = api("/api/flows", "POST", {"name": name, "description": "Run33-F 动效冒烟", "dsl": FLOW_DSL}, token)
                assert st == 201, (st, f)
                flow_ids.append(f["id"])
                st, _ = api(f"/api/flows/{f['id']}/publish", "POST", token=token)
                assert st == 200, st
            check("建 2 流程并发布 v1", len(flow_ids) == 2, str(flow_ids))

            sched_ids: list[int] = []
            for i, name in enumerate(SCHED_NAMES):
                st, s = api("/api/schedules", "POST", {
                    "name": name, "flow_id": flow_ids[i % 2], "version": "v1", "cron": CRON_NEVER,
                    "params": {}, "enabled": i < 2, "max_retries": 0, "retry_delay_minutes": 5,
                }, token)
                assert st == 201, (st, s)
                sched_ids.append(s["id"])
            check("建 3 定时任务（2 启用 1 暂停）", len(sched_ids) == 3, str(sched_ids))

            ds_ids: list[int] = []
            for name in DS_NAMES:
                st, ds = api("/api/datasources", "POST", {
                    "name": name, "db_type": "sqlite", "database": DATA_DB,
                    "host": "", "port": 0, "username": "", "password": "", "options": {}, "tags": [],
                }, token)
                assert st == 201, (st, ds)
                ds_ids.append(ds["id"])
            check("建 3 SQLite 数据源（指向真实数据文件）", len(ds_ids) == 3, str(ds_ids))

            user_ids: list[int] = []
            for name in USER_NAMES:
                st, u = api("/api/users", "POST", {"username": name, "password": NEW_PWD + "x", "is_admin": False}, token)
                assert st == 201, (st, u)
                user_ids.append(u["id"])
            check("建 3 测试用户", len(user_ids) == 3, str(user_ids))

            st, up = upload_csv(token, "run33f.csv")
            file_ids.append(up.get("id"))
            check("上传 CSV 文件资产", st == 201 and up.get("id"), f"status={st} id={up.get('id')}")
            st, up2 = upload_csv(token, "run33f_second.csv")
            file_ids.append(up2.get("id"))
            check("上传第 2 个 CSV（级联断言需 >= 2 行）", st == 201 and up2.get("id"), f"status={st} id={up2.get('id')}")

            # 审计行凑数：多登录几次 + 建/删 API Key（每步都写审计）——保证 >20 条供翻页
            for _ in range(4):
                api("/api/auth/login", "POST", {"username": "admin", "password": NEW_PWD})
            st, ak = api("/api/apikeys", "POST", {"name": "Run33F临时Key", "expires_in_days": 7}, token)
            if st == 201 and ak.get("id"):
                api(f"/api/apikeys/{ak['id']}", "DELETE", token=token)
            st, audit = api("/api/admin/audit-logs?page=1&page_size=20", token=token)
            check("审计日志 > 20 条（翻页断言前置）", st == 200 and audit.get("total", 0) > 20, f"total={audit.get('total')}")

            def goto_auth(path: str):
                page.evaluate(
                    "(t) => { localStorage.clear(); localStorage.setItem('datasail_token', t); }", token
                )
                page.goto(BASE + f"/#/{path}")
                page.wait_for_timeout(400)

            # ---------- 2) 五页首载入场动画 ----------
            goto_auth("schedules")
            page.wait_for_selector("tbody tr.ds-fade-in", timeout=30000)
            assert_row_anim(page, "SchedulesPage")

            goto_auth("users")
            page.wait_for_selector("tbody tr.ds-fade-in", timeout=30000)
            assert_row_anim(page, "UsersPage")

            goto_auth("audit-logs")
            page.wait_for_selector("tbody tr.ds-fade-in", timeout=30000)
            assert_row_anim(page, "AuditLogsPage")

            goto_auth("files")
            page.wait_for_selector("tbody tr.ds-fade-in", timeout=30000)
            assert_row_anim(page, "FilesPage")

            goto_auth("datasources")
            page.wait_for_selector("div.grid > div.ds-fade-in", timeout=30000)
            card_info = page.evaluate(
                """() => Array.from(document.querySelectorAll('div.grid > div.ds-fade-in'))
                    .slice(0, 3)
                    .map(el => getComputedStyle(el).animationDelay)"""
            )
            check("DataSourcesPage：卡片带 ds-fade-in 入场类", len(card_info) >= 3, f"cards={len(card_info)}")
            check(
                "DataSourcesPage：卡片级联延迟（0s / 0.04s / 0.08s）",
                len(card_info) >= 3 and card_info == ["0s", "0.04s", "0.08s"],
                str(card_info),
            )
            check(
                "DataSourcesPage：卡片网格等高（h-full 保持卡片填满包装层）",
                page.evaluate(
                    """() => {
                        const cards = Array.from(document.querySelectorAll('div.grid > div.ds-fade-in > div.card'));
                        if (cards.length < 2) return true;
                        const h = cards.map(c => Math.round(c.getBoundingClientRect().height));
                        return new Set(h).size <= 2;  // 内容高度差异可容忍，但包装层撑开
                    }"""
                ),
            )

            # ---------- 3) 筛选/翻页后条目重新入场 ----------
            goto_auth("schedules")
            page.wait_for_selector("tbody tr.ds-fade-in", timeout=30000)
            check("Schedules 首行打 probe 标记", probe_first_row(page))
            page.fill("[data-testid=schedule-search]", "任务B")
            page.wait_for_timeout(900)  # 300ms 防抖 + 请求往返
            page.wait_for_function("document.querySelectorAll('tbody tr.ds-fade-in').length === 1", timeout=15000)
            check("调度搜索生效（3 → 1 行）",
                  page.locator("tbody tr.ds-fade-in").count() == 1)
            check("搜索后条目重新入场（首行已重挂载，probe 消失）", not probe_survived(page))
            page.fill("[data-testid=schedule-search]", "")
            page.wait_for_timeout(900)
            page.wait_for_function("document.querySelectorAll('tbody tr.ds-fade-in').length === 3", timeout=15000)
            page.click("[data-testid=schedule-status-disabled]")
            page.wait_for_function("document.querySelectorAll('tbody tr.ds-fade-in').length === 1", timeout=15000)
            check("调度状态筛选（暂停 → 1 行）", page.locator("tbody tr.ds-fade-in").count() == 1)
            page.click("[data-testid=schedule-status-all]")
            page.wait_for_function("document.querySelectorAll('tbody tr.ds-fade-in').length === 3", timeout=15000)

            goto_auth("users")
            page.wait_for_selector("tbody tr.ds-fade-in", timeout=30000)
            check("Users 首行打 probe 标记", probe_first_row(page))
            page.click("[data-testid=user-role-admin]")
            page.wait_for_function("document.querySelectorAll('tbody tr.ds-fade-in').length === 1", timeout=15000)
            check("用户角色筛选（管理员 → 1 行 = admin 本人）",
                  page.locator("tbody tr.ds-fade-in").count() == 1)
            check("角色筛选后条目重新入场（probe 消失）", not probe_survived(page))
            page.click("[data-testid=user-role-all]")
            page.wait_for_function("document.querySelectorAll('tbody tr.ds-fade-in').length >= 4", timeout=15000)

            goto_auth("audit-logs")
            page.wait_for_selector("tbody tr.ds-fade-in", timeout=30000)
            total_text = page.locator("text=共 ").first.inner_text()
            check("审计分页控件显示总数", "共 " in total_text, total_text.strip())
            check("Audit 首行打 probe 标记", probe_first_row(page))
            page.locator("button:has-text('下一页')").click()
            page.wait_for_function("document.body.innerText.includes('第 2 /')", timeout=15000)
            page.wait_for_selector("tbody tr.ds-fade-in", timeout=15000)
            check("翻页后条目重新入场（新页行带 ds-fade-in）",
                  page.locator("tbody tr.ds-fade-in").count() >= 1)
            check("翻页后首行是新节点（probe 消失）", not probe_survived(page))
            page_text = page.locator("text=第 ").first.inner_text()
            check("翻页页码推进（第 2 / N 页）", "第 2 /" in page_text, page_text.strip())

            goto_auth("datasources")
            page.wait_for_selector("div.grid > div.ds-fade-in", timeout=30000)
            check("DS 首卡打 probe 标记",
                  page.evaluate(
                      """() => {
                          const c = document.querySelector('div.grid > div.ds-fade-in');
                          if (!c) return false;
                          c.setAttribute('data-probe', '1');
                          return true;
                      }"""
                  ))
            page.fill("[data-testid=ds-search]", "源乙")
            page.wait_for_timeout(900)
            page.wait_for_function("document.querySelectorAll('div.grid > div.ds-fade-in').length === 1", timeout=15000)
            check("数据源搜索生效（3 → 1 卡）", page.locator("div.grid > div.ds-fade-in").count() == 1)
            check("搜索后卡片重新入场（probe 消失）",
                  not page.evaluate(
                      """() => {
                          const c = document.querySelector('div.grid > div.ds-fade-in');
                          return c ? c.getAttribute('data-probe') === '1' : false;
                      }"""
                  ))
            page.fill("[data-testid=ds-search]", "")
            page.wait_for_timeout(900)
            page.wait_for_function("document.querySelectorAll('div.grid > div.ds-fade-in').length === 3", timeout=15000)

            # ---------- 4) prefers-reduced-motion：无动画 ----------
            rctx = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
            rpage = rctx.new_page()
            rpage.set_default_timeout(30000)
            rpage.goto(BASE + "/")  # 先落一个真实文档再写 localStorage（about:blank 拒绝访问）
            rpage.evaluate("(t) => localStorage.setItem('datasail_token', t)", token)
            rpage.goto(BASE + "/#/schedules")
            rpage.wait_for_selector("tbody tr.ds-fade-in", timeout=30000)
            rm = rpage.evaluate(
                """() => {
                    const r = document.querySelector('tbody tr.ds-fade-in');
                    if (!r) return null;
                    const cs = getComputedStyle(r);
                    return { dur: cs.animationDuration, delay: cs.animationDelay };
                }"""
            )
            check("reduced-motion：animation-duration 压到 ~0.01ms",
                  rm is not None and rm["dur"] not in ("0.22s", "0s") and float(rm["dur"].rstrip("s")) < 0.05,
                  str(rm))
            check("reduced-motion：animation-delay 压平为 0s", rm is not None and rm["delay"] == "0s", str(rm))
            rctx.close()

            # ---------- 5) 各页原功能回归 ----------
            goto_auth("schedules")
            page.wait_for_selector("tbody tr.ds-fade-in", timeout=30000)
            page.click("[data-testid=schedule-status-disabled]")
            page.wait_for_function("document.querySelectorAll('tbody tr.ds-fade-in').length === 1", timeout=15000)
            row_text = page.locator("tbody tr.ds-fade-in").first.inner_text()
            check("回归：暂停筛选命中 Run33F任务C", "Run33F任务C" in row_text, row_text[:60])
            page.click("[data-testid=schedule-status-all]")
            page.wait_for_function("document.querySelectorAll('tbody tr.ds-fade-in').length === 3", timeout=15000)

            goto_auth("users")
            page.wait_for_selector("tbody tr.ds-fade-in", timeout=30000)
            page.click("[data-testid=user-status-disabled]")
            page.wait_for_function(
                "document.querySelectorAll('tbody tr.ds-fade-in').length === 0 && "
                "document.querySelector('[data-testid=users-empty-filtered]') !== null", timeout=15000)
            check("回归：用户停用筛选空态出现「没有匹配的用户」", True)
            page.click("[data-testid=user-status-all]")
            page.wait_for_function("document.querySelectorAll('tbody tr.ds-fade-in').length >= 4", timeout=15000)

            goto_auth("datasources")
            page.wait_for_selector("div.grid > div.ds-fade-in", timeout=30000)
            # 测试连接（SQLite 真库）→ 卡片出现正常状态点（ds-pulse-dot 保留断言）
            card = page.locator("div.grid > div.ds-fade-in", has_text="Run33F源甲").first
            card.locator("button:has-text('测试连接')").click()
            page.wait_for_selector("[data-testid=ds-health-ok]", timeout=20000)
            page.wait_for_timeout(600)
            check("回归：SQLite 测连接成功（健康筛选 chip 正常）", True)
            check("回归：状态徽标 pulse 点保留（ds-pulse-dot）",
                  card.locator(".ds-pulse-dot").count() >= 1)
            # 批量选择 → 批量工具栏
            card.locator("[data-testid^=ds-check-]").first.click()
            page.wait_for_selector("[data-testid=ds-batch-toolbar]", timeout=10000)
            check("回归：勾选卡片出现批量工具栏", True)
            # 第一击 = 全选本页（此时 allSelected=false）；第二击 = 取消全选 → 工具栏消失
            page.click("[data-testid=ds-check-all]")
            page.wait_for_timeout(300)
            page.click("[data-testid=ds-check-all]")
            page.wait_for_selector("[data-testid=ds-batch-toolbar]", state="detached", timeout=10000)
            check("回归：取消全选后批量工具栏消失", True)

            goto_auth("files")
            page.wait_for_selector("tbody tr.ds-fade-in", timeout=30000)
            check("FilesPage 两行级联就绪", page.locator("tbody tr.ds-fade-in").count() >= 2)
            first_file_row = page.locator("tbody tr.ds-fade-in").first
            first_file_row.locator("[data-testid=file-preview-btn]").click()
            page.wait_for_selector("text=预览：", timeout=15000)
            page.wait_for_selector("table.tbl", timeout=10000)
            check("回归：文件预览弹窗打开并渲染数据表", True)
            page.keyboard.press("Escape")

            # ---------- 6) 收尾 ----------
            check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
                  f"console={js_errors[:2]} page={page_errors[:2]}")

        # ---------- 清理（成功路径） ----------
        _cleanup_remote(token, sched_ids, flow_ids, ds_ids, file_ids)
        check("结束清理冒烟资源", True)

    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check(f"冒烟主流程异常中断: {exc}", False, "")
        failed.append("异常中断")
        try:
            _cleanup_remote(token, sched_ids, flow_ids, ds_ids, file_ids)
        except Exception:  # noqa: BLE001
            pass

    finally:
        if browser is not None:
            try:
                browser.close()
            except Exception:  # noqa: BLE001
                pass
        if SELF_MANAGED:
            _stop_servers(procs)
            _cleanup_files()

    print(f"\n===== Run33-F 冒烟结果: {len(passed)} passed / {len(failed)} failed =====")
    for f in failed:
        print("  FAILED:", f)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
