#!/usr/bin/env python3
"""Run 17 E2E 冒烟：B5 分享链接统一管理弹窗（列表/过期时间/复制/撤销）

覆盖：
1) 编辑器功能区「分享链接管理」打开弹窗 → 初始「尚未分享」；
2) 生成链接 → 弹窗内展示完整链接（仅一次）+ 复制按钮；GET /api/flows/{id}/share 返回前缀；
3) 关闭重开 → 弹窗列出当前分享（前缀/创建时间/过期时间/生效中徽标）+ 撤销按钮；
4) 撤销 → 弹窗回到「尚未分享」，GET 返回 404；公开视图 /share/{token} 失效；
5) 列表页卡片菜单「管理分享链接…」打开同一弹窗，且能直接生成+撤销；
6) 全程 0 JS 错误；结束清理（删除临时流程）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run17_b5.py [base_url] [api_url]
"""
import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"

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
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def api_status(path: str, method: str = "GET", token: str = ""):
    req = urllib.request.Request(API + path, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def main():
    stamp = str(int(time.time()))
    name0 = f"B5冒烟-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        resp404: list[str] = []  # 所有 404 响应 URL（用于区分「预期 404」与真实错误）
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("response", lambda r: resp404.append(r.url) if r.status == 404 else None)

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        # ============ 1. 造一个临时流程 ============
        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("拿到登录 token", bool(token))
        f = api("/api/flows", "POST", {
            "name": name0, "description": "",
            "dsl": {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []},
        }, token)
        fid = f.get("id")
        check("创建临时流程", bool(fid), f"id={fid}")

        # ============ 2. 编辑器：打开「分享链接管理」→ 初始未分享 ============
        page.goto(BASE + f"/#/flows/{fid}")
        page.wait_for_selector(".react-flow__node", timeout=10000)
        page.locator("button:has-text('文件')").first.click()  # 功能区先展开「文件」组
        page.click("button[title='分享链接管理']")
        dlg = page.locator(".ds-modal-in")
        dlg.wait_for(timeout=5000)
        check("编辑器弹窗标题含「分享链接管理」", "分享链接管理" in dlg.locator("div").first.inner_text() or dlg.inner_text().startswith("分享链接管理"), dlg.inner_text()[:60])
        check("初始显示「尚未分享」", dlg.locator("text=尚未分享").count() > 0)

        # ============ 3. 生成链接 → 完整链接展示一次 + 可复制 ============
        dlg.locator("button:has-text('生成分享链接')").click()
        dlg.locator("text=链接已生成（仅显示一次").wait_for(timeout=5000)
        url_input = dlg.locator("input.readonly, input[readonly]").first
        share_url = url_input.input_value()
        check("弹窗展示完整分享链接", share_url.startswith(BASE + "/share/"), share_url)
        check("展示有效期", dlg.locator("text=有效期至").count() > 0)
        check("有复制链接按钮", dlg.locator("button:has-text('复制链接')").count() > 0)

        token_part = share_url.rsplit("/", 1)[-1]
        info = api(f"/api/flows/{fid}/share", token=token)
        check("GET 分享信息返回前缀", info.get("token_prefix") == token_part[:8], f"{info.get('token_prefix')} vs {token_part[:8]}")
        check("GET 分享信息含创建/过期时间", bool(info.get("created_at")) and bool(info.get("expires_at")))
        check("公开视图 /share/{token} 可访问", api_status(f"/share/{token_part}") == 200)

        # ============ 4. 关闭重开 → 列表展示当前分享 + 撤销 ============
        dlg.locator("button:has-text('关闭')").first.click()
        dlg.wait_for(state="detached", timeout=5000)
        page.locator("button:has-text('文件')").first.click()
        page.click("button[title='分享链接管理']")
        dlg.wait_for(timeout=5000)
        # 重开后会先渲染「尚未分享」再异步加载分享信息，等待列表出现
        dlg.locator("text=当前分享链接").wait_for(timeout=5000)
        check("重开显示「当前分享链接」", dlg.locator("text=当前分享链接").count() > 0)
        check("列表含 token 前缀", dlg.locator(f"text={token_part[:8]}").count() > 0)
        check("列表含「创建」时间", dlg.locator("text=创建").count() > 0)
        check("列表含「过期」时间", dlg.locator("text=过期").count() > 0)
        check("徽标「生效中」", dlg.locator("text=生效中").count() > 0)
        check("列表含「撤销」按钮", dlg.locator("button:has-text('撤销')").count() > 0)

        dlg.locator("button:has-text('撤销')").first.click()
        dlg.locator("text=尚未分享").wait_for(timeout=5000)
        check("撤销后回到「尚未分享」", dlg.locator("text=尚未分享").count() > 0)
        check("撤销后 GET 返回 404", api_status(f"/api/flows/{fid}/share", token=token) == 404)
        check("撤销后公开视图失效", api_status(f"/share/{token_part}") == 404)
        dlg.locator("button:has-text('关闭')").first.click()
        dlg.wait_for(state="detached", timeout=5000)

        # ============ 5. 列表页：菜单「管理分享链接…」打开同一弹窗 ============
        page.goto(BASE + "/#/flows")
        page.wait_for_selector("text=新建流程", timeout=10000)
        card = page.locator(f"div[role=link]:has-text('{name0}')").first
        card.wait_for(timeout=10000)
        card.locator("button[title='更多操作']").click()
        page.locator("text=管理分享链接…").wait_for(timeout=5000)
        check("列表页菜单项文案为「管理分享链接…」", page.locator("text=管理分享链接…").count() > 0)
        page.locator("text=管理分享链接…").click()
        dlg.wait_for(timeout=5000)
        check("列表页打开同一管理弹窗", "分享链接管理" in dlg.inner_text())

        # 列表页弹窗内直接生成 + 撤销
        dlg.locator("button:has-text('生成分享链接')").click()
        dlg.locator("text=链接已生成（仅显示一次").wait_for(timeout=5000)
        url2 = dlg.locator("input[readonly]").first.input_value()
        check("列表页弹窗可生成链接", url2.startswith(BASE + "/share/"))
        dlg.locator("button:has-text('撤销')").first.click()
        # A4：破坏性操作需确认 → 确认框确认后回到「尚未分享」
        dlg.locator(".ds-modal-in button:has-text('撤销')").last.click()
        dlg.locator("text=尚未分享").wait_for(timeout=5000)
        check("列表页弹窗可直接撤销", dlg.locator("text=尚未分享").count() > 0)
        dlg.locator("button:has-text('关闭')").first.click()
        dlg.wait_for(state="detached", timeout=5000)

        # ============ 6. 清理 + JS 错误检查 ============
        api(f"/api/flows/{fid}", "DELETE", token=token)
        check("临时流程已清理", True)

        real_errors = [e for e in js_errors if "favicon" not in e.lower() and "Failed to load resource" not in e]
        # 预期 404：弹窗探测「当前无分享」时 GET /api/flows/{id}/share 返回 404（应用已捕获处理）。
        # 因此允许 console 里出现「404 resource」报错，但要求所有 404 响应都落在分享信息探测上。
        bad404 = [u for u in resp404 if "/share" not in u and "favicon" not in u]
        check("无预期外 404 响应", len(bad404) == 0, "; ".join(bad404[:3]))
        check("全程无 JS 错误", len(real_errors) == 0 and len(page_errors) == 0,
              "; ".join((real_errors + page_errors)[:3]))
        browser.close()

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
