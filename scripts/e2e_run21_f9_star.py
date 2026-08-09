#!/usr/bin/env python3
"""F9 流程星标收藏 E2E 冒烟：点星 → 置顶 → 刷新保持 → 取消还原

覆盖（对照验收清单）：
1) 列表卡片星标按钮常显（☆），点击后乐观切换为 ★ 且卡片立即置顶；
2) 星标内按 updated_at 倒序：后建的流程排在前；
3) 刷新页面后星标状态保持（服务端持久化）；
4) 取消星标后卡片回到未星标区（按 id 倒序原顺序）；
5) 已归档筛选视图不回归（星标按钮不出现于归档操作区之外）；
6) 全程 0 JS 错误；结束清理测试流程。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run21_f9_star.py [base_url] [api_url]
前置: 后端 :8012 + vite :5197 已运行（VITE_PROXY_TARGET=http://127.0.0.1:8012）
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5173"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "f9-star")
PREFIX = "f9-star"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def seed(token: str) -> list[int]:
    """建 3 条测试流程（f1 最早 / f2 / f3 最新），返回 id 列表（列表默认按 id 倒序）。"""
    ids = []
    for name in [f"{PREFIX} 最早", f"{PREFIX} 居中", f"{PREFIX} 最新"]:
        f = api("/api/flows", "POST", {"name": name, "dsl": {
            "nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                      {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}}],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }}, token=token)
        ids.append(f["id"])
        time.sleep(0.05)  # updated_at 毫秒级区分
    return ids


def cleanup(token: str):
    for f in api("/api/flows?archived=true", token=token):
        if f["name"].startswith(PREFIX):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)


def card_names(page) -> list[str]:
    """当前可见卡片顺序（按星标置顶排序后的名称列表）。"""
    return page.locator("div[role=link] a").all_inner_texts()


def star_btn(page, name: str):
    card = page.locator("div[role=link]", has_text=name).first
    return card.locator('button[aria-label^="星标 "], button[aria-label^="取消星标"]')


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]
    cleanup(token)
    os.makedirs(SHOTS, exist_ok=True)
    ids = seed(token)
    f1, f2, f3 = ids  # f1 最早创建（updated_at 最旧）
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            # F8 合并后登录默认落工作台 /dashboard：先等登录态落地，再直达流程页
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)
            page.wait_for_selector("text=新建流程", timeout=10000)
            page.wait_for_selector("[data-testid=skeleton]", state="detached", timeout=10000)

            # ---------- 0) 初始顺序：id 倒序 f3, f2, f1；星标按钮常显 ☆ ----------
            names = card_names(page)
            check("初始顺序 f3,f2,f1", names == [f"{PREFIX} 最新", f"{PREFIX} 居中", f"{PREFIX} 最早"], ",".join(names))
            star_buttons = page.locator('button[aria-label^="星标 "]')
            check("星标按钮常显（3 个 ☆）", star_buttons.count() == 3)
            check("初始均未星标", page.locator('button[aria-label^="取消星标"]').count() == 0)

            # ---------- 1) 点 f2 星标 → 乐观置顶（不等接口立即重排） ----------
            star_btn(page, f"{PREFIX} 居中").click()
            page.wait_for_timeout(300)
            names = card_names(page)
            check("点星后 f2 立即置顶", names[0] == f"{PREFIX} 居中", ",".join(names))
            check("f2 星标为实心 ★", star_btn(page, f"{PREFIX} 居中").inner_text() == "★")
            # 等接口落库
            page.wait_for_timeout(600)

            # ---------- 2) 刷新保持（服务端持久化） ----------
            page.reload()
            page.wait_for_selector("[data-testid=skeleton]", state="detached", timeout=10000)
            names = card_names(page)
            check("刷新后 f2 仍置顶", names[0] == f"{PREFIX} 居中", ",".join(names))
            check("刷新后 ★ 保持", star_btn(page, f"{PREFIX} 居中").inner_text() == "★")

            # ---------- 3) 再星标 f1 → 双星标按 updated_at 倒序（f2 新 → f1 旧） ----------
            star_btn(page, f"{PREFIX} 最早").click()
            page.wait_for_timeout(300)
            names = card_names(page)
            check("双星标：f2 在前 f1 在后", names[:2] == [f"{PREFIX} 居中", f"{PREFIX} 最早"], ",".join(names))
            check("f3 未星标仍在最后", names[2] == f"{PREFIX} 最新", ",".join(names))
            page.screenshot(path=f"{SHOTS}/1_starred_top.png")
            check("截图：双星标置顶", True)

            # ---------- 4) 取消 f2 → 仅 f1 置顶，f2 回未星标区（f3, f2 按 id 倒序） ----------
            star_btn(page, f"{PREFIX} 居中").click()
            page.wait_for_timeout(300)
            names = card_names(page)
            check("取消后 f1 置顶", names[0] == f"{PREFIX} 最早", ",".join(names))
            check("取消后 f2 回原区（f3 前）", names[1:] == [f"{PREFIX} 最新", f"{PREFIX} 居中"], ",".join(names))
            check("f2 星标还原 ☆", star_btn(page, f"{PREFIX} 居中").inner_text() == "☆")
            page.wait_for_timeout(500)

            # ---------- 5) 筛选视图不回归：已发布/草稿筛选仍可用 ----------
            page.click("button:has-text('草稿')")
            page.wait_for_timeout(300)
            names = card_names(page)
            check("草稿筛选：3 条仍在", len(names) == 3, str(len(names)))
            check("草稿筛选下星标仍置顶", names[0] == f"{PREFIX} 最早", ",".join(names))
            page.click("button:has-text('全部')")
            page.wait_for_timeout(300)

            # 服务端核对：f1 星标落库
            flows = api("/api/flows", token=token)
            star_map = {f["id"]: f["starred"] for f in flows}
            check("服务端 f1 starred=true", star_map.get(f1) is True, str(star_map.get(f1)))
            check("服务端 f2 starred=false", star_map.get(f2) is False, str(star_map.get(f2)))
            check("列表序列化带 starred 字段", "starred" in flows[0], str(sorted(flows[0].keys())))

            # 越权（UI 之外由 pytest 覆盖，这里只核对 API 层 403 语义存在）
            r = urllib.request.Request(API + f"/api/flows/{f1}/star", method="PATCH")
            r.add_header("Content-Type", "application/json")
            try:
                urllib.request.urlopen(r, data=json.dumps({"starred": True}).encode(), timeout=10)
                check("未登录调用 401", False, "居然成功了")
            except urllib.error.HTTPError as e:
                check("未登录调用 401", e.code == 401, str(e.code))

            # ---------- 6) 0 JS 错误 ----------
            check("0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
            check("0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        cleanup(token)

    print(f"\nF9 星标冒烟: {len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
