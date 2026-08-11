#!/usr/bin/env python3
"""Run23-A E2E 冒烟：调度列表搜索（名称/流程名）+ 状态筛选（启用/暂停/全部）

前置：后端（隔离库 DATASAIL_DATABASE_URL）+ 前端已启动，用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run23_a_schedule_search.py [base_url] [api_url]

覆盖（验收标准逐条）：
1) 造数：流程 A/B 发布 → 调度 S1/S2（启用，流程 A）+ S3（暂停，流程 B）；
2) 搜索命中：任务名关键词只留 S1；流程名关键词（副流程）只留 S3（flow_name 匹配）；
   清空按钮复原 3 行；
3) 无结果提示：乱关键词 → 空态「没有匹配的定时任务」+ 清除按钮一键复原；
4) 状态筛选：暂停 → 只留 S3；启用 → S1/S2；全部 → 3 行（Segmented 切换）；
5) 搜索+筛选叠加：keyword=S1 + 启用 → 只留 S1；换暂停 → 空态（含「筛选：暂停」文案）；
   清搜索后筛选仍生效（暂停 → 只留 S3）；
6) API 复核：keyword 命中任务名/流程名、enabled=false 过滤（服务端参数真实生效）；
7) 批量工具栏共存：搜索状态下选中行 → 工具条「已选 1 项 / 立即执行 1 个」仍可用，
   批量暂停 → toast + 行内状态变「暂停」，列表刷新后搜索仍可用；
8) 全程 0 JS 错误；结束清理（软删 + 彻底删除流程，级联删调度）。
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5302"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8052"

PREFIX = "搜索冒烟"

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
    """最小成功 DSL：constant(1 行) → output（不需要外部数据源）。"""
    return {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def main():
    stamp = str(int(time.time()))[-6:]
    fa_name = f"{PREFIX}-主流程-{stamp}"
    fb_name = f"{PREFIX}-副流程-{stamp}"
    fa_id = fb_id = None
    s1 = s2 = s3 = None
    token = ""

    try:
        _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login["access_token"]
        check("admin 登录", bool(token))

        # 清理历史残留（上次中断的运行）：普通列表 + 回收站都要清，软删后彻底删除
        _, flows = api("/api/flows", token=token)
        _, trash = api("/api/flows?trash=1", token=token)
        for f in list(flows) + list(trash):
            if PREFIX in f["name"]:
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
                api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)

        # ============ 1. 造数：流程 A/B 发布 + 3 个调度（S1/S2 启用、S3 暂停） ============
        _, fa = api("/api/flows", "POST", {"name": fa_name, "description": "", "dsl": _dsl()}, token)
        fa_id = fa["id"]
        st, pub = api(f"/api/flows/{fa_id}/publish", "POST", token=token)
        assert st == 200, pub
        va = pub["version"]
        check("创建流程 A（主流程）并发布", bool(va), f"flow={fa_id} v={va}")

        _, fb = api("/api/flows", "POST", {"name": fb_name, "description": "", "dsl": _dsl()}, token)
        fb_id = fb["id"]
        st, pubb = api(f"/api/flows/{fb_id}/publish", "POST", token=token)
        assert st == 200, pubb
        vb = pubb["version"]
        check("创建流程 B（副流程）并发布", True, f"flow={fb_id} v={vb}")

        def _mk_sched(name: str, flow_id: int, version: str, enabled: bool) -> int:
            st, s = api(
                "/api/schedules", "POST",
                {"name": name, "flow_id": flow_id, "version": version, "cron": "0 9 * * *",
                 "params": {}, "enabled": enabled, "max_retries": 0, "retry_delay_minutes": 5},
                token,
            )
            assert st == 201, s
            return s["id"]

        s1 = _mk_sched(f"{PREFIX}-S1-{stamp}", fa_id, va, True)
        s2 = _mk_sched(f"{PREFIX}-S2-{stamp}", fa_id, va, True)
        s3 = _mk_sched(f"{PREFIX}-S3-{stamp}", fb_id, vb, False)
        check("创建调度 S1/S2（启用）/S3（暂停）", bool(s1 and s2 and s3), f"{s1}/{s2}/{s3}")

        kw_name = f"{PREFIX}-S1-{stamp}"      # 任务名关键词（只命中 S1）
        kw_flow = "副流程"                     # 流程名关键词（命中 S3，flow_name 匹配）
        kw_none = f"zzz{stamp}不存在"          # 无结果关键词

        def row(id_: int):
            return f'tr:has([data-testid="schedule-check-{id_}"])'

        # ============ 2. Playwright：搜索 / 筛选 / 叠加 / 批量共存 ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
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
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/schedules")
            page.wait_for_url("**/#/schedules", timeout=10000)
            page.wait_for_selector(f'[data-testid="schedule-check-{s1}"]', timeout=15000)
            page.wait_for_selector(f'[data-testid="schedule-check-{s3}"]', timeout=5000)
            check("调度页渲染 S1/S2/S3 行 checkbox", True)

            search = page.locator('[data-testid="schedule-search"]')
            check("搜索输入框存在", search.count() == 1)
            check("状态筛选 Segmented 存在（全部/启用/暂停）",
                  page.locator('[data-testid="schedule-status-all"]').count() == 1
                  and page.locator('[data-testid="schedule-status-enabled"]').count() == 1
                  and page.locator('[data-testid="schedule-status-disabled"]').count() == 1)

            # ---- 2a. 搜索命中（任务名 / 流程名）+ 清空复原 ----
            search.fill(kw_name)
            page.wait_for_selector(row(s2), state="detached", timeout=10000)
            page.wait_for_selector(row(s3), state="detached", timeout=5000)
            check("搜索命中任务名：S1 留、S2/S3 消失",
                  page.locator(row(s1)).count() == 1
                  and "S1" in page.locator(row(s1)).inner_text())

            search.fill(kw_flow)
            page.wait_for_selector(row(s1), state="detached", timeout=10000)
            check("搜索命中流程名（副流程 → S3）",
                  page.locator(row(s3)).count() == 1 and page.locator(row(s1)).count() == 0)

            # 清空按钮复原
            page.click('[aria-label="清空搜索"]')
            page.wait_for_selector(row(s2), timeout=10000)
            check("清空搜索按钮复原 3 行",
                  page.locator(row(s1)).count() == 1 and page.locator(row(s2)).count() == 1
                  and page.locator(row(s3)).count() == 1)

            # ---- 2b. 无结果空态 + 一键清除 ----
            search.fill(kw_none)
            page.wait_for_selector('[data-testid="schedule-empty-filtered"]', timeout=10000)
            empty = page.locator('[data-testid="schedule-empty-filtered"]').inner_text()
            check("无结果空态「没有匹配的定时任务」", "没有匹配的定时任务" in empty, empty[:60])
            check("空态含清除按钮", page.locator('[data-testid="btn-clear-filter"]').count() == 1)
            page.click('[data-testid="btn-clear-filter"]')
            page.wait_for_selector(row(s1), timeout=10000)
            check("空态「清除搜索和筛选」复原 3 行",
                  page.locator(row(s1)).count() == 1 and page.locator(row(s2)).count() == 1
                  and page.locator(row(s3)).count() == 1)

            # ---- 2c. 状态筛选切换 ----
            page.click('[data-testid="schedule-status-disabled"]')
            page.wait_for_selector(row(s1), state="detached", timeout=10000)
            page.wait_for_selector(row(s2), state="detached", timeout=5000)
            check("筛选「暂停」：只留 S3",
                  page.locator(row(s3)).count() == 1 and page.locator(row(s1)).count() == 0)

            page.click('[data-testid="schedule-status-enabled"]')
            page.wait_for_selector(row(s3), state="detached", timeout=10000)
            check("筛选「启用」：S1/S2 在、S3 消失",
                  page.locator(row(s1)).count() == 1 and page.locator(row(s2)).count() == 1
                  and page.locator(row(s3)).count() == 0)

            page.click('[data-testid="schedule-status-all"]')
            page.wait_for_selector(row(s3), timeout=10000)
            check("筛选「全部」：3 行恢复",
                  page.locator(row(s1)).count() == 1 and page.locator(row(s2)).count() == 1
                  and page.locator(row(s3)).count() == 1)

            # ---- 2d. 搜索 + 筛选叠加生效 ----
            search.fill(kw_name)
            page.wait_for_selector(row(s2), state="detached", timeout=10000)
            page.click('[data-testid="schedule-status-enabled"]')
            page.wait_for_timeout(800)
            check("叠加：keyword=S1 + 启用 → 只留 S1",
                  page.locator(row(s1)).count() == 1 and page.locator(row(s2)).count() == 0
                  and page.locator(row(s3)).count() == 0)

            page.click('[data-testid="schedule-status-disabled"]')
            page.wait_for_selector('[data-testid="schedule-empty-filtered"]', timeout=10000)
            empty2 = page.locator('[data-testid="schedule-empty-filtered"]').inner_text()
            check("叠加变体：keyword=S1 + 暂停 → 空态（含「筛选：暂停」）",
                  "没有匹配的定时任务" in empty2 and "筛选：暂停" in empty2, empty2[:60])

            # 清搜索后筛选仍生效（暂停 → 只剩 S3）
            page.click('[aria-label="清空搜索"]')
            page.wait_for_selector(row(s3), timeout=10000)
            check("清搜索后筛选仍生效：暂停 → 只留 S3",
                  page.locator(row(s3)).count() == 1 and page.locator(row(s1)).count() == 0)
            page.click('[data-testid="schedule-status-all"]')
            page.wait_for_selector(row(s1), timeout=10000)
            check("重置全部：3 行恢复",
                  page.locator(row(s1)).count() == 1 and page.locator(row(s2)).count() == 1
                  and page.locator(row(s3)).count() == 1)

            # ---- 2e. 批量工具栏与搜索/筛选共存（Run22-A 回归） ----
            page.locator(f'[data-testid="schedule-check-{s1}"]').click()
            page.wait_for_selector('[data-testid="batch-toolbar"]', timeout=5000)
            tb = page.locator('[data-testid="batch-toolbar"]').inner_text().replace("\n", " ")
            btn = page.locator('[data-testid="btn-batch-run-now"]').inner_text()
            check("搜索/筛选下批量工具条仍可用（已选 1 项 / 立即执行 1 个）",
                  "已选 1 项" in tb and btn == "立即执行 1 个", f"{tb} | {btn}")

            page.locator('[data-testid="batch-toolbar"] button:has-text("批量暂停")').click()
            page.wait_for_selector('[role="status"]:has-text("已批量暂停 1 个")', timeout=20000)
            check("批量暂停 toast「已批量暂停 1 个」", True)
            page.wait_for_function(
                f"() => document.querySelector('{row(s1)}')?.innerText.includes('暂停')",
                timeout=10000,
            )
            check("批量暂停后 S1 行内状态显示「暂停」", "暂停" in page.locator(row(s1)).inner_text())
            check("批量后工具条消失（选中清空）", page.locator('[data-testid="batch-toolbar"]').count() == 0)

            # 列表刷新后搜索仍可用（S1 行在）
            search.fill(kw_name)
            page.wait_for_selector(row(s2), state="detached", timeout=10000)
            check("批量后搜索仍可用：S1 行在、S2 不在",
                  page.locator(row(s1)).count() == 1 and page.locator(row(s2)).count() == 0)
            page.click('[aria-label="清空搜索"]')
            page.wait_for_selector(row(s2), timeout=10000)

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()

        # ============ 3. 后端复核：keyword / enabled 参数真实生效 ============
        # 上一节批量暂停把 S1 也切成了停用——先恢复，让 enabled 过滤断言不受 UI 操作残留影响
        st, _re = api(f"/api/schedules/{s1}", "PATCH", {"enabled": True}, token)
        assert st == 200, _re
        _, hit = api(f"/api/schedules?keyword={urllib.parse.quote(kw_name)}", token=token)
        check("API：keyword 命中任务名 → 恰 1 条",
              len(hit) == 1 and hit[0]["id"] == s1, f"ids={[s['id'] for s in hit]}")
        _, hit_flow = api(f"/api/schedules?keyword={urllib.parse.quote('主流程')}", token=token)
        check("API：keyword 命中流程名 → S1/S2 两条",
              {s["id"] for s in hit_flow} == {s1, s2}, f"ids={[s['id'] for s in hit_flow]}")
        _, dis = api("/api/schedules?enabled=false", token=token)
        check("API：enabled=false 过滤 → 只剩 S3",
              {s["id"] for s in dis} == {s3}, f"ids={[s['id'] for s in dis]}")
        _, stack = api(f"/api/schedules?keyword={urllib.parse.quote(kw_name)}&enabled=false", token=token)
        check("API：keyword+enabled 叠加 → 空（S1 已启用不匹配暂停）", stack == [], str(stack))
    finally:
        # 清理：软删 + 彻底删除（级联删调度）
        for fid in (fa_id, fb_id):
            if fid:
                api(f"/api/flows/{fid}", "DELETE", token=token)
                api(f"/api/flows/{fid}/permanent", "DELETE", token=token)

    print(f"\nRun23-A 调度搜索/筛选冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
