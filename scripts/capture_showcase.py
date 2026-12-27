"""Capture product screenshots using an isolated local DataSail instance.

Run with the backend's screenshots dependency group and a built frontend/dist.
Only fictional data is used. No existing workspace or external API is contacted.
"""
from __future__ import annotations

import argparse
import csv
import io
import logging
import re
import secrets
import tempfile
from pathlib import Path

import httpx
from openpyxl import Workbook
from playwright.sync_api import Page, sync_playwright

if __package__:
    from .demo_workspace import preview
else:
    from demo_workspace import preview

ROOT = Path(__file__).resolve().parents[1]
ORDERS = ROOT / "examples" / "quickstart" / "store-orders.csv"
DESKTOP = {"width": 1360, "height": 810}
MOBILE = {"width": 390, "height": 830}


def workbook():
    doc = Workbook()
    doc.active.title = "销售明细"
    with ORDERS.open(encoding="utf-8-sig") as stream:
        for row in csv.reader(stream):
            doc.active.append(row)
    doc.create_sheet("商品档案").append(["商品名称", "分类"])
    data = io.BytesIO()
    doc.save(data)
    return {"name": "青禾门店订单.xlsx", "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "buffer": data.getvalue()}


def fit_canvas(page: Page):
    """画布左下角控件可自动收起。先移入控件区域再选择适应画布。"""
    page.locator(".ds-zoom-controls").locator("button:visible").first.hover()
    page.get_by_role("button", name="适应画布", exact=True).click()


def shoot(page: Page, name: str, out: Path, pause=500):
    page.mouse.move(3, 3)
    page.wait_for_timeout(pause)
    page.evaluate("document.fonts.ready")
    page.screenshot(path=out / f"{name}.png", animations="disabled", caret="hide")
    print(name, flush=True)


def login(page: Page, origin: str, password: str, out: Path):
    page.goto(origin)
    page.locator('input[autocomplete="username"]').wait_for()
    shoot(page, "login", out)
    page.locator('input[autocomplete="username"]').fill("demo")
    page.locator('input[type="password"]').first.fill(password)
    page.keyboard.press("Enter")
    page.get_by_placeholder("请输入当前密码").fill(password)
    password = secrets.token_urlsafe(18) + "aB1!"
    page.get_by_placeholder("设置新密码").fill(password)
    page.get_by_placeholder("再次输入新密码").fill(password)
    page.get_by_role("button", name="修改密码", exact=True).click()
    page.wait_for_url("**/dashboard")
    return password


def import_story(page: Page, origin: str, out: Path):
    page.goto(origin + "/#/dashboard")
    start = page.get_by_role("button", name="导入 Excel / CSV")
    start.wait_for()
    shoot(page, "first-flow", out, 1100)
    start.click()
    modal = page.get_by_role("dialog", name="从表格创建流程")
    footer = modal.locator("footer")
    shoot(page, "file-picker", out)
    modal.get_by_label("选择本机表格").set_input_files(workbook())
    modal.get_by_role("button", name="销售汇总").wait_for()
    shoot(page, "import-sheet", out, 1100)
    footer.get_by_text("映射字段").click()
    shoot(page, "import-mapping", out, 1400)
    footer.get_by_text("预览数据").click()
    entry = modal.get_by_label("第 4 行 件数的修正值")
    entry.click()
    page.wait_for_timeout(680)
    entry.press_sequentially("60", delay=200)
    shoot(page, "import-fix", out, 1100)
    footer.get_by_text("应用修正").click()
    modal.get_by_label("流程名称").fill("青禾门店 · 商品销售汇总")
    shoot(page, "import-preview", out, 1300)
    footer.get_by_text("创建并打开").click()
    page.wait_for_url(re.compile(r"/flows/\d+"))
    flow_id = int(page.url.split("?")[0].rsplit("/", 1)[1])
    page.get_by_role("checkbox", name="不再提示").click()
    page.get_by_role("button", name="知道了", exact=True).click()
    fit_canvas(page)
    shoot(page, "canvas", out, 1200)
    page.get_by_role("button", name="收起节点库").click()
    page.get_by_test_id("run-debug").click()
    page.get_by_test_id("debug-panel").wait_for()
    fit_canvas(page)
    shoot(page, "canvas-flow-editor", out, 1550)
    page.get_by_role("button", name="节点对照", exact=True).click()
    page.get_by_role("dialog", name="节点输入输出对照").wait_for()
    shoot(page, "node-inspector", out, 1450)
    page.get_by_role("button", name="查看「总销售额 630」的分组明细", exact=True).click()
    shoot(page, "order-detail", out, 1150)
    page.wait_for_timeout(1600)
    return flow_id


def mapping_page(page: Page, origin: str, form_id: int, out: Path):
    page.goto(origin + "/#/forms/external-mappings")
    page.get_by_role("button", name="+ 新建映射", exact=True).first.click()
    page.get_by_placeholder("如 Typeform 的 form_id", exact=False).fill("store-orders")
    page.locator("select").filter(has=page.get_by_text("请选择表单…", exact=True)).select_option(str(form_id))
    shoot(page, "external-mappings", out, 750)
    page.keyboard.press("Escape")


def catalog(page: Page, origin: str, password: str, flow_id: int, out: Path):
    """Populate the catalog of demo resources and record feature pages."""
    def show(path: str, name: str, pause=950):
        page.goto(f"{origin}/#/{path}")
        page.wait_for_timeout(pause)
        shoot(page, name, out, 250)

    with httpx.Client(base_url=origin, trust_env=False) as api:
        def post(path, data, **kwargs):
            response = api.post(path, json=data, **kwargs)
            response.raise_for_status()
            return response.json()

        session = post("/api/auth/login", {"username": "demo", "password": password})
        api.headers.update({"Authorization": f"Bearer {session['access_token']}"})
        pub = post(f"/api/flows/{flow_id}/publish", {"note": "按商品汇总门店销售额"})
        # Capture key setup before issuing a key, so even its prefix stays out of the gallery.
        page.goto(origin + "/#/apikeys")
        page.get_by_placeholder("Key 名称（必填）").first.fill("青禾门店日报")
        shoot(page, "apikeys", out, 900)
        key = post("/api/apikeys", {"name": "青禾门店日报", "flow_id": flow_id})
        post(pub["url"], {}, headers={"X-API-Key": key["key"]})
        post("/api/schedules", {"flow_id": flow_id, "name": "每日闭店汇总", "version": pub["version"],
                                "cron": "30 21 * * *", "enabled": False})
        post("/api/datasources", {"name": "青禾仓库", "db_type": "sqlite",
                                  "database": "inventory.db", "tags": ["库存", "本地"]})
        post("/api/datasources", {"name": "门店商品目录", "db_type": "sqlite",
                                  "database": "products.db", "tags": ["商品"]})
        api.post("/api/files", files={"file": ("月末盘点.csv", "品名,库存,门店\n香蕉,65,南山店\n苹果,90,湖滨店\n".encode("utf-8-sig"), "text/csv")}).raise_for_status()
        org = post("/api/orgs", {"name": "青禾果蔬", "description": "门店运营团队"})
        team = {"X-Org-Id": str(org["id"])}
        fields = [
            {"id": "shop", "type": "text", "label": "门店", "required": True},
            {"id": "item", "type": "radio", "label": "商品", "required": True,
             "config": {"options": [{"label": v, "value": v} for v in ("苹果", "香蕉", "橙子")]}},
            {"id": "qty", "type": "number", "label": "补货数量（箱）", "required": True},
            {"id": "slot", "type": "radio", "label": "送达时段", "required": True,
             "config": {"options": [{"label": v, "value": v} for v in ("上午", "下午")]}},
        ]
        form = post("/api/forms", {"name": "门店补货登记", "title": "门店补货登记",
                                    "definition": {"fields": fields}}, headers=team)
        form_id = form["id"]
        # A publish event includes a share prefix in the form's history.
        show(f"forms/{form_id}/audit-logs", "form-audit-logs")
        share = post(f"/api/forms/{form_id}/publish", {}, headers=team)
        token = share["share_token"]
        with httpx.Client(base_url=origin, trust_env=False) as guest:
            for store, fruit, count in [("湖滨店", "苹果", 8), ("南山店", "香蕉", 5),
                                        ("滨江店", "苹果", 12), ("城东店", "橙子", 3)]:
                guest.post(f"/form/{token}/responses", json={"answers": {
                    "shop": store, "item": fruit, "qty": count, "slot": "上午" if count > 5 else "下午"
                }}).raise_for_status()

    page.goto(origin + "/#/dashboard")
    page.reload()
    shoot(page, "dashboard", out, 1600)
    page.get_by_role("button", name="全部导航").click()
    shoot(page, "navigation", out)
    page.keyboard.press("Escape")
    for path, name in [
        ("flows", "flows"), ("files", "files"), ("datasources", "sources"),
        ("schedules", "schedules"), ("monitor", "monitor"),
    ]:
        show(path, name, 1500)
    page.get_by_test_id("recent-runs").get_by_text("开放端口", exact=True).first.click()
    shoot(page, "run-details", out, 900)
    page.keyboard.press("Escape")
    page.goto(f"{origin}/#/flows/{flow_id}")
    versions = page.get_by_role("button", name=re.compile(r"版本历史 \("))
    versions.wait_for()
    reminder = page.get_by_role("checkbox", name="不再提示")
    if reminder.is_visible():
        reminder.click()
    # “知道了” belongs to the import hand-off, not a reopened editor.
    search = page.get_by_label("搜索节点或步骤")
    if search.is_visible():
        search.fill("按列分组")
        shoot(page, "palette", out, 900)
        search.fill("")
    versions.click()
    restore = page.get_by_role("button", name="恢复到草稿", exact=True).first
    restore.wait_for()
    shoot(page, "versions", out, 850)
    restore.click()
    shoot(page, "restore-draft", out, 650)
    page.get_by_role("button", name="取消", exact=True).last.click()
    page.keyboard.press("Escape")
    for route in ("users", "audit-logs", "sso-config", "iron-docs"):
        show(route, route)
    show("orgs", "orgs")
    page.get_by_title("切换个人空间 / 组织").click()
    page.get_by_text("青禾果蔬", exact=True).first.click()
    page.wait_for_timeout(750)
    show("org-overview", "orgspace")
    show(f"orgs/{org['id']}", "org-members")
    show("forms", "forms-list")
    show(f"forms/{form_id}/edit", "form-builder")
    page.goto(f"{origin}/#/forms/{form_id}/responses")
    page.get_by_role("button", name=re.compile("统计图表")).click()
    shoot(page, "forms", out, 1200)
    for suffix in ("analytics", "approval", "usage", "departments", "archive",
                   "webhooks", "apikeys", "openapi"):
        show(f"forms/{form_id}/{suffix}", f"form-{suffix}")
    mapping_page(page, origin, form_id, out)
    for route in ("templates-market", "approvals", "org-changes", "settings", "docs"):
        show(route, route)
    show(f"form/{token}", "form-fill")
    page.set_viewport_size(MOBILE)
    show("dashboard", "mobile-dashboard", 1500)
    show("files", "mobile-files")
    show("forms", "mobile-forms")
    show("monitor", "mobile-monitor", 1450)
    show(f"form/{token}", "mobile-form")


def main():
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".build.local" / "showcase")
    parser.add_argument("--clip-only", action="store_true", help="Record only the import story")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    view = dict(viewport=DESKTOP, device_scale_factor=1.5, locale="zh-CN", timezone_id="Asia/Shanghai")
    password = secrets.token_urlsafe(18) + "aB1!"
    with tempfile.TemporaryDirectory(prefix="datasail-studio-") as d:
        with preview(Path(d), password) as origin, sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--no-proxy-server"])
            try:
                studio = browser.new_context(**view)
                gallery = studio.new_page()
                password = login(gallery, origin, password, out)
                # Only the import story is recorded. No login, key creation or real data.
                video = browser.new_context(storage_state=studio.storage_state(), **view,
                                            record_video_dir=d, record_video_size=DESKTOP)
                page = video.new_page()
                page.set_default_timeout(12000)
                try:
                    flow_id = import_story(page, origin, out)
                finally:
                    video.close()
                page.video.save_as(out / "datasail-import.webm")
                if not args.clip_only:
                    gallery.set_default_timeout(12000)
                    catalog(gallery, origin, password, flow_id, out)
            finally:
                browser.close()


if __name__ == "__main__":
    main()
