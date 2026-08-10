#!/usr/bin/env python3
"""M3 E2E 冒烟：画布导出图片（SVG + PNG）

覆盖：
1) 预置示例流程（start + SQL 源 + 窗口函数 + 条件分支是/否 + 输出×2 + 便签 + 分组）
   → 编辑器点「导出图片」→ 同时下载 .svg 与 .png；
2) SVG 内容校验：全部节点标签 / 便签文本 / 分组标题 / 是/否 连线标签 / 箭头 marker / viewBox 含全部节点；
3) PNG 校验：PNG 魔数 + IHDR 尺寸（2x 缩放），并另存供人工/vision 检查；
4) 空画布：导出图片按钮禁用；
5) 超 200 节点：弹「导出大流程图？」确认框 → 继续导出仍成功；
6) 全程 0 JS error；结束清理（删临时流程）。

用法:
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runM3_export_img.py [base_url] [api_url]
前置: 本分支后端（含前端代理）+ 前端 dev server 已启动。
"""
import json
import struct
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5288"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8011"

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


def make_flow(name: str, dsl: dict, token: str) -> int:
    _, f = api("/api/flows", "POST", {"name": name, "description": "", "dsl": dsl}, token)
    return f["id"]


def sample_dsl() -> dict:
    """示例流程：SQL 源 + 窗口函数 + 条件分支（是/否 双出边）+ 输出×2 + 便签 + 分组。"""
    nodes = [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 40, "y": 160}},
        {
            "id": "n2",
            "type": "sql_source",
            "label": "取订单数据",
            "config": {"datasource_id": None, "sql": "SELECT id, name, amount FROM orders WHERE amount > 100", "timeout": 30, "max_rows": 50000},
            "position": {"x": 300, "y": 140},
        },
        {
            "id": "n3",
            "type": "window",
            "label": "按地区编号",
            "config": {"function": "row_number", "partition_by": ["region"], "order_by": [{"field": "amount", "direction": "desc"}], "alias": "rn"},
            "position": {"x": 560, "y": 160},
        },
        {"id": "n4", "type": "branch", "label": "大额判断", "config": {"condition": "amount > 100"}, "position": {"x": 820, "y": 160}},
        {"id": "n5", "type": "output", "label": "大额输出", "config": {"fields": []}, "position": {"x": 1080, "y": 60}},
        {"id": "n6", "type": "output", "label": "普通输出", "config": {"fields": []}, "position": {"x": 1080, "y": 260}},
        {
            "id": "n7",
            "type": "note",
            "label": "便签",
            "config": {"text": "备查：月度汇总口径\n调整中，勿删", "color": "pink", "font_size": "md"},
            "position": {"x": 1080, "y": 380},
        },
    ]
    edges = [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n2", "target": "n3"},
        {"id": "e3", "source": "n3", "target": "n4"},
        {"id": "e4", "source": "n4", "target": "n5", "condition": True},
        {"id": "e5", "source": "n4", "target": "n6", "condition": False},
    ]
    return {
        "nodes": nodes,
        "edges": edges,
        "groups": [{"id": "g1", "label": "加工层", "color": "#3b82f6", "node_ids": ["n3", "n4"]}],
    }


