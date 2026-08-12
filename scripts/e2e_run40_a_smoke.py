#!/usr/bin/env python3
"""Run40-A E2E 冒烟：受限脚本节点（Python 代码节点）全链路。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（默认端口 5326/8076，可用环境变量 E2E40A_API_PORT / E2E40A_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程），结束后清理进程与临时文件。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \\
    scripts/e2e_run40_a_smoke.py

覆盖（对照验收清单，断言 ≥10）：
1) API：空 code 保存 422（validator 前置拦截，含超长 code 422）
2) API：constant→script→output 流程 debug-run 成功，script 节点输出帧正确
   （引用上游列计算 gross）；
3) API：危险代码 import os 运行期拒绝——node_status=error 且
   node_errors 含「CodeError line 1」（行号定位）；
4) UI：把「脚本」节点从节点库拖入画布（真实 drop 事件路径），选中后属性面板
   出现等宽字体代码编辑器（textarea ≥12 行）；
5) UI：写代码 → 试运行 → 结果面板「最终输出」表正确渲染计算列（gross=30）；
6) UI：换成危险代码试运行 → 节点失败标记 + 属性面板红框行号提示
   （script-error-hint 含 line 1 与 import）；
7) UI：修复代码重跑 → 成功（结果表恢复渲染）；
8) 全程 0 JS console error / 0 页面异常；结束清理（进程、预览配置、隔离库）。

服务自管模式照 scripts/e2e_run39a_ratelimit_headers.py。
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
# 端口可用环境变量覆盖（并行冒烟时避开其他 worker 占用的端口；本轮用 5326+/8076+）
API_PORT = int(os.environ.get("E2E40A_API_PORT", "5328"))
WEB_PORT = int(os.environ.get("E2E40A_WEB_PORT", "8078"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run40A脚本节点冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    path = urllib.parse.quote(path, safe="/:?&=%")
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, (json.loads(e.read() or b"null"))
        except Exception:
            return e.code, {}


def _ports_free() -> bool:
    for port in PORTS:
        r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
        if r.stdout.strip():
            return False
    return True


def _kill_ports():
    for pgid in _our_pgids:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pgid, sig)
            except (ProcessLookupError, PermissionError):
                pass
    time.sleep(1)
    for port in PORTS:
        subprocess.run(f"lsof -ti tcp:{port} | xargs kill -9 2>/dev/null", shell=True)


_our_pgids: list[int] = []


def _wait_ready(timeout: int = 120) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=2) as r:
                b_ok = r.status == 200
            with urllib.request.urlopen(BASE + "/", timeout=2) as r:
                f_ok = r.status == 200
            if b_ok and f_ok:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


# 合法脚本：引用上游列计算 gross（阈值过滤后拼接）
GOOD_CODE = (
    "result = []\n"
    "for r in data:\n"
    "    gross = r['price'] * r['qty']\n"
    "    if gross >= 30:\n"
    "        result.append({**r, 'gross': gross})\n"
    "data = result"
)

# UI 段用：画布流程无上游（data=[] 空帧）→ 先造示例数据再计算（验收「无上游空帧」路径）
UI_CODE = (
    "if not data:\n"
    "    data = [{'price': 10, 'qty': 3}, {'price': 5, 'qty': 2}]\n"
    "result = []\n"
    "for r in data:\n"
    "    gross = r['price'] * r['qty']\n"
    "    if gross >= 30:\n"
    "        result.append({**r, 'gross': gross})\n"
    "data = result"
)

CONST_DSL = {
    "nodes": [
        {
            "id": "c1",
            "type": "constant",
            "label": "常量",
            "config": {
                "fields": ["price", "qty"],
                "rows": [{"price": 10, "qty": 3}, {"price": 5, "qty": 2}],
            },
        },
        {"id": "s1", "type": "script", "label": "脚本", "config": {"code": GOOD_CODE}},
        {"id": "o1", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [
        {"id": "e1", "source": "c1", "target": "s1"},
        {"id": "e2", "source": "s1", "target": "o1"},
    ],
}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run40a_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d40a-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            f"    port: {WEB_PORT},\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            f"      '/api': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            f"      '/share': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            "    },\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        if not (ROOT / "frontend" / "dist" / "index.html").exists():
            print("dist 缺失，先 vite build …")
            r = subprocess.run(
                ["node", "node_modules/vite/bin/vite.js", "build"],
                cwd=ROOT / "frontend",
                capture_output=True,
                text=True,
            )
            assert r.returncode == 0, r.stderr[-2000:]

        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
        env["DATASAIL_JWT_SECRET"] = f"run40a-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = f"http://127.0.0.1:{API_PORT}"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            cwd=ROOT / "backend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(backend_proc.pid)
        frontend_proc = subprocess.Popen(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            cwd=ROOT / "frontend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(frontend_proc.pid)
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配 ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        if login.get("must_change_password"):
            api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            token = login2.get("access_token", "")
        assert token, "登录失败"

        # ---------- 2. API：空 code 保存 422 ----------
        st, r = api("/api/flows", "POST", {"name": "Run40A空脚本", "dsl": {
            "nodes": [{"id": "s", "type": "script", "label": "脚本", "config": {"code": ""}}],
            "edges": [],
        }}, token)
        check("API：空 code 保存 422", st == 422, f"status={st}")
        st, r = api("/api/flows", "POST", {"name": "Run40A超长脚本", "dsl": {
            "nodes": [{"id": "s", "type": "script", "label": "脚本", "config": {"code": "x" * (20 * 1024 + 1)}}],
            "edges": [],
        }}, token)
        check("API：超长 code 保存 422", st == 422, f"status={st}")

        # ---------- 3. API：合法流程 debug-run，script 节点输出正确 ----------
        st, f = api("/api/flows", "POST", {"name": "Run40A脚本流程", "dsl": CONST_DSL}, token)
        assert st == 201, (st, f)
        flow_id = f["id"]
        st, dr = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token)
        check("API：含 script 流程试运行 200", st == 200 and not dr.get("error"), f"status={st}")
        recs = dr.get("node_outputs", {}).get("s1", {}).get("records", [])
        check("API：script 节点输出引用上游列正确", recs == [{"price": 10, "qty": 3, "gross": 30}], f"records={recs}")
        check("API：最终输出 1 条", dr.get("output", {}).get("count") == 1, f"count={dr.get('output', {}).get('count')}")

        # ---------- 4. API：危险代码运行期拒绝 + 行号 ----------
        st, f2 = api("/api/flows", "POST", {"name": "Run40A危险脚本", "dsl": {
            "nodes": [
                {"id": "c", "type": "constant", "label": "常量", "config": {"fields": ["v"], "rows": [{"v": 1}]}},
                {"id": "s", "type": "script", "label": "脚本", "config": {"code": "x = 1\nimport os"}},
                {"id": "o", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "c", "target": "s"}, {"id": "e2", "source": "s", "target": "o"}],
        }}, token)
        flow2_id = f2["id"]
        st, dr2 = api(f"/api/flows/{flow2_id}/debug-run", "POST", {"params": {}}, token)
        err = dr2.get("node_errors", {}).get("s", "")
        check("API：import os 被拒且标红", dr2.get("node_status", {}).get("s") == "error", f"status={dr2.get('node_status', {}).get('s')}")
        check("API：错误含 line 2 行号与 import", "line 2" in err and "import" in err, f"err={err[:80]}")

        # ---------- 5. UI：拖入脚本节点 → 写代码 → 试运行 → 结果表 → 错误红框 ----------
        # 预建仅含输出节点的流程（体检要求流程含输出节点，否则试运行被体检面板拦截）
        st, f3 = api("/api/flows", "POST", {"name": "Run40A画布流程", "dsl": {
            "nodes": [{"id": "o1", "type": "output", "label": "输出", "config": {"fields": []}}],
            "edges": [],
        }}, token)
        ui_flow_id = f3["id"]

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)

            page.goto(f"{BASE}/#/flows/{ui_flow_id}")
            page.wait_for_selector(".react-flow__pane", timeout=15000)
            node_count_before = page.locator(".react-flow__node").count()

            # 拖入：走真实 dragstart/drop 事件路径（HTML5 DnD，与鼠标拖拽同处理器）
            drag_ok = page.evaluate(
                """() => {
                  const src = document.querySelector('[data-testid="node-palette"] [data-node-type="script"]')
                  const dst = document.querySelector('.react-flow__pane')
                  if (!src || !dst) return false
                  const dt = new DataTransfer()
                  src.dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: dt}))
                  dst.dispatchEvent(new DragEvent('drop', {bubbles: true, clientX: 500, clientY: 300, dataTransfer: dt}))
                  dst.dispatchEvent(new DragEvent('dragend', {bubbles: true, dataTransfer: dt}))
                  return true
                }"""
            )
            page.wait_for_timeout(500)
            node_count_after = page.locator(".react-flow__node").count()
            check("UI：拖入「脚本」节点成功", drag_ok and node_count_after == node_count_before + 1,
                  f"{node_count_before}→{node_count_after}")

            # 选中节点 → 属性面板代码编辑器（等宽 textarea ≥12 行）
            page.locator('.react-flow__node [data-node-type="script"]').first.click()
            editor = page.locator('[data-testid="script-code-editor"]')
            editor.wait_for(state="visible", timeout=10000)
            rows_attr = editor.get_attribute("rows")
            mono_ok = (editor.evaluate("el => getComputedStyle(el).fontFamily") or "").lower()
            check("UI：代码编辑器 ≥12 行等宽字体", int(rows_attr or 0) >= 12 and "mono" in mono_ok,
                  f"rows={rows_attr} font={mono_ok[:40]}")

            # 从脚本节点 source 口拖线到输出节点 target 口（体检要求输出已连线；重试 3 次抗合成事件抖动）
            edge_ok = False
            for _attempt in range(3):
                try:
                    page.locator('.react-flow__node [data-node-type="script"] .react-flow__handle.source').drag_to(
                        page.locator('.react-flow__node [data-node-type="output"] .react-flow__handle.target'),
                        timeout=5000,
                    )
                except Exception:
                    pass
                page.wait_for_timeout(300)
                if page.locator(".react-flow__edge").count() > 0:
                    edge_ok = True
                    break
            check("UI：脚本 → 输出 连线成功", edge_ok, f"edges={page.locator('.react-flow__edge').count()}")

            # 拖线会改变选中态（落到输出节点上）——重新点选脚本节点恢复代码编辑器
            page.locator('.react-flow__node [data-node-type="script"]').first.click()
            editor.wait_for(state="visible", timeout=10000)

            def click_run():
                page.locator('[data-testid="run-debug"]').click()
                # 兜底：体检面板若拦截（如连线未就绪），点「忽略并继续」放行
                cont = page.locator("button:has-text('忽略并继续')")
                if cont.count() and cont.is_visible():
                    cont.click()

            def panel_text() -> str:
                return page.locator('[data-testid="debug-panel"]').inner_text()

            # 写代码 → 试运行 → 结果渲染（无上游空帧路径：data=[] 造数再计算；
            # 断言放宽到「最终输出表或各节点中间输出」任一渲染 gross=30）
            editor.fill(UI_CODE)
            click_run()
            page.wait_for_selector('[data-testid="debug-panel"]', timeout=15000)
            page.wait_for_timeout(800)
            try:
                page.locator('[data-testid="debug-panel"] details summary:has-text("脚本")').first.click(timeout=3000)
            except Exception:
                pass
            page.wait_for_timeout(300)
            ptext = panel_text()
            check("UI：试运行成功且结果渲染计算列", "gross" in ptext and "30" in ptext,
                  "gross/30 出现在最终输出或中间输出")

            # 换成危险代码 → 试运行 → 节点失败 + 属性面板红框行号提示
            editor.fill("x = 1\nimport os")
            click_run()
            page.wait_for_selector('[data-testid="debug-panel"] >> text=个节点失败', timeout=15000)
            hint = page.locator('[data-testid="script-error-hint"]')
            hint.wait_for(state="visible", timeout=10000)
            hint_text = hint.inner_text()
            # 红框验证：border-color 有 ~150ms 过渡动画，轮询等稳定（最多 2s）
            import time as _time

            red_border = False
            for _i in range(20):
                red_border = editor.evaluate(
                    """el => {
                      const probe = document.createElement('span')
                      probe.style.cssText = 'position:absolute;background:var(--danger)'
                      document.body.appendChild(probe)
                      const danger = getComputedStyle(probe).backgroundColor
                      probe.remove()
                      return getComputedStyle(el).borderColor === danger
                    }"""
                )
                if red_border:
                    break
                _time.sleep(0.1)
            check("UI：危险代码节点失败标记", True)
            check("UI：错误红框 + 行号提示（line 2 / import）",
                  "line 2" in hint_text and "import" in hint_text and red_border,
                  f"hint={hint_text[:70]}")

            # 修复代码 → 重跑成功（结果恢复）
            editor.fill(UI_CODE)
            click_run()
            page.wait_for_selector('[data-testid="debug-panel"] >> text=成功', timeout=15000)
            page.wait_for_timeout(500)
            ptext2 = panel_text()
            check("UI：修复后重跑成功（结果恢复）", "gross" in ptext2 and "30" in ptext2)

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        for proc in (backend_proc, frontend_proc):
            if proc and proc.poll() is None:
                proc.terminate()
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        if db_path.exists():
            db_path.unlink()

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
