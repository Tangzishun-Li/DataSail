#!/usr/bin/env python3
"""D1 E2E 冒烟：OpenAPI 文档自动生成 + 在线调试台 逐项验证

覆盖（后端）：openapi.json 结构（参数 schema/示例/响应字段/安全方案）、API Key 与登录态双鉴权、
登录态真实调用开放端口、无参数流程可调、调用历史记录。
覆盖（前端）：API Key 页「调试」入口 → 抽屉参数表单（默认值预填）→ 真实调用 → 状态/耗时/行数 →
复制 curl → 历史列表渲染。
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run14.py [base_url] [api_url]
"""
import sys
import json
import os
import re
import tempfile
import time
import sqlite3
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


def api_status(path: str, method: str = "GET", body: dict | None = None, token: str | None = None) -> int:
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 测试数据源（SQLite，真实表数据）
    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_e2e14_{int(time.time())}.db")
    conn = sqlite3.connect(tmp_db)
    conn.executescript(
        "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);"
        "INSERT INTO customers VALUES (1,'Alice',1200.0,'Beijing');"
        "INSERT INTO customers VALUES (2,'Bob',300.0,'Shanghai');"
        "INSERT INTO customers VALUES (3,'Carol',880.0,'Beijing');"
    )
    conn.commit()
    conn.close()
    ds_id = api("/api/datasources", "POST",
                {"name": "E2E14 演示库", "db_type": "sqlite", "options": {"path": tmp_db}}, token=token)["id"]

    # 专用测试流程：start（参数声明）→ SQL → 输出
    test_dsl = {
        "nodes": [
            {"id": "n0", "type": "start", "label": "开始", "config": {"params": [
                {"name": "city", "type": "string", "required": True, "description": "城市"},
                {"name": "min_amount", "type": "integer", "required": False, "default": 100, "description": "最小金额"},
            ]}},
            {"id": "n1", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": ds_id,
                        "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}' AND amount >= {{min_amount}}",
                        "params": {"city": "input.city", "min_amount": "input.min_amount"}}},
            {"id": "n2", "type": "output", "label": "输出",
             "config": {"fields": [{"field": "name", "as": "customerName"}, {"field": "amount", "as": "total"}]}},
        ],
        "edges": [{"id": "e1", "source": "n0", "target": "n1"}, {"id": "e2", "source": "n1", "target": "n2"}],
    }
    created = api("/api/flows", "POST", {"name": "E2E14 客户查询", "dsl": test_dsl}, token=token)
    FLOW_ID = created["id"]
    api(f"/api/flows/{FLOW_ID}/publish", "POST", token=token)
    raw_key = api("/api/apikeys", "POST",
                  {"name": "e2e14key", "flow_id": FLOW_ID, "rate_limit_per_minute": 60}, token=token)["key"]

    # 无参数流程（常量 → 输出）
    no_param_dsl = {
        "nodes": [
            {"id": "c1", "type": "constant", "label": "常量", "config": {
                "fields": ["name", "value"],
                "rows": [{"name": "alpha", "value": 1}, {"name": "beta", "value": 2}]}},
            {"id": "o1", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "c1", "target": "o1"}],
    }
    np_created = api("/api/flows", "POST", {"name": "E2E14 无参流程", "dsl": no_param_dsl}, token=token)
    NP_ID = np_created["id"]
    api(f"/api/flows/{NP_ID}/publish", "POST", token=token)

    created_ids = [FLOW_ID, NP_ID]
    try:
        # ============ 1. openapi.json 结构（API Key） ============
        doc = api(f"/api/open/{FLOW_ID}/v1/openapi.json", token=raw_key)
        path = f"/api/open/{FLOW_ID}/v1"
        check("openapi 3.0 文档可获取", doc.get("openapi", "").startswith("3.0"), doc.get("openapi", ""))
        check("info 标题/版本来自流程", doc["info"]["title"].startswith("E2E14 客户查询") and doc["info"]["version"] == "v1")
        ops = doc["paths"][path]
        check("同时含 POST+GET 两个 operation", "post" in ops and "get" in ops)
        body = ops["post"]["requestBody"]["content"]["application/json"]["schema"]
        check("请求参数来自 start 节点", set(body["properties"]) == {"city", "min_amount"})
        check("必填参数标记正确", body["required"] == ["city"])
        check("默认值作为 example（导入即带示例）",
              body["properties"]["min_amount"].get("example") == 100 and body["properties"]["min_amount"].get("default") == 100)
        check("参数 description 保留", body["properties"]["city"].get("description") == "城市")
        get_params = {p["name"]: p for p in ops["get"]["parameters"]}
        check("GET 含 query 参数与分页保留参数",
              "city" in get_params and "page" in get_params and "page_size" in get_params and "format" in get_params)
        resp = ops["post"]["responses"]["200"]["content"]["application/json"]["schema"]["properties"]
        rec_props = resp["result"]["properties"]["records"]["items"]["properties"]
        check("响应 schema 来自 output 节点字段（as 别名）", set(rec_props) == {"customerName", "total"})
        schemes = doc["components"]["securitySchemes"]
        check("安全方案 Bearer + X-API-Key",
              schemes["ApiKeyBearer"]["scheme"] == "bearer" and schemes["ApiKeyHeader"]["name"] == "X-API-Key")
        check("security 声明为二选一", doc["security"] == [{"ApiKeyBearer": []}, {"ApiKeyHeader": []}])

        # ============ 2. 鉴权三态 ============
        check("登录态（JWT）可取文档", api_status(f"/api/open/{FLOW_ID}/v1/openapi.json", token=token) == 200)
        check("无凭证 401", api_status(f"/api/open/{FLOW_ID}/v1/openapi.json") == 401)
        check("错误 Key 401", api_status(f"/api/open/{FLOW_ID}/v1/openapi.json", token="ds_live_bad_key") == 401)

        # ============ 3. 登录态真实调用开放端口 ============
        r = api(f"/api/open/{FLOW_ID}/v1", "POST", {"city": "Beijing", "min_amount": 500}, token=token)
        check("登录态 POST 真实调用成功", r["result"]["count"] == 2, str(r["result"]["count"]))
        check("响应字段走 output 别名", r["result"]["records"][0]["customerName"] == "Alice")
        check("meta 含耗时", isinstance(r["meta"].get("duration_ms"), int))
        r2 = api(f"/api/open/{FLOW_ID}/v1?city=Beijing&min_amount=1200", "GET", token=token)
        check("登录态 GET 调用成功", r2["result"]["count"] == 1, str(r2["result"]["count"]))
        check("API Key 调用仍正常", api(f"/api/open/{FLOW_ID}/v1", "POST",
                                        {"city": "Beijing", "min_amount": 100}, token=raw_key)["result"]["count"] == 2)
        runs = api(f"/api/runs?flow_id={FLOW_ID}&source=open&limit=10", token=token)
        check("调用历史记录（source=open）", runs["total"] >= 3, f"total={runs['total']}")
        check("登录态调用记录 api_key_id 为空",
              any(it["api_key_id"] is None and it["status"] == "ok" for it in runs["items"]))

        # ============ 4. 无参数流程 ============
        # 注：raw_key 绑定在 FLOW_ID 上，无参流程用登录态调（作用域 Key 越权 403 已有单测覆盖）
        np_doc = api(f"/api/open/{NP_ID}/v1/openapi.json", token=token)
        np_ops = np_doc["paths"][f"/api/open/{NP_ID}/v1"]
        check("无参流程文档无 requestBody", "requestBody" not in np_ops["post"])
        check("无参流程 GET 只剩分页保留参数",
              {p["name"] for p in np_ops["get"]["parameters"]} == {"page", "page_size", "format"})
        np_r = api(f"/api/open/{NP_ID}/v1", "POST", {}, token=token)
        check("无参流程直接调用成功", np_r["result"]["count"] == 2, str(np_r["result"]["count"]))
        np_g = api(f"/api/open/{NP_ID}/v1", "GET", token=token)
        check("无参流程 GET 调用成功", np_g["result"]["records"][0]["name"] == "alpha")

        # ============ 5. 前端调试台 ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900},
                                      permissions=["clipboard-read", "clipboard-write"])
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

            # API Key 页：顶部「打开调试台」
            page.goto(BASE + "/#/apikeys")
            page.wait_for_selector("text=API Key", timeout=10000)
            check("API Key 页有「打开调试台」按钮", page.locator("button:has-text('打开调试台')").count() > 0)
            check("Key 行有「调试」按钮", page.locator("button:has-text('调试')").count() >= 1)

            page.click("button:has-text('打开调试台')")
            page.wait_for_selector("text=在线调试台", timeout=10000)
            # 抽屉面板作用域（避免点到页面上的其他 Select，如建 Key 表单）
            drawer = page.locator(".ds-modal-in")
            page.wait_for_timeout(600)
            check("抽屉标题渲染", page.locator("text=在线调试台").count() > 0)
            check("调用历史区渲染", page.locator("text=调用历史").count() > 0)

            # 选择 E2E14 客户查询流程（列表按 id 倒序，默认可能是无参流程）
            flow_sel = drawer.locator("[data-testid=ds-select]").first
            cur = flow_sel.inner_text()
            if "客户查询" not in cur:
                flow_sel.click()
                page.wait_for_timeout(300)
                page.locator("button:has-text('E2E14 客户查询')").first.click()
                page.wait_for_timeout(800)
            check("流程已选 E2E14 客户查询", "客户查询" in drawer.locator("[data-testid=ds-select]").first.inner_text())

            # 参数表单出现（schema 驱动，默认值预填）
            check("参数表单由 schema 驱动（city）", drawer.locator("text=city").count() > 0)
            check("默认值预填（min_amount=100）", drawer.locator("input[value='100']").count() > 0)

            # 填参数 → 调用
            city_input = drawer.locator("input[placeholder='城市']")
            if city_input.count() > 0:
                city_input.fill("Beijing")
            else:  # placeholder 兜底（description 为空时用参数名）
                drawer.locator("input[placeholder='city']").fill("Beijing")
            drawer.locator("input[value='100']").fill("500")
            drawer.get_by_role("button", name="▶ 调用").click()
            page.wait_for_selector("text=HTTP 200", timeout=15000)
            check("调试台真实调用成功（HTTP 200）", page.locator("text=HTTP 200").count() > 0)
            check("显示耗时", page.locator("text=耗时").count() > 0)
            check("显示行数", page.locator("text=行数").count() > 0)
            check("响应 JSON 渲染", page.locator("text=customerName").count() > 0)

            # 复制 curl
            drawer.get_by_role("button", name="复制 curl").click()
            page.wait_for_timeout(300)
            clipped = page.evaluate("navigator.clipboard.readText()")
            check("复制 curl 成功且含鉴权头", "curl" in clipped and "Authorization" in clipped and str(FLOW_ID) in clipped,
                  clipped[:100])

            # 查看 OpenAPI 文档
            drawer.get_by_role("button", name="查看 OpenAPI 文档").click()
            page.wait_for_timeout(400)
            check("抽屉内可查看 openapi.json", page.locator("text=openapi.json").count() > 0)

            # 错误调用（空参数 → 400 执行错误）
            drawer.locator("input[placeholder='城市']").fill("")
            drawer.get_by_role("button", name="▶ 调用").click()
            page.wait_for_selector("text=HTTP 400", timeout=15000)
            check("缺必填参数显示 HTTP 400 + 错误信息", page.locator("text=HTTP 400").count() > 0)

            real_errors = [
                e
                for e in console_errors
                if "favicon" not in e.lower()
                and not re.search(r"Failed to load resource.*status of (4\d\d|429)", e)
            ]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()
    finally:
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass
        try:
            api(f"/api/datasources/{ds_id}", "DELETE", token=token)
        except Exception:
            pass

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
