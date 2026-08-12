#!/usr/bin/env python3
"""Run45-A 冒烟：分享链接二维码——扫码即看，分享移动化（ShareDialog 生成 QR + 分享页移动端落地）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5365/8115，仅动这两个端口），结束清理进程、临时库与预览配置。

覆盖（Run45-A 验收）：
1) 建流程（API 数据源/流程/发布）→ UI 生成分享链接 → 断言二维码 DOM 出现
   （data-testid=run45a-qr-canvas，112×112，aria-label=分享二维码，像素非空白）；
2) 读 QR 解码（jsqr：canvas.toDataURL → node 解码）→ 解码 URL == 输入框完整分享页 URL
   （含 /#/share/ 前缀——HashRouter 页面地址，扫码直达分享页而非后端 JSON）；
3) 手机视口 375px 打开解码 URL → 分享页渲染正常（只读徽标/流程节点可见）；
   SharePage 标题栏「二维码」按钮 → 放大码弹窗出现（加分项）→ 关闭；
4) 撤销分享 → 二维码区块消失（fresh=null 不渲染）；
5) 带访问码重新生成 → QR 仍只含 URL（无 ?code=）→ 手机打开走 Run30-E need_code
   闸门 → 输对码 → 内容渲染（访问码流程零改动验证）；
6) 全程 0 JS error；结束清理（冒烟流程/数据源 + 进程 + 隔离库/临时文件）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run45_a_smoke.py
"""
from __future__ import annotations

