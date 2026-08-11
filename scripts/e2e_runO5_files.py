#!/usr/bin/env python3
"""Run O5 E2E 冒烟：文件资产管理页 + 删除引用保护（excel_source）

覆盖（对照卡验收）：
1) API 上传 2 个 CSV → FilesPage 列表可见（文件名/大小/引用徽标=未引用）+
   侧边栏「文件资产」入口存在；
2) 建流程引用文件 A（excel_source config.file_id）→ 刷新后徽标「被 1 个流程引用」；
3) 预览弹窗：前 2 行解析结果（表头 name/amount + Alice/100）；
4) 删除 A：点删除 → 弹窗查出引用 → 红色警示列出流程名 + 按钮变「强制删除」→ 取消；
   API 直删无 force → 409 且 detail 含流程名（服务端拦截）；
   解除引用（删流程）后 → 再点删除 → 普通「删除」确认 → 成功；
5) 文件 B：建第二个引用流程 → 弹窗显式确认「强制删除」→ 成功（force 路径）；
6) 全程 0 JS error；结束清理：删临时流程/文件（SQLite 直删兜底）。

取舍：有引用时默认 409 拦截，必须弹窗显式确认（列出引用流程）后带 force 强删——
保留强删供运维清理孤儿文件，但绝不允许无确认静默删除。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_runO5_files.py [base_url] [api_url] [meta_db]
"""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5180"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8015"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/o5_files_smoke.db"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", raw: bool = False):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=15) as r:
            blob = r.read()
            return r.status, blob if raw else (json.loads(blob) if blob else None)
    except urllib.error.HTTPError as e:
        blob = e.read()
        return e.code, blob if raw else (json.loads(blob) if blob else None)


def upload_csv(token: str, filename: str, text: str) -> int:
    boundary = "----o5boundary"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
        f"Content-Type: text/csv\r\n\r\n{text}\r\n--{boundary}--\r\n"
    ).encode("utf-8")
    req = urllib.request.Request(API + "/api/files", method="POST", data=body)
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())["id"]


