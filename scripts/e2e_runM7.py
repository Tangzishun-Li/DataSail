#!/usr/bin/env python3
"""M7 E2E 冒烟：AFFiNE 空态引导规范落地（模板徽章行 + 表达式框 placeholder + 列表页空态 action）

覆盖（验收断言）：
1) 空画布引导出现徽章行（模板库 / 导入 .flow.json / 查看示例），且：
   - 点「模板库」→ 打开场景模板选择弹窗（可关）；
   - 点「导入 .flow.json」→ 触发文件选择器；
   - 点「查看示例」→ 跳文档页 #sec-benchmark 并滚动到「思维链基准」小节；
2) 条件分支节点表达式框 placeholder = 「输入 @ 引用字段」；
3) 各列表页空态有可点 action：/flows（新建流程）、/flows 归档 tab（返回全部流程/去创建流程）、
   /apikeys（去发布流程）、/schedules（新建定时任务）、/monitor（零运行「去试运行」+ 筛选空态「清除筛选」）、
   /datasources（新增数据源）；用户页空态因默认管理员常驻而不可达（仅代码层）。
4) 全程 0 JS error；结束清理（删除临时流程）。

用法:
  python3 scripts/e2e_runM7.py [base_url] [api_url]
前置: 本分支后端（空元数据库）+ 前端 dev server（--host 127.0.0.1）已启动。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"

PREFIX = "M7冒烟"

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


def seed() -> str:
    """登录 + 清理旧残留，返回 token。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    for archived in (False, True):
        _, flows = api(f"/api/flows?archived={str(archived).lower()}", token=token)
        for f in flows:
            if f["name"].startswith(PREFIX):
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
    return token


def create_flow(token: str, dsl: dict, name: str = "") -> int:
    stamp = str(int(time.time()))
    _, f = api("/api/flows", "POST", {"name": name or f"{PREFIX}-{stamp}", "description": "", "dsl": dsl}, token)
    return f["id"]


