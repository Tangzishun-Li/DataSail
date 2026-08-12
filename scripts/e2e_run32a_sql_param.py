#!/usr/bin/env python3
"""Run32-A E2E 冒烟：SQL 节点参数自动提取（{{name}} → 一键映射/声明 + 试运行全链路）。

覆盖（验收标准逐条，断言 >= 16）：
1) 全新库首登：admin/admin123 → must_change_password=true → UI 改密清标志（O4 适配）；
2) 预置 SQLite 数据文件（users 两行：张三/active、李四/inactive）+ API 建数据源；
3) API 建流程1（start 声明 b + sql_source 含 {{a}}/{{b}} + output，边 n0→n1→n2）；
   API 建流程2（sql_source 手写 params {a:"input.custom"}，无 start 节点）；
4) 流程1：点选 sql_source 节点 → 参数提取列表 = a「未映射」+ b「流程已声明」（接线状态实时显示）；
5) 点「提取参数」→ cfg.params 自动生成 {a:"input.a", b:"input.b"}，双徽标翻转为「已接线」；
6) 再点「提取参数」→ 幂等：提示无需变更、列表不重复（不覆盖手写习惯）；
7) 点「同步到流程参数」→ 开始节点补 a 声明（b 已有声明不动，按钮随后禁用）；
8) 试运行参数栏填 b=张三 / a=active → 试运行 → 成功徽标 + 输出 1 条含张三（render_sql_template 语义对照）；
9) API 复核落库 DSL：n1.config.params == {a:"input.a", b:"input.b"}；n0 声明 [b, a] 且 a 带「一键提取」说明；
10) 流程2：a「已接线」+ b「未映射」→ 提取 → 仅补 b:"input.b"，手写 a:"input.custom" 原样保留；
    无开始节点 → 同步按钮禁用；保存后 API 复核 params 未覆盖；
11) 全程 0 JS error；结束清理端口（5300/8050）、临时隔离库与数据文件。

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
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run32a_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

# SQLite 数据源指向的真实数据文件（users 两行，参数试运行断言依赖）
DATA_DB = sys.argv[4] if len(sys.argv) > 4 else f"/tmp/datasail_run32a_data_{int(time.time())}.db"

PASSWORD = "admin123"
NEW_PWD = "Run32aPass2026"
JWT_SECRET = "run32a-secret-0123456789abcdef"

FLOW1 = "Run32A-参数提取冒烟"
FLOW2 = "Run32A-手写映射保留"
DS_NAME = "Run32A冒烟SQLite"

SQL1 = "SELECT id, name, status FROM users WHERE status = '{{a}}' AND name = '{{b}}'"
SQL2 = "SELECT id, name, status FROM users WHERE status = '{{a}}' OR name = '{{b}}'"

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
    """预置数据源真实库：users 表（张三/active、李四/inactive，参数试运行断言依赖）。"""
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
    b_log = open(f"/tmp/run32a-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5300"  # 前端直连后端（不经代理）
    f_log = open(f"/tmp/run32a-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8050", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run32a-backend-{os.getpid()}.log').read()[-800:]}")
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


def _param_item(page, name: str):
    """属性面板参数提取列表中的单项（按 {{name}} 定位，返回该行 locator）。"""
    return page.locator("[data-testid=sql-param-item]", has_text=f"{{{{{name}}}}}").first


def _param_statuses(page) -> list[tuple[str, str]]:
    """[(参数名, data-status)] 按列表顺序。"""
    out = []
    for item in page.locator("[data-testid=sql-param-item]").all():
        text = item.inner_text()
        name = text.split("{{")[1].split("}}")[0] if "{{" in text else text
        out.append((name, item.get_attribute("data-status")))
    return out


# ---------- 冒烟主体 ----------


def main() -> int:
    procs: list[subprocess.Popen] = []
    if SELF_MANAGED:
        print(f"== Run32-A 自管模式：隔离库 {META_DB} / 数据文件 {DATA_DB}，启动 5300/8050 ==")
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
        print(f"== Run32-A 外部模式：{BASE} / {API} / {META_DB} / {DATA_DB} ==")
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

        # 流程1：start（声明 b）+ sql_source（SQL 含 {{a}}/{{b}}，无 params）+ output，边 n0→n1→n2
        st, f1 = http("/api/flows", "POST", {
            "name": FLOW1, "description": "Run32-A 冒烟：参数提取",
            "dsl": {"nodes": [
                {"id": "n0", "type": "start", "position": {"x": 60, "y": 120},
                 "config": {"params": [{"name": "b", "type": "string", "required": False, "default": None, "description": "b 说明"}]}},
                {"id": "n1", "type": "sql_source", "position": {"x": 280, "y": 120},
                 "config": {"datasource_id": ds_id, "sql": SQL1, "params": {}}},
                {"id": "n2", "type": "output", "position": {"x": 500, "y": 120},
                 "config": {"fields": []}},
            ], "edges": [
                {"id": "e0", "source": "n0", "target": "n1"},
                {"id": "e1", "source": "n1", "target": "n2"},
            ]},
        }, ui_token)
        check("API 建流程1（start+sql_source+output）201", st == 201, str(st))
        f1_id = f1.get("id")

        # 流程2：sql_source 手写 params {a:"input.custom"}，无 start 节点
        st, f2 = http("/api/flows", "POST", {
            "name": FLOW2, "description": "Run32-A 冒烟：手写映射保留",
            "dsl": {"nodes": [
                {"id": "n1", "type": "sql_source", "position": {"x": 280, "y": 120},
                 "config": {"datasource_id": ds_id, "sql": SQL2, "params": {"a": "input.custom"}}},
            ], "edges": []},
        }, ui_token)
        check("API 建流程2（手写 params）201", st == 201, str(st))
        f2_id = f2.get("id")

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

            # ---------- 3) 流程1：点选 sql_source → 参数提取列表实时状态 ----------
            # 注意：NodePalette 按钮也有 data-node-type 属性（且渲染在画布上方），
            # 必须用 .react-flow__node[data-id=...] 限定画布节点，否则点到节点库会新建默认节点
            page.goto(BASE + f"/#/flows/{f1_id}")
            page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=30000)
            page.click('.react-flow__node[data-id="n1"]')
            page.wait_for_selector("[data-testid=sql-editor]", timeout=30000)
            val = page.input_value("[data-testid=sql-editor]")
            check("SQL 编辑器加载预置 SQL（含 {{a}}/{{b}}）", SQL1 == val, val)
            page.wait_for_selector("[data-testid=sql-param-list]", timeout=10000)
            statuses = _param_statuses(page)
            check("参数提取列表 = a(未映射) + b(流程已声明)",
                  statuses == [("a", "unmapped"), ("b", "declared")], str(statuses))
            check("a 显示「未映射」警告徽标", _param_item(page, "a").get_by_text("未映射").count() == 1)
            check("b 显示「流程已声明」徽标", _param_item(page, "b").get_by_text("流程已声明").count() == 1)
            check("同步按钮可用（a 未声明）", not page.locator("[data-testid=sync-start-params-btn]").is_disabled())

            # ---------- 4) 一键提取：cfg.params 自动生成 {a:"input.a", b:"input.b"} ----------
            page.click("[data-testid=extract-params-btn]")
            page.wait_for_selector("text=已接线 2 个参数", timeout=10000)
            check("提取反馈：已接线 2 个参数：input.a、input.b", True)
            page.wait_for_selector("[data-testid=sql-param-a-mapped]", timeout=5000)
            statuses = _param_statuses(page)
            check("提取后双徽标翻转为「已接线」", statuses == [("a", "mapped"), ("b", "mapped")], str(statuses))

            # ---------- 5) 幂等：再点提取 → 无需变更、不重复 ----------
            page.click("[data-testid=extract-params-btn]")
            page.wait_for_selector("text=所有参数均已接线，无需变更", timeout=5000)
            check("重复提取幂等：提示无需变更", True)
            n_items = page.locator("[data-testid=sql-param-item]").count()
            check("列表不重复（仍 2 项）", n_items == 2, f"count={n_items}")

            # ---------- 6) 一键同步：开始节点补 a 声明（b 已有声明不动） ----------
            page.click("[data-testid=sync-start-params-btn]")
            page.wait_for_selector("text=已同步 1 个参数声明到「开始」节点：a", timeout=10000)
            check("同步反馈：已同步 a 声明到「开始」节点", True)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=sync-start-params-btn]')?.disabled === true",
                timeout=10000,
            )
            check("同步后按钮禁用（SQL 参数均已声明）", True)

            # ---------- 7) 试运行：填参（b=张三 / a=active）→ 成功链 ----------
            # 参数栏由「开始」节点声明驱动（顺序：b 先声明、a 后同步追加）
            inputs = page.locator('input[class*="w-40"]')
            inputs.nth(0).wait_for(timeout=10000)
            check("试运行参数栏出现 2 个输入框", inputs.count() == 2, f"count={inputs.count()}")
            inputs.nth(0).fill("张三")
            inputs.nth(1).fill("active")
            page.click('button:has-text("试运行")')
            page.wait_for_selector("[data-testid=debug-panel]", timeout=30000)
            page.wait_for_selector("[data-testid=debug-panel] >> text=成功", timeout=20000)
            check("试运行成功徽标出现", True)
            panel = page.locator("[data-testid=debug-panel]")
            check("结果输出 1 条", "输出 1 条" in panel.inner_text(), panel.inner_text()[:120])
            check("结果行含张三（参数绑定正确渲染）", panel.get_by_text("张三", exact=True).count() >= 1)
            check("无错误面板", page.locator("[data-testid=debug-panel-error]").count() == 0)

            # ---------- 8) API 复核落库 DSL（试运行自动保存后；DSL 走 /dsl 端点） ----------
            st, dsl = http(f"/api/flows/{f1_id}/dsl", token=ui_token)
            nodes = {n["id"]: n for n in dsl.get("nodes", [])}
            got_params = nodes["n1"].get("config", {}).get("params")
            check("落库 cfg.params == {a:input.a, b:input.b}",
                  got_params == {"a": "input.a", "b": "input.b"}, str(got_params))
            sp = nodes["n0"].get("config", {}).get("params", [])
            names = [x["name"] for x in sp]
            check("开始节点声明 [b, a]（a 追加、b 保留）", names == ["b", "a"], str(names))
            a_decl = next((x for x in sp if x["name"] == "a"), None)
            check("a 声明带「一键提取」说明",
                  bool(a_decl and a_decl.get("description") == "由 SQL 参数一键提取"), str(a_decl))
            b_decl = next((x for x in sp if x["name"] == "b"), None)
            check("b 原有声明原样保留",
                  bool(b_decl and b_decl.get("description") == "b 说明"), str(b_decl))

            # ---------- 9) 流程2：手写映射保留 + 无开始节点同步禁用 ----------
            page.goto(BASE + f"/#/flows/{f2_id}")
            leave_btn = page.locator("button:has-text('放弃修改并离开')")
            if leave_btn.count() > 0:
                leave_btn.click()
                page.wait_for_selector("button:has-text('放弃修改并离开')", state="detached", timeout=10000)
            page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=30000)
            page.click('.react-flow__node[data-id="n1"]')
            page.wait_for_selector("[data-testid=sql-param-list]", timeout=10000)
            statuses = _param_statuses(page)
            check("流程2：a 已接线 + b 未映射", statuses == [("a", "mapped"), ("b", "unmapped")], str(statuses))
            check("无开始节点 → 同步按钮禁用", page.locator("[data-testid=sync-start-params-btn]").is_disabled())
            page.click("[data-testid=extract-params-btn]")
            page.wait_for_selector("text=已接线 1 个参数：input.b", timeout=10000)
            check("提取仅补 b:input.b（手写 a 不动）", True)
            # 保存后 API 复核
            page.keyboard.press("Meta+s")
            page.wait_for_selector("text=已保存", timeout=15000)
            st, dsl2 = http(f"/api/flows/{f2_id}/dsl", token=ui_token)
            n1 = next(n for n in dsl2.get("nodes", []) if n["id"] == "n1")
            got = n1.get("config", {}).get("params")
            check("落库 params == {a:input.custom, b:input.b}（手写映射未被覆盖）",
                  got == {"a": "input.custom", "b": "input.b"}, str(got))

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
