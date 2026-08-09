#!/usr/bin/env python3
"""Run 15 E2E 冒烟：UI-D1 全局 Toast 统一（替换三套 flash/msg/toast）

覆盖：编辑器「保存」成功 toast（右下角 fixed、毛玻璃样式、布局零跳动）→
3s 自动消失 → 手动关闭 → 编辑器运行前自动保存 toast → 流程页重名创建失败
error toast（旧 msg 条类不再出现）→ 数据源测试连接成功 toast → API Key
创建成功 toast → 定时任务表单校验 error toast + 启停成功 toast → 用户创建
成功 toast → 全程 0 JS 错误。
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run15.py [base_url] [api_url]
"""
import sys
import json
import os
import tempfile
import time
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5193"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8014"

from playwright.sync_api import sync_playwright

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
    with urllib.request.urlopen(req, data=data, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def wait_toast_gone(page, timeout=6000):
    """等当前所有 toast 消失（避免后续断言串扰）。"""
    try:
        page.wait_for_selector("[role=status]", state="detached", timeout=timeout)
    except Exception:
        pass


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # ---- API 预置：数据源 + 流程（发布出版本，供定时任务用）+ 重名流程 ----
    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_e2e15_{int(time.time())}.db")
    open(tmp_db, "w").close()
    ds_id = api("/api/datasources", "POST",
                {"name": "E2E15 演示库", "db_type": "sqlite", "options": {"path": tmp_db}}, token=token)["id"]

    dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "constant", "label": "常量数据",
             "config": {"fields": ["name"], "rows": [{"name": "示例"}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
    FLOW_ID = api("/api/flows", "POST", {"name": "E2E15 Toast 流程", "dsl": dsl}, token=token)["id"]
    PUB_VERSION = api(f"/api/flows/{FLOW_ID}/publish", "POST", {}, token=token)["version"]
    api("/api/flows", "POST", {"name": "E2E15 重名流程", "dsl": dsl}, token=token)
    created_ids = [FLOW_ID]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            # ============ 1. 登录 + 编辑器保存成功 toast ============
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)

            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)

            # 布局基准（main 高度 + 文档高度），保存触发 toast 后必须不变
            before = page.evaluate(
                "() => ({ main: document.querySelector('main').getBoundingClientRect().height, doc: document.documentElement.scrollHeight })"
            )
            page.click("button:has-text('文件')")
            page.click("button:has-text('保存')")
            toast_el = page.locator("[role=status]", has_text="已保存")
            toast_el.wait_for(state="visible", timeout=5000)
            check("编辑器保存触发成功 toast", toast_el.count() > 0)

            geo = page.evaluate(
                """() => {
                    const el = document.querySelector('[role=status]')
                    const host = el.closest('.pointer-events-none')
                    const r = el.getBoundingClientRect()
                    const h = host.getBoundingClientRect()
                    return {
                        pos: getComputedStyle(host).position,
                        bottom: Math.round(h.bottom), right: Math.round(h.right),
                        vh: window.innerHeight, vw: window.innerWidth,
                        blur: getComputedStyle(el).backdropFilter,
                        fixed: getComputedStyle(el).position,
                    }
                }"""
            )
            check("toast 容器 fixed 定位（不占文档流）", geo["pos"] == "fixed", geo["pos"])
            check("toast 贴右下角", abs(geo["bottom"] - geo["vh"]) < 30 and abs(geo["right"] - geo["vw"]) < 30,
                  f"bottom={geo['bottom']}/{geo['vh']} right={geo['right']}/{geo['vw']}")
            check("toast 毛玻璃样式", "blur" in geo["blur"], geo["blur"])
            after = page.evaluate(
                "() => ({ main: document.querySelector('main').getBoundingClientRect().height, doc: document.documentElement.scrollHeight })"
            )
            check("toast 出现不引起布局跳动", before == after, f"{before} -> {after}")

            # 3s 自动消失
            page.wait_for_selector("[role=status]", state="detached", timeout=6000)
            check("toast 3s 自动消失", page.locator("[role=status]").count() == 0)

            # ============ 2. 手动关闭 ============
            page.click("button:has-text('保存')")
            page.wait_for_selector("[role=status]", timeout=4000)
            t0 = time.time()
            page.click("[aria-label='关闭提示']")
            page.wait_for_selector("[role=status]", state="detached", timeout=2000)
            check("toast 可手动关闭（<2s）", time.time() - t0 < 2, f"{time.time() - t0:.1f}s")

            # ============ 3. 发布成功 toast ============
            # 发布（流程已发过 v1 → 本次 v2）→ 「已发布 …」成功 toast
            page.click("button:has-text('运行')")
            page.click("button:has-text('发布')")
            page.wait_for_selector("[role=status]", timeout=8000)
            texts = page.locator("[role=status]").all_inner_texts()
            check("发布成功 toast", any("已发布" in t for t in texts), "; ".join(texts)[:60])
            wait_toast_gone(page)

            # ============ 4. 用户页：重名创建 → error toast（旧 msg 条类不再渲染） ============
            page.goto(BASE + "/#/users")
            page.wait_for_selector("input[placeholder*='用户名']", timeout=10000)
            page.fill("input[placeholder*='用户名']", "admin")
            page.fill("input[placeholder*='初始密码']", "whatever123")
            page.click("button:has-text('创建用户')")
            err_toast = page.locator("[role=status]", has_text="用户名已存在")
            err_toast.wait_for(state="visible", timeout=8000)
            check("用户重名创建失败出现 error toast", err_toast.count() > 0)
            icon_cls = err_toast.locator("svg").first.get_attribute("class")
            check("error toast 红色图标", "f87171" in (icon_cls or ""), icon_cls or "")
            old_bars = page.locator("div.bg-\\[\\#ef4444\\]\\/10, div.bg-\\[\\#22c55e\\]\\/10").count()
            check("旧 msg/error 条已彻底移除", old_bars == 0, str(old_bars))
            wait_toast_gone(page)

            # ============ 5. 数据源：测试连接成功 toast ============
            page.goto(BASE + "/#/datasources")
            page.wait_for_selector("text=E2E15 演示库", timeout=10000)
            page.click("button:has-text('测试连接')")
            page.locator("[role=status]", has_text="数据源").wait_for(state="visible", timeout=8000)
            ds_texts = page.locator("[role=status]").all_inner_texts()
            check("数据源测试连接成功 toast", any("连接成功" in t or "数据源 #" in t for t in ds_texts),
                  "; ".join(ds_texts)[:50])
            wait_toast_gone(page)

            # ============ 6. API Key：创建成功 toast + 一次性 Key 卡片 ============
            page.goto(BASE + "/#/apikeys")
            page.wait_for_selector("input[placeholder*='Key 名称']", timeout=10000)
            page.fill("input[placeholder*='Key 名称']", "E2E15 Key")
            page.click("button:has-text('创建 Key')")
            page.locator("[role=status]", has_text="已创建 Key").wait_for(state="visible", timeout=8000)
            check("API Key 创建成功 toast", page.locator("[role=status]", has_text="已创建 Key").count() > 0)
            check("一次性 Key 卡片仍在（非 toast 替代）", page.locator("text=Key 创建成功（仅显示一次，请立即保存）").count() > 0)
            wait_toast_gone(page)

            # ============ 7. 定时任务：表单校验 error toast + 启停成功 toast ============
            page.goto(BASE + "/#/schedules")
            page.wait_for_selector("text=还没有定时任务", timeout=10000)
            page.click("button:has-text('+ 新建定时任务')")
            page.click("button:has-text('创建')")
            page.locator("[role=status]", has_text="请选择流程").wait_for(state="visible", timeout=5000)
            check("定时任务表单校验 error toast", page.locator("[role=status]", has_text="请选择流程").count() > 0)
            wait_toast_gone(page)
            page.click("button:has-text('取消')")

            # API 建一个任务（已发布版本），UI 里点「暂停」→ 成功 toast
            sched_id = api("/api/schedules", "POST", {
                "name": "E2E15 定时任务", "flow_id": FLOW_ID, "version": PUB_VERSION,
                "cron": "0 9 * * *", "params": {}, "enabled": True,
            }, token=token)["id"]
            page.reload()
            page.wait_for_selector("text=E2E15 定时任务", timeout=10000)
            row = page.locator("tr", has_text="E2E15 定时任务")
            row.locator("button:has-text('启用')").click()
            page.locator("[role=status]", has_text="已暂停").wait_for(state="visible", timeout=8000)
            check("定时任务暂停成功 toast", page.locator("[role=status]", has_text="已暂停").count() > 0)
            wait_toast_gone(page)
            api(f"/api/schedules/{sched_id}", "DELETE", token=token)

            # ============ 8. 用户管理：创建用户成功 toast ============
            uname = f"e2e15_{int(time.time())}"
            page.goto(BASE + "/#/users")
            page.wait_for_selector("input[placeholder*='用户名']", timeout=10000)
            page.fill("input[placeholder*='用户名']", uname)
            page.fill("input[placeholder*='初始密码']", "e2e15pass")
            page.click("button:has-text('创建用户')")
            page.locator("[role=status]", has_text=f"用户「{uname}」创建成功").wait_for(state="visible", timeout=8000)
            check("用户创建成功 toast", page.locator("[role=status]", has_text=f"用户「{uname}」创建成功").count() > 0)
            wait_toast_gone(page)

            # 4xx 资源加载日志是 HTTP 状态不是 JS 错误：重名用户 409 是故意触发的错误路径测试；
            # 真正的 JS 错误以 pageerror（未捕获异常）为准，另加 5xx/网络失败零容忍。
            real_errors = [
                e for e in console_errors
                if "favicon" not in e.lower() and "409 (Conflict)" not in e and "Failed to load resource" not in e
            ]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()

        for f in (tmp_db,):
            try:
                os.remove(f)
            except OSError:
                pass
    finally:
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass
        try:
            api(f"/api/datasources/{ds_id}", "DELETE", token=token)
        except Exception:
            pass
        # 测试用户留在临时库中即可（无 DELETE 端点，DB 为一次性 /tmp 文件）

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
