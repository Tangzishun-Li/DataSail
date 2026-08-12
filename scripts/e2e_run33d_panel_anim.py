#!/usr/bin/env python3
"""Run33-D E2E 冒烟：画布左右面板开合动画（宽度过渡 + 内容渐隐 + 折叠按钮反馈）。

自起自停（端口 5300/8050 自管）：全新隔离库 + 全新后端 + O4 首登改密适配（API 改密清标志）。
验收覆盖（0 FAIL 0 JS error）：
① 点折叠按钮 → 面板宽度动画 class（ds-side-closing）出现且最终收起
   （ds-side-closed + 宽度 28px + 节点库卸载 + 纵向页签出现）；折叠按钮 hover 图标 scale 反馈；
② 再点展开 → ds-side-open + 内容 ds-fade-in + 宽度恢复 240/300px；
③ immersive 全屏进出仍即时（进入即 count==0，无动画延迟；退出即恢复）；
④ prefers-reduced-motion：折叠直切（无 ds-side-closing class、transition-duration 0s）；
⑤ 画布 resize 后布局正常（canvas 宽度随面板状态自适应，节点不被遮挡）；
⑥ 右侧属性面板开合同样走 ds-side 动画链路。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run33d_panel_anim.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BACKEND_PORT = 5300
FRONTEND_PORT = 8050
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = "/Users/litz/codespace/DataSail/.venv/bin/python3"
BASE = f"http://127.0.0.1:{FRONTEND_PORT}"
API = f"http://127.0.0.1:{BACKEND_PORT}"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def kill_ports():
    for port in (BACKEND_PORT, FRONTEND_PORT):
        try:
            out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True, text=True).stdout.strip()
            for pid in out.splitlines():
                if pid:
                    subprocess.run(["kill", "-9", pid], capture_output=True)
        except Exception:
            pass


def side_width(page, testid: str) -> float:
    """面板容器宽度；locator 自动等待 attached，规避 React 重渲染间隙的偶发竞态。"""
    return page.locator(f'[data-testid="{testid}"]').evaluate("el => el.getBoundingClientRect().width")


def side_classes(page, testid: str) -> str:
    return page.locator(f'[data-testid="{testid}"]').get_attribute("class") or ""


def canvas_width(page) -> float:
    bb = page.locator(".ds-flow-canvas").bounding_box()
    return bb["width"] if bb else 0.0


def node_box(page, nid: str):
    return page.locator(f'.react-flow__node[data-id="{nid}"]').bounding_box()


def main():
    stamp = str(int(time.time()))
    flow_name = f"Run33D面板动画冒烟-{stamp}"
    base_dsl = {
        "nodes": [
            {
                "id": "n1", "type": "sql_source", "label": "查询",
                "config": {"datasource_id": None, "sql": "", "params": {},
                           "mock_rows": 5, "mock_columns": [{"name": "amount", "type": "number"}]},
                "position": {"x": 200, "y": 240},
            },
            {
                "id": "n2", "type": "output", "label": "输出",
                "config": {"fields": []},
                "position": {"x": 520, "y": 240},
            },
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    tmpdir = tempfile.mkdtemp(prefix="datasail_run33d_")
    db_path = os.path.join(tmpdir, "meta.db")

    kill_ports()  # 端口自管：清残留（只动 5300/8050）
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)  # 全局 PYTHONPATH 指向 hermes venv 会撞 pydantic_core
    env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
    env["DATASAIL_JWT_SECRET"] = "run33d-secret-0123456789abcdef"
    env["VITE_API_BASE"] = API  # 前端直连独立后端，绕开 dev proxy

    backend = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(BACKEND_PORT), "--log-level", "warning"],
        cwd=os.path.join(WORKTREE, "backend"),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    frontend = subprocess.Popen(
        ["node_modules/.bin/vite", "--host", "127.0.0.1", "--port", str(FRONTEND_PORT), "--strictPort"],
        cwd=os.path.join(WORKTREE, "frontend"),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )

    token = ""
    flow_id = None
    try:
        # ---- 等后端就绪 + 登录 ----
        for _ in range(120):
            try:
                s, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
                if s == 200:
                    token = login.get("access_token", "")
                    break
            except Exception:
                pass
            time.sleep(0.5)
        else:
            print("FAIL 后端未就绪")
            sys.exit(1)
        # O4 首登改密适配：新建库默认管理员 must_change_password=True；API 改密清标志（token 不吊销）
        st, _ = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token=token)
        check("O4 首登改密适配（must_change_password 清除）", st == 200, f"status={st}")

        # ---- 等前端就绪 + 预热 vite ----
        for _ in range(240):
            try:
                with urllib.request.urlopen(BASE + "/", timeout=3) as r:
                    ok_root = r.status == 200
                with urllib.request.urlopen(BASE + "/src/main.tsx", timeout=5) as r:
                    ok_mod = r.status == 200
                if ok_root and ok_mod:
                    break
            except Exception:
                pass
            time.sleep(0.5)
        else:
            print("FAIL 前端未就绪")
            sys.exit(1)
        time.sleep(2)  # 预构建收尾

        # ---- 建冒烟流程 ----
        status, flow = api("/api/flows", "POST", {"name": flow_name, "description": "Run33-D 面板动画冒烟", "dsl": base_dsl}, token)
        check("API 创建冒烟流程成功", status == 201 and bool(flow.get("id")), f"status={status}")
        flow_id = flow["id"]

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            # 与既有冒烟脚本同款过滤：vite dev 的资源加载噪音（ERR_CONNECTION_REFUSED 等）
            # 不计入 JS error；真实异常走 console error 文本与 pageerror 通道
            def on_console(m):
                if m.type != "error":
                    return
                if "Failed to load resource" in m.text:
                    return
                js_errors.append(m.text)

            page.on("console", on_console)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard**", timeout=30000)
            token = page.evaluate("localStorage.getItem('datasail_token') || ''")
            check("浏览器登录成功并拿到 token", bool(token))

            # 进编辑器（跳过画布提示 + 缩放控件不自动收起）
            page.evaluate(
                "(t) => { localStorage.clear(); localStorage.setItem('datasail_token', t);"
                " localStorage.setItem('ds_canvas_hint_seen', '1');"
                " localStorage.setItem('datasail:pref:controls_auto_collapse', '0'); }",
                token,
            )
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector('.react-flow__node[data-id="n1"]', timeout=90000)
            page.wait_for_selector('.react-flow__node[data-id="n2"]', timeout=15000)
            page.wait_for_timeout(800)

            # ============ 0. 基线：双面板展开 ============
            check("基线：节点库可见", page.locator('[data-testid="node-palette"]').count() == 1)
            check("基线：属性面板折叠钮可见", page.locator('button[aria-label="收起属性面板"]').count() == 1)
            w0 = side_width(page, "ds-side-left")
            check("基线：左面板宽 240px", abs(w0 - 240) < 3, f"w={w0:.1f}")
            check("基线：左面板为 ds-side-open", "ds-side-open" in side_classes(page, "ds-side-left"))
            base_canvas = canvas_width(page)
            check("基线：画布宽度受限（<1200px）", 900 < base_canvas < 1200, f"w={base_canvas:.0f}")

            # ============ ① 折叠左面板：宽度动画 class 出现且最终收起 ============
            fold_btn = page.locator('button[aria-label="收起节点库"]')
            fold_btn.hover()
            page.wait_for_timeout(250)
            # Tailwind v4 scale-* 写原生 CSS scale 属性（非 transform）
            t = page.evaluate(
                "document.querySelector('button[aria-label=\"收起节点库\"] svg')"
                " ? getComputedStyle(document.querySelector('button[aria-label=\"收起节点库\"] svg')).scale : ''"
            )
            check("① 折叠按钮 hover 图标 scale 反馈", "1.1" in t, t)
            fold_btn.click()
            page.wait_for_timeout(60)
            cls = side_classes(page, "ds-side-left")
            check("① 折叠后出现 ds-side-closing 动画 class", "ds-side-closing" in cls, cls[:120])
            tdur = page.evaluate(
                "getComputedStyle(document.querySelector('[data-testid=\"ds-side-left\"]')).transitionDuration"
            )
            check("① 宽度过渡 180ms（160-220ms 区间）", tdur in ("0.18s", "180ms"), tdur)
            mid_w = side_width(page, "ds-side-left")
            check("① 过渡中宽度已开始收窄（<240）", mid_w < 230, f"w={mid_w:.1f}")
            page.wait_for_timeout(450)
            cls = side_classes(page, "ds-side-left")
            check("① 最终 ds-side-closed + 无 closing", "ds-side-closed" in cls and "ds-side-closing" not in cls, cls[:120])
            w1 = side_width(page, "ds-side-left")
            check("① 收起后宽度 28px（纵向页签）", abs(w1 - 28) < 3, f"w={w1:.1f}")
            check("① 收起后节点库卸载（count==0）", page.locator('[data-testid="node-palette"]').count() == 0)
            check("① 收起后「展开节点库」页签出现", page.locator('button[aria-label="展开节点库"]').count() == 1)
            tab_btn = page.locator('button[aria-label="展开节点库"]')
            tab_btn.hover()
            page.wait_for_timeout(250)
            t = page.evaluate(
                "getComputedStyle(document.querySelector('button[aria-label=\"展开节点库\"] svg')).scale"
            )
            check("① 展开页签 hover 图标 scale 反馈", "1.1" in t, t)

            # ============ ② 展开：宽度恢复 + 内容淡入 ============
            tab_btn.click()
            page.wait_for_timeout(60)
            cls = side_classes(page, "ds-side-left")
            check("② 展开后出现 ds-side-open", "ds-side-open" in cls and "ds-side-closing" not in cls, cls[:120])
            check("② 内容容器 ds-fade-in 淡入 class",
                  page.locator('[data-testid="ds-side-left"] > div.ds-fade-in').count() == 1)
            page.wait_for_timeout(400)
            w2 = side_width(page, "ds-side-left")
            check("② 宽度恢复 240px", abs(w2 - 240) < 3, f"w={w2:.1f}")
            check("② 节点库重新挂载", page.locator('[data-testid="node-palette"]').count() == 1)
            check("② 折叠按钮回归", page.locator('button[aria-label="收起节点库"]').count() == 1)

            # ============ ⑥ 右侧属性面板：同样走 ds-side 动画链路 ============
            page.locator('button[aria-label="收起属性面板"]').click()
            page.wait_for_timeout(60)
            cls = side_classes(page, "ds-side-right")
            check("⑥ 右面板折叠出现 ds-side-closing", "ds-side-closing" in cls, cls[:120])
            page.wait_for_timeout(450)
            cls = side_classes(page, "ds-side-right")
            wr = side_width(page, "ds-side-right")
            check("⑥ 右面板最终收起（ds-side-closed + 28px）",
                  "ds-side-closed" in cls and abs(wr - 28) < 3, f"w={wr:.1f} {cls[:80]}")
            check("⑥ 「展开属性面板」页签出现", page.locator('button[aria-label="展开属性面板"]').count() == 1)
            page.locator('button[aria-label="展开属性面板"]').click()
            page.wait_for_timeout(60)
            cls = side_classes(page, "ds-side-right")
            check("⑥ 右面板展开 ds-side-open + 内容淡入",
                  "ds-side-open" in cls and page.locator('[data-testid="ds-side-right"] > div.ds-fade-in').count() == 1,
                  cls[:80])
            page.wait_for_timeout(400)
            wr = side_width(page, "ds-side-right")
            check("⑥ 右面板宽度恢复 300px", abs(wr - 300) < 3, f"w={wr:.1f}")

            # ============ ⑤ 画布 resize 后布局正常（节点不被遮挡） ============
            # 收起右面板再缩视口：canvas = 视口宽 - 左面板 240 - 右页签 28
            page.locator('button[aria-label="收起属性面板"]').click()
            page.wait_for_timeout(450)
            check("⑤ resize 前右面板已收起", abs(side_width(page, "ds-side-right") - 28) < 3)
            page.set_viewport_size({"width": 1280, "height": 800})
            page.wait_for_timeout(600)
            wc = canvas_width(page)
            expect = 1280 - 240 - 28
            check("⑤ resize 后画布宽度自适应（≈1012px）", abs(wc - expect) < 12, f"w={wc:.0f} expect≈{expect}")
            nb = node_box(page, "n1")
            cb = page.locator(".ds-flow-canvas").bounding_box()
            ok_inside = bool(nb and cb and nb["x"] >= cb["x"] - 1 and nb["x"] + nb["width"] <= cb["x"] + cb["width"] + 1)
            check("⑤ resize 后节点完整落在画布内（不被面板遮挡）", ok_inside,
                  f"node={nb and round(nb['x'])}..{nb and round(nb['x'] + nb['width'])} canvas={cb and round(cb['x'])}..{cb and round(cb['x'] + cb['width'])}")
            page.locator('button[aria-label="展开属性面板"]').click()
            page.wait_for_timeout(450)
            page.set_viewport_size({"width": 1600, "height": 950})
            page.wait_for_timeout(600)

            # ============ ③ immersive 全屏进出仍即时 ============
            page.locator('button:has-text("视图")').first.click()
            page.wait_for_timeout(200)
            page.locator('[data-testid="ribbon-fullscreen"]').click()
            page.wait_for_timeout(300)
            check("③ 全屏态：节点库/属性面板立即卸载（count==0）",
                  page.locator('[data-testid="node-palette"]').count() == 0
                  and page.locator('button[aria-label="收起属性面板"]').count() == 0)
            full_w = canvas_width(page)
            check("③ 全屏态：画布最大化（≥1390px）", full_w >= 1390, f"w={full_w:.0f}")
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            check("③ 退出全屏：节点库立即恢复可见", page.locator('[data-testid="node-palette"]').count() == 1)
            check("③ 退出全屏：属性面板恢复可见", page.locator('button[aria-label="收起属性面板"]').count() == 1)
            check("③ 退出全屏：画布宽度复原", abs(canvas_width(page) - base_canvas) < 40,
                  f"{base_canvas:.0f}→{canvas_width(page):.0f}")

            # ============ ④ prefers-reduced-motion：折叠直切（无动画 class） ============
            page.emulate_media(reduced_motion="reduce")
            page.locator('button[aria-label="收起节点库"]').click()
            page.wait_for_timeout(80)
            cls = side_classes(page, "ds-side-left")
            check("④ reduced-motion 折叠直切：无 ds-side-closing class",
                  "ds-side-closing" not in cls and "ds-side-closed" in cls, cls[:120])
            check("④ reduced-motion：节点库立即卸载", page.locator('[data-testid="node-palette"]').count() == 0)
            tdur = page.evaluate(
                "getComputedStyle(document.querySelector('[data-testid=\"ds-side-left\"]')).transitionDuration"
            )
            check("④ reduced-motion：宽度过渡 0s（motion-reduce 直切）", tdur in ("0s", "0.01ms", "0.00001s"), tdur)
            page.emulate_media(reduced_motion="no-preference")
            page.locator('button[aria-label="展开节点库"]').click()
            page.wait_for_timeout(400)
            check("④ 恢复后展开正常（240px + 节点库可见）",
                  abs(side_width(page, "ds-side-left") - 240) < 3
                  and page.locator('[data-testid="node-palette"]').count() == 1)

            check("全程 0 JS error", not js_errors and not page_errors,
                  f"console={len(js_errors)} page={len(page_errors)}")
            if js_errors:
                print("  JS errors:", js_errors[:5])
            browser.close()
    finally:
        # ---- 清理：API 删流程 + 停服务 + 删临时库 ----
        if token and flow_id:
            api(f"/api/flows/{flow_id}", "DELETE", token=token)
            api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
        kill_ports()
        shutil.rmtree(tmpdir, ignore_errors=True)

    print(f"\n===== Run33-D 冒烟结果: {len(passed)} passed / {len(failed)} failed =====")
    for f in failed:
        print("  FAILED:", f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