def main():
    token = seed()
    created: list[int] = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                args=["--disable-dev-shm-usage", "--js-flags=--max-old-space-size=768"]
            )
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            # ---------- 登录 ----------
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)

            # ========== 0) 列表页空态 action（空库：先于任何建流程，保证「还没有流程」可见） ==========
            def empty_action(url: str, title: str, btn: str, at_least: bool = False) -> bool:
                page.goto(BASE + url)
                page.wait_for_selector(f"text={title}", timeout=10000)
                page.wait_for_timeout(400)
                n = page.get_by_role("button", name=btn, exact=True).count()
                return n >= 1 if at_least else n == 1

            # 流程页空态：页头「新建流程」按钮 + 空态卡片按钮并存 → ≥1 即可点
            check("流程页空态有「新建流程」", empty_action("/#/flows", "还没有流程", "新建流程", at_least=True))
            check("API Key 页空态有「去发布流程」", empty_action("/#/apikeys", "还没有 API Key", "去发布流程"))
            check("定时任务页空态有「新建定时任务」", empty_action("/#/schedules", "还没有定时任务", "新建定时任务"))
            # 监控页零运行：D4 页面级空态（含「去试运行」）；筛选空态「清除筛选」在步骤 4 覆盖
            check("监控页空态有「去试运行」", empty_action("/#/monitor", "还没有运行记录", "去试运行"))
            check("数据源页空态有「新增数据源」", empty_action("/#/datasources", "还没有数据源", "新增数据源", at_least=True))
            # 注：用户页「暂无用户」空态在默认管理员存在时不可达（删管理员会使会话失效），
            # 该页空态 action（去创建用户 → 聚焦表单）仅做代码层保留，不在冒烟中覆盖。

            # ========== 1) 空画布徽章行 ==========
            empty_id = create_flow(token, {"nodes": [], "edges": []}, f"{PREFIX}-空画布")
            created.append(empty_id)
            page.goto(BASE + f"/#/flows/{empty_id}")
            page.wait_for_selector("text=从左侧节点库拖入", timeout=12000)
            # 逐项断言
            for label in ("模板库", "导入 .flow.json", "查看示例"):
                check(f"空画布徽章行含「{label}」", page.get_by_role("button", name=label, exact=True).count() == 1)

            # 点「模板库」→ 模板选择弹窗
            page.get_by_role("button", name="模板库", exact=True).click()
            picker = page.get_by_text("选择场景模板", exact=True)
            picker.wait_for(state="visible", timeout=6000)
            check("点「模板库」打开场景模板弹窗", picker.is_visible())
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)

            # 点「导入 .flow.json」→ 文件选择器
            with page.expect_file_chooser(timeout=6000) as fc:
                page.get_by_role("button", name="导入 .flow.json", exact=True).click()
            check("点「导入 .flow.json」触发文件选择器", fc.value is not None)
            page.keyboard.press("Escape")

            # 点「查看示例」→ 文档页深链 #sec-benchmark 并滚动到小节（smooth 滚动需轮询等待落定）
            page.get_by_role("button", name="查看示例", exact=True).click()
            page.wait_for_url("**/#/docs#sec-benchmark", timeout=10000)
            page.wait_for_selector("text=思维链基准", timeout=10000)
            top = -999
            for _ in range(15):
                top = page.evaluate("document.getElementById('sec-benchmark')?.getBoundingClientRect().top ?? -999")
                if -50 <= top <= 450:
                    break
                page.wait_for_timeout(400)
            check("「查看示例」深链滚动到思维链基准小节", -50 <= top <= 450, f"top={top}")

            # ========== 2) 表达式框 placeholder（条件分支节点） ==========
            branch_id = create_flow(
                token,
                {
                    "nodes": [
                        {"id": "n1", "type": "constant", "label": "常量", "config": {"rows": [{"id": 1, "v": 2}]}},
                        {"id": "n2", "type": "branch", "label": "条件分支", "config": {}},
                    ],
                    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
                },
                f"{PREFIX}-分支",
            )
            created.append(branch_id)
            page.goto(BASE + f"/#/flows/{branch_id}")
            page.wait_for_selector(".react-flow__node", timeout=12000)
            page.locator(".react-flow__node").filter(has_text="条件分支").first.click()
            ph = page.get_by_placeholder("输入 @ 引用字段")
            ph.wait_for(state="visible", timeout=6000)
            check("条件分支表达式框 placeholder=「输入 @ 引用字段」", ph.is_visible())

            # ========== 3) 归档 tab 空态（有流程但归档列表为空：建一个 → 归档 → 删除） ==========
            tmp = create_flow(token, {"nodes": [], "edges": []}, f"{PREFIX}-归档占位")
            created.append(tmp)
            api(f"/api/flows/{tmp}", "PATCH", {"archived": True}, token=token)
            api(f"/api/flows/{tmp}", "DELETE", token=token)
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("text=归档", timeout=10000)
            page.get_by_role("button", name="归档", exact=True).click()
            page.wait_for_selector("text=没有归档的流程", timeout=10000)
            ok_ret = page.get_by_role("button", name="返回全部流程", exact=True).count() == 1
            ok_go = page.get_by_role("button", name="去创建流程", exact=True).count() == 1
            check("归档 tab 空态有「返回全部流程」+「去创建流程」", ok_ret and ok_go, f"ret={ok_ret} go={ok_go}")

            # ========== 4) 监控页筛选空态 →「清除筛选」（有运行但过滤后为空） ==========
            run_id = create_flow(
                token,
                {
                    "nodes": [
                        {"id": "n1", "type": "constant", "label": "常量", "config": {"rows": [{"id": 1, "v": 1}]}},
                        {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                    ],
                    "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
                },
                f"{PREFIX}-有运行",
            )
            created.append(run_id)
            st, _ = api(f"/api/flows/{run_id}/debug-run", "POST", {"params": {}}, token=token)
            check("试运行预置成功", st == 200, f"st={st}")
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("text=没有符合条件的运行记录", state="detached", timeout=10000)
            page.wait_for_selector(".ds-select, [data-testid=ds-select]", timeout=10000)
            # 流程筛选下拉：选「空画布」流程（无运行）→ 列表空 + 出现「清除筛选」
            selectors = page.locator("[data-testid=ds-select]")
            selectors.nth(2).click()  # 第 3 个下拉为流程筛选（第 1/2 个是状态/来源）
            page.get_by_role("button", name="M7冒烟-空画布", exact=True).first.click()
            page.wait_for_selector("text=没有符合条件的运行记录", timeout=10000)
            page.wait_for_timeout(400)
            ok_clear = page.get_by_role("button", name="清除筛选", exact=True).count() == 1
            check("监控筛选空态有「清除筛选」", ok_clear)
            if ok_clear:
                page.get_by_role("button", name="清除筛选", exact=True).click()
                page.wait_for_selector("text=没有符合条件的运行记录", state="detached", timeout=10000)
                check("点「清除筛选」恢复运行列表", True)

            # ---------- 收尾：JS 错误 ----------
            time.sleep(0.5)
            check("全程无 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
            check("全程无 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
            browser.close()
    finally:
        for fid in created:
            api(f"/api/flows/{fid}", "DELETE", token=token)

    print(f"\nM7 冒烟完成：{len(passed)} 通过, {len(failed)} 失败")
    for name in failed:
        print("  失败项:", name)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
