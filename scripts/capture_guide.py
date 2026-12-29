"""用临时演示库录制原表定位、批量修正与指南。只访问脚本创建的本机服务。"""
from __future__ import annotations

import argparse
import logging
import re
import secrets
import tempfile
from pathlib import Path

import httpx
from playwright.sync_api import Page, sync_playwright

from capture_showcase import DESKTOP, MOBILE, ROOT, fit_canvas, import_story, login, preview, shoot

EXAMPLES = ROOT / "examples" / "quickstart"


def cost_flow(origin: str, password: str) -> int:
    """使用公开零销量订单和本次上传返回的真实版本。"""
    with httpx.Client(base_url=origin, trust_env=False) as api:
        def post(path, data):
            response = api.post(path, json=data)
            response.raise_for_status()
            return response.json()

        token = post("/api/auth/login", {"username": "demo", "password": password})["access_token"]
        api.headers.update({"Authorization": f"Bearer {token}"})
        csv = EXAMPLES / "store-orders-zero.csv"
        result = api.post("/api/files", files={"file": (csv.name, csv.read_bytes(), "text/csv")})
        result.raise_for_status()
        file_id = result.json()["id"]
        meta = post(f"/api/files/{file_id}/prepare", {})
        columns = [
            {"index": i, "source": field, "target": target, "kind": "number" if i == 2 else "text"}
            for i, (field, target) in enumerate(zip(meta["headers"], ["门店", "品名", "销量"]))
        ]
        source = {
            "file_id": file_id, "filename": csv.name, "sheet": meta["sheet"],
            "has_header": True, "encoding": "auto",
            "import_spec": {"mode": "custom", "columns": columns, "fixes": [], "revision": meta["revision"]},
        }
        steps = [
            ("orders", "excel_source", "文件数据", source),
            ("sort", "transform", "按销量升序", {"operation": "sort", "sort_by": [{"field": "销量", "order": "asc"}]}),
            ("cost", "transform", "计算单件成本", {"operation": "compute", "expressions": [{"as": "单件成本", "expr": "120 / 销量"}]}),
            ("result", "output", "输出结果", {"fields": []}),
        ]
        nodes = [
            {"id": key, "label": title, "type": kind, "config": config,
             "position": {"x": 60 + 262 * i, "y": 135}}
            for i, (key, kind, title, config) in enumerate(steps)
        ]
        edges = [
            {"id": a["id"] + "-" + b["id"], "source": a["id"], "target": b["id"]}
            for a, b in zip(nodes, nodes[1:])
        ]
        return post("/api/flows", {
            "name": "门店订单 · 单件成本", "dsl": {"nodes": nodes, "edges": edges},
        })["id"]


def capture_dialog(page, dialog, name, out):
    """只截取原生操作窗口，适合文档正文宽度。"""
    page.mouse.move(5, 5)
    page.wait_for_timeout(550)
    page.evaluate("document.fonts.ready")
    dialog.screenshot(path=out / (name + ".png"), animations="disabled", caret="hide")
    print(name, flush=True)


def guide_steps(page: Page, origin: str, out: Path):
    """文档使用读者拿到的 CSV，聚焦对话框。图册实录仍用包含两张工作表的 Excel。"""
    out.mkdir(parents=True, exist_ok=True)
    page.goto(origin + "/#/dashboard")
    page.get_by_role("button", name="导入 Excel / CSV").first.click()
    modal = page.get_by_role("dialog", name="从表格创建流程")
    footer = modal.locator("footer")
    modal.get_by_label("选择本机表格").set_input_files(EXAMPLES / "store-orders.csv")
    modal.get_by_role("button", name="销售汇总").wait_for()
    capture_dialog(page, modal, "import-sheet", out)
    footer.get_by_text("映射字段").click()
    capture_dialog(page, modal, "import-mapping", out)
    footer.get_by_text("预览数据").click()
    modal.get_by_label("第 4 行 件数的修正值").fill("60")
    capture_dialog(page, modal, "import-fix", out)
    footer.get_by_text("应用修正").click()
    modal.get_by_label("流程名称").fill("青禾门店 · 商品销售汇总")
    capture_dialog(page, modal, "import-preview", out)
    modal.get_by_role("button", name="关闭", exact=True).click()


def batch_story(page: Page, origin: str, out: Path):
    page.goto(origin + "/#/dashboard")
    page.get_by_role("button", name="导入 Excel / CSV").first.click()
    modal = page.get_by_role("dialog", name="从表格创建流程")
    footer = modal.locator("footer")
    modal.get_by_label("选择本机表格").set_input_files(EXAMPLES / "store-orders-issues.csv")
    modal.get_by_role("button", name="销售汇总").wait_for()
    footer.get_by_text("映射字段").click()
    footer.get_by_text("预览数据").click()
    batch = modal.get_by_role("button", name="批量修正", exact=True)
    batch.wait_for()
    capture_dialog(page, modal, "batch-list", out)
    batch.click()
    modal.get_by_role("checkbox", name="指定原值").check()
    modal.get_by_role("textbox", name="指定原值").fill("未标价")
    modal.get_by_label("修正为", exact=True).fill("3.5")
    footer.get_by_text("预览修正").click()
    confirm = footer.get_by_role("button", name=re.compile("^确认修正"))
    confirm.wait_for()
    capture_dialog(page, modal, "batch-review", out)
    confirm.click()
    modal.get_by_text("撤销批量", exact=True).wait_for()
    capture_dialog(page, modal, "batch-applied", out)
    modal.get_by_role("button", name="关闭", exact=True).click()


