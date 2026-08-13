#!/usr/bin/env python3
"""Run55-B E2E 冒烟：我的模板「编辑」——重命名与描述编辑（模板治理闭环）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5382/8132，可用环境变量 E2E55B_API_PORT / E2E55B_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \
    scripts/e2e_run55_b_smoke.py

覆盖（对照验收清单，断言 21）：
1) UI 层（TemplatePickerModal「我的模板」卡片行内「编辑」按钮）：
   - 编辑按钮出现（data-testid=template-edit-{key}）；
   - 点开编辑弹窗：名称预填 / 描述预填（textarea）；
   - 改名+改描述保存 → toast「模板已更新」→ 弹窗关闭 → 卡片名称/描述即改；
   - 取消不落库（改完名点取消 → localStorage 名称未变）；
   - 空名保存 → 行内拦截「模板名称不能为空」，弹窗不关，localStorage 未变；
   - 刷新页面重开选择器 → 改名/描述保持（持久化）；
2) 数据完整性：编辑只改 name/description——dsl/category/requires/key 不变，
   模板数量不增（容量上限语义不受影响），常用优先计数 ds-template-usage-v1 不变
   （编辑不产生新 key）；
3) 全程 0 JS console error / 0 页面异常；结束零残留（监听、临时库含 wal/shm、
   preview 配置）。

服务自管模式照 scripts/e2e_run54_b_smoke.py（端口约定 5382/8132）。
"""
from __future__ import annotations

