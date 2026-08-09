#!/usr/bin/env python3
"""UI-T5 截图 + 冒烟：流程列表页现代化（FlowsPage.tsx 重绘后）

覆盖：
1) 空状态截图（1_empty_state.png）
2) 列表状态截图（2_list_state.png，含 stagger 入场完成后的卡片）
3) 加载骨架屏截图（3_loading_state.png，路由拦截延迟 /api/flows）
4) 功能抽查：hover 显示行内操作、搜索过滤+清空、新建弹窗、归档 toast、删除确认 toast
5) 全程 0 JS 错误

用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_t5_shots.py [base_url] [api_url]
前置: 后端 :8012（空库）+ vite :5177 已运行
"""
import json
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5177"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"
SHOTS = "/Users/litz/codespace/DataSail/.worktrees/t_c17199f6/docs/screenshots/t5-flows"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def main():
    import os
    os.makedirs(SHOTS, exist_ok=True)
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # ---- 种子数据（在空状态截图之后注入） ----
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": [{"name": "kw", "type": "string", "required": False}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    long_desc = "这是一条特别长的流程描述，用于验证卡片描述的两行优雅截断：查询订单明细、按城市聚合销售额、过滤异常订单，并把结果通过开放端口输出给下游系统调用，整体链路完整覆盖查询→转换→分支→输出四大环节。"
    seeded: list[int] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # ---- 登录 ----
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)

            # ---- 1. 空状态截图 ----
            page.wait_for_selector("text=还没有流程", timeout=10000)
            check("空状态渲染（还没有流程 + 双按钮）",
                  page.locator(".card button:has-text('从模板新建')").count() >= 1
                  and page.locator(".card button:has-text('新建流程')").count() >= 1)
            page.screenshot(path=f"{SHOTS}/1_empty_state.png")
            print(f"  [shot] {SHOTS}/1_empty_state.png")

            # ---- 注入种子数据（已发布/草稿/长描述/归档）后重载 ----
            f_pub = api("/api/flows", "POST", {"name": "T5 订单实时看板", "description": "按城市聚合销售额，输出为开放 API 供大屏轮询", "dsl": dsl}, token)
            f_draft = api("/api/flows", "POST", {"name": "T5 草稿待发布", "description": "还在编排中的流程", "dsl": dsl}, token)
            f_long = api("/api/flows", "POST", {"name": "T5 长描述截断验证", "description": long_desc, "dsl": dsl}, token)
            f_arch = api("/api/flows", "POST", {"name": "T5 归档示例", "description": "已归档的旧流程", "dsl": dsl}, token)
            api(f"/api/flows/{f_pub['id']}/publish", "POST", token=token)
            api(f"/api/flows/{f_arch['id']}", "PATCH", {"archived": True}, token=token)
            seeded.extend([f_pub["id"], f_draft["id"], f_long["id"], f_arch["id"]])

            # ---- 2. 列表状态截图（stagger 入场完成后） ----
            page.reload()
            page.wait_for_selector("text=T5 订单实时看板", timeout=10000)
            page.wait_for_timeout(1200)  # 等 stagger（3 卡 × 30ms）+ 入场动画完成
            n_cards = page.locator(".card-hover").count()
            check("列表渲染 3 张卡片（已发布/草稿/长描述；归档默认隐藏）", n_cards == 3, f"cards={n_cards}")
            # 已发布卡片有绿色徽章 + 复制按钮（hover 后才可见，先断言徽章）
            check("已发布徽章显示版本号 v1", page.locator("text=v1").count() >= 1)
            check("草稿徽章显示", page.locator("text=草稿").count() >= 1)
            # 归档流程默认不进「全部」列表（API 行为），切到「归档」Tab 验证筛选 + 统计徽章
            page.get_by_role("button", name="归档", exact=True).click()
            page.wait_for_selector("text=T5 归档示例", timeout=5000)
            check("归档筛选显示已归档卡片",
                  page.locator("text=T5 归档示例").count() == 1 and page.locator("text=1 已归档").count() >= 1)
            page.get_by_role("button", name="全部", exact=True).click()
            page.wait_for_selector("text=T5 订单实时看板", timeout=5000)
            # 描述截断：长描述卡片两行（line-clamp-2）
            clamp_ok = page.evaluate(
                """() => {
                    const el = [...document.querySelectorAll('p')].find(e => e.textContent.includes('特别长的流程描述'));
                    return el ? getComputedStyle(el).webkitLineClamp === '2' : false;
                }"""
            )
            check("长描述 line-clamp-2 截断", clamp_ok)
            page.screenshot(path=f"{SHOTS}/2_list_state.png")
            print(f"  [shot] {SHOTS}/2_list_state.png")

            # ---- 3. 加载骨架屏截图（拦截 /api/flows 延迟 1.2s） ----
            def slow_flows(route):
                time.sleep(1.2)
                route.continue_()

            page.route("**/api/flows*", slow_flows)
            page.reload()
            page.wait_for_selector("[data-testid=skeleton]", timeout=5000)
            page.wait_for_timeout(400)
            check("加载态骨架屏出现", True)
            page.screenshot(path=f"{SHOTS}/3_loading_state.png")
            print(f"  [shot] {SHOTS}/3_loading_state.png")
            page.unroute("**/api/flows*")
            page.wait_for_selector("text=T5 订单实时看板", timeout=10000)

            # ---- 4. hover 显示行内操作按钮组 ----
            card = page.locator(".card-hover", has_text="T5 订单实时看板").first
            card.hover()
            page.wait_for_timeout(300)
            menu_btn = card.locator("button[title='更多操作']")
            menu_op = menu_btn.evaluate("el => getComputedStyle(el.parentElement).opacity")
            check("hover 后行内操作组淡入（opacity≈1）", float(menu_op) > 0.9, f"opacity={menu_op}")
            copy_btn = card.locator("button[title='复制开放端口调用地址']")
            copy_op = copy_btn.evaluate("el => getComputedStyle(el).opacity")
            check("hover 后「复制调用地址」淡入", float(copy_op) > 0.9, f"opacity={copy_op}")
            page.mouse.move(0, 0)
            page.wait_for_timeout(300)
            copy_op2 = copy_btn.evaluate("el => getComputedStyle(el).opacity")
            check("移出卡片后复制按钮淡出", float(copy_op2) < 0.1, f"opacity={copy_op2}")

            # ---- 5. 搜索 + 清空 ----
            # 「看板」只命中名称（长描述里含「订单」，不能用来做唯一性搜索）
            page.fill("input[placeholder='搜索流程…']", "看板")
            page.wait_for_timeout(400)
            visible = page.locator(".card-hover:visible").count()
            check("搜索「看板」只留 1 张卡片", visible == 1, f"cards={visible}")
            page.click("button[title='清空搜索']")
            page.wait_for_timeout(400)
            after = page.locator(".card-hover:visible").count()
            check("清空搜索后恢复 3 张卡片", after == 3, f"visible={after}")

            # ---- 6. 新建流程弹窗（T2 Modal） ----
            page.click("button:has-text('新建流程')")
            page.wait_for_selector("input[placeholder='流程名称，如：库存查询']", timeout=5000)
            page.fill("input[placeholder='流程名称，如：库存查询']", "T5 弹窗测试")
            page.click("button:has-text('取消')")
            page.wait_for_selector("input[placeholder='流程名称，如：库存查询']", state="detached", timeout=5000)
            check("新建流程 Modal 打开/取消正常", True)

            # ---- 7. 归档（菜单 → toast） ----
            draft_card = page.locator(".card-hover", has_text="T5 草稿待发布").first
            draft_card.hover()
            page.wait_for_timeout(250)
            draft_card.locator("button[title='更多操作']").click()
            page.wait_for_timeout(300)
            # 菜单项在卡片内 ds-pop 弹出层中（页面还有筛选 Tab「归档」，需限定作用域）
            draft_card.locator("div[class*=ds-pop] button", has_text="归档").click()
            page.wait_for_timeout(700)
            check("归档成功 toast 出现", page.locator("text=流程「T5 草稿待发布」已归档").count() >= 1)

            # ---- 8. 删除（菜单 → 确认弹窗 → toast） ----
            long_card = page.locator(".card-hover", has_text="T5 长描述截断验证").first
            long_card.hover()
            page.wait_for_timeout(250)
            long_card.locator("button[title='更多操作']").click()
            page.wait_for_timeout(300)
            page.click("button:has-text('删除…')")
            page.wait_for_selector("text=删除流程", timeout=5000)
            page.click("button:has-text('删除')")
            page.wait_for_timeout(700)
            check("删除成功 toast 出现", page.locator("text=流程「T5 长描述截断验证」已删除").count() >= 1)

            # ---- 9. 0 JS 错误 ----
            real = [e for e in js_errors if "favicon" not in e.lower()]
            check("全程 0 JS 错误", len(real) == 0 and len(page_errors) == 0, "; ".join((real + page_errors)[:3]))

            browser.close()
    finally:
        for fid in seeded:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass

    print(f"\n===== T5 截图+冒烟：{len(passed)} 通过, {len(failed)} 失败 =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
