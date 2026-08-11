#!/usr/bin/env python3
"""Run27-B E2E 冒烟：运行历史批量删除（MonitorPage 勾选批量删除 + 条件清理筛选结果 + 后端 batch API）

前置：后端（隔离库 DATASAIL_DATABASE_URL）+ 前端已启动，用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run27_b_batch_delete.py [base_url] [api_url] [meta_db]

覆盖（验收标准逐条）：
1) 造数：管理员的「成功流程」3 条 ok +「失败流程」2 条 error；普通用户 bob 1 条 error；
2) UI 批量删除：勾选成功行（含选中态下点行切换勾选防误导航，不弹详情）→
   批量工具条「已选 2 条 / 删除 2 条」→ 确认弹窗列出影响面（成功 2 + 明细列表）→
   先取消（API 复核未删）→ 再确认 → toast「已删除 2 条运行记录」→ 工具条消失、列表刷新；
3) API 权限拦截：bob 批量删除 [自己的, 管理员的, 幽灵 id] → deleted=1，
   skipped=2（forbidden / not_found），管理员记录完好；
4) UI 条件清理：状态筛选「失败」→「清理筛选结果」按钮出现 → 确认弹窗 → 确认 →
   toast「已清理 2 条「失败」运行记录」→ 失败运行全删、成功运行保留（API 复核）；
5) 审计：批量删除 action=delete/resource=run 且 detail.batch=true 至少 3 行
   （2 行 ids 模式 + 1 行 filter 汇总 resource_id=null）；
6) 全程 0 JS 错误；结束清理（删流程级联删运行 + 删临时用户）。
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8051"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5301"
META_DB = sys.argv[3] if len(sys.argv) > 3 else ""

PREFIX = "Run27B批量删除冒烟"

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


def _ok_dsl() -> dict:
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


def _fail_dsl() -> dict:
    nodes = [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
        {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
        {"id": "n3", "type": "script", "label": "脚本", "config": {"expressions": [{"as": "boom", "expr": "1/0"}]}},
        {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}},
    ]
    return {
        "nodes": nodes,
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
            {"id": "e3", "source": "n3", "target": "n4"},
        ],
    }


def _runs_of(token: str, flow_id: int) -> list[dict]:
    _, r = api(f"/api/runs?flow_id={flow_id}&limit=500", token=token)
    return r.get("items", [])


def main():
    stamp = str(int(time.time()))[-6:]
    ok_flow_name = f"{PREFIX}-成功-{stamp}"
    fail_flow_name = f"{PREFIX}-失败-{stamp}"
    bob_name = f"b27_{stamp}"
    ok_flow_id = fail_flow_id = bob_flow_id = None
    token = ""
    bob_token = ""
    ok_ids: list[int] = []
    fail_ids: list[int] = []
    bob_run_id = None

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

        # ============ 1. 造数 ============
        _, created = api("/api/flows", "POST", {"name": ok_flow_name, "description": "", "dsl": _ok_dsl()}, token)
        ok_flow_id = created["id"]
        for _ in range(3):
            st, r = api(f"/api/flows/{ok_flow_id}/debug-run", "POST", {"params": {}}, token)
            assert st == 200 and not r.get("error"), r
        ok_ids = [r["id"] for r in _runs_of(token, ok_flow_id)]
        check("成功流程 3 条 ok 运行", len(ok_ids) == 3, f"{ok_ids}")

        _, created = api("/api/flows", "POST", {"name": fail_flow_name, "description": "", "dsl": _fail_dsl()}, token)
        fail_flow_id = created["id"]
        for _ in range(2):
            st, r = api(f"/api/flows/{fail_flow_id}/debug-run", "POST", {"params": {}}, token)
            assert st == 200 and r.get("error"), r
        fail_ids = [r["id"] for r in _runs_of(token, fail_flow_id)]
        check("失败流程 2 条 error 运行", len(fail_ids) == 2, f"{fail_ids}")

        # 普通用户 bob：1 条失败运行（权限拦截用）
        st, u = api("/api/users", "POST", {"username": bob_name, "password": "pass123456", "is_admin": False}, token)
        if st == 201:
            check("创建普通用户 bob", True)
        else:
            check(f"创建普通用户 bob（已存在，沿用）{st}", True)
        _, bob_login = api("/api/auth/login", "POST", {"username": bob_name, "password": "pass123456"})
        bob_token = bob_login["access_token"]
        assert bob_token
        _, created = api("/api/flows", "POST", {"name": f"{PREFIX}-bob-{stamp}", "description": "", "dsl": _fail_dsl()}, bob_token)
        bob_flow_id = created["id"]
        st, r = api(f"/api/flows/{bob_flow_id}/debug-run", "POST", {"params": {}}, bob_token)
        assert st == 200 and r.get("error"), r
        bob_run_id = _runs_of(bob_token, bob_flow_id)[0]["id"]
        check("bob 1 条 error 运行", bool(bob_run_id), f"run={bob_run_id}")

        # ============ 2. Playwright：UI 批量删除 ============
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
            page.goto(BASE + "/#/monitor")
            page.wait_for_url("**/#/monitor", timeout=10000)
            page.wait_for_selector(f'[data-testid="run-check-{ok_ids[0]}"]', timeout=15000)
            check("监控页运行历史渲染（含成功/失败行）", True)

            # 2a. 进入选择模式：先勾选一条成功行，再点另一成功行所在行 → 切换勾选且不弹详情
            page.locator(f'[data-testid="run-check-{ok_ids[0]}"]').click()
            page.wait_for_selector('[data-testid="batch-toolbar"]', timeout=5000)
            page.click(f'tr:has([data-testid="run-check-{ok_ids[1]}"])')
            page.wait_for_timeout(300)
            tb = page.locator('[data-testid="batch-toolbar"]').inner_text().replace("\n", " ")
            check("选中态点行切换勾选（已选 2 条，无详情弹窗）",
                  "已选 2 条" in tb and page.locator('[role="dialog"]').count() == 0, tb)

            # 2b. 批量删除按钮 → 确认弹窗列出影响面
            del_btn = page.locator('[data-testid="btn-batch-delete"]')
            check("批量工具条「删除 2 条」", del_btn.inner_text() == "删除 2 条", del_btn.inner_text())
            del_btn.click()
            dlg = page.locator('[role="dialog"]')
            dlg.wait_for(state="visible", timeout=5000)
            dlg_txt = dlg.inner_text().replace("\n", " ")
            check("确认弹窗标题与影响面（成功 2 + 明细）",
                  "批量删除运行记录" in dlg_txt and "成功 2" in dlg_txt and f"#{ok_ids[0]}" in dlg_txt and f"#{ok_ids[1]}" in dlg_txt,
                  dlg_txt[:200])

            # 2c. 先取消：无删除发生
            dlg.locator("button:has-text('取消')").click()
            page.wait_for_timeout(400)
            still = _runs_of(token, ok_flow_id)
            check("取消后未删除（API 复核 3 条仍在）", len(still) == 3, f"{len(still)}")

            # 2d. 重新打开并确认 → toast + 工具条消失 + 列表刷新
            del_btn.click()
            page.locator('[role="dialog"] button:has-text("删除 2 条")').click()
            page.wait_for_selector('[role="status"]:has-text("已删除 2 条运行记录")', timeout=10000)
            check("Toast「已删除 2 条运行记录」", True)
            page.wait_for_timeout(400)
            check("删除后工具条消失（选中清空）", page.locator('[data-testid="batch-toolbar"]').count() == 0)
            remain = _runs_of(token, ok_flow_id)
            check("API 复核：成功流程剩 1 条（其余 2 条已删）", len(remain) == 1, f"{[r['id'] for r in remain]}")
            check("API 复核：失败流程 2 条未受影响", len(_runs_of(token, fail_flow_id)) == 2)

            # 2e. 批量删除按钮在选中态才出现（防误触）：取消选择后消失
            page.locator(f'[data-testid="run-check-{fail_ids[0]}"]').click()
            page.wait_for_selector('[data-testid="batch-toolbar"]', timeout=5000)
            page.click("button:has-text('取消选择')")
            page.wait_for_timeout(300)
            check("取消选择后批量工具条消失", page.locator('[data-testid="batch-toolbar"]').count() == 0)

            # ============ 3. API 权限拦截：bob 删 [自己的, 管理员的, 幽灵 id] ============
            st, r = api(
                "/api/runs/batch-delete",
                "POST",
                {"ids": [bob_run_id, fail_ids[0], 999999]},
                bob_token,
            )
            skipped_reasons = {s["id"]: s["reason"] for s in r.get("skipped", [])}
            check("bob 批量删除：deleted=1", st == 200 and r.get("deleted") == 1, str(r))
            check("bob 批量删除：越权/不存在跳过",
                  skipped_reasons.get(fail_ids[0]) == "forbidden" and skipped_reasons.get(999999) == "not_found",
                  str(skipped_reasons))
            check("管理员运行未被误删", len(_runs_of(token, fail_flow_id)) == 2)
            check("bob 自己的运行已删", len(_runs_of(bob_token, bob_flow_id)) == 0)

            # ============ 4. UI 条件清理：状态=失败 → 清理筛选结果 ============
            # 监控页筛选 Select：0=状态 1=来源 2=流程（自定义控件，按钮形态）
            sels = page.locator('[data-testid="ds-select"]')
            sels.nth(0).click()
            page.get_by_role("button", name="失败", exact=True).first.click()
            page.wait_for_selector('[data-testid="btn-clear-filter"]', timeout=5000)
            check("状态筛选「失败」→「清理筛选结果」按钮出现", True)

            page.click('[data-testid="btn-clear-filter"]')
            dlg2 = page.locator('[role="dialog"]')
            dlg2.wait_for(state="visible", timeout=5000)
            check("条件清理确认弹窗文案", "清理筛选结果" in dlg2.inner_text().replace("\n", " "))
            dlg2.locator("button:has-text('确认清理')").click()
            page.wait_for_selector('[role="status"]:has-text("已清理 2 条「失败」运行记录")', timeout=10000)
            check("Toast「已清理 2 条「失败」运行记录」", True)

            # API 复核：失败全删、成功保留
            check("失败流程运行已清空", len(_runs_of(token, fail_flow_id)) == 0)
            check("成功流程运行保留 1 条", len(_runs_of(token, ok_flow_id)) == 1)

            # ============ 5. 审计复核 ============
            _, audit = api("/api/admin/audit-logs?action=delete&resource=run", token=token)
            batch_rows = [x for x in audit.get("items", []) if (x.get("detail") or {}).get("batch")]
            summary = [x for x in batch_rows if x.get("resource_id") is None]
            check("审计：批量删除 ≥3 行（2 ids + 1 filter 汇总）", len(batch_rows) >= 3, f"{len(batch_rows)}")
            check("审计：filter 汇总行 detail.status=error",
                  any((x.get("detail") or {}).get("status") == "error" and (x.get("detail") or {}).get("count") == 2 for x in summary))

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        # 清理：软删 + 彻底删除（级联删运行）
        for fid in (ok_flow_id, fail_flow_id, bob_flow_id):
            if fid:
                api(f"/api/flows/{fid}", "DELETE", token=token)
                api(f"/api/flows/{fid}/permanent", "DELETE", token=token)
        # 删除临时用户（失败忽略：可能已被前次清理）
        if bob_name:
            _, users = api("/api/users", token=token)
            for u in users if isinstance(users, list) else []:
                if u.get("username") == bob_name and u.get("id"):
                    api(f"/api/users/{u['id']}", "DELETE", token=token)
                    break

    print(f"\nRun27-B 批量删除冒烟：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
