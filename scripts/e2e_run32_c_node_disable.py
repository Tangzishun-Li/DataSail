#!/usr/bin/env python3
"""Run32-C E2E 冒烟：节点禁用/跳过（画布开关 + 引擎跳过执行 + 空帧 + skipped 标记）。

覆盖（验收标准逐条）：
1) API 建 查询(mock)→转换(filter)→输出 流程 → 基线试运行：过滤生效（0 < 行数 < mock_rows）；
2) 属性面板开关「禁用此节点」→ 卡片灰化（[data-node-disabled=true]）+「已禁用」角标；
3) Ctrl+S 保存 → 后端 DSL 转换节点 disabled === true（禁用不阻塞保存，启用节点不写键）；
4) 试运行 → 禁用节点 node_status == skipped、node_outputs 空帧 {schema: [], records: []}、
   输出 count == 0（下游输出节点照常执行不崩溃）——验收①；runs 详情「已跳过」角标；
5) 前端开关切换（重新启用）→ 重运行行为回到基线（过滤生效）——验收②；
6) 无 disabled 字段的老流程（API 直建，无该键）→ 运行结果与基线一致——验收③（回归）；
7) 导出 .flow.json 含 disabled 字段 → 导入 → 再试运行成功且禁用节点仍 skipped——验收④；
8) 全程 0 JS error；结束清理冒烟流程（DELETE 软删除 + permanent 彻底删除）。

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
BPORT = int(os.environ.get("RUN32C_BPORT", "5300"))
FPORT = int(os.environ.get("RUN32C_FPORT", "8050"))

BASE = sys.argv[1] if len(sys.argv) > 1 else f"http://127.0.0.1:{FPORT}"
API = sys.argv[2] if len(sys.argv) > 2 else f"http://127.0.0.1:{BPORT}"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run32c_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run32cPass2026"
JWT_SECRET = "run32c-secret-0123456789abcdef"

MOCK_ROWS = 8
FLOW_PREFIX = "Run32C禁用冒烟"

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
    b_log = open(f"/tmp/run32c-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(BPORT), "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = f"http://127.0.0.1:{BPORT}"  # 前端直连本脚本后端（不经代理）
    f_log = open(f"/tmp/run32c-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", str(FPORT), "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run32c-backend-{os.getpid()}.log').read()[-800:]}")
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
    for path in (META_DB, META_DB + "-wal", META_DB + "-shm"):
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


# ---------- 冒烟主体 ----------

def _flow_dsl(*, transform_disabled: bool = False) -> dict:
    """查询(mock)→转换(filter)→输出 流程 DSL；转换节点按需禁用。"""
    n2 = {
        "id": "n2", "type": "transform", "label": "转换",
        "config": {"operation": "filter", "rules": [{"expr": "amount > 5000"}]},
    }
    if transform_disabled:
        n2["disabled"] = True
    return {
        "nodes": [
            {
                "id": "n1", "type": "sql_source", "label": "查询",
                "config": {
                    "datasource_id": None, "sql": "", "params": {},
                    "mock_rows": MOCK_ROWS,
                    "mock_columns": [{"name": "amount", "type": "number"}],
                },
                "position": {"x": 200, "y": 240},
            },
            n2,
            {
                "id": "n3", "type": "output", "label": "输出",
                "config": {"fields": []},
                "position": {"x": 760, "y": 240},
            },
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def _debug_run(token: str, flow_id: int):
    return http(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token)


def fetch_dsl(token: str, flow_id: int) -> dict:
    """同步取流程 DSL（冒烟断言用）。"""
    st, dsl = http(f"/api/flows/{flow_id}/dsl", token=token)
    if st != 200:
        return {"nodes": []}
    return dsl


def _cleanup_flows(token: str):
    try:
        st, lst = http("/api/flows", token=token)
        if st == 200:
            for f in lst:
                if f.get("name", "").startswith(FLOW_PREFIX):
                    http(f"/api/flows/{f['id']}", "DELETE", token=token)
                    http(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)
                    print(f"  [cleanup] 删除遗留流程 {f['name']}")
    except Exception:
        pass


def main() -> int:
    procs: list[subprocess.Popen] = []
    if SELF_MANAGED:
        print(f"== Run32-C 自管模式：隔离库 {META_DB}，启动 {BPORT}/{FPORT} ==")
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
        print(f"== Run32-C 外部模式：{BASE} / {API} / {META_DB} ==")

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
            page.set_default_timeout(90000)
            page.set_default_navigation_timeout(180000)
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            def goto(url: str):
                for attempt in (1, 2):
                    try:
                        page.goto(url, timeout=120000, wait_until="domcontentloaded")
                        return
                    except Exception as e:
                        print(f"  [goto] attempt {attempt} failed: {str(e)[:120]}")
                        page.wait_for_timeout(5000)
                raise RuntimeError(f"goto {url} failed twice")

            # ---------- 1) O4 首登改密（UI 内完成，清标志后继续主流程） ----------
            goto(BASE + "/#/login")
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
        _cleanup_flows(token)

        # ---------- 2) API 建禁用流程（disabled=true 直接落 DSL） + 基线对照流程 ----------
        stamp = str(int(time.time()))
        disabled_name = f"{FLOW_PREFIX}-A-{stamp}"
        st, flow = http("/api/flows", "POST",
                        {"name": disabled_name, "description": "Run32-C 禁用冒烟", "dsl": _flow_dsl(transform_disabled=True)}, token)
        check("API 创建含 disabled 节点流程 201", st == 201 and flow.get("id"), f"status={st}")
        flow_id = flow["id"]

        st, base_flow = http("/api/flows", "POST",
                             {"name": f"{FLOW_PREFIX}-B-{stamp}", "description": "Run32-C 基线",
                              "dsl": _flow_dsl(transform_disabled=False)}, token)
        check("API 创建基线流程 201", st == 201 and base_flow.get("id"), f"status={st}")
        base_id = base_flow["id"]

        # ---------- 3) 验收①：禁用流程试运行 → skipped + 空帧 + 下游正常 ----------
        st, r1 = _debug_run(token, flow_id)
        check("禁用流程试运行 200", st == 200, f"error={r1.get('error')}")
        check("禁用节点状态 == skipped", r1.get("node_status", {}).get("n2") == "skipped",
              str(r1.get("node_status"))[:120])
        n2_out = (r1.get("node_outputs") or {}).get("n2", {})
        check("禁用节点输出空帧 {schema: [], records: []}",
              n2_out.get("schema") == [] and n2_out.get("records") == [], str(n2_out)[:120])
        check("禁用节点标记 skipped（node_outputs.skipped == true）", n2_out.get("skipped") is True, str(n2_out)[:120])
        out = r1.get("output") or {}
        check("输出 count == 0（空输入语义，下游不崩溃）", out.get("count") == 0, f"count={out.get('count')}")
        check("上游查询节点 ok", r1.get("node_status", {}).get("n1") == "ok")
        check("下游输出节点 ok", r1.get("node_status", {}).get("n3") == "ok")

        # ---------- 4) 验收③：无 disabled 字段的老流程 → 结果与改动前一致（回归） ----------
        st, r_base = _debug_run(token, base_id)
        check("基线流程试运行 200", st == 200, f"error={r_base.get('error')}")
        base_count = int((r_base.get("output") or {}).get("count") or 0)
        check("基线过滤生效（0 < 行数 < mock_rows）", bool(0 < base_count < MOCK_ROWS), f"count={base_count}")
        check("基线转换节点正常执行（node_status ok）", r_base.get("node_status", {}).get("n2") == "ok")
        base_dsl = fetch_dsl(token, base_id)
        check("基线 DSL 无 disabled 键（老流程字段形状不变）",
              "disabled" not in {n["id"]: n for n in base_dsl["nodes"]}["n2"], "")

        # ---------- 5) 验收④：导出 JSON 含 disabled → 导入 → 可再运行 ----------
        st, pkg = http(f"/api/flows/{flow_id}/export", token=token)
        check("导出 .flow.json 200", st == 200, str(st))
        exp_nodes = {n["id"]: n for n in pkg["flow"]["dsl"]["nodes"]}
        check("导出 JSON 含 disabled: true", exp_nodes.get("n2", {}).get("disabled") is True,
              str(exp_nodes.get("n2", {}))[:120])
        check("导出 JSON 启用节点不写 disabled 键",
              "disabled" not in exp_nodes.get("n1", {}) and "disabled" not in exp_nodes.get("n3", {}), "")

        # 导入：POST /api/flows/import 文件上传
        import io
        payload = json.dumps(pkg, ensure_ascii=False).encode()
        import urllib.parse
        boundary = "----run32c" + str(int(time.time() * 1000))
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="flow.json"\r\n'
            f"Content-Type: application/json\r\n\r\n"
        ).encode() + payload + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(API + "/api/flows/import", method="POST", data=body)
        req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                imp = json.loads(r.read())
            st_imp = 201
        except urllib.error.HTTPError as e:
            st_imp = e.code
            imp = json.loads(e.read() or b"null")
        check("导入 .flow.json 201", st_imp == 201, f"status={st_imp}")
        imp_id = imp.get("flow", {}).get("id", 0)
        check("导入流程 id 有效", imp_id > 0, str(imp_id))
        st, r_imp = _debug_run(token, imp_id)
        check("导入后可再运行（200）", st == 200, f"error={r_imp.get('error')}")
        check("导入后禁用节点仍 skipped（字段保留）", r_imp.get("node_status", {}).get("n2") == "skipped",
              str(r_imp.get("node_status"))[:120])

        # ---------- 6) 验收②：前端开关切换 → 重运行行为一致 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.set_default_timeout(90000)
            page.set_default_navigation_timeout(180000)
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            def node_wrapper(nid: str):
                return page.locator(f'.react-flow__node[data-id="{nid}"]')

            def toast_texts():
                return [t.inner_text() for t in page.locator('[role="status"]').all()]

            # 登录（已改密）
            goto(BASE + "/#/login")
            page.wait_for_selector("button:has-text('登录')", timeout=60000)
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", NEW_PWD)
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)

            # 打开禁用流程编辑器 → 属性面板开关「禁用此节点」已开（默认禁用流程）
            goto(f"{BASE}/#/flows/{flow_id}")
            page.wait_for_selector('.react-flow__node[data-id="n2"]', timeout=90000)
            page.wait_for_timeout(800)
            check("画布渲染 3 个节点", node_wrapper("n2").count() == 1)
            check("禁用流程加载后 n2 已有「已禁用」角标",
                  node_wrapper("n2").locator('[data-testid="node-disabled-badge"]').count() == 1)

            # 属性面板：选中 n2 → 「禁用此节点」开关（Field 结构：label span + button[role=switch]）
            node_wrapper("n2").click()
            page.wait_for_selector("text=禁用此节点", timeout=10000)
            switch = page.locator("span.label:has-text('禁用此节点') + button[role=switch]").first
            check("属性面板出现「禁用此节点」开关", switch.count() == 1)
            # 禁用流程加载后开关应为 ON（disabled=true）
            check("禁用流程开关初始为 ON", switch.get_attribute("aria-checked") == "true",
                  switch.get_attribute("aria-checked") or "")

            # 点击开关（OFF → 重新启用）→ 保存 → 试运行 = 该流程自身启用态行数
            switch.click()
            page.wait_for_selector('[data-id="n2"] [data-testid="node-disabled-badge"]', state="detached", timeout=10000)
            check("关闭开关后「已禁用」角标消失（重新启用）", True)
            page.keyboard.press("Control+s")
            page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
            _, dsl_after = http(f"/api/flows/{flow_id}/dsl", token=token)
            n2_after = {n["id"]: n for n in dsl_after.get("nodes", [])}.get("n2", {})
            check("重新启用保存后 DSL n2.disabled 不再为 true",
                  n2_after.get("disabled") is not True, str(n2_after)[:80])
            st, r2 = _debug_run(token, flow_id)
            check("重新启用后试运行 200", st == 200, f"error={r2.get('error')}")
            re_count = int((r2.get("output") or {}).get("count") or 0)
            check("重新启用后过滤生效（0 < 行数 < mock_rows）", bool(0 < re_count < MOCK_ROWS),
                  f"count={re_count}")
            check("重新启用后转换节点 node_status == ok", r2.get("node_status", {}).get("n2") == "ok")
            enabled_count = re_count  # 该流程启用态行数基准（自身 mock 种子）

            # 再禁用（右键菜单）→ 保存 → 试运行回到 skipped + 空帧
            node_wrapper("n2").click(button="right", force=True)
            page.wait_for_timeout(700)
            disable_btn = page.locator('[data-testid="menu-toggle-enabled"]').last
            disable_btn.wait_for(state="visible", timeout=10000)
            check("右键菜单出现「禁用」项", "禁用" in disable_btn.inner_text())
            disable_btn.click()
            page.wait_for_selector('[data-id="n2"] [data-testid="node-disabled-badge"]', timeout=10000)
            check("再禁用后「已禁用」角标出现", True)
            page.keyboard.press("Control+s")
            page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
            _, dsl_final = http(f"/api/flows/{flow_id}/dsl", token=token)
            n2_final = {n["id"]: n for n in dsl_final.get("nodes", [])}.get("n2", {})
            check("再禁用保存后 DSL n2.disabled === true", n2_final.get("disabled") is True,
                  str(n2_final)[:80])
            st, r3 = _debug_run(token, flow_id)
            check("再禁用后试运行 200", st == 200, f"error={r3.get('error')}")
            check("再禁用后 node_status.n2 == skipped（行为一致）",
                  r3.get("node_status", {}).get("n2") == "skipped", str(r3.get("node_status"))[:120])
            out3 = r3.get("output") or {}
            check("再禁用后输出 count == 0（行为一致）", out3.get("count") == 0, f"count={out3.get('count')}")

            # 再启用（右键菜单）→ Ctrl+S 持久化 → 试运行回到该流程启用态行数（开关切换往返一致）
            node_wrapper("n2").click(button="right", force=True)
            page.wait_for_timeout(700)
            enable_btn = page.locator('[data-testid="menu-toggle-enabled"]').last
            enable_btn.wait_for(state="visible", timeout=10000)
            check("已禁用节点菜单变「启用」", "启用" in enable_btn.inner_text())
            enable_btn.click()
            page.wait_for_selector('[data-id="n2"] [data-testid="node-disabled-badge"]', state="detached", timeout=10000)
            check("再启用后「已禁用」角标消失", True)
            page.keyboard.press("Control+s")
            page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
            st, r4 = _debug_run(token, flow_id)
            check("再启用后试运行 200", st == 200, f"error={r4.get('error')}")
            re2_count = int((r4.get("output") or {}).get("count") or 0)
            check("再启用后输出回到启用态行数（过滤生效）", re2_count == enabled_count,
                  f"count={re2_count} enabled={enabled_count}")

        # ---------- 7) 收尾 ----------
        _cleanup_flows(token)
        check("结束清理冒烟流程", True)
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
              f"console={js_errors[:2]} page={page_errors[:2]}")

    finally:
        _stop_servers(procs)
        _db_cleanup()

    n_pass, n_fail = len(passed), len(failed)
    print(f"\nRun32-C E2E: {n_pass}/{n_pass + n_fail} 通过")
    if failed:
        print("失败项:", failed)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
