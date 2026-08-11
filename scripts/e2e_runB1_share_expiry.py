#!/usr/bin/env python3
"""Run 19-B E2E 冒烟（B1 分享有效期可配置）：ShareDialog 有效期下拉 → 到期时间 / 长期有效展示。

覆盖验收点：
- 流程卡菜单「管理分享链接…」→ ShareDialog：有效期下拉默认 7 天
- 选 30 天生成 → 弹窗显示「本链接到期 <具体时间>」；分享管理一览显示「剩余 30 天」+ 到期时间
- 重新生成选「长期有效」→ 弹窗显示「本链接长期有效」；一览显示「长期有效」、无到期时间
- 全程 0 JS 错误
用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runB1_share_expiry.py [base_url] [api_url]
"""
import re
import sys

from playwright.sync_api import sync_playwright

from e2e_common import BASE, check, summary
from e2e_common import api as _api

def api(path, method="GET", body=None, token=None):
    """e2e_common.api 返回 (status, json)；本脚本业务调用只需要响应体。"""
    return _api(path, method, body, token)[1]


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    f = api(
        "/api/flows", "POST",
        {"name": "B1 有效期冒烟", "description": "Run19-B", "dsl": {"nodes": [], "edges": []}},
        token=token,
    )["id"]
    created = [f]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))
            # 记录 404 资源：ShareDialog 打开时用 GET /api/flows/{id}/share 探测「尚未分享」，
            # 预期 404（组件捕获后展示空态）；其余 404 视为真实错误
            bad_responses: list[str] = []
            page.on("response", lambda r: bad_responses.append(r.url) if r.status == 404 else None)

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)
            page.wait_for_selector("text=新建流程", timeout=10000)

            # ---------- 打开 ShareDialog（流程卡 ⋮ 菜单 → 管理分享链接…） ----------
            card = page.locator('.card:has-text("B1 有效期冒烟")').first
            card.wait_for(state="visible", timeout=30000)
            card.hover()
            card.locator('button[aria-label="更多操作"]').click()
            page.locator("button:has-text('管理分享链接…')").click()
            page.wait_for_selector("[role=dialog]", timeout=8000)
            dialog = page.locator("[role=dialog]")
            page.wait_for_selector("text=分享链接管理", timeout=8000)
            check("ShareDialog 打开（标题含流程名）", dialog.locator("text=分享链接管理 · B1 有效期冒烟").count() > 0)

            # 有效期下拉默认 7 天（与后端缺省一致）
            sel = dialog.locator("[data-testid=ds-select]").first
            sel.wait_for(state="visible", timeout=5000)
            check("有效期下拉默认 7 天", sel.inner_text().strip() == "7 天", sel.inner_text().strip())

            # ---------- 选 30 天生成 → 本链接到期时间 ----------
            sel.click()
            page.locator("button:has-text('30 天')").last.click()
            check("下拉选择 30 天", sel.inner_text().strip() == "30 天", sel.inner_text().strip())
            dialog.get_by_role("button", name="生成分享链接", exact=True).click()
            page.wait_for_selector("text=链接已生成", timeout=8000)
            check("生成成功（链接已生成）", dialog.locator("text=链接已生成").count() > 0)
            m = re.search(r"本链接到期.*\d{4}", dialog.inner_text())
            check("弹窗显示本链接到期具体时间", bool(m), m.group(0) if m else "未找到")

            # ---------- 分享管理一览：剩余 30 天 + 到期时间 ----------
            page.locator("[role=dialog] button.btn-dialog:has-text('关闭')").click()
            page.wait_for_selector("[role=dialog]", state="detached", timeout=5000)
            page.get_by_role("button", name="分享管理", exact=True).click()
            page.wait_for_selector("[role=dialog]", timeout=8000)
            sdialog = page.locator("[role=dialog]")
            page.wait_for_selector("text=当前共有 1 个活跃分享", timeout=8000)
            check("一览条目剩余 30 天", sdialog.locator("text=剩余 30 天").count() > 0)
            check("一览条目显示到期时间", re.search(r"到期.*\d{4}", sdialog.inner_text()) is not None)
            page.locator("[role=dialog] button.btn-dialog:has-text('关闭')").click()
            page.wait_for_selector("[role=dialog]", state="detached", timeout=5000)

            # ---------- 重新生成：选「长期有效」→ 本链接长期有效 ----------
            card = page.locator('.card:has-text("B1 有效期冒烟")').first
            card.hover()
            card.locator('button[aria-label="更多操作"]').click()
            page.locator("button:has-text('管理分享链接…')").click()
            page.wait_for_selector("[role=dialog]", timeout=8000)
            dialog = page.locator("[role=dialog]")
            page.wait_for_selector("text=当前链接到期", timeout=8000)
            check("已有分享：显示当前链接到期时间", dialog.locator("text=当前链接到期").count() > 0)
            sel = dialog.locator("[data-testid=ds-select]").first
            sel.click()
            page.locator("button:has-text('长期有效')").last.click()
            check("下拉选择长期有效", sel.inner_text().strip() == "长期有效", sel.inner_text().strip())
            dialog.get_by_role("button", name="重新生成链接", exact=True).click()
            page.wait_for_selector("text=确定重新生成？", timeout=5000)
            page.locator('[role=dialog][aria-label="重新生成分享链接"]').get_by_role("button", name="重新生成", exact=True).click()
            # 「重新生成」= 先撤销旧链接，随后需再点一次「生成分享链接」（所选有效期保留）
            page.wait_for_selector("text=尚未分享", timeout=8000)
            check("重新生成先撤销旧链接（回到未分享态）", dialog.locator("text=尚未分享").count() > 0)
            dialog.get_by_role("button", name="生成分享链接", exact=True).click()
            page.wait_for_selector("text=本链接长期有效", timeout=8000)
            check("重新生成后显示「本链接长期有效」", dialog.locator("text=本链接长期有效").count() > 0)
            check("长期有效链接无到期时间", re.search(r"本链接到期", dialog.inner_text()) is None)

            # ---------- 一览：长期有效（无到期时间、非「已过期」） ----------
            page.locator("[role=dialog] button.btn-dialog:has-text('关闭')").click()
            page.wait_for_selector("[role=dialog]", state="detached", timeout=5000)
            page.get_by_role("button", name="分享管理", exact=True).click()
            page.wait_for_selector("[role=dialog]", timeout=8000)
            sdialog = page.locator("[role=dialog]")
            page.wait_for_selector("text=当前共有 1 个活跃分享", timeout=8000)
            check("一览条目显示「长期有效」", sdialog.locator("text=长期有效").count() > 0)
            row = sdialog.locator("div.grid", has_text="B1 有效期冒烟").first
            check("长期有效条目不显示「已过期」", row.locator("text=已过期").count() == 0)
            check("一览条目无到期时间", re.search(r"到期.*\d{4}", sdialog.inner_text()) is None)
            page.locator("[role=dialog] button.btn-dialog:has-text('关闭')").click()
            page.wait_for_selector("[role=dialog]", state="detached", timeout=5000)

            # 控制台：除 ShareDialog 的 shareInfo 探测 404（组件捕获）外，无任何 JS/资源错误
            share_probe_404s = [u for u in bad_responses if re.search(r"/api/flows/\d+/share$", u)]
            unexpected = [e for e in console_errors if "favicon" not in e.lower() and not e.startswith("Failed to load resource")]
            check("无 JS 运行时错误", len(unexpected) == 0, "; ".join(unexpected[:3]))
            check(
                "所有资源 404 均为 shareInfo 探测（组件捕获，预期行为）",
                len(console_errors) <= len(share_probe_404s),
                f"console={len(console_errors)} 预期探测={len(share_probe_404s)}",
            )
            browser.close()
    finally:
        for fid in created:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass

    sys.exit(summary("Run 19-B 分享有效期 E2E"))


if __name__ == "__main__":
    main()
