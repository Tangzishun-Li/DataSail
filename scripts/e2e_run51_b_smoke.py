#!/usr/bin/env python3
"""Run51-B 冒烟：分享列表搜索与排序（分享一多秒定位——关键词 + 三键排序）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5382/8132，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run51-B 验收）：
1) API：建 3 个不同到期/名字的分享（1/7/365 天）+ 累计访问次数 →
   默认序 = 到期升序；keyword 命中/未命中；% 通配符转义（搜「100%」不退化匹配全部）；
   sort=view_count desc / created_at desc 生效；非法 sort → 422；
2) UI：打开 FlowsPage「分享管理」弹窗 → 搜索框输入关键词防抖过滤（只剩 1 行）→
   清空按钮复原 → 再输关键词 Esc 复原 → 点「访问」排序行序变化（访问最多排最前）→
   全程 0 JS error；
3) 结束清理（冒烟流程/分享 + 进程 + 临时库含 wal/shm，并复核 5382/8132 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run51_b_smoke.py
"""
from __future__ import annotations

import json
import os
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
API_PORT = int(os.environ.get("E2E51B_API_PORT", "5382"))
WEB_PORT = int(os.environ.get("E2E51B_WEB_PORT", "8132"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run51B 分享搜索排序冒烟"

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


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run51b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d51b-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []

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
        env["DATASAIL_JWT_SECRET"] = f"run51b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + API 前置：建 3 个不同到期分享 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # 名字刻意让 keyword 子串可区分；到期 1/7/365 天错开排序
        names = ["销售日报分享", "员工名单分享", "月度报表分享"]
        tokens: dict[str, str] = {}
        for name, days in zip(names, (1, 7, 365), strict=True):
            st, fl = http("/api/flows", "POST", {"name": name, "description": "", "dsl": {"nodes": [], "edges": []}}, admin_token)
            assert st == 201, f"建流程失败 {st}: {fl}"
            flow_ids.append(fl["id"])
            st, sh = http(f"/api/flows/{fl['id']}/share", "POST", {"expires_days": days}, admin_token)
            assert st == 200, f"建分享失败 {st}: {sh}"
            tokens[name] = sh["token"]
        check("建 3 流程并分享（1/7/365 天到期）", len(flow_ids) == 3 and all(tokens.values()), f"ids={flow_ids}")

        def names_of(items: list) -> list[str]:
            return [it["flow_name"] for it in items]

        # 累计访问次数：销售 2 次、月度 1 次（员工 0 次）→ view_count 序与到期序错开
        for _ in range(2):
            assert http(f"/share/{tokens['销售日报分享']}")[0] == 200
        assert http(f"/share/{tokens['月度报表分享']}")[0] == 200
        st, items = http("/api/shares", token=admin_token)
        check("默认序 = 到期升序（销售→员工→月度）", st == 200 and names_of(items) == ["销售日报分享", "员工名单分享", "月度报表分享"], str(names_of(items)))

        # ---------- 2. API：keyword 命中/未命中 + 通配符转义 + 三键排序 + 422 ----------
        st, items = http("/api/shares?keyword=" + urllib.parse.quote("员工"), token=admin_token)
        check("keyword 命中：员工 → 仅员工名单分享", st == 200 and names_of(items) == ["员工名单分享"], str(names_of(items)))
        st, items = http("/api/shares?keyword=" + urllib.parse.quote("不存在"), token=admin_token)
        check("keyword 未命中 → 空列表", st == 200 and items == [], str(items))

        # % 通配符转义：新建「进度100%流程」分享，搜 100% 只命中它（不退化匹配全部）
        st, fl = http("/api/flows", "POST", {"name": "进度100%流程", "description": "", "dsl": {"nodes": [], "edges": []}}, admin_token)
        assert st == 201, f"建流程失败 {st}: {fl}"
        flow_ids.append(fl["id"])
        st, sh = http(f"/api/flows/{fl['id']}/share", "POST", {"expires_days": 90}, admin_token)
        assert st == 200, f"建分享失败 {st}: {sh}"
        st, items = http("/api/shares?keyword=" + urllib.parse.quote("100%"), token=admin_token)
        check("通配符转义：搜「100%」仅命中 进度100%流程", st == 200 and names_of(items) == ["进度100%流程"], str(names_of(items)))
        st, items = http("/api/shares?keyword=" + urllib.parse.quote("报表"), token=admin_token)
        check("keyword 仍可命中其它（报表 → 月度报表分享）", st == 200 and names_of(items) == ["月度报表分享"], str(names_of(items)))

        st, items = http("/api/shares?sort=view_count&order=desc", token=admin_token)
        check("sort=view_count desc：销售(2)→月度(1)→员工(0)", st == 200 and names_of(items)[:2] == ["销售日报分享", "月度报表分享"], str(names_of(items)))
        st, items = http("/api/shares?sort=created_at&order=desc", token=admin_token)
        check("sort=created_at desc：后建在前", st == 200 and names_of(items) == ["进度100%流程", "月度报表分享", "员工名单分享", "销售日报分享"], str(names_of(items)))
        st, bad = http("/api/shares?sort=bogus", token=admin_token)
        check("非法 sort 值 → 422", st == 422, str(bad.get("detail", ""))[:60])

        # ---------- 3. UI：分享管理弹窗 → 搜索防抖过滤 → 清空/Esc 复原 → 排序生效 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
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
            page.wait_for_selector('button[title="查看全部活跃分享链接（含过期倒计时，可一键撤销）"]', timeout=15000)
            page.locator('button[title="查看全部活跃分享链接（含过期倒计时，可一键撤销）"]').click()
            page.wait_for_selector("[data-testid=run51b-share-search]", timeout=10000)
            row_sel = "[data-testid^=run29d-share-row-]"
            page.wait_for_selector(row_sel, timeout=10000)

            def row_names() -> list[str]:
                return [page.locator(row_sel).nth(i).inner_text().split("\n")[0].strip() for i in range(page.locator(row_sel).count())]

            check("UI：分享管理弹窗打开，默认 4 行（含新进度流程）", page.locator(row_sel).count() == 4, str(row_names()))

            # 搜索：输入「员工」→ 防抖 300ms 后只剩 1 行
            page.locator("[data-testid=run51b-share-search]").fill("员工")
            page.wait_for_selector(f"{row_sel} >> text=员工名单分享", timeout=10000)
            page.wait_for_timeout(500)  # 防抖 + 重拉完成后复核行数
            check("UI：搜索「员工」过滤后仅剩 1 行", page.locator(row_sel).count() == 1 and "员工名单分享" in row_names()[0], str(row_names()))

            # 清空按钮 → 复原 4 行
            page.locator("[data-testid=run51b-share-search-clear]").click()
            page.wait_for_function(
                "(sel) => document.querySelectorAll(sel).length === 4",
                arg=row_sel,
                timeout=10000,
            )
            check("UI：清空按钮复原 4 行", True, str(row_names()))

            # 再输入 → Esc → 复原 4 行
            page.locator("[data-testid=run51b-share-search]").fill("销售")
            page.wait_for_selector(f"{row_sel} >> text=销售日报分享", timeout=10000)
            page.keyboard.press("Escape")
            page.wait_for_function(
                "(sel) => document.querySelectorAll(sel).length === 4",
                arg=row_sel,
                timeout=10000,
            )
            check("UI：Esc 复原 4 行", page.locator("[data-testid=run51b-share-search]").input_value() == "", "")

            # 排序：点「访问」→ 换键默认升序（0 次员工排最前，rows[0] 与默认到期序的
            # 销售区分）；再点「访问」→ 反转降序（销售 2 次排最前，rows[1] 与升序的
            # 进度100%区分）——两击都等重拉完成后的真实行序
            page.locator("[data-testid=run51b-sort-view_count]").click()
            page.wait_for_function(
                """(sel) => {
                    const rows = document.querySelectorAll(sel);
                    return rows.length === 4 && rows[0].innerText.includes('员工名单分享') && rows[3].innerText.includes('销售日报分享');
                }""",
                arg=row_sel,
                timeout=10000,
            )
            check("UI：点「访问」→ 访问升序（0 次员工排最前）", True, str(row_names()))
            page.locator("[data-testid=run51b-sort-view_count]").click()
            page.wait_for_function(
                """(sel) => {
                    const rows = document.querySelectorAll(sel);
                    return rows.length === 4 && rows[0].innerText.includes('销售日报分享') && rows[1].innerText.includes('月度报表分享');
                }""",
                arg=row_sel,
                timeout=10000,
            )
            check("UI：再点「访问」→ 访问降序（销售 2 次排最前）", True, str(row_names()))
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 清理冒烟数据（流程 + 分享级联删除） ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
            http(f"/api/flows/{fid}/permanent", "DELETE", token=admin_token)
        st, shares = http("/api/shares", token=admin_token)
        check("冒烟流程与分享已清理", st == 200 and shares == [], f"剩 {len(shares)} 个")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        time.sleep(1)
        for pth in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg):
            try:
                pth.unlink()
            except OSError:
                pass
        ports_free = _ports_free()
        leftovers = [p for p in (db_path, db_path.with_suffix(db_path.suffix + "-shm"), db_path.with_suffix(db_path.suffix + "-wal"), preview_cfg) if p.exists()]
        print(f"  清理复核：端口 {'空闲' if ports_free else '仍被占用!'} 临时文件残留 {[p.name for p in leftovers] or '无'}")
        if not ports_free or leftovers:
            print("  残留告警：清理不彻底，请人工检查")


if __name__ == "__main__":
    sys.exit(main())
