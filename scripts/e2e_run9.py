#!/usr/bin/env python3
# Run 9 E2E 冒烟：定时任务（新建 / 立即运行 / 最近运行 / 编辑 / 删除）
# 前置：后端 :8000 + 前端 :5173 已运行（含最新代码）
# 用法：/Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run9.py
import json
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://localhost:5173"
API = "http://127.0.0.1:8000"
SHOTS = "/Users/litz/codespace/DataSail/docs/screenshots"

results = []
def check(name, cond, extra=""):
    results.append((name, bool(cond)))
    print(("  ok: " if cond else "  FAIL: ") + name + (f"  {extra}" if extra else ""))

def api(path, method="GET", body=None, token=None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")

def seed_published_flow():
    """清理旧 e2e 残留 → 新建数据源 + 流程 → 发布。返回 (token, flow_id, version, flow_name)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    flow_name = "e2e-run9 每日销量"
    # 清理同名残留流程与数据源
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"] == flow_name:
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "e2e-run9 库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)
    # 清理残留定时任务（级联删除会带走，但防止旧版残留）
    _, scheds = api("/api/schedules", token=token)
    for s in scheds.get("items", []):
        if "e2e-run9" in s["name"]:
            api(f"/api/schedules/{s['id']}", "DELETE", token=token)
    # 建演示数据源 + 流程
    import tempfile, sqlite3, os
    db_path = os.path.join(tempfile.gettempdir(), "datasail_e2e_run9.db")
    conn = sqlite3.connect(db_path)
    conn.executescript("CREATE TABLE IF NOT EXISTS sales (d TEXT, amount REAL); DELETE FROM sales; INSERT INTO sales VALUES ('2026-08-07', 100), ('2026-08-07', 150), ('2026-08-08', 250);")
    conn.commit(); conn.close()
    _, ds_row = api("/api/datasources", "POST", {"name": "e2e-run9 库", "db_type": "sqlite", "options": {"path": db_path}}, token)
    ds_id = ds_row["id"]
    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查销量", "config": {
                "datasource_id": ds_id,
                "sql": "SELECT d, amount FROM sales WHERE d = '{{day}}'",
                "params": {"day": "input.day"}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token)
    api(f"/api/flows/{f['id']}/publish", "POST", token=token)
    return token, f["id"], "v1", flow_name

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    js_errors = []
    page.on("pageerror", lambda e: js_errors.append(str(e)))

    # 0. 预置已发布流程（API）
    token, flow_id, version, flow_name = seed_published_flow()
    check("预置已发布流程", bool(flow_id), f"flow={flow_id} {version}")

    # 1. 登录
    page.goto(BASE + "/#/login")
    page.wait_for_selector("input[type=password]", timeout=10000)
    page.fill("input:not([type=password])", "admin")
    page.fill("input[type=password]", "admin123")
    page.click("button:has-text('登录')")
    page.wait_for_timeout(1200)
    check("登录成功", "/flows" in page.url or "流程" in page.content())

    # 2. 进入定时任务页
    page.goto(BASE + "/#/schedules")
    page.wait_for_timeout(800)
    check("定时任务页打开", page.query_selector("h1:has-text('定时任务')") is not None)

    # 3. 新建定时任务
    page.click("button:has-text('新建定时任务')")
    page.wait_for_timeout(500)
    page.fill("input[placeholder*='每日订单汇总同步']", flow_name)
    # 选择流程（自定义下拉：点开 → 点选项）
    page.click("button:has-text('选择流程')")
    page.wait_for_timeout(400)
    page.click(f"text={flow_name}")
    # 等版本列表异步加载完成（触发按钮从「先选流程」变为「选择版本…」）
    page.wait_for_selector("button:has-text('选择版本')", timeout=8000)
    page.click("button:has-text('选择版本')")
    page.wait_for_timeout(400)
    page.click(f"button:has-text('{version}')")
    page.wait_for_timeout(400)
    # 参数：day 用占位符
    ta = page.query_selector("textarea")
    ta.fill('{"day": "{{yesterday}}"}')
    page.wait_for_timeout(300)
    page.click("button:has-text('创建')")
    page.wait_for_timeout(1200)
    check("任务创建成功", page.query_selector(f"text={flow_name}") is not None)

    # 4. 立即运行
    page.click("button:has-text('立即运行')")
    page.wait_for_timeout(1800)
    body_text = page.inner_text("body")
    check("立即运行成功（toast）", "运行成功" in body_text)

    # 5. 最近运行弹窗
    page.click("button:has-text('最近运行')")
    page.wait_for_timeout(800)
    log_text = page.inner_text("body")
    check("最近运行有成功记录", "成功" in log_text and "2 行" in log_text, "行数=2（8月7日两条）" if "2 行" in log_text else "")
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)

    # 6. 编辑：切 cron 预设
    page.click("button:has-text('编辑')")
    page.wait_for_timeout(500)
    page.click("button:has-text('每 5 分钟')")
    page.wait_for_timeout(300)
    page.click("button:has-text('保存修改')")
    page.wait_for_timeout(1000)
    check("cron 改为每 5 分钟", "*/5 * * * *" in page.inner_text("body"))

    # 7. 暂停（点「启用」徽标=禁用）→ 恢复（点「暂停」徽标=启用）
    page.click("button:has-text('启用')")
    page.wait_for_timeout(600)
    check("已暂停", "暂停" in page.inner_text("body"))
    page.click("button:has-text('暂停')")
    page.wait_for_timeout(600)
    check("已恢复启用", "启用" in page.inner_text("body"))

    # 8. 删除
    page.click("button:has-text('删除')")
    page.wait_for_timeout(500)
    page.click(".ds-modal-in button:has-text('删除')")
    page.wait_for_timeout(900)
    # 注意：toast 里会短暂包含任务名，用空态文案判断删除成功
    check("任务已删除", "还没有定时任务" in page.inner_text("body"))

    # 9. 清理预置流程与数据源（保持开发库干净）
    api(f"/api/flows/{flow_id}", "DELETE", token=token)
    _, ds = api("/api/datasources", token=token)
    for d in ds:
        if d["name"] == "e2e-run9 库":
            api(f"/api/datasources/{d['id']}", "DELETE", token=token)

    # 10. JS 错误
    check("0 JS 错误", len(js_errors) == 0, str(js_errors) if js_errors else "")

    # 截图归档
    try:
        page.screenshot(path=f"{SHOTS}/run9-schedules.png")
        print(f"  截图: {SHOTS}/run9-schedules.png")
    except Exception as e:
        print(f"  截图失败: {e}")
    browser.close()

failed = [n for n, ok in results if not ok]
print(f"\n结果: {len(results) - len(failed)}/{len(results)} 通过")
if failed:
    print("失败项:", failed)
    raise SystemExit(1)
