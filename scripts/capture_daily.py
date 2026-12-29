"""取景门店补货与采购日报。只录制隔离工作区和仓库中的静态页面。"""
from __future__ import annotations

import argparse
import logging
import re
import secrets
import tempfile
from pathlib import Path

import httpx
from playwright.sync_api import Page, sync_playwright

from capture_guide import capture_dialog
from capture_showcase import DESKTOP, MOBILE, ROOT, fit_canvas, login, preview, shoot

VIEW = dict(viewport=DESKTOP, device_scale_factor=1.5, locale="zh-CN", timezone_id="Asia/Shanghai")


def inventory(page: Page, origin: str, out: Path) -> int:
    page.goto(origin + "/#/dashboard")
    page.get_by_role("button", name="导入 Excel / CSV").first.click()
    modal = page.get_by_role("dialog", name="从表格创建流程")
    footer = modal.locator("footer")
    sample = modal.get_by_role("button", name="使用库存样表")
    sample.hover()
    page.wait_for_timeout(800)
    sample.click()
    modal.get_by_role("button", name="库存预警").wait_for()
    shoot(page, "inventory-sheet", out, 1200)
    footer.get_by_text("映射字段").click()
    capture_dialog(page, modal, "inventory-map", out)
    page.wait_for_timeout(1350)
    footer.get_by_text("预览数据").click()
    modal.get_by_label("流程名称").fill("门店补货")
    modal.get_by_label("流程名称").blur()
    capture_dialog(page, modal, "inventory-preview", out)
    page.wait_for_timeout(1750)
    footer.get_by_text("创建并打开").click()
    page.wait_for_url(re.compile(r"/flows/\d+"))
    flow_id = int(page.url.split("?")[0].rsplit("/", 1)[1])
    page.get_by_role("button", name="收起节点库").click()
    fit_canvas(page)
    page.wait_for_timeout(1500)
    page.get_by_test_id("run-debug").click()
    page.get_by_test_id("debug-panel").wait_for()
    fit_canvas(page)
    shoot(page, "inventory-flow", out, 2050)
    page.wait_for_timeout(1600)
    return flow_id


def purchase(origin: str, password: str, stock_id: int) -> int:
    """日报 v1 按商品列出数量，准备发布的草稿增加门店列。演示任务保持暂停。"""
    with httpx.Client(base_url=origin, trust_env=False) as api:
        def post(url, data):
            response = api.post(url, json=data)
            response.raise_for_status()
            return response.json()

        session = post("/api/auth/login", {"username": "demo", "password": password})
        api.headers.update({"Authorization": f"Bearer {session['access_token']}"})
        version = post(f"/api/flows/{stock_id}/publish", {"note": "补货线 20 件"})["version"]
        fields = [{"field": "商品"}, {"field": "补货量"}]
        definition = {
            "nodes": [
                {"id": "stock", "type": "subflow", "label": "读取门店缺口",
                 "config": {"target_flow_id": stock_id, "target_version": version},
                 "position": {"x": 60, "y": 135}},
                {"id": "order", "type": "output", "label": "采购明细",
                 "config": {"fields": fields}, "position": {"x": 370, "y": 135}},
            ],
            "edges": [{"id": "e1", "source": "stock", "target": "order"}],
        }
        form = {"name": "采购日报", "dsl": definition}
        flow_id = post("/api/flows", form)["id"]
        first = post(f"/api/flows/{flow_id}/publish", {"note": "按商品列出补货量"})["version"]
        post("/api/schedules", {"flow_id": flow_id, "version": first,
                                "name": "采购早报", "cron": "0 8 * * *", "enabled": False})
        # 从公开接口取出首份采购清单，留给「接口调用」图解。
        post(f"/api/open/{flow_id}/{first}", {})
        fields.insert(0, {"field": "门店"})
        api.put(f"/api/flows/{flow_id}", json=form).raise_for_status()
        return flow_id


