#!/usr/bin/env python3
"""Run33-B 连线重连冒烟（拖连线端点改连其他节点/端口 + DSL 同步 + 合法性校验 + 自动保存持久化）。

覆盖（验收 ①-④）：
1) ① 拖 e1 源端锚点改连到另一节点（n1→n2 改为 n4→n2）→ 自动保存（不按 Ctrl+S）后
   后端 DSL e1.source/target 正确；刷新页面连线保持（持久化）；
2) ④ 重连后试运行仍正常：200 + count==8 + node_status 全 ok（node_sqls 链路不破）；
3) ② 非法目标拒绝并恢复原状（每次拒绝后 DSL 均保持不变）：
   a. 自环：拖 e1 目标端到 n4（自身源）→ toast「不能连接节点自身」；
   b. 入边上限：拖 e1 目标端到 n3（已有入边 e2）→ toast「每个节点只接受一条入边…」；
   c. 方向不匹配：拖 e1 源端到 n4 的 target 端口 → xyflow 判定无效，无 toast、连线不动；
   d. 禁用节点：右键禁用 n1 后拖 e1 目标端到 n1 → toast「已禁用节点不能作为连线目标」；
   e. 分支源锁定：拖「是」边 e4 的源端 → toast「分支「是/否」连线的起点固定…」；
4) 条件分支出边重连目标端：e4（n6→n1，「是」）目标端改连到 n4 → DSL e4.source==n6、
   e4.target==n4、condition==true（条件随边保留，画布「是」标签仍在）；
5) ③ 全程 0 JS error；结束清理（DELETE 软删除 + permanent 彻底删除 + 停服 + 删隔离库）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run33b_reconnect.py [base_url] [api_url] [meta_db]
无参数 = 自管模式：自起全新隔离库后端(8050) + 前端(5300, VITE_API_BASE 直连) + O4 首登改密 + 结束清理。
端口可用环境变量覆盖：RUN33B_BPORT（默认 5300，后端）/ RUN33B_FPORT（默认 8050，前端）。
"""
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"

BPORT = int(os.environ.get("RUN33B_BPORT", "5300"))
FPORT = int(os.environ.get("RUN33B_FPORT", "8050"))

BASE = sys.argv[1] if len(sys.argv) > 1 else f"http://127.0.0.1:{FPORT}"
API = sys.argv[2] if len(sys.argv) > 2 else f"http://127.0.0.1:{BPORT}"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run33b_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理端口与隔离库）

PASSWORD = "admin123"
# O4 首登改密：新密码必须与旧密码不同（changePassword 校验拦截同密码）
NEW_PWD = "Run33bPass2026"
JWT_SECRET = "run33b-secret-0123456789abcdef"

MOCK_ROWS = 8
FLOW_PREFIX = "Run33B重连冒烟"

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
    b_log = open(f"/tmp/run33b-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(BPORT), "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = f"http://127.0.0.1:{BPORT}"  # 前端直连本脚本后端（不经代理）
    f_log = open(f"/tmp/run33b-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", str(FPORT), "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出，日志尾部：\n{open(f'/tmp/run33b-backend-{os.getpid()}.log').read()[-800:]}")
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

def _flow_dsl() -> dict:
    """n1(mock8)→n2(filter amount>0)→n3(output)；n4 独立 mock8 源；n6 条件分支（是出边 e4→n1）。"""
    return {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查询A",
             "config": {"datasource_id": None, "sql": "", "params": {}, "mock_rows": MOCK_ROWS,
                        "mock_columns": [{"name": "amount", "type": "number"}]},
             "position": {"x": 120, "y": 240}},
            {"id": "n2", "type": "transform", "label": "转换",
             "config": {"operation": "filter", "rules": [{"expr": "amount > 0"}]},
             "position": {"x": 400, "y": 240}},
            {"id": "n3", "type": "output", "label": "输出",
             "config": {"fields": []},
             "position": {"x": 680, "y": 240}},
            {"id": "n4", "type": "sql_source", "label": "查询B",
             "config": {"datasource_id": None, "sql": "", "params": {}, "mock_rows": MOCK_ROWS,
                        "mock_columns": [{"name": "amount", "type": "number"}]},
             "position": {"x": 120, "y": 480}},
            {"id": "n6", "type": "branch", "label": "条件分支",
             "config": {"condition": "amount > 5000", "variables": {}},
             "position": {"x": 400, "y": 480}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
            {"id": "e4", "source": "n6", "target": "n1", "condition": True},
        ],
    }


def _node_wrapper(page, nid: str):
    return page.locator(f'.react-flow__node[data-id="{nid}"]')


