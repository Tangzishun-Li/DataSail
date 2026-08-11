#!/usr/bin/env python3
"""Run27-C E2E 冒烟：流程列表「卡片/列表」视图切换（FlowsPage 双视图 + localStorage 持久化）。

覆盖（验收标准逐条）：
1) 默认卡片视图；切「列表」即时生效，localStorage datasail:flows_view 持久化，刷新后保持；
2) 列表视图列：勾选 | 名称（星标/归档徽标/草稿-已发布徽标）| 版本 | 上次运行（N3 徽标+时间）| 更新时间 | 操作；
3) 两视图共享搜索/批量选择/星标逻辑：selected 跨视图一致（列表勾选 → 卡片仍勾选）；
   列表行点击：勾选模式防误导航（点行只切勾选、URL 不变），无选中时点行进编辑器；
4) 列表模式星标乐观切换 + 置顶重排、回收站视图行（恢复/彻底删除）可用、空态可用；
5) 全程 0 JS error；结束清理隔离库种子数据。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run27c_flows_view.py [base_url] [api_url] [meta_db]
前置: 本分支后端(5300) + 前端(8050) 已启动（独立库，driver 已清 O4 首登改密标志）。
"""
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_run27c.db"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "scripts", "docs", "screenshots", "run27c-flows-view")

PASSWORD = "admin123"
NAME_A = "冒烟流程A-已发布"
NAME_B = "冒烟流程B-草稿"
NAME_C = "冒烟流程C-归档"
NAME_D = "冒烟流程D-普通"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", raw: bytes | None = None, content_type: str = "application/json"):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", content_type)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, data=data, timeout=120) as r:
            rd = r.read() or b"null"
            try:
                return r.status, json.loads(rd)
            except json.JSONDecodeError:
                return r.status, {"_raw": rd[:200].decode("utf-8", "replace")}
    except urllib.error.HTTPError as e:
        rd = e.read() or b"null"
        try:
            return e.code, json.loads(rd)
        except json.JSONDecodeError:
            return e.code, {"_raw": rd[:200].decode("utf-8", "replace")}


