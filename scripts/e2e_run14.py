#!/usr/bin/env python3
<<<<<<< HEAD
"""Run 14 E2E 冒烟：A3 试运行结果面板（截断提示 + 单元格悬浮全文 + 导出 CSV/JSON）

覆盖：500 行 × 13 列大结果集 → 面板默认 8 列 × 20 行 + 「已截断」提示 →
单元格 title 悬浮完整值 → 查看全部（全列 + 200 行/段分段加载）→ 加载更多 →
收起复位 → 导出 CSV（BOM/引号转义/完整行数）→ 导出 JSON（完整记录）→
节点中间输出预览截断提示 → 全程 0 JS 错误。
=======
"""Run 14 E2E 冒烟：数据源编辑（PATCH + 编辑弹窗 + 引用流程提示）

覆盖：数据源卡片「编辑」按钮 → 弹窗预填表单（密码留空提示）→ 改名保存 →
保存后提示引用该数据源的流程 → 卡片展示更新 → 无 JS 错误。
>>>>>>> data/t_7bbfc16d-ui-a1-patch
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run14.py [base_url] [api_url]
"""
import sys
import json
import os
import tempfile
import time
import urllib.request

<<<<<<< HEAD
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8013"
=======
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5179"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8014"
>>>>>>> data/t_7bbfc16d-ui-a1-patch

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
<<<<<<< HEAD
    with urllib.request.urlopen(req, data=data, timeout=30) as r:
=======
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
>>>>>>> data/t_7bbfc16d-ui-a1-patch
        raw = r.read()
        return json.loads(raw) if raw else {}


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

<<<<<<< HEAD
    # 测试数据源（SQLite 空文件）+ 大结果集流程：递归 CTE 生成 500 行 × 13 列
    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_e2e14_{int(time.time())}.db")
    open(tmp_db, "w").close()
    ds_id = api("/api/datasources", "POST",
                {"name": "E2E14 演示库", "db_type": "sqlite", "options": {"path": tmp_db}}, token=token)["id"]

    BIG_SQL = (
        "WITH RECURSIVE seq(n) AS ("
        "SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 500"
        ") SELECT n AS id,"
        " '客户' || n AS customerName,"
        " n * 100.0 AS amount,"
        " '2026-08-' || printf('%02d', (n % 28) + 1) AS orderDate,"
        " CASE n % 3 WHEN 0 THEN '华东' WHEN 1 THEN '华北' ELSE '华南' END AS region,"
        " '备注内容第' || n || '行：这是一段比较长的说明文字，用来验证单元格悬浮时能看到完整内容' AS note,"
        " n * 1.1 AS score,"
        " n % 2 AS flag,"
        " 'SKU-' || (n % 50) AS sku,"
        " n * n AS squared,"
        " '供应商' || (n % 7) AS supplier,"
        " '地址' || n || ', 单元' || (n % 10) AS address,"
        " '值带引号\"' || n AS quoted"
        " FROM seq"
    )
=======
    # 测试数据源（PostgreSQL 类型，展示主机/端口/密码字段；不做真实连接）
    ds = api("/api/datasources", "POST",
             {"name": "E2E14 演示库", "db_type": "postgresql", "host": "10.0.0.9", "port": 5432,
              "database": "e2edb", "username": "e2euser", "password": "E2EPass!1", "options": {}}, token=token)
    DS_ID = ds["id"]

    # 引用该数据源的专用测试流程
>>>>>>> data/t_7bbfc16d-ui-a1-patch
    test_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
<<<<<<< HEAD
             "config": {"datasource_id": ds_id, "sql": BIG_SQL, "params": {}}},
=======
             "config": {"datasource_id": DS_ID, "sql": "SELECT 1 AS id", "params": {}}},
>>>>>>> data/t_7bbfc16d-ui-a1-patch
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
<<<<<<< HEAD
    FLOW_ID = api("/api/flows", "POST",
                  {"name": "E2E A3 大结果集流程", "description": "A3 冒烟备注", "dsl": test_dsl}, token=token)["id"]
    created_ids = [FLOW_ID]
    try:
        # ============ 1. API 层：大结果集完整返回（无服务端截断） ============
        run = api(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)
        records = run.get("output", {}).get("records", [])
        check("API 返回完整 500 行", len(records) == 500, f"{len(records)}")
        check("API 返回 13 字段", len(records[0]) == 13, str(len(records[0])))

        # ============ 2. 前端面板 ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950}, accept_downloads=True)
=======
    created = api("/api/flows", "POST",
                  {"name": "E2E14 引用流程", "description": "", "dsl": test_dsl}, token=token)
    FLOW_ID = created["id"]

    created_ids = [FLOW_ID]
    try:
        # ============ 1. API 层：PATCH 密码留空 = 不变 ============
        r = api(f"/api/datasources/{DS_ID}", "PATCH", {"name": "E2E14 演示库-API改", "password": ""}, token=token)
        check("PATCH 改名成功且不回显密码", r["name"] == "E2E14 演示库-API改" and "password" not in r)
        # 改回原名，供 UI 阶段使用
        api(f"/api/datasources/{DS_ID}", "PATCH", {"name": "E2E14 演示库"}, token=token)

        refs = api(f"/api/datasources/{DS_ID}/flows", token=token)
        check("引用流程接口返回引用它的流程", [f["name"] for f in refs] == ["E2E14 引用流程"], str(refs))

        # ============ 2. UI：编辑弹窗 ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
>>>>>>> data/t_7bbfc16d-ui-a1-patch
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

<<<<<<< HEAD
=======
            # 登录
>>>>>>> data/t_7bbfc16d-ui-a1-patch
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)

<<<<<<< HEAD
            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)

            # 试运行（默认运行功能区）
            page.click("button:has-text('试运行')")
            page.wait_for_selector("text=试运行结果", timeout=15000)

            # 截断提示
            hint = page.locator("text=仅显示前 8 列 · 前 20 行（共 500 行 13 列）")
            check("显示截断提示（8 列 × 20 行，共 500 行 13 列）", hint.count() > 0)

            # 默认只渲染 8 列 × 20 行
            th_count = page.locator("table.tbl thead th").count()
            td_count = page.locator("table.tbl tbody td").count()
            check("默认表头 8 列", th_count == 8, str(th_count))
            check("默认 20 行数据", td_count == 160, str(td_count))

            # 单元格 title 悬浮完整值（note 列第 1 行：完整长文本）
            title = page.locator("table.tbl tbody tr").first.locator("td").nth(5).get_attribute("title")
            check("单元格 title 含完整长文本", bool(title) and "备注内容第1行" in title and len(title) > 30,
                  f"len={len(title) if title else 0}")

            # 查看全部 → 全列 + 分段加载
            page.click("button:has-text('查看全部')")
            page.wait_for_selector("text=已展开全部 13 列 · 已加载 200 / 500 行", timeout=8000)
            check("展开后提示 13 列 · 200/500 行", page.locator("text=已展开全部 13 列 · 已加载 200 / 500 行").count() > 0)
            check("展开后表头全 13 列", page.locator("table.tbl thead th").count() == 13,
                  str(page.locator("table.tbl thead th").count()))
            # 引号字段的 title 原样保留（quoted 列在 8 列截断之外，需展开后可见）
            q = page.locator("table.tbl tbody tr").first.locator("td").nth(12).get_attribute("title")
            check("引号字段 title 保留原值", q == '值带引号"1', str(q))
            more_btn = page.locator("button:has-text('加载更多')")
            check("分段加载按钮出现", more_btn.count() == 1 and "已显示 200 / 500 行" in more_btn.inner_text())

            # 加载更多 → 400 → 500 → 按钮消失
            more_btn.click()
            page.wait_for_selector("button:has-text('已显示 400 / 500 行')", timeout=8000)
            check("加载更多后 400/500", page.locator("button:has-text('已显示 400 / 500 行')").count() > 0)
            page.click("button:has-text('已显示 400 / 500 行')")
            page.wait_for_selector("text=已加载 500 / 500 行", timeout=8000)
            check("全部加载后 500/500", page.locator("text=已加载 500 / 500 行").count() > 0)
            check("全部加载后按钮消失", page.locator("button:has-text('加载更多')").count() == 0)

            # 收起 → 回到预览
            page.click("button:has-text('收起')")
            page.wait_for_selector("text=仅显示前 8 列 · 前 20 行（共 500 行 13 列）", timeout=8000)
            check("收起后回到截断预览", page.locator("text=仅显示前 8 列 · 前 20 行（共 500 行 13 列）").count() > 0)

            # 节点中间输出预览截断提示
            page.locator("details summary", has_text="数据查询").click()
            check("节点预览显示 仅预览前 15 条", page.locator("text=仅预览前 15 条（共 500 条）").count() > 0)

            # ============ 3. 导出 CSV ============
            csv_path = os.path.join(tempfile.gettempdir(), "datasail_e2e14_out.csv")
            with page.expect_download() as dl:
                page.click("button:has-text('导出 CSV')")
            dl.value.save_as(csv_path)
            with open(csv_path, "rb") as f:
                raw = f.read().decode("utf-8")  # 保留 BOM 以便断言
            lines = raw.split("\r\n")
            check("CSV 带 BOM 且 501 行（表头+500）", raw.startswith("\ufeff") and len(lines) == 501, f"{len(lines)}")
            check("CSV 表头 13 字段", len(lines[0].split(",")) == 13, lines[0][:80])
            check("CSV 含逗号字段引号转义", any('"地址1, 单元1"' in ln for ln in lines[:2]),
                  lines[1][:100])
            check("CSV 含引号字段双引号转义", any('"值带引号""1"' in ln for ln in lines[:2]),
                  lines[1][-60:])
            check("CSV 最后一行是第 500 行", lines[500].startswith("500,"), lines[500][:60])

            # ============ 4. 导出 JSON ============
            json_path = os.path.join(tempfile.gettempdir(), "datasail_e2e14_out.json")
            with page.expect_download() as dl:
                page.click("button:has-text('导出 JSON')")
            dl.value.save_as(json_path)
            with open(json_path, "r", encoding="utf-8") as f:
                rows = json.load(f)
            check("JSON 完整 500 条记录", len(rows) == 500, str(len(rows)))
            check("JSON 记录含 13 字段", len(rows[0]) == 13 and rows[0]["id"] == 1 and rows[0]["quoted"] == '值带引号"1',
                  str(rows[0].get("quoted"))[:40])
=======
            # 数据源页：卡片 + 编辑按钮
            page.goto(BASE + "/#/datasources")
            page.wait_for_selector("text=E2E14 演示库", timeout=10000)
            check("数据源卡片展示", page.locator("text=E2E14 演示库").count() >= 1)
            card = page.locator(".card", has_text="E2E14 演示库")
            check("卡片上有「编辑」按钮", card.locator("button:has-text('编辑')").count() == 1)
            check("卡片上有「测试连接」和「删除」", card.locator("button:has-text('测试连接')").count() == 1
                  and card.locator("button:has-text('删除')").count() == 1)

            # 打开编辑弹窗
            card.locator("button:has-text('编辑')").click()
            page.wait_for_selector("text=编辑数据源", timeout=8000)
            check("编辑弹窗标题含数据源名", page.locator("text=编辑数据源「E2E14 演示库」").count() >= 1)
            name_val = page.input_value('input[placeholder="名称（必填）"]')
            check("表单预填名称", name_val == "E2E14 演示库", name_val)
            host_val = page.input_value('input[placeholder="主机"]')
            check("表单预填主机/端口", host_val == "10.0.0.9"
                  and page.input_value('input[placeholder="端口"]') == "5432", host_val)
            check("编辑模式密码留空提示", page.locator('input[placeholder="密码（留空则保持原密码不变）"]').count() == 1)
            check("编辑模式有留空说明文案", page.locator("text=修改连接信息后").count() >= 1)

            # 改名保存 → 提示引用流程
            page.fill('input[placeholder="名称（必填）"]', "E2E14 演示库-改")
            page.click("button[type=submit]")
            page.wait_for_selector("text=已保存", timeout=8000)
            check("保存后提示引用该数据源的流程", page.locator("text=E2E14 引用流程").count() >= 1)
            check("提示文案含流程引用说明", page.locator("text=被 1 个流程引用").count() >= 1)

            # 弹窗关闭、卡片更新
            page.wait_for_selector("text=编辑数据源", state="detached", timeout=8000)
            check("保存后弹窗关闭", page.locator("text=编辑数据源").count() == 0)
            check("卡片展示更新后的名称", page.locator("text=E2E14 演示库-改").count() >= 1)

            # 再次打开编辑：新名称已生效
            page.locator(".card", has_text="E2E14 演示库-改").locator("button:has-text('编辑')").click()
            page.wait_for_selector("text=编辑数据源", timeout=8000)
            check("二次编辑预填新名称", page.input_value('input[placeholder="名称（必填）"]') == "E2E14 演示库-改")
            page.keyboard.press("Escape")
            page.wait_for_selector("text=编辑数据源", state="detached", timeout=8000)

            # 新增入口仍在
            check("「新增数据源」按钮可用", page.locator("button:has-text('新增数据源')").count() == 1)
>>>>>>> data/t_7bbfc16d-ui-a1-patch

            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()
<<<<<<< HEAD

        for f in (tmp_db, csv_path, json_path):
            try:
                os.remove(f)
            except OSError:
                pass
    finally:
=======
    finally:
        # 清理：删除测试流程 + 数据源
>>>>>>> data/t_7bbfc16d-ui-a1-patch
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass
        try:
<<<<<<< HEAD
            api(f"/api/datasources/{ds_id}", "DELETE", token=token)
=======
            api(f"/api/datasources/{DS_ID}", "DELETE", token=token)
>>>>>>> data/t_7bbfc16d-ui-a1-patch
        except Exception:
            pass

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
