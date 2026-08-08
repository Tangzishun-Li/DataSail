#!/usr/bin/env python3
"""Run 16 E2E 冒烟：UI-B3 删除数据源前列出引用它的流程（后端 refs 接口 + 确认弹窗）

覆盖：数据源卡片点「删除」→ 弹窗列出引用该数据源的流程名（含 #id）→
无关流程不出现 → 无引用数据源保持现状文案 → 取消不删除 → 确认后仍可删除 →
全程 0 JS 错误。自建专用流程/数据源，结束清理。

用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run16.py [base_url] [api_url]
"""
import json
import sqlite3
import sys
import tempfile
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5186"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8016"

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
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return {"_http_error": e.code, "detail": json.loads(raw).get("detail", raw.decode()[:300])}
        except Exception:
            return {"_http_error": e.code, "detail": raw.decode()[:300]}


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # ---- 清理历史残留（上次跑挂留下的 E2E16 数据） ----
    for f in api("/api/flows", token=token) or []:
        if f["name"].startswith("E2E16"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    for ds in api("/api/datasources", token=token) or []:
        if ds["name"].startswith("E2E16"):
            api(f"/api/datasources/{ds['id']}", "DELETE", token=token)
    print("[setup] 已清理历史 E2E16 数据")

    # ---- 准备数据：DS1 被流程A引用；DS2 无引用 ----
    ext_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
    sqlite3.connect(ext_db).close()
    ds1 = api("/api/datasources", "POST",
              {"name": "E2E16-被引用库", "db_type": "sqlite", "options": {"path": ext_db}}, token=token)
    ds2 = api("/api/datasources", "POST",
              {"name": "E2E16-无引用库", "db_type": "sqlite", "options": {"path": ext_db}}, token=token)
    ds1_id, ds2_id = ds1["id"], ds2["id"]

    def mk_flow(name: str, ds_id: int | None) -> int:
        if ds_id is None:  # 无数据源引用的流程（常量节点）
            node = {"id": "n1", "type": "constant", "label": "常量",
                    "config": {"fields": ["x"], "rows": [{"x": 1}]}}
        else:
            node = {"id": "n1", "type": "sql_source", "label": "查询",
                    "config": {"datasource_id": ds_id, "sql": "SELECT 1 AS x", "params": {}}}
        dsl = {"nodes": [node], "edges": []}
        r = api("/api/flows", "POST", {"name": name, "dsl": dsl}, token=token)
        assert "_http_error" not in r, r
        return r["id"]

    f_ref = mk_flow("E2E16-引用流程", ds1_id)
    f_other = mk_flow("E2E16-无关流程", None)  # 常量节点，不引用任何数据源
    print(f"[setup] 数据源 #{ds1_id}(被引用) #{ds2_id}(无引用)，流程 #{f_ref} #{f_other}")

    # API 侧先验证 refs 接口本身
    refs1 = api(f"/api/datasources/{ds1_id}/refs", token=token)
    refs2 = api(f"/api/datasources/{ds2_id}/refs", token=token)
    assert refs1["total"] == 1 and refs1["flows"][0]["name"] == "E2E16-引用流程", refs1
    assert refs2["total"] == 0, refs2

    def ds_exists(ds_id: int) -> bool:
        return any(d["id"] == ds_id for d in (api("/api/datasources", token=token) or []))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: js_errors.append(str(e)))

        # ---- 登录 ----
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=15000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=15000)
        check("登录并进入流程列表", True)

        # ---- 数据源页：点被引用库的「删除」 ----
        page.goto(BASE + "/#/datasources")
        page.wait_for_selector(f".card:has-text('E2E16-被引用库')", timeout=10000)
        page.locator(".card:has-text('E2E16-被引用库') button:has-text('删除')").click()

        modal = page.locator(".ds-modal-in")
        modal.wait_for(state="visible", timeout=5000)
        check("删除确认弹窗弹出", True)

        # 等 refs 接口返回 → 流程列表渲染
        modal.locator("ul li").first.wait_for(state="visible", timeout=5000)
        modal_text = modal.inner_text()
        check("弹窗列出引用流程名（含 #id）", "E2E16-引用流程" in modal_text, modal_text.replace("\n", " | ")[:120])
        check("弹窗标注引用数量", "1 个流程" in modal_text)
        check("无关流程不出现", "E2E16-无关流程" not in modal_text)

        # ---- 取消：不删除 ----
        modal.locator("button:has-text('取消')").click()
        page.wait_for_selector(".ds-modal-in", state="detached", timeout=5000)
        check("取消后弹窗关闭", page.locator(".card:has-text('E2E16-被引用库')").count() == 1)
        check("取消后数据源仍在（API 侧）", ds_exists(ds1_id))

        # ---- 确认：仍可删除 ----
        page.locator(".card:has-text('E2E16-被引用库') button:has-text('删除')").click()
        modal.locator("ul li").first.wait_for(state="visible", timeout=5000)
        modal.locator("button:has-text('删除')").click()  # 弹窗内确认按钮
        page.wait_for_selector(".card:has-text('E2E16-被引用库')", state="detached", timeout=8000)
        check("确认后数据源被删除（卡片消失）", True)
        check("确认后数据源被删除（API 侧）", not ds_exists(ds1_id))

        # ---- 无引用数据源：保持现状文案 ----
        page.locator(".card:has-text('E2E16-无引用库') button:has-text('删除')").click()
        modal.wait_for(state="visible", timeout=5000)
        page.wait_for_timeout(800)  # 等 refs 返回（应为空列表）
        modal_text = modal.inner_text()
        check("无引用时保持现状文案", "引用它的流程查询节点将无法运行" in modal_text)
        check("无引用时不渲染流程列表", modal.locator("ul li").count() == 0)
        modal.locator("button:has-text('取消')").click()
        page.wait_for_selector(".ds-modal-in", state="detached", timeout=5000)

        # ---- 0 JS 错误 ----
        real_errors = [e for e in js_errors if "favicon" not in e.lower()]
        check("全程无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))

        browser.close()

    # ---- 清理：删掉本次测试流程与剩余数据源 ----
    for fid in (f_ref, f_other):
        api(f"/api/flows/{fid}", "DELETE", token=token)
    api(f"/api/datasources/{ds2_id}", "DELETE", token=token)
    print("[cleanup] 已清理测试流程与数据源")

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