# 常量数据 → 输出 骨架 DSL（无需数据源，debug-run 可成功并落运行记录 → N3 徽标）
CONST_DSL = {
    "nodes": [
        {"id": "c1", "type": "constant", "label": "常量数据", "config": {"fields": ["name", "amount"], "rows": [{"name": "示例", "amount": 100}]}},
        {"id": "o1", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [{"id": "e1", "source": "c1", "target": "o1"}],
}
BLANK_DSL = {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []}


def db_clean():
    """直连隔离库删种子数据（FK 安全顺序：运行/版本/审计 → 流程）。"""
    if not os.path.exists(META_DB):
        return
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        conn.execute("DELETE FROM flow_runs WHERE flow_id NOT IN (SELECT id FROM flows)")
        conn.execute("DELETE FROM flow_versions WHERE flow_id NOT IN (SELECT id FROM flows)")
        conn.execute(
            "DELETE FROM audit_logs WHERE resource_type = 'flow' AND resource_id NOT IN (SELECT id FROM flows)"
        )
        conn.execute("DELETE FROM flows WHERE name IN (?, ?, ?, ?)", (NAME_A, NAME_B, NAME_C, NAME_D))
        conn.commit()
    finally:
        conn.close()


def main():
    token = ""
    db_clean()
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": PASSWORD})
    assert login.get("access_token"), f"API 登录失败: {login}"
    token = login["access_token"]
    # O4 自愈：新建库默认 must_change_password=True；脚本内自证清理
    if login.get("must_change_password"):
        st, ch = api("/api/me/password", "POST", {"old_password": PASSWORD, "new_password": PASSWORD}, token)
        check("O4 首登改密标志已清除", st == 200, f"status={st}")
    else:
        check("O4 首登改密标志无需清除", True)

    # ---- 造数：A 已发布+已运行+已星标 / B 草稿 / C 已归档（归档不进默认列表） / D 普通草稿 ----
    flow_ids: dict[str, int] = {}

    def create(name: str, dsl: dict) -> int:
        st, body = api("/api/flows", "POST", {"name": name, "dsl": dsl}, token)
        assert st == 201, f"创建 {name} 失败: {st} {body}"
        return body["id"]

    flow_ids["A"] = create(NAME_A, CONST_DSL)
    flow_ids["B"] = create(NAME_B, BLANK_DSL)
    flow_ids["C"] = create(NAME_C, BLANK_DSL)
    flow_ids["D"] = create(NAME_D, BLANK_DSL)
    check("造数：4 个流程", len(flow_ids) == 4, f"ids={flow_ids}")

    st, pub = api(f"/api/flows/{flow_ids['A']}/publish", "POST", {}, token)
    check("造数：A 发布", st == 200 and bool(pub.get("version")), f"status={st} version={pub.get('version')}")
    st, run = api(f"/api/flows/{flow_ids['A']}/debug-run", "POST", {"params": {}}, token)
    check("造数：A 试运行（N3 徽标数据）", st == 200, f"status={st} run={run.get('run_id')}")
    st, star = api(f"/api/flows/{flow_ids['A']}/star", "PATCH", {"starred": True}, token)
    check("造数：A 星标", st == 200 and star.get("starred") is True, f"status={st}")
    st, arc = api(f"/api/flows/{flow_ids['C']}", "PATCH", {"archived": True}, token)
    check("造数：C 归档", st == 200 and arc.get("archived") is True, f"status={st}")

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
            page.wait_for_selector("input[type=password]", timeout=30000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill(PASSWORD)
            page.click("button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=30000)
            os.makedirs(SHOTS, exist_ok=True)

            # ===== 1) 默认卡片视图 =====
            page.goto(BASE + "/#/flows")
            page.get_by_text(NAME_A, exact=True).first.wait_for(state="visible", timeout=20000)
            card_seg = page.locator('[data-testid="flows-view-card"]')
            list_seg = page.locator('[data-testid="flows-view-list"]')
            check("默认视图为「卡片」", card_seg.get_attribute("aria-pressed") == "true")
            check("默认无列表视图", page.locator('[data-testid="flows-list"]').count() == 0)
            check("卡片视图渲染 A/B/D 3 张卡", page.get_by_text(NAME_A, exact=True).count() >= 1
                  and page.get_by_text(NAME_B, exact=True).count() >= 1
                  and page.get_by_text(NAME_D, exact=True).count() >= 1)
            check("归档流程不进默认列表（C 不可见）", page.get_by_text(NAME_C, exact=True).count() == 0)
            page.screenshot(path=os.path.join(SHOTS, "1-card-default.png"))

            # ===== 2) 切列表视图：即时生效 + localStorage 持久化 + 刷新保持 =====
            list_seg.click()
            table = page.locator('[data-testid="flows-list"]')
            table.wait_for(state="visible", timeout=10000)
            check("切「列表」即时生效（表格出现）", True)
            rows = table.locator("tbody tr")
            check("列表视图渲染 3 行", rows.count() == 3, f"rows={rows.count()}")
            ls_val = page.evaluate("localStorage.getItem('datasail:flows_view')")
            check("localStorage 已写 datasail:flows_view=list", ls_val == "list", f"value={ls_val}")
            page.reload()
            table.wait_for(state="visible", timeout=10000)
            check("刷新后保持列表视图", list_seg.get_attribute("aria-pressed") == "true"
                  and table.count() == 1)
            page.screenshot(path=os.path.join(SHOTS, "2-list.png"))

            # ===== 3) 列表列内容：徽标 / 版本 / N3 上次运行 / 更新时间 =====
            row_a = table.locator(f"tr:has-text('{NAME_A}')")
            row_b = table.locator(f"tr:has-text('{NAME_B}')")
            row_d = table.locator(f"tr:has-text('{NAME_D}')")
            check("A 行：已发布徽标", row_a.locator("span.badge", has_text="已发布").count() == 1)
            check("A 行：版本列显示 v1", row_a.locator("td").nth(2).get_by_text("v1", exact=True).count() == 1,
                  f"version={row_a.locator('td').nth(2).inner_text().strip()}")
            last_run_a = row_a.locator("td").nth(3).inner_text()
            check("A 行：N3 上次运行（成功/失败 · 时间）", ("成功" in last_run_a or "失败" in last_run_a) and "·" in last_run_a,
                  f"cell={last_run_a.strip()}")
            check("A 行：更新时间非空", row_a.locator("td").nth(4).inner_text().strip() not in ("", "—"))
            check("B 行：草稿徽标", row_b.locator("span.badge", has_text="草稿").count() == 1)
            check("B 行：版本列 —", row_b.locator("td").nth(2).inner_text().strip() == "—")
            check("B 行：上次运行 —", row_b.locator("td").nth(3).inner_text().strip() == "—")
            check("D 行：草稿徽标", row_d.locator("span.badge", has_text="草稿").count() == 1)
            check("A 行：星标 aria-pressed=true", row_a.locator('button[aria-label^="取消星标"]').get_attribute("aria-pressed") == "true")
            ops_a = row_a.locator("td").nth(5).inner_text()
            check("A 行：操作列含 编辑/分享", "编辑" in ops_a and "分享" in ops_a)
            # ⋮ 更多菜单（列表视图内弹出不被 overflow 裁剪，与卡片共用 menuItemsFor）
            row_a.locator('button[aria-label="更多操作"]').click()
            menu = page.locator(".ds-pop")
            menu.wait_for(state="visible", timeout=5000)
            menu_text = menu.inner_text()
            check("列表行 ⋮ 菜单弹出且含关键项", "打开" in menu_text and "导出 .flow.json" in menu_text
                  and "版本历史…" in menu_text and "重命名" in menu_text and "归档" in menu_text and "删除…" in menu_text,
                  f"menu={menu_text.strip()[:60]}")
            page.keyboard.press("Escape")
            page.mouse.click(10, 10)  # 点外部关闭菜单，防遮挡后续操作
            page.wait_for_timeout(300)

            # ===== 4) 搜索在列表模式可用（与卡片同一过滤逻辑） =====
            page.locator('input[placeholder="搜索流程…"]').fill("草稿")
            page.wait_for_timeout(600)  # 300ms 防抖
            check("列表模式搜索「草稿」：只剩 B 一行", rows.count() == 1 and row_b.count() == 1, f"rows={rows.count()}")
            page.locator('input[placeholder="搜索流程…"]').fill("")
            page.wait_for_timeout(600)
            check("清空搜索：恢复 3 行", rows.count() == 3)

            # ===== 5) 勾选批量：跨视图 selected 一致 =====
            page.locator(f'[data-testid="flow-check-{flow_ids["A"]}"]').check()
            page.locator(f'[data-testid="flow-check-{flow_ids["B"]}"]').check()
            toolbar = page.locator('[data-testid="batch-toolbar"]')
            toolbar.wait_for(state="visible", timeout=5000)
            check("列表勾选 2 行 → 批量工具栏出现", toolbar.locator("text=已选 2 项").count() == 1)
            check("列表勾选行有选中高亮", row_a.evaluate("(el) => getComputedStyle(el).backgroundColor") != "rgba(0, 0, 0, 0)")
            # 切卡片：勾选态跨视图一致
            card_seg.click()
            page.wait_for_timeout(300)
            check("切卡片后 A 仍勾选", page.locator(f'[data-testid="flow-check-{flow_ids["A"]}"]').is_checked())
            check("切卡片后 B 仍勾选", page.locator(f'[data-testid="flow-check-{flow_ids["B"]}"]').is_checked())
            check("切卡片后批量工具栏仍在", page.locator('[data-testid="batch-toolbar"]').is_visible())
            # 切回列表：仍勾选
            list_seg.click()
            table.wait_for(state="visible", timeout=10000)
            check("切回列表后 A 仍勾选", page.locator(f'[data-testid="flow-check-{flow_ids["A"]}"]').is_checked())

            # ===== 6) 列表行点击：勾选模式防误导航 =====
            # 有选中时点行（更新时间列，无内嵌交互元素）→ 只切勾选，URL 不变
            row_b.locator("td").nth(4).click()
            page.wait_for_timeout(200)
            check("勾选模式行点击：B 取消勾选", not page.locator(f'[data-testid="flow-check-{flow_ids["B"]}"]').is_checked())
            check("勾选模式行点击：URL 未跳转", "#/flows" in page.url and f"/flows/{flow_ids['B']}" not in page.url, f"url={page.url}")
            # 清空选择
            toolbar.locator("button:has-text('清空')").click()
            page.wait_for_timeout(200)
            check("清空选择：批量工具栏消失", page.locator('[data-testid="batch-toolbar"]').count() == 0)

            # ===== 7) 无选中时行点击 → 打开流程编辑器 =====
            row_a.locator("td").nth(4).click()
            page.wait_for_url(f"**/#/flows/{flow_ids['A']}", timeout=10000)
            check("无选中行点击：进入编辑器", True)
            page.goto(BASE + "/#/flows")
            table.wait_for(state="visible", timeout=10000)

            # ===== 8) 列表模式星标：乐观切换 + 置顶重排 =====
            # 先取消 A 星标（UI），再星标 B → 此时仅 B 星标，应置顶
            row_a.locator('button[aria-label^="取消星标"]').click()
            page.wait_for_timeout(400)
            check("A 取消星标（列表模式 UI）", row_a.locator('button[aria-label^="星标"]').get_attribute("aria-pressed") == "false")
            star_b = row_b.locator('button[aria-label^="星标"]')
            star_b.click()
            page.wait_for_timeout(400)
            check("B 星标后 aria-pressed=true", row_b.locator('button[aria-label^="取消星标"]').count() == 1)
            first_row_name = table.locator("tbody tr").first.locator("td").nth(1).inner_text()
            check("B 星标后置顶重排（首行=B）", NAME_B in first_row_name, f"first={first_row_name.strip()}")
            # 恢复初始态：取消 B 星标 + 恢复 A 星标
            row_b.locator('button[aria-label^="取消星标"]').click()
            page.wait_for_timeout(400)
            row_a.locator('button[aria-label^="星标"]').click()
            page.wait_for_timeout(400)
            check("B 取消星标恢复", row_b.locator('button[aria-label^="星标"]').count() == 1)
            check("A 星标恢复", row_a.locator('button[aria-label^="取消星标"]').count() == 1)

            # ===== 9) 回收站视图在列表模式可用（恢复/彻底删除按钮） =====
            st, _ = api(f"/api/flows/{flow_ids['C']}", "DELETE", token=token)
            check("造数：C 移入回收站", st == 204, f"status={st}")
            page.locator('[data-testid="flows-filter-trash"]').click()
            trash_row = table.locator(f"tr:has-text('{NAME_C}')")
            trash_row.wait_for(state="visible", timeout=10000)
            check("回收站列表行显示「已删除」徽标", trash_row.locator("span.badge", has_text="已删除").count() == 1)
            check("回收站行含 删除于 时间", "删除于" in trash_row.locator("td").nth(4).inner_text())
            check("回收站行含 恢复/彻底删除", trash_row.locator("button:has-text('恢复')").count() == 1
                  and trash_row.locator("button:has-text('彻底删除')").count() == 1)
            page.screenshot(path=os.path.join(SHOTS, "3-trash-list.png"))
            trash_row.locator("button:has-text('恢复')").click()
            page.get_by_text("回收站是空的", exact=True).wait_for(state="visible", timeout=10000)
            check("恢复后回收站空态（列表模式同样可用）", True)
            # 归档视图列表模式：C 已恢复且归档
            page.locator('[data-testid="flows-filter-archived"]').click()
            table.locator(f"tr:has-text('{NAME_C}')").wait_for(state="visible", timeout=10000)
            check("归档视图列表行显示 C（已归档徽标）",
                  table.locator(f"tr:has-text('{NAME_C}')").locator("span.badge", has_text="已归档").count() == 1)
            page.locator('[data-testid="flows-filter-all"]').click()
            table.locator(f"tr:has-text('{NAME_A}')").wait_for(state="visible", timeout=10000)

            # ===== 10) 空态（无匹配）在列表模式可用 =====
            page.locator('input[placeholder="搜索流程…"]').fill("不存在的流程zzz")
            page.get_by_text("没有匹配的流程", exact=True).wait_for(state="visible", timeout=10000)
            check("列表模式无匹配空态可用", True)
            page.locator('input[placeholder="搜索流程…"]').fill("")
            table.wait_for(state="visible", timeout=10000)

            page.wait_for_timeout(500)
            js = [m for m in js_errors if "favicon" not in m.lower()]
            check("全程 0 JS error", len(js) == 0 and len(page_errors) == 0, f"console={len(js)} pageerror={len(page_errors)}")
            if js:
                print("  JS errors:", js[:5])
            if page_errors:
                print("  Page errors:", page_errors[:5])
    finally:
        db_clean()

    print(f"\n===== e2e_run27c: {len(passed)} passed, {len(failed)} failed =====")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