def big_dsl(n: int) -> dict:
    nodes = [
        {"id": f"b{i}", "type": "constant", "label": f"节点{i}", "config": {"fields": [], "rows": []}, "position": {"x": 40 + (i % 14) * 240, "y": 60 + (i // 14) * 160}}
        for i in range(n)
    ]
    edges = [{"id": f"be{i}", "source": f"b{i}", "target": f"b{i + 1}"} for i in range(n - 1)]
    return {"nodes": nodes, "edges": edges}


def main():
    stamp = str(int(time.time()))
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]

    # 清理旧残留
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("M3导出图片冒烟"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)

    flow_id = make_flow(f"M3导出图片冒烟-{stamp}", sample_dsl(), token)
    empty_id = make_flow(f"M3导出图片冒烟空-{stamp}", {"nodes": [], "edges": []}, token)
    big_id = make_flow(f"M3导出图片冒烟大-{stamp}", big_dsl(201), token)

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
        # F8 合并后登录默认落工作台 /dashboard：先等登录态落地，再直达流程页
        page.wait_for_url("**/#/dashboard", timeout=10000)

        # ---------- 1. 示例流程：导出图片 → SVG + PNG ----------
        page.goto(f"{BASE}/#/flows/{flow_id}")
        page.wait_for_selector(".react-flow", timeout=20000)
        page.wait_for_selector("text=取订单数据", timeout=15000)
        check("编辑器加载示例流程", True)
        # 切到「文件」功能区
        page.click("button:has-text('文件')")
        export_btn = page.locator("button:has-text('导出图片')")
        export_btn.wait_for(timeout=5000)
        check("文件功能区出现「导出图片」按钮", export_btn.is_visible())
        check("非空画布按钮可用", export_btn.is_enabled())

        downloads: list = []
        page.on("download", lambda d: downloads.append(d))
        export_btn.click()
        # 等 SVG + PNG 两个下载
        deadline = time.time() + 20
        while time.time() < deadline and len(downloads) < 2:
            page.wait_for_timeout(300)
        check("同时下载 .svg 与 .png", len(downloads) == 2, ", ".join(d.suggested_filename for d in downloads))

        names = sorted(d.suggested_filename for d in downloads)
        check("文件名 {流程}_流程图.svg/.png", names == [f"M3导出图片冒烟-{stamp}_流程图.png", f"M3导出图片冒烟-{stamp}_流程图.svg"], str(names))
        svg_path = next(d.path() for d in downloads if d.suggested_filename.endswith(".svg"))
        png_path = next(d.path() for d in downloads if d.suggested_filename.endswith(".png"))
        svg = open(svg_path, encoding="utf-8").read()

        # ---------- 2. SVG 内容校验 ----------
        check("SVG 无 <script>", "<script" not in svg.lower())
        check("SVG 根含 xmlns+viewBox+宽高", 'xmlns="http://www.w3.org/2000/svg"' in svg and "viewBox=" in svg and 'width="' in svg and 'height="' in svg)
        for label in ["取订单数据", "按地区编号", "大额判断", "大额输出", "普通输出", "开始"]:
            check(f"SVG 含节点标签「{label}」", label in svg)
        check("SVG 含便签文本", "备查：月度汇总口径" in svg and "调整中，勿删" in svg)
        check("SVG 含分组标题「加工层」", "加工层" in svg)
        check("SVG 含是/否连线标签", ">是<" in svg and ">否<" in svg)
        check("SVG 含箭头 marker", 'marker id="ds-arrow"' in svg and 'marker-end="url(#ds-arrow-yes)"' in svg and 'marker-end="url(#ds-arrow-no)"' in svg)
        check("SVG 含标题与版本水印", "未命名流程" not in svg and "DataSail" in svg)
        check("SVG 含数据源摘要", "数据源 #" in svg or "未选择数据源" in svg)
        # viewBox 需覆盖全部节点（最右节点 x=1080 宽 190 → 右缘 1270 + 留白 48）
        vb = [float(v) for v in svg.split('viewBox="')[1].split('"')[0].split()]
        check("viewBox 覆盖全部节点与分组", vb[2] >= 1270 + 48 and vb[3] >= 60 + 76 + 92, str(vb))

        # ---------- 3. PNG 校验 ----------
        raw = open(png_path, "rb").read()
        check("PNG 魔数", raw[:8] == b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", raw[16:24])
        check("PNG 尺寸为 SVG 2 倍", w == int(vb[2]) * 2 and h == int(vb[3]) * 2, f"{w}x{h}")

        # 另存 PNG 供 vision 人工检查
        import os
        os.makedirs("/tmp/m3_export", exist_ok=True)
        out_png = f"/tmp/m3_export/sample_flow.png"
        open(out_png, "wb").write(raw)
        open("/tmp/m3_export/sample_flow.svg", "w", encoding="utf-8").write(svg)

        # ---------- 4. 空画布：按钮禁用 ----------
        page.goto(f"{BASE}/#/flows/{empty_id}")
        page.wait_for_timeout(2500)
        page.click("button:has-text('文件')")
        empty_btn = page.locator("button:has-text('导出图片')")
        empty_btn.wait_for(timeout=5000)
        check("空画布「导出图片」禁用", empty_btn.is_disabled())

        # ---------- 5. 超 200 节点：确认框提示仍允许 ----------
        page.goto(f"{BASE}/#/flows/{big_id}")
        page.wait_for_timeout(4000)
        page.click("button:has-text('文件')")
        big_btn = page.locator("button:has-text('导出图片')")
        big_btn.wait_for(timeout=5000)
        check("201 节点按钮可用", big_btn.is_enabled())
        big_btn.click()
        page.wait_for_selector("text=导出大流程图？", timeout=8000)
        check("弹「导出大流程图？」确认框", True)
        before = len(downloads)
        page.click("button:has-text('继续导出')")
        deadline = time.time() + 30
        while time.time() < deadline and len(downloads) < before + 2:
            page.wait_for_timeout(300)
        check("确认后仍导出 svg+png", len(downloads) >= before + 2, f"got {len(downloads) - before}")

        check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:200])
        browser.close()

    # 清理
    for fid in (flow_id, empty_id, big_id):
        api(f"/api/flows/{fid}", "DELETE", token=token)

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
