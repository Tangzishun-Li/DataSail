#!/usr/bin/env python3
"""README 配图一键重截：起好前后端后运行本脚本即可。

前置：
  cd backend && env -u PYTHONPATH .venv/bin/python -m uvicorn app.main:app --port 8000 &
  cd frontend && npm run dev -- --host 127.0.0.1 --port 5173 &

用法：
  env -u PYTHONPATH .venv/bin/python scripts/screenshot_readme.py
产物：docs/assets/*.png（README 首屏引用，改版后重跑即可更新）
"""
import json
import pathlib
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "assets"
OUT.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:5173"
API = "http://127.0.0.1:8000"

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 本地直连


def api(path, token=None, method=None, body=None):
    req = urllib.request.Request(
        API + path,
        data=json.dumps(body).encode() if body else None,
        headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})},
        method=method or ("POST" if body else "GET"),
    )
    return json.loads(opener.open(req, timeout=5).read())


def main():
    tok = api("/api/auth/login", body={"username": "admin", "password": "admin123"})["access_token"]

    # 素材准备：确保有一个演示组织（幂等）
    orgs = api("/api/orgs", tok)["orgs"]
    demo = next((o for o in orgs if o["name"] == "演示组织"), None)
    if demo is None:
        demo = api("/api/orgs", tok, method="POST", body={"name": "演示组织", "description": "README 配图用"})
        print("已创建演示组织 id=", demo.get("id"))
    else:
        print("演示组织已存在 id=", demo.get("id"))
    assert isinstance(demo, dict) and demo.get("id"), "演示组织创建失败"

    # 选一个像样的流程当画布主角（优先业务样例名）
    flows = api("/api/flows", tok)
    items = flows.get("items") if isinstance(flows, dict) else flows
    prefer = ["库存", "销售", "电商", "汇总"]
    flow = next((f for f in items if any(k in f["name"] for k in prefer)), items[0])
    print("画布主角流程:", flow["id"], flow["name"])

    shots = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 860}, device_scale_factor=2)
        page = ctx.new_page()

        # 登录
        page.goto(BASE + "/", wait_until="networkidle")
        page.fill('input[autocomplete="username"]', "admin")
        page.fill('input[type="password"]', "admin123")
        page.keyboard.press("Enter")
        page.wait_for_url("**/dashboard", timeout=15000)

        # 1) 流程画布编辑器（首图）
        page.goto(f"{BASE}/#/flows/{flow['id']}", wait_until="networkidle")
        try:
            page.wait_for_selector(".react-flow__node", timeout=10000)
            page.wait_for_timeout(1200)
        except Exception:
            page.wait_for_timeout(2500)
        shots.append(("canvas-flow-editor.png", "React Flow 流程画布——可视化编排数据流"))

        # 2) 运维监控
        page.goto(BASE + "/#/monitor", wait_until="networkidle")
        page.wait_for_timeout(1200)
        shots.append(("monitor.png", "运维监控——运行量/成功率/耗时一页看全"))

        # 3) 组织空间详情（orgspace 主打）
        page.goto(f"{BASE}/#/orgs/{demo['id']}", wait_until="networkidle")
        page.wait_for_timeout(1200)
        shots.append(("orgspace.png", "组织空间——成员/角色/邀请/资源总览"))

        # 4) 表单收集列表
        page.goto(BASE + "/#/forms", wait_until="networkidle")
        page.wait_for_timeout(1200)
        shots.append(("forms.png", "收集模块——表单/模板市场/统计"))

        for fname, _ in shots:
            page.screenshot(path=str(OUT / fname), full_page=False)
            print("saved:", OUT / fname)
        browser.close()


if __name__ == "__main__":
    main()