import json
import os
import select
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E55B_API_PORT", "5382"))
WEB_PORT = int(os.environ.get("E2E55B_WEB_PORT", "8132"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run55B 模板编辑冒烟"
TPL_KEY = "my-template-r55b-1"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    path = urllib.parse.quote(path, safe="/:?&=%")
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, (json.loads(e.read() or b"null"))
        except Exception:
            return e.code, {}


def _ports_free() -> bool:
    for port in PORTS:
        r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
        if r.stdout.strip():
            return False
    return True


_our_pgids: list[int] = []


def _kill_ports():
    for pgid in _our_pgids:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pgid, sig)
            except (ProcessLookupError, PermissionError):
                pass
    time.sleep(1)
    for port in PORTS:
        subprocess.run(f"lsof -ti tcp:{port} | xargs kill -9 2>/dev/null", shell=True)


def _wait_ready(timeout: int = 120) -> bool:
    for _ in range(timeout):
        try:
            with urllib.request.urlopen(API + "/api/health", timeout=2) as r:
                b_ok = r.status == 200
            with urllib.request.urlopen(BASE + "/", timeout=2) as r:
                f_ok = r.status == 200
            if b_ok and f_ok:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def admin_login() -> str:
    """管理员登录（O4 首登改密适配：改同密码后重登，返回正式 token）。"""
    st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        st, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, f"管理员登录失败 {login}"
    return token


def wait_for(page, sel: str, timeout: float = 15.0) -> bool:
    """轮询等待选择器出现（React 状态更新后 DOM 重渲染）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def wait_gone(page, sel: str, timeout: float = 10.0) -> bool:
    """轮询等待选择器消失（弹窗关闭等）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if page.locator(sel).count() == 0:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run55_b_{stamp}.db")  # 后端应用库（隔离）
    preview_cfg = ROOT / "frontend" / "d55b-preview.config.ts"

    try:
        # ---------- 0b. 临时 preview 配置 + 建库 ----------
        for p in (db_path,):
            if p.exists():
                p.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            f"    port: {WEB_PORT},\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            f"      '/api': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            f"      '/share': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            "    },\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        if not (ROOT / "frontend" / "dist" / "index.html").exists():
            print("dist 缺失，先 vite build …")
            r = subprocess.run(
                ["node", "node_modules/vite/bin/vite.js", "build"],
                cwd=ROOT / "frontend",
                capture_output=True,
                text=True,
            )
            assert r.returncode == 0, r.stderr[-2000:]

        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
        env["DATASAIL_JWT_SECRET"] = f"run55b-{stamp}-secret-0123456789abcdef"
        backend_log: list[str] = []
        frontend_log: list[str] = []

        def _spawn(cmd, cwd):
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            _our_pgids.append(proc.pid)
            return proc

        backend_proc = _spawn(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            ROOT / "backend",
        )
        frontend_proc = _spawn(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            ROOT / "frontend",
        )
        time.sleep(6)
        if backend_proc.poll() is not None:
            print(f"[dbg] backend exited rc={backend_proc.returncode} early", flush=True)
            r, _, _ = select.select([backend_proc.stdout], [], [], 2) if backend_proc.stdout else (None, None, None)
            if r:
                print("[dbg] backend stderr:", os.read(backend_proc.stdout.fileno(), 65536).decode("utf-8", "replace")[:3000], flush=True)
        ready = _wait_ready()
        for log, proc in ((backend_log, backend_proc), (frontend_log, frontend_proc)):
            if proc.stdout is None:
                continue
            try:
                r, _, _ = select.select([proc.stdout], [], [], 2)
                if r:
                    log.append(os.read(proc.stdout.fileno(), 65536).decode("utf-8", "replace"))
            except Exception:
                pass
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), ready, f"db={db_path.name}")
        if not ready:
            print("  [backend log]", " | ".join(backend_log)[-1500:])
            print("  [frontend log]", " | ".join(frontend_log)[-1500:])

        # ---------- 1. 管理员登录（API token 注入浏览器，模板种子进 localStorage） ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        seed_tpl = {
            "key": TPL_KEY,
            "name": "Run55B 模板甲",
            "description": "描述甲：初始描述（订单表）",
            "category": "我的模板",
            "demo": False,
            "requires": ["orders"],
            "field_notes": {"city": "城市"},
            "dsl": {
                "nodes": [
                    {"id": "n1", "type": "sql_source", "label": "订单查询", "config": {"sql": "SELECT * FROM orders", "fields": []}},
                    {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
                ],
                "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
            },
        }
        # 种子：1 个我的模板 + 常用优先计数 3（验证编辑不产生新 key、计数不受影响）
        seed_templates = json.dumps([seed_tpl], ensure_ascii=False)
        seed_usage = json.dumps({TPL_KEY: 3})

        # ---------- 2. UI 层：编辑按钮 + 弹窗预填 + 改名/改描述保存 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        card = f"[data-testid=my-template-card-{TPL_KEY}]"
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.set_default_timeout(60000)
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.add_init_script(
                f"localStorage.setItem('datasail_token', {json.dumps(admin)});"
                f"if (!localStorage.getItem('ds_my_templates_v1')) localStorage.setItem('ds_my_templates_v1', {json.dumps(seed_templates)});"
                f"if (!localStorage.getItem('ds-template-usage-v1')) localStorage.setItem('ds-template-usage-v1', {json.dumps(seed_usage)});"
            )
            page.goto(BASE + "/#/flows", timeout=120000)
            page.wait_for_selector("button[title='从场景模板库新建流程']", timeout=30000)
            page.locator("button[title='从场景模板库新建流程']").first.click()
            wait_for(page, "[data-testid=template-search]", timeout=15)
            page.locator("[data-testid=tpl-cat-我的模板]").click()
            ok_card = wait_for(page, card, timeout=15)
            ok_edit = wait_for(page, f"[data-testid=template-edit-{TPL_KEY}]", timeout=10)
            check("我的模板分类出现种子卡片 + 行内「编辑」按钮", ok_card and ok_edit, f"key={TPL_KEY}")

            # 点编辑 → 弹窗打开：名称/描述预填
            page.locator(f"[data-testid=template-edit-{TPL_KEY}]").click()
            ok_dlg = wait_for(page, "[data-testid=template-edit-name]", timeout=10)
            dlg_title = page.locator("[aria-label=编辑模板]").count() == 1 if ok_dlg else False
            name_val = page.locator("[data-testid=template-edit-name]").input_value() if ok_dlg else ""
            desc_val = page.locator("[data-testid=template-edit-desc]").input_value() if ok_dlg else ""
            check("编辑弹窗打开（标题「编辑模板」）", ok_dlg and dlg_title)
            check("名称预填「Run55B 模板甲」", ok_dlg and name_val == "Run55B 模板甲", f"name={name_val!r}")
            check("描述预填「描述甲：初始描述（订单表）」", ok_dlg and desc_val == "描述甲：初始描述（订单表）", f"desc={desc_val[:40]!r}")

            # 改名 + 改描述 → 保存 → toast + 弹窗关闭 + 卡片即改
            page.locator("[data-testid=template-edit-name]").fill("Run55B 模板甲改名")
            page.locator("[data-testid=template-edit-desc]").fill("描述乙：编辑后的描述")
            page.locator("[data-testid=template-edit-save]").click()
            ok_toast = wait_for(page, '[role=status]:has-text("模板已更新")', timeout=15)
            ok_closed = wait_gone(page, "[data-testid=template-edit-name]", timeout=8)
            card_txt = page.locator(card).inner_text() if page.locator(card).count() else ""
            check(
                "保存 → toast「模板已更新」+ 弹窗关闭 + 卡片名称即改",
                ok_toast and ok_closed and "模板甲改名" in card_txt,
                f"card={card_txt[:60]!r}",
            )
            check("卡片描述即改（描述乙）", "描述乙：编辑后的描述" in card_txt, f"card={card_txt[:80]!r}")

            # localStorage：name/description 已更新，其余字段原值保留，数量不增
            my_list = page.evaluate("JSON.parse(localStorage.getItem('ds_my_templates_v1') || '[]')")
            t0 = my_list[0] if my_list else {}
            kept = (
                t0.get("key") == TPL_KEY
                and t0.get("category") == "我的模板"
                and t0.get("requires") == ["orders"]
                and t0.get("dsl", {}).get("nodes", [{}])[0].get("type") == "sql_source"
                and t0.get("field_notes", {}).get("city") == "城市"
            )
            check("localStorage：name/description 已更新", t0.get("name") == "Run55B 模板甲改名" and t0.get("description") == "描述乙：编辑后的描述", f"name={t0.get('name')!r}")
            check("其他字段不变（key/category/requires/dsl/field_notes）", kept, f"key={t0.get('key')!r} requires={t0.get('requires')!r}")
            check("编辑不新增模板（数量仍 1）", len(my_list) == 1, f"count={len(my_list)}")
            usage = page.evaluate("JSON.parse(localStorage.getItem('ds-template-usage-v1') || '{}')")
            check("常用优先计数不变（templateUsage 仍为 3）", usage.get(TPL_KEY) == 3, str(usage))

            # ---------- 3. 取消不落库 ----------
            page.locator(f"[data-testid=template-edit-{TPL_KEY}]").click()
            wait_for(page, "[data-testid=template-edit-name]", timeout=10)
            page.locator("[data-testid=template-edit-name]").fill("Run55B 应被取消")
            page.locator("[data-testid=template-edit-cancel]").click()
            page.wait_for_timeout(500)
            my_list2 = page.evaluate("JSON.parse(localStorage.getItem('ds_my_templates_v1') || '[]')")
            card_txt2 = page.locator(card).inner_text() if page.locator(card).count() else ""
            check(
                "取消不落库（localStorage 名称未变 + 卡片仍显新名）",
                page.locator("[data-testid=template-edit-name]").count() == 0
                and my_list2[0].get("name") == "Run55B 模板甲改名"
                and "应被取消" not in card_txt2,
                f"name={my_list2[0].get('name')!r}",
            )

            # ---------- 4. 空名保存 → 行内拦截，弹窗不关，不落库 ----------
            page.locator(f"[data-testid=template-edit-{TPL_KEY}]").click()
            wait_for(page, "[data-testid=template-edit-name]", timeout=10)
            page.locator("[data-testid=template-edit-name]").fill("   ")
            page.locator("[data-testid=template-edit-save]").click()
            ok_err = wait_for(page, "[data-testid=template-edit-err]:has-text('模板名称不能为空')", timeout=10)
            still_open = page.locator("[data-testid=template-edit-name]").count() == 1
            my_list3 = page.evaluate("JSON.parse(localStorage.getItem('ds_my_templates_v1') || '[]')")
            check("空名保存 → 行内拦截「模板名称不能为空」+ 弹窗不关", ok_err and still_open, f"err={ok_err}")
            check("空名拦截后 localStorage 未变", my_list3[0].get("name") == "Run55B 模板甲改名", f"name={my_list3[0].get('name')!r}")
            page.locator("[data-testid=template-edit-cancel]").click()
            wait_gone(page, "[data-testid=template-edit-name]", timeout=8)

            # ---------- 5. 刷新页面 → 重开选择器 → 改名/描述保持（持久化） ----------
            page.reload()
            page.wait_for_selector("button[title='从场景模板库新建流程']", timeout=30000)
            page.locator("button[title='从场景模板库新建流程']").first.click()
            wait_for(page, "[data-testid=template-search]", timeout=15)
            page.locator("[data-testid=tpl-cat-我的模板]").click()
            ok_card2 = wait_for(page, card, timeout=15)
            card_txt3 = page.locator(card).inner_text() if ok_card2 else ""
            check(
                "刷新重开：改名/描述保持（持久化）",
                ok_card2 and "模板甲改名" in card_txt3 and "描述乙：编辑后的描述" in card_txt3,
                f"card={card_txt3[:80]!r}",
            )

            check("JS console 无 error", len(js_errors) == 0, f"errors={js_errors[:3]}")
            check("页面无未捕获异常", len(page_errors) == 0, f"errors={page_errors[:3]}")
            if page_errors or js_errors:
                print(f"  [dbg] UI 期间 js={js_errors[:4]} page={page_errors[:4]}", flush=True)
            browser.close()

        # ---------- 6. 结束零残留复核（本卡零后端数据，仅进程/库/配置） ----------
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        for p in (db_path,):
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass
        time.sleep(0.5)
        residue = [port for port in PORTS if subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True).stdout.strip()]
        db_left = any(
            p.with_name(p.name + s).exists()
            for p in (db_path,)
            for s in ("", "-wal", "-shm")
        )
        cfg_left = preview_cfg.exists()
        check("结束零残留（无监听 / 临时库含 wal/shm / preview 配置）", not residue and not db_left and not cfg_left)

        # ---------- 7. 汇总 ----------
        print(f"{PREFIX}：PASS {len(passed)} / FAIL {len(failed)}")
        for name in failed:
            print(f"  FAILED: {name}")
        if failed:
            sys.exit(1)
    finally:
        _kill_ports()
        try:
            preview_cfg.unlink()
        except FileNotFoundError:
            pass
        for p in (db_path,):
            for suffix in ("", "-wal", "-shm"):
                try:
                    p.with_name(p.name + suffix).unlink()
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    main()
