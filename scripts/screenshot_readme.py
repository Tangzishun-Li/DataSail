"""Smoke-test the built Web app on disposable data and refresh the README images.

From backend/: uv run --locked --group screenshots python ../scripts/screenshot_readme.py
Pass --check to run the same checks without writing images.
"""
from __future__ import annotations

import argparse
import csv
import io
import logging
import os
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
from contextlib import chdir, contextmanager
from pathlib import Path

import uvicorn
from cryptography.fernet import Fernet
from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs" / "assets"
EXPECTED = [{"商品": "苹果", "总销售额": 630}, {"商品": "香蕉", "总销售额": 460}]


@contextmanager
def preview(directory: Path, password: str):
    """Only serve a new loopback instance. Never seed the developer's running API."""
    sys.path.insert(0, str(ROOT / "backend"))
    for key in list(os.environ):
        if key.startswith(("DATASAIL_", "AI_")) or key == "ENCRYPTION_KEY":
            del os.environ[key]
    os.environ.update(
        DATASAIL_ENVIRONMENT="test",
        DATASAIL_DATABASE_URL=f"sqlite:///{directory.as_posix()}/demo.db",
        DATASAIL_LOG_DIR=str(directory / "logs"),
        DATASAIL_DATA_DIR=str(directory),
        DATASAIL_JWT_SECRET=secrets.token_urlsafe(32),
        DATASAIL_SECRET_KEY=Fernet.generate_key().decode(),
        DATASAIL_ADMIN_USERNAME="demo",
        DATASAIL_ADMIN_PASSWORD=password,
        DATASAIL_REDIS_URL="",
    )
    # Settings reads .env relative to the current directory.
    with chdir(directory), socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        from app import db
        from app.preview import app

        server = uvicorn.Server(uvicorn.Config(
            app, log_config=None, log_level="warning", access_log=False, timeout_graceful_shutdown=3,
        ))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 30
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Preview server did not start")
                time.sleep(0.05)
            yield origin
        finally:
            server.should_exit = True
            thread.join(timeout=8)
            if thread.is_alive():
                raise RuntimeError("Preview server did not stop")
            # Release SQLite and log handles before removing the temp folder on Windows.
            db.engine.dispose()
            logging.shutdown()


def login(page: Page, origin: str, password: str, username: str) -> str:
    page.goto(origin)
    page.locator('input[autocomplete="username"]').fill(username)
    page.locator('input[type="password"]').first.fill(password)
    with page.expect_response(f"{origin}/api/auth/login") as login_response:
        page.keyboard.press("Enter")
    page.wait_for_url("**/settings?tab=security")
    expect(page.get_by_test_id("banner-must-change-password")).to_be_visible()
    new_password = secrets.token_urlsafe(18) + "aB1!"
    page.get_by_placeholder("请输入当前密码").fill(password)
    page.get_by_placeholder("设置新密码").fill(new_password)
    page.get_by_placeholder("再次输入新密码").fill(new_password)
    page.get_by_role("button", name="修改密码", exact=True).click()
    page.wait_for_url("**/dashboard")
    return login_response.value.json()["access_token"]


