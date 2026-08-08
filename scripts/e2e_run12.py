#!/usr/bin/env python3
"""Run 12 E2E 冒烟：细化研究报告 A/B/C 批次逐项验证

P0：新建流程自动带开始节点（不再 422）/ 复制端口真实地址 / fit 最小缩放 + 定位开始节点 + 视口记忆
P1：节点卡片显示名与数据源名 / 试运行中间输出显示名 + 画布定位联动 / 数值格式化 / 空画布引导 + 一键示例
P2：attribution 隐藏 / 自定义中文缩放控件 / 顶部空间压缩（备注入标题栏、参数入抽屉）/ 功能区标签移到左侧

用法: ./.venv/bin/python3 scripts/e2e_run12.py [base_url]
依赖: 后端 http://127.0.0.1:8000 与前端 dev server 已启动（前端须监听 127.0.0.1:5173）
"""
import sys
import json
import time
import sqlite3
import tempfile
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = "http://127.0.0.1:8000"

from playwright.sync_api import sync_playwright

passed: list[str] = []
failed: list[str] = []
created_flows: list[int] = []
created_ds: list[int] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None, expect: int | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as r:
            status = r.status
            payload = json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        status = e.code
        payload = json.loads(e.read() or b"null")
    if expect is not None:
        assert status == expect, f"{method} {path} -> {status}: {payload}"
    return payload


def viewport_scale(page) -> float:
    """读取 React Flow 视口的 scale（transform matrix 的 a 值）"""
    return page.evaluate(
        """() => {
            const vp = document.querySelector('.react-flow__viewport');
            if (!vp) return 0;
            const m = new DOMMatrix(getComputedStyle(vp).transform);
            return m.a;
        }"""
    )


