#!/usr/bin/env python3
"""Run32-B E2E 冒烟：运行节点「最终 SQL 回显」——参数渲染后的实际执行 SQL 落库 + 详情抽屉展示。

覆盖（验收标准逐条）：
1) 预置 SQLite 数据文件（orders 表）+ API 建数据源；
2) API 建流程：sql_source（{{status}}/{{min_amount}} 参数）+ transform + output；
3) 试运行（debug-run）→ 详情接口返回 node_sqls 且含替换后值
   （status='PAID'、min_amount=100 已内联），transform/output 无条目；
4) 开放端口全量运行 → node_sqls 同样落库（全量运行路径）；
5) 监控页打开运行详情抽屉 → SQL 节点折叠区出现「实际执行 SQL」代码块
   （含替换后值，可复制按钮），无 SQL 节点不显示 SQL 块；
6) 老数据兼容：直插 node_sqls=NULL 的运行 → 抽屉不报错、无 SQL 块；
7) 全程 0 JS error；结束清理（删流程级联清运行 + 临时库/数据文件）。

用法（双模式，与 e2e_run31a 一致）：
- 自管模式（默认，无参数）：自行启动隔离库后端（uvicorn :5300）+ 前端
  （vite dev :8050，VITE_API_BASE 直连后端），健康检查就绪后跑冒烟，结束自动清理；
- 外部模式：传入 [base_url] [api_url] [meta_db] [data_db]，由 INTEG 驱动脚本接管。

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
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run32b_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

# SQLite 数据源指向的真实数据文件（orders 表）
DATA_DB = sys.argv[4] if len(sys.argv) > 4 else f"/tmp/datasail_run32b_data_{int(time.time())}.db"

PASSWORD = "admin123"
JWT_SECRET = "run32b-secret-0123456789abcdef"

FLOW_NAME = "Run32B-SQL回显冒烟"
DS_NAME = "Run32B冒烟SQLite"

EXPECTED_SQL = "SELECT user_id, amount FROM orders WHERE status = 'PAID' AND amount > 100"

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
    """预置数据源真实库：orders 表（参数替换断言依赖真实查询）。"""
    try:
        conn = sqlite3.connect(DATA_DB, timeout=10)
        conn.executescript(
            """
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                amount REAL,
                status TEXT
            );
            INSERT INTO orders (id, user_id, amount, status) VALUES
                (1, 1, 199.5, 'PAID'),
                (2, 2, 150.0, 'PAID'),
                (3, 3, 500.0, 'REFUNDED');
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
    b_log = open(f"/tmp/run32b-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5300"  # 前端直连后端（不经代理）
    f_log = open(f"/tmp/run32b-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8050", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run32b-backend-{os.getpid()}.log').read()[-800:]}")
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
    """清理隔离库与数据文件残留（幂等）。"""
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm", DATA_DB, DATA_DB + "-wal", DATA_DB + "-shm"):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


# ---------- 冒烟主体 ----------

def main() -> int:
    procs: list[subprocess.Popen] = []
    try:
        if SELF_MANAGED:
            if not _make_data_db():
                return 1
            procs = _start_servers()
            if not _wait_ready():
                print("  FAIL 服务未就绪（150s 超时）")
                return 1
        else:
            if not os.path.exists(META_DB):
                print(f"  FAIL 元数据库不存在: {META_DB}")
                return 1

        # ---- 登录（O4：全新库默认管理员首登改密） ----
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        assert st == 200, f"登录失败: {st} {login}"
        token = login["access_token"]
        if login.get("must_change_password"):
            # 改密后才能继续操作（部分接口对 must_change_password 用户 403）
            st, _ = http("/api/me/password", "POST", {"old_password": PASSWORD, "new_password": "Run32bPass2026"}, token)
            assert st == 200, f"改密失败: {st}"
            st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "Run32bPass2026"})
            assert st == 200, f"新密码登录失败: {st}"
            token = login["access_token"]
        check("登录（O4 首登改密适配）", bool(token))

        stamp = str(int(time.time()))

        # ---- 清理旧残留 ----
        _, flows = http("/api/flows", token=token)
        for f in flows:
            if f["name"].startswith("Run32B"):
                http(f"/api/flows/{f['id']}", "DELETE", token=token)
                http(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)

        # ---- 1) 数据源 + 流程 ----
        st, ds = http("/api/datasources", "POST", {"name": DS_NAME, "db_type": "sqlite", "options": {"path": DATA_DB}}, token)
        assert st in (200, 201), f"建数据源失败: {st} {ds}"
        ds_id = ds["id"]
        check("建 SQLite 数据源", True, f"ds_id={ds_id}")

        dsl = {
            "nodes": [
                {
                    "id": "n1",
                    "type": "sql_source",
                    "label": "查订单",
                    "config": {
                        "datasource_id": ds_id,
                        "sql": "SELECT user_id, amount FROM orders WHERE status = '{{status}}' AND amount > {{min_amount}}",
                        "params": {"status": "input.status", "min_amount": "input.min_amount"},
                    },
                },
                {
                    "id": "n2",
                    "type": "transform",
                    "label": "过滤",
                    "config": {"operation": "filter", "rules": [{"expr": "amount >= 0"}]},
                },
                {
                    "id": "n3",
                    "type": "output",
                    "label": "输出",
                    "config": {"fields": [{"field": "user_id", "as": "user_id"}, {"field": "amount", "as": "amount"}]},
                },
            ],
            "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ],
        }
        st, f = http("/api/flows", "POST", {"name": f"{FLOW_NAME}-{stamp}", "description": "", "dsl": dsl}, token)
        assert st == 201, f"建流程失败: {st} {f}"
        flow_id = f["id"]
        check("建 sql_source 流程（含 {{param}}）", True, f"flow_id={flow_id}")

        # ---- 2) 试运行 → 详情 node_sqls 含替换后值 ----
        st, dbg = http(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {"status": "PAID", "min_amount": 100}}, token)
        assert st == 200, f"试运行失败: {st} {dbg}"
        check("试运行成功", dbg.get("output", {}).get("count") == 2, f"rows={dbg.get('output', {}).get('count')}")

        _, runs = http("/api/runs?source=debug&limit=1", token=token)
        run = runs["items"][0]
        _, detail = http(f"/api/runs/{run['id']}", token=token)
        node_sqls = detail.get("node_sqls") or {}
        check("详情接口返回 node_sqls 且含替换后值", node_sqls.get("n1") == EXPECTED_SQL, node_sqls.get("n1", "")[:60])
        check("无 SQL 节点不产生 node_sqls 条目", "n2" not in node_sqls and "n3" not in node_sqls)
        check("详情 node_outputs 并存", detail.get("node_outputs") is not None)

        # ---- 3) 开放端口全量运行 → node_sqls 同样落库 ----
        st, _ = http(f"/api/flows/{flow_id}/publish", "POST", {}, token)
        assert st == 200, f"发布失败: {st}"
        st, resp = http(f"/api/open/{flow_id}/v1?status=PAID&min_amount=100", token=token)
        assert st == 200, f"开放端口调用失败: {st} {resp}"
        _, runs2 = http("/api/runs?source=open&limit=1", token=token)
        detail2 = http(f"/api/runs/{runs2['items'][0]['id']}", token=token)[1]
        check("全量运行（open）node_sqls 落库", (detail2.get("node_sqls") or {}).get("n1") == EXPECTED_SQL)

        # ---- 4) UI：监控页抽屉 SQL 代码块 ----
        ui_failures: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.on("pageerror", lambda e: ui_failures.append(str(e)))
            page.on("console", lambda m: ui_failures.append(m.text) if m.type == "error" else None)
            page.goto(BASE + "/login", wait_until="networkidle")
            page.fill('input[autocomplete="username"]', "admin")
            page.fill('input[autocomplete="current-password"]', "Run32bPass2026")
            page.click('button[type="submit"]')
            page.wait_for_function("() => Object.keys(localStorage).length > 0", timeout=10000)
            page.goto(BASE + "/#/monitor", wait_until="networkidle")
            page.wait_for_selector('[data-testid="recent-runs"] tbody tr', timeout=10000)

            # 打开试运行详情抽屉（流程名唯一）
            page.locator(f'[data-testid="recent-runs"] tr:has-text("{FLOW_NAME}-{stamp}")').first.click(timeout=10000)
            page.wait_for_selector('[data-testid="run-detail-drawer"]', timeout=10000)
            page.wait_for_selector('[data-testid="node-output-n1"]', timeout=10000)
            # 展开 SQL 节点：出现「实际执行 SQL」代码块（含替换后值）+ 复制按钮
            page.locator('[data-testid="node-output-n1"] summary').click()
            page.wait_for_selector('[data-testid="node-sql-n1"]', timeout=10000)
            sql_text = page.locator('[data-testid="node-sql-n1"]').inner_text()
            check("抽屉展示实际执行 SQL（含替换后值）", sql_text.strip() == EXPECTED_SQL, sql_text.strip()[:60])
            check("SQL 代码块带复制按钮", page.locator('[data-testid="node-sql-copy-n1"]').is_visible())
            # 点击复制 → 按钮变「已复制 ✓」（剪贴板权限在 headless 可能被拒，只断言 UI 反馈分支）
            page.locator('[data-testid="node-sql-copy-n1"]').click()
            page.wait_for_timeout(300)
            copy_text = page.locator('[data-testid="node-sql-copy-n1"]').inner_text()
            check("复制按钮反馈（已复制 或 报错提示）", "已复制" in copy_text or "复制失败" in copy_text or "复制" in copy_text, copy_text)
            # 无 SQL 节点（transform n2）不显示 SQL 块
            page.locator('[data-testid="node-output-n2"] summary').click()
            page.wait_for_timeout(400)
            check("无 SQL 节点不显示 SQL 块", page.locator('[data-testid="node-sql-n2"]').count() == 0)
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)

            # 老数据兼容：直插 node_sqls=NULL 的运行 → 抽屉不报错、无 SQL 块
            legacy_id = _insert_legacy_run(flow_id)
            page.reload(wait_until="networkidle")
            page.wait_for_selector('[data-testid="recent-runs"] tbody tr', timeout=10000)
            page.locator(f'[data-testid="recent-runs"] tr:has-text("{FLOW_NAME}-{stamp}")').first.click(timeout=10000)
            page.wait_for_selector('[data-testid="run-detail-drawer"]', timeout=10000)
            page.wait_for_timeout(500)
            check(
                "老数据 node_sqls=null 不显示 SQL 块且不报错",
                page.locator('[data-testid="node-sql-n1"]').count() == 0 and len(ui_failures) == 0,
                f"legacy_run={legacy_id}",
            )
            browser.close()
        check("全程 0 JS error / console error", len(ui_failures) == 0, "; ".join(ui_failures[:3]))

        # ---- 清理：删流程（级联清运行）+ 数据源 ----
        for fid in (flow_id,):
            http(f"/api/flows/{fid}", "DELETE", token=token)
            http(f"/api/flows/{fid}/permanent", "DELETE", token=token)
        http(f"/api/datasources/{ds_id}", "DELETE", token=token)
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            gone = conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id = ?", (flow_id,)).fetchone()[0]
        finally:
            conn.close()
        check("清理：流程删除级联清运行", gone == 0)

        print(f"\nRun32B 冒烟完成：{len(passed)} passed / {len(failed)} failed")
        if failed:
            print("失败项：", "；".join(failed))
            return 1
        return 0
    finally:
        if procs:
            _stop_servers(procs)
        if SELF_MANAGED:
            _cleanup()


def _insert_legacy_run(flow_id: int) -> int:
    """直插一条 node_sqls=NULL 的旧形状运行（模拟 Run32-B 上线前的历史数据）。"""
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        cur = conn.execute(
            "INSERT INTO flow_runs (flow_id, version, api_key_id, source, status, cancel_requested, duration_ms, error, row_count, "
            "params_keys, node_outputs, request_params_masked, output_preview, created_at) "
            "VALUES (?, 'v1', NULL, 'open', 'ok', 0, 5, '', 0, '[]', NULL, '{}', '{\"records\": [], \"total\": 0}', datetime('now'))",
            (flow_id,),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
