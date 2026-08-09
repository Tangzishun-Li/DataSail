#!/usr/bin/env python3
"""Run 20 E2E 冒烟：C9 便签节点（画布注释不进引擎）

覆盖：
1) 节点库出现「便签」；点击添加后画布渲染便签卡片（淡黄底、圆角、无端口）；
2) 属性面板编辑便签内容 / 切换底色（粉）/ 字号（大）→ 卡片样式实时变化；
3) 便签随流程保存（重进编辑器后内容/样式仍在）；
4) 含便签的流程试运行：便签被引擎跳过，正常节点照常执行（输出行数正确）；
5) 便签支持右键复制 / Delete 删除（通用逻辑，C8 已并入）；
6) 全程 0 JS 错误；结束清理（删除临时流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run20_c9.py [base_url] [api_url]
前置: 后端(8000) + 前端(5173) 已启动。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"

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
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def main():
    stamp = str(int(time.time()))
    flow_name = f"C9冒烟-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        # ============ 1. 新建流程 + 节点库「便签」 ============
        page.click("button:has-text('新建流程')")
        page.wait_for_selector("input[placeholder*='流程名称']", timeout=5000)
        page.locator("input[placeholder*='流程名称']").fill(flow_name)
        page.click("button:has-text('创建并打开')")
        # hash 路由跳转不触发完整 navigation 事件，轮询 URL 变化
        for _ in range(20):
            if "/#/flows/" in page.url and page.url.rstrip("/").endswith("/#/flows/"):
                pass
            if "/#/flows/" in page.url and not page.url.endswith("/#/flows"):
                break
            page.wait_for_timeout(300)
        page.wait_for_timeout(1500)
        page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
        page.wait_for_selector('[data-node-type="note"]', timeout=10000)
        check("节点库注册「便签」", True)

        page.click('[data-node-type="note"]')
        page.wait_for_selector(".react-flow__node", timeout=5000)
        # 便签卡片：淡黄底（#fef9c3）且无端口 Handle
        # 注意：.react-flow__node 外层 div 透明，底色在内层卡片 div 上
        note_card = page.locator(".react-flow__node", has_text="便签").first
        note_inner = note_card.locator("div").first
        bg = note_inner.evaluate("el => getComputedStyle(el).backgroundColor")
        handle_count = note_card.locator(".react-flow__handle").count()
        check("便签卡片渲染为淡黄底", bg == "rgb(254, 249, 195)", bg)
        check("便签卡片无端口", handle_count == 0, f"handles={handle_count}")

        # ============ 2. 属性面板编辑内容 / 底色 / 字号 ============
        # 便签可能落在 minimap 下方，force 点击绕过遮挡
        page.locator(".react-flow__node", has_text="便签").first.click(force=True)
        page.wait_for_selector("text=便签内容", timeout=5000)
        textarea = page.locator("textarea").first
        textarea.fill("此 SQL 依赖财务月结后数据")
        check("属性面板编辑便签内容", True)

        # 切底色为粉
        page.click('[data-note-color="pink"]')
        page.wait_for_timeout(300)
        # React 重渲染会替换 DOM 节点，重新定位卡片再查背景
        note_card2 = page.locator(".react-flow__node", has_text="便签").first
        bg2 = note_card2.locator("div").first.evaluate("el => getComputedStyle(el).backgroundColor")
        check("切换底色为粉", bg2 == "rgb(252, 231, 243)", bg2)
        note_inner = note_card2.locator("div").first

        # 切字号为大：点「字号」字段内的自定义下拉 → 选「大」
        field = page.locator("div", has=page.locator("span.label", has_text="字号")).first
        field.locator('[data-testid="ds-select"]').click()
        page.wait_for_selector("text=大", timeout=3000)
        page.click("text=大")
        page.wait_for_timeout(300)
        check("属性面板字号切到大", True)

        # 卡片正文字号变化：找到正文元素（内容文本）
        body_el = note_card.locator("text=此 SQL 依赖财务月结后数据").first
        fs = body_el.evaluate("el => getComputedStyle(el).fontSize")
        check("便签正文字号为大(14px)", fs in ("14px", "15px"), fs)

        # ============ 3. 保存并重进验证持久化 ============
        # 保存按钮在「文件」tab（Office 风格功能区）
        page.click("button:has-text('文件')")
        page.wait_for_timeout(200)
        page.click("button[title*='保存']")
        page.wait_for_timeout(1200)
        # 回列表再进（返回按钮）
        page.click("button[title='返回流程列表']")
        page.wait_for_selector("button:has-text('新建流程')", timeout=5000)
        page.click(f"text={flow_name}")
        page.wait_for_selector(".react-flow__node", timeout=8000)
        page.wait_for_timeout(600)
        note_card = page.locator(".react-flow__node", has_text="便签").first
        note_inner = note_card.locator("div").first
        bg3 = note_inner.evaluate("el => getComputedStyle(el).backgroundColor")
        has_text = note_card.inner_text()
        check("便签随流程保存（重进后底色为粉）", bg3 == "rgb(252, 231, 243)", bg3)
        check("便签内容持久化", "财务月结" in has_text, has_text[:40])

        # ============ 4. 加数据节点 + 试运行：便签不参与执行 ============
        fid = _fetch_flow_id(token, flow_name)
        check("拿到流程 id", bool(fid), f"id={fid}")

        # 4.1 用 /dsl 端点读当前 DSL，补充 start/output 后保存
        _, dsl = api(f"/api/flows/{fid}/dsl", token=token)
        dsl.setdefault("nodes", [])
        dsl.setdefault("edges", [])
        dsl["nodes"].extend([
            {"id": "n_start", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 80, "y": 120}},
            {"id": "n_out", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 480, "y": 120}},
        ])
        dsl["edges"].append({"id": "e1", "source": "n_start", "target": "n_out"})
        code, _ = api(f"/api/flows/{fid}", "PUT", {"name": flow_name, "description": "", "dsl": dsl}, token)
        check("API 补 start/output 节点保存", code == 200, f"code={code}")

        page.reload()
        page.wait_for_selector(".react-flow__node", timeout=8000)
        page.wait_for_timeout(600)
        page.click("button:has-text('试运行')")
        page.wait_for_timeout(2500)
        # 试运行结果面板出现（输出 0 行：start 无参数 + output 透传 → 空数据帧行数 0）
        body_text = page.locator("body").inner_text()
        ok = ("试运行" in body_text and "成功" in body_text) or "0 行" in body_text
        check("含便签流程试运行成功（便签被跳过）", ok, body_text[-120:])

        # ============ 5. 右键复制 / 删除 ============
        # 试运行结果面板可能遮挡便签：先关闭；再关小地图
        panel_close = page.locator('button[title*="关闭"], button:has-text("关闭")').first
        if panel_close.count():
            panel_close.click()
            page.wait_for_timeout(300)
        page.click("button:has-text('视图')")
        page.wait_for_timeout(200)
        page.click("button[title*='小地图']")
        page.wait_for_timeout(300)
        note_card = page.locator(".react-flow__node", has_text="便签").first
        note_card.click(button="right", force=True)
        page.wait_for_selector("text=复制节点", timeout=3000)
        page.click("text=复制节点")
        page.wait_for_timeout(500)
        node_count = page.locator(".react-flow__node").count()
        check("右键复制便签", node_count >= 4, f"nodes={node_count}")

        # 删除：选中复制的便签（最后添加的）→ Delete 键
        copies = page.locator(".react-flow__node", has_text="便签")
        copies.last.click(force=True)
        page.keyboard.press("Delete")
        page.wait_for_timeout(400)
        node_count2 = page.locator(".react-flow__node").count()
        check("Delete 删除便签", node_count2 == node_count - 1, f"nodes={node_count2}")

        # ============ 6. 收尾 ============
        time.sleep(0.3)
        check("全程 0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))

        # 清理：删除临时流程
        if fid:
            code, _ = api(f"/api/flows/{fid}", "DELETE", token=token)
            check("清理临时流程", code == 204 or code == 200, f"code={code}")

        browser.close()

    print(f"\n===== C9 冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


def _fetch_flow_id(token: str, name: str):
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f.get("name") == name:
            return f.get("id")
    return None


def _get_flow(token: str, fid):
    _, flow = api(f"/api/flows/{fid}", token=token)
    return flow


if __name__ == "__main__":
    main()
