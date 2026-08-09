#!/usr/bin/env python3
"""Run 14 E2E 冒烟：C5 节点分组 + 批量操作 逐项验证

覆盖验收点：
- 框选多选 → 工具栏「创建分组」（命名/选色）→ 分组随 DSL 持久化
- 分组重命名 / 改色 / 折叠（成员节点隐藏）/ 展开
- 组内拖动任意节点 → 整组偏移同步
- 批量对齐（左对齐）→ 多选复制（Ctrl+C/V，连线重映射）→ 批量删除（分组剪枝）
- undo/redo 覆盖分组操作
- 老流程（无 groups）打开无异常
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run14.py [base_url] [api_url]
"""
import sys
import json
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8013"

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
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 专用测试流程：6 节点（位置故意散乱），供框选/分组/对齐/复制/删除
    def mk_dsl(prefix: str = "") -> dict:
        ids = [f"{prefix}n{i}" for i in range(1, 7)]
        nodes = [
            {"id": ids[0], "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 48, "y": 320}},
            {"id": ids[1], "type": "constant", "label": "常量A", "config": {"fields": ["a"], "rows": [{"a": 1}]}, "position": {"x": 320, "y": 96}},
            {"id": ids[2], "type": "transform", "label": "转换B", "config": {"operation": "filter", "rules": []}, "position": {"x": 620, "y": 208}},
            {"id": ids[3], "type": "transform", "label": "转换C", "config": {"operation": "filter", "rules": []}, "position": {"x": 320, "y": 400}},
            {"id": ids[4], "type": "constant", "label": "常量D", "config": {"fields": ["b"], "rows": [{"b": 2}]}, "position": {"x": 620, "y": 512}},
            {"id": ids[5], "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 960, "y": 320}},
        ]
        edges = [
            {"id": f"{prefix}e1", "source": ids[0], "target": ids[1]},
            {"id": f"{prefix}e2", "source": ids[1], "target": ids[2]},
            {"id": f"{prefix}e3", "source": ids[0], "target": ids[3]},
            {"id": f"{prefix}e4", "source": ids[3], "target": ids[4]},
            {"id": f"{prefix}e5", "source": ids[2], "target": ids[5]},
            {"id": f"{prefix}e6", "source": ids[4], "target": ids[5]},
        ]
        return {"nodes": nodes, "edges": edges}

    created = api("/api/flows", "POST", {"name": "E2E C5 分组流程", "description": "", "dsl": mk_dsl()}, token=token)
    FLOW_ID = created["id"]
    # 老流程兼容：不带 groups 键
    old = api("/api/flows", "POST", {"name": "E2E C5 老流程", "description": "", "dsl": mk_dsl("o")}, token=token)
    OLD_ID = old["id"]
    created_ids = [FLOW_ID, OLD_ID]

    def dsl_of(fid: int) -> dict:
        return api(f"/api/flows/{fid}/dsl", token=token)

    def pos_of(d: dict, nid: str) -> dict:
        return next(n["position"] for n in d["nodes"] if n["id"] == nid)

    def save_wait():
        """Ctrl+S 保存（画布变更只在保存后进入 API 存储）。"""
        page.keyboard.press("Control+s")
        page.wait_for_timeout(700)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 1000}, permissions=["clipboard-read", "clipboard-write"])
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

            # 登录
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)

            # ============ 1. 打开流程：画布渲染 + 无分组 ============
            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1200)
            check("画布渲染 6 个节点", page.locator(".react-flow__node").count() == 6,
                  str(page.locator(".react-flow__node").count()))
            check("初始无分组标题条", page.locator("text=数据准备区").count() == 0)

            # ============ 2. 框选 3 个节点 → 创建分组 ============
            # 用节点实际包围盒算出框选矩形（框住 n2/n3/n4：常量A/转换B/转换C）
            boxes = {}
            for nid in ["n2", "n3", "n4"]:
                bb = page.locator(f'.react-flow__node[data-id="{nid}"]').bounding_box()
                boxes[nid] = bb
            xs = [boxes[k]["x"] for k in boxes]
            ys = [boxes[k]["y"] for k in boxes]
            pane = page.locator(".react-flow__pane").bounding_box()
            sx = max(min(xs) - 30, pane["x"] + 5)
            sy = max(min(ys) - 30, pane["y"] + 5)
            ex = min(max(xs) + max(boxes[k]["width"] for k in boxes) + 30, pane["x"] + pane["width"] - 5)
            ey = min(max(ys) + max(boxes[k]["height"] for k in boxes) + 30, pane["y"] + pane["height"] - 5)
            page.mouse.move(sx, sy)
            page.mouse.down()
            page.mouse.move(ex, ey, steps=12)
            page.mouse.up()
            page.wait_for_timeout(400)
            sel_count = page.locator(".react-flow__node.selected").count()
            check("框选后 3 个节点处于选中态", sel_count == 3, str(sel_count))

            # 编辑功能区 → 创建分组 → 弹窗命名/选色
            page.click("text=编辑")
            page.wait_for_timeout(300)
            page.click("button:has-text('创建分组')")
            page.wait_for_selector("text=创建分组", timeout=5000)
            page.fill("input[placeholder*='分组名称']", "数据准备区")
            page.click("button[title='#10b981']")  # 绿色
            page.click("div.fixed.inset-0 button:text-is('创建')")
            page.wait_for_timeout(500)
            page.keyboard.press("Control+s")  # 保存后再核对 DSL
            page.wait_for_timeout(700)
            d = dsl_of(FLOW_ID)
            gs = d.get("groups", [])
            check("DSL 已写入分组", len(gs) == 1 and gs[0]["label"] == "数据准备区", json.dumps(gs, ensure_ascii=False)[:120])
            check("分组包含框选的 3 个节点", sorted(gs[0]["node_ids"]) == ["n2", "n3", "n4"] if gs else False)
            check("分组颜色为所选绿色", gs and gs[0]["color"] == "#10b981")
            check("画布出现分组标题条", page.locator("text=数据准备区").count() >= 1)

            # ============ 3. 分组随保存持久化（Ctrl+S）+ 重载仍在 ============
            page.keyboard.press("Control+s")
            page.wait_for_timeout(800)
            check("保存后分组仍在 DSL", len(dsl_of(FLOW_ID).get("groups", [])) == 1)
            page.reload()
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1000)
            check("重载后分组标题条恢复", page.locator("text=数据准备区").count() >= 1)
            check("重载后节点数仍为 6", page.locator(".react-flow__node").count() == 6)

            # ============ 4. 重命名 / 改色 ============
            page.click("button[title*='重命名 / 改色']")
            page.wait_for_selector("text=编辑分组", timeout=5000)
            page.fill("input[placeholder*='分组名称']", "清洗区")
            page.click("button[title='#f59e0b']")  # 橙色
            page.click("div.fixed.inset-0 button:text-is('保存')")
            page.wait_for_timeout(500)
            page.keyboard.press("Control+s")
            page.wait_for_timeout(700)
            d = dsl_of(FLOW_ID)
            check("重命名生效", d["groups"][0]["label"] == "清洗区", d["groups"][0]["label"])
            check("改色生效", d["groups"][0]["color"] == "#f59e0b")
            check("画布标题条已更新", page.locator("text=清洗区").count() >= 1)

            # ============ 5. 折叠 / 展开 ============
            page.click("button[title='折叠分组（成员节点隐藏）']")
            page.wait_for_timeout(500)
            hidden_gone = all(page.locator(f'.react-flow__node[data-id="{nid}"]').count() == 0 for nid in ["n2", "n3", "n4"])
            check("折叠后成员节点隐藏", hidden_gone)
            check("折叠后分组只剩标题条", page.locator("text=清洗区").count() >= 1)
            page.keyboard.press("Control+s")
            page.wait_for_timeout(700)
            check("折叠状态写入 DSL", dsl_of(FLOW_ID)["groups"][0].get("collapsed") is True)
            check("折叠后非成员节点仍在", page.locator('.react-flow__node[data-id="n1"]').count() == 1)
            page.click("button[title='展开分组']")
            page.wait_for_timeout(500)
            check("展开后成员节点恢复", all(page.locator(f'.react-flow__node[data-id="{nid}"]').count() == 1 for nid in ["n2", "n3", "n4"]))
            save_wait()
            check("展开状态写回 DSL", dsl_of(FLOW_ID)["groups"][0].get("collapsed") is False)

            # ============ 6. 组内整体移动（拖 n3，n2/n4 同步平移） ============
            before = {nid: pos_of(dsl_of(FLOW_ID), nid) for nid in ["n2", "n3", "n4"]}
            bb3 = page.locator('.react-flow__node[data-id="n3"]').bounding_box()
            page.mouse.move(bb3["x"] + bb3["width"] / 2, bb3["y"] + bb3["height"] / 2)
            page.mouse.down()
            page.mouse.move(bb3["x"] + bb3["width"] / 2 + 96, bb3["y"] + bb3["height"] / 2 + 64, steps=10)
            page.mouse.up()
            page.wait_for_timeout(600)
            save_wait()
            after = {nid: pos_of(dsl_of(FLOW_ID), nid) for nid in ["n2", "n3", "n4"]}
            moved_all = all(after[nid] != before[nid] for nid in ["n2", "n3", "n4"])
            dxs = [after[nid]["x"] - before[nid]["x"] for nid in ["n2", "n3", "n4"]]
            dys = [after[nid]["y"] - before[nid]["y"] for nid in ["n2", "n3", "n4"]]
            consistent = moved_all and max(dxs) - min(dxs) <= 16 and len(set(dys)) == 1
            check("组内拖动任意节点 → 整组偏移同步", consistent,
                  json.dumps({k: [before[k], after[k]] for k in before}, ensure_ascii=False)[:160])

            # ============ 7. 对齐（Cmd 多选 3 节点 → 左对齐） ============
            page.mouse.click(pane["x"] + pane["width"] / 2, pane["y"] + 40)  # 空白处取消选择
            page.wait_for_timeout(300)
            bb2 = page.locator('.react-flow__node[data-id="n2"]').bounding_box()
            page.mouse.click(bb2["x"] + bb2["width"] / 2, bb2["y"] + bb2["height"] / 2)
            for nid in ["n5", "n3"]:
                bb = page.locator(f'.react-flow__node[data-id="{nid}"]').bounding_box()
                page.keyboard.down("Meta")
                page.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
                page.keyboard.up("Meta")
            page.wait_for_timeout(300)
            page.click("text=编辑")
            page.wait_for_timeout(200)
            page.click("button:has-text('对齐')")
            page.wait_for_selector("text=左对齐", timeout=5000)
            page.click("text=左对齐")
            page.wait_for_timeout(500)
            save_wait()
            d = dsl_of(FLOW_ID)
            xs_after = {nid: pos_of(d, nid)["x"] for nid in ["n2", "n5", "n3"]}
            check("左对齐后 3 节点 x 相同", len(set(xs_after.values())) == 1, json.dumps(xs_after))

            # ============ 8. 组内自动布局（点分组标题选中 → 组内整理） ============
            page.click("text=清洗区")
            page.wait_for_timeout(300)
            before_lay = {nid: pos_of(dsl_of(FLOW_ID), nid) for nid in ["n2", "n3", "n4"]}
            page.click("text=编辑")
            page.wait_for_timeout(200)
            page.click("button:has-text('组内整理')")
            page.wait_for_timeout(600)
            save_wait()
            after_lay = {nid: pos_of(dsl_of(FLOW_ID), nid) for nid in ["n2", "n3", "n4"]}
            moved = any(after_lay[nid] != before_lay[nid] for nid in ["n2", "n3", "n4"])
            check("组内整理重排了成员节点", moved)
            # 子图重排后组内无重叠（用尺寸估算）
            sizes = {"constant": (190, 110), "transform": (200, 100), "output": (190, 76), "start": (190, 76)}
            rects = []
            for nid in ["n2", "n3", "n4"]:
                w, h = sizes.get(next(n["type"] for n in dsl_of(FLOW_ID)["nodes"] if n["id"] == nid), (200, 100))
                p = after_lay[nid]
                rects.append((p["x"], p["y"], p["x"] + w, p["y"] + h))
            overlap = any(
                a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
                for i, a in enumerate(rects) for b in rects[i + 1:]
            )
            check("组内整理后零重叠", not overlap)

            # ============ 9. 批量复制（Cmd 多选 n1+n2 → Ctrl+C/V：新 id + 连线重映射） ============
            page.mouse.click(pane["x"] + pane["width"] / 2, pane["y"] + 40)
            page.wait_for_timeout(300)
            for i, nid in enumerate(["n1", "n2"]):
                bb = page.locator(f'.react-flow__node[data-id="{nid}"]').bounding_box()
                if i > 0:
                    page.keyboard.down("Meta")
                page.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
                if i > 0:
                    page.keyboard.up("Meta")
            # 连上 n1→n2 的边也一并选中（复制时连线重映射需要）
            eb = page.locator('.react-flow__edge[data-id="e1"]').bounding_box()
            if eb:
                page.keyboard.down("Meta")
                page.mouse.click(eb["x"] + eb["width"] / 2, eb["y"] + eb["height"] / 2)
                page.keyboard.up("Meta")
            page.wait_for_timeout(200)
            page.keyboard.press("Control+c")
            page.wait_for_timeout(300)
            page.keyboard.press("Control+v")
            page.wait_for_timeout(600)
            save_wait()
            d = dsl_of(FLOW_ID)
            check("复制后节点数 +2", len(d["nodes"]) == 8, str(len(d["nodes"])))
            # 新节点 id 不含旧 id（deep clone + 新 id）
            new_ids = [n["id"] for n in d["nodes"] if n["id"] not in ("n1", "n2", "n3", "n4", "n5", "n6")]
            check("副本使用新 id", len(new_ids) == 2, str(new_ids))
            # 复制出来的节点不自动进分组（分组只含原 3 节点）
            check("副本未混入原分组", sorted(d["groups"][0]["node_ids"]) == ["n2", "n3", "n4"])
            # 副本连线重映射：新节点都有入边（n1 副本是源）
            edges_ok = any(e["source"] in new_ids for e in d["edges"]) and any(e["target"] in new_ids for e in d["edges"])
            check("副本连线重映射", edges_ok)

            # ============ 10. 批量删除（Cmd 多选 n3 + 副本 → 分组剪枝） ============
            page.mouse.click(pane["x"] + pane["width"] / 2, pane["y"] + 40)
            page.wait_for_timeout(300)
            for i, nid in enumerate(["n3"] + new_ids[:1]):
                bb = page.locator(f'.react-flow__node[data-id="{nid}"]').bounding_box()
                if i > 0:
                    page.keyboard.down("Meta")
                page.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
                if i > 0:
                    page.keyboard.up("Meta")
            page.keyboard.press("Delete")
            page.wait_for_timeout(600)
            save_wait()
            d = dsl_of(FLOW_ID)
            check("删除后节点数 -2", len(d["nodes"]) == 6, str(len(d["nodes"])))
            check("分组剪枝：移除被删成员", d["groups"][0]["node_ids"] == ["n2", "n4"],
                  json.dumps(d["groups"][0]["node_ids"]))

            # ============ 11. undo / redo 覆盖分组操作 ============
            page.keyboard.press("Control+z")
            page.wait_for_timeout(500)
            save_wait()
            d = dsl_of(FLOW_ID)
            check("Undo 恢复被删节点", len(d["nodes"]) == 8, str(len(d["nodes"])))
            check("Undo 恢复分组剪枝前状态", sorted(d["groups"][0]["node_ids"]) == ["n2", "n3", "n4"],
                  json.dumps(d["groups"][0]["node_ids"]))
            page.keyboard.press("Control+Shift+z")
            page.wait_for_timeout(500)
            save_wait()
            d = dsl_of(FLOW_ID)
            check("Redo 重新删除", len(d["nodes"]) == 6, str(len(d["nodes"])))
            check("Redo 分组再次剪枝", d["groups"][0]["node_ids"] == ["n2", "n4"])

            # ============ 12. 老流程打开无异常 ============
            page.goto(f"{BASE}/#/flows/{OLD_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1000)
            check("老流程（无 groups）画布正常渲染", page.locator(".react-flow__node").count() == 6,
                  str(page.locator(".react-flow__node").count()))
            check("老流程无分组标题条", page.locator("text=清洗区").count() == 0)

            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("全程无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()

        # ============ 13. 后端校验兜底：坏分组引用 → 422 ============
        bad = mk_dsl()
        bad["groups"] = [{"id": "gx", "label": "坏", "color": "#ef4444", "node_ids": ["ghost"]}]
        try:
            api("/api/flows", "POST", {"name": "坏分组", "description": "", "dsl": bad}, token=token)
            check("坏分组引用被后端拦截", False)
        except urllib.error.HTTPError as e:
            check("坏分组引用被后端拦截", e.code == 422, f"HTTP {e.code}")

    finally:
        # 清理：删除测试流程
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass

    print(f"\n结果：{len(passed)} 通过 / {len(failed)} 失败")
    if failed:
        print("失败项：")
        for f in failed:
            print("  - " + f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