def repair_story(page: Page, origin: str, flow_id: int, out: Path):
    page.goto(f"{origin}/#/flows/{flow_id}")
    panel = page.get_by_test_id("debug-panel")
    start = page.get_by_test_id("run-debug")
    start.wait_for()
    fit_canvas(page)
    page.locator('.react-flow__node[data-id="cost"]').click()
    shoot(page, "editor-params", out, 1150)
    start.click()
    source = panel.get_by_role("button", name=re.compile("^查看原表"))
    source.wait_for()
    fit_canvas(page)
    shoot(page, "error-location", out, 2600)
    source.click()
    modal = page.get_by_role("dialog", name="定位原表")
    entry = modal.get_by_label("第 4 行 件数的修正值")
    entry.click()
    page.wait_for_timeout(900)
    entry.press_sequentially("60", delay=230)
    shoot(page, "error-recovery", out, 1250)
    panels = out / "panels"
    panels.mkdir(exist_ok=True)
    capture_dialog(page, modal, "error-recovery", panels)
    footer = modal.locator("footer")
    footer.get_by_text("应用修正").click()
    apply = footer.get_by_text("应用到节点")
    apply.wait_for()
    page.wait_for_timeout(950)
    apply.click()
    modal.wait_for(state="hidden")
    page.wait_for_timeout(850)
    start.click()
    panel.get_by_role("button", name="节点对照", exact=True).wait_for()
    page.wait_for_timeout(1000)
    fit_canvas(page)
    shoot(page, "error-result", out, 1950)
    panel.get_by_role("button", name="收起试运行结果", exact=True).click()
    page.locator('.react-flow__node[data-id="cost"]').click()
    views = page.get_by_role("group", name="节点视图")
    views.get_by_role("button", name="输出", exact=True).click()
    fit_canvas(page)
    shoot(page, "editor-output", out, 1700)


def history(page, origin, out):
    page.goto(f"{origin}/#/monitor")
    page.get_by_test_id("recent-runs").get_by_text("门店订单 · 单件成本", exact=True).last.click()
    issue = page.get_by_test_id("node-output-cost")
    issue.locator("summary").click()
    issue.scroll_into_view_if_needed()
    shoot(page, "run-location", out, 900)


def guide_screens(page, out):
    page.goto((ROOT / "frontend/public/guide/index.html").as_uri())
    shoot(page, "guide", out)
    page.get_by_role("button", name="搜索文档").click()
    page.get_by_role("searchbox").fill("原表")
    shoot(page, "guide-search", out)
    page.keyboard.press("Escape")
    page.get_by_role("link", name="从报错定位原表", exact=True).first.click()
    page.get_by_role("button", name="切换到深色").click()
    shoot(page, "guide-trace", out)
    page.set_viewport_size(MOBILE)
    shoot(page, "mobile-guide", out)
    page.set_viewport_size(DESKTOP)
    page.goto((ROOT / "website/index.html").as_uri())
    page.locator('#demo button[data-product="苹果"]').click()
    shoot(page, "showcase", out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".build.local" / "guide-product")
    parser.add_argument("--scenes", nargs="+", choices=["first", "batch", "repair", "history", "guide"],
                        default=["first", "batch", "repair", "history", "guide"])
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    view = dict(viewport=DESKTOP, device_scale_factor=1.5, locale="zh-CN", timezone_id="Asia/Shanghai")
    password = secrets.token_urlsafe(18) + "aB1!"
    with tempfile.TemporaryDirectory(prefix="datasail-guide-") as folder, sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-proxy-server"])
        try:
            if set(args.scenes) - {"guide"}:
                with preview(Path(folder), password) as origin:
                    studio = browser.new_context(**view)
                    page = studio.new_page()
                    page.set_default_timeout(12000)
                    password = login(page, origin, password, out)
                    if "first" in args.scenes:
                        page.wait_for_timeout(2400)  # 等登录提示收起，保留空白工作台全貌。
                        import_story(page, origin, out)
                        page.get_by_role("button", name="关闭节点对照").click()
                        guide_steps(page, origin, out / "panels")
                    if "batch" in args.scenes:
                        batch_story(page, origin, out)
                    if set(args.scenes) & {"repair", "history"}:
                        flow = cost_flow(origin, password)
                        clip = browser.new_context(
                            **view, storage_state=studio.storage_state(),
                            record_video_dir=folder, record_video_size=DESKTOP,
                        )
                        frame = clip.new_page()
                        frame.set_default_timeout(12000)
                        try:
                            repair_story(frame, origin, flow, out)
                        finally:
                            clip.close()
                        frame.video.save_as(out / "datasail-repair.webm")
                        if "history" in args.scenes:
                            history(page, origin, out)
                    studio.close()
            if "guide" in args.scenes:
                page = browser.new_page(**view, color_scheme="light")
                guide_screens(page, out)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
