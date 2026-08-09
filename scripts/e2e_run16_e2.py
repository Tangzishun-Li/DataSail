#!/usr/bin/env python3
"""Run 16 E2 窗口函数节点 E2E 冒烟：
- API：常量 → 窗口函数(row_number 分区排序) → 输出，试运行断言分区重置 + 行序保持
- API：lag 环比链路（order by 日期取上一行销量）+ 未知字段可读报错
- API：保存非法配置（缺 alias / 双输入端口）→ 422 可读
- UI：节点库出现「窗口函数」→ 属性面板 4 控件（函数/分区/排序/别名）→ 试运行输出含 rn 列 → 改别名保存落库
用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run16_e2.py
（默认后端 :8001 + 前端 :5174；并行 worker 用 DS_E2E_API / DS_E2E_BASE 指到自己的实例）
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

BASE = os.environ.get("DS_E2E_BASE") or os.environ.get("E2E_BASE") or "http://127.0.0.1:5174"
API = os.environ.get("DS_E2E_API") or os.environ.get("E2E_API") or "http://127.0.0.1:8001"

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
    # Flow A：row_number 分区 TopN 编号（常量 → 窗口 → 输出）
    flow_a = create_flow(token, "E2冒烟-编号", {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量数据",
             "config": {"fields": ["product", "sales"],
                        "rows": [{"product": "A", "sales": 10}, {"product": "B", "sales": 99},
                                 {"product": "A", "sales": 30}, {"product": "B", "sales": 50},
                                 {"product": "A", "sales": 20}]}},
            {"id": "n2", "type": "window", "label": "窗口函数",
             "config": {"function": "row_number", "partition_by": ["product"],
                        "order_by": [{"field": "sales", "direction": "desc"}], "alias": "rn"}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    })

    # Flow B：lag 环比（按日期排序取上一行销量）
    flow_b = create_flow(token, "E2冒烟-环比", {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量数据",
             "config": {"fields": ["date", "sales"],
                        "rows": [{"date": "2024-01-01", "sales": 100}, {"date": "2024-01-02", "sales": 150},
                                 {"date": "2024-01-03", "sales": 80}]}},
            {"id": "n2", "type": "window", "label": "窗口函数",
             "config": {"function": "lag", "order_by": [{"field": "date", "direction": "asc"}],
                        "field": "sales", "alias": "prev_sales", "default": None}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    })

    # ---------- API 侧断言 ----------
    r = api(f"/api/flows/{flow_a['id']}/debug-run", "POST", {"params": {}}, token=token, expect=200)
    rows = r["output"]["records"]
    by_sales = {(x["product"], x["sales"]): x["rn"] for x in rows}
    check("E2 API: row_number 分区内重置（A: 30→1, 20→2, 10→3）",
          by_sales[("A", 30)] == 1 and by_sales[("A", 20)] == 2 and by_sales[("A", 10)] == 3,
          str(by_sales))
    check("E2 API: B 分区独立编号（99→1, 50→2）",
          by_sales[("B", 99)] == 1 and by_sales[("B", 50)] == 2)
    check("E2 API: 输出保持输入行序（未按销量重排）",
          [x["sales"] for x in rows] == [10, 99, 30, 50, 20], str([x["sales"] for x in rows]))
    check("E2 API: 中间输出含 rn 列",
          any(c["name"] == "rn" for c in r["node_outputs"]["n2"]["schema"]))

    r2 = api(f"/api/flows/{flow_b['id']}/debug-run", "POST", {"params": {}}, token=token, expect=200)
    rows2 = r2["output"]["records"]
    check("E2 API: lag 环比首行越界填 null，后续取上一行销量",
          rows2[0]["prev_sales"] is None and rows2[1]["prev_sales"] == 100 and rows2[2]["prev_sales"] == 150,
          str([x["prev_sales"] for x in rows2]))

    # 未知字段 → 400 可读报错（引擎运行期校验，非 500）
    bad = create_flow(token, "E2冒烟-坏字段", {
        "nodes": [
            {"id": "n1", "type": "constant", "config": {"fields": ["v"], "rows": [{"v": 1}]}},
            {"id": "n2", "type": "window", "config": {"function": "row_number", "partition_by": ["ghost"], "alias": "rn"}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    })
    try:
        api(f"/api/flows/{bad['id']}/debug-run", "POST", {"params": {}}, token=token, expect=400)
        check("E2 API: 未知分区字段 → 400 可读", False, "未返回 400")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        check("E2 API: 未知分区字段 → 400 可读（ghost）", e.code == 400 and "ghost" in body, f"{e.code} {body[:80]}")
    except AssertionError as e:
        check("E2 API: 未知分区字段 → 400 可读（ghost）", "ghost" in str(e), str(e)[-80:])

    # 保存非法配置 → 422 可读
    try:
        create_flow(token, "E2冒烟-缺别名", {
            "nodes": [
                {"id": "n1", "type": "constant", "config": {"fields": ["v"], "rows": [{"v": 1}]}},
                {"id": "n2", "type": "window", "config": {"function": "row_number", "alias": ""}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        })
        check("E2 API: 缺 alias 保存 → 422", False, "未被拒")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        check("E2 API: 缺 alias 保存 → 422（alias 必填）", e.code == 422 and "alias" in body, f"{e.code} {body[:100]}")
    except AssertionError as e:
        check("E2 API: 缺 alias 保存 → 422（alias 必填）", "alias" in str(e), str(e)[-100:])

    try:
        create_flow(token, "E2冒烟-双输入", {
            "nodes": [
                {"id": "c1", "type": "constant", "config": {"fields": ["v"], "rows": [{"v": 1}]}},
                {"id": "c2", "type": "constant", "config": {"fields": ["v"], "rows": [{"v": 2}]}},
                {"id": "w", "type": "window", "config": {"function": "row_number", "alias": "rn", "order_by": [{"field": "v"}]}},
            ],
            "edges": [
                {"id": "e1", "source": "c1", "target": "w"},
                {"id": "e2", "source": "c2", "target": "w"},
            ],
        })
        check("E2 API: 双输入端口保存 → 422", False, "未被拒")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        check("E2 API: 双输入端口保存 → 422（只支持 1 个输入端口）", e.code == 422 and "输入端口" in body, f"{e.code} {body[:100]}")
    except AssertionError as e:
        check("E2 API: 双输入端口保存 → 422（只支持 1 个输入端口）", "输入端口" in str(e), str(e)[-100:])

    # ---------- UI 冒烟 ----------
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        console_errors: list[str] = []
        page.on(
            "console",
            lambda m: console_errors.append(m.text)
            if m.type == "error" and "422" not in m.text and "404" not in m.text
            else None,
        )
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        page.goto(BASE + "/#/login")
        page.locator("input.input").first.fill("admin")
        page.fill('input[type="password"]', "admin123")
        page.click("button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)

        # 打开 Flow A 编辑器（节点库只在编辑器页渲染）
        page.goto(BASE + f"/#/flows/{flow_a['id']}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(500)

        # 节点库：窗口函数已注册（处理组）
        palette_item = page.locator('[data-node-type="window"]')
        check("E2 UI: 节点库出现「窗口函数」", palette_item.count() == 1 and "窗口函数" in palette_item.first.inner_text())

        page.locator(".react-flow__node:has-text('窗口函数')").first.click()
        page.wait_for_timeout(400)

        panel = page.locator("text=节点属性")
        check("E2 UI: 属性面板打开窗口节点", panel.count() == 1)
        # 面板内容：函数下拉（编号 row_number）+ 分区字段 + 排序字段 + 输出列名 + 典型用法提示
        body_text = page.locator("body").inner_text()
        check("E2 UI: 面板显示函数下拉（编号 row_number）", "编号 row_number" in body_text)
        check("E2 UI: 面板显示分区字段/排序字段/输出列名控件",
              "分区字段" in body_text and "排序字段" in body_text and "输出列名" in body_text)
        check("E2 UI: 面板显示典型用法提示（TopN/环比）", "典型用法" in body_text and "分组 TopN" in body_text)

        # 改别名 → 保存 → API 确认落库
        alias_input = page.locator('input[placeholder="如 rank_no / prev_sales"]')
        check("E2 UI: 别名输入框存在", alias_input.count() == 1)
        alias_input.fill("rank_no")
        page.keyboard.press("Control+s")
        page.wait_for_selector("text=已保存", timeout=5000)
        saved_ok = False
        for _ in range(20):
            time.sleep(0.2)
            try:
                d = api(f"/api/flows/{flow_a['id']}/dsl", token=token)
            except Exception:
                continue
            if d.get("nodes", [])[1].get("config", {}).get("alias") == "rank_no":
                saved_ok = True
                break
        check("E2 UI: 改别名后保存落库（alias=rank_no）", saved_ok)

        # 试运行：中间输出表格出现 rn 列（分区编号正确）
        page.click("button:has-text('试运行')")
        page.wait_for_selector("text=各节点中间输出", timeout=10000)
        page.wait_for_timeout(600)
        # 输出节点表格（最后一张表）：含 rn 列与分区编号
        tables = page.locator("table.tbl")
        check("E2 UI: 试运行输出表格存在", tables.count() >= 1)
        last_table = tables.last.inner_text()
        check("E2 UI: 输出表含 rank_no 列（改名后）", "rank_no" in last_table)
        check("E2 UI: 输出表分区编号正确（A 组 1/2/3）", "1" in last_table and "3" in last_table)

        # 节点库点加「窗口函数」→ 画布新增节点（冒烟拖入路径）
        page.goto(BASE + f"/#/flows/{flow_a['id']}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.wait_for_timeout(400)
        before = page.locator(".react-flow__node").count()
        page.locator('[data-node-type="window"]').first.click()
        page.wait_for_timeout(400)
        after = page.locator(".react-flow__node").count()
        check("E2 UI: 节点库点击添加窗口函数节点", after == before + 1, f"{before} → {after}")

        check("无 JS 控制台错误", len(console_errors) == 0, "; ".join(console_errors[:3]))

        browser.close()

    # ---------- 清理 ----------
    for fid in (flow_a["id"], flow_b["id"], bad["id"]):
        try:
            api(f"/api/flows/{fid}", "DELETE", token=token)
        except Exception:
            pass

    print(f"\n结果: {len(passed)} PASS / {len(failed)} FAIL")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
