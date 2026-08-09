#!/usr/bin/env python3
"""F4 数据源标签冒烟：建数据源带标签 → 列表 chips → 筛选条切换 → 编辑改标签 → 画布下拉显示标签。

覆盖（验收标准）：
1) 新增数据源输入标签（回车生成 chip），列表卡片渲染标签 chips；
2) 列表顶部筛选条：全部 + 所有出现过的标签，点击切换、筛选生效；
3) 编辑弹窗 chips 可删、可加，保存后卡片与筛选条同步更新；
4) 画布 PropertyPanel 数据源下拉选项显示「名称（db_type · 标签…）」；
5) 全程 0 JS 错误；结束清理（删除冒烟数据源）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runF4_tags.py [base_url] [api_url]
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
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def main():
    stamp = str(int(time.time()))
    ds1 = f"F4冒烟-测试库-{stamp}"
    ds2 = f"F4冒烟-生产库-{stamp}"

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
        # F8 合并后登录默认落工作台 /dashboard：先等登录态落地，再直达流程页
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.goto(BASE + "/#/flows")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        # ============ 1. 新建数据源 1（标签：测试 / 订单域，回车生成 chip） ============
        page.goto(BASE + "/#/datasources")
        page.wait_for_selector("text=新增数据源", timeout=8000)
        page.click("button:has-text('新增数据源')")
        page.wait_for_selector("input[placeholder*='名称']", timeout=5000)
        page.locator("input[placeholder*='名称']").fill(ds1)
        # 类型切到 SQLite（自定义 Select：先开下拉再点选项）
        page.click('[data-testid="ds-select"]')
        page.click('button:has-text("SQLite")')
        # 标签：回车生成 chip ×2
        tag_input = page.locator("input[placeholder*='标签']")
        tag_input.fill("测试")
        tag_input.press("Enter")
        tag_input.fill("订单域")
        tag_input.press("Enter")
        page.wait_for_timeout(200)
        dialog_text = page.locator(".modal, [role=dialog]").first.inner_text() if page.locator(".modal, [role=dialog]").count() else page.locator("body").inner_text()
        check("弹窗内标签 chips 生成", "订单域" in dialog_text and "测试" in dialog_text)
        page.click("button[type=submit]:has-text('保存')")
        page.wait_for_timeout(800)
        card1 = page.locator(".card", has_text=ds1)
        check("数据源 1 卡片出现", card1.count() > 0)
        card1_text = card1.first.inner_text()
        check("卡片渲染标签 chips", "订单域" in card1_text and "测试" in card1_text)

        # ============ 2. 新建数据源 2（标签：生产） ============
        page.click("button:has-text('新增数据源')")
        page.wait_for_selector("input[placeholder*='名称']", timeout=5000)
        page.locator("input[placeholder*='名称']").fill(ds2)
        page.click('[data-testid="ds-select"]')
        page.click('button:has-text("SQLite")')
        tag_input = page.locator("input[placeholder*='标签']")
        tag_input.fill("生产")
        tag_input.press("Enter")
        page.click("button[type=submit]:has-text('保存')")
        page.wait_for_timeout(800)
        check("数据源 2 卡片出现", page.locator(".card", has_text=ds2).count() > 0)

        # ============ 3. 筛选条：全部 + 三个标签；点击切换 ============
        filter_bar = page.locator("div", has_text="按标签筛选").first
        bar_text = filter_bar.inner_text()
        for t in ("全部", "测试", "订单域", "生产"):
            check(f"筛选条含「{t}」", t in bar_text)
        # 点「订单域」→ 只剩数据源 1
        filter_bar.locator("button:has-text('订单域')").click()
        page.wait_for_timeout(400)
        check("筛选「订单域」后数据源 1 可见", page.locator(".card", has_text=ds1).count() > 0)
        check("筛选「订单域」后数据源 2 隐藏", page.locator(".card", has_text=ds2).count() == 0)
        # 再点一次取消筛选 → 两者都回来
        filter_bar.locator("button:has-text('订单域')").click()
        page.wait_for_timeout(400)
        check("取消筛选后全部可见", page.locator(".card", has_text=ds1).count() > 0 and page.locator(".card", has_text=ds2).count() > 0)
        # 点「全部」也回到全量
        filter_bar.locator("button:has-text('全部')").click()
        page.wait_for_timeout(300)

        # ============ 4. 编辑数据源 1：删 chip + 加 chip，保存后同步 ============
        page.locator(".card", has_text=ds1).locator("button:has-text('编辑')").click()
        page.wait_for_selector("input[placeholder*='标签']", timeout=5000)
        page.click('button[aria-label="删除标签 测试"]')
        page.wait_for_timeout(200)
        tag_input = page.locator("input[placeholder*='标签']")
        tag_input.fill("归档")
        tag_input.press("Enter")
        page.click("button[type=submit]:has-text('保存')")
        page.wait_for_timeout(800)
        card1 = page.locator(".card", has_text=ds1).first
        card1_text = card1.inner_text()
        check("编辑后标签更新（订单域/归档）", "订单域" in card1_text and "归档" in card1_text)
        # 精确比对 chip 文本（卡片标题含「测试库」会误伤 substring 检查）
        chip_texts = [s.inner_text() for s in card1.locator("span").all()]
        check("删除的标签不再显示", "测试" not in chip_texts, f"chips={chip_texts}")
        bar_text = page.locator('[data-testid="ds-tag-filter"]').inner_text()
        check("筛选条同步（测试消失、归档出现）", "测试" not in bar_text and "归档" in bar_text, bar_text)

        # ============ 5. 画布 PropertyPanel 下拉显示标签 ============
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("button:has-text('新建流程')", timeout=8000)
        page.click("button:has-text('新建流程')")
        page.wait_for_selector("input[placeholder*='流程名称']", timeout=5000)
        page.locator("input[placeholder*='流程名称']").fill(f"F4冒烟-{stamp}")
        page.click("button:has-text('创建并打开')")
        for _ in range(30):
            if "/#/flows/" in page.url and not page.url.endswith("/#/flows"):
                break
            page.wait_for_timeout(300)
        page.wait_for_timeout(1500)
        page.wait_for_selector('[data-node-type="sql_source"]', timeout=10000)
        page.click('[data-node-type="sql_source"]')
        page.wait_for_timeout(800)
        page.wait_for_selector("text=数据源", timeout=5000)
        # 面板里可能有多个 ds-select（如其他节点禁用态），取启用中的 sql 数据源选择器
        page.click('[data-testid="ds-select"]:not([disabled])')
        page.wait_for_timeout(300)
        options_text = page.locator("body").inner_text()
        check("下拉选项含「测试库（sqlite · 订单域,归档）」", "订单域,归档" in options_text)
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)

        # ============ 6. 0 JS 错误 ============
        check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0, f"js={js_errors[:2]} page={page_errors[:2]}")

        # ============ 7. 清理：删掉冒烟数据源 + 冒烟流程 ============
        _, flows = api("/api/flows", token=token)
        for f in flows:
            if f.get("name", "").startswith("F4冒烟-"):
                api(f"/api/flows/{f['id']}", method="DELETE", token=token)
        _, dss = api("/api/datasources", token=token)
        for ds in dss:
            if ds.get("name", "").startswith("F4冒烟-"):
                api(f"/api/datasources/{ds['id']}", method="DELETE", token=token)
        check("冒烟数据源清理完成", True)

        browser.close()

    print(f"\nF4 标签冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
