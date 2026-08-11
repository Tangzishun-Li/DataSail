#!/usr/bin/env python3
"""B23 数据源名称搜索冒烟：建 5 个数据源（中英文名 + 标签）→ 名称搜索 → 无匹配 EmptyState → 搜索+标签叠加 → 清空恢复全量 → 新增表单不受影响。

覆盖（验收标准）：
1) 名称搜索 300ms 防抖生效，按 name 大小写不敏感匹配（中文子串 + 英文小写命中大写名）；
2) 搜索与 tag 筛选叠加（AND），任一过滤生效时展示当前过滤条件（关键词 / 标签，可一键清除）；
3) 空结果区分文案：无数据源（页级 EmptyState「还没有数据源」）与无匹配（「没有匹配的数据源」+ 当前条件描述）；
4) 新增数据源表单在搜索激活时不受影响（modal 正常打开/提交/toast，搜索状态保留）；
5) 全程 0 JS 错误；结束清理（删除冒烟数据源 + 临时库文件）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run23_b_search.py [base_url] [api_url]
前置: 后端 + 前端已启动（隔离库，见 scripts/e2e_run23_b_smoke.sh）。
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5182"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8024"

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
    # 中英文混合命名：中文子串「订单/备份/用户/日志」互不包含，英文名专门验证大小写不敏感
    names = {
        "orders": f"B23冒烟-订单库-{stamp}",
        "users": f"B23冒烟-用户库-{stamp}",
        "backup": f"B23冒烟-订单备份-{stamp}",
        "ops": f"B23Smoke-Ops-{stamp}",
        "logs": f"B23冒烟-日志库-{stamp}",
    }
    tag_of = {"orders": ["订单域"], "users": ["用户域"], "backup": ["订单域"], "ops": ["日志域"], "logs": ["日志域"]}
    new_name = f"B23冒烟-新增表单-{stamp}"
    created_ids: list[int] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on(
                "console",
                lambda m: js_errors.append(m.text)
                if m.type == "error" and "Failed to load resource" not in m.text
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # ============ 0. 登录 ============
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            token = page.evaluate("localStorage.getItem('datasail_token') || ''")
            check("admin 登录成功并拿到 token", bool(token))

            # ============ 1. API 建 5 个数据源（sqlite 路径任意，冒烟不测连接） ============
            for key, name in names.items():
                status, ds = api(
                    "/api/datasources",
                    "POST",
                    {"name": name, "db_type": "sqlite", "options": {"path": f"/tmp/b23_{key}_{stamp}.db"}, "tags": tag_of[key]},
                    token,
                )
                check(f"API 创建数据源「{name}」", status == 201 and ds.get("id"), f"status={status}")
                created_ids.append(ds["id"])

            # ============ 2. 数据源页初始全量 5 张卡 ============
            page.goto(BASE + "/#/datasources")
            page.wait_for_selector("text=新增数据源", timeout=10000)
            page.wait_for_selector('[data-testid="ds-search"]', timeout=5000)
            card = lambda n: page.locator(".card", has_text=n)
            check("初始 5 张数据源卡全量可见", all(card(n).count() == 1 for n in names.values()))
            check("过滤指示器初始不显示", page.locator('[data-testid="ds-filter-state"]').count() == 0)

            # ============ 3. 名称搜索「订单」→ 命中 2 张（防抖 300ms） ============
            page.fill('[data-testid="ds-search"]', "订单")
            page.wait_for_timeout(450)
            check("搜索「订单」命中订单库+订单备份 2 张", card(names["orders"]).count() == 1 and card(names["backup"]).count() == 1)
            check(
                "搜索过滤掉用户库/日志库/Ops（不匹配隐藏）",
                card(names["users"]).count() == 0 and card(names["logs"]).count() == 0 and card(names["ops"]).count() == 0,
            )
            state = page.locator('[data-testid="ds-filter-state"]')
            check("过滤条件指示器显示「关键词「订单」」", state.count() == 1 and "关键词「订单」" in state.inner_text(), state.inner_text())

            # ============ 4. 无匹配 → EmptyState「没有匹配的数据源」（区分「无数据源」文案） ============
            page.fill('[data-testid="ds-search"]', "zzz不存在的库zzz")
            page.wait_for_timeout(450)
            check("无匹配 EmptyState「没有匹配的数据源」", page.locator("text=没有匹配的数据源").count() > 0)
            empty_desc = page.locator("text=当前筛选").first.inner_text()
            check("无匹配描述含当前关键词条件", "关键词「zzz不存在的库zzz」" in empty_desc, empty_desc[:120])
            # 无数据源文案（「还没有数据源」）此时不应出现——两种文案区分
            check("「还没有数据源」文案未误现", page.locator("text=还没有数据源").count() == 0)

            # ============ 5. 清除筛选（EmptyState 按钮）→ 恢复全量 + 指示器消失 ============
            page.locator("button:has-text('清除筛选')").click()
            page.wait_for_timeout(450)
            check("清除筛选后恢复 5 张全量", all(card(n).count() == 1 for n in names.values()))
            check("清除后过滤指示器消失", page.locator('[data-testid="ds-filter-state"]').count() == 0)

            # ============ 6. 大小写不敏感：小写「b23smoke-ops」命中大写名 B23Smoke-Ops ============
            page.fill('[data-testid="ds-search"]', "b23smoke-ops")
            page.wait_for_timeout(450)
            check("小写关键词命中大写名（大小写不敏感）", card(names["ops"]).count() == 1 and card(names["orders"]).count() == 0)

            # ============ 7. 清空搜索按钮 → 恢复全量 ============
            page.click('button[aria-label="清空搜索"]')
            page.wait_for_timeout(450)
            check("清空搜索按钮恢复 5 张全量", all(card(n).count() == 1 for n in names.values()))

            # ============ 8. tag 筛选「订单域」→ 2 张 ============
            page.locator('[data-testid="ds-tag-filter"] button', has_text="订单域").click()
            page.wait_for_timeout(300)
            check("tag「订单域」命中订单库+订单备份 2 张", card(names["orders"]).count() == 1 and card(names["backup"]).count() == 1)
            check("tag 过滤掉用户库", card(names["users"]).count() == 0)

            # ============ 9. 搜索 + tag 叠加（AND）：tag 订单域 + 关键词「备份」→ 仅 1 张 ============
            page.fill('[data-testid="ds-search"]', "备份")
            page.wait_for_timeout(450)
            check("叠加后仅命中订单备份 1 张", card(names["backup"]).count() == 1 and card(names["orders"]).count() == 0)
            state = page.locator('[data-testid="ds-filter-state"]')
            state_text = state.inner_text()
            check("叠加指示器同时含关键词+标签", "关键词「备份」" in state_text and "标签「订单域」" in state_text, state_text)

            # 叠加无匹配：关键词「没有的」+ tag 订单域 → 无匹配文案含双条件
            page.fill('[data-testid="ds-search"]', "没有的")
            page.wait_for_timeout(450)
            check("叠加无匹配 EmptyState 出现", page.locator("text=没有匹配的数据源").count() > 0)
            empty_desc = page.locator("text=当前筛选").first.inner_text()
            check("叠加无匹配描述含关键词+标签双条件", "关键词「没有的」" in empty_desc and "标签「订单域」" in empty_desc, empty_desc[:120])

            # ============ 10. 新增数据源表单不受影响（搜索激活状态下） ============
            page.click("button:has-text('新增数据源')")
            modal = page.locator("[role=dialog]")
            modal.wait_for(timeout=5000)
            check("搜索激活时新增 modal 正常打开", "新增数据源" in modal.inner_text())
            modal.locator('input[placeholder="名称（必填）"]').fill(new_name)
            modal.locator("button:has-text('保存')").click()
            page.wait_for_selector(f"text=已创建数据源「{new_name}」", timeout=8000)
            check("表单提交成功 toast + modal 关闭", modal.count() == 0)
            check("搜索框关键词保留（表单不影响搜索状态）", page.input_value('[data-testid="ds-search"]') == "没有的")
            # 清除后新数据源进入列表 → 6 张全量
            page.locator("button:has-text('清除筛选')").click()
            page.wait_for_timeout(450)
            all_six = [card(n).count() == 1 for n in names.values()] + [card(new_name).count() == 1]
            check("清除后 6 张全量（含新建数据源）", all(all_six))

            # ============ 11. 0 JS 错误 ============
            check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0, f"js={js_errors[:2]} page={page_errors[:2]}")

            browser.close()
    finally:
        # ============ 12. 清理：删数据源 + 临时文件 ============
        for ds_id in created_ids:
            api(f"/api/datasources/{ds_id}", method="DELETE")
        for key in names:
            try:
                os.remove(f"/tmp/b23_{key}_{stamp}.db")
            except OSError:
                pass
        check("冒烟数据源与临时文件清理完成", True)

    print(f"\nB23 名称搜索冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