def _edge_anchor(page, eid: str, end: str):
    """连线端点的隐形拖点（xyflow EdgeUpdateAnchors，v12 类名 react-flow__edgeupdater）：end = source|target"""
    return page.locator(f'.react-flow__edge[data-id="{eid}"] .react-flow__edgeupdater-{end}')


def _edge_aria(page, eid: str) -> str:
    """连线前端实时状态：xyflow 给 edge <g> 渲染 aria-label="Edge from X to Y"（即时反映未保存改动）"""
    g = page.locator(f'.react-flow__edge[data-id="{eid}"]')
    return (g.get_attribute("aria-label") or "").replace("Edge from ", "").replace(" to ", "→")


def _handle(page, nid: str, kind: str):
    return page.locator(f'.react-flow__node[data-id="{nid}"] .react-flow__handle.{kind}')


def _center(loc) -> tuple[float, float]:
    b = loc.bounding_box()
    if not b:
        raise RuntimeError(f"元素无 bounding box: {loc}")
    return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2


def _drag(page, from_loc, to_loc, steps: int = 25):
    """真实鼠标拖拽（xyflow 连线/重连基于 pointer 事件，不能用 HTML5 drag_to）"""
    page.wait_for_timeout(400)  # 等视口动画/上一步交互落定，锚点与端口位置稳定
    x1, y1 = _center(from_loc)
    x2, y2 = _center(to_loc)
    page.mouse.move(x1, y1)
    page.mouse.down()
    page.mouse.move(x2, y2, steps=steps)
    page.wait_for_timeout(120)
    page.mouse.up()
    page.wait_for_timeout(450)


def _toast_texts(page) -> list[str]:
    return [t.inner_text() for t in page.locator('[role="status"]').all()]


def _debug_run(token: str, flow_id: int):
    return http(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token)


def _dsl_edges(token: str, flow_id: int) -> list[dict]:
    _, dsl = http(f"/api/flows/{flow_id}/dsl", token=token)
    return dsl.get("edges", [])


def _edge_state(token: str, flow_id: int, eid: str) -> dict:
    for e in _dsl_edges(token, flow_id):
        if e.get("id") == eid:
            return e
    return {}


