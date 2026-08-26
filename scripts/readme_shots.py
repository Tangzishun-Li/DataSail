"""README 配图脚本（v2）：截取真实页面截图 → docs/assets/*.png，与 README 引用对齐"""
import hashlib
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://localhost:5173/#"  # HashRouter — vite dev only binds localhost
API  = "http://127.0.0.1:8000"
OUT  = Path(__file__).resolve().parent.parent / "docs" / "assets"
OUT.mkdir(parents=True, exist_ok=True)

import json
import urllib.request
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def _api(method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"{API}{path}", data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    return json.load(_opener.open(req))

token = _api("POST", "/api/auth/login", {"username": "admin", "password": "admin123"})["access_token"]
print("login ok, token len", len(token))

# 命名与 README.md 引用完全对齐
SHOTS = [
    # (hash 路由,          README 文件名,            等待选择器,              额外秒)
    ("/flows/4",          "canvas-flow-editor.png", ".react-flow__node", 5),
    ("/dashboard",        "dashboard.png",          None,                 3),
    ("/orgs",             "orgspace.png",           None,                 3),
    ("/monitor",          "monitor.png",            None,                 3),
    ("/forms",            "forms.png",              None,                 3),
]

results = []
with sync_playwright() as p:
    browser = p.chromium.launch(args=["--no-proxy-server"])
    ctx = browser.new_context(viewport={"width": 1600, "height": 900}, device_scale_factor=2)
    ctx.add_init_script(f"window.localStorage.setItem('datasail_token', '{token}')")
    page = ctx.new_page()
    page_errors = []
    page.on("pageerror", lambda e: page_errors.append(str(e)[:120]))

    for route, fname, sel, extra in SHOTS:
        url = BASE + route
        page.goto(url, wait_until="networkidle")
        if sel:
            try:
                page.wait_for_selector(sel, timeout=15000)
            except Exception as e:
                print(f"  ⚠ selector timeout ({sel}): {e}")
        time.sleep(extra)
        out_path = OUT / fname
        page.screenshot(path=str(out_path))
        md5 = hashlib.md5(out_path.read_bytes()).hexdigest()[:8]
        size_kb = out_path.stat().st_size // 1024
        title = page.title() or page.url
        print(f"  ✓ {fname}: {size_kb}KB  md5={md5}  title={title}")
        results.append((fname, md5, size_kb))

    browser.close()
    print("JS errors:", page_errors if page_errors else "none")

# 重复性检测
md5s = [r[1] for r in results]
dupes = [m for m in md5s if md5s.count(m) > 1]
if dupes:
    print(f"\n❌ 重复截图! md5={set(dupes)}")
else:
    print(f"\n✅ 全部 {len(results)} 张截图无重复")
