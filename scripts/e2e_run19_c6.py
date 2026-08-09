#!/usr/bin/env python3
"""Run 19 E2E 冒烟：UI-C6 跨流程粘贴剪贴板提示（来源标记 + toast）

覆盖：
1) 流程 A 内 Ctrl+C：localStorage 写入来源标记 datasail:clipboard-src = {flowId: A, ts}；
2) 同流程 Ctrl+V：正常粘贴（节点数 +1）；
3) 篡改标记为其他流程后 Ctrl+V：阻止粘贴 + toast「剪贴板内容来自其他流程，可在原流程粘贴后另存/导出导入」，节点数不变；
4) 重新 Ctrl+C 恢复标记后 Ctrl+V：恢复可粘贴；
5) 真实跨流程（系统剪贴板通道）：进入流程 B 后 Ctrl+V → 阻止 + toast，节点数不变；
6) 回到流程 A 粘贴：恢复成功（来源一致）；
7) 全程 0 JS 错误；结束清理（删除临时流程 + 来源标记键）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run19_c6.py [base_url] [api_url]
"""
import json
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5186"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8026"

SRC_KEY = "datasail:clipboard-src"
C6_TOAST = "剪贴板内容来自其他流程，可在原流程粘贴后另存/导出导入"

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
    with urllib.request.urlopen(req, data=data, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def dsl_with(n: int) -> dict:
    """n 个节点的简单 DSL（开始 + 后续 output 节点）"""
    nodes = [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 40, "y": 200}}
    ]
    for i in range(2, n + 1):
        nodes.append(
            {"id": f"n{i}", "type": "output", "label": f"输出{i}", "config": {"fields": []}, "position": {"x": 320 * (i - 1), "y": 200}}
        )
    return {"nodes": nodes, "edges": []}


def src_marker(page) -> dict | None:
    raw = page.evaluate(f"localStorage.getItem('{SRC_KEY}')")
    if not raw:
        return None
    try:
        v = json.loads(raw)
        return v if isinstance(v, dict) and "flowId" in v else None
    except Exception:
        return None


