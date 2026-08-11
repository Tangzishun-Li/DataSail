#!/usr/bin/env python3
"""Run25-A E2E 冒烟：分支「是/否」连线标签画布可见（分诊 UI C2）。

覆盖（验收标准逐条）：
1) 造数：start → 条件分支 → 输出补货(是出边) / 输出正常(否出边) 流程；
2) 画布直出 2 个 edge label「是」「否」；是=绿(rgb(16,185,129)) / 否=红(rgb(239,68,68))，
   连线 stroke 同色（conditionEdgeProps 与 dslToRf 加载一致）；
3) label 随缩放可见：50% / 100% 两档 zoom 下标签均渲染（缩放控件预设按钮）；
4) label 不遮挡节点：标签存在时点击节点正常选中（edges 层在 nodes 层之下，指针不拦截）；
5) 属性面板切换即时同步：选中是边 → 面板「分支条件」Segmented 当前值=是 →
   切「否」→ 画布该边 label 立即变「否」且变红 → 切「无条件」→ 该 label 消失（剩 1）→
   切回「是」→ 恢复 2 个标签；
6) 全局开关（视图功能区「分支标签」小按钮）：关 → 2 个标签全部隐藏（0 可见）、按钮变「关」；
   开 → 恢复；开关只动视图层，condition 数据不丢——关着保存 → API 复核 DSL edges
   condition 仍为 true/false → 刷新后标签恢复可见；
7) 全程 0 JS error；结束清理（软删 + permanent 彻底删除）。

用法: env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run25a_branch_labels.py [base_url] [api_url]
前置: 本分支后端(5300) + 前端(8050) 已启动（隔离库 DATASAIL_DATABASE_URL=/tmp/datasail_run25a.db）。
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:5300"
WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(WORKTREE, "docs", "screenshots", "run25a-branch-labels")

GREEN = "rgb(16, 185, 129)"   # CONDITION_COLORS.yes #10b981
RED = "rgb(239, 68, 68)"      # CONDITION_COLORS.no  #ef4444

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
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read() or b"null"
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read() or b"null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw[:200].decode("utf-8", "replace")}


BRANCH_DSL = {
    "nodes": [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 40, "y": 200}},
        {"id": "n2", "type": "branch", "label": "条件分支", "config": {"condition": "stock < 20"}, "position": {"x": 340, "y": 200}},
        {"id": "n3", "type": "output", "label": "补货", "config": {"fields": []}, "position": {"x": 680, "y": 60}},
        {"id": "n4", "type": "output", "label": "正常", "config": {"fields": []}, "position": {"x": 680, "y": 340}},
    ],
    "edges": [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n2", "target": "n3", "condition": True},
        {"id": "e3", "source": "n2", "target": "n4", "condition": False},
    ],
}


def label_snapshot(page) -> list[dict]:
    """画布 edge label 快照：文本 + 胶囊背景色 + 所在边 id（display:none 的标签计为不可见）。"""
    return page.evaluate(
        """
        () => Array.from(document.querySelectorAll('.react-flow__edge')).map(w => {
            const t = w.querySelector('.react-flow__edge-text');
            const bg = w.querySelector('.react-flow__edge-textbg');
            if (!t) return { edge: w.getAttribute('data-id'), text: null, visible: false, bgFill: null };
            const visible = getComputedStyle(w.querySelector('.react-flow__edge-textwrapper')).display !== 'none';
            return {
                edge: w.getAttribute('data-id'),
                text: t.textContent,
                visible,
                bgFill: visible && bg ? getComputedStyle(bg).fill : null,
            };
        }).filter(s => s.text !== null)
        """
    )


def visible_labels(page) -> list[dict]:
    return [s for s in label_snapshot(page) if s["visible"]]


def main():
    stamp = str(int(time.time()))
    flow_name = f"Run25A标签冒烟-{stamp}"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1600, "height": 950})
        page = ctx.new_page()
        page.set_default_timeout(30000)
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        page.goto(BASE + "/#/login")
        page.wait_for_selector("input[type=password]", timeout=30000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=30000)

        token = page.evaluate("localStorage.getItem('datasail_token') || ''")
        check("admin 登录成功并拿到 token", bool(token))

        # 清理旧残留
        _, flows = api("/api/flows", token=token)
        for f in flows:
            if f.get("name", "").startswith("Run25A标签冒烟"):
                api(f"/api/flows/{f['id']}", "DELETE", token=token)
                api(f"/api/flows/{f['id']}/permanent", "DELETE", token=token)

        st, flow = api("/api/flows", "POST", {"name": flow_name, "description": "C2 标签冒烟", "dsl": BRANCH_DSL}, token)
        check("API 创建分支流程", st == 201 and flow.get("id"), f"status={st}")
        flow_id = flow["id"]

        # 跳过首次提示 + 缩放控件自动收起（避免干扰）
        page.evaluate(
            "(t) => { localStorage.setItem('datasail_token', t);"
            " localStorage.setItem('ds_canvas_hint_seen', '1');"
            " localStorage.setItem('datasail:pref:controls_auto_collapse', '0'); }",
            token,
        )
        os.makedirs(SHOTS, exist_ok=True)

        try:
            # ============ 1. 画布直出 是/否 标签 + 颜色 ============
            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector('.react-flow__node[data-id="n2"]', timeout=30000)
            page.wait_for_selector(".react-flow__edge-text", timeout=15000)
            page.wait_for_timeout(600)

            labels = visible_labels(page)
            check("画布出现 2 个可见 edge label", len(labels) == 2, str([s["text"] for s in labels]))
            texts = sorted(s["text"] for s in labels)
            check("label 文本为 是/否", texts == ["否", "是"], str(texts))

            by_edge = {s["edge"]: s for s in labels}
            check("是边(e2) 标签为绿色", by_edge.get("e2", {}).get("bgFill") == GREEN, str(by_edge.get("e2")))
            check("否边(e3) 标签为红色", by_edge.get("e3", {}).get("bgFill") == RED, str(by_edge.get("e3")))

            # 连线 stroke 同色（加载态与编辑态样式一致）
            strokes = page.evaluate(
                """
                () => Array.from(document.querySelectorAll('.react-flow__edge')).map(w => {
                    const path = w.querySelector('.react-flow__edge-path');
                    return { edge: w.getAttribute('data-id'), stroke: path ? getComputedStyle(path).stroke : null };
                })
                """
            )
            stroke_map = {s["edge"]: s["stroke"] for s in strokes}
            check("是边 stroke 为绿色", stroke_map.get("e2") == GREEN, str(stroke_map.get("e2")))
            check("否边 stroke 为红色", stroke_map.get("e3") == RED, str(stroke_map.get("e3")))
            page.screenshot(path=os.path.join(SHOTS, "labels.png"))

            # ============ 2. 缩放：50% / 100% 标签均可见 ============
            page.locator("button:has-text('50%')").first.click()
            page.wait_for_timeout(600)
            labels50 = visible_labels(page)
            check("缩放 50% 时 2 个标签仍可见", len(labels50) == 2, str([s["text"] for s in labels50]))
            page.locator("button:has-text('100%')").first.click()
            page.wait_for_timeout(600)
            labels100 = visible_labels(page)
            check("缩放 100% 时 2 个标签仍可见", len(labels100) == 2, str([s["text"] for s in labels100]))

            # ============ 3. label 不遮挡节点：点击节点正常选中 ============
            page.locator('.react-flow__node[data-id="n3"]').click()
            page.wait_for_timeout(400)
            sel_ids = page.evaluate(
                "() => Array.from(document.querySelectorAll('.react-flow__node.selected')).map(n => n.getAttribute('data-id'))"
            )
            check("标签存在时点击节点 n3 正常选中", sel_ids == ["n3"], str(sel_ids))

            # ============ 4. 属性面板切换是/否 → 画布标签即时同步 ============
            page.locator('.react-flow__edge[data-id="e2"]').click()
            page.wait_for_selector("text=连线属性", timeout=8000)
            page.wait_for_timeout(400)
            seg = page.locator('button[data-testid="ds-section-分支条件"] + div button')
            pressed = [b.inner_text() for b in seg.all() if b.get_attribute("aria-pressed") == "true"]
            check("面板当前值=是（e2）", pressed == ["是"], str(pressed))

            seg.filter(has_text="否").first.click()
            page.wait_for_timeout(500)
            labels_sync = visible_labels(page)
            by_edge_sync = {s["edge"]: s for s in labels_sync}
            check("切「否」后画布标签同步（2 个否）",
                  sorted(s["text"] for s in labels_sync) == ["否", "否"], str(labels_sync))
            check("e2 标签随切换变红", by_edge_sync.get("e2", {}).get("bgFill") == RED, str(by_edge_sync.get("e2")))
            page.screenshot(path=os.path.join(SHOTS, "panel-sync-no.png"))

            seg.filter(has_text="无条件").first.click()
            page.wait_for_timeout(500)
            labels_none = visible_labels(page)
            check("切「无条件」后 e2 标签消失（剩 1 个否）",
                  len(labels_none) == 1 and labels_none[0]["text"] == "否", str(labels_none))

            seg.filter(has_text="是").first.click()
            page.wait_for_timeout(500)
            labels_back = visible_labels(page)
            check("切回「是」后恢复 2 个标签（是/否）",
                  sorted(s["text"] for s in labels_back) == ["否", "是"], str(labels_back))

            # 取消选中（点空白）避免面板挡截图
            page.locator(".react-flow__pane").click(position={"x": 30, "y": 30})
            page.wait_for_timeout(300)

            # ============ 5. 全局开关：视图功能区「分支标签」关 → 隐藏；开 → 恢复 ============
            page.get_by_text("视图", exact=True).first.click()
            page.wait_for_timeout(400)
            page.get_by_text("分支标签 开", exact=False).first.click()
            page.wait_for_timeout(600)
            check("关闭后按钮变「分支标签 关」", page.get_by_text("分支标签 关", exact=False).count() >= 1)
            check("关闭后 0 个可见标签", len(visible_labels(page)) == 0, str(label_snapshot(page)))
            page.screenshot(path=os.path.join(SHOTS, "toggle-off.png"))

            page.get_by_text("分支标签 关", exact=False).first.click()
            page.wait_for_timeout(600)
            check("再开按钮回「分支标签 开」", page.get_by_text("分支标签 开", exact=False).count() >= 1)
            labels_on = visible_labels(page)
            check("再开后恢复 2 个可见标签", sorted(s["text"] for s in labels_on) == ["否", "是"], str(labels_on))
            page.screenshot(path=os.path.join(SHOTS, "toggle-on.png"))

            # ============ 6. 开关只动视图层：关着保存 → condition 数据无损 → 刷新恢复 ============
            page.get_by_text("分支标签 开", exact=False).first.click()  # 关掉
            page.wait_for_timeout(400)
            page.keyboard.press("Control+s")
            page.wait_for_selector('[role="status"]:has-text("已保存")', timeout=20000)
            check("关标签状态下保存成功", True)
            _, dsl = api(f"/api/flows/{flow_id}/dsl", token=token)
            conds = {e["id"]: e.get("condition") for e in dsl.get("edges", [])}
            check("保存后 DSL edges condition 无损（e2=true/e3=false）",
                  conds.get("e2") is True and conds.get("e3") is False, str(conds))

            page.reload()
            page.wait_for_selector(".react-flow__edge-text", timeout=15000)
            page.wait_for_timeout(600)
            labels_reload = visible_labels(page)
            check("刷新后标签恢复可见（开关为会话态，condition 未丢）",
                  sorted(s["text"] for s in labels_reload) == ["否", "是"], str(labels_reload))
            page.screenshot(path=os.path.join(SHOTS, "after-reload.png"))

            check("全程 0 JS error", not js_errors and not page_errors,
                  f"console={len(js_errors)} page={len(page_errors)}")
            if js_errors:
                print("  JS errors:", js_errors[:5])
            if page_errors:
                print("  Page errors:", page_errors[:5])
        finally:
            # 清理：软删 + permanent 彻底删除
            api(f"/api/flows/{flow_id}", "DELETE", token=token)
            api(f"/api/flows/{flow_id}/permanent", "DELETE", token=token)
            print(f"  已删除临时流程 {flow_id}")
            browser.close()

    print(f"\n== 结果: {len(passed)} passed, {len(failed)} failed ==")
    for n in failed:
        print("  FAILED:", n)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
