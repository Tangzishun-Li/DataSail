#!/usr/bin/env python3
"""N5 E2E 冒烟：调度版本同步（发布 v1 → 建调度 → 改流程发布 v2 → 列表「可更新」→ 一键更新 → 绑 v2）

覆盖：
1) API 预置：流程（常量节点）+ 发布 v1 + 建调度绑 v1 → 列表 flow_latest_version=v1，无「可更新」徽标；
2) 改流程 DSL + 发布 v2（调度不动）→ 页面刷新后出现「可更新 v1 → v2」徽标 + 「更新」按钮；
3) 点「更新」→ toast 成功 + 列表刷新 → 调度绑 v2，徽标消失（接口核对 version=v2）；
4) FlowEditorPage 发布 v3 → toast 提示「仍有 1 个定时任务使用旧版本，可到定时任务页更新」；
5) 全程 0 JS error；结束清理（删临时流程 + 调度随级联删除）。

用法:
  python3 scripts/e2e_runN5_schedule_version.py [base_url] [api_url] [meta_db]
前置: 本分支后端 + 前端 dev server（--host 127.0.0.1）已启动。
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5190"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8016"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_n5_sched_version.db"

passed: list[str] = []
failed: list[str] = []
js_errors: list[str] = []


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


def seed():
    """登录 + 清理旧残留 + 建流程发布 v1 + 建调度。返回 (token, flow_id, flow_name, schedule_id)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    flow_name = f"N5调度版本冒烟-{stamp}"
    # 清理旧残留
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("N5调度版本冒烟"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    dsl = {
        "nodes": [
            {
                "id": "n1", "type": "constant", "label": "常量",
                "config": {"rows": [{"id": 1, "name": "张三", "city": "杭州"}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    flow_id = f["id"]
    st, pub = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    assert st == 200, pub
    assert pub["version"] == "v1"
    st, s = api(
        "/api/schedules",
        "POST",
        {"name": "N5版本冒烟调度", "flow_id": flow_id, "version": "v1", "cron": "0 9 * * *",
         "params": {}, "enabled": True},
        token,
    )
    assert st == 201, s
    return token, flow_id, flow_name, s["id"]


def main():
    if not os.path.exists(META_DB):
        print(f"  FAIL 元数据库不存在: {META_DB}")
        raise SystemExit(1)
    token, flow_id, flow_name, schedule_id = seed()
    check("预置：流程发布 v1 + 调度绑 v1", True, f"flow_id={flow_id} schedule_id={schedule_id}")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(120000)
        page.on("pageerror", lambda e: js_errors.append(str(e)))

        # 登录
        page.goto(BASE + "/#/login", wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle", timeout=60000)
        page.locator('input:not([type="password"])').first.fill("admin")
        page.locator('input[type="password"]').fill("admin123")
        page.locator('button[type="submit"]').click()
        page.wait_for_url("**/#/dashboard", timeout=60000)

        # 1) 定时任务页：无「可更新」徽标（版本一致）
        page.goto(BASE + "/#/schedules", wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle", timeout=60000)
        page.wait_for_selector(f"text={flow_name}", timeout=60000)
        page.wait_for_timeout(1500)
        body_text = page.text_content("body") or ""
        check("列表显示流程名 + 绑定版本", "N5版本冒烟调度" in body_text and "v1" in body_text)
        check("版本一致时无「可更新」徽标", "可更新" not in body_text)

        # 2) API 改 DSL + 发布 v2（调度不动）
        st, dsl = api(f"/api/flows/{flow_id}/dsl", token=token)
        assert st == 200, st
        dsl["nodes"][0]["config"]["rows"].append({"id": 2, "name": "李四", "city": "上海"})
        st, _ = api(f"/api/flows/{flow_id}", "PUT", {"name": flow_name, "description": "", "dsl": dsl}, token)
        assert st == 200, st
        st, pub2 = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        assert st == 200 and pub2["version"] == "v2", pub2

        # 列表接口核对：调度仍绑 v1 + flow_latest_version=v2
        st, scheds = api("/api/schedules", token=token)
        row = next(x for x in scheds if x["id"] == schedule_id)
        check("接口：调度绑 v1 + flow_latest_version=v2", row["version"] == "v1" and row["flow_latest_version"] == "v2",
              f"{row['version']} / {row['flow_latest_version']}")

        # 3) 页面刷新 → 「可更新 v1 → v2」徽标 + 「更新」按钮
        page.reload()
        page.wait_for_load_state("networkidle", timeout=60000)
        page.wait_for_selector("text=可更新 v1 → v2", timeout=60000)
        check("页面出现「可更新 v1 → v2」徽标", True)
        upd_btn = page.locator("button", has_text="更新").first
        check("「更新」按钮可见", upd_btn.is_visible())

        # 点「更新」→ toast + 列表刷新 → 徽标消失
        upd_btn.click()
        page.wait_for_selector('[role="status"]:has-text("已更新到 v2")', timeout=60000)
        check("更新成功 toast", True)
        page.wait_for_selector("text=可更新 v1 → v2", state="detached", timeout=60000)
        check("更新后徽标消失", True)

        # 接口核对：调度已绑 v2
        st, scheds = api("/api/schedules", token=token)
        row = next(x for x in scheds if x["id"] == schedule_id)
        check("接口：调度已绑 v2", row["version"] == "v2", row["version"])

        # 4) FlowEditorPage 发布 v3 → toast 提示「仍有 1 个定时任务使用旧版本」
        page.goto(BASE + f"/#/flows/{flow_id}", wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle", timeout=60000)
        page.wait_for_timeout(1500)
        # 发布（Ctrl/⌘+Shift+S 快捷键；若体检弹窗拦截则关闭）
        page.keyboard.press("Meta+Shift+S" if sys.platform == "darwin" else "Control+Shift+S")
        try:
            page.wait_for_selector('[role="status"]:has-text("仍有 1 个定时任务使用旧版本")', timeout=20000)
            check("发布 v3 后 toast 提示「仍有 1 个定时任务使用旧版本」", True)
        except Exception:
            # 可能被体检结果面板拦截：截图取证后按 ESC 关闭重试一次
            page.screenshot(path="/tmp/n5_publish_blocked.png")
            page.keyboard.press("Escape")
            page.keyboard.press("Meta+Shift+S" if sys.platform == "darwin" else "Control+Shift+S")
            page.wait_for_selector('[role="status"]:has-text("仍有 1 个定时任务使用旧版本")', timeout=20000)
            check("发布 v3 后 toast 提示（重试成功）", True)

        browser.close()

    # 清理：删流程（调度级联删除）
    api(f"/api/flows/{flow_id}", "DELETE", token=token)
    st, scheds = api("/api/schedules", token=token)
    check("清理：流程删除后调度级联消失", all(x["id"] != schedule_id for x in scheds))
    check("0 JS error", len(js_errors) == 0, "; ".join(js_errors[:3]))

    print(f"\nN5 冒烟: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("FAILED:", "; ".join(failed))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