def main():
    # ---------- 准备 ----------
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 演示数据源（供卡片数据源名断言）
    demo_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    demo_db.close()
    conn = sqlite3.connect(demo_db.name)
    conn.execute("CREATE TABLE demo (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO demo VALUES (1, 'A'), (2, 'B')")
    conn.commit()
    conn.close()
    ds = api("/api/datasources", "POST", {"name": "E2E Run12 演示库", "db_type": "sqlite", "options": {"path": demo_db.name}}, token=token, expect=201)
    created_ds.append(ds["id"])

    # 空流程（后端允许空 DSL 创建）
    empty = api("/api/flows", "POST", {"name": "E2E12 空画布", "dsl": {"nodes": [], "edges": []}}, token=token, expect=201)
    created_flows.append(empty["id"])

    # 19 节点长链（无开始节点，宽 ~4200px）：fit 最小缩放断言
    long_nodes, long_edges = [], []
    for i in range(19):
        long_nodes.append({"id": f"l{i}", "type": "constant", "label": f"节点{i}",
                           "config": {"fields": ["v"], "rows": [{"v": i}]}, "position": {"x": 48 + i * 220, "y": 96}})
    for i in range(18):
        long_edges.append({"id": f"le{i}", "source": f"l{i}", "target": f"l{i + 1}"})
    long_flow = api("/api/flows", "POST", {"name": "E2E12 长链", "dsl": {"nodes": long_nodes, "edges": long_edges}}, token=token, expect=201)
    created_flows.append(long_flow["id"])

    # 19 节点长链 + 开始节点：打开应定位开始节点（zoom=1）
    start_nodes = [{"id": "s0", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 48, "y": 96}}] + [
        {"id": f"s{i}", "type": "constant", "label": f"节点{i}", "config": {"fields": ["v"], "rows": [{"v": i}]},
         "position": {"x": 48 + i * 220, "y": 96}} for i in range(1, 19)
    ]
    start_edges = [{"id": f"se{i}", "source": f"s{i}", "target": f"s{i + 1}"} for i in range(18)]
    start_flow = api("/api/flows", "POST", {"name": "E2E12 长链带开始", "dsl": {"nodes": start_nodes, "edges": start_edges}}, token=token, expect=201)
    created_flows.append(start_flow["id"])

    # 显示名断言流程：join 引用两个常量 + sql_source 引用数据源
    name_dsl = {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "订单明细", "config": {"fields": ["product_id", "order_cnt"], "rows": [{"product_id": 1, "order_cnt": 5}]},
             "position": {"x": 48, "y": 96}},
            {"id": "n2", "type": "constant", "label": "商品目录", "config": {"fields": ["pid", "name"], "rows": [{"pid": 1, "name": "A"}]},
             "position": {"x": 48, "y": 240}},
            {"id": "n3", "type": "join", "label": "订单×商品",
             "config": {"left_node": "n1", "right_node": "n2", "join_type": "inner", "left_key": "product_id", "right_key": "pid"},
             "position": {"x": 330, "y": 96}},
            {"id": "n4", "type": "sql_source", "label": "订单明细查询",
             "config": {"datasource_id": ds["id"], "sql": "SELECT 1 AS id, '示例' AS name", "params": {}},
             "position": {"x": 610, "y": 96}},
            {"id": "n5", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 900, "y": 96}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n3"}, {"id": "e2", "source": "n2", "target": "n3"},
            {"id": "e3", "source": "n3", "target": "n5"}, {"id": "e4", "source": "n4", "target": "n5"},
        ],
    }
    name_flow = api("/api/flows", "POST", {"name": "E2E12 显示名", "dsl": name_dsl}, token=token, expect=201)
    created_flows.append(name_flow["id"])

    # 浮点噪声流程：常量 → 输出
    num_dsl = {
        "nodes": [
            {"id": "m1", "type": "constant", "label": "常量数据",
             "config": {"fields": ["margin", "x"], "rows": [{"margin": 12779.609999999999, "x": 28992.749999999996}]},
             "position": {"x": 48, "y": 96}},
            {"id": "m2", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 330, "y": 96}},
        ],
        "edges": [{"id": "me1", "source": "m1", "target": "m2"}],
    }
    num_flow = api("/api/flows", "POST", {"name": "E2E12 数值", "dsl": num_dsl}, token=token, expect=201)
    created_flows.append(num_flow["id"])

    # 发布两版（版本下拉复制断言）
    pub_flow = api("/api/flows", "POST", {"name": "E2E12 发布复制", "dsl": num_dsl}, token=token, expect=201)
    created_flows.append(pub_flow["id"])
    api(f"/api/flows/{pub_flow['id']}/publish", "POST", token=token, expect=200)
    api(f"/api/flows/{pub_flow['id']}/publish", "POST", token=token, expect=200)

    print(f"[setup] 已建 {len(created_flows)} 个测试流程 + 1 个数据源")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(
            viewport={"width": 1440, "height": 900},
            permissions=["clipboard-read", "clipboard-write"],
        )
        page = ctx.new_page()
        console_errors: list[str] = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        # ---- 登录 ----
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        check("登录并进入流程列表", True)

        # ============ P0.1 新建流程自动带开始节点（主路径不再 422） ============
        page.click("button:has-text('新建流程')")
        page.fill("input[placeholder*='流程名称']", "E2E12 UI 新建")
        page.click("button:has-text('创建并打开')")
        page.wait_for_selector(".react-flow", timeout=15000)
        page.wait_for_timeout(800)
        body = page.locator("body").inner_text()
        check("UI 新建流程无 422 报错", "创建失败" not in body and "422" not in body)
        check("新建流程画布自带开始节点", page.locator(".react-flow__node:has-text('开始')").count() >= 1)
        check("画布计数 1 节点 0 连线", "1 节点 · 0 连线" in page.locator("body").inner_text())
        s = viewport_scale(page)
        check("开始节点以 1:1 打开（zoom≈1）", abs(s - 1.0) < 0.05, f"scale={s:.3f}")

        # ============ P0.3 打开长流程：不再蚂蚁字 ============
        page.goto(f"{BASE}/#/flows/{long_flow['id']}")
        page.wait_for_selector(".react-flow", timeout=15000)
        page.wait_for_timeout(900)
        s = viewport_scale(page)
        check("无开始节点长链 fit 最小缩放 ≥0.5（不再 0.22 蚂蚁字）", s >= 0.49, f"scale={s:.3f}")

        page.goto(f"{BASE}/#/flows/{start_flow['id']}")
        page.wait_for_selector(".react-flow", timeout=15000)
        page.wait_for_timeout(900)
        s = viewport_scale(page)
        check("带开始节点长链打开定位开始节点（zoom≈1）", abs(s - 1.0) < 0.05, f"scale={s:.3f}")

        # ============ P0.3 视口记忆：放大后刷新恢复 ============
        page.click("button[title='放大']")
        page.wait_for_timeout(700)  # 等节流写入 localStorage
        s1 = viewport_scale(page)
        saved = page.evaluate("() => localStorage.getItem('datasail:viewport:" + str(start_flow["id"]) + "')")
        check("视口记忆已写入 localStorage", saved is not None and "zoom" in saved)
        page.reload()
        page.wait_for_selector(".react-flow", timeout=15000)
        page.wait_for_timeout(900)
        s2 = viewport_scale(page)
        check("刷新后视口记忆恢复（仍为放大状态）", abs(s2 - s1) < 0.15, f"before={s1:.3f} after={s2:.3f}")

        # ============ P2.9 / P2.10 attribution 隐藏 + 自定义中文缩放控件 ============
        check("React Flow attribution 已隐藏", page.locator(".react-flow__attribution").count() == 0)
        check("自定义缩放控件：放大", page.locator("button[title='放大']").count() == 1)
        check("自定义缩放控件：缩小", page.locator("button[title='缩小']").count() == 1)
        check("自定义缩放控件：适应画布", page.locator("button[title='适应画布']").count() == 1)

        # ============ P2.12 顶部空间压缩：备注栏/参数栏不再常驻 ============
        body = page.locator("body").inner_text()
        check("试运行参数不再常驻顶部一行", "未声明参数，直接以 JSON 传入" not in body)
        check("备注不再常驻一行", "点击添加备注：数据口径" not in body and "点击添加备注（" not in body)
        check("备注收进标题栏图标", page.locator("button[title*='备注']").count() >= 1)

        # ============ P2.13 功能区：标签移到功能区左侧 ============
        check("功能区标签仍在", all(page.locator(f"button:has-text('{t}')").count() > 0 for t in ("文件", "编辑", "运行", "视图", "数据")))

        # ============ P1.4 节点卡片显示名 / 数据源名 ============
        page.goto(f"{BASE}/#/flows/{name_flow['id']}")
        page.wait_for_selector(".react-flow", timeout=15000)
        page.wait_for_timeout(900)
        cards = page.locator(".react-flow__node").all_inner_texts()
        cards_text = "\n".join(cards)
        check("sql_source 卡片显示数据源名「E2E Run12 演示库」", "E2E Run12 演示库" in cards_text)
        check("sql_source 卡片不再显示「数据源 #id」", "数据源 #" not in cards_text)
        check("join 卡片显示上游显示名「订单明细 + 商品目录」", "订单明细 + 商品目录" in cards_text)
        check("join 卡片不再显示裸 ID（n1 + n2）", "n1 + n2" not in cards_text and "n3 + n4" not in cards_text)

        # ============ P1.7 空画布引导 + 一键示例骨架 ============
        page.goto(f"{BASE}/#/flows/{empty['id']}")
        page.wait_for_selector(".react-flow", timeout=15000)
        page.wait_for_timeout(800)
        check("空画布显示引导浮层", page.locator("text=从零开始搭数据流").count() > 0)
        page.click("button:has-text('一键生成示例骨架')")
        page.wait_for_timeout(700)
        body = page.locator("body").inner_text()
        check("一键生成后出现 3 节点 2 连线", "3 节点 · 2 连线" in body)
        check("引导浮层已消失", page.locator("text=从零开始搭数据流").count() == 0)
        # 保存骨架（避免 dirty 状态在后续同文档跳转时弹「未保存」确认框挡住点击）
        page.keyboard.press("Control+s")
        page.wait_for_timeout(600)
        check("骨架已保存（出现「已保存」提示）", "已保存" in page.locator("body").inner_text())

        # ============ P1.5 / P1.6 试运行：中间输出显示名 + 数值格式化 ============
        page.goto(f"{BASE}/#/flows/{num_flow['id']}")
        page.wait_for_selector(".react-flow", timeout=15000)
        page.wait_for_timeout(700)
        page.click("button:has-text('试运行')")
        page.wait_for_selector("text=最终输出", timeout=15000)
        page.wait_for_timeout(800)
        body = page.locator("body").inner_text()
        check("试运行抽屉含参数区与运行按钮", "参数" in body and "运行" in body)
        check("最终输出数值千分位格式化（12,779.61）", "12,779.61" in body)
        check("最终输出不再显示浮点噪声", "12779.609999999999" not in body)
        check("中间输出显示节点名「常量数据」", "常量数据" in body)
        check("中间输出行数/字段数分隔（1 行 · 2 字段）", "1 行 · 2 字段" in body)

        # 展开中间输出 JSON 预览：浮点已收敛
        page.locator("details summary", has_text="常量数据").first.click()
        page.wait_for_timeout(300)
        pre = page.locator("details pre").first.inner_text()
        check("JSON 预览浮点收敛（12779.61 而非 12779.609999999999）", "12779.61" in pre and "12779.609999999999" not in pre)

        # 点击节点名 → 画布定位联动
        page.locator("details summary button", has_text="常量数据").first.click()
        page.wait_for_timeout(500)
        check("点击中间输出节点名后画布选中该节点", page.locator(".react-flow__node.selected").count() >= 1)

        # ============ P0.2 复制端口真实地址（列表页 + 编辑器版本下拉） ============
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("text=E2E12 发布复制", timeout=10000)
        card = page.locator(".card", has_text="E2E12 发布复制").first
        card.locator("button:has-text('复制端口')").click()
        page.wait_for_timeout(300)
        clip = page.evaluate("() => navigator.clipboard.readText()")
        expect_url = f"{BASE}/api/open/{pub_flow['id']}/v2"
        check("列表页复制端口为真实调用地址", clip == expect_url, clip)
        check("列表页复制地址不含死链 #/open", "#/open" not in clip)

        # 编辑器版本下拉复制（v1）
        page.goto(f"{BASE}/#/flows/{pub_flow['id']}")
        page.wait_for_selector(".react-flow", timeout=15000)
        page.wait_for_timeout(600)
        page.locator("div.w-44 [data-testid='ds-select']").click()
        page.wait_for_timeout(300)
        page.click("button:has-text('v1 ·')")
        page.wait_for_timeout(300)
        clip2 = page.evaluate("() => navigator.clipboard.readText()")
        expect_v1 = f"{BASE}/api/open/{pub_flow['id']}/v1"
        check("版本下拉复制 v1 真实调用地址", clip2 == expect_v1, clip2)
        check("版本下拉复制文案提示调用地址", "已复制 v1 调用地址" in page.locator("body").inner_text())

        # ============ 收尾：0 JS 错误 ============
        check("全程无 JS 错误", len(console_errors) == 0, "; ".join(console_errors[:3]))

        browser.close()

    # ---------- 清理 ----------
    for fid in created_flows:
        try:
            api(f"/api/flows/{fid}", "DELETE", token=token)
        except Exception:
            pass
    for did in created_ds:
        try:
            api(f"/api/datasources/{did}", "DELETE", token=token)
        except Exception:
            pass

    print(f"\n结果：{len(passed)} 通过 / {len(failed)} 失败")
    if failed:
        print("失败项：")
        for f in failed:
            print("  - " + f)
        sys.exit(1)
    print("全部通过 ✅")


if __name__ == "__main__":
    main()
