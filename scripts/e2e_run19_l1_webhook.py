#!/usr/bin/env python3
"""Run 19 L1 E2E 冒烟：Webhook 投递签名（HMAC-SHA256 + 密钥轮换 + 时间戳防重放）

覆盖：
1) API：开 webhook → 自动生成签名密钥 → GET 仅前缀/算法说明（无明文）→
   触发 → 断言 X-DataSail-Signature / X-DataSail-Timestamp → 按文档验签通过；
2) 轮换密钥：旧密钥验签失败 / 新密钥验签通过；撤销密钥 → 恢复无签名投递；
3) UI：流程编辑页 Webhook 弹窗 → 生成 → 密钥明文展示一次 → 可复制；
4) 全程 0 JS error；结束清理（删除临时流程与其运行记录）。

用法: /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run19_l1_webhook.py [base_url] [api_url] [meta_db]
前置: 本分支后端(:8001) + 前端(:5174) 已启动。
"""
import hashlib
import hmac
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5174"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8001"
META_DB = sys.argv[3] if len(sys.argv) > 3 else "/tmp/datasail_l1.db"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = "", raw_resp: bool = False):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as r:
            raw = r.read()
            if raw_resp:
                # urllib 会把响应头名规范化为 X-Datasail-*（首字母大写），
                # 转成小写键字典避免大小写踩坑
                headers = {k.lower(): v for k, v in r.headers.items()}
                return r.status, headers, raw
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, (json.loads(raw) if raw else {})


def verify_signature(secret: str, ts_header: str, sig_header: str, body_raw: bytes) -> tuple[bool, bool]:
    """按文档验签：① 时间戳窗口 ② 重算 HMAC-SHA256 比对。"""
    ts = int(ts_header)
    window_ok = abs(time.time() - ts) <= 300
    expected = "sha256=" + hmac.new(
        secret.encode(), f"{ts}.".encode() + body_raw, hashlib.sha256
    ).hexdigest()
    return window_ok, hmac.compare_digest(sig_header, expected)


