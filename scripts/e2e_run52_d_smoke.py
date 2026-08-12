#!/usr/bin/env python3
"""Run52-D 冒烟：模板选择器搜索与常用优先——搜索命中/空态 + 使用频率排序。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5384/8134，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run52-D 验收）：
1) 搜索：打开模板选择器（默认分类 销售分析 4 卡）→ 搜索「数据」跨分类平铺命中
   3 卡（含对账稽核的 数据对账，证明忽略分类分组）→ 未命中空态「清除搜索」
   → 空态按钮 / × 按钮 / Esc 三种方式即时复原；
2) 常用优先：快速上手分类原序第一为 通用查询骨架 → 选 常量数据演示（demo 无需
   数据源）填名创建 → localStorage 记 ds-template-usage-v1: constant-output=1
   → 重开选择器 快速上手 分类内 常量数据演示 排第一 → 搜索「数据」平铺视图
   同样第一 → 刷新页面重开排序保持（持久化）；
3) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm，并复核
   5384/8134 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run52_d_smoke.py
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E52D_API_PORT", "5384"))
WEB_PORT = int(os.environ.get("E2E52D_WEB_PORT", "8134"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run52D 模板搜索冒烟"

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


def _first_card_testid(page) -> str:
    """当前网格第一个卡片的 data-testid（内置卡为 tpl-card-<key>；我的模板为外层 div）。"""
    return page.evaluate(
        "document.querySelector('[data-testid=tpl-grid]')?.firstElementChild?.getAttribute('data-testid') ?? ''"
    )


def _open_picker(page):
    """从流程列表页打开模板选择器（顶部「从模板新建」按钮，title 唯一）。"""
    page.locator("button[title='从场景模板库新建流程']").first.click()
    page.wait_for_selector("[data-testid=template-search]", timeout=8000)
    page.wait_for_selector("[data-testid=tpl-grid]")


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run52d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d52d-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []
    flow_name = f"Run52D冒烟-{stamp}"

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
        env["DATASAIL_JWT_SECRET"] = f"run52d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 登录 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"
        check("admin 登录成功", bool(admin_token))

        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})  # 全新上下文 → localStorage 干净
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            # ---------- 2. 打开选择器：搜索框/分类/网格 + 默认分类 4 卡 ----------
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("button[title='从场景模板库新建流程']", timeout=15000)
            _open_picker(page)
            sales_cards = ["sales-daily", "sales-monthly", "topn-analysis", "order-margin"]
            sales_ok = all(page.locator(f"[data-testid=tpl-card-{k}]").count() == 1 for k in sales_cards)
            check(
                "模板选择器打开：搜索框 + 分类栏 + 网格，默认「销售分析」渲染 4 卡",
                sales_ok
                and page.locator("[data-testid=template-search]").count() == 1
                and page.locator("[data-testid=tpl-cat-销售分析]").count() == 1
                and page.locator("[data-testid=tpl-grid] button").count() == 4,
            )

            # ---------- 3. 搜索：跨分类平铺命中 / 未命中空态 / 三种复原 ----------
            page.locator("[data-testid=template-search]").fill("数据")
            page.wait_for_timeout(300)
            hits = ["constant-output", "api-demo", "reconcile"]  # 常量数据演示 / API 数据演示 / 数据对账
            hit_ok = all(page.locator(f"[data-testid=tpl-card-{k}]").count() == 1 for k in hits)
            # 数据对账属于「对账稽核」——默认停在 销售分析 分类仍命中，证明搜索忽略分类分组平铺
            check(
                "搜索「数据」跨分类平铺命中 3 卡（含对账稽核的 数据对账）",
                hit_ok
                and page.locator("[data-testid=tpl-grid] button").count() == 3
                and page.locator("[data-testid=tpl-card-sales-daily]").count() == 0,
                f"grid={page.locator('[data-testid=tpl-grid] button').count()}",
            )

            page.locator("[data-testid=template-search]").fill("zzzz不存在的模板")
            page.wait_for_timeout(300)
            empty_visible = page.locator("[data-testid=template-search-empty]").is_visible()
            empty_txt = page.locator("[data-testid=template-search-empty]").inner_text()
            check(
                "搜索未命中 → 空态「清除搜索」引导",
                empty_visible and "清除搜索" in empty_txt and "zzzz不存在的模板" in empty_txt,
                empty_txt.replace("\n", " ")[:60],
            )
            page.locator("[data-testid=template-search-empty] button", has_text="清除搜索").click()
            page.wait_for_timeout(200)
            check(
                "空态点「清除搜索」→ 复原分类视图 4 卡",
                all(page.locator(f"[data-testid=tpl-card-{k}]").count() == 1 for k in sales_cards)
                and page.locator("[data-testid=tpl-grid] button").count() == 4,
            )

            page.locator("[data-testid=template-search]").fill("销售")
            page.wait_for_timeout(200)
            page.locator("[data-testid=template-search]").press("Escape")
            page.wait_for_timeout(200)
            check(
                "Esc 键即时复原（销售 → Esc → 4 卡）",
                page.locator("[data-testid=template-search]").input_value() == ""
                and page.locator("[data-testid=tpl-grid] button").count() == 4,
            )

            page.locator("[data-testid=template-search]").fill("库存")
            page.wait_for_timeout(200)
            page.locator("[data-testid=template-search-clear]").click()
            page.wait_for_timeout(200)
            check(
                "× 按钮清空复原（库存 → × → 4 卡）",
                page.locator("[data-testid=template-search]").input_value() == ""
                and page.locator("[data-testid=tpl-grid] button").count() == 4,
            )

            # ---------- 4. 常用优先：用模板 → localStorage 计数 → 重开/搜索/刷新排前 ----------
            page.locator("[data-testid=tpl-cat-快速上手]").click()
            page.wait_for_timeout(200)
            check(
                "切「快速上手」：原序第一为 通用查询骨架（6 卡）",
                _first_card_testid(page) == "tpl-card-query-filter-output"
                and page.locator("[data-testid=tpl-grid] button").count() == 6,
                f"first={_first_card_testid(page)}",
            )

            # 选 常量数据演示（demo 模板无需数据源）→ 填流程名 → 创建并打开
            page.locator("[data-testid=tpl-card-constant-output]").click()
            page.locator("[data-testid=tpl-flow-name]").fill(flow_name)
            page.locator("[data-testid=tpl-create-btn]").click()
            page.wait_for_url("**/#/flows/*", timeout=10000)
            m = re.search(r"#/flows/(\d+)", page.url)
            assert m, f"未跳转到流程编辑器: {page.url}"
            flow_ids.append(int(m.group(1)))
            check(
                "选 常量数据演示 填名 → 创建并打开 → 跳转编辑器",
                bool(m) and "Run52D冒烟" in flow_name,
                f"flow_id={m.group(1)}",
            )
            usage = page.evaluate("JSON.parse(localStorage.getItem('ds-template-usage-v1') || '{}')")
            check("localStorage 记录 ds-template-usage-v1: constant-output=1", usage.get("constant-output") == 1, str(usage))

            # 重开选择器：快速上手 分类内 使用过的排第一
            page.goto(BASE + "/#/flows")
            page.wait_for_selector("button[title='从场景模板库新建流程']", timeout=15000)
            _open_picker(page)
            page.locator("[data-testid=tpl-cat-快速上手]").click()
            page.wait_for_timeout(200)
            check(
                "重开选择器：快速上手 内 常量数据演示 排第一（使用过的排前）",
                _first_card_testid(page) == "tpl-card-constant-output",
                f"first={_first_card_testid(page)}",
            )

            # 搜索平铺视图同样规则：搜索「数据」命中 3 卡，使用过的 常量数据演示 仍第一
            page.locator("[data-testid=template-search]").fill("数据")
            page.wait_for_timeout(200)
            check(
                "搜索「数据」平铺：常量数据演示仍第一（常用优先同规则）",
                _first_card_testid(page) == "tpl-card-constant-output"
                and page.locator("[data-testid=tpl-grid] button").count() == 3,
                f"first={_first_card_testid(page)}",
            )

            # 刷新页面（持久化）→ 重开 → 排序保持
            page.reload()
            page.wait_for_selector("button[title='从场景模板库新建流程']", timeout=15000)
            _open_picker(page)
            page.locator("[data-testid=tpl-cat-快速上手]").click()
            page.wait_for_timeout(200)
            check(
                "刷新页面重开：排序保持（localStorage 持久化）",
                _first_card_testid(page) == "tpl-card-constant-output",
                f"first={_first_card_testid(page)}",
            )
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 5. 清理冒烟数据（UI 建的流程永久删除） ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
            http(f"/api/flows/{fid}/permanent", "DELETE", token=admin_token)
        st, fls = http("/api/flows", token=admin_token)
        names = [f["name"] for f in fls]
        check("冒烟流程已清理（无 Run52D 前缀）", all(not n.startswith("Run52D") for n in names), str(names[:3]))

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
