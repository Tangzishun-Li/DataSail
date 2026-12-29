"""用临时工作区的虚构门店订单拍摄换表。不会连接开发者现有实例。"""
from __future__ import annotations

import argparse
import csv
import io
import logging
import re
import secrets
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from openpyxl import Workbook
from playwright.sync_api import Page, sync_playwright

from capture_showcase import DESKTOP, MOBILE, ROOT, fit_canvas, import_story, login, preview, shoot


def next_day():
    book = Workbook()
    sheet = book.active
    sheet.title = "销售明细"
    with (ROOT / "examples/quickstart/store-orders-next.csv").open(encoding="utf-8-sig", newline="") as f:
        orders = csv.reader(f)
        sheet.append(next(orders))
        for shop, product, price, units, memo in orders:
            sheet.append([shop, product, float(price), int(units), memo])
    book.create_sheet("商品档案").append(["商品名称", "分类"])
    buf = io.BytesIO()
    book.save(buf)
    return {
        "name": "青禾门店订单-次日.xlsx",
        "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "buffer": buf.getvalue(),
    }


def prepare_studio(origin: str, password: str, flow_id: int):
    with httpx.Client(base_url=origin, trust_env=False) as api:
        def post(path, data):
            res = api.post(path, json=data)
            res.raise_for_status()
            return res.json()

        session = post("/api/auth/login", {"username": "demo", "password": password})
        api.headers.update({"Authorization": f"Bearer {session['access_token']}"})
        version = post(f"/api/flows/{flow_id}/publish", {"note": "闭店销售汇总，按商品统计"})
        key = post("/api/apikeys", {"name": "青禾门店日报", "flow_id": flow_id})
        api.post(version["url"], json={}, headers={"X-API-Key": key["key"]}).raise_for_status()
        post("/api/schedules", {
            "flow_id": flow_id, "name": "每日闭店汇总", "version": version["version"],
            "cron": "30 21 * * *", "enabled": False,
        })
        stock = "品名,库存,门店\n香蕉,65,南山店\n苹果,90,湖滨店\n".encode("utf-8-sig")
        res = api.post("/api/files", files={"file": ("月末盘点.csv", stock, "text/csv")})
        res.raise_for_status()
        source = {"file_id": res.json()["id"], "filename": "月末盘点.csv", "has_header": True}
        post("/api/flows", {
            "name": "两店库存盘点", "description": "合并门店的月末盘点数据。", "tags": ["库存"],
            "dsl": {
                "nodes": [
                    {"id": "stock", "label": "库存清单", "type": "excel_source", "config": source},
                    {"id": "out", "label": "库存明细", "type": "output", "config": {}},
                ],
                "edges": [{"id": "stock-out", "source": "stock", "target": "out"}],
            },
        })


def gallery(page: Page, origin: str, out: Path):
    def show(route, name):
        page.goto(f"{origin}/#/{route}")
        shoot(page, name, out, 1250)

    show("dashboard", "dashboard")
    page.get_by_role("button", name="搜索流程、页面和操作", exact=True).first.click()
    page.get_by_label("命令面板搜索").fill("换表")
    shoot(page, "search", out)
    page.keyboard.press("Escape")
    page.mouse.click(8, 70)
    page.get_by_title(re.compile(r"^运行 #\d+ · ")).first.click()
    shoot(page, "run-details", out, 1350)
    page.keyboard.press("Escape")
    show("flows", "flows")
    show("monitor", "monitor")
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    page.get_by_test_id("f6-window-custom").click()
    page.get_by_label("开始日期", exact=True).fill((today - timedelta(days=2)).isoformat())
    page.get_by_role("button", name="应用", exact=True).click()
    shoot(page, "monitor-window", out, 1400)
    page.set_viewport_size(MOBILE)
    shoot(page, "mobile-monitor", out, 950)
    page.set_viewport_size(DESKTOP)
    show("files", "files")
    page.get_by_role("button", name="查看「青禾门店订单.xlsx」的流程引用", exact=True).click()
    shoot(page, "file-refs", out, 900)
    page.get_by_text("表格预览", exact=True).first.click()
    shoot(page, "file-preview", out, 950)
    page.keyboard.press("Escape")
    page.mouse.click(8, 70)
    page.set_viewport_size(MOBILE)
    shoot(page, "mobile-files", out)
    show("dashboard", "mobile-dashboard")
    page.set_viewport_size(DESKTOP)


