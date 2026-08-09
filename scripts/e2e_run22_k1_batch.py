#!/usr/bin/env python3
"""K1 流程列表批量管理冒烟：搜索防抖过滤 → 多选 → 批量导出 DSL → 批量删除 → Toast 计数

覆盖（验收标准逐条）：
1) 建 3 个流程（API 造数，页面刷新可见 3 张卡片）；
2) 搜索过滤：输入关键词 → 300ms 防抖后仅匹配卡片保留；乱词 → 「没有匹配的流程」占位
   + 「清空搜索」按钮一键复位；搜索与 all/archived 筛选叠加（此处验 all 默认态）；
3) 多选：勾选 checkbox → 批量工具栏出现「已选 N 项」；卡片点击在选中态切换为勾选；
   全选本页 → 计数=本页总数；清空 → 工具栏消失；
4) 批量导出 DSL：点击 → 下载 flows-batch-*.json，解析 count=3 且每项为标准 .flow.json 包；
5) 批量删除：确认弹窗列出全部 3 个名称 → 确认 → Toast「已删除 3 个流程」→ 列表清空、工具栏消失；
6) 全程 0 JS 错误；结束清理（删除残留流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run22_k1_batch.py [base_url] [api_url]
前置: 后端(默认 8000) + 前端(默认 5173) 已启动（隔离库 DATASAIL_DATABASE_URL）。
"""
import json
import re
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


def _dsl() -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def main():
    stamp = str(int(time.time()))
    names = [f"K1冒烟-{stamp}-A", f"K1冒烟-{stamp}-B", f"K1冒烟-{stamp}-C"]

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 0. 登录 + API 造数（3 个流程） ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=10000)
        page.goto(BASE + "/#/flows")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))

        flow_ids: list[int] = []
        for n in names:
            st, r = api("/api/flows", "POST", {"name": n, "dsl": _dsl()}, token)
            assert st == 201, r
            flow_ids.append(r["id"])
        check("API 造数 3 个流程", len(flow_ids) == 3, ",".join(map(str, flow_ids)))

        page.reload()
        page.wait_for_selector("text=新建流程", timeout=10000)
        page.wait_for_timeout(800)
        for n in names:
            check(f"列表可见「{n[-1]}」", page.locator(f".card:has-text('{n}')").count() >= 1)

        # ============ 1. 搜索过滤（300ms 防抖） ============
        search = page.locator("input[placeholder='搜索流程…']")
        search.fill(names[0])
        page.wait_for_timeout(700)  # 防抖 300ms + 渲染
        check("搜索后仅匹配卡片保留", page.locator(f".card:has-text('{names[0]}')").count() >= 1
              and page.locator(f".card:has-text('{names[1]}')").count() == 0)
        check("搜索中全选工具栏不出现（无选中）", page.locator('[data-testid="batch-toolbar"]').count() == 0)

        search.fill("不存在的关键词xyz")
        page.wait_for_timeout(700)
        check("乱词 → 「没有匹配的流程」占位", page.locator("text=没有匹配的流程").count() >= 1)
        page.click("button:has-text('清空搜索')")
        page.wait_for_timeout(500)
        check("清空搜索按钮复位列表", page.locator(f".card:has-text('{names[2]}')").count() >= 1
              and page.locator("text=没有匹配的流程").count() == 0)

        # ============ 2. 多选：checkbox / 卡片点击 / 全选本页 / 清空 ============
        page.locator(f'[data-testid="flow-check-{flow_ids[0]}"]').check()
        page.locator(f'[data-testid="flow-check-{flow_ids[1]}"]').check()
        page.wait_for_selector('[data-testid="batch-toolbar"]', timeout=5000)
        toolbar = page.locator('[data-testid="batch-toolbar"]')
        check("勾选 2 项后批量工具栏出现且计数正确",
              "已选 2 项" in toolbar.inner_text(), toolbar.inner_text().replace("\n", " "))

        # 选中态下点击卡片本体 → 切换为勾选（防误导航）；点描述区（不冒泡阻断的 Link 之外）
        page.locator(f".card:has-text('{names[2]}') p").click()
        page.wait_for_timeout(300)
        check("选中态下卡片点击切换为勾选（3 项）", "已选 3 项" in toolbar.inner_text())

        # 全选本页 → 计数不变（本就全选）→ 先清空再全选验证
        page.locator('input[aria-label="全选本页"]').check()
        check("全选本页（已全选时保持 3 项）", "已选 3 项" in toolbar.inner_text())
        page.click("button:has-text('清空')")
        page.wait_for_timeout(300)
        check("清空后工具栏消失", page.locator('[data-testid="batch-toolbar"]').count() == 0)

        # 重新勾选 3 个 → 批量导出
        for fid in flow_ids:
            page.locator(f'[data-testid="flow-check-{fid}"]').check()
        page.wait_for_selector('[data-testid="batch-toolbar"]', timeout=5000)

        # ============ 3. 批量导出 DSL（打包 JSON 下载） ============
        with page.expect_download(timeout=15000) as dl_info:
            page.click("button:has-text('批量导出 DSL')")
        dl = dl_info.value
        check("批量导出触发下载 flows-batch-*.json", dl.suggested_filename.startswith("flows-batch-"),
              dl.suggested_filename)
        with open(dl.path(), "r", encoding="utf-8") as fh:
            bundle = json.load(fh)
        check("导出包 count=3 且含标准单流程包",
              bundle.get("count") == 3 and bundle.get("format") == "datasail-flow-batch"
              and all(p.get("format") == "datasail-flow" for p in bundle["flows"]),
              f"count={bundle.get('count')}")

        # ============ 4. 批量删除：确认弹窗列名 → Toast 计数 → 列表清空 ============
        page.click("button:has-text('批量删除')")
        page.wait_for_selector("text=批量删除 3 个流程", timeout=5000)
        for n in names:
            check(f"确认弹窗列出「{n[-1]}」", page.locator(f"li:has-text('{n}')").count() >= 1)
        page.click("button:has-text('删除 3 个流程')")
        page.wait_for_selector('[role=status]:has-text("已删除 3 个流程")', timeout=10000)
        check("Toast 计数正确「已删除 3 个流程」", True)
        page.wait_for_timeout(1200)  # 等列表重载
        leftover = [n for n in names if page.locator(f".card:has-text('{n}')").count() > 0]
        check("批量删除后列表无残留", not leftover, ",".join(leftover))
        check("删除后工具栏消失（选中清空）", page.locator('[data-testid="batch-toolbar"]').count() == 0)

        # 后端复核：3 个流程已不在库里
        st, r = api("/api/flows", token=token)
        gone = all(fid not in [f["id"] for f in r] for fid in flow_ids)
        check("后端复核 3 个流程均已删除", st == 200 and gone)

        # ============ 5. 0 JS 错误 ============
        real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
        check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
        check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
        browser.close()

    print(f"\nK1 批量管理冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
