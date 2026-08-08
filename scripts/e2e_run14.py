#!/usr/bin/env python3
"""Run 14 E2E 冒烟：D2 两次运行结果对比（diff）逐项验证

覆盖：两次试运行（常量节点，一次改数据）→ 调用记录弹窗「与上次对比」→
差异视图（+N/-N/改 N 汇总、新增绿/删除红/修改黄 行高亮、按主键配对提示）→
失败运行显示「无快照」不可对比 → 空结果边界（API）。
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run14.py [base_url] [api_url]
"""
import sys
import json
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5177"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"

from playwright.sync_api import sync_playwright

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


def api_raw(path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    """返回 (status, bytes) —— 预期非 200 时用。"""
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def constant_dsl(rows: list[dict]) -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量数据", "config": {"rows": rows}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    created = api("/api/flows", "POST",
                  {"name": "E2E D2 对比流程", "description": "", "dsl": constant_dsl(
                      [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])}, token=token)
    FLOW_ID = created["id"]
    created_ids = [FLOW_ID]
    try:
        # ============ 1. 两次运行：一次改数据（改 id=2、删 id=1、增 id=3） ============
        api(f"/api/flows/{FLOW_ID}", "PUT",
            {"name": "E2E D2 对比流程", "description": "",
             "dsl": constant_dsl([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])}, token=token)
        r1 = api(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)
        check("第一次试运行输出 2 行", r1["output"]["count"] == 2)

        api(f"/api/flows/{FLOW_ID}", "PUT",
            {"name": "E2E D2 对比流程", "description": "",
             "dsl": constant_dsl([{"id": 2, "name": "b2"}, {"id": 3, "name": "c"}])}, token=token)
        r2 = api(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)
        check("第二次试运行输出 2 行", r2["output"]["count"] == 2)

        runs = api("/api/runs?flow_id=%d" % FLOW_ID, token=token)["items"]
        check("两次运行均带结果快照", len(runs) == 2 and all(r["has_snapshot"] for r in runs))

        # ============ 2. API diff：+1 / -1 / 改 1 ============
        new_id, old_id = runs[0]["id"], runs[1]["id"]
        diff = api(f"/api/runs/{new_id}/diff?against={old_id}", token=token)
        s = diff["summary"]
        check("API diff 计数正确（+1/-1/改1）",
              s["added"] == 1 and s["removed"] == 1 and s["modified"] == 1, str(s))
        check("API diff 按主键 id 配对", s["key"] == "id")
        check("API diff 返回差异行", len(diff["rows"]) == 3 and {r["state"] for r in diff["rows"]} == {"added", "removed", "modified"})

        # 空结果边界：清空数据再跑一次 → diff 全为删除
        api(f"/api/flows/{FLOW_ID}", "PUT",
            {"name": "E2E D2 对比流程", "description": "", "dsl": constant_dsl([])}, token=token)
        r3 = api(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)
        check("空结果试运行输出 0 行", r3["output"]["count"] == 0)
        runs = api("/api/runs?flow_id=%d" % FLOW_ID, token=token)["items"]
        diff2 = api(f"/api/runs/{runs[0]['id']}/diff?against={runs[1]['id']}", token=token)
        check("空结果边界：全部为删除", diff2["summary"]["removed"] == 2 and diff2["summary"]["added"] == 0, str(diff2["summary"]))

        # 制造一次失败运行（坏 SQL）→ 无快照
        bad_dsl = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查库",
                 "config": {"datasource_id": 99999, "sql": "SELECT * FROM nope", "params": {}}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        api(f"/api/flows/{FLOW_ID}", "PUT",
            {"name": "E2E D2 对比流程", "description": "", "dsl": bad_dsl}, token=token)
        st, _ = api_raw(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)
        check("坏 SQL 试运行失败（400）", st == 400)
        runs = api("/api/runs?flow_id=%d" % FLOW_ID, token=token)["items"]
        check("失败运行无结果快照", runs[0]["has_snapshot"] is False and runs[0]["status"] == "error")
        st2, raw2 = api_raw(f"/api/runs/{runs[0]['id']}/diff?against={runs[1]['id']}", token=token)
        check("无快照对比降级为汇总（200）", st2 == 200 and json.loads(raw2)["summary"]["full"] is False)

        # ============ 3. 前端：调用记录 → 与上次对比 → 差异视图 ============
        # 恢复数据：让最近两次运行都有快照（空结果 → 2 行）
        api(f"/api/flows/{FLOW_ID}", "PUT",
            {"name": "E2E D2 对比流程", "description": "",
             "dsl": constant_dsl([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])}, token=token)
        api(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)
        api(f"/api/flows/{FLOW_ID}", "PUT",
            {"name": "E2E D2 对比流程", "description": "",
             "dsl": constant_dsl([{"id": 2, "name": "b2"}, {"id": 3, "name": "c"}])}, token=token)
        api(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)

            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)

            # 打开调用记录
            page.click("text=调用记录")
            page.wait_for_selector("text=最近 50 次", timeout=10000)
            check("调用记录弹窗打开", page.locator("text=最近 50 次").count() > 0)

            # 最新一条运行（2 行数据）有「与上次对比」按钮
            rows = page.locator("tbody tr")
            check("调用记录表格有行", rows.count() >= 2)
            btn = rows.first.locator("button:has-text('与上次对比')")
            check("最新运行行有「与上次对比」按钮", btn.count() == 1)

            # 点击 → 差异视图（等数据加载完成：按主键配对提示仅在拿到结果后渲染）
            btn.click()
            page.wait_for_selector("text=结果对比", timeout=10000)
            page.wait_for_selector("text=按主键 id 配对", timeout=10000)
            check("差异弹窗打开", page.locator("text=结果对比").count() > 0)
            check("汇总 +1", page.locator("text=+1").count() > 0)
            check("汇总 -1", page.locator("text=-1").count() > 0)
            check("汇总 改 1", page.locator("text=改 1").count() > 0)
            check("按主键配对提示", page.locator("text=按主键 id 配对").count() > 0)
            check("新增/删除/修改徽标齐全",
                  page.locator("text=新增").count() > 0 and page.locator("text=删除").count() > 0
                  and page.locator("text=修改").count() > 0)
            # 修改行：旧值 → 新值 同格显示（b → b2；DOM 文本为 b→b2 无空格）
            check("修改行显示旧值→新值", page.locator("text=b→b2").count() >= 1)

            # 默认「仅显示变化行」：差异表内 3 行变化全显示（限定在差异弹窗内统计）
            diff_modal = page.locator("div.fixed.inset-0", has_text="结果对比")
            diff_rows = diff_modal.locator("tbody tr")
            check("差异表默认只显示变化行（3 行）", diff_rows.count() == 3)

            # 关闭弹窗
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            check("差异弹窗可关闭", page.locator("text=结果对比").count() == 0)

            # 失败运行显示「无快照」（最近 5 条里含坏 SQL 那次失败运行）
            page.reload()
            page.wait_for_selector(".react-flow", timeout=15000)
            page.click("text=调用记录")
            page.wait_for_selector("text=最近 50 次", timeout=10000)
            page.wait_for_timeout(500)
            check("失败运行行显示「无快照」", page.locator("text=无快照").count() >= 1)

            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()
    finally:
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
