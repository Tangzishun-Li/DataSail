#!/usr/bin/env python3
"""Run34-C E2E 冒烟：SQL 编辑器「格式化」按钮全链路（全新隔离库 + O4 首登改密适配）。

覆盖（验收标准逐条，断言 >= 16）：
1) 全新库首登：admin/admin123 → must_change_password=true → UI 改密清标志（O4 适配）；
2) 预置 SQLite 数据文件（users 表 status 字段）+ API 建数据源 + 建流程（sql_source 节点，
   config.sql = 未格式化 SQL——逗号/运算符无空格、字符串内嵌逗号、含 {{status}} 占位符、含真实换行）；
3) UI：打开 SQL 节点 → 选数据源 → 表结构树加载 → fill 未格式化 SQL → 点「格式化」；
4) 断言编辑器内容 == 期望排版（换行 + 缩进），{{status}} 与字符串字面量 'active, x' 原样保留；
5) toast「已格式化」出现；内容无变化时再点格式化 → 不重复提示（toast 计数不增）；
6) 幂等：连续两次格式化结果一致；
7) 无副作用：保存后 API 读回流程 DSL == 格式化后 SQL；debug-run（status=active）成功且 count=1
   （格式化产物是合法可执行 SQL）；字符串字面量含逗号的 SQL 同样可执行；
8) 全程 0 JS error；结束清理端口（5300/8050）、临时隔离库与数据文件。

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
from typing import Any

from playwright.sync_api import sync_playwright

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run34c_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

# SQLite 数据源指向的真实数据文件（users 表，status 供占位符/字符串字面量断言）
DATA_DB = sys.argv[4] if len(sys.argv) > 4 else f"/tmp/datasail_run34c_data_{int(time.time())}.db"

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run34cPass2026"
JWT_SECRET = "run34c-secret-0123456789abcdef"

FLOW = "Run34C-SQL格式化冒烟"
DS_NAME = "Run34C冒烟SQLite"

# 未格式化 SQL：逗号/运算符无空格、字符串内嵌逗号、{{status}} 占位符、夹杂真实换行（多行挤在一起）
MASHED = (
    "SELECT id, name,status FROM users WHERE status IN ('active, x','{{status}}') AND id>0\n"
    "ORDER BY id LIMIT 5"
)
# 与前端 formatSql 的期望输出（逐字节相等，保证排版断言确定性）
EXPECTED = (
    "SELECT id,\n"
    "  name,\n"
    "  status\n"
    "FROM users\n"
    "WHERE status IN ('active, x', '{{status}}')\n"
    "  AND id > 0\n"
    "ORDER BY id\n"
    "LIMIT 5"
)

# 第二个用例：纯字符串字面量（含逗号）不被破坏 + 可执行
SQL2 = "SELECT id,name FROM users WHERE status IN ('inactive, y')"
EXPECTED2 = (
    "SELECT id,\n"
    "  name\n"
    "FROM users\n"
    "WHERE status IN ('inactive, y')"
)

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 60) -> tuple[int, Any]:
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


def _make_data_db() -> bool:
    """预置数据源真实库：users 表（status 供占位符/字符串字面量断言）。"""
    try:
        conn = sqlite3.connect(DATA_DB, timeout=10)
        conn.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                status TEXT
            );
            INSERT INTO users (id, name, status) VALUES
                (1, '张三', 'active'),
                (2, '李四', 'inactive');
            """
        )
        conn.commit()
        conn.close()
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL 预置数据文件失败: {exc}")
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
    b_log = open(f"/tmp/run34c-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5300"  # 前端直连后端（不经代理）
    f_log = open(f"/tmp/run34c-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8050", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run34c-backend-{os.getpid()}.log').read()[-800:]}")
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


def _cleanup():
    """清理隔离库与数据文件残留（幂等：INTEG 外部模式下由驱动脚本传库路径复用）。"""
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm", DATA_DB, DATA_DB + "-wal", DATA_DB + "-shm"):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


def _wait_flow_sql(flow_id: int, want: str, token: str, timeout: float = 15.0) -> bool:
    """轮询 /api/flows/{id}/dsl 直到 config.sql 等于 want（保存落库的确定性同步信号）。
    注意：GET /api/flows/{id}（FlowOut）不序列化 dsl，读回必须走 /dsl 端点。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        st, dsl = http(f"/api/flows/{flow_id}/dsl", token=token)
        if st == 200:
            nodes = (dsl or {}).get("nodes") or []
            if nodes and (nodes[0].get("config") or {}).get("sql") == want:
                return True
        time.sleep(0.5)
    return False


# ---------- 冒烟主体 ----------

def main() -> int:
    procs: list[subprocess.Popen] = []
    if SELF_MANAGED:
        print(f"== Run34-C 自管模式：隔离库 {META_DB} / 数据文件 {DATA_DB}，启动 5300/8050 ==")
        if not os.path.exists(os.path.join(WORKTREE, "frontend", "node_modules")):
            print("  FAIL frontend/node_modules 缺失（自管模式需要；可软链主树 node_modules）")
            return 1
        if not _make_data_db():
            return 1
        procs = _start_servers()
        if not _wait_ready():
            print("  FAIL 服务健康检查超时（后端/api/health 或前端 / 未就绪）")
            _stop_servers(procs)
            return 1
        print("  INFO 后端 + 前端就绪")
    else:
        print(f"== Run34-C 外部模式：{BASE} / {API} / {META_DB} / {DATA_DB} ==")
        if not os.path.exists(DATA_DB):
            if not _make_data_db():
                return 1

    try:
        # ---------- 0) 全新库首登（O4 改密适配前置） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        check("默认登录 200（全新库默认口令）", st == 200, str(st))
        check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)
        ui_token = login.get("access_token", "")

        # ---------- 1) 预置数据 + API 建数据源 / 流程（未格式化 SQL） ----------
        st, ds = http("/api/datasources", "POST", {
            "name": DS_NAME, "db_type": "sqlite", "database": DATA_DB,
            "host": "", "port": 0, "username": "", "password": "", "options": {}, "tags": [],
        }, ui_token)
        check("API 建数据源 201", st == 201, str(st))
        ds_id = ds.get("id")

        st, f1 = http("/api/flows", "POST", {
            "name": FLOW, "description": "Run34-C 冒烟：SQL 格式化",
            "dsl": {"nodes": [{
                "id": "n1", "type": "sql_source", "position": {"x": 120, "y": 120},
                "config": {"sql": MASHED},
            }], "edges": []},
        }, ui_token)
        check("API 建流程（sql_source 节点，未格式化 SQL）201", st == 201, str(st))
        flow_id = f1.get("id")

        js_errors: list[str] = []
        page_errors: list[str] = []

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

            # ---------- 3) 打开 SQL 节点 → 选数据源 → 表结构树加载 ----------
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector('[data-node-type="sql_source"].ds-node-card', timeout=30000)
            # 防误触：左侧节点库的拖拽卡片也带 data-node-type（点击=添加节点），
            # 必须限定画布节点类 .ds-node-card，且确认画布上恰好只有预置的 1 个
            canvas_nodes = page.locator("[data-node-type=sql_source].ds-node-card")
            check("画布上恰好 1 个 sql_source 节点（未误触节点库添加）", canvas_nodes.count() == 1,
                  f"count={canvas_nodes.count()}")
            canvas_nodes.first.click()
            page.wait_for_selector("[data-testid=sql-editor]", timeout=30000)
            check("编辑器打开：sql_source 节点卡渲染", True)

            page.locator("[data-testid=ds-select]:not([disabled])").first.click()
            page.wait_for_selector(f"button:has-text('{DS_NAME}')", timeout=15000)
            page.click(f"button:has-text('{DS_NAME}')")
            page.wait_for_selector("[data-testid=schema-tree]", timeout=10000)
            page.locator("[data-testid=schema-tree]").get_by_text("users", exact=False).first.wait_for(timeout=15000)
            check("UI 选择数据源 → 表结构树加载 users", True)

            # ---------- 4) 填写未格式化 SQL → 点「格式化」→ 断言排版 + 占位符/字面量保留 ----------
            page.fill("[data-testid=sql-editor]", MASHED)
            page.wait_for_timeout(200)
            page.click("[data-testid=sql-format-btn]")
            page.wait_for_timeout(400)
            val = page.input_value("[data-testid=sql-editor]")
            check("格式化后编辑器内容 == 期望排版（逐字节）", val == EXPECTED, f"len={len(val)}")
            check("格式化后出现换行 + 缩进", "\n" in val and "  name," in val and "  AND id > 0" in val)
            check("{{status}} 占位符保留", "{{status}}" in val, val)
            check("字符串字面量 'active, x' 原样保留", "'active, x'" in val, val)
            check("字符串字面量内含逗号未被拆行", "'active, x'" in val and "\n  'active," not in val)

            toast_loc = page.locator("[role=status]", has_text="已格式化")
            toast_loc.first.wait_for(timeout=5000)
            check("toast 提示「已格式化」出现", toast_loc.count() >= 1, f"count={toast_loc.count()}")

            # ---------- 5) 内容无变化：再点格式化 → 不重复提示 ----------
            n_before = toast_loc.count()
            page.click("[data-testid=sql-format-btn]")
            page.wait_for_timeout(500)
            n_after = toast_loc.count()
            check("无变化时再点格式化 → 不新增 toast", n_after == n_before, f"{n_before}->{n_after}")

            # ---------- 6) 幂等：二次格式化结果一致（编辑器内再跑一次） ----------
            page.click("[data-testid=sql-format-btn]")  # 内容已是格式化产物
            page.wait_for_timeout(300)
            val2 = page.input_value("[data-testid=sql-editor]")
            check("幂等：再格式化结果一致", val2 == EXPECTED, "")

            # ---------- 7) 字符串字面量用例：'inactive, y' 不被破坏 ----------
            page.fill("[data-testid=sql-editor]", SQL2)
            page.wait_for_timeout(200)
            page.click("[data-testid=sql-format-btn]")
            page.wait_for_timeout(400)
            val3 = page.input_value("[data-testid=sql-editor]")
            check("字符串字面量 SQL 格式化后 == 期望", val3 == EXPECTED2, val3)
            check("'inactive, y' 字面量内容不变", "'inactive, y'" in val3, "")

            # ---------- 8) 回到主用例 → 格式化 → 保存 → 后端读回 == 格式化产物 → debug-run 成功 ----------
            page.fill("[data-testid=sql-editor]", MASHED)
            page.wait_for_timeout(200)
            page.click("[data-testid=sql-format-btn]")
            page.wait_for_timeout(400)
            check("重新格式化主用例", page.input_value("[data-testid=sql-editor]") == EXPECTED, "")
            # 保存（功能区 tab「文件」下的「保存」按钮 title=保存（Ctrl/Cmd+S）；默认 tab 是 run）
            page.locator("button:has-text('文件')").first.click()
            page.locator('button[title^="保存（"]').first.click()
            check("保存后 API 读回流程 DSL == 格式化后 SQL", _wait_flow_sql(flow_id, EXPECTED, ui_token), "")
            st, saved_dsl = http(f"/api/flows/{flow_id}/dsl", token=ui_token)
            saved_cfg = (((saved_dsl or {}).get("nodes") or [{}])[0].get("config") or {})
            check("保存后 datasource_id 一并落库", saved_cfg.get("datasource_id") == ds_id,
                  f"ds={saved_cfg.get('datasource_id')}")

            st, dbg = http(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {"status": "active"}}, ui_token)
            check("试运行（debug-run）200 且无错误", st == 200 and not dbg.get("error"), str(st))
            check("格式化 SQL 可执行：n1 节点 status=ok",
                  (dbg.get("node_status") or {}).get("n1") == "ok", str(dbg.get("node_status")))
            # 单 sql_source 流程无 output 节点 → output 恒 null，用节点输出帧断言结果正确
            recs = ((dbg.get("node_outputs") or {}).get("n1") or {}).get("records")
            check("试运行结果正确（status=active → 张三 1 行）",
                  recs == [{"id": 1, "name": "张三", "status": "active"}], f"records={recs}")
            # node_sqls 只在运行详情接口回显（参数渲染后 SQL）——取最近一次 debug 运行详情
            _, runs = http("/api/runs?source=debug&limit=1", token=ui_token)
            run_id = (runs.get("items") or [{}])[0].get("id")
            _, detail = http(f"/api/runs/{run_id}", token=ui_token)
            node_sql = (detail.get("node_sqls") or {}).get("n1") or ""
            check("详情 node_sqls 为格式化后 SQL（占位符已渲染）",
                  "IN ('active, x', 'active')" in node_sql and "\n  AND id > 0" in node_sql, node_sql[:80])

            browser.close()

        check("全程 0 JS error", not js_errors and not page_errors,
              f"js={len(js_errors)} page={len(page_errors)}")
        if js_errors:
            print("  JS errors:", js_errors[:3])
        if page_errors:
            print("  PAGE errors:", page_errors[:3])
    finally:
        if SELF_MANAGED:
            _stop_servers(procs)
            _cleanup()
            print("== 自管模式：端口、隔离库与数据文件已清理 ==")

    print(f"\nRESULT: {len(passed)} passed, {len(failed)} failed")
    for name in failed:
        print("  FAILED:", name)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