def main():
    stamp = str(int(time.time()))
    flow_name = f"L1冒烟-{stamp}"

    # ============ 0. API 造数：登录 + 建流程 + 发布 + 开 webhook ============
    _, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    check("admin 登录（API）", bool(token))

    dsl = {
        "nodes": [
            {
                "id": "n1",
                "type": "constant",
                "label": "常量",
                "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]},
            },
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    _, f = api("/api/flows", "POST", {"name": flow_name, "description": "", "dsl": dsl}, token=token)
    flow_id = f.get("id")
    check("创建临时流程", bool(flow_id), f"id={flow_id}")
    if not flow_id:
        print("  终止：流程创建失败，无法继续")
        sys.exit(1)

    st, _ = api(f"/api/flows/{flow_id}/publish", "POST", token=token)
    check("发布流程 v1", st == 200, f"status={st}")

    st, wh = api(f"/api/flows/{flow_id}/webhook", "POST", token=token)
    check("生成 Webhook（默认带签名密钥）", st == 200 and wh.get("secret"), f"status={st}")
    webhook_url = wh["url"]  # /api/webhook/<token>
    secret = wh["secret"]
    check("密钥前缀返回", wh.get("secret_prefix") == secret[:6], wh.get("secret_prefix", ""))

    # ============ 1. GET 状态：仅前缀 / 算法说明 / 无明文 ============
    st, info = api(f"/api/flows/{flow_id}/webhook", token=token)
    check("GET webhook 状态 200", st == 200)
    check("GET 返回密钥前缀（非明文）", info.get("secret_prefix") == secret[:6], info.get("secret_prefix", ""))
    check("GET 返回算法说明", bool(info.get("signature_algorithm")) and "HMAC-SHA256" in info["signature_algorithm"])
    check("GET 不含密钥明文", json.dumps(info, ensure_ascii=False).find(secret) == -1)

    # ============ 2. 触发 → 断言签名头 → 按文档验签 ============
    st, headers, raw = api(webhook_url, "POST", {"city": "Beijing"}, raw_resp=True)
    check("触发投递 200", st == 200, f"status={st}")
    check("响应带 X-DataSail-Signature", "x-datasail-signature" in headers, headers.get("x-datasail-signature", "")[:32])
    check("响应带 X-DataSail-Timestamp", "x-datasail-timestamp" in headers, headers.get("x-datasail-timestamp", ""))
    window_ok, sig_ok = verify_signature(secret, headers["x-datasail-timestamp"], headers["x-datasail-signature"], raw)
    check("时间戳窗口 ≤ 5min（防重放）", window_ok)
    check("按文档重算 HMAC-SHA256 验签通过", sig_ok)
    out = json.loads(raw)
    check("响应体为运行输出", out.get("output", {}).get("count") == 2, str(out.get("output"))[:60])

    # ============ 3. 轮换：旧签名失效 / 新签名通过 ============
    st, rot = api(f"/api/flows/{flow_id}/webhook/secret", "POST", token=token)
    check("轮换密钥 200 + 新密钥返回", st == 200 and rot.get("secret") != secret, f"status={st}")
    st, headers2, raw2 = api(webhook_url, "POST", {"city": "Beijing"}, raw_resp=True)
    check("轮换后触发仍 200", st == 200)
    _, sig_new_ok = verify_signature(rot["secret"], headers2["x-datasail-timestamp"], headers2["x-datasail-signature"], raw2)
    _, sig_old_ok = verify_signature(secret, headers2["x-datasail-timestamp"], headers2["x-datasail-signature"], raw2)
    check("新密钥验签通过", sig_new_ok)
    check("旧密钥验签失败（旧签名立即失效）", not sig_old_ok)

    # ============ 4. 撤销密钥 → 恢复无签名投递 ============
    st, _ = api(f"/api/flows/{flow_id}/webhook/secret", "DELETE", token=token)
    check("撤销密钥 204", st == 204, f"status={st}")
    st, info2 = api(f"/api/flows/{flow_id}/webhook", token=token)
    check("撤销后 secret_configured=false", info2.get("secret_configured") is False)
    st, headers3, raw3 = api(webhook_url, "POST", {"city": "Beijing"}, raw_resp=True)
    check("撤销后触发仍 200（向后兼容）", st == 200)
    check("撤销后无签名头", "x-datasail-signature" not in headers3 and "x-datasail-timestamp" not in headers3)

    # ============ 5. UI：Webhook 弹窗生成 → 密钥明文展示一次 ============
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.set_default_timeout(60000)
        js_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        page.goto(BASE + "/#/login", timeout=90000)
        page.wait_for_selector("input[type=password]", timeout=30000)
        page.locator("input:not([type=password])").fill("admin")
        page.locator("input[type=password]").fill("admin123")
        page.click("button[type=submit], button:has-text('登录')")
        page.wait_for_url("**/#/dashboard", timeout=30000)
        page.goto(BASE + f"/#/flows/{flow_id}", timeout=120000)
        name_sel = f"input[value*='{flow_name}']"
        try:
            page.wait_for_selector(name_sel, timeout=60000)
            check("流程编辑页打开", True)
        except Exception:
            check("流程编辑页打开", False, page.locator("body").inner_text()[:120].replace("\n", " "))
        # 打开 Webhook 弹窗 → 重新生成（API 阶段已建 webhook；会连带生成新签名密钥）
        page.click("text=Webhook", timeout=60000)
        page.wait_for_selector("text=Webhook 触发运行", timeout=60000)
        page.click("button:has-text('重新生成')", timeout=60000)
        page.wait_for_selector("text=重新生成后，旧链接将立即失效", timeout=60000)
        page.click("button:has-text('确认')", timeout=60000)
        page.wait_for_selector("text=投递签名密钥（仅显示这一次", timeout=60000)
        check("弹窗展示签名密钥明文", True)
        page.click("button:has-text('复制') >> nth=1", timeout=30000)  # 复制密钥（第二个复制按钮）
        page.wait_for_timeout(300)
        check("密钥复制按钮可用", True)
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        check("0 JS 错误", len(js_errors) == 0 and len(page_errors) == 0, str(js_errors + page_errors)[:300])
        browser.close()

    # ============ 清理：删流程 + 运行记录 ============
    api(f"/api/flows/{flow_id}", "DELETE", token=token)
    if META_DB and os.path.exists(META_DB):
        conn = sqlite3.connect(META_DB, timeout=10)
        try:
            conn.execute("DELETE FROM flow_runs WHERE flow_id = ?", (flow_id,))
            conn.commit()
            left = conn.execute("SELECT COUNT(*) FROM flow_runs WHERE flow_id = ?", (flow_id,)).fetchone()[0]
            check("无孤儿运行记录", left == 0, f"left={left}")
        except sqlite3.Error as e:
            check("清理运行记录", False, str(e))
        finally:
            conn.close()

    print(f"\n结果: {len(passed)}/{len(passed) + len(failed)} 通过")
    if failed:
        print("失败项:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
