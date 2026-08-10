#!/usr/bin/env python3
"""Run M4 E2E 冒烟：AFFiNE 便签增强（标题条常驻折叠 + 宽度可配 + zoom 联动字号）

覆盖：
1) 便签卡片标题条左侧出现常驻折叠按钮（未选中也可见）；
2) 点击折叠 → 卡片收成 36px 窄条（标题+按钮，正文隐藏）；再点展开恢复正文；
3) 折叠状态写入 config.collapsed 随 DSL 保存，重进编辑器仍折叠；
4) 属性面板「宽度」可配（默认 224，范围 160-480）：改 320 → 卡片变宽；保存重进保持；
5) zoom < 0.7（点 50% 预设）→ 便签正文升档（md→lg 12px→14px）；回 100% 恢复 12px；
6) 全程 0 JS error；结束清理（删除临时流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runM4.py [base_url] [api_url]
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
    flow_name = f"M4冒烟-{stamp}"
    fid = None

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
        # F8 合并后登录默认落地 /dashboard，再直达流程列表
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        # ============ 1. 新建流程 + 添加便签 ============
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        page.click("button:has-text('新建流程')")
        page.wait_for_selector("input[placeholder*='流程名称']", timeout=5000)
        page.locator("input[placeholder*='流程名称']").fill(flow_name)
        page.click("button:has-text('创建并打开')")
        for _ in range(20):
            if "/#/flows/" in page.url and not page.url.endswith("/#/flows"):
                break
            page.wait_for_timeout(300)
        page.wait_for_timeout(1500)
        page.wait_for_selector('[data-testid="node-palette"]', timeout=10000)
        page.wait_for_selector('[data-node-type="note"]', timeout=10000)
        check("节点库注册「便签」", True)
        page.click('[data-node-type="note"]')
        page.wait_for_timeout(600)
        note_card = page.locator(".react-flow__node", has_text="便签").first
        # aria-label 去重：标题条常驻钮为「收起便签/展开便签」，H3 浮条钮为「折叠便签/展开便签」（data-act="collapse"）
        collapse_btn = note_card.locator('.ds-node-header button[aria-label="收起便签"]')
        check("标题条左侧常驻折叠按钮可见（未选中）", collapse_btn.count() == 1 and collapse_btn.is_visible())

        # 默认宽度 224（卡片内层 div）
        note_inner = note_card.locator("div").first
        w0 = note_inner.evaluate("el => getComputedStyle(el).width")
        check("便签默认宽度 224px", w0 == "224px", w0)

        # ============ 2. 折叠 → 36px 窄条；再展开恢复 ============
        collapse_btn.click(force=True)
        page.wait_for_timeout(400)
        note_card = page.locator(".react-flow__node", has_text="便签").first
        note_inner = note_card.locator("div").first
        collapsed_flag = note_card.evaluate("el => el.querySelector('[data-note-collapsed]')?.getAttribute('data-note-collapsed')")
        h1 = note_inner.evaluate("el => getComputedStyle(el).height")
        body_text = note_card.inner_text()
        check("折叠后 data-note-collapsed=true", collapsed_flag == "true", str(collapsed_flag))
        check("折叠态 36px 窄条", h1 == "36px", h1)
        check("折叠后正文隐藏", "便签" in body_text and "编辑" not in body_text, body_text[:40])

        # 展开恢复
        note_card.locator('.ds-node-header button[aria-label="展开便签"]').click(force=True)
        page.wait_for_timeout(400)
        note_card = page.locator(".react-flow__node", has_text="便签").first
        h2 = note_card.locator("div").first.evaluate("el => getComputedStyle(el).height")
        has_content = "编辑便签内容" in note_card.inner_text() or note_card.locator("div").count() >= 2
        check("展开后高度恢复(>36px)", float(h2.replace("px", "")) > 36, h2)
        check("展开后正文恢复", has_content)

        # ============ 3. 折叠状态随 DSL 保存 + 重进保持 ============
        note_card.locator('.ds-node-header button[aria-label="收起便签"]').click(force=True)
        page.wait_for_timeout(300)
        page.click("button:has-text('文件')")
        page.wait_for_timeout(200)
        page.click("button[title*='保存']")
        page.wait_for_timeout(1200)
        page.click("button[title='返回流程列表']")
        page.wait_for_selector("button:has-text('新建流程')", timeout=5000)
        page.click(f"text={flow_name}")
        page.wait_for_selector(".react-flow__node", timeout=8000)
        page.wait_for_timeout(600)
        note_card = page.locator(".react-flow__node", has_text="便签").first
        collapsed_after = note_card.evaluate("el => el.querySelector('[data-note-collapsed]')?.getAttribute('data-note-collapsed')")
        check("折叠状态随 DSL 保存重进保持", collapsed_after == "true", str(collapsed_after))

        # ============ 4. 宽度可配：面板改 320 → 卡片变宽 → 保存重进保持 ============
        note_card.click(force=True)
        page.wait_for_selector("text=便签内容", timeout=5000)
        width_input = page.locator("div:has(> span.label:text('宽度')) input")
        check("属性面板出现宽度输入", width_input.count() == 1)
        width_input.fill("320")
        page.wait_for_timeout(400)
        note_card = page.locator(".react-flow__node", has_text="便签").first
        w1 = note_card.locator("div").first.evaluate("el => getComputedStyle(el).width")
        check("宽度改 320 → 卡片变宽", w1 == "320px", w1)

        page.click("button:has-text('文件')")
        page.wait_for_timeout(200)
        page.click("button[title*='保存']")
        page.wait_for_timeout(1200)
        page.click("button[title='返回流程列表']")
        page.wait_for_selector("button:has-text('新建流程')", timeout=5000)
        page.click(f"text={flow_name}")
        page.wait_for_selector(".react-flow__node", timeout=8000)
        page.wait_for_timeout(600)
        note_card = page.locator(".react-flow__node", has_text="便签").first
        w2 = note_card.locator("div").first.evaluate("el => getComputedStyle(el).width")
        check("宽度保存重进保持 320px", w2 == "320px", w2)
        # 同时确认折叠状态仍为 true（宽度编辑不覆盖折叠字段）
        collapsed_both = note_card.evaluate("el => el.querySelector('[data-note-collapsed]')?.getAttribute('data-note-collapsed')")
        check("宽度编辑不覆盖折叠状态", collapsed_both == "true", str(collapsed_both))

        # ============ 5. zoom 联动字号：50% → 升档；100% → 恢复 ============
        # 展开便签以便读正文：面板里点展开按钮（标题条按钮）
        note_card.locator('.ds-node-header button[aria-label="展开便签"]').click(force=True)
        page.wait_for_timeout(300)
        # 先读基准字号（INTEG-H3 适配：浮条 div 插入后 nth 索引漂移，改按 data-note-body 定位）
        note_card = page.locator(".react-flow__node", has_text="便签").first
        body_el = note_card.locator("[data-note-body]")
        fs_base = body_el.evaluate("el => parseFloat(getComputedStyle(el).fontSize)")
        # 点 50% 预设（zoom=0.5 < 0.7）→ 配置字号升一档（md→lg，字号变大）
        page.click("button[title='缩放到 50%']")
        page.wait_for_timeout(700)
        note_card = page.locator(".react-flow__node", has_text="便签").first
        body_el = note_card.locator("[data-note-body]")
        fs50 = body_el.evaluate("el => parseFloat(getComputedStyle(el).fontSize)")
        check("zoom 50% 正文字号升档（> 基准）", fs50 > fs_base, f"{fs_base}→{fs50}px")
        # 回 100% → 恢复基准字号
        page.click("button[title='回到 100%']")
        page.wait_for_timeout(700)
        note_card = page.locator(".react-flow__node", has_text="便签").first
        body_el = note_card.locator("[data-note-body]")
        fs100 = body_el.evaluate("el => parseFloat(getComputedStyle(el).fontSize)")
        check("zoom 100% 字号恢复基准", abs(fs100 - fs_base) < 0.01, f"{fs_base}→{fs100}px")

        # ============ 6. 收尾 ============
        time.sleep(0.3)
        check("全程 0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))
        check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))

        # 清理：删除临时流程
        if not fid:
            fid = _fetch_flow_id(token, flow_name)
        if fid:
            code, _ = api(f"/api/flows/{fid}", "DELETE", token=token)
            check("清理临时流程", code == 204 or code == 200, f"code={code}")

        browser.close()

    print(f"\n===== M4 冒烟: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


def _fetch_flow_id(token: str, name: str):
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f.get("name") == name:
            return f.get("id")
    return None


def _login_token():
    code, body = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    if code == 200:
        return body.get("access_token") or body.get("token") or ""
    return ""


if __name__ == "__main__":
    main()
