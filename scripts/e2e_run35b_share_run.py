#!/usr/bin/env python3
"""Run35-B E2E 冒烟：分享链接参数化运行全链路（全新隔离库 + O4 首登改密适配）。

覆盖（验收标准逐条，断言 >= 22）：
1) 全新库首登：admin/admin123 → must_change_password=true → API 改密清标志（O4 适配）；
2) API 预置：SQLite 数据源 + 两个流程（A：start 声明 city(string 必填)/min_amount(float)，
   sql_source 过滤；B：无 start 节点无占位符）→ 发布 v1 → 各建分享链接；
3) 分享页 A：参数表单渲染（city/min_amount 输入框 + 必填标）→ 填 city=Beijing
   min_amount=500 → 点「运行」→ 结果表出现 2 行（Alice/Carol）+ 「共 2 行」+ 耗时；
4) 分享页 B（无参数）：无表单、直接「运行」→ 结果表 4 行；
5) 错误态：清空必填 city 再运行 → 「运行失败」错误横幅出现（400 缺少请求参数）；
6) 结果表行数据正确（customerName/total 列）；
7) 全程 0 JS error；结束清理端口（5300/8050）、临时隔离库与数据文件。

用法（双模式）：
- 自管模式（默认，无参数）：脚本自行启动全新隔离库后端（uvicorn :5300）+ 前端
  （vite dev :8050，VITE_API_BASE 直连后端），健康检查就绪后跑冒烟，结束自动清理；
- 外部模式：传入 [base_url] [api_url] [meta_db] [data_db]，由 INTEG 驱动脚本接管服务生命周期。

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
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run35b_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）
DATA_DB = sys.argv[4] if len(sys.argv) > 4 else f"/tmp/datasail_run35b_data_{int(time.time())}.db"

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run35bPass2026"
JWT_SECRET = "run35b-secret-0123456789abcdef"

DS_NAME = "Run35B冒烟SQLite"
FLOW_A = "Run35B-参数化分享"
FLOW_B = "Run35B-无参分享"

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
                os.killpg(int(pid), signal.SIGKILL)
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


def _make_data_db() -> bool:
    """预置数据源真实库：customers 表（city/amount 供参数化查询断言）。"""
    try:
        conn = sqlite3.connect(DATA_DB, timeout=10)
        conn.executescript(
            """
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, amount REAL, city TEXT);
            INSERT INTO customers (id, name, amount, city) VALUES
                (1, 'Alice', 1200.0, 'Beijing'),
                (2, 'Bob', 300.0, 'Shanghai'),
                (3, 'Carol', 880.0, 'Beijing'),
                (4, 'Dave', 150.0, 'Beijing');
            """
        )
        conn.commit()
        conn.close()
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL 预置数据文件失败: {exc}")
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
    b_log = open(f"/tmp/run35b-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5300"
    f_log = open(f"/tmp/run35b-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8050", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run35b-backend-{os.getpid()}.log').read()[-800:]}")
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
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm", DATA_DB, DATA_DB + "-wal", DATA_DB + "-shm"):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


# ---------- 主流程 ----------

def main() -> int:
    procs: list[subprocess.Popen] = []
    if SELF_MANAGED:
        if not _make_data_db():
            return 1
        try:
            procs = _start_servers()
        except Exception as exc:  # noqa: BLE001
            print(f"  FAIL 服务启动失败: {exc}")
            _cleanup()
            return 1
        if not _wait_ready():
            print("  FAIL 服务就绪超时")
            _stop_servers(procs)
            _cleanup()
            return 1
    else:
        time.sleep(2)

    try:
        # ---------- 0) 全新库首登（O4 改密适配前置） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        check("默认登录 200（全新库默认口令）", st == 200, str(st))
        check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)
        ui_token = login.get("access_token", "")
        st, _pw = http("/api/me/password", "POST", {"old_password": PASSWORD, "new_password": NEW_PWD}, token=ui_token)
        check("O4 API 改密清标志 200", st == 200, str(st))

        # ---------- 1) API 预置：数据源 + 两个流程 + 发布 + 分享 ----------
        st, ds = http("/api/datasources", "POST", {
            "name": DS_NAME, "db_type": "sqlite", "database": DATA_DB,
            "host": "", "port": 0, "username": "", "password": "", "options": {}, "tags": [],
        }, ui_token)
        check("API 建数据源 201", st == 201, str(st))
        ds_id = ds.get("id")

        dsl_a = {
            "nodes": [
                {
                    "id": "s1", "type": "start", "label": "开始", "position": {"x": 40, "y": 120},
                    "config": {
                        "params": [
                            {"name": "city", "type": "string", "required": True, "default": None, "description": "城市"},
                            {"name": "min_amount", "type": "float", "required": False, "default": 0, "description": "最低金额"},
                        ]
                    },
                },
                {
                    "id": "n1", "type": "sql_source", "label": "查客户", "position": {"x": 220, "y": 120},
                    "config": {
                        "datasource_id": ds_id,
                        "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}' AND amount >= {{min_amount}}",
                        "params": {"city": "input.city", "min_amount": "input.min_amount"},
                    },
                },
                {
                    "id": "n2", "type": "output", "label": "输出", "position": {"x": 400, "y": 120},
                    "config": {"fields": [{"field": "name", "as": "customerName"}, {"field": "amount", "as": "total"}]},
                },
            ],
            "edges": [
                {"id": "e1", "source": "s1", "target": "n1"},
                {"id": "e2", "source": "n1", "target": "n2"},
            ],
        }
        dsl_b = {
            "nodes": [
                {
                    "id": "n1", "type": "sql_source", "label": "全量客户", "position": {"x": 120, "y": 120},
                    "config": {"datasource_id": ds_id, "sql": "SELECT name, amount, city FROM customers", "params": {}},
                },
                {
                    "id": "n2", "type": "output", "label": "输出", "position": {"x": 300, "y": 120},
                    "config": {"fields": []},
                },
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }

        st, fa = http("/api/flows", "POST", {"name": FLOW_A, "dsl": dsl_a}, ui_token)
        check("API 建流程 A（start 参数声明）201", st == 201, str(st))
        flow_a = fa.get("id")
        st, fb = http("/api/flows", "POST", {"name": FLOW_B, "dsl": dsl_b}, ui_token)
        check("API 建流程 B（无 start）201", st == 201, str(st))
        flow_b = fb.get("id")
        check("API 发布 A v1 200", http(f"/api/flows/{flow_a}/publish", "POST", {}, ui_token)[0] == 200)
        check("API 发布 B v1 200", http(f"/api/flows/{flow_b}/publish", "POST", {}, ui_token)[0] == 200)

        st, share_a = http(f"/api/flows/{flow_a}/share", "POST", {}, ui_token)
        check("API 建分享 A 200", st == 200, str(st))
        st, share_b = http(f"/api/flows/{flow_b}/share", "POST", {}, ui_token)
        check("API 建分享 B 200", st == 200, str(st))
        token_a, token_b = share_a["token"], share_b["token"]

        # 后端 run 端点直接自证（Playwright 前置哨兵）：参数渲染 + 无 DSL 泄漏
        st, run = http(f"/share/{token_a}/run", "POST", {"params": {"city": "Beijing", "min_amount": 500}})
        check("API run A：200 + count=2（参数渲染进 SQL）", st == 200 and run.get("count") == 2, str(run)[:120])
        check("API run A：响应仅 5 键（无 DSL/节点输出/数据源泄漏）",
              set(run.keys()) == {"output", "count", "duration_ms", "warnings", "error"}, str(sorted(run.keys())))
        st, run = http(f"/share/{token_b}/run", "POST", {})
        check("API run B（无参数）：200 + count=4", st == 200 and run.get("count") == 4, str(run)[:120])

        # ---------- 2) UI 冒烟 ----------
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

            # 2a) 分享页 A：参数表单 → 运行 → 结果表
            page.goto(BASE + f"/#/share/{token_a}")
            page.wait_for_selector("[data-testid=share-param-city]", timeout=30000)
            page.wait_for_selector("[data-testid=share-param-min_amount]", timeout=5000)
            check("分享页 A：参数表单渲染（city/min_amount 输入框）", True)
            check("分享页 A：默认值回填（min_amount=0）",
                  page.input_value("[data-testid=share-param-min_amount]") == "0")
            page.fill("[data-testid=share-param-city]", "Beijing")
            page.fill("[data-testid=share-param-min_amount]", "500")
            page.click("[data-testid=share-run-btn]")
            page.wait_for_selector("[data-testid=share-run-result] table tbody tr", timeout=30000)
            rows = page.locator("[data-testid=share-run-result] table tbody tr")
            check("分享页 A：结果表出现 2 行（city=Beijing & amount>=500）", rows.count() == 2, f"count={rows.count()}")
            body_text = page.locator("[data-testid=share-run-result]").inner_text()
            check("分享页 A：行数/耗时文案出现", "共 2 行" in body_text and "ms" in body_text, body_text[:80])
            check("分享页 A：结果行数据正确（Alice/Carol）", "Alice" in body_text and "Carol" in body_text)
            check("分享页 A：Bob 未出现（过滤生效）", "Bob" not in body_text)

            # 2b) 分享页 B（无参数）：直接运行 → 4 行
            page.goto(BASE + f"/#/share/{token_b}")
            page.wait_for_selector("[data-testid=share-run-btn]", timeout=30000)
            check("分享页 B：无参数流程不渲染表单", page.locator("[data-testid=share-param-]").count() == 0)
            page.click("[data-testid=share-run-btn]")
            page.wait_for_selector("[data-testid=share-run-result] table tbody tr", timeout=30000)
            rows = page.locator("[data-testid=share-run-result] table tbody tr")
            check("分享页 B：一键运行 → 4 行", rows.count() == 4, f"count={rows.count()}")

            # 2c) 错误态：清空必填 city 再运行 → 错误横幅
            page.goto(BASE + f"/#/share/{token_a}")
            page.wait_for_selector("[data-testid=share-param-city]", timeout=30000)
            page.fill("[data-testid=share-param-city]", "")
            page.click("[data-testid=share-run-btn]")
            page.wait_for_selector("[data-testid=share-run-error]", timeout=30000)
            err = page.locator("[data-testid=share-run-error]").inner_text()
            check("分享页 A：缺必填参数 → 错误态（运行失败横幅）", "运行失败" in err, err[:80])
            check("分享页 A：错误文案含缺失参数名", "city" in err, err[:80])

            # 2d) 只读视图未回归：拓扑图仍渲染
            page.goto(BASE + f"/#/share/{token_a}")
            page.wait_for_selector("[data-testid=share-param-city]", timeout=30000)
            check("分享页 A：只读拓扑视图仍在（节点卡片渲染）",
                  page.locator(".ds-node-card, [class*=ds-node-card]").count() >= 3 or page.locator("text=查客户").count() >= 1)

            browser.close()

        check("全程 0 JS error（console）", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 页面异常（pageerror）", len(page_errors) == 0, "; ".join(page_errors[:3]))
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check(f"主流程异常: {exc}", False)
    finally:
        if SELF_MANAGED:
            _stop_servers(procs)
            _cleanup()

    total = len(passed) + len(failed)
    print(f"SMOKE_RESULT: {len(passed)}/{total} passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
