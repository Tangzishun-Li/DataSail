#!/usr/bin/env python3
"""UI-T5 E2E 冒烟 + 截图：流程列表页现代化（FlowsPage.tsx）

覆盖（对照验收清单）：
1) 列表态：卡片网格渲染（品牌渐变图标 / 状态徽章 / 描述截断 / 更新时间行）；
2) 新建流程：T2 Modal 内填名称 + 选模板 → 创建并打开（跳转编辑器）；
3) 搜索：输入关键词 → 列表即时过滤；清空按钮复位；
4) 归档：行内「更多操作」菜单 → 归档 → 成功 toast → 列表刷新；
5) 空状态：无匹配搜索 → EmptyState；删除全部测试流程 → 页面级 EmptyState（带引导按钮）；
6) 加载态：拦截 /api/flows 延迟 2s → 骨架屏（data-testid=skeleton）；
7) 截图 docs/screenshots/t5-flows/：列表态 / 空状态 / 加载态各 1 张；
8) 全程 0 JS 错误。

用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_t5_flows.py [base_url] [api_url]
前置: 后端 :8012 + vite :5197 已运行（VITE_PROXY_TARGET=http://127.0.0.1:8012）
"""
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5197"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "t5-flows")
PREFIX = "t5-flows"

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


def seed(token: str) -> list[int]:
    """建 3 条带描述的测试流程（1 草稿 / 1 发布 / 1 归档），返回 id 列表"""
    ids = []
    for name, desc in [
        (f"{PREFIX} 订单统计", "按城市聚合订单金额，输出 Top10 报表；支持日期区间与状态过滤"),
        (f"{PREFIX} 库存预警", "轮询库存表，低于阈值时输出预警记录并通知下游"),
        (f"{PREFIX} 客户画像", "合并订单与客户表，生成 360° 画像宽表，供看板使用"),
    ]:
        f = api("/api/flows", "POST", {"name": name, "description": desc, "dsl": {
            "nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                      {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}}],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }}, token=token)
        ids.append(f["id"])
    # 第 2 条发布一个版本（出现「已发布」徽章 + 复制调用地址按钮）
    api(f"/api/flows/{ids[1]}/publish", "POST", {"version": "v1", "comment": "首版"}, token=token)
    return ids


def cleanup(token: str):
    # ?archived=true 才能看到已归档流程（列表默认排除），否则归档残留会污染后续断言
    for f in api("/api/flows?archived=true", token=token):
        if f["name"].startswith(PREFIX):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    cleanup(token)
    os.makedirs(SHOTS, exist_ok=True)
    ids = seed(token)
    try:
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
            page.wait_for_url("**/#/flows", timeout=10000)
            page.wait_for_selector("text=新建流程", timeout=10000)
            page.wait_for_selector("[data-testid=skeleton]", state="detached", timeout=10000)

            # ---------- 1) 列表态 ----------
            check("列表渲染 3 张测试卡片", page.locator(f"text={PREFIX} 订单统计").count() == 1)
            check("状态徽章：草稿", page.locator("text=草稿").count() >= 1)
            check("状态徽章：已发布 v1", page.locator("text=v1").count() >= 1)
            check("描述截断显示", page.locator("text=按城市聚合订单金额").count() == 1)
            # useCountUp 0→3 滚动 600ms，需等动画结束再断言终值
            page.wait_for_selector("text=3 个流程", timeout=5000)
            check("统计徽章：3 个流程", True)
            page.screenshot(path=f"{SHOTS}/1_flows_list.png", full_page=False)
            check("截图：列表态", True)

            # ---------- 2) 新建流程（T2 Modal）----------
            page.click("button:has-text('新建流程')")
            page.wait_for_selector("#create-flow-name", timeout=5000)
            page.fill("#create-flow-name", f"{PREFIX} 新建冒烟")
            page.click("button[type=submit]:has-text('创建并打开')")
            page.wait_for_url("**/#/flows/*", timeout=10000)
            cur = page.url
            check("新建流程跳转编辑器", "/flows/" in cur and cur != f"{BASE}/#/flows", cur)
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("text=新建流程", timeout=10000)
            page.wait_for_selector("[data-testid=skeleton]", state="detached", timeout=10000)

            # ---------- 3) 搜索 ----------
            page.fill("input[placeholder='搜索流程…']", "订单")
            page.wait_for_timeout(400)
            check("搜索过滤：只剩订单统计", page.locator(f"text={PREFIX} 订单统计").count() == 1)
            check("搜索过滤：库存预警被滤掉", page.locator(f"text={PREFIX} 库存预警").count() == 0)
            page.fill("input[placeholder='搜索流程…']", "不存在的关键词xyz")
            page.wait_for_timeout(400)
            check("无匹配搜索显示空状态", page.locator("text=没有匹配的流程").count() == 1)
            page.click("button[aria-label='清空搜索']")
            page.wait_for_timeout(300)
            check("清空搜索复位列表", page.locator(f"text={PREFIX} 库存预警").count() == 1)

            # ---------- 4) 归档（行内菜单）----------
            card = page.locator(f"text={PREFIX} 订单统计").locator("xpath=ancestor::div[contains(@class,'card')]").first
            card.hover()
            page.wait_for_timeout(300)
            menu_btn = card.locator("button[aria-label='更多操作']")
            menu_btn.click()
            page.wait_for_selector("div[class*=ds-pop] button", timeout=5000)
            card.locator("div[class*=ds-pop] button", has_text="归档").click()
            page.wait_for_selector("text=流程「t5-flows 订单统计」已归档", timeout=5000)
            check("归档成功 toast", True)
            page.wait_for_timeout(800)
            # 归档后卡片从「全部」列表消失（API 默认不含已归档），切「归档」Tab 验证
            # 注意 toast 文案含流程名，卡片断言需限定 .card-hover 作用域
            check("归档后卡片从全部列表消失",
                  page.locator(".card-hover", has_text=f"{PREFIX} 订单统计").count() == 0)
            page.get_by_role("button", name="归档", exact=True).click()
            page.wait_for_selector(f".card-hover:has-text('{PREFIX} 订单统计')", timeout=5000)
            arch_card = page.locator(".card-hover", has_text=f"{PREFIX} 订单统计")
            check("归档 Tab 显示已归档卡片", arch_card.count() >= 1)
            arch_card.locator("text=已归档").first.wait_for(timeout=5000)
            check("已归档卡片带已归档徽章", True)
            page.wait_for_selector("text=1 已归档", timeout=5000)
            check("归档统计徽章 1 已归档", True)
            page.get_by_role("button", name="全部", exact=True).click()
            page.wait_for_selector(f"text={PREFIX} 库存预警", timeout=5000)

            # ---------- 5) 空状态（页面级）----------
            cleanup(token)
            # 当前已在 #/flows：goto 同 URL 是同文档导航不会重新拉取，必须 reload
            page.reload()
            page.wait_for_selector("text=还没有流程", timeout=10000)
            check("页面级空状态标题", True)
            check("空状态引导按钮", page.locator("button:has-text('从模板新建')").count() >= 1)
            page.screenshot(path=f"{SHOTS}/2_empty_state.png")
            check("截图：空状态", True)

            # ---------- 6) 加载态（骨架屏）----------
            seed(token)

            def slow_route(route):
                time.sleep(2.2)
                route.continue_()

            page.route("**/api/flows", slow_route)
            page.reload()
            page.wait_for_selector("[data-testid=skeleton]", timeout=5000)
            page.screenshot(path=f"{SHOTS}/3_loading.png")
            check("截图：加载态骨架屏", True)
            page.unroute("**/api/flows")
            page.wait_for_selector(f"text={PREFIX} 订单统计", timeout=10000)
            check("加载完成后列表正常", True)

            check("0 JS 错误", not js_errors and not page_errors, "; ".join(js_errors[:3] + page_errors[:3]))
            browser.close()
    finally:
        cleanup(token)

    print(f"\nUI-T5 FlowsPage 冒烟 结果: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
