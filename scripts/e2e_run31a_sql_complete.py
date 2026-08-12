#!/usr/bin/env python3
"""Run31-A E2E 冒烟：SQL 编辑器表名/字段自动补全全链路（全新隔离库 + O4 首登改密适配）。

覆盖（验收标准逐条，断言 >= 15）：
1) 全新库首登：admin/admin123 → must_change_password=true → UI 改密清标志（O4 适配）；
2) 预置 SQLite 数据文件（users/orders 两表）+ API 建数据源（sqlite）；
3) API 建 2 流程：流程1 = sql_source 节点（空 SQL、未选数据源）；流程2 = 无数据源节点；
4) 编辑器打开 → 点选 sql_source 节点 → UI 下拉选数据源 → 表结构树加载 users/orders；
5) SQL 框输入 FROM 触发补全浮层（候选 = 两表）→ 输入 us 过滤到 users → Tab 补全
   → 断言 SQL 值 = "FROM users"；
6) 继续输入 u WHERE u. → 别名识别（u → users）→ 候选 = users 4 字段（无 orders 字段）
   → 输入 em 过滤到 email → Enter 补全 → 断言 SQL 值含 u.email；
7) 输入 JOIN → 浮层再现（两表）→ Esc 关闭断言浮层消失；Ctrl+Space 手动触发 → Esc 关闭；
8) 无数据源节点（流程2）输入 FROM → 浮层不弹（静默不打扰）；
9) 全程 0 JS error；结束清理端口（5300/8050）、临时隔离库与数据文件。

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
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run31a_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

# SQLite 数据源指向的真实数据文件（预置 users/orders 两表）
DATA_DB = sys.argv[4] if len(sys.argv) > 4 else f"/tmp/datasail_run31a_data_{int(time.time())}.db"

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run31aPass2026"
JWT_SECRET = "run31a-secret-0123456789abcdef"

FLOW1 = "Run31A-SQL补全冒烟"
FLOW2 = "Run31A-无数据源冒烟"
DS_NAME = "Run31A冒烟SQLite"

# users 表字段（别名补全断言基准）；orders 字段不应混入
USERS_FIELDS = ["email", "id", "name", "status"]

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
    """预置数据源真实库：users/orders 两表（别名补全/字段补全断言依赖）。"""
    try:
        conn = sqlite3.connect(DATA_DB, timeout=10)
        conn.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT,
                status TEXT
            );
            INSERT INTO users (id, name, email, status) VALUES
                (1, '张三', 'zhang@example.com', 'active'),
                (2, '李四', 'li@example.com', 'inactive');
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                amount REAL,
                created_at TEXT
            );
            INSERT INTO orders (id, user_id, amount, created_at) VALUES
                (1, 1, 99.5, '2026-08-01'),
                (2, 2, 12.0, '2026-08-02');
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
    b_log = open(f"/tmp/run31a-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5300"  # 前端直连后端（不经代理）
    f_log = open(f"/tmp/run31a-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8050", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run31a-backend-{os.getpid()}.log').read()[-800:]}")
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


def _focus_sql_editor(page):
    """聚焦 SQL textarea 并把光标放到末尾（点按可能落在任意行，显式归位保证输入顺序）。"""
    page.click("[data-testid=sql-editor]")
    page.evaluate(
        """() => {
            const el = document.querySelector('[data-testid=sql-editor]');
            el.focus();
            el.setSelectionRange(el.value.length, el.value.length);
        }"""
    )


def _popup_item_names(page) -> list[str]:
    """补全候选名（取每项第一个 span——名称；字段类型 span 不参与断言）。"""
    return page.locator("[data-testid=sql-complete-item] > span:first-child").all_text_contents()


# ---------- 冒烟主体 ----------

def main() -> int:
    procs: list[subprocess.Popen] = []
    if SELF_MANAGED:
        print(f"== Run31-A 自管模式：隔离库 {META_DB} / 数据文件 {DATA_DB}，启动 5300/8050 ==")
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
        print(f"== Run31-A 外部模式：{BASE} / {API} / {META_DB} / {DATA_DB} ==")
        if not os.path.exists(DATA_DB):
            if not _make_data_db():
                return 1

    try:
        # ---------- 0) 全新库首登（O4 改密适配前置） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        check("默认登录 200（全新库默认口令）", st == 200, str(st))
        check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)
        ui_token = login.get("access_token", "")

        # ---------- 1) 预置数据 + API 建数据源 / 2 流程 ----------
        st, ds = http("/api/datasources", "POST", {
            "name": DS_NAME, "db_type": "sqlite", "database": DATA_DB,
            "host": "", "port": 0, "username": "", "password": "", "options": {}, "tags": [],
        }, ui_token)
        check("API 建数据源 201", st == 201, str(st))
        ds_id = ds.get("id")
        st, tb = http(f"/api/datasources/{ds_id}/tables", token=ui_token)
        tnames = sorted(t["name"] for t in tb.get("tables", []))
        check("数据源表结构含 users/orders 两表", st == 200 and tnames == ["orders", "users"], str(tnames))

        st, f1 = http("/api/flows", "POST", {
            "name": FLOW1, "description": "Run31-A 冒烟：SQL 补全",
            "dsl": {"nodes": [{
                "id": "n1", "type": "sql_source", "position": {"x": 120, "y": 120},
                "config": {"sql": "SELECT * FROM "},
            }], "edges": []},
        }, ui_token)
        check("API 建流程1（sql_source 节点）201", st == 201, str(st))
        st, f2 = http("/api/flows", "POST", {
            "name": FLOW2, "description": "Run31-A 冒烟：无数据源",
            "dsl": {"nodes": [{
                "id": "n1", "type": "sql_source", "position": {"x": 120, "y": 120},
                "config": {"sql": "SELECT * FROM "},
            }], "edges": []},
        }, ui_token)
        check("API 建流程2（无数据源节点）201", st == 201, str(st))
        f1_id, f2_id = f1.get("id"), f2.get("id")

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

            # ---------- 3) 流程1：点选 sql_source 节点 → UI 选数据源 → 表结构树加载 ----------
            page.goto(BASE + f"/#/flows/{f1_id}")
            page.wait_for_selector('[data-node-type="sql_source"]', timeout=30000)
            check("编辑器打开：sql_source 节点卡渲染", True)
            page.click('[data-node-type="sql_source"]')
            page.wait_for_selector("[data-testid=sql-editor]", timeout=30000)

            # UI 选择数据源（下拉 → 点选项）。注意页面还有「参数预设」等禁用态 Select，
            # 数据源下拉是面板内唯一 enabled 的 ds-select
            page.locator("[data-testid=ds-select]:not([disabled])").first.click()
            page.wait_for_selector(f"button:has-text('{DS_NAME}')", timeout=15000)
            page.click(f"button:has-text('{DS_NAME}')")
            page.wait_for_selector("[data-testid=schema-tree]", timeout=10000)
            page.locator("[data-testid=schema-tree]").get_by_text("users", exact=False).first.wait_for(timeout=15000)
            check("UI 选择数据源 → 表结构树加载 users", True)

            # ---------- 4) FROM 触发表补全 → 过滤 → Tab 落地 ----------
            _focus_sql_editor(page)
            # 清空预置 SQL（Select All + Delete），从空框输入保证断言值确定性
            page.keyboard.press("Meta+a")
            page.keyboard.press("Backspace")
            page.wait_for_timeout(200)
            page.keyboard.type("FROM ")
            page.wait_for_selector("[data-testid=sql-complete-popup]", timeout=5000)
            check("输入 FROM 触发补全浮层", True)
            items = _popup_item_names(page)
            check("候选含 orders + users 两表", items == ["orders", "users"], str(items))
            page.keyboard.type("us")
            page.wait_for_timeout(250)
            items = _popup_item_names(page)
            check("输入 us → 过滤到 users 单项", items == ["users"], str(items))
            page.keyboard.press("Tab")
            page.wait_for_timeout(300)
            val = page.input_value("[data-testid=sql-editor]")
            check("Tab 补全 → SQL 值 = FROM users", val == "FROM users", val)

            # ---------- 5) 别名识别字段补全：u WHERE u. → users 4 字段 → em → Enter ----------
            page.keyboard.type(" u WHERE u.")
            page.wait_for_selector("[data-testid=sql-complete-popup]", timeout=5000)
            items = _popup_item_names(page)
            check("u. 别名识别 → 候选 = users 4 字段（无 orders 字段）",
                  items == USERS_FIELDS, str(items))
            page.keyboard.type("em")
            page.wait_for_timeout(250)
            items = _popup_item_names(page)
            check("输入 em → 过滤到 email", items == ["email"], str(items))
            page.keyboard.press("Enter")
            page.wait_for_timeout(300)
            val = page.input_value("[data-testid=sql-editor]")
            check("Enter 补全 → SQL 值含 u.email", "u.email" in val, val)

            # ---------- 6) JOIN 触发 → Esc 关闭；Ctrl+Space 手动触发 → Esc 关闭 ----------
            page.keyboard.type(" JOIN ")
            page.wait_for_selector("[data-testid=sql-complete-popup]", timeout=5000)
            items = _popup_item_names(page)
            check("输入 JOIN → 浮层再现（两表）", items == ["orders", "users"], str(items))
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=sql-complete-popup]", state="detached", timeout=5000)
            check("Esc 关闭 → 补全浮层消失", True)

            page.keyboard.press("Control+Space")
            page.wait_for_selector("[data-testid=sql-complete-popup]", timeout=5000)
            items = _popup_item_names(page)
            check("Ctrl+Space 手动触发 → 浮层出现（两表）", items == ["orders", "users"], str(items))
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=sql-complete-popup]", state="detached", timeout=5000)
            check("Esc 再次关闭浮层", True)

            # ---------- 7) 流程2：无数据源节点 → 输入 FROM 不弹浮层（静默） ----------
            page.goto(BASE + f"/#/flows/{f2_id}")
            # 流程1 有未保存修改 → 未保存离开确认弹窗 → 放弃修改并离开
            leave_btn = page.locator("button:has-text('放弃修改并离开')")
            if leave_btn.count() > 0:
                leave_btn.click()
                page.wait_for_selector("button:has-text('放弃修改并离开')", state="detached", timeout=10000)
            page.wait_for_selector('[data-node-type="sql_source"]', timeout=30000)
            page.click('[data-node-type="sql_source"]')
            page.wait_for_selector("[data-testid=sql-editor]", timeout=30000)
            page.wait_for_selector('[data-testid=schema-tree] >> text=选择数据源后自动加载', timeout=10000)
            check("无数据源节点：表结构区提示选择数据源", True)
            _focus_sql_editor(page)
            page.keyboard.type("FROM ")
            page.wait_for_timeout(800)
            n = page.locator("[data-testid=sql-complete-popup]").count()
            check("无数据源节点输入 FROM → 不弹补全浮层（静默）", n == 0, f"count={n}")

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