def versions(page: Page, origin: str, flow_id: int, password: str, out: Path):
    page.goto(origin + "/#/files")
    page.get_by_role("button", name="查看「store-inventory.csv」的流程引用").first.click()
    refs = page.get_by_role("dialog", name="store-inventory.csv")
    refs.get_by_role("button", name=re.compile("上层流程")).click()
    capture_dialog(page, refs, "file-impact", out)
    refs.get_by_role("button", name=re.compile("定时任务")).click()
    capture_dialog(page, refs, "file-schedule", out)

    page.keyboard.press("Escape")
    page.goto(f"{origin}/#/flows/{flow_id}")
    page.get_by_test_id("publish").wait_for()
    fit_canvas(page)
    page.locator('.react-flow__node[data-id="stock"]').click()
    page.get_by_text("引用版本", exact=True).first.wait_for()
    fit_canvas(page)
    shoot(page, "subflow-version", out, 1200)
    page.get_by_test_id("publish").click()
    review = page.get_by_role("dialog", name="发布预览")
    review.get_by_test_id("run42c-publish-note").fill("采购明细增加门店，按店分货")
    review.get_by_role("heading", name="采购日报").click()
    capture_dialog(page, review, "publish-review", out)
    review.get_by_role("button", name="确认发布 v2").click()
    page.get_by_text("已发布 v2", exact=True).first.wait_for()
    with httpx.Client(base_url=origin, trust_env=False) as api:
        auth = api.post("/api/auth/login", json={"username": "demo", "password": password})
        auth.raise_for_status()
        api.headers.update({"Authorization": f"Bearer {auth.json()['access_token']}"})
        # 新版按门店分货清单。运行记录只存在本次拍摄使用的临时库中。
        api.post(f"/api/open/{flow_id}/v2", json={}).raise_for_status()

    page.reload()
    page.get_by_role("button", name=re.compile(r"版本历史 \(")).click()
    history = page.get_by_role("dialog", name=re.compile("版本历史"))
    history.get_by_role("button", name="查看 v1", exact=True).click()
    shoot(page, "versions", out, 1050)
    history.get_by_text("接口调用", exact=True).click()
    history.locator("tbody button").first.click()
    capture_dialog(page, history, "version-usage", out)
    history.get_by_role("button", name="恢复到草稿", exact=True).last.click()
    shoot(page, "restore-draft", out, 850)


def article(page: Page, out: Path):
    guide = (ROOT / "frontend/public/guide/index.html").as_uri()
    site = (ROOT / "website/index.html").as_uri()
    page.set_viewport_size({**DESKTOP, "height": 1060})
    page.goto(guide + "#inventory")
    page.locator("#stock-line").wait_for()
    shoot(page, "guide-inventory", out)
    page.set_viewport_size(MOBILE)
    page.goto(guide + "#inventory-try")
    shoot(page, "mobile-inventory", out)
    page.set_viewport_size(DESKTOP)
    page.goto(site + "#inventory")
    page.locator("#stock-line").wait_for()
    page.evaluate("document.fonts.ready")
    page.locator("#inventory").evaluate("section => section.scrollIntoView({block: 'center', behavior: 'instant'})")
    shoot(page, "showcase-inventory", out, 850)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".build.local" / "daily-product")
    parser.add_argument("--pages-only", action="store_true", help="仅更新介绍页和指南")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    password = secrets.token_urlsafe(18) + "aB1!"
    with tempfile.TemporaryDirectory(prefix="datasail-daily-") as folder, sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-proxy-server"])
        try:
            if args.pages_only:
                article(browser.new_page(**VIEW, color_scheme="light"), out)
                return
            with preview(Path(folder), password) as origin:
                studio = browser.new_context(**VIEW)
                page = studio.new_page()
                page.set_default_timeout(12000)
                password = login(page, origin, password, out)
                clip = browser.new_context(
                    **VIEW, storage_state=studio.storage_state(),
                    record_video_dir=folder, record_video_size=DESKTOP,
                )
                frame = clip.new_page()
                frame.set_default_timeout(12000)
                try:
                    stock_id = inventory(frame, origin, out)
                except Exception:
                    shoot(frame, "interrupted", out)
                    raise
                finally:
                    clip.close()
                frame.video.save_as(out / "datasail-inventory.webm")
                try:
                    versions(page, origin, purchase(origin, password, stock_id), password, out)
                except Exception:
                    shoot(page, "interrupted", out)
                    raise
                finally:
                    studio.close()
        finally:
            browser.close()


if __name__ == "__main__":
    main()
