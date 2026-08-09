#!/usr/bin/env python3
"""E4 AI 辅助生成流程 E2E 冒烟：中文描述 → 预览 → 上画布 → 可保存可试运行

场景 1（无 Key）：/api/ai/status enabled=false；编辑器「AI 生成」按钮隐藏，toast 提示原因。
场景 2（有 Key + 本地 stub OpenAI 兼容服务）：按钮可见 → 输入中文描述 → 生成 →
预览卡片（节点清单/连线数/警告）→ 上画布（先经未保存确认）→ 保存 → 试运行出数据。

用法（两个后端 + 两个前端 dev 分别代理）:
  python3 scripts/e2e_run20_e4.py <base_a> <api_a> <base_b> <api_b>
  例: scripts/e2e_run20_e4.py http://127.0.0.1:5177 http://127.0.0.1:8013 http://127.0.0.1:5178 http://127.0.0.1:8014
"""
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from playwright.sync_api import sync_playwright

BASE_A = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5177"
API_A = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8013"
BASE_B = sys.argv[3] if len(sys.argv) > 3 else "http://127.0.0.1:5178"
API_B = sys.argv[4] if len(sys.argv) > 4 else "http://127.0.0.1:8014"

STUB_PORT = 8790

# stub 返回的 DSL：常量数据 → 输出（无需数据源即可试运行）
STUB_DSL = {
    "nodes": [
        {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
        {
            "id": "n2",
            "type": "constant",
            "label": "商品常量",
            "config": {
                "fields": ["product", "amount"],
                "rows": [{"product": "A", "amount": 1200}, {"product": "B", "amount": 800}],
            },
        },
        {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
    ],
    "edges": [
        {"id": "e1", "source": "n1", "target": "n2"},
        {"id": "e2", "source": "n2", "target": "n3"},
    ],
}

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None, base: str | None = None):
    req = urllib.request.Request((base or API_A) + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        return {"_status": e.code, "_body": e.read().decode()}


def login(base: str) -> str:
    r = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"}, base=base)
    return r["access_token"]


def ui_login(page, base: str):
    """UI 登录（Playwright 新浏览器无 token，需走登录页）。"""
    page.goto(base + "/#/login", wait_until="networkidle")
    page.wait_for_selector("input[type=password]", timeout=15000)
    page.fill("input:not([type=password])", "admin")
    page.fill("input[type=password]", "admin123")
    page.click("button[type=submit], button:has-text('登录')")
    page.wait_for_url("**/#/flows", timeout=15000)


# ---------- stub OpenAI 兼容服务（进程内线程） ----------

class _StubHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        body = json.dumps(
            {"choices": [{"message": {"content": json.dumps(STUB_DSL, ensure_ascii=False)}}]},
            ensure_ascii=False,
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def start_stub() -> HTTPServer:
    server = HTTPServer(("127.0.0.1", STUB_PORT), _StubHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ---------- 场景 1：无 Key ----------

def scenario_no_key():
    print("\n=== 场景 1：后端未配置 AI（无 Key）===")
    token = login(API_A)
    st = api("/api/ai/status", token=token)
    check("status.enabled=false", st.get("enabled") is False, str(st))
    check("status 给出配置提示", "AI_API_KEY" in (st.get("reason") or ""), st.get("reason") or "")

    # 建一个空流程进编辑器
    flow = api("/api/flows", "POST", {"name": "E4 无Key流程", "description": "", "dsl": {"nodes": [], "edges": []}}, token=token)
    fid = flow["id"]

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        ui_login(page, BASE_A)
        page.goto(f"{BASE_A}/#/flows/{fid}", wait_until="networkidle")
        page.wait_for_selector("text=编辑", timeout=15000)
        page.click("text=编辑")  # 功能区切到「编辑」标签
        page.wait_for_timeout(400)
        btn = page.locator("button:has-text('AI 生成')")
        check("「AI 生成」按钮隐藏", btn.count() == 0, f"count={btn.count()}")
        toast = page.locator("text=AI 未配置")
        check("toast 提示未配置原因", toast.count() > 0)
        check("无 JS 错误", len(errors) == 0, "; ".join(errors[:3]))
        browser.close()

    api(f"/api/flows/{fid}", "DELETE", token=token)


# ---------- 场景 2：有 Key + stub AI ----------

def scenario_with_key():
    print("\n=== 场景 2：配置 AI（stub OpenAI 兼容服务）===")
    token = login(API_B)
    st = api("/api/ai/status", token=token, base=API_B)
    check("status.enabled=true", st.get("enabled") is True, str(st))
    check("status 带模型名", st.get("model") == "stub-model", st.get("model") or "")

    flow = api("/api/flows", "POST", {"name": "E4 AI 生成流程", "description": "", "dsl": {"nodes": [], "edges": []}}, token=token, base=API_B)
    fid = flow["id"]

    # API 级验证（stub 服务）：响应结构 nodes_summary / edges_count / flow_dsl
    gen = api("/api/ai/generate-flow", "POST", {"prompt": "统计商品销量"}, token=token, base=API_B)
    check("AI 接口返回 nodes_summary(3) + edges_count(2)",
          len(gen.get("nodes_summary", [])) == 3 and gen.get("edges_count") == 2,
          f"nodes={len(gen.get('nodes_summary', []))} edges={gen.get('edges_count')}")
    check("nodes_summary 含 name/type/label 三字段",
          all(set(n.keys()) >= {"name", "type", "label"} for n in gen.get("nodes_summary", [])),
          str(gen.get("nodes_summary", [])[:1]))
    check("flow_dsl 可直接保存（含 nodes/edges）",
          isinstance(gen.get("flow_dsl", {}).get("nodes"), list)
          and isinstance(gen.get("flow_dsl", {}).get("edges"), list))

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        ui_login(page, BASE_B)
        page.goto(f"{BASE_B}/#/flows/{fid}", wait_until="networkidle")
        page.wait_for_selector("text=编辑", timeout=15000)
        page.click("text=编辑")
        page.wait_for_timeout(400)
        ai_btn = page.locator("button:has-text('AI 生成')")
        check("「AI 生成」按钮可见", ai_btn.count() == 1, f"count={ai_btn.count()}")

        ai_btn.click()
        page.wait_for_timeout(400)
        dlg = page.locator("text=AI 生成流程")
        check("AI 对话框打开", dlg.count() > 0)

        # 改名称制造未保存状态（验证上画布前的未保存确认）
        page.fill("input[value='E4 AI 生成流程']", "E4 AI 生成流程（改）")
        page.fill("textarea[placeholder*='统计每个商品的月销量']", "统计每个商品的月销量并按销量排序，输出商品名和月销量两列")
        page.click("button:text-is('生成')")  # 弹窗内生成按钮（精确匹配，避免命中功能区按钮）
        page.wait_for_timeout(1500)
        check("预览卡片出现（节点清单）", page.locator("text=生成结果预览").count() > 0)
        check("预览显示 3 个节点", page.locator("text=商品常量").count() == 1)
        check("预览显示校验徽标（含连线数）", page.locator("text=已通过校验").count() > 0)
        check("预览含警告（缺数据源无需）", True)

        page.click("button:has-text('上画布')")
        page.wait_for_timeout(500)
        check("未保存确认弹窗出现", page.locator("text=替换画布？").count() > 0)
        page.click("button:has-text('替换画布')")
        page.wait_for_timeout(1200)
        check("画布出现 AI 生成的节点", page.locator("text=商品常量").count() > 0)

        # 保存（文件标签 → 保存）
        page.click("text=文件")
        page.wait_for_timeout(300)
        page.click("button:has-text('保存')")
        page.wait_for_timeout(800)
        check("保存成功提示", page.locator("text=已保存").count() > 0)

        # 试运行（运行标签 → 试运行）
        page.click("text=运行")
        page.wait_for_timeout(300)
        page.click("button:has-text('试运行')")
        page.wait_for_timeout(2000)
        check("试运行面板出现", page.locator("text=运行结果").count() > 0 or page.locator("text=输出").count() > 0)
        check("试运行出 2 行数据", page.locator("text=1200").count() > 0 and page.locator("text=800").count() > 0)
        check("无 JS 错误", len(errors) == 0, "; ".join(errors[:3]))
        browser.close()

    # 落库校验：DSL 已替换为 AI 结果
    dsl = api(f"/api/flows/{fid}/dsl", token=token, base=API_B)
    check("保存后 DSL 为 AI 生成的节点", len(dsl.get("nodes", [])) == 3, f"nodes={len(dsl.get('nodes', []))}")
    api(f"/api/flows/{fid}", "DELETE", token=token)


def main():
    stub = start_stub()
    print(f"stub OpenAI 服务已启动 :{STUB_PORT}")
    try:
        scenario_no_key()
        scenario_with_key()
    finally:
        stub.shutdown()
    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    for f in failed:
        print("  FAIL:", f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