import base64
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E45A_API_PORT", "5365"))
WEB_PORT = int(os.environ.get("E2E45A_WEB_PORT", "8115"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run45A 分享二维码冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 30):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def _ports_free() -> bool:
    for port in PORTS:
        r = subprocess.run(f"lsof -ti tcp:{port}", shell=True, capture_output=True, text=True)
        if r.stdout.strip():
            return False
    return True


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


_our_pgids: list[int] = []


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


# ---------- QR 解码（node + jsqr，frontend/node_modules 内解析依赖） ----------
DECODER_MJS = """\
import { createRequire } from 'node:module'
const require = createRequire(import.meta.url)
const fs = require('node:fs')
const { PNG } = require('pngjs')
const jsQR = require('jsqr')
const png = PNG.sync.read(fs.readFileSync(process.argv[2]))
const r = jsQR(new Uint8ClampedArray(png.data), png.width, png.height)
console.log(r ? r.data : '')
"""


def decode_qr(page, testid: str) -> str:
    """取 canvas 像素 → PNG → node jsqr 解码 → 返回二维码文本（解码失败返回 ''）。"""
    b64 = page.evaluate(
        """(tid) => {
          const c = document.querySelector('[data-testid="' + tid + '"]')
          if (!c) return ''
          return c.toDataURL('image/png').split(',')[1] || ''
        }""",
        testid,
    )
    if not b64:
        return ""
    png_path = Path(f"/tmp/run45a_qr_{os.getpid()}.png")
    png_path.write_bytes(base64.b64decode(b64))
    # 解码器放 frontend/ 内：require('pngjs'/'jsqr') 从 frontend/node_modules 解析
    # （放 /tmp 会沿 /tmp 向上找 node_modules 而失败）
    mjs_path = ROOT / "frontend" / f"d45a-decoder-{os.getpid()}.mjs"
    mjs_path.write_text(DECODER_MJS, encoding="utf-8")
    try:
        r = subprocess.run(
            ["node", str(mjs_path), str(png_path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if r.returncode != 0:
            print(f"  [decode node stderr] {r.stderr.strip()[:200]}")
        return r.stdout.strip()
    finally:
        for p in (png_path, mjs_path):
            try:
                p.unlink()
            except OSError:
                pass


def qr_pixel_state(page, testid: str) -> dict:
    """canvas 尺寸 + 不透明深色像素计数（非空白判定）；无元素返回 {}。
    只统计 alpha>128 的深色像素——未绘制的 canvas 是透明黑，若按 RGB 计数会
    误判为「全黑已绘制」（Run45-A 首次跑：240px 放大码在绘制前被误判就绪）。"""
    return page.evaluate(
        """(tid) => {
          const c = document.querySelector('[data-testid="' + tid + '"]')
          if (!c) return {}
          const ctx = c.getContext('2d')
          const d = ctx.getImageData(0, 0, c.width, c.height).data
          let dark = 0
          for (let i = 0; i < d.length; i += 4) if (d[i + 3] > 128 && d[i] < 128) dark++
          return { w: c.width, h: c.height, dark }
        }""",
        testid,
    )


def wait_qr_drawn(page, testid: str, timeout: int = 15) -> dict:
    """轮询直到二维码 canvas 出现且像素非空白（懒加载 chunk + 异步绘制）。"""
    state = {}
    for _ in range(timeout * 10):
        state = qr_pixel_state(page, testid)
        if state.get("dark", 0) > 100:
            return state
        time.sleep(0.1)
    return state


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run45a_{stamp}.db")
    ext_db = Path(f"/tmp/datasail_run45a_ext_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d45a-preview.config.ts"
    admin_token = ""
    flow_id = ds_id = 0

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview ----------
        if db_path.exists():
            db_path.unlink()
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
        env["DATASAIL_JWT_SECRET"] = f"run45a-{stamp}-secret-0123456789abcdef"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            cwd=ROOT / "backend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(backend_proc.pid)
        frontend_proc = subprocess.Popen(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            cwd=ROOT / "frontend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _our_pgids.append(frontend_proc.pid)
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配 + 数据源/流程/发布 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        conn = sqlite3.connect(ext_db)
        conn.executescript(
            "CREATE TABLE t (id INTEGER PRIMARY KEY, city TEXT);"
            "INSERT INTO t VALUES (1, 'Beijing'), (2, 'Shanghai');"
        )
        conn.commit()
        conn.close()
        st, ds = http(
            "/api/datasources", "POST",
            {"name": f"Run45A-DS-{stamp}", "db_type": "sqlite", "options": {"path": str(ext_db)}},
            admin_token,
        )
        check("API 建 sqlite 数据源 → 201", st == 201 and ds.get("id"), str(st))
        ds_id = ds.get("id", 0)
        dsl = {
            "nodes": [
                {
                    "id": "n1", "type": "sql_source", "label": "查城市",
                    "config": {"datasource_id": ds_id, "sql": "SELECT city FROM t", "params": {}},
                },
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, fl = http("/api/flows", "POST", {"name": f"Run45A-Flow-{stamp}", "description": "", "dsl": dsl}, admin_token)
        check("API 建流程 → 201", st == 201 and fl.get("id"), str(st))
        flow_id = fl.get("id", 0)
        st, _ = http(f"/api/flows/{flow_id}/publish", "POST", token=admin_token)
        check("API 发布 v1 → 200", st == 200, str(st))

        # ---------- 2. UI：生成分享链接 → 二维码断言 + 解码 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        share_url = ""
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)
            page.goto(BASE + "/#/flows")
            # 流程列表默认卡片视图（无 table.tbl），等流程名出现即可
            page.locator(f"text=Run45A-Flow-{stamp}").first.wait_for(state="visible", timeout=15000)
            page.locator(f"text=Run45A-Flow-{stamp}").first.click()
            page.wait_for_url(f"**/#/flows/{flow_id}", timeout=10000)
            page.locator('button:has-text("文件")').first.wait_for(state="visible", timeout=10000)
            page.locator('button:has-text("文件")').first.click()
            page.locator('button:has-text("分享链接管理")').first.wait_for(state="visible", timeout=10000)
            page.locator('button:has-text("分享链接管理")').first.click()
            page.locator('button:has-text("生成分享链接")').wait_for(state="visible", timeout=10000)

            # 生成 → 二维码区块出现
            page.locator('button:has-text("生成分享链接")').click()
            qr = page.locator('[data-testid="run45a-qr-canvas"]')
            qr.wait_for(state="visible", timeout=10000)
            check("生成链接 → 二维码 canvas 出现（data-testid 可用）", qr.count() == 1)
            check("二维码 aria-label=分享二维码", qr.get_attribute("aria-label") == "分享二维码", repr(qr.get_attribute("aria-label")))
            check("二维码下方「手机扫码打开」小字", page.locator("text=手机扫码打开").count() >= 1)

            state = wait_qr_drawn(page, "run45a-qr-canvas")
            check("二维码像素非空白（深色像素 > 100）", state.get("dark", 0) > 100, f"dark={state.get('dark')}")
            check("二维码尺寸 112×112", state.get("w") == 112 and state.get("h") == 112, f"{state.get('w')}x{state.get('h')}")

            # 输入框 URL（完整分享页地址，含 /#/share/）
            share_url = page.locator("input[readonly]").input_value()
            check("输入框为完整分享页 URL（含 /#/share/ 前缀）", "/#/share/" in share_url and share_url.startswith(BASE), share_url)

            # jsqr 解码 → 与输入框一致
            decoded = decode_qr(page, "run45a-qr-canvas")
            check("QR 解码成功且内容 == 完整分享页 URL", decoded == share_url, f"decoded={decoded[:80]}")

            # ---------- 3. 手机视口 375px：打开分享 URL 渲染正常 + 标题栏二维码放大 ----------
            mob_errors: list[str] = []
            mob_page_errors: list[str] = []
            mob = browser.new_context(viewport={"width": 375, "height": 812}, is_mobile=True)
            mpage = mob.new_page()
            mpage.on("console", lambda m: mob_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            mpage.on("pageerror", lambda e: mob_page_errors.append(str(e)))
            mpage.goto(share_url)
            mpage.wait_for_selector("text=查城市", timeout=10000)
            check("手机 375px 打开分享 URL → 流程渲染正常（节点可见）", mpage.locator("text=查城市").count() == 1)
            check("手机视图「只读分享」徽标可见", mpage.locator("text=只读分享").count() >= 1)

            # 加分项：标题栏「二维码」按钮 → 放大码弹窗
            qr_btn = mpage.locator('[data-testid="run45a-sharepage-qr-btn"]')
            qr_btn.wait_for(state="visible", timeout=5000)
            qr_btn.click()
            big_qr = mpage.locator('[data-testid="run45a-sharepage-qr-large"]')
            big_qr.wait_for(state="visible", timeout=10000)
            big_state = wait_qr_drawn(mpage, "run45a-sharepage-qr-large")
            check("SharePage 标题栏二维码按钮 → 放大码弹窗出现且非空白", big_state.get("dark", 0) > 100, f"dark={big_state.get('dark')}")
            big_decoded = decode_qr(mpage, "run45a-sharepage-qr-large")
            check("放大码内容 == 当前分享页 URL", big_decoded == share_url, f"decoded={big_decoded[:80]}")
            mpage.locator('button:has-text("关闭")').click()
            big_qr.wait_for(state="detached", timeout=5000)
            check("放大码弹窗可关闭", True)

            # ---------- 4. 撤销分享 → 二维码消失 ----------
            page.locator('button:has-text("撤销分享")').click()
            page.get_by_role("button", name="撤销", exact=True).wait_for(state="visible", timeout=5000)
            page.get_by_role("button", name="撤销", exact=True).click()
            qr.wait_for(state="detached", timeout=5000)
            check("撤销分享 → 二维码区块消失", qr.count() == 0)

            # ---------- 5. 带访问码重新生成 → QR 只含 URL，手机打开走访问码闸门 ----------
            page.fill('[data-testid="run30e-access-code-input"]', "run45a-pass")
            page.locator('button:has-text("生成分享链接")').click()
            qr.wait_for(state="visible", timeout=10000)
            wait_qr_drawn(page, "run45a-qr-canvas")
            share_url2 = page.locator("input[readonly]").input_value()
            decoded2 = decode_qr(page, "run45a-qr-canvas")
            check("设访问码后重新生成 → 新 URL 可读", share_url2 != share_url and "/#/share/" in share_url2, share_url2)
            check("设访问码场景 QR 仍只含 URL（无 ?code= 参数）", decoded2 == share_url2 and "code=" not in decoded2, f"decoded={decoded2[:80]}")

            mob2 = browser.new_context(viewport={"width": 375, "height": 812}, is_mobile=True)
            mpage2 = mob2.new_page()
            mpage2.goto(share_url2)
            code_input = mpage2.locator('[data-testid="run30e-code-input"]')
            code_input.wait_for(state="visible", timeout=10000)
            check("手机打开设码分享 → 访问码闸门出现（need_code 零改动）", True)
            mpage2.fill('[data-testid="run30e-code-input"]', "run45a-pass")
            mpage2.click('[data-testid="run30e-code-submit"]')
            mpage2.wait_for_selector("text=查城市", timeout=10000)
            check("输对访问码 → 流程内容渲染", mpage2.locator("text=查城市").count() == 1)
            mob2.close()
            mob.close()
            browser.close()

        check("管理会话全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")
        check("手机会话全程 0 JS error / 0 pageerror", not mob_errors and not mob_page_errors, f"js={mob_errors[:2]} pg={mob_page_errors[:2]}")

        # ---------- 6. 清理冒烟数据 ----------
        if flow_id:
            http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
        if ds_id:
            http(f"/api/datasources/{ds_id}", "DELETE", token=admin_token)
        try:
            ext_db.unlink()
        except OSError:
            pass

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, ext_db, preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
