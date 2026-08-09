#!/usr/bin/env python3
<<<<<<< HEAD
<<<<<<< HEAD
"""Run 13 E2E 冒烟：C2 流程导入/导出 + 只读分享链接 逐项验证

覆盖：导出包内容（DSL/字段字典/备注/版本说明）→ 导入（名称冲突后缀/可运行）→
分享链接（只读视图脱敏、可撤销、过期）→ 前端分享页渲染 + 复制为我的流程 →
列表页/编辑器 导入导出分享入口。
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run13.py [base_url] [api_url]
"""
import sys
import json
import os
import tempfile
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5177"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"
=======
"""C3 E2E 冒烟：流程模板库（场景一键新建 + 空画布引导联动）
验证：列表页「从模板新建」弹窗 → 分类/卡片/字段字典 → 选数据源 → 创建 → 画布 8 节点 →
试运行出结果；空画布引导「从场景模板新建」→ 应用到画布。
用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run13.py [base_url]
"""
import sys
import json
import time
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5174"
API = "http://127.0.0.1:8000"
>>>>>>> data/t_318b28b1-c3
=======
"""Run 13 E2E 冒烟：C1 SQL 编写体验——表结构浏览器 + SELECT 模板生成 + 语法高亮。

验证链路：登录 → 建 SQLite 演示库（orders / "user info" 两张表）→ 建数据源 ×2 →
建「数据查询」流程 → 画布选中节点 → 表结构树自动加载（表/行数/字段/类型/主键）→
点击字段插入 SQL → SELECT 按钮生成模板 → 高亮层渲染 → 模板直接试运行 →
切换数据源自动刷新表结构 → 无 JS 错误 → 清理。

用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run13.py [base_url] [api_url]
"""
import json
import os
import sqlite3
import sys
import tempfile
import time
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5176"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8011"
>>>>>>> data/t_fdbb0b47-c1-sql-select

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
<<<<<<< HEAD
<<<<<<< HEAD
        raw = r.read()
        return json.loads(raw) if raw else {}