def main():
    stamp = str(int(time.time()))
    name_a = f"C6冒烟A-{stamp}"
    name_b = f"C6冒烟B-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
        page = ctx.new_page()
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # ============ 0. 登录 ============
        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=10000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/flows", timeout=10000)
        page.wait_for_selector("text=新建流程", timeout=10000)
        check("admin 登录成功", "/#/flows" in page.url)

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        f_a = api("/api/flows", "POST", {"name": name_a, "description": "", "dsl": dsl_with(2)}, token)
        f_b = api("/api/flows", "POST", {"name": name_b, "description": "", "dsl": dsl_with(1)}, token)
        fid_a, fid_b = f_a.get("id"), f_b.get("id")
        check("创建流程 A（2 节点）", bool(fid_a), f"id={fid_a}")
        check("创建流程 B（1 节点）", bool(fid_b), f"id={fid_b}")

        # 剪贴板可用性探测（真实跨流程通道依赖系统剪贴板）
        probe = page.evaluate(
            "navigator.clipboard.writeText('c6-probe').then(() => navigator.clipboard.readText())"
        )
        clip_ok = probe == "c6-probe"
        check("系统剪贴板可用（headless 权限探测）", clip_ok, "readText=" + repr(probe))

        try:
            # ============ 1. 流程 A：Ctrl+C 写入来源标记 ============
            page.goto(BASE + f"/#/flows/{fid_a}")
            page.wait_for_selector(".react-flow__node", timeout=10000)
            page.wait_for_timeout(600)
            count0 = page.locator(".react-flow__node").count()
            check("流程 A 画布 2 节点", count0 == 2, str(count0))

            page.locator(".react-flow__node").first.click()
            page.wait_for_timeout(200)
            page.keyboard.press("Control+c")
            page.wait_for_timeout(400)
            m = src_marker(page)
            check("Ctrl+C 后来源标记写入 localStorage", bool(m) and m.get("flowId") == fid_a, json.dumps(m, ensure_ascii=False))
            check("复制 toast 出现", page.get_by_text("已复制 1 个节点").count() >= 1)

            # ============ 2. 同流程 Ctrl+V：正常粘贴 ============
            page.keyboard.press("Control+v")
            page.wait_for_timeout(600)
            count1 = page.locator(".react-flow__node").count()
            check("同流程粘贴成功（节点 +1）", count1 == count0 + 1, str(count1))
            check("粘贴 toast 出现", page.get_by_text("已粘贴 1 个节点").count() >= 1)

            # ============ 3. 标记被改为其他流程 → 阻止粘贴 + toast ============
            page.evaluate(
                f"localStorage.setItem('{SRC_KEY}', JSON.stringify({{flowId: {fid_b}, ts: Date.now()}}))"
            )
            page.keyboard.press("Control+v")
            page.wait_for_timeout(600)
            count2 = page.locator(".react-flow__node").count()
            check("跨流程标记：节点数不变（已阻止）", count2 == count1, str(count2))
            check("跨流程 toast 提示出现", page.get_by_text(C6_TOAST).count() >= 1)

            # ============ 4. 重新 Ctrl+C（标记回到本流程）→ 恢复可粘贴 ============
            page.locator(".react-flow__node").first.click()
            page.wait_for_timeout(200)
            page.keyboard.press("Control+c")
            page.wait_for_timeout(400)
            m2 = src_marker(page)
            check("重新复制后标记回到流程 A", bool(m2) and m2.get("flowId") == fid_a, json.dumps(m2, ensure_ascii=False))
            page.keyboard.press("Control+v")
            page.wait_for_timeout(600)
            count3 = page.locator(".react-flow__node").count()
            check("标记恢复后粘贴成功（节点 +1）", count3 == count2 + 1, str(count3))

            # ============ 5. 真实跨流程：切到流程 B 后 Ctrl+V（系统剪贴板通道） ============
            page.goto(BASE + f"/#/flows/{fid_b}")
            page.wait_for_selector(".react-flow__node", timeout=10000)
            page.wait_for_timeout(800)
            b0 = page.locator(".react-flow__node").count()
            check("流程 B 画布 1 节点", b0 == 1, str(b0))
            page.keyboard.press("Control+v")
            page.wait_for_timeout(800)
            b1 = page.locator(".react-flow__node").count()
            mb = src_marker(page)
            if clip_ok:
                check("跨流程粘贴被阻止（节点数不变）", b1 == b0, str(b1))
                check("跨流程 toast 提示出现（B）", page.get_by_text(C6_TOAST).count() >= 1)
            else:
                # 剪贴板不可用：走不到携带内容的跨流程粘贴路径（空剪贴板提示是原有行为）
                check("跨流程粘贴被阻止（节点数不变）", b1 == b0, str(b1))
                check("剪贴板不可用时的原有提示（非 C6 toast）", page.get_by_text("剪贴板中没有可粘贴的节点").count() >= 1)
            check("来源标记仍指向流程 A", bool(mb) and mb.get("flowId") == fid_a, json.dumps(mb, ensure_ascii=False))

            # ============ 6. 回到流程 A：来源一致 → 粘贴成功 ============
            page.goto(BASE + f"/#/flows/{fid_a}")
            page.wait_for_selector(".react-flow__node", timeout=10000)
            page.wait_for_timeout(800)
            a0 = page.locator(".react-flow__node").count()
            page.keyboard.press("Control+v")
            page.wait_for_timeout(800)
            a1 = page.locator(".react-flow__node").count()
            check("回到流程 A 粘贴成功（节点 +1）", a1 == a0 + 1, f"{a0}->{a1}")
        finally:
            # ============ 清理 ============
            try:
                api(f"/api/flows/{fid_a}", "DELETE", token=token)
                api(f"/api/flows/{fid_b}", "DELETE", token=token)
                print("  INFO 已删除临时流程")
            except Exception as e:
                print(f"  WARN 清理失败: {e}")

        # ============ 7. JS 错误 ============
        time.sleep(1)
        check("全程 0 JS console error", len(js_errors) == 0, f"{len(js_errors)} 条: {js_errors[:3]}")
        check("全程 0 pageerror", len(page_errors) == 0, f"{len(page_errors)} 条: {page_errors[:3]}")

        browser.close()

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    for n in failed:
        print(f"  FAILED: {n}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