def replacement_story(page: Page, origin: str, out: Path):
    page.goto(origin + "/#/files")
    entry = page.get_by_label("替换「青禾门店订单.xlsx」，先核对差异")
    entry.wait_for(state="attached")
    page.wait_for_timeout(900)
    entry.set_input_files(next_day())
    preview_dialog = page.get_by_role("dialog", name="替换文件前核对")
    copy = preview_dialog.get_by_role("button", name="另存为新文件", exact=True)
    copy.wait_for()
    shoot(page, "replace-file", out, 1800)
    copy.click()
    link = page.get_by_role("link", name=re.compile("在草稿中换文件"))
    link.wait_for()
    shoot(page, "save-copy", out, 1150)
    link.click()
    modal = page.get_by_role("dialog", name="更换流程表格")
    footer = modal.locator("footer")
    modal.get_by_role("heading", name="换表影响").wait_for()
    shoot(page, "replace-sheet", out, 1800)
    footer.get_by_text("映射字段").click()
    col = modal.get_by_role("group", name="销量对应的原表列")
    col.wait_for()
    shoot(page, "replace-mapping", out, 1700)
    col.get_by_role("button").first.click()
    page.wait_for_timeout(900)
    col.get_by_role("button", name=re.compile("实销件数")).last.click()
    page.wait_for_timeout(1000)
    footer.get_by_text("预览数据").click()
    apply = footer.get_by_text("应用到节点")
    apply.wait_for()
    shoot(page, "replace-preview", out, 1650)
    apply.click()
    modal.wait_for(state="hidden")
    page.get_by_test_id("run-debug").click()
    page.get_by_test_id("debug-panel").wait_for()
    fit_canvas(page)
    shoot(page, "replace-result", out, 3350)
    page.wait_for_timeout(1100)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".build.local" / "reuse-media")
    parser.add_argument("--gallery-only", action="store_true", help="只更新页面截图，保留已有换表视频")
    parser.add_argument("--with-import-clip", action="store_true", help="在同一个演示空间连续录制首日导入和次日换表")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    password = secrets.token_urlsafe(18) + "aB1!"
    view = dict(viewport=DESKTOP, device_scale_factor=1.5, locale="zh-CN", timezone_id="Asia/Shanghai")
    with tempfile.TemporaryDirectory(prefix="datasail-reuse-") as folder:
        with preview(Path(folder), password) as origin, sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--no-proxy-server"])
            try:
                studio = browser.new_context(**view)
                page = studio.new_page()
                page.set_default_timeout(16000)
                password = login(page, origin, password, out)
                if args.with_import_clip:
                    first = browser.new_context(
                        storage_state=studio.storage_state(), **view,
                        record_video_dir=folder, record_video_size=DESKTOP,
                    )
                    story = first.new_page()
                    story.set_default_timeout(16000)
                    try:
                        flow_id = import_story(story, origin, out)
                    finally:
                        first.close()
                    story.video.save_as(out / "datasail-import.webm")
                else:
                    flow_id = import_story(page, origin, out)
                prepare_studio(origin, password, flow_id)
                page.reload()
                gallery(page, origin, out)
                if args.gallery_only:
                    return
                video = browser.new_context(
                    storage_state=studio.storage_state(), **view,
                    record_video_dir=folder, record_video_size=DESKTOP,
                )
                clip = video.new_page()
                clip.set_default_timeout(14000)
                try:
                    replacement_story(clip, origin, out)
                finally:
                    video.close()
                clip.video.save_as(out / "datasail-reuse.webm")
            finally:
                browser.close()


if __name__ == "__main__":
    main()