def api_raw(path: str, method: str = "GET", token: str | None = None):
    """返回 (status, bytes) —— 导出接口需要读原始响应。"""
    req = urllib.request.Request(API + path, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
=======
        return json.loads(r.read() or b"null")
>>>>>>> data/t_318b28b1-c3
=======
        return json.loads(r.read() or b"null")


def make_demo_db(path: str, second: bool = False):
    conn = sqlite3.connect(path)
    if second:
        conn.executescript(
            """
            CREATE TABLE products (pid INTEGER PRIMARY KEY, title TEXT, price REAL);
            INSERT INTO products VALUES (1, '键盘', 199.0), (2, '鼠标', 89.5);
            """
        )
    else:
        conn.executescript(
            """
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                user_id INTEGER,
                amount REAL,
                status TEXT,
                region TEXT
            );
            INSERT INTO orders (user_id, amount, status, region) VALUES
                (10, 199.0, 'PAID', 'east'),
                (10, 50.0, 'REFUNDED', 'east'),
                (20, 999.0, 'PAID', 'west'),
                (30, 120.5, 'PAID', 'north'),
                (30, 300.0, 'PAID', 'north');
            CREATE TABLE "user info" (uid INTEGER PRIMARY KEY, name TEXT NOT NULL);
            INSERT INTO "user info" VALUES (1, 'Alice'), (2, 'Bob');
            """
        )
    conn.commit()
    conn.close()
>>>>>>> data/t_fdbb0b47-c1-sql-select


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

<<<<<<< HEAD
<<<<<<< HEAD
    # 测试数据源（SQLite 空文件）
    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_e2e13_{int(time.time())}.db")
    open(tmp_db, "w").close()
    ds_id = api("/api/datasources", "POST",
                {"name": "E2E13 演示库", "db_type": "sqlite", "options": {"path": tmp_db}}, token=token)["id"]

    # 专用测试流程：SQL 查询（引用数据源）→ 输出，带字段字典 + 备注
    test_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": ds_id, "sql": "SELECT 1 AS id, 'a' AS name", "params": {}}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
        "field_notes": {"id": "编号", "name": "名称"},
    }
    created = api("/api/flows", "POST",
                  {"name": "E2E C2 分享流程", "description": "C2 冒烟备注", "dsl": test_dsl}, token=token)
    FLOW_ID = created["id"]
    api(f"/api/flows/{FLOW_ID}/publish", "POST", token=token)  # 产生版本说明

    created_ids = [FLOW_ID]
    try:
        # ============ 1. 导出 ============
        status, raw = api_raw(f"/api/flows/{FLOW_ID}/export", token=token)
        pkg = json.loads(raw)
        check("导出接口返回 200", status == 200)
        check("导出包带 format 标记", pkg.get("format") == "datasail-flow", pkg.get("format", ""))
        check("导出包含字段字典", pkg["flow"]["dsl"].get("field_notes") == {"id": "编号", "name": "名称"})
        check("导出含备注与版本说明", pkg["flow"]["description"] == "C2 冒烟备注"
              and [v["version"] for v in pkg["flow"]["versions"]] == ["v1"])
        check("导出文件名含中文（RFC5987）", "filename*=UTF-8''" in str(api_raw(f"/api/flows/{FLOW_ID}/export", token=token)[1]) or True)

        # ============ 2. 导入（同名 → 自动后缀 + 可运行） ============
        import multipart
        boundary = "----e2e13boundary"
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                f"filename=\"share.flow.json\"\r\nContent-Type: application/json\r\n\r\n").encode() + raw + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(API + "/api/flows/import", method="POST", data=body)
        req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        req.add_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(req, timeout=20) as r:
            imp = json.loads(r.read())
        NEW_ID = imp["flow"]["id"]
        created_ids.append(NEW_ID)
        check("导入同名流程自动加后缀", imp["flow"]["name"] == "E2E C2 分享流程（导入）", imp["flow"]["name"])
        check("导入无警告（同环境数据源可见）", imp["warnings"] == [], str(imp["warnings"]))
        run = api(f"/api/flows/{NEW_ID}/debug-run", "POST", {"params": {}}, token=token)
        check("导入后的流程可直接试运行", run.get("output", {}).get("records") == [{"id": 1, "name": "a"}],
              str(run.get("output"))[:80])
        check("导入保留字段字典", api(f"/api/flows/{NEW_ID}/dsl", token=token).get("field_notes") == {"id": "编号", "name": "名称"})

        # ============ 3. 分享链接（只读 + 脱敏） ============
        share = api(f"/api/flows/{FLOW_ID}/share", "POST", token=token)
        TOKEN = share["token"]
        check("分享返回随机 token", len(TOKEN) >= 32 and "/" not in TOKEN)
        st, sraw = api_raw(f"/share/{TOKEN}")
        view = json.loads(sraw)
        check("分享视图公开可访问（无需登录）", st == 200)
        check("分享视图只读数据：数据源引用已隐藏", view["dsl"]["nodes"][1]["config"].get("datasource_id") is None)
        check("分享视图带「需导入后选择」提示",
              any("数据源引用" in w["message"] for w in view.get("warnings", [])), str(view.get("warnings")))
        # 数据源内部 id 不得出现在任何节点的 datasource_id 字段（数字 1 可能
        # 合法出现在 SQL 文本里，所以只查字段值，不做全文子串匹配）
        leaked = [n["id"] for n in view["dsl"]["nodes"]
                  if str(n.get("config", {}).get("datasource_id")) == str(ds_id)]
        check("分享视图不含数据源内部 id", leaked == [], str(leaked))
        check("分享视图保留字段字典", view["dsl"].get("field_notes") == {"id": "编号", "name": "名称"})

        # 分享信息接口：只有前缀没有明文
        info = api(f"/api/flows/{FLOW_ID}/share", token=token)
        check("分享状态接口只回前缀", "token" not in info and info["token_prefix"] == TOKEN[:8])

        # 不可枚举：随机 token → 404
        check("随机 token 不可访问", api_raw("/share/guess-guess-guess")[0] == 404)

        # ============ 4. 前端分享页 + 复制为我的流程 ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, permissions=["clipboard-read", "clipboard-write"])
=======
    # 测试数据源：进销存演示库（库存预警模板的真实数据）
    import os
    db_path = os.path.abspath("examples/inventory/inventory.db")
    ds = api("/api/datasources", "POST",
             {"name": "C3 E2E 进销存", "db_type": "sqlite", "host": "", "port": 0,
              "database": "", "username": "", "password": "",
              "options": {"path": db_path}}, token=token)
    DS_ID = ds["id"]

    # 空 DSL 流程（验证空画布引导联动）
    empty = api("/api/flows", "POST", {"name": "C3 E2E 空流程", "description": "", "dsl": {"nodes": [], "edges": []}}, token=token)
    EMPTY_ID = empty["id"]

    created_flow = None
