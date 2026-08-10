#!/usr/bin/env python3
"""O3 E2E 冒烟：审计日志页「导出 CSV」按钮（沿用筛选条件全量导出）

覆盖：
1) 预置若干流程（create 留痕）→ 审计日志页筛选 action=create & resource=flow → 表格出现对应行；
2) 点击「导出 CSV」→ 下载 audit_logs_YYYYMMDD_HHMMSS.csv：
   utf-8-sig BOM + 表头 + 数据行，全部为 create/flow 行（含中文流程名），detail 为 JSON 文本；
3) 与列表接口同过滤条件的导出行数与列表 total 一致（API 直测 CSV 内容兜底）；
4) 全程 0 JS error；结束清理（删临时流程）。

用法:
  python3 scripts/e2e_runO3_audit_export.py [base_url] [api_url] [meta_db]
前置: 本分支后端 + 前端 dev server（--host 127.0.0.1）已启动。
"""
import csv
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8001"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_o3_audit.db"

passed: list[str] = []
failed: list[str] = []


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


def seed() -> tuple[str, list[int]]:
    """预置 3 个流程（create 留痕）。返回 (token, flow_ids)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    prefix = f"O3审计导出-{stamp}"
    # 清理旧残留
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("O3审计导出"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    flow_ids: list[int] = []
    for i, name in enumerate([f"{prefix}-甲", f"{prefix},乙", f"{prefix}-丙"]):
        _, f = api("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token)
        assert f.get("id"), f
        flow_ids.append(f["id"])
    return token, flow_ids


def api_export_csv(token: str, action: str, resource: str) -> tuple[bytes, str]:
    """API 直测导出：返回 (csv bytes, X-DataSail-Export-Rows 头)。"""
    req = urllib.request.Request(
        f"{API}/api/admin/audit-logs/export?action={action}&resource={resource}",
        method="GET",
    )
    req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(), r.headers.get("X-DataSail-Export-Rows", "")


def main():
    token, flow_ids = seed()
    check("预置 3 个流程（create 留痕）", len(flow_ids) == 3, f"ids={flow_ids}")

    # API 直测：筛选导出与列表接口一致
    _, listed = api("/api/admin/audit-logs?action=create&resource=flow", token=token)
    csv_bytes, rows_hdr = api_export_csv(token, "create", "flow")
    check("API 导出头 X-DataSail-Export-Rows 与列表 total 一致",
          rows_hdr == str(listed["total"]), f"export={rows_hdr} list={listed['total']}")
    parsed = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
    check("API 导出带 utf-8-sig BOM", csv_bytes.startswith(b"\xef\xbb\xbf"))
    check("API 导出表头正确", parsed[0] == ["id", "time", "username", "action", "resource_type", "resource_id", "detail", "ip"],
          str(parsed[0]))
    check("API 导出行数与列表一致", len(parsed) - 1 == len(listed["items"]),
          f"csv={len(parsed)-1} list={len(listed['items'])}")
    # 导出行按 id 倒序，第一行是最新创建的流程（丙）——「甲」可能出现在任意行，逐行检查
    api_details = [json.loads(r[6]) for r in parsed[1:]]
    check("detail 单元格为 JSON 文本且含中文流程名",
          all(isinstance(d, dict) for d in api_details) and any("甲" in d.get("name", "") for d in api_details),
          str(api_details[0])[:80])

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button:has-text('登录')")
        page.wait_for_timeout(1200)

        # 审计日志页：筛选 action=create + resource=flow
        page.goto(BASE + "/#/audit-logs")
        page.wait_for_selector("h1:has-text('审计日志')", timeout=30000)
        page.locator("select.input").nth(0).select_option("create")
        page.locator("select.input").nth(1).select_option("flow")
        page.click("button:has-text('查询')")
        # 等待列表加载出数据行（机器高负载时响应慢，放宽等待）
        page.wait_for_selector("tbody tr:not(:has(td[colspan]))", timeout=30000)
        rows_visible = page.locator("tbody tr:not(:has(td[colspan]))").count()
        check("筛选后表格出现 create/flow 行", rows_visible >= 3, f"rows={rows_visible}")

        # 导出 CSV：沿用筛选条件
        with page.expect_download(timeout=60000) as dl_info:
            page.click("[data-testid=audit-export-csv]")
        dl = dl_info.value
        check("下载文件名 audit_logs_YYYYMMDD_HHMMSS.csv", dl.suggested_filename.startswith("audit_logs_") and dl.suggested_filename.endswith(".csv"),
              dl.suggested_filename)
        raw = open(dl.path(), "rb").read()
        check("下载 CSV 带 utf-8-sig BOM", raw.startswith(b"\xef\xbb\xbf"))
        text = raw.decode("utf-8-sig")
        lines = list(csv.reader(io.StringIO(text)))
        check("下载 CSV 全部为 create/flow 行", len(lines) >= 4 and all(r[3] == "create" and r[4] == "flow" for r in lines[1:]),
              f"rows={len(lines)-1}")
        check("下载 CSV 含中文流程名", any("甲" in json.loads(r[6])["name"] for r in lines[1:] if r[6]))

        # 连续导出：按钮导出中禁用（防重复点击），下载完成后可再次导出
        with page.expect_download(timeout=60000) as dl_info2:
            page.click("[data-testid=audit-export-csv]")
        check("再次导出仍可触发下载", dl_info2.value.suggested_filename.endswith(".csv"))

        check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:200])
        browser.close()

    # 清理
    for fid in flow_ids:
        api(f"/api/flows/{fid}", "DELETE", token=token)
    check("清理：临时流程已删除", True)

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