def seed():
    """清理旧残留 → 上传 A/B 两个文件 → 返回 (token, a_id, b_id)。"""
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login["access_token"]
    stamp = str(int(time.time()))
    # 旧残留：同名流程/文件（先删流程再删文件，避免被引用）
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("O5文件冒烟"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    _, files = api("/api/files", token=token)
    for f in files:
        if f["filename"].startswith("O5冒烟"):
            api(f"/api/files/{f['id']}?force=true", "DELETE", token=token)
    a_id = upload_csv(token, "O5冒烟_被引用.csv", "name,amount\nAlice,100\nBob,200.5\n")
    b_id = upload_csv(token, "O5冒烟_游离.csv", "city\neast\nwest\n")
    return token, a_id, b_id, stamp


def excel_flow_dsl(file_id: int, name: str) -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "excel_source", "label": name, "config": {"file_id": file_id, "filename": "x.csv"}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def cleanup_db(*file_ids: int):
    """SQLite 直删兜底：清理临时文件资产与运行痕迹。"""
    if not os.path.exists(META_DB):
        return
    conn = sqlite3.connect(META_DB, timeout=10)
    try:
        for fid in file_ids:
            conn.execute("DELETE FROM file_assets WHERE id = ?", (fid,))
        conn.commit()
    finally:
        conn.close()


def main():
    token, a_id, b_id, stamp = seed()
    check("上传文件 A/B", bool(a_id and b_id), f"a={a_id} b={b_id}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        js_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: js_errors.append(str(e)))

        # 登录
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.fill("input:not([type=password])", "admin")
        page.fill("input[type=password]", "admin123")
        page.click("button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=10000)

        # 侧边栏入口 + 文件资产页列表
        page.click('a[href="#/files"]')
        page.wait_for_url("**/#/files", timeout=10000)
        page.wait_for_selector("h1:has-text('文件资产')", timeout=10000)
        page.wait_for_selector(f'[data-testid="file-row-{a_id}"]', timeout=10000)
        page.wait_for_selector(f'[data-testid="file-row-{b_id}"]', timeout=10000)
        check("FilesPage 列表可见 A/B 两行", True)
        row_a = page.locator(f'[data-testid="file-row-{a_id}"]')
        check("行内展示文件名", row_a.locator("text=O5冒烟_被引用.csv").count() == 1)
        badge0 = page.locator(f'[data-testid="file-row-{a_id}"] [data-testid="file-ref-badge"]')
        check("初始徽标=未引用", badge0.get_attribute("data-refs") == "0", badge0.inner_text())
        check("大小列展示 KB", "B" in row_a.inner_text())

        # 预览弹窗：前 2 行解析结果
        page.click(f'[data-testid="file-row-{a_id}"] [data-testid="file-preview-btn"]')
        page.wait_for_selector("text=前 2 行 · 共 2 行", timeout=10000)
        check("预览弹窗展示前 2 行 · 共 2 行", True)
        page.wait_for_selector(".ds-modal-in >> text=Alice", timeout=5000)
        check("预览内容含 Alice/100", page.locator(".ds-modal-in >> text=100").count() >= 1)
        page.click('.ds-modal-in button[title="关闭"]')
        page.wait_for_timeout(400)

        # 建流程引用 A → 刷新 → 徽标=被 1 个流程引用
        flow_name = f"O5文件冒烟-{stamp}"
        st, flow = api("/api/flows", "POST", {"name": flow_name, "dsl": excel_flow_dsl(a_id, "Excel 数据")}, token=token)
        check("建流程引用文件 A", st == 201, f"flow_id={flow['id']}")
        page.reload()
        page.wait_for_selector(f'[data-testid="file-row-{a_id}"]', timeout=10000)
        badge1 = page.locator(f'[data-testid="file-row-{a_id}"] [data-testid="file-ref-badge"]')
        page.wait_for_function(
            "el => el.getAttribute('data-refs') === '1'",
            arg=badge1.element_handle(),
            timeout=10000,
        )
        check("刷新后徽标=被 1 个流程引用", badge1.get_attribute("data-refs") == "1", badge1.inner_text())

        # 删除 A：弹窗查到引用 → 红色警示 + 流程名 + 按钮「强制删除」→ 取消
        page.click(f'[data-testid="file-row-{a_id}"] [data-testid="file-delete-btn"]')
        page.wait_for_selector(f"text=被 1 个流程的 excel_source 节点引用", timeout=10000)
        page.wait_for_selector(f"text={flow_name}", timeout=5000)
        check("删除弹窗列出引用流程名", True)
        confirm_btn = page.locator(".ds-modal-in button:has-text('强制删除')")
        check("确认按钮变「强制删除」", confirm_btn.count() == 1)
        page.click(".ds-modal-in button:has-text('取消')")
        page.wait_for_timeout(400)
        check("取消后文件仍在列表", page.locator(f'[data-testid="file-row-{a_id}"]').count() == 1)

        # 服务端拦截：无 force 直删 → 409 + detail 含流程名
        st, body = api(f"/api/files/{a_id}", "DELETE", token=token)
        check("API 无 force 删除 → 409", st == 409, f"status={st}")
        check("409 detail 含流程名", flow_name in (body or {}).get("detail", ""), str((body or {}).get("detail", ""))[:80])

        # 解除引用（删流程）→ 再删 A：普通确认弹窗 → 成功
        api(f"/api/flows/{flow['id']}", "DELETE", token=token)
        page.click(f'[data-testid="file-row-{a_id}"] [data-testid="file-delete-btn"]')
        page.wait_for_selector("text=没有被任何流程引用", timeout=10000)
        check("解除引用后弹窗无警示文案", page.locator("text=强制删除").count() == 0)
        page.click(".ds-modal-in button:has-text('删除')")
        page.wait_for_selector(f'[data-testid="file-row-{a_id}"]', state="detached", timeout=10000)
        check("解除引用后删除成功（行消失）", True)
        st, _ = api(f"/api/files/{a_id}/refs", token=token)
        check("已删文件 refs → 404", st == 404, f"status={st}")

        # 文件 B：建引用流程 → 弹窗显式确认「强制删除」→ 成功（force 路径）
        flow2_name = f"O5文件冒烟B-{stamp}"
        st, flow2 = api("/api/flows", "POST", {"name": flow2_name, "dsl": excel_flow_dsl(b_id, "Excel 数据")}, token=token)
        page.reload()
        page.wait_for_selector(f'[data-testid="file-row-{b_id}"]', timeout=10000)
        badge_b = page.locator(f'[data-testid="file-row-{b_id}"] [data-testid="file-ref-badge"]')
        page.wait_for_function(
            "el => el.getAttribute('data-refs') === '1'",
            arg=badge_b.element_handle(),
            timeout=10000,
        )
        page.click(f'[data-testid="file-row-{b_id}"] [data-testid="file-delete-btn"]')
        page.wait_for_selector("text=强制删除", timeout=10000)
        page.click(".ds-modal-in button:has-text('强制删除')")
        page.wait_for_selector(f'[data-testid="file-row-{b_id}"]', state="detached", timeout=10000)
        check("显式确认后强制删除成功", True)
        page.screenshot(path="/tmp/o5-files-page.png", full_page=False)

        check("0 JS 错误", len(js_errors) == 0, str(js_errors)[:200])
        browser.close()

    # 清理：删剩余流程 + SQLite 兜底
    _, flows = api("/api/flows", token=token)
    for f in flows:
        if f["name"].startswith("O5文件冒烟"):
            api(f"/api/flows/{f['id']}", "DELETE", token=token)
    cleanup_db(a_id, b_id)
    _, files = api("/api/files", token=token)
    check("清理：无 O5 残留文件/流程", all(f["filename"] != "O5冒烟_被引用.csv" and f["filename"] != "O5冒烟_游离.csv" for f in files))

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
