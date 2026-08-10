#!/usr/bin/env python3
"""K3 定时任务运维治理 E2E 冒烟：复制调度 + 多选批量启停/删除

覆盖（对照验收清单）：
1) 行操作「复制」→ 副本出现（名称带「（副本）」）且默认停用；
2) 副本参数/cron 与源一致，next_run_at 为空（停用态）；
3) 行首多选 + 批量工具栏：批量启用/暂停切换后状态一致；
4) 批量删除（确认弹窗）后列表清空；
5) 空态/计数与现有风格一致；
6) 全程 0 JS 错误；结束清理测试数据。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runK3_schedule_batch.py [base_url] [api_url]
前置: 后端 :8012 + vite :5197 已运行（VITE_PROXY_TARGET=http://127.0.0.1:8012）
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5197"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "k3-schedule-batch")
PREFIX = "k3-schedule"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None, _tries: int = 4):
    """请求后端；高负载环境下超时重试（指数退避），避免整机 pytest 风暴时误报。"""
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    last: Exception | None = None
    for i in range(_tries):
        try:
            with urllib.request.urlopen(req, data=data, timeout=45) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(2 * (i + 1))
    raise last  # type: ignore[misc]


def seed_flow_and_schedule(token: str) -> int:
    """建测试流程 + 发布 + 建 2 条定时任务，返回第一条的 id。"""
    f = api("/api/flows", "POST", {
        "name": f"{PREFIX} 流程", "dsl": {
            "nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                      {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}}],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }}, token=token)
    flow_id = f["id"]
    api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    sids = []
    for name in [f"{PREFIX} 甲", f"{PREFIX} 乙"]:
        s = api("/api/schedules", "POST", {
            "name": name, "flow_id": flow_id, "version": "v1",
            "cron": "0 9 * * *", "params": {"city": "Beijing"}, "enabled": True,
        }, token=token)
        sids.append(s["id"])
    return sids[0]


def cleanup(token: str):
    for s in api("/api/schedules", token=token):
        if s["name"].startswith(PREFIX):
            api(f"/api/schedules/{s['id']}", "DELETE", token=token)
    for f in api("/api/flows?archived=true", token=token):
        if f["name"].startswith(PREFIX):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    cleanup(token)
    os.makedirs(SHOTS, exist_ok=True)
    seed_flow_and_schedule(token)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login", timeout=120000, wait_until="domcontentloaded")
            page.wait_for_selector("input[type=password]", timeout=60000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=60000)
            page.goto(BASE + "/#/schedules", timeout=120000, wait_until="domcontentloaded")
            page.wait_for_url("**/#/schedules", timeout=60000)
            page.wait_for_selector("text=新建定时任务", timeout=30000)
            # 列表加载完成（skeleton 出现后消失；高负载下 fetch 可能慢，直接等行数）
            page.wait_for_function(
                "() => document.querySelectorAll('table.tbl tbody tr').length >= 2",
                timeout=60000,
            )

            rows = page.locator("table.tbl tbody tr")
            check("种子 2 条任务可见", rows.count() == 2, f"count={rows.count()}")

            # ---------- 1) 行操作「复制」：副本出现且停用 ----------
            src_row = page.locator("table.tbl tbody tr", has_text=f"{PREFIX} 甲").first
            src_row.locator("button:has-text('复制')").click()
            page.wait_for_function(
                "() => document.querySelectorAll('table.tbl tbody tr').length === 3",
                timeout=30000,
            )
            rows = page.locator("table.tbl tbody tr")
            names = [r.inner_text().splitlines()[0].strip() for r in rows.all()]
            check("复制后列表 3 条", rows.count() == 3, f"count={rows.count()}")
            check("副本名带（副本）", any(n.startswith(f"{PREFIX} 甲（副本）") for n in names), ",".join(names))

            # 副本行：状态为「暂停」徽章（默认停用）
            copy_row = page.locator("table.tbl tbody tr", has_text=f"{PREFIX} 甲（副本）").first
            check("副本默认停用（暂停徽章）", "暂停" in copy_row.inner_text() and "启用" not in copy_row.inner_text())

            # 服务端核对：副本 enabled=False 且 next_run_at=None，cron 继承
            scheds = {s["name"]: s for s in api("/api/schedules", token=token)}
            copy = scheds[f"{PREFIX} 甲（副本）"]
            check("服务端副本停用", copy["enabled"] is False and copy["next_run_at"] is None)
            check("副本 cron 继承", copy["cron"] == "0 9 * * *" and copy["params"] == {"city": "Beijing"})

            # ---------- 2) 多选 + 批量启停 ----------
            # 勾选源甲 + 副本两行（表头全选 = 3 行；先全选再取消乙）
            page.locator("thead button[role=checkbox]").click()  # 全选 3 行
            page.wait_for_timeout(200)
            check("全选后批量工具栏出现", page.locator("text=已选 3 项").count() == 1)
            check("工具栏按钮齐全", page.locator("button:has-text('批量启用')").count() == 1
                  and page.locator("button:has-text('批量暂停')").count() == 1
                  and page.locator("button:has-text('批量删除')").count() == 1)

            # 取消勾选乙 → 已选 2 项
            row_b = page.locator("table.tbl tbody tr", has_text=f"{PREFIX} 乙").first
            row_b.locator("td button[role=checkbox]").click()
            page.wait_for_timeout(200)
            check("单选取消后计数 2", page.locator("text=已选 2 项").count() == 1)

            def wait_enabled(names: list[str], want: bool, timeout: float = 30.0):
                """轮询服务端直到指定任务全部达到期望启停态。"""
                deadline = time.time() + timeout
                while time.time() < deadline:
                    rows_now = {s["name"]: s for s in api("/api/schedules", token=token)}
                    if all(rows_now.get(n, {}).get("enabled") is want for n in names):
                        return rows_now
                    time.sleep(0.5)
                return {s["name"]: s for s in api("/api/schedules", token=token)}

            # 批量暂停（源甲 + 副本 → 2 条暂停；乙未选中，必须保持启用 —— 只等被选中的 2 条，
            # 否则 wait_enabled 会因乙永不变化而空转 30s，把 3s 的 Toast 窗口耗尽）
            page.click("button:has-text('批量暂停')")
            after = wait_enabled([f"{PREFIX} 甲", f"{PREFIX} 甲（副本）"], False)
            check("批量暂停后源甲停用", after[f"{PREFIX} 甲"]["enabled"] is False)
            check("批量暂停后副本停用", after[f"{PREFIX} 甲（副本）"]["enabled"] is False)
            check("批量暂停后乙不受影响", after[f"{PREFIX} 乙"]["enabled"] is True)
            page.wait_for_function("() => document.body.innerText.includes('已批量暂停')", timeout=15000)
            check("批量暂停 Toast 出现", True)
            check("操作后工具栏收起", page.locator("text=已选").count() == 0)

            # 再全选 3 行 → 批量启用
            page.locator("thead button[role=checkbox]").click()
            page.wait_for_timeout(200)
            page.click("button:has-text('批量启用')")
            after = wait_enabled([f"{PREFIX} 甲", f"{PREFIX} 甲（副本）", f"{PREFIX} 乙"], True)
            check("批量启用后全部启用", all(after[n]["enabled"] for n in after), f"enabled={[after[n]['enabled'] for n in after]}")
            check("启用后 next_run_at 恢复", all(after[n]["next_run_at"] for n in after))

            # ---------- 3) 批量删除（确认弹窗） ----------
            page.locator("thead button[role=checkbox]").click()  # 全选 3 行
            page.wait_for_timeout(200)
            page.click("button:has-text('批量删除')")
            page.wait_for_selector("text=批量删除定时任务", timeout=30000)
            page.click("button:has-text('删除 3 个')")
            page.wait_for_function("() => document.body.innerText.includes('已批量删除')", timeout=30000)
            scheds = api("/api/schedules", token=token)
            check("批量删除后列表为空", scheds == [], f"left={[s['name'] for s in scheds]}")
            check("空态文案出现", page.locator("text=还没有定时任务").count() == 1)

            page.screenshot(path=os.path.join(SHOTS, "k3-empty.png"))
            check("全程 0 JS error", len(js_errors) == 0 and len(page_errors) == 0,
                  f"console={js_errors[:2]} pageerror={page_errors[:2]}")
    finally:
        cleanup(token)

    print(f"\nK3 冒烟: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("FAILED:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