def exercise(page: Page, origin: str, password: str, username: str = "demo") -> dict[str, bytes]:
    errors: list[str] = []
    images: dict[str, bytes] = {}
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("response", lambda r: errors.append(f"HTTP {r.status} {r.request.resource_type}") if r.status >= 400 else None)
    token = login(page, origin, password, username)
    auth = {"Authorization": f"Bearer {token}"}

    def post(path: str, body=None, headers=auth):
        response = page.request.post(origin + path, data=body, headers=headers)
        if not response.ok:
            raise RuntimeError(f"POST {path.split('/')[1]} failed with HTTP {response.status}")
        return response.json()

    def capture(filename: str, *, clip=None):
        page.mouse.move(0, 0)
        expect(page.locator(".ds-toast-in")).to_have_count(0)
        page.evaluate("document.fonts.ready")
        image = page.screenshot(animations="disabled", caret="hide", clip=clip)
        if image in images.values():
            raise AssertionError(f"Duplicate capture: {filename}")
        images[filename] = image

    create = page.get_by_role("button", name="创建 CSV 示例")
    expect(create).to_be_visible()
    capture("first-flow.png")
    page.set_viewport_size({"width": 1536, "height": 690})
    create.click()
    page.wait_for_url(re.compile(r"/flows/\d+$"))
    flow_id = int(page.url.rsplit("/", 1)[1])
    nodes = page.locator(".react-flow__node")
    expect(nodes).to_have_count(4)
    page.get_by_role("checkbox", name="不再提示").click()
    page.get_by_test_id("run-debug").click()
    panel = page.get_by_test_id("debug-panel")
    expect(panel.get_by_text("630", exact=True)).to_be_visible()
    expect(panel.get_by_text("460", exact=True)).to_be_visible()
    expect(page.get_by_text("AI 未配置", exact=False)).to_have_count(0)
    # Check the actual canvas, not just the existence of off-screen DOM nodes.
    page.wait_for_function("""() => {
        const canvas = document.querySelector('.ds-flow-canvas').getBoundingClientRect()
        return [...document.querySelectorAll('.react-flow__node')].every(node => {
            const box = node.getBoundingClientRect()
            return box.width > 0 && box.left >= canvas.left && box.right <= canvas.right
        })
    }""")
    page.get_by_role("button", name="收起节点库").click()
    page.get_by_role("button", name="适应画布", exact=True).click()
    # React Flow animates fitView with requestAnimationFrame, independently of CSS.
    page.wait_for_function("""() => {
        const viewport = document.querySelector('.react-flow__viewport')
        return new Promise(resolve => {
            let last = viewport.style.transform, still = 0
            function check() {
                const now = viewport.style.transform
                still = now === last ? still + 1 : 0
                last = now
                if (still >= 6) resolve(true)
                else requestAnimationFrame(check)
            }
            requestAnimationFrame(check)
        })
    }""")
    capture("canvas-flow-editor.png")

    page.get_by_test_id("publish").click()
    page.get_by_test_id("run42c-publish-note").fill("按商品汇总销售额")
    with page.expect_response(f"{origin}/api/flows/{flow_id}/publish") as publish:
        page.get_by_role("button", name="发布", exact=True).click()
    published = publish.value.json()
    assert published["url"] == f"/api/open/{flow_id}/v1"
    page.goto(origin + "/#/apikeys")
    page.get_by_placeholder("Key 名称（必填）").fill("门店报表")
    scope = page.get_by_test_id("run35d-scope-cell")
    scope.get_by_test_id("ds-select").click()
    scope.get_by_role("button", name=f"#{flow_id} CSV 快速分析").click()
    with page.expect_response(lambda r: r.url == origin + "/api/apikeys" and r.request.method == "POST") as issued:
        page.get_by_role("button", name="创建 Key", exact=True).click()
    key = issued.value.json()
    assert key["flow_id"] == flow_id
    caller = {"X-API-Key": key["key"]}
    result = post(published["url"], {}, caller)
    assert result["result"]["records"] == EXPECTED, result["result"]
    exported = page.request.get(origin + published["url"] + "?format=csv", headers=caller)
    assert exported.ok, exported.status
    rows = list(csv.DictReader(io.StringIO(exported.body().decode("utf-8-sig"))))
    assert [{"商品": row["商品"], "总销售额": float(row["总销售额"])} for row in rows] == EXPECTED
    print("PASS  CSV -> canvas -> v1 -> JSON + CSV")

    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(origin + "/#/monitor")
    recent = page.get_by_test_id("recent-runs")
    expect(recent.get_by_text("开放端口", exact=True)).to_have_count(2)
    recent.scroll_into_view_if_needed()
    recent.evaluate("el => el.scrollIntoView({block: 'center', behavior: 'instant'})")
    sources = page.get_by_test_id("run58e-source-card").bounding_box()
    runs = recent.bounding_box()
    assert sources and runs
    capture("monitor.png", clip={
        "x": runs["x"] - 15, "y": sources["y"] - 15, "width": runs["width"] + 30,
        "height": runs["y"] + runs["height"] - sources["y"] + 30,
    })
    recent.get_by_text("开放端口", exact=True).first.click()
    drawer = page.get_by_test_id("run-detail-drawer")
    expect(drawer.get_by_text("630", exact=True)).to_be_visible()
    expect(drawer.get_by_text("460", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(drawer).to_be_hidden()
    page.get_by_role("button", name="重跑", exact=True).first.click()
    page.get_by_test_id("run28c-cancel").click()
    page.get_by_test_id("btn-cleanup").click()
    page.get_by_test_id("cleanup-next").click()
    confirm = page.get_by_test_id("cleanup-confirm")
    expect(confirm).to_be_visible()
    page.keyboard.press("Escape")
    expect(confirm).to_be_hidden()
    print("PASS  Run details, rerun and cleanup dialogs")

    org = post("/api/orgs", {"name": "青禾果蔬", "description": "门店运营团队"})
    team = {**auth, "X-Org-Id": str(org["id"])}
    page.reload()
    switch = page.get_by_title("切换个人空间 / 组织")
    switch.click()
    page.get_by_text("青禾果蔬", exact=True).first.click()
    expect(switch).to_contain_text("青禾果蔬")

    # Existing accounts follow the template picker instead of the empty dashboard.
    page.goto(origin + "/#/flows")
    page.get_by_role("button", name="从模板新建", exact=True).click()
    page.get_by_test_id("template-search").fill("CSV")
    page.get_by_test_id("tpl-card-csv-quick-analysis").click()
    page.get_by_test_id("tpl-flow-name").fill("门店销售日报")
    with page.expect_response(f"{origin}/api/flows") as created:
        page.get_by_test_id("tpl-create-btn").click()
    created_id = created.value.json()["id"]
    page.wait_for_url(f"**/flows/{created_id}")
    expect(nodes).to_have_count(4)
    nodes.filter(has_text="CSV 数据").first.click()
    csv_text = page.get_by_placeholder(re.compile(r"^city,sales"))
    original = csv_text.input_value()
    assert "苹果,120,3.5" in original
    csv_text.fill(original.replace("苹果,120,3.5", "苹果,100,3.5"))
    page.get_by_test_id("run-debug").click()
    expect(panel.get_by_text("560", exact=True)).to_be_visible()
    expect(panel.get_by_text("460", exact=True)).to_be_visible()
    print("PASS  Existing workspace -> CSV template -> change 120 to 100 -> 560 and 460")
    fields = [
        {"id": "shop", "type": "text", "label": "门店", "required": True},
        {"id": "item", "type": "radio", "label": "商品", "required": True,
         "config": {"options": [{"label": name, "value": name} for name in ("苹果", "香蕉", "橙子")]}},
        {"id": "qty", "type": "number", "label": "补货数量（箱）", "required": True},
        {"id": "slot", "type": "radio", "label": "送达时段", "required": True,
         "config": {"options": [{"label": name, "value": name} for name in ("上午", "下午")]}},
    ]
    form = post("/api/forms", {
        "name": "门店补货登记", "title": "门店补货登记",
        "definition": {"fields": fields},
    }, team)
    form_path = f"/forms/{form['id']}"
    share = post(f"/api{form_path}/publish", headers=team)
    for shop, fruit, quantity in [("湖滨店", "苹果", 8), ("南山店", "香蕉", 5), ("滨江店", "苹果", 12)]:
        post(f"/form/{share['share_token']}/responses", {
            "answers": {"shop": shop, "item": fruit, "qty": quantity, "slot": "上午" if quantity > 5 else "下午"},
        }, {})
    page.goto(origin + "/#/flows")
    page.get_by_role("button", name="全部导航").click()
    page.get_by_role("link", name="总览", exact=True).click()
    timeline = page.get_by_test_id("org-overview-timeline")
    expect(timeline.get_by_text(re.compile("门店销售日报")).first).to_be_visible()
    team_box = timeline.bounding_box()
    assert team_box
    page.set_viewport_size({"width": 1280, "height": round(team_box["y"] + team_box["height"]) + 48})
    capture("orgspace.png")
    page.goto(f"{origin}/#{form_path}/responses")
    expect(page.get_by_text("共 3 条回复", exact=True)).to_be_visible()
    page.get_by_role("button", name=re.compile("统计图表")).click()
    expect(page.get_by_text("补货数量（箱）", exact=True)).to_be_visible()
    expect(page.get_by_text("已提交", exact=True).filter(visible=True)).to_have_count(3)
    stats = page.get_by_role("button", name=re.compile("统计图表")).locator("..").bounding_box()
    assert stats
    capture("forms.png", clip={"x": 0, "y": 0, "width": 1280, "height": stats["y"] + stats["height"] + 16})
    page.reload()
    expect(page.get_by_text("共 3 条回复", exact=True)).to_be_visible()
    page.get_by_role("button", name=re.compile("统计图表")).click()
    expect(page.get_by_text("3/3 已填写", exact=True)).to_have_count(4)
    post(f"/form/{share['share_token']}/responses", {
        "answers": {"shop": "城东店", "item": "橙子", "qty": 3, "slot": "下午"},
    }, {})
    expect(page.get_by_text("共 4 条回复", exact=True)).to_be_visible()
    expect(page.get_by_text("4/4 已填写", exact=True)).to_have_count(4)
    page.reload()
    expect(page.get_by_text("共 4 条回复", exact=True)).to_be_visible()
    expect(page.get_by_text("已提交", exact=True).filter(visible=True)).to_have_count(4)
    print("PASS  Organization, 3 submissions, live update and reload")
    if errors:
        raise AssertionError(errors)
    return images


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify without updating files")
    args = parser.parse_args()
    password = secrets.token_urlsafe(18) + "aB1!"
    with tempfile.TemporaryDirectory(prefix="datasail-demo-") as tmp:
        with preview(Path(tmp), password) as origin, sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--no-proxy-server"])
            try:
                page = browser.new_page(
                    viewport={"width": 1280, "height": 550}, device_scale_factor=1.5,
                    locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce",
                )
                page.set_default_timeout(15000)
                expect.set_options(timeout=15000)
                images = exercise(page, origin, password)
            finally:
                browser.close()
    # No partial updates on failed checks.
    if not args.check:
        ASSETS.mkdir(exist_ok=True, parents=True)
        for name, image in images.items():
            (ASSETS / name).write_bytes(image)
            print(f"Saved docs/assets/{name} ({len(image) // 1024} KiB)")


if __name__ == "__main__":
    main()