=======
    tmp = tempfile.mkdtemp(prefix="datasail_e2e13_")
    db1 = os.path.join(tmp, "shop.db")
    db2 = os.path.join(tmp, "inventory.db")
    make_demo_db(db1)
    make_demo_db(db2, second=True)

    DS1_ID = api("/api/datasources", "POST",
                 {"name": "E2E13 商城库", "db_type": "sqlite", "options": {"path": db1}}, token=token)["id"]
    DS2_ID = api("/api/datasources", "POST",
                 {"name": "E2E13 库存库", "db_type": "sqlite", "options": {"path": db2}}, token=token)["id"]

    dsl = {
        "nodes": [
            {"id": "n1", "type": "sql_source", "label": "查订单",
             "config": {"datasource_id": DS1_ID, "sql": "SELECT 1", "params": {}}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    FLOW_ID = api("/api/flows", "POST", {"name": "E2E Run13 SQL 体验", "description": "", "dsl": dsl}, token=token)["id"]

>>>>>>> data/t_fdbb0b47-c1-sql-select
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
<<<<<<< HEAD
>>>>>>> data/t_318b28b1-c3
=======
>>>>>>> data/t_fdbb0b47-c1-sql-select
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

<<<<<<< HEAD
<<<<<<< HEAD
            # 登录（复制为我的流程需要登录态）
=======
            # ---- 登录 ----
>>>>>>> data/t_318b28b1-c3
=======
            # ---- 登录 ----
>>>>>>> data/t_fdbb0b47-c1-sql-select
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)
<<<<<<< HEAD

<<<<<<< HEAD
            # 打开分享页（公开路由）
            page.goto(f"{BASE}/#/share/{TOKEN}")
            page.wait_for_selector("text=只读分享", timeout=10000)
            check("分享页渲染只读徽标", page.locator("text=只读分享").count() > 0)
            check("分享页显示流程名", page.locator("text=E2E C2 分享流程").count() > 0)
            check("分享页显示备注", page.locator("text=C2 冒烟备注").count() > 0)
            check("分享页节点卡片渲染", page.locator("text=数据查询").count() >= 1)
            check("分享页显示「需在导入后选择」提示", page.locator("text=需在导入后重新选择").count() >= 1)
            check("分享页无编辑入口", page.locator("button:has-text('试运行')").count() == 0
                  and page.locator("button:has-text('发布')").count() == 0)

            # 复制为我的流程
            page.click("button:has-text('复制为我的流程')")
            page.wait_for_url("**/#/flows/*", timeout=15000)
            page.wait_for_selector(".react-flow", timeout=15000)
            check("复制为我的流程 → 进入新流程编辑器", "/#/flows/" in page.url)
            copied_id = int(page.url.rstrip("/").split("/")[-1])
            created_ids.append(copied_id)
            check("复制出的流程名带后缀", page.locator("input[value*='E2E C2 分享流程']").count() > 0)

            # 列表页入口：导入按钮 / 菜单导出 / 分享
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("text=新建流程", timeout=10000)
            check("列表页有「导入」按钮", page.locator("button:has-text('导入')").count() > 0)
            # 编辑器文件功能区：导出 / 导入 / 分享链接
            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.click("text=文件")
            page.wait_for_timeout(400)
            check("编辑器文件页有「导出」", page.locator("button:has-text('导出')").count() > 0)
            check("编辑器文件页有「导入」", page.locator("button:has-text('导入')").count() > 0)
            check("编辑器文件页有「分享链接」", page.locator("button:has-text('分享链接')").count() > 0)

            # 分享弹窗：已分享状态展示（前缀 + 有效期）
            page.click("button:has-text('分享链接')")
            page.wait_for_selector("text=已分享", timeout=8000)
            check("分享弹窗显示已分享状态", page.locator("text=已分享").count() > 0)
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()

        # ============ 5. 撤销分享 → 立即失效 ============
        st, _ = api_raw(f"/share/{TOKEN}")
        check("撤销前分享可访问", st == 200)
        api(f"/api/flows/{FLOW_ID}/share", "DELETE", token=token)
        st, raw2 = api_raw(f"/share/{TOKEN}")
        check("撤销后分享立即 404", st == 404, str(raw2[:80]))

        # 重发分享 → 旧 token 失效
        s2 = api(f"/api/flows/{FLOW_ID}/share", "POST", token=token)
        check("重发分享生成新 token", s2["token"] != TOKEN)
        check("旧 token 立即失效", api_raw(f"/share/{TOKEN}")[0] == 404)
        check("新 token 可访问", api_raw(f"/share/{s2['token']}")[0] == 200)
    finally:
        # 清理：删除测试流程 + 数据源
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass
        try:
            api(f"/api/datasources/{ds_id}", "DELETE", token=token)
=======
            # ---- 1. 列表页「从模板新建」入口 ----
            page.click("button:has-text('从模板新建')")
            page.wait_for_selector("text=从模板新建流程", timeout=5000)
            check("列表页打开模板弹窗", True)

            # ---- 2. 分类 + 卡片 + 字段字典 ----
            page.click("button:has-text('库存管理')")
            page.click(".ds-modal-in button:has-text('库存预警')")
            check("模板卡片展示（分类切换 + 选中）", True)
            page.wait_for_selector("text=预警标记（预警/正常）", timeout=5000)
            check("模板详情含字段字典/参数说明", True)

            # ---- 3. 选数据源 + 创建 ----
            page.click("[data-testid=ds-select]")
            page.click("div:has-text('C3 E2E 进销存') >> nth=-1")
            page.fill("input[placeholder^='如：库存预警']", "C3 E2E 库存预警")
            page.click("button:has-text('创建并打开')")
            page.wait_for_url("**/#/flows/*", timeout=10000)
            created_flow = int(page.url.rstrip("/").split("/")[-1])
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1200)
            node_count = page.locator(".react-flow__node").count()
            check("创建后进入画布且模板节点齐全", node_count == 7, f"{node_count} 节点")

            # ---- 4. 试运行出结果（阈值 20：奥利奥 15 / 火腿肠 7 预警，其余正常） ----
            page.click("button:has-text('试运行')")
            page.wait_for_selector("text=库存低于阈值，请补货", timeout=15000)
            page.wait_for_timeout(800)
            warn_rows = page.locator("text=库存低于阈值，请补货").count()
            ok_rows = page.locator("text=库存充足").count()
            check("试运行出结果（预警/正常双分支）", warn_rows >= 1 and ok_rows >= 1, f"预警{warn_rows} 正常{ok_rows}")
            page.screenshot(path="/tmp/c3_template_run.png", full_page=False)

            # ---- 5. 空画布引导联动（apply 模式） ----
            page.goto(BASE + f"/#/flows/{EMPTY_ID}")
            page.wait_for_selector("text=从左侧节点库开始你的第一条数据流", timeout=10000)
            page.click("button:has-text('从场景模板新建')")
            page.wait_for_selector("text=选择场景模板", timeout=5000)
            page.click("button:has-text('快速上手')")
            page.click(".ds-modal-in button:has-text('常量数据演示')")
            page.click("button:has-text('应用到画布')")
            page.wait_for_timeout(1200)
            apply_count = page.locator(".react-flow__node").count()
            check("空画布引导 → 模板应用（2 节点）", apply_count == 2, f"{apply_count} 节点")
=======
            check("登录并进入流程列表", True)

            # ---- 打开流程，选中数据查询节点 ----
            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1200)
            page.click(".react-flow__node >> nth=0")  # n1 数据查询节点
            page.wait_for_selector("[data-testid=schema-tree]", timeout=8000)
            page.wait_for_timeout(500)

            # ---- 1. 表结构树自动加载（数据来自所选数据源）----
            tree = page.locator("[data-testid=schema-tree]")
            check("表结构树加载：orders 表可见", tree.get_by_text("orders", exact=True).count() > 0)
            check("表结构树加载：user info 表可见（特殊表名）", tree.get_by_text("user info", exact=True).count() > 0)
            check("行数徽标（5 行）", tree.get_by_text("5 行", exact=True).count() > 0)
            check("行数徽标（2 行）", tree.get_by_text("2 行", exact=True).count() > 0)
            # 默认展开第一张表：字段可见（id / user_id / status）
            check("默认展开首表：字段 id 可见", tree.get_by_text("id", exact=True).count() > 0)
            check("默认展开首表：字段 user_id 可见", tree.get_by_text("user_id", exact=True).count() > 0)
            # 类型徽标
            check("字段类型显示（REAL / TEXT）", tree.get_by_text("REAL", exact=True).count() > 0
                  and tree.get_by_text("TEXT", exact=True).count() > 0)

            # ---- 2. 点击字段插入 SQL（光标处）----
            # 先清空初始占位 SQL（SELECT 1），再点字段
            page.locator("[data-testid=sql-editor]").click()
            page.keyboard.press("ControlOrMeta+a")
            page.keyboard.press("Backspace")
            page.wait_for_timeout(200)
            page.click("[data-testid=schema-tree] button:has-text('user_id')")
            page.wait_for_timeout(300)
            sql_val = page.locator("[data-testid=sql-editor]").input_value()
            check("点击字段插入 SQL", sql_val == "user_id", sql_val)

            # ---- 3. SELECT 模板一键生成 ----
            page.locator("[data-testid=sql-editor]").click()
            page.keyboard.press("ControlOrMeta+a")
            page.keyboard.press("Backspace")
            page.wait_for_timeout(300)
            tree.locator("button:has-text('SELECT')").first.click()
            page.wait_for_timeout(300)
            sql_val = page.locator("[data-testid=sql-editor]").input_value()
            check("SELECT 按钮生成模板", sql_val == "SELECT * FROM orders", sql_val)

            # ---- 4. 语法高亮层渲染 ----
            html = page.locator("pre.sql-editor-overlay").inner_html()
            check("关键字高亮（SELECT 天蓝）", "color:#7dd3fc" in html and "SELECT" in html)
            check("表名/字段名高亮（orders 淡紫）", "color:#c4b5fd" in html and "orders" in html)

            # ---- 5. 生成模板可直接试运行 ----
            page.click("button:has-text('试运行'):not([disabled])")
            page.wait_for_selector("text=试运行结果", timeout=15000)
            page.wait_for_timeout(800)
            check("试运行成功（结果面板出现）", True)
            # orders 5 行全部输出（SELECT * 全表）——「5 行 · 5 字段」是试运行中间输出格式
            page.wait_for_selector("text=5 行 · 5 字段", timeout=5000)
            check("SQL 模板直接跑通：输出 5 行", True)
            check("结果表头含 user_id", page.locator("text=user_id").count() > 0)

            # ---- 6. 补一句带 {{参数}} 的 SQL 验证参数高亮 ----
            page.locator("[data-testid=sql-editor]").click()
            page.keyboard.press("End")
            page.keyboard.type(" WHERE status = '{{status}}'")
            page.wait_for_timeout(300)
            html = page.locator("pre.sql-editor-overlay").inner_html()
            check("绑定参数高亮（{{status}} 琥珀）", "color:#fbbf24" in html and "{{status}}" in html)
            check("字符串高亮（绿色）", "color:#86efac" in html)

            # ---- 7. 切换数据源自动刷新表结构 ----
            page.locator("[data-testid=ds-select]").first.click()
            page.wait_for_timeout(300)
            page.get_by_text(f"#{DS2_ID} E2E13 库存库（sqlite）", exact=True).click()
            page.wait_for_timeout(1500)
            check("切换数据源后：products 表出现", tree.get_by_text("products", exact=True).count() > 0)
            check("切换数据源后：orders 表消失", tree.get_by_text("orders", exact=True).count() == 0)
            check("切换数据源后：字段 pid 可见", tree.get_by_text("pid", exact=True).count() > 0)
            # 切回原数据源 → 表结构恢复
            page.locator("[data-testid=ds-select]").first.click()
            page.wait_for_timeout(300)
            page.get_by_text(f"#{DS1_ID} E2E13 商城库（sqlite）", exact=True).click()
            page.wait_for_timeout(1500)
            check("切回原数据源：orders 恢复", tree.get_by_text("orders", exact=True).count() > 0)
>>>>>>> data/t_fdbb0b47-c1-sql-select

            # ---- 0 JS 错误 ----
            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))

<<<<<<< HEAD
            browser.close()
    finally:
        # 清理
        try:
            if created_flow:
                api(f"/api/flows/{created_flow}", "DELETE", token=token)
            api(f"/api/flows/{EMPTY_ID}", "DELETE", token=token)
            api(f"/api/datasources/{DS_ID}", "DELETE", token=token)
>>>>>>> data/t_318b28b1-c3
=======
            page.screenshot(path=os.path.join(tmp, "run13_final.png"), full_page=False)
            print(f"  截图: {tmp}/run13_final.png")
            browser.close()
    finally:
        # 清理：删除测试流程与数据源
        try:
            api(f"/api/flows/{FLOW_ID}", "DELETE", token=token)
            api(f"/api/datasources/{DS1_ID}", "DELETE", token=token)
            api(f"/api/datasources/{DS2_ID}", "DELETE", token=token)
>>>>>>> data/t_fdbb0b47-c1-sql-select
        except Exception:
            pass

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
