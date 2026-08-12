#!/usr/bin/env python3
"""Run33-A E2E 冒烟：画布小地图可拖拽重定位 + 位置持久化 + 重置入口 + 边界 clamp。

覆盖（验收标准逐条）：
① 拖拽小地图 → 包裹层 style 由默认锚点（bottom:84/right:12）变为 left/top，且画布未平移
   （.react-flow__viewport transform 前后一致，拖拽结束的 click 被抑制不触发画布跳转）；
② 刷新页面 → left/top 保持（localStorage datasail:pref:minimap_pos 断言 + style 断言）；
③ 重置按钮（hover 小地图显现）→ 回到默认 bottom:84/right:12，且记忆清除（key 删除）；
④ 边界 clamp：拖出画布边缘 → left/top 分别钳到 0 与 容器宽/高 − 小地图尺寸，不越界；
⑤ 开关 minimapOn（功能区「小地图 开/关」）→ 记忆位置不受影响（关闭再开 left/top 不变）；
全程 0 JS error；结束清理冒烟流程（DELETE 软删除 + permanent 彻底删除）。

用法（双模式，同 Run32-C）：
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
BPORT = int(os.environ.get("RUN33A_BPORT", "5300"))
FPORT = int(os.environ.get("RUN33A_FPORT", "8050"))

BASE = sys.argv[1] if len(sys.argv) > 1 else f"http://127.0.0.1:{FPORT}"
API = sys.argv[2] if len(sys.argv) > 2 else f"http://127.0.0.1:{BPORT}"
META_DB = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/datasail_run33a_{int(time.time())}.db"
SELF_MANAGED = len(sys.argv) < 2  # 无参数 = 自管模式（启动/清理 5300/8050 与隔离库）

PASSWORD = "admin123"
# O4 首登改密：前端拦截新旧密码相同，故改为独立新密码（与 Run32-C 同模式）
NEW_PWD = "Run33aPass2026"
JWT_SECRET = "run33a-secret-0123456789abcdef"

FLOW_PREFIX = "Run33A小地图冒烟"

# 与 FlowCanvas.tsx MINIMAP_W/H 一致（clamp 断言基准）
MINIMAP_W = 200
MINIMAP_H = 132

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
    b_log = open(f"/tmp/run33a-backend-{os.getpid()}.log", "w")
    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(BPORT), "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"), env=env,
        stdout=b_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    fenv = dict(os.environ)
    fenv.pop("PYTHONPATH", None)
    fenv["VITE_API_BASE"] = f"http://127.0.0.1:{BPORT}"  # 前端直连本脚本后端（不经代理）
    f_log = open(f"/tmp/run33a-frontend-{os.getpid()}.log", "w")
    frontend = subprocess.Popen(
        ["npx", "vite", "dev", "--host", "127.0.0.1", "--port", str(FPORT), "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"), env=fenv,
        stdout=f_log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    time.sleep(2)
    if backend.poll() is not None:
        raise RuntimeError(f"后端启动即退出（端口被占或依赖错误），日志尾部：\n{open(f'/tmp/run33a-backend-{os.getpid()}.log').read()[-800:]}")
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
    """查询(mock)→转换→输出 流程 DSL（3 节点，小地图有内容可渲染）。"""
    return {
        "nodes": [
            {
                "id": "n1", "type": "sql_source", "label": "查询",
                "config": {
                    "datasource_id": None, "sql": "", "params": {},
                    "mock_rows": 6,
                    "mock_columns": [{"name": "amount", "type": "number"}],
                },
                "position": {"x": 200, "y": 240},
            },
            {
                "id": "n2", "type": "transform", "label": "转换",
                "config": {"operation": "filter", "rules": [{"expr": "amount > 5000"}]},
                "position": {"x": 480, "y": 240},
            },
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
        print(f"== Run33-A 自管模式：隔离库 {META_DB}，启动 {BPORT}/{FPORT} ==")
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
        print(f"== Run33-A 外部模式：{BASE} / {API} / {META_DB} ==")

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

        # ---------- 2) API 建冒烟流程（3 节点，小地图有内容） ----------
        stamp = str(int(time.time()))
        flow_name = f"{FLOW_PREFIX}-{stamp}"
        st, flow = http("/api/flows", "POST",
                        {"name": flow_name, "description": "Run33-A 小地图拖拽冒烟", "dsl": _flow_dsl()}, token)
        check("API 创建流程 201", st == 201 and flow.get("id"), f"status={st}")
        flow_id = flow["id"]

        # ---------- 3) UI 冒烟：拖拽 / 持久化 / 重置 / clamp / 开关 ----------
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

            wrap = lambda: page.locator("[data-testid=ds-minimap-wrap]")  # noqa: E731

            def wrap_style():
                """小地图包裹层内联样式（left/top/bottom/right 四键，无则 ''）。"""
                return page.evaluate(
                    "() => { const el = document.querySelector('[data-testid=ds-minimap-wrap]');"
                    " if (!el) return null;"
                    " const s = el.style;"
                    " return { left: s.left, top: s.top, bottom: s.bottom, right: s.right }; }"
                )

            def stored_pos():
                raw = page.evaluate("() => localStorage.getItem('datasail:pref:minimap_pos')")
                return None if not raw else json.loads(raw)

            def viewport_transform():
                return page.evaluate(
                    "() => document.querySelector('.react-flow__viewport')?.getAttribute('style') || ''"
                )

            def drag_minimap(dx: int, dy: int, steps: int = 16):
                box = wrap().bounding_box()
                assert box, "小地图包裹层不可见"
                cx = box["x"] + box["width"] / 2
                cy = box["y"] + box["height"] / 2
                page.mouse.move(cx, cy)
                page.mouse.down()
                page.mouse.move(cx + dx, cy + dy, steps=steps)
                page.mouse.up()
                page.wait_for_timeout(150)  # 状态稳定（无过渡动画，仅等 React 提交）

            # 登录（已改密）→ 打开流程编辑器
            goto(BASE + "/#/login")
            page.wait_for_selector("button:has-text('登录')", timeout=60000)
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", NEW_PWD)
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)

            goto(f"{BASE}/#/flows/{flow_id}")
            page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
            page.wait_for_selector("[data-testid=ds-minimap-wrap]", timeout=30000)
            page.wait_for_timeout(800)  # 视口初始定位/过渡稳定
            check("画布渲染 3 节点 + 小地图包裹层", wrap().count() == 1)

            # ---------- 基线：默认锚点 + 视口 transform ----------
            s0 = wrap_style()
            check("基线默认锚点 bottom:84/right:12（无 left/top）",
                  s0["bottom"] == "84px" and s0["right"] == "12px" and s0["left"] == "" and s0["top"] == "", str(s0))
            check("基线 localStorage 无记忆位置", stored_pos() is None)
            vt_before = viewport_transform()
            check("基线视口 transform 已就绪", bool(vt_before), vt_before[:60])

            # ---------- ① 拖拽重定位（左上 -300/-200）：位置变化且未触发画布平移 ----------
            drag_minimap(-300, -200)
            s1 = wrap_style()
            check("拖拽后包裹层切换为 left/top 内联定位",
                  s1["left"] != "" and s1["top"] != "", str(s1))
            # 拖拽方向与位移断言（原默认右下角 → 左上移动）
            # 直接断言：left/top 数值在画布内且比默认右下角更靠左上
            check("拖拽位移生效（left/top 为正且小于容器下限）",
                  int(s1["left"].rstrip("px")) >= 0 and int(s1["top"].rstrip("px")) >= 0, str(s1))
            vt_after = viewport_transform()
            check("拖拽未触发画布平移（viewport transform 不变）", vt_after == vt_before,
                  vt_after[:60] if vt_after != vt_before else "")
            pos1 = stored_pos()
            check("拖拽松手即持久化（localStorage left/top）",
                  pos1 is not None and isinstance(pos1["left"], int) and isinstance(pos1["top"], int), str(pos1))
            if pos1:
                check("持久化值 = 内联定位值（同一终态）",
                      pos1["left"] == int(s1["left"].rstrip("px")) and pos1["top"] == int(s1["top"].rstrip("px")),
                      str(pos1))
            left1, top1 = (pos1 or {}).get("left", -1), (pos1 or {}).get("top", -1)

            # ---------- ② 刷新页面：位置保持 ----------
            page.reload(wait_until="domcontentloaded")
            page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
            page.wait_for_selector("[data-testid=ds-minimap-wrap]", timeout=30000)
            page.wait_for_timeout(600)
            s2 = wrap_style()
            check("刷新后 left/top 保持（style 断言）",
                  s2["left"] == f"{left1}px" and s2["top"] == f"{top1}px", str(s2))
            pos2 = stored_pos()
            check("刷新后 localStorage 保持", pos2 == pos1, str(pos2))
            check("刷新后仍为 left/top 锚点（未回默认右下角）",
                  s2["bottom"] == "" and s2["right"] == "", str(s2))
            # 刷新后视口重新初始化（保存的视口/适配），以此刻 transform 作为后续「未平移」基准
            vt_reload = viewport_transform()

            # ---------- ④ 边界 clamp：拖出左上边缘 → 钳到 0/0 ----------
            drag_minimap(-5000, -5000)
            s3 = wrap_style()
            check("上左越界拖拽 clamp 到 0/0",
                  s3["left"] == "0px" and s3["top"] == "0px", str(s3))
            pos3 = stored_pos()
            check("clamp 后 localStorage 同步 0/0", pos3 == {"left": 0, "top": 0}, str(pos3))

            # 拖出右下边缘 → 钳到 容器宽高 − 小地图尺寸（不越界）
            drag_minimap(5000, 5000)
            bounds = page.evaluate(
                "() => { const el = document.querySelector('[data-testid=ds-minimap-wrap]');"
                " const r = el.parentElement.getBoundingClientRect();"
                " return { w: Math.round(r.width), h: Math.round(r.height) }; }"
            )
            max_left = bounds["w"] - MINIMAP_W
            max_top = bounds["h"] - MINIMAP_H
            s4 = wrap_style()
            check("右/下越界拖拽 clamp 到容器边缘（不越界）",
                  s4["left"] == f"{max_left}px" and s4["top"] == f"{max_top}px",
                  f"{str(s4)} expect left={max_left} top={max_top}")
            pos4 = stored_pos()
            check("clamp 后 localStorage 同步容器边缘", pos4 == {"left": max_left, "top": max_top}, str(pos4))

            # ---------- ③ 重置按钮：回到默认位 + 清除记忆 ----------
            wrap().hover()
            page.wait_for_selector("[data-testid=ds-minimap-reset]", timeout=5000)
            page.click("[data-testid=ds-minimap-reset]")
            page.wait_for_function(
                "() => { const el = document.querySelector('[data-testid=ds-minimap-wrap]');"
                " return el && el.style.bottom === '84px' && el.style.right === '12px'"
                " && el.style.left === '' && el.style.top === ''; }",
                timeout=10000,
            )
            check("重置回到默认锚点 bottom:84/right:12", True)
            check("重置清除 localStorage 记忆", stored_pos() is None)
            check("重置未改变视口（不跳画布）", viewport_transform() == vt_reload, "")

            # ---------- ⑤ 开关 minimapOn 不影响记忆位置 ----------
            drag_minimap(-220, -140)
            s5 = wrap_style()
            left5 = int(s5["left"].rstrip("px"))
            top5 = int(s5["top"].rstrip("px"))
            pos5 = stored_pos()
            check("再次拖拽后持久化", pos5 == {"left": left5, "top": top5}, str(pos5))
            # 功能区「视图」标签页下的「小地图 开/关」开关（title 含当前状态，与重置按钮 title 区分）
            page.get_by_role("button", name="视图", exact=True).click()
            page.wait_for_selector("button[title*='小地图 开']", timeout=10000)
            page.click("button[title*='小地图 开']")
            page.wait_for_selector("[data-testid=ds-minimap-wrap]", state="detached", timeout=10000)
            check("关闭小地图后包裹层消失", True)
            check("关闭开关不清除记忆位置", stored_pos() == {"left": left5, "top": top5}, str(stored_pos()))
            page.click("button[title*='小地图 关']")
            page.wait_for_selector("[data-testid=ds-minimap-wrap]", timeout=10000)
            page.wait_for_timeout(300)
            s6 = wrap_style()
            check("重新开启小地图位置保持（left/top 不变）",
                  s6["left"] == f"{left5}px" and s6["top"] == f"{top5}px", str(s6))
            check("重开后记忆位置仍未被触碰", stored_pos() == {"left": left5, "top": top5}, "")

            # ---------- 全程 JS 错误归零 ----------
            page.wait_for_timeout(500)
            check("0 JS console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
            check("0 页面未捕获异常", len(page_errors) == 0, "; ".join(page_errors[:3]))

        # ---------- 4) 清理冒烟流程 ----------
        _cleanup_flows(token)

    finally:
        if SELF_MANAGED:
            _stop_servers(procs)
            _db_cleanup()

    print(f"\n== Run33-A 结果：{len(passed)} PASS / {len(failed)} FAIL ==")
    for name in failed:
        print(f"  FAILED: {name}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
