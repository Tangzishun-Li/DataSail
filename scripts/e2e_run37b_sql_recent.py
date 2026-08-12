#!/usr/bin/env python3
"""Run37-B E2E 冒烟：SQL 节点「最近 SQL」历史（localStorage 一键回填）。

覆盖（验收标准逐条，断言 >= 20）：
1) 全新隔离库 + O4 首登改密（admin/admin123 → must_change_password → UI 改密）；
2) API 建流程（sql_source 节点，config 空）→ UI 打开 SQL 节点编辑器；
3) 隐私红线：输入中间态（未失焦）不落 localStorage（datasail:recent-sqls 不存在）；
4) 写 SQL（多行 + {{status}} 模板）→ Tab 失焦提交 → localStorage 第 1 条 == 原样 SQL；
5) 保存 → API 读回 == SQL；reload 重开编辑器 → 「最近」面板出现（localStorage 持久化）；
6) 条目截断显示（单行）+ title 完整内容 tooltip；点击一键回填编辑器（{{param}} 原样）；
7) 时间倒序：新 SQL 在前；重复 SQL 按内容去重置顶（仍 2 条）；
8) 上限 10 条：连写 11 条后恰好 10 条，最新在前、最旧被淘汰；
9) 「清空历史」→ 条目消失 + localStorage key 移除 + 空态提示；重开面板仍空；
10) 全程 0 JS error；结束清理端口（5300/8050）与隔离库。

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
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run37b_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run37bPass2026"
JWT_SECRET = "run37b-secret-0123456789abcdef"

FLOW = "Run37B-SQL最近历史冒烟"

RECENT_KEY = "datasail:recent-sqls"

# 多行 + {{param}} 模板 + 无尾随空白（提交时 trim 后逐字节相等，便于断言）
SQL_A = "SELECT id, name\nFROM users\nWHERE status = '{{status}}' AND id > 0"
SQL_B = "SELECT * FROM orders WHERE amount > 100"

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
    b_log = open(f"/tmp/run37b-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = "http://127.0.0.1:5300"  # 前端直连后端（不经代理）
    f_log = open(f"/tmp/run37b-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", "8050", "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run37b-backend-{os.getpid()}.log').read()[-800:]}")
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
    """清理隔离库残留（幂等：INTEG 外部模式下由驱动脚本传库路径复用）。"""
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm"):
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


def _ls_recents(page) -> list[dict]:
    """读页面 localStorage 的最近 SQL（JSON 数组；key 不存在 → []）。"""
    raw = page.evaluate("(k) => localStorage.getItem(k)", RECENT_KEY)
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


# ---------- 冒烟主体 ----------

def main() -> int:
    procs: list[subprocess.Popen] = []
    if SELF_MANAGED:
        print(f"== Run37-B 自管模式：隔离库 {META_DB}，启动 5300/8050 ==")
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
        print(f"== Run37-B 外部模式：{BASE} / {API} / {META_DB} ==")

    try:
        # ---------- 0) 全新库首登（O4 改密适配前置） ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
        check("默认登录 200（全新库默认口令）", st == 200, str(st))
        check("登录响应 must_change_password=true（O4 新库首登）", login.get("must_change_password") is True)
        ui_token = login.get("access_token", "")

        # ---------- 1) API 建流程（sql_source 节点，预置 SQL_A——引擎校验拒绝空 SQL，历史记录与预置内容无关） ----------
        st, f1 = http("/api/flows", "POST", {
            "name": FLOW, "description": "Run37-B 冒烟：SQL 最近历史",
            "dsl": {"nodes": [{"id": "n1", "type": "sql_source", "position": {"x": 120, "y": 120}, "config": {"sql": SQL_A}}], "edges": []},
        }, ui_token)
        check("API 建流程（sql_source 节点，预置 SQL_A）201", st == 201, str(st))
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

            # ---------- 3) 打开 SQL 节点编辑器 ----------
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector('[data-node-type="sql_source"].ds-node-card', timeout=30000)
            canvas_nodes = page.locator('[data-node-type="sql_source"].ds-node-card')
            check("画布上恰好 1 个 sql_source 节点（未误触节点库添加）", canvas_nodes.count() == 1,
                  f"count={canvas_nodes.count()}")
            canvas_nodes.first.click()
            page.wait_for_selector("[data-testid=sql-editor]", timeout=30000)
            check("编辑器打开：sql_source 节点卡渲染", True)

            # ---------- 4) 隐私红线：中间输入不落盘（未失焦不记录） ----------
            page.fill("[data-testid=sql-editor]", "SELECT 1 FR")
            page.wait_for_timeout(300)
            check("输入中间态未失焦 → localStorage 无最近 SQL（隐私：只存失焦提交）",
                  _ls_recents(page) == [], str(_ls_recents(page)))

            # ---------- 5) 写完整 SQL → Tab 失焦提交 → 最近历史记录（{{param}} 原样） ----------
            page.fill("[data-testid=sql-editor]", SQL_A)
            page.keyboard.press("Tab")  # 失焦提交
            page.wait_for_timeout(300)
            recents = _ls_recents(page)
            check("失焦提交 → localStorage 第 1 条 == SQL（逐字节，含 {{status}} 模板）",
                  len(recents) == 1 and recents[0]["sql"] == SQL_A, f"n={len(recents)}")

            # ---------- 6) 保存 → API 读回 → reload 重开编辑器 → 最近面板出现 ----------
            page.locator("button:has-text('文件')").first.click()
            page.locator('button[title^="保存（"]').first.click()
            check("保存后 API 读回流程 DSL == SQL_A", _wait_flow_sql(flow_id, SQL_A, ui_token), "")

            page.reload()
            page.wait_for_selector('[data-node-type="sql_source"].ds-node-card', timeout=30000)
            page.locator('[data-node-type="sql_source"].ds-node-card').first.click()
            page.wait_for_selector("[data-testid=sql-recent-btn]", timeout=30000)
            page.click("[data-testid=sql-recent-btn]")
            page.wait_for_selector("[data-testid=sql-recent-panel]", timeout=10000)
            items = page.locator("[data-testid=sql-recent-item]")
            check("reload 重开编辑器 → 最近面板出现 1 条（localStorage 持久化）", items.count() == 1,
                  f"count={items.count()}")
            check("条目 title = 完整 SQL（tooltip 全量可读）", items.first.get_attribute("title") == SQL_A,
                  (items.first.get_attribute("title") or "")[:40])
            item_text = items.first.inner_text()
            check("条目截断显示为单行（无换行）", "\n" not in item_text and SQL_A.split("\n")[0] in item_text,
                  repr(item_text[:60]))

            # ---------- 7) 点击条目 → 一键回填编辑器（{{param}} 原样） ----------
            items.first.click()
            page.wait_for_timeout(300)
            check("点击最近条目 → 编辑器回填 == SQL_A", page.input_value("[data-testid=sql-editor]") == SQL_A,
                  page.input_value("[data-testid=sql-editor]")[:40])
            check("回填后 {{status}} 占位符原样保留", "{{status}}" in page.input_value("[data-testid=sql-editor]"), "")

            # ---------- 8) 时间倒序：新 SQL 在前 ----------
            page.fill("[data-testid=sql-editor]", SQL_B)
            page.click("[data-testid=sql-recent-btn]")  # 点击按钮本身即触发编辑器失焦提交 → 面板同步
            page.wait_for_selector("[data-testid=sql-recent-panel]", timeout=10000)
            items = page.locator("[data-testid=sql-recent-item]")
            check("写 SQL_B 后面板 2 条", items.count() == 2, f"count={items.count()}")
            check("时间倒序：SQL_B 在最前", items.nth(0).get_attribute("title") == SQL_B,
                  (items.nth(0).get_attribute("title") or "")[:30])
            check("SQL_A 仍在（第 2 条）", items.nth(1).get_attribute("title") == SQL_A, "")

            # ---------- 9) 重复 SQL → 按内容去重置顶（仍 2 条） ----------
            page.click("[data-testid=sql-format-btn]")  # 关闭面板（无内容变化时不产生 toast）
            page.fill("[data-testid=sql-editor]", SQL_A)
            page.keyboard.press("Tab")  # 失焦提交
            page.wait_for_timeout(300)
            recents = _ls_recents(page)
            check("重复提交 SQL_A → 去重置顶：localStorage 仍 2 条", len(recents) == 2, f"n={len(recents)}")
            check("重复项提前：第 1 条为 SQL_A", recents[0]["sql"] == SQL_A, recents[0]["sql"][:30])
            page.click("[data-testid=sql-recent-btn]")
            page.wait_for_selector("[data-testid=sql-recent-panel]", timeout=10000)
            items = page.locator("[data-testid=sql-recent-item]")
            check("面板同样去重置顶（第 1 条 SQL_A）", items.count() == 2 and items.nth(0).get_attribute("title") == SQL_A,
                  f"count={items.count()}")

            # ---------- 10) 上限 10 条：连写 11 条 → 恰好 10 条，最新在前、最旧淘汰 ----------
            page.click("[data-testid=sql-format-btn]")  # 关闭面板
            for i in range(1, 12):
                sql_i = f"SELECT x{i} FROM src{i} WHERE i{i} = {i}"
                page.fill("[data-testid=sql-editor]", sql_i)
                page.keyboard.press("Tab")
            page.wait_for_timeout(300)
            recents = _ls_recents(page)
            check("压入 11 条后 → localStorage 恰好 10 条（上限）", len(recents) == 10, f"n={len(recents)}")
            check("最新一条在最前（C11）", recents[0]["sql"] == "SELECT x11 FROM src11 WHERE i11 = 11",
                  recents[0]["sql"][:30])
            check("最旧 C1 被淘汰", all("src1 " not in r["sql"] for r in recents), "")
            page.click("[data-testid=sql-recent-btn]")
            page.wait_for_selector("[data-testid=sql-recent-panel]", timeout=10000)
            check("面板同样 10 条", page.locator("[data-testid=sql-recent-item]").count() == 10, "")

            # ---------- 11) 清空历史 → 条目消失 + key 移除 + 空态提示 ----------
            page.click("[data-testid=sql-recent-clear]")
            page.wait_for_timeout(300)
            check("清空历史 → 面板条目 0", page.locator("[data-testid=sql-recent-item]").count() == 0, "")
            check("清空历史 → localStorage key 已移除", page.evaluate("(k) => localStorage.getItem(k)", RECENT_KEY) is None, "")
            check("空态提示可见（仅本浏览器说明）",
                  page.locator("[data-testid=sql-recent-panel]", has_text="暂无最近 SQL").count() >= 1, "")

            # ---------- 12) 重开面板仍空（注：点「格式化」会刻意把焦点还给编辑器，
            # 再点「最近」= 失焦提交 → 合法地重新记录当前 SQL；故此处用按钮自身开关面板） ----------
            page.click("[data-testid=sql-recent-btn]")  # 关闭面板（焦点留在按钮上，不触发编辑器失焦提交）
            page.wait_for_timeout(200)
            check("关闭面板后面板消失", page.locator("[data-testid=sql-recent-panel]").count() == 0, "")
            page.click("[data-testid=sql-recent-btn]")  # 重开
            page.wait_for_selector("[data-testid=sql-recent-panel]", timeout=10000)
            check("重开面板仍空（清空已持久化）", page.locator("[data-testid=sql-recent-item]").count() == 0, "")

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
            print("== 自管模式：端口与隔离库已清理 ==")

    print(f"\nRESULT: {len(passed)} passed, {len(failed)} failed")
    for name in failed:
        print("  FAILED:", name)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