def _wait_autosave(token: str, flow_id: int, eid: str, expect: dict, timeout: float = 15.0) -> bool:
    """F3 自动保存：dirty 后 9s 静默落库。轮询 DSL 直至重连结果落库。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = _edge_state(token, flow_id, eid)
        if st.get("source") == expect.get("source") and st.get("target") == expect.get("target"):
            return True
        time.sleep(0.5)
    return False


def main():
    procs = []
    if SELF_MANAGED:
        print(f"=== 自管模式：后端 :{BPORT} + 前端 :{FPORT} + 隔离库 {META_DB} ===")
        procs = _start_servers()
        if not _wait_ready():
            _stop_servers(procs)
            _db_cleanup()
            print("  FAIL 前后端 150s 内未就绪")
            sys.exit(2)
    try:
        _run_smoke(procs)
    finally:
        # 任何异常路径都收尾：停服 + 删隔离库（不残留端口/进程）
        if SELF_MANAGED:
            _stop_servers(procs)
            _db_cleanup()


def _run_smoke(procs) -> None:
    stamp = str(int(time.time()))
    flow_name = f"{FLOW_PREFIX}-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.set_default_timeout(90000)
        page.set_default_navigation_timeout(180000)
        js_errors: list[str] = []
        page_errors: list[str] = []

        def on_console(m):
            if m.type != "error":
                return
            if "Failed to load resource" in m.text:
                return
            js_errors.append(m.text)

        page.on("console", on_console)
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

        # ============ 0. 登录（O4 首登改密适配）+ 建冒烟流程 ============
        goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=90000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill(PASSWORD)
        page.click("button[type=submit], button:has-text('登录')")
        try:
            page.wait_for_url("**/#/settings**", timeout=60000)
            page.wait_for_selector("[data-testid=banner-must-change-password]", timeout=30000)
            page.fill("input[placeholder='请输入当前密码']", PASSWORD)
            page.fill("input[placeholder='设置新密码']", NEW_PWD)
            page.fill("input[placeholder='再次输入新密码']", NEW_PWD)
            page.click("button:has-text('修改密码')")
            page.wait_for_selector("text=密码已修改", timeout=20000)
            page.wait_for_selector("[data-testid=banner-must-change-password]", state="detached", timeout=20000)
            check("O4 首登改密成功、横幅消失", True)
        except Exception:
            # 非全新库（已改过密）：直接进系统即可
            page.wait_for_selector('[role="status"], .react-flow__node, text=流程', timeout=30000)
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("admin 登录成功并拿到 token", bool(token))

        def cleanup_flows():
            try:
                status, lst = http("/api/flows", token=token)
                if status == 200:
                    for f in lst:
                        if f.get("name", "").startswith(FLOW_PREFIX):
                            http(f"/api/flows/{f['id']}", "DELETE", token=token)
                            http(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)
                            print(f"  [cleanup] 删除遗留流程 {f['name']}")
            except Exception:
                pass

        cleanup_flows()

        status, flow = http("/api/flows", "POST",
                            {"name": flow_name, "description": "Run33-B 连线重连冒烟", "dsl": _flow_dsl()}, token)
        check("API 创建冒烟流程成功", status == 201 and flow.get("id"), f"status={status}")
        flow_id = flow["id"]

        # ============ 1. 基线试运行（n1→n2→n3，filter amount>0 全通过） ============
        st, baseline = _debug_run(token, flow_id)
        check("基线试运行 200", st == 200, f"status={st} error={baseline.get('error')}")
        base_count = int((baseline.get("output") or {}).get("count") or 0)
        check("基线输出 count == mock_rows", base_count == MOCK_ROWS, f"count={base_count}")

        # ============ 2. 编辑器加载（画布 5 节点 3 连线） ============
        editor_url = f"{BASE}/#/flows/{flow_id}"
        page.evaluate(
            "(t) => { localStorage.clear(); localStorage.setItem('datasail_token', t);"
            " localStorage.setItem('ds_canvas_hint_seen', '1');"
            " localStorage.setItem('datasail:pref:controls_auto_collapse', '0'); }",
            token,
        )
        goto(editor_url)
        page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
        page.wait_for_selector('.react-flow__edge[data-id="e1"] .react-flow__edgeupdater-source', timeout=15000)
        page.wait_for_timeout(800)
        check("画布渲染 5 个节点 + e1 重连拖点存在",
              _node_wrapper(page, "n4").count() == 1 and _node_wrapper(page, "n6").count() == 1)
        check("「是」出边 e4 画布标签可见",
              page.locator('.react-flow__edge[data-id="e4"] text.react-flow__edge-text').count() >= 1)

        # ============ 3. ① 有效重连：拖 e1 源端锚点 n1 → n4 ============
        _drag(page, _edge_anchor(page, "e1", "source"), _handle(page, "n4", "source"))
        aria_e1 = _edge_aria(page, "e1")
        check("重连即时生效（前端画布 e1 变为 n4→n2）", aria_e1 == "n4→n2", aria_e1)
        ok_autosave = _wait_autosave(token, flow_id, "e1", {"source": "n4", "target": "n2"}, timeout=16.0)
        check("③ 重连后自动保存触发（未按 Ctrl+S，9s 防抖内落库）", ok_autosave)

        # ============ 4. ③ 刷新页面 → 连线保持（持久化） ============
        page.reload()
        page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
        page.wait_for_timeout(800)
        aria_e1 = _edge_aria(page, "e1")
        st_e1 = _edge_state(token, flow_id, "e1")
        check("刷新后 e1 仍为 n4→n2（画布 + DSL 双重确认）",
              aria_e1 == "n4→n2" and st_e1.get("source") == "n4" and st_e1.get("target") == "n2",
              f"{aria_e1} / {st_e1}")

        # ============ 5. ④ 重连后试运行仍正常（node_sqls 链路不破） ============
        st, rerun = _debug_run(token, flow_id)
        check("重连后试运行 200", st == 200, f"status={st} error={rerun.get('error')}")
        check("重连后输出 count == mock_rows（n4 数据链路生效）",
              int((rerun.get("output") or {}).get("count") or 0) == MOCK_ROWS,
              f"count={(rerun.get('output') or {}).get('count')}")
        check("重连后链路节点全部 ok（n4/n2/n3）",
              rerun.get("node_status", {}).get("n2") == "ok" and rerun.get("node_status", {}).get("n3") == "ok"
              and rerun.get("node_status", {}).get("n4") == "ok",
              str(rerun.get("node_status"))[:120])

        # ============ 6. ② 非法目标拒绝并恢复原状（每次拒绝后画布 e1 均保持 n4→n2） ============
        def _new_toasts(page, before: list[str]) -> list[str]:
            now = _toast_texts(page)
            return [t for t in now if t not in before]

        # a. 自环：拖 e1 目标端 → n4 的 target 端口（conn n4→n4）
        before = _toast_texts(page)
        _drag(page, _edge_anchor(page, "e1", "target"), _handle(page, "n4", "target"))
        toasts = _new_toasts(page, before)
        check("拒绝自环重连 toast「不能连接节点自身」", any("不能连接节点自身" in t for t in toasts), str(toasts)[:100])
        check("自环拒绝后 e1 保持 n4→n2", _edge_aria(page, "e1") == "n4→n2", _edge_aria(page, "e1"))

        # b. 入边上限：拖 e1 目标端 → n3 的 target 端口（n3 已有入边 e2）
        before = _toast_texts(page)
        _drag(page, _edge_anchor(page, "e1", "target"), _handle(page, "n3", "target"))
        toasts = _new_toasts(page, before)
        check("拒绝第二入边 toast「每个节点只接受一条入边」",
              any("每个节点只接受一条入边" in t for t in toasts), str(toasts)[:100])
        check("入边拒绝后 e1 保持 n4→n2", _edge_aria(page, "e1") == "n4→n2", _edge_aria(page, "e1"))

        # c. 方向不匹配：拖 e1 源端 → n4 的 target 端口（同型端口，xyflow 判定无效 → 无 toast）
        before = _toast_texts(page)
        _drag(page, _edge_anchor(page, "e1", "source"), _handle(page, "n4", "target"))
        toasts = _new_toasts(page, before)
        check("方向不匹配拖放无回调（无新增 toast，连线恢复）", len(toasts) == 0, str(toasts)[:100])
        check("方向不匹配后 e1 保持 n4→n2", _edge_aria(page, "e1") == "n4→n2", _edge_aria(page, "e1"))

        # d. 禁用节点：右键禁用 n1 → 拖 e1 源端 → n1 的 source 端口
        #    （拖目标端会被 e4 入边占位规则先拦，改走源端：改连后 n1 将成为新源）
        _node_wrapper(page, "n1").click(button="right", force=True)
        page.wait_for_timeout(700)
        disable_btn = page.locator('[data-testid="menu-toggle-enabled"]').last
        disable_btn.wait_for(state="visible", timeout=10000)
        disable_btn.click()
        page.wait_for_selector('[data-id="n1"] [data-testid="node-disabled-badge"]', timeout=10000)
        before = _toast_texts(page)
        _drag(page, _edge_anchor(page, "e1", "source"), _handle(page, "n1", "source"))
        toasts = _new_toasts(page, before)
        check("禁用节点拒绝 toast「已禁用节点不能作为连线目标」",
              any("已禁用节点不能作为连线目标" in t for t in toasts), str(toasts)[:100])
        check("禁用拒绝后 e1 保持 n4→n2", _edge_aria(page, "e1") == "n4→n2", _edge_aria(page, "e1"))

        # ============ 7. 条件分支出边：目标端重连 + 源端锁定 ============
        # 是边 e4（n6→n1）目标端改连 → n4 的 target 端口（合法：条件随边保留）
        _drag(page, _edge_anchor(page, "e4", "target"), _handle(page, "n4", "target"))
        aria_e4 = _edge_aria(page, "e4")
        check("「是」边目标端重连即时生效（e4: n6→n4）", aria_e4 == "n6→n4", aria_e4)
        ok_autosave4 = _wait_autosave(token, flow_id, "e4", {"source": "n6", "target": "n4"}, timeout=16.0)
        check("是边重连后自动保存触发", ok_autosave4)
        st_e4 = _edge_state(token, flow_id, "e4")
        check("「是」边重连后 condition 随边保留", st_e4.get("condition") is True, str(st_e4))

        # 源端锁定：拖 e4 源端 → n2 的 source 端口（分支「是/否」起点固定）
        before = _toast_texts(page)
        _drag(page, _edge_anchor(page, "e4", "source"), _handle(page, "n2", "source"))
        toasts = _new_toasts(page, before)
        check("分支源锁定 toast「分支「是/否」连线的起点固定」",
              any("起点固定" in t for t in toasts), str(toasts)[:100])
        check("源锁定拒绝后 e4 保持 n6→n4", _edge_aria(page, "e4") == "n6→n4", _edge_aria(page, "e4"))
        check("e4「是」标签仍在画布",
              page.locator('.react-flow__edge[data-id="e4"] text.react-flow__edge-text').count() >= 1)

        # ============ 8. 终局试运行（重连后的图整体可执行） ============
        st, final_run = _debug_run(token, flow_id)
        check("终局试运行 200", st == 200, f"status={st} error={final_run.get('error')}")
        check("终局输出 count == mock_rows", int((final_run.get("output") or {}).get("count") or 0) == MOCK_ROWS,
              f"count={(final_run.get('output') or {}).get('count')}")

        # ============ 9. 0 JS error + 结束清理 ============
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
              f"js={js_errors[:2]} page={page_errors[:2]}")
        cleanup_flows()
        browser.close()

    print(f"\nRun33-B 连线重连冒烟: {len(passed) - len(failed)}/{len(passed)} 通过")
    if failed:
        print("失败项:", failed)
        sys.exit(1)
    print("全部通过")
    sys.exit(0)


if __name__ == "__main__":
    main()
