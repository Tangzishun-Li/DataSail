#!/usr/bin/env python3
"""A1 P0/P1 缺陷修复 E2E 冒烟：
P0-1 新建流程带开始节点 / P0-2 复制端口真实调用地址 / P0-3 长流程 1:1 居中开始节点可读
P1-1 卡片无内部 ID / P1-2 试运行中间输出显示名 / P1-3 浮点噪声清理 / P1-4 空画布引导
P2 质感（attribution 隐藏 / 中文缩放控件 / 小地图 / 顶部压缩）
用法: /Users/litz/codespace/DataSail/.venv/bin/python scripts/e2e_a1_smoke.py
（自带后端 :8001 + 前端 :5174 的隔离实例；测试数据自建自删）
"""
import json
import os
import urllib.error
import urllib.request

# 端口可通过环境变量覆盖（并行 kanban worker 共享 8001/5174 时用独立端口隔离）
BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:5174")
API = os.environ.get("E2E_API", "http://127.0.0.1:8001")

from playwright.sync_api import sync_playwright

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None, expect: int | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        code = r.status
        payload = json.loads(r.read() or b"null")
    if expect is not None and code != expect:
        raise AssertionError(f"{method} {path}: got {code}, want {expect}: {payload}")
    return payload


def create_flow(token, name, dsl):
    return api("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token=token, expect=201)


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # ---------- 数据准备（API） ----------
    # 数据源（卡片显示名称用）
    ds = api("/api/datasources", "POST", {"name": "本地示例库", "db_type": "sqlite", "options": {"path": "/tmp/datasail_smoke.db"}}, token=token, expect=201)
    ds_id = ds["id"]

    # Flow A：常量(浮点噪声) → 输出（可试运行）
    flow_a = create_flow(token, "A1冒烟-浮点", {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量数据",
             "config": {"fields": ["order_cnt", "amount"],
                        "rows": [{"order_cnt": 10, "amount": 12779.609999999999},
                                 {"order_cnt": 20, "amount": 28992.749999999996}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    })

    # Flow B：常量左表 + 常量右表 → join → 输出（卡片显示名检查）
    flow_b = create_flow(token, "A1冒烟-连接", {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "左表常量",
             "config": {"fields": ["id", "name"], "rows": [{"id": 1, "name": "甲"}]}},
            {"id": "n2", "type": "constant", "label": "右表常量",
             "config": {"fields": ["id", "city"], "rows": [{"id": 1, "city": "北京"}]}},
            {"id": "n3", "type": "join", "label": "表连接",
             "config": {"left_node": "n1", "right_node": "n2", "join_type": "inner", "left_key": "id", "right_key": "id", "right_prefix": ""}},
            {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n3"},
            {"id": "e2", "source": "n2", "target": "n3"},
            {"id": "e3", "source": "n3", "target": "n4"},
        ],
    })

    # Flow C：18 节点长链（sql_source 卡显示数据源名 + 打开 1:1 居中开始节点）
    nodes = [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 120, "y": 100}}]
    edges = []
    for i in range(2, 18):
        nodes.append({"id": f"n{i}", "type": "sql_source", "label": f"查询{i}",
                      "config": {"datasource_id": ds_id, "sql": "SELECT 1 AS x", "params": {}},
                      "position": {"x": 120 + (i - 1) * 240, "y": 100}})
        edges.append({"id": f"e{i - 1}", "source": f"n{i - 1}", "target": f"n{i}"})
    nodes.append({"id": "n18", "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 120 + 17 * 240, "y": 100}})
    edges.append({"id": "e17", "source": "n17", "target": "n18"})
    flow_c = create_flow(token, "A1冒烟-长链", {"nodes": nodes, "edges": edges})

    # 发布 Flow A 两次（v1/v2），供版本下拉复制检查
    api(f"/api/flows/{flow_a['id']}/publish", "POST", token=token)
    api(f"/api/flows/{flow_a['id']}/publish", "POST", token=token)

    # ---------- API 侧断言：浮点噪声（P1-3） ----------
    r = api(f"/api/flows/{flow_a['id']}/debug-run", "POST", {"params": {}}, token=token, expect=200)
    rec = r["node_outputs"]["n1"]["records"][0]
    check("P1-3 API: SQLite 噪声 12779.609999999999 → 12779.61", rec["amount"] == 12779.61, str(rec["amount"]))
    check("P1-3 API: 28992.749999999996 → 28992.75", r["node_outputs"]["n1"]["records"][1]["amount"] == 28992.75)
    check("P1-3 API: 试运行中间输出无噪声", all(str(v).find("999999") < 0 and str(v).find("999996") < 0 for rec2 in r["node_outputs"]["n1"]["records"] for v in rec2.values()))

    # ---------- UI 冒烟 ----------
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
        page = ctx.new_page()
        console_errors: list[str] = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        # 登录
        page.goto(BASE + "/#/login")
        page.locator("input.input").first.fill("admin")
        page.fill('input[type="password"]', "admin123")
        page.click("button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)

        # ---------- P0-1：UI 新建流程带开始节点 ----------
        page.click("button:has-text('新建流程')")
        page.fill('input[placeholder*="流程名称"]', "A1冒烟-UI新建")
        page.click("button:has-text('创建并打开')")
        page.wait_for_url("**/#/flows/**", timeout=10000)
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(400)  # 等卡片内容提交（vite 冷编译后首次加载偶发空文本）
        node_count = page.locator(".react-flow__node").count()
        start_text = page.locator(".react-flow__node").first.inner_text()
        check("P0-1 新建流程直接进入画布且带 1 个开始节点", node_count == 1 and "开始" in start_text, f"{node_count} 节点: {start_text[:20]}")
        check("P0-1 无 422 报错横幅", page.locator("text=创建失败").count() == 0)

        # ---------- P1-4：空画布引导 + 模板入口（C3 联动） ----------
        page.click(".react-flow__node >> nth=0")
        page.keyboard.press("Delete")
        page.wait_for_timeout(300)
        guide = page.locator("text=从左侧节点库拖入「数据查询」开始你的第一条数据流")
        check("P1-4 空画布中央引导可见", guide.count() == 1)
        # 一键模板（查询→过滤→输出）：4 节点 + 3 边 + toast「已应用模板」+ 浮层消失 + fitView
        page.click("button:has-text('使用示例模板')")
        page.wait_for_selector(".react-flow__edge", timeout=10000)
        page.wait_for_timeout(600)  # 等节点渲染 + 浮层淡出 + fitView
        n = page.locator(".react-flow__node").count()
        m = page.locator(".react-flow__edge").count()
        labels = page.locator(".react-flow__node").all_inner_texts()
        check("P1-4 模板一键生成 4 节点骨架", n == 4 and any("数据查询" in t for t in labels) and any("数据转换" in t for t in labels), f"{n} 节点")
        check("P1-4 模板生成 3 条连线", m == 3, f"{m} 边")
        check("P1-4 应用模板后 toast「已应用模板」", page.locator("text=已应用模板").count() > 0)
        page.wait_for_selector("text=从左侧节点库拖入", state="detached", timeout=5000)
        check("P1-4 应用模板后引导浮层消失", True)
        # fitView：全部节点落在画布可视区内（未 fit 时第 4 列会超出画布右缘）
        fit_ok = page.evaluate(
            """() => {
              const pane = document.querySelector('.react-flow__pane').getBoundingClientRect()
              return [...document.querySelectorAll('.react-flow__node')].every(el => {
                const r = el.getBoundingClientRect()
                return r.left >= pane.left - 8 && r.right <= pane.right + 8 && r.top >= pane.top - 8 && r.bottom <= pane.bottom + 8
              })
            }"""
        )
        check("P1-4 模板生成后视口 fitView（4 节点全部可见）", bool(fit_ok))
        # 保存模板流程（避免后续导航触发「未保存离开」弹窗挡住点击）
        ui_flow_id = int(page.url.rsplit("/", 1)[-1])
        page.keyboard.press("Control+s")
        page.wait_for_selector("text=已保存", timeout=5000)
        # 查询模板：数据源为空 → 可读提示（不应 500 / KeyError）
        try:
            api(f"/api/flows/{ui_flow_id}/debug-run", "POST", {"params": {}}, token=token, expect=400)
            check("P1-4 查询模板数据源为空 → 可读提示", False, "未返回 400")
        except urllib.error.HTTPError as e2:
            body = e2.read().decode("utf-8", "replace")
            ok = e2.code == 400 and "数据源" in body and "未配置" in body
            check("P1-4 查询模板数据源为空 → 可读提示（数据源未配置）", ok, f"{e2.code} {body[:140]}")
        except AssertionError as e2:
            em = str(e2)
            check("P1-4 查询模板数据源为空 → 可读提示（数据源未配置）", "数据源" in em and "未配置" in em, em[-140:])
        # 清空画布 → 常量模板：无需数据源即可试跑
        while page.locator(".react-flow__node").count() > 0:
            page.locator(".react-flow__node").first.click()
            page.keyboard.press("Delete")
            page.wait_for_timeout(120)
        page.wait_for_selector("text=从左侧节点库拖入", timeout=5000)
        page.click("button:has-text('常量数据演示')")
        page.wait_for_timeout(500)
        n2 = page.locator(".react-flow__node").count()
        check("P1-4 常量模板生成 2 节点（常量→输出）", n2 == 2, f"{n2} 节点")
        page.keyboard.press("Control+s")
        page.wait_for_selector("text=已保存", timeout=5000)
        r = api(f"/api/flows/{ui_flow_id}/debug-run", "POST", {"params": {}}, token=token, expect=200)
        recs = r["output"] if isinstance(r["output"], list) else r["output"].get("records", [])
        check("P1-4 常量模板无需数据源即可试跑", len(recs) == 1 and recs[0]["name"] == "示例", str(recs)[:80])
        # 拖入第一个节点 → 浮层自动淡出消失（扩展断言：拖拽从节点库到画布可用）
        while page.locator(".react-flow__node").count() > 0:
            page.locator(".react-flow__node").first.click()
            page.keyboard.press("Delete")
            page.wait_for_timeout(120)
        page.wait_for_selector("text=从左侧节点库拖入", timeout=5000)
        src = page.locator("div[draggable='true']:has-text('数据查询')").first
        canvas = page.locator(".react-flow__pane").first
        sb = src.bounding_box()
        cb = canvas.bounding_box()
        page.mouse.move(sb["x"] + sb["width"] / 2, sb["y"] + sb["height"] / 2)
        page.mouse.down()
        # 落点避开中央引导卡片（左上区域），验证拖入画布后浮层自动消失
        page.mouse.move(cb["x"] + cb["width"] * 0.18, cb["y"] + cb["height"] * 0.75, steps=12)
        page.mouse.up()
        page.wait_for_timeout(500)
        n3 = page.locator(".react-flow__node").count()
        guide_gone = page.locator("text=从左侧节点库拖入").count() == 0
        check("P1-4 拖入第一个节点后浮层自动消失", n3 == 1 and guide_gone, f"{n3} 节点")
        # 保存拖入后的画布（轮询 API 确认落库，避免匹配到上一条「已保存」残留 toast）
        page.keyboard.press("Control+s")
        saved_ok = False
        for _ in range(25):
            page.wait_for_timeout(200)
            try:
                d = api(f"/api/flows/{ui_flow_id}/dsl", token=token)
            except Exception:
                continue
            if len(d.get("nodes", [])) == 1 and d["nodes"][0]["type"] == "sql_source":
                saved_ok = True
                break
        check("P1-4 拖入节点后可正常保存（sql_source 默认 SQL 可落库）", saved_ok)

        # ---------- P2：attribution 隐藏 + 中文缩放控件 + 小地图 ----------
        attr = page.eval_on_selector_all(".react-flow__attribution", "els => els.map(e => ({display: getComputedStyle(e).display, text: e.textContent}))")
        hidden = len(attr) == 0 or all(a["display"] == "none" or not a["text"].strip() for a in attr)
        check("P2 React Flow attribution 隐藏", hidden, str(attr))
        zoom_titles = page.eval_on_selector_all("button[title='放大'], button[title='缩小'], button[title='适应画布']", "els => els.map(e => e.title)")
        check("P2 中文缩放控件（放大/缩小/适应画布）", sorted(zoom_titles) == ["放大", "缩小", "适应画布"], str(zoom_titles))
        check(
            "P2 小地图按节点类型着色",
            page.locator(".react-flow__minimap").count() == 1
            and page.eval_on_selector(".react-flow__minimap rect.react-flow__minimap-node", "e => getComputedStyle(e).fill")
            == "rgb(59, 130, 246)",  # 当前画布为 P1-4 拖入的 sql_source 节点 #3b82f6，非默认灰
        )

        # ---------- P0-3：打开长流程 1:1 居中开始节点 ----------
        page.goto(BASE + f"/#/flows/{flow_c['id']}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(1000)  # 等视口策略 + 布局稳定
        vp = page.eval_on_selector(".react-flow__viewport", "e => { const s = e.getAttribute('style'); const m = s.match(/translate\\(([-\\d.]+)px, ([\\d.]+)px\\) scale\\(([\\d.]+)\\)/); return m ? {x: parseFloat(m[1]), y: parseFloat(m[2]), z: parseFloat(m[3])} : null }")
        # 画布区 = 1440 - 节点库240 - 属性300 = 900 宽；视口中心 ≈ (450, ~400)
        # 开始节点中心 (120+95, 100+38) = (215, 138) → translate ≈ (450-215, 400-138)
        ok_zoom = vp and 0.95 <= vp["z"] <= 1.05
        ok_center = vp and abs((vp["x"] + 215) - 450) < 130 and abs((vp["y"] + 138) - 400) < 130
        check("P0-3 长流程打开即 1:1（zoom≈1，非 0.22 蚂蚁字）", ok_zoom, str(vp))
        check("P0-3 视口居中「开始」节点", ok_center, str(vp))
        # 视口记忆：用中文缩放控件放大两档 → 刷新应恢复
        page.click("button[title='放大']")
        page.click("button[title='放大']")
        page.wait_for_timeout(600)
        vp_saved = page.eval_on_selector(".react-flow__viewport", "e => { const s = e.getAttribute('style'); const m = s.match(/translate\\(([-\\d.]+)px, ([\\d.]+)px\\) scale\\(([\\d.]+)\\)/); return m ? {x: parseFloat(m[1]), y: parseFloat(m[2]), z: parseFloat(m[3])} : null }")
        page.reload()
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(1000)
        vp2 = page.eval_on_selector(".react-flow__viewport", "e => { const s = e.getAttribute('style'); const m = s.match(/translate\\(([-\\d.]+)px, ([\\d.]+)px\\) scale\\(([\\d.]+)\\)/); return m ? {x: parseFloat(m[1]), y: parseFloat(m[2]), z: parseFloat(m[3])} : null }")
        ok_mem = vp2 and abs(vp2["z"] - vp_saved["z"]) < 0.08 and abs(vp2["x"] - vp_saved["x"]) < 10 and abs(vp2["y"] - vp_saved["y"]) < 10
        check("P0-3 视口记忆：刷新后恢复上次缩放与位置", bool(ok_mem), f"before z={vp_saved['z']} after z={vp2['z'] if vp2 else None}")

        # ---------- P1-1：卡片无内部 ID ----------
        # sql_source 卡：显示数据源名称
        sql_cards = page.locator(".react-flow__node:has-text('查询2')").first
        check("P1-1 sql_source 卡显示数据源名称（非 #id）", "本地示例库" in sql_cards.inner_text() and "#" not in sql_cards.inner_text())
        # join 流程：显示左/右表显示名
        page.goto(BASE + f"/#/flows/{flow_b['id']}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(400)
        join_card = page.locator(".react-flow__node:has-text('表连接')").first.inner_text()
        check("P1-1 join 卡显示上游显示名", "左表常量" in join_card and "右表常量" in join_card, join_card.replace("\n", " ")[:60])
        check("P1-1 join 卡无裸内部 id（n1/n2）", "n1" not in join_card and "n2" not in join_card)

        # ---------- P1-2 + P1-3 UI：试运行中间输出显示名 + 无噪声 ----------
        page.goto(BASE + f"/#/flows/{flow_a['id']}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(400)
        page.click("button:has-text('试运行')")
        page.wait_for_selector("text=各节点中间输出", timeout=10000)
        page.wait_for_timeout(500)
        body_text = page.locator(".react-flow__node").first.inner_text()
        summaries = page.eval_on_selector_all("details summary", "els => els.map(e => e.innerText.replace(/\\s+/g, ' ').trim())")
        joined = " | ".join(summaries)
        check("P1-2 中间输出显示节点显示名（常量数据/输出）", "常量数据" in joined and "输出" in joined, joined[:80])
        check("P1-2 中间输出格式「N 行 · M 字段」", "2 行 · 2 字段" in joined, joined[:80])
        check("P1-2 中间输出无裸 id 行（n1 2 行歧义）", not any(s.startswith("n1 ") or s.startswith("n2 ") for s in summaries), joined[:80])
        # 输出表格无浮点噪声（合并后走 main 的 formatCell 千分位显示：12,779.61）
        table_text = page.locator("table.tbl").first.inner_text()
        check("P1-3 UI 表格无 999999 噪声", ("12,779.61" in table_text or "12779.61" in table_text) and "999999" not in table_text and "999996" not in table_text, table_text[:80].replace("\n", " "))
        # 点击中间输出 → 画布节点选中（类名 selected + 蓝色描边 ring）
        page.click("details summary:has-text('常量数据')")
        page.wait_for_timeout(500)
        sel_text = page.locator(".react-flow__node.selected").first.inner_text() if page.locator(".react-flow__node.selected").count() else ""
        check("P1-2 点击中间输出定位画布节点", "常量数据" in sel_text, sel_text[:30])

        # ---------- P0-2：复制端口真实调用地址 ----------
        # 编辑器版本下拉复制（点开下拉 → 点 v2 选项）
        page.click("button[data-testid='ds-select']:has-text('版本历史')")
        page.wait_for_timeout(250)
        page.click("button[data-testid='ds-select'] + div button:has-text('v2')")
        page.wait_for_timeout(300)
        clip = page.evaluate("navigator.clipboard.readText()")
        check("P0-2 编辑器复制 = origin/api/open/{id}/{v}（无 #/open 死链）", clip == f"{BASE}/api/open/{flow_a['id']}/v2", clip)
        flash = page.locator("text=已复制 v2 调用地址")
        check("P0-2 文案如实「已复制 v2 调用地址」", flash.count() > 0)
        # 流程列表页复制端口
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("text=A1冒烟-浮点", timeout=10000)
        row = page.locator(".card:has-text('A1冒烟-浮点')").first
        row.locator("button:has-text('复制端口')").click()
        page.wait_for_timeout(300)
        clip2 = page.evaluate("navigator.clipboard.readText()")
        check("P0-2 列表页复制 = 运行时 API base（非 tauri.localhost）", clip2 == f"{BASE}/api/open/{flow_a['id']}/v2", clip2)

        # ---------- P2：顶部压缩（备注入标题栏，不再单独占行） ----------
        page.goto(BASE + f"/#/flows/{flow_a['id']}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(300)
        top_btn = page.locator("button:has-text('备注')")
        check("P2 备注并入标题栏（图标按钮）", top_btn.count() == 1)

        # JS 错误
        check("无 JS 控制台错误", len(console_errors) == 0, "; ".join(console_errors[:3]))

        browser.close()

    # ---------- 清理：删除自建流程 ----------
    for fid in (flow_a["id"], flow_b["id"], flow_c["id"]):
        try:
            api(f"/api/flows/{fid}", "DELETE", token=token)
        except Exception:
            pass
    try:
        api(f"/api/flows/{ui_flow_id}", "DELETE", token=token)
    except Exception:
        pass

    print(f"\n结果: {len(passed)} PASS / {len(failed)} FAIL")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
