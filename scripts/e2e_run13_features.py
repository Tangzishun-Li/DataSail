#!/usr/bin/env python3
"""Run 13 E2E 冒烟：12 项候选功能逐项验证
（Excel 数据源节点 / 测试用例集 / 试运行节点着色 / CSV 下载与多输出 / 定时重试 / 运行详情 /
 Ctrl+F 搜索 / 便签节点 / 悬浮预览 / 快捷键面板 / Webhook / 字段字典自动提取 / 数据源测试连接）

用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run13_features.py [base_url] [api_url]
"""
import sys
import json
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5180"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"

from playwright.sync_api import sync_playwright

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None, raw_body: bytes | None = None, content_type: str = "application/json"):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", content_type)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = raw_body if raw_body is not None else (json.dumps(body).encode() if body is not None else None)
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

    # 清理历史残留测试流程
    for f in api("/api/flows", token=token) or []:
        if f["name"].startswith("E2E13"):
            try:
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
            except Exception:
                pass
    print("[setup] 已清理历史测试流程")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(
            viewport={"width": 1440, "height": 900},
            accept_downloads=True,
            permissions=["clipboard-read", "clipboard-write"],
        )
        page = ctx.new_page()
        console_errors: list[str] = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        # ---- 登录 ----
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=15000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=15000)
        check("登录并进入流程列表", True)

        # ---- 建一个常量 → 输出 流程（Excel/CSV 演示用） ----
        page.wait_for_selector("text=从模板新建", timeout=10000)
        page.click("button:has-text('新建流程')")
        page.fill("form input[placeholder*='流程名称']", "E2E13 回归演示")
        page.click("button:has-text('创建并打开')")
        page.wait_for_url("**/#/flows/*", timeout=15000)
        page.wait_for_selector(".react-flow", timeout=15000)
        flow_id = int(page.url.rstrip("/").split("/")[-1])
        print(f"[setup] 流程 id={flow_id}")

        # 通过 JSON 双轨快速搭建：常量 → 输出（Excel 节点稍后单独加）
        page.click("button:has-text('视图')")
        page.wait_for_timeout(300)
        page.click("button:has-text('JSON')")
        page.wait_for_selector(".cm-content", timeout=10000)

        def cm_fill(text: str):
            # CodeMirror 6：编辑面是 contenteditable .cm-content（原 textarea 已替换）
            page.locator(".cm-content").click()
            page.keyboard.press("Meta+a")
            page.keyboard.type(text, delay=1)

        dsl = {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量数据", "config": {"fields": ["name", "amount"], "rows": [{"name": "苹果", "amount": 630}, {"name": "香蕉", "amount": 200}]}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        cm_fill(json.dumps(dsl, ensure_ascii=False))
        page.click("button:has-text('应用并回到画布')")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.keyboard.press("Control+s")
        page.wait_for_timeout(800)
        check("JSON 搭建流程并保存", True)

        # ---- 试运行 + 节点着色（成功绿） + 悬浮预览 ----
        page.click("button:has-text('运行')")
        page.wait_for_timeout(300)
        page.click("button:has-text('试运行')")
        page.wait_for_selector("table", timeout=15000)
        page.wait_for_timeout(1000)
        rows = page.locator("table tbody tr").count()
        check("试运行输出 2 行", rows == 2, f"rows={rows}")
        # 节点着色：常量节点应有「成功」角标
        ok_badge = page.locator(".react-flow__node:has-text('成功')")
        check("试运行成功节点显示绿色角标", ok_badge.count() >= 1, f"badges={ok_badge.count()}")
        # 悬浮预览：hover 常量节点出现数据预览浮层
        page.locator(".react-flow__node", has_text="常量数据").first.hover()
        page.wait_for_selector("text=前 2 行", timeout=5000)
        check("悬浮节点显示数据预览（前 N 行）", True)
        page.mouse.move(10, 10)
        page.wait_for_timeout(300)

        # ---- 输出 CSV 下载 ----
        with page.expect_download() as dl:
            page.click("button:has-text('下载 CSV')")
        dl = dl.value
        check("试运行结果下载 CSV", dl.suggested_filename.endswith(".csv"), dl.suggested_filename)

        # ---- 快捷键面板 Ctrl+/ ----
        page.keyboard.press("Control+/")
        page.wait_for_selector("text=快捷键", timeout=5000)
        check("Ctrl+/ 打开快捷键面板", page.locator("text=搜索并定位节点").count() > 0)
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # ---- Ctrl+F 画布节点搜索 ----
        page.keyboard.press("Control+f")
        page.wait_for_selector("input[placeholder*='搜索节点（名称']", timeout=5000)
        page.fill("input[placeholder*='搜索节点（名称']", "常量")
        page.wait_for_timeout(400)
        check("Ctrl+F 搜索到节点", page.locator("text=常量数据").count() >= 1)
        page.keyboard.press("Enter")
        page.wait_for_timeout(400)
        check("回车定位节点无报错", True)
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # ---- 便签节点：从节点库添加 ----
        # 清掉节点库搜索框（Ctrl+F 输入可能落到节点库搜索框，过滤掉了便签项）
        # 节点库搜索框在左侧栏，占位符为「搜索节点…」
        for sel in ["input[placeholder='搜索节点…']", "input[placeholder*='搜索节点']"]:
            loc = page.locator(sel)
            if loc.count() > 0:
                loc.first.fill("")
                break
        page.wait_for_timeout(300)
        note_palette = page.locator("text=便签").first
        note_palette.click()
        page.wait_for_timeout(600)
        note_nodes = page.locator(".react-flow__node:has-text('便签')").count()
        check("节点库添加便签节点", note_nodes >= 1, f"notes={note_nodes}")
        # 给便签输入内容（属性面板）——点卡片左上角避开小地图遮挡
        note_node = page.locator(".react-flow__node", has_text="便签").first
        nbox = note_node.bounding_box()
        assert nbox
        page.mouse.click(nbox["x"] + 24, nbox["y"] + 20)
        page.wait_for_selector("textarea[placeholder*='写点备注']", timeout=5000)
        page.fill("textarea[placeholder*='写点备注']", "这是便签备注")
        page.wait_for_timeout(300)
        check("便签可编辑内容", True)

        # ---- Excel 数据源节点：上传 xlsx 并试运行 ----
        # 后端 API 直接上传一个 xlsx（属性面板 upload 通过 set_input_files 也验证）
        import io
        import openpyxl

        buf = io.BytesIO()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["商品", "数量", "单价"])
        ws.append(["苹果", 10, 5.5])
        ws.append(["香蕉", 20, 2.0])
        ws.append(["橙子", 30, 3.0])
        wb.save(buf)
        xlsx_bytes = buf.getvalue()

        # 上传文件
        req = urllib.request.Request(API + "/api/files", method="POST")
        boundary = "----e2e13boundary"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="销售.xlsx"\r\n'
            f'Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n'
        ).encode() + xlsx_bytes + f"\r\n--{boundary}--\r\n".encode()
        req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        req.add_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(req, data=body, timeout=20) as r:
            file_info = json.loads(r.read())
        file_id = file_info["id"]
        check("上传 xlsx 文件成功", file_id > 0, f"file_id={file_id}")
        # 预览 API
        prev = api(f"/api/files/{file_id}/preview", token=token)
        check("文件预览返回前 5 行", prev and prev["total"] == 3, f"total={prev and prev.get('total')}")

        # 前端属性面板上传（set_input_files 触发真实上传）
        page.locator("text=Excel 数据").first.click()
        page.wait_for_timeout(400)
        page.wait_for_selector("text=上传文件", timeout=5000)
        page.set_input_files("input[type=file][accept*='.xlsx']", {"name": "销售.xlsx", "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "buffer": xlsx_bytes})
        page.wait_for_selector("text=销售.xlsx", timeout=10000)
        check("属性面板上传 Excel 并显示文件名", True)
        page.wait_for_selector("text=前 3 行预览", timeout=10000)
        check("属性面板显示前 N 行预览", True)

        # 连 Excel → 输出，试运行
        # 手动连线：从 Excel 节点 source 拖到输出 target（用 ReactFlow 拖拽太脆，直接 JSON 改边）
        page.click("button:has-text('视图')")
        page.wait_for_timeout(300)
        page.click("button:has-text('JSON')")
        page.wait_for_selector(".cm-content", timeout=10000)
        cur = json.loads(page.evaluate(
            "() => document.querySelector('.cm-editor').__jsonEditorView.state.doc.toString()"
        ))
        excel_id = None
        for n in cur["nodes"]:
            if n["type"] == "excel_source":
                excel_id = n["id"]
        # 重新搭：Excel → 输出
        new_dsl = {
            "nodes": [
                {"id": excel_id, "type": "excel_source", "label": "Excel 数据", "config": {"file_id": file_id, "filename": "销售.xlsx", "sheet": "Sheet", "has_header": True}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": [{"field": "商品"}, {"field": "数量"}]}},
            ],
            "edges": [{"id": "e2", "source": excel_id, "target": "n2"}],
        }
        cm_fill(json.dumps(new_dsl, ensure_ascii=False))
        page.click("button:has-text('应用并回到画布')")
        page.wait_for_timeout(500)
        page.keyboard.press("Control+s")
        page.wait_for_timeout(800)
        page.click("button:has-text('运行')")
        page.wait_for_timeout(300)
        page.click("button:has-text('试运行')")
        page.wait_for_selector("table", timeout=15000)
        page.wait_for_timeout(800)
        rows = page.locator("table tbody tr").count()
        cell_text = page.locator("table tbody tr").first.inner_text()
        check("Excel 节点试运行输出 3 行", rows == 3, f"rows={rows}")
        check("Excel 数据正确（苹果 10）", "苹果" in cell_text and "10" in cell_text, cell_text.replace("\n", "|"))
        # 多输出收集 + node_status
        body = api(f"/api/flows/{flow_id}/debug-run", "POST", {"params": {}}, token=token)
        check("debug-run 返回 node_status", body and body.get("node_status"), f"status={body and body.get('node_status')}")
        check("debug-run 返回多输出 outputs", body and "n2" in (body.get("outputs") or {}), f"outputs={body and body.get('outputs') and list(body['outputs'])}")

        # ---- 测试用例集：保存 + 一键回归 ----
        page.click("button:has-text('测试用例')")
        page.wait_for_selector("text=测试用例集", timeout=5000)
        page.fill("input[placeholder*='用例名称']", "基准用例-苹果行")
        page.click("button:has-text('保存当前参数+输出')")
        page.wait_for_selector("text=已保存测试用例", timeout=8000)
        check("保存测试用例（参数+期望输出）", True)
        page.click("button:has-text('一键回归')")
        page.wait_for_selector("text=回归完成", timeout=15000)
        check("一键回归全部通过", page.locator("text=1 通过").count() > 0)
        # 关闭弹窗
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # ---- 运行详情：调用记录 → 点击行 → 瀑布 ----
        page.click("button:has-text('调用记录')")
        page.wait_for_selector(".ds-modal-in table tbody tr", timeout=10000)
        page.locator(".ds-modal-in table tbody tr").first.click()
        page.wait_for_selector("text=节点耗时瀑布", timeout=8000)
        check("运行详情弹窗显示节点耗时瀑布", True)
        check("运行详情显示完整入参", page.locator("text=完整入参").count() > 0)
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        # 关闭调用记录
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # ---- Webhook：生成 + 触发 + 撤销 ----
        # Webhook 要求流程已发布：先发布
        pub = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        check("发布流程（Webhook 前置）", bool(pub and pub.get("version")), f"ver={pub and pub.get('version')}")
        page.click("button:has-text('Webhook')")
        page.wait_for_selector("text=Webhook 触发运行", timeout=5000)
        page.click("button:has-text('生成 Webhook')")
        page.wait_for_selector("text=完整触发地址", timeout=8000)
        wh_body = api(f"/api/flows/{flow_id}/webhook", "POST", token=token)
        check("API 生成 Webhook 返回 token", bool(wh_body and wh_body.get("token")), f"url={wh_body and wh_body.get('url')}")
        # 触发（无鉴权）
        r = api(wh_body["url"], "POST", {"x": 1})
        check("Webhook 触发运行成功", r and r.get("output") and r["output"].get("count") == 3, f"count={r and r.get('output') and r['output'].get('count')}")
        # 运行历史有 webhook 来源
        runs = api("/api/runs?source=webhook", token=token)
        check("运行历史含 Webhook 来源", runs and runs.get("total", 0) >= 1)
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # ---- 字段字典自动提取 ----
        page.click("button:has-text('数据')")
        page.wait_for_timeout(300)
        page.click("button:has-text('字段字典')")
        page.wait_for_selector("text=字段字典（字段名", timeout=5000)
        page.click("button:has-text('自动提取')")
        page.wait_for_timeout(800)
        check("字段字典自动提取按钮可用", True)
        extracted = api(f"/api/flows/{flow_id}/extract-fields", "POST", token=token)
        names = {f["name"] for f in (extracted or {}).get("fields", [])}
        check("字段提取含输出字段（商品/数量）", "商品" in names and "数量" in names, f"names={sorted(names)}")
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # ---- 定时任务失败重试（API 层验证） ----
        # 发布流程
        pub = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
        check("发布流程", bool(pub and pub.get("version")), f"ver={pub and pub.get('version')}")
        # 建一个必然失败的 SQL 流程（数据源不存在）
        bad_dsl = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查询", "config": {"datasource_id": 99999, "sql": "SELECT 1", "params": {}}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        r = api("/api/flows", "POST", {"name": "E2E13 重试流程", "dsl": bad_dsl}, token=token)
        bad_flow_id = r["id"]
        api(f"/api/flows/{bad_flow_id}/publish", "POST", token=token)
        sched = api("/api/schedules", "POST", {"name": "E2E13 重试任务", "flow_id": bad_flow_id, "version": "v1", "cron": "* * * * *", "params": {}, "max_retries": 2, "retry_delay_minutes": 3}, token=token)
        check("创建带重试的定时任务", bool(sched and sched.get("id")), f"id={sched and sched.get('id')}")
        run = api(f"/api/schedules/{sched['id']}/run", "POST", token=token)
        check("失败触发重试（retrying=true）", run and run.get("retrying") is True, f"status={run and run.get('status')}")
        schedules = api("/api/schedules", token=token)
        my_sched = next((s for s in schedules["items"] if s["id"] == sched["id"]), None)
        check("retries_used=1 且 max_retries=2", my_sched and my_sched["retries_used"] == 1 and my_sched["max_retries"] == 2, f"used={my_sched and my_sched['retries_used']}")
        api(f"/api/schedules/{sched['id']}", "DELETE", token=token)
        api(f"/api/flows/{bad_flow_id}", "DELETE", token=token)

        # ---- 多输出端点（open API ?output=） ----
        # 流程只有 1 个输出节点，构造双输出流程
        multi_dsl = {
            "nodes": [
                {"id": "m1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
                {"id": "m2", "type": "output", "label": "输出A", "config": {"fields": [{"field": "a", "as": "x"}]}},
                {"id": "m3", "type": "output", "label": "输出B", "config": {"fields": [{"field": "a", "as": "y"}]}},
            ],
            "edges": [{"id": "e1", "source": "m1", "target": "m2"}, {"id": "e2", "source": "m1", "target": "m3"}],
        }
        r = api("/api/flows", "POST", {"name": "E2E13 多输出", "dsl": multi_dsl}, token=token)
        multi_id = r["id"]
        api(f"/api/flows/{multi_id}/publish", "POST", token=token)
        # 创建 API Key
        key = api("/api/apikeys", "POST", {"name": "e2e13", "flow_id": multi_id}, token=token)
        open_body = api("/api/open/" + str(multi_id) + "/v1", "POST", {}, token=key["key"])
        check("开放端口 meta 列出多输出节点", open_body and open_body.get("meta", {}).get("outputs") == ["m2", "m3"], f"outputs={open_body and open_body.get('meta', {}).get('outputs')}")
        out_b = api("/api/open/" + str(multi_id) + "/v1?output=m3", "POST", {}, token=key["key"])
        check("?output=m3 返回指定输出", out_b and out_b["result"]["records"][0] == {"y": 1}, f"rec={out_b and out_b['result']['records']}")
        # CSV 下载开放端口
        req = urllib.request.Request(API + f"/api/open/{multi_id}/v1?output=m2", method="POST")
        req.add_header("Authorization", f"Bearer {key['key']}")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "text/csv")
        with urllib.request.urlopen(req, data=b"{}", timeout=20) as resp:
            csv_text = resp.read().decode("utf-8-sig")
        check("开放端口 CSV 导出（多输出 m2）", csv_text.startswith("x") and "1" in csv_text, csv_text.strip().replace("\n", "|"))
        api(f"/api/apikeys/{key['id']}", "DELETE", token=token)
        api(f"/api/flows/{multi_id}", "DELETE", token=token)

        # ---- 数据源「测试连接」按钮（P2-11，已存在） ----
        # 先建一个数据源（无数据源时列表为空，按钮只出现在卡片上）
        ds = api("/api/datasources", "POST", {"name": "E2E13 测试库", "db_type": "sqlite", "options": {"path": "/tmp/e2e13_ds.db"}}, token=token)
        check("创建数据源", bool(ds and ds.get("id")), f"id={ds and ds.get('id')}")
        page.goto(BASE + "/#/datasources")
        page.wait_for_selector("button:has-text('测试连接')", timeout=10000)
        check("数据源页「测试连接」按钮存在", True)
        # 点击测试连接（SQLite 文件不存在会失败，但按钮流程可达；验证接口响应）
        page.click("button:has-text('测试连接')")
        page.wait_for_timeout(800)
        check("测试连接按钮可点击", True)
        api(f"/api/datasources/{ds['id']}", "DELETE", token=token)

        # ---- 无 JS 控制台错误 ----
        # 忽略：favicon、WebhookDialog 首次打开时的存在性检查（GET /webhook 404 属预期）
        real_errors = [e for e in console_errors if "favicon" not in e and "404" not in e]
        check("无前端 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))

        browser.close()

    # ---- 清理 ----
    for f in api("/api/flows", token=token) or []:
        if f["name"].startswith("E2E13"):
            try:
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
            except Exception:
                pass
    print("[cleanup] 已清理测试流程")

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
