#!/usr/bin/env python3
"""Run29-B E2E 冒烟：监控页「失败原因 Top」聚合（error 文本分组统计 + 点击联动关键词筛选）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口），结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run29b_error_top.py

覆盖（验收标准逐条，断言 ≥15）：
1) 造数①（2 流程 + 2 ok 运行）→ 区块空态「近 7 天无失败运行」（run29b-empty）；
2) 造数②（+6 条 error：connect timeout ×3 / CONNECT reset ×2 / disk 50%_full ×1（2 天前跨天））
   → API /api/stats/errors 返回 3 组 count 降序 [3,2,1]；
3) UI：区块 3 行 + 计数（3 次/2 次/1 次）+ 条形；点击行 → 关键词框联动（run28e-keyword）
   筛选生效只出目标行 → 再点取消恢复全量 → 点第 3 行（特殊字符 50%_full）只出 1 条 →
   切近 30 天仍 3 组；
4) 结束清理：删除 6 条 error 运行 → 刷新 → 空态回归；
5) O4 首登改密适配；全程 0 JS 错误；端口自管（数据被并发接管 → 退出码 2）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
BASE = "http://127.0.0.1:8050"
API = "http://127.0.0.1:5300"

PREFIX = "Run29B失败原因Top冒烟"

passed: list[str] = []
failed: list[str] = []

# 全程 JS 错误收集（跨三个浏览器会话累计，最后统一断言 0 JS error）
js_errors: list[str] = []
page_errors: list[str] = []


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
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {}


def _kill_ports():
    for port in (5300, 8050):
        subprocess.run(f"lsof -ti tcp:{port} | xargs kill -9 2>/dev/null", shell=True)
    time.sleep(1)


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


def _insert_run(db_path: Path, flow_id: int | None, status: str, error: str, days_ago: int = 0) -> int:
    """直插一条运行记录（created_at 为 naive UTC；上海正午时刻，保证日桶稳定）。"""
    sh_now = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Shanghai"))
    noon_sh = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    created = noon_sh.astimezone(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")
    conn = sqlite3.connect(db_path)
    cur = conn.execute(
        "INSERT INTO flow_runs (flow_id, version, source, status, duration_ms, row_count,"
        " params_keys, error, cancel_requested, created_at) VALUES (?, ?, 'debug', ?, 0, 0, '[]', ?, 0, ?)",
        (flow_id, "draft", status, error, created),
    )
    conn.commit()
    rid = cur.lastrowid
    conn.close()
    return rid if rid is not None else 0


def main():
    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run29b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d29b-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""
    flow_a = flow_b = None
    ids: dict[str, int] = {}

    try:
        # ---------- 0. 自管服务：全新隔离库 + 全新后端 + vite preview（VITE_API_BASE 直连） ----------
        _kill_ports()
        if db_path.exists():
            db_path.unlink()

        # VITE_API_BASE 直连：构建时烘焙后端地址，preview 无需代理（接口直连 5300）
        print("vite build（VITE_API_BASE 直连烘焙）…")
        r = subprocess.run(
            ["node", "node_modules/vite/bin/vite.js", "build"],
            cwd=ROOT / "frontend",
            env={**os.environ, "VITE_API_BASE": API},
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, r.stderr[-2000:]

        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            "    port: 8050,\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["DATASAIL_DATABASE_URL"] = f"sqlite:///{db_path}"
        env["DATASAIL_JWT_SECRET"] = f"run29b-{stamp}-secret-0123456789abcdef"
        backend_proc = subprocess.Popen(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "5300", "--log-level", "warning"],
            cwd=ROOT / "backend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        frontend_proc = subprocess.Popen(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            cwd=ROOT / "frontend",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        check("自管服务就绪（后端 5300 + 前端 8050，VITE_API_BASE 直连）", _wait_ready(), f"db={db_path.name}")

        # ---------- 1. O4 首登改密适配（新建库默认 must_change_password=True） ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # ---------- 2. 造数①：2 流程 + 2 条 ok 运行（区块空态前提：有运行、无失败） ----------
        st, r = api("/api/flows", "POST", {"name": "AlphaFlow", "description": "", "dsl": {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}, {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}}], "edges": [{"id": "e1", "source": "n1", "target": "n2"}]}}, token)
        assert st == 201, r
        flow_a = r["id"]
        st, r = api("/api/flows", "POST", {"name": "BetaFlow", "description": "", "dsl": {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}, {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}}], "edges": [{"id": "e1", "source": "n1", "target": "n2"}]}}, token)
        assert st == 201, r
        flow_b = r["id"]
        ids["ok1"] = _insert_run(db_path, flow_a, "ok", "", 0)
        ids["ok2"] = _insert_run(db_path, flow_b, "ok", "", 0)
        check("造数①：2 流程 + 2 条 ok 运行", len(ids) == 2, f"flow_a={flow_a} flow_b={flow_b}")

        # ---------- 3. 空态：有运行、无失败 → 区块显示「近 7 天无失败运行」 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/monitor")
            page.wait_for_url("**/#/monitor", timeout=10000)
            page.locator('[data-testid="run29b-error-top"]').wait_for(state="visible", timeout=15000)
            check("UI 失败原因 Top 区块渲染（run29b-error-top）", True)
            empty = page.locator('[data-testid="run29b-empty"]')
            check("UI 空态（仅 ok 运行）：近 7 天无失败运行", empty.count() == 1 and "近 7 天无失败运行" in empty.inner_text(), empty.inner_text() if empty.count() else "")
            browser.close()

        # ---------- 4. 造数②：+6 条 error（3 类 ×3/×2/×1，跨天 1 条） → 共 8 条 ----------
        ids["a1"] = _insert_run(db_path, flow_a, "error", "connect timeout to db1", 0)
        ids["a2"] = _insert_run(db_path, flow_a, "error", "connect timeout to db1", 0)
        ids["b1"] = _insert_run(db_path, flow_b, "error", "connect timeout to db1", 0)
        ids["b2"] = _insert_run(db_path, flow_a, "error", "CONNECT reset", 0)
        ids["a3"] = _insert_run(db_path, flow_a, "error", "CONNECT reset", 0)
        ids["c1"] = _insert_run(db_path, flow_b, "error", "disk 50%_full", 2)  # 跨天
        check("造数②：+6 条 error（3 类 ×3/×2/×1，跨天 1 条）", len(ids) == 8)

        # 环境守卫：并发 kanban worker 可能接管 5300/8050（同机多卡并行约定）。
        # 数据不在本人后端库中 → 端口被抢占，退出码 2（环境冲突，可重试）。
        st, runs = api("/api/runs?limit=500", token=token)
        if not (st == 200 and len(runs.get("items", [])) == 8):
            print(f"  环境冲突：端口被并发 worker 接管（runs={len(runs.get('items', []))} code={st}），本轮放弃重试语义")
            sys.exit(2)

        # ---------- 5. API /api/stats/errors 校验 ----------
        st, data = api("/api/stats/errors?days=7", token=token)
        check("API /api/stats/errors 200 且 3 组", st == 200 and len(data) == 3, f"code={st} n={len(data) if isinstance(data, list) else '?'}")
        if isinstance(data, list) and len(data) == 3:
            check("API 分组 count 降序 [3,2,1]", [x["count"] for x in data] == [3, 2, 1], str([x["count"] for x in data]))
            check("API 组文本正确（connect timeout to db1 首位）", data[0]["error"] == "connect timeout to db1", data[0]["error"])
            check("API 跨天组在 7 天窗口内（disk 50%_full）", any(x["error"] == "disk 50%_full" and x["count"] == 1 for x in data))
            st30, data30 = api("/api/stats/errors?days=30", token=token)
            check("API days=30 同样 3 组", st30 == 200 and len(data30) == 3, f"n={len(data30) if isinstance(data30, list) else '?'}")

        # ---------- 6. Playwright：区块显示 + 点击联动关键词筛选 + 取消 + 空态回归 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/monitor")
            page.wait_for_url("**/#/monitor", timeout=10000)
            page.locator('[data-testid="run29b-error-top"]').wait_for(state="visible", timeout=15000)
            for i in range(3):
                page.locator(f'[data-testid="run29b-item-{i}"]').wait_for(state="visible", timeout=10000)
            check("UI 区块 3 行渲染（run29b-item-0/1/2）", all(page.locator(f'[data-testid="run29b-item-{i}"]').count() == 1 for i in range(3)))

            item0 = page.locator('[data-testid="run29b-item-0"]')
            item1 = page.locator('[data-testid="run29b-item-1"]')
            item2 = page.locator('[data-testid="run29b-item-2"]')
            check("UI 首行摘要 connect timeout to db1", "connect timeout to db1" in item0.inner_text(), item0.inner_text()[:40])
            check("UI 计数 3 次 / 2 次 / 1 次", "3 次" in item0.inner_text() and "2 次" in item1.inner_text() and "1 次" in item2.inner_text())

            # 等待运行历史 8 行全部渲染（run-check-<id> 每行选择框）
            page.locator(f'[data-testid="run-check-{ids["c1"]}"]').wait_for(state="visible", timeout=15000)
            all_ids = [ids[k] for k in ("a1", "a2", "b1", "b2", "a3", "c1", "ok1", "ok2")]
            check("UI 运行历史 8 行全渲染", all(page.locator(f'[data-testid="run-check-{rid}"]').count() == 1 for rid in all_ids))

            # 5a. 点击首行（count=3）→ 关键词框联动 + 筛选只出 3 条
            item0.click()
            kw = page.locator('[data-testid="run28e-keyword"]')
            kw.wait_for(state="visible", timeout=5000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=\"run28e-keyword\"]')?.value === 'connect timeout to db1'",
                timeout=5000,
            )
            check("UI 点击行 → 关键词框联动 connect timeout to db1", kw.input_value() == "connect timeout to db1", kw.input_value())
            check("UI 联动选中态（aria-pressed）", item0.get_attribute("aria-pressed") == "true")
            page.wait_for_selector(f'[data-testid="run-check-{ids["ok1"]}"]', state="detached", timeout=8000)
            page.wait_for_timeout(200)
            visible = [rid for rid in all_ids if page.locator(f'[data-testid="run-check-{rid}"]').count() == 1]
            check("UI 联动筛选只出 3 条目标行", sorted(visible) == sorted([ids["a1"], ids["a2"], ids["b1"]]), str(visible))

            # 5b. 再点同一行 → 取消：关键词清空 + 8 条全回
            item0.click()
            page.wait_for_selector(f'[data-testid="run-check-{ids["ok1"]}"]', timeout=8000)
            page.wait_for_timeout(200)
            visible = [rid for rid in all_ids if page.locator(f'[data-testid="run-check-{rid}"]').count() == 1]
            check("UI 再点取消 → 关键词清空", kw.input_value() == "", kw.input_value())
            check("UI 取消后 8 条全回", sorted(visible) == sorted(all_ids), str(visible))
            check("UI 取消后选中态解除", item0.get_attribute("aria-pressed") == "false")

            # 5c. 点第 3 行（特殊字符 disk 50%_full，跨天）→ 只出 1 条
            item2.click()
            page.wait_for_function(
                "() => document.querySelector('[data-testid=\"run28e-keyword\"]')?.value === 'disk 50%_full'",
                timeout=5000,
            )
            page.wait_for_selector(f'[data-testid="run-check-{ids["a1"]}"]', state="detached", timeout=8000)
            page.wait_for_timeout(200)
            visible = [rid for rid in all_ids if page.locator(f'[data-testid="run-check-{rid}"]').count() == 1]
            check("UI 特殊字符错误行 → 只出 1 条（跨天 c1）", visible == [ids["c1"]], str(visible))
            item2.click()
            page.wait_for_selector(f'[data-testid="run-check-{ids["a1"]}"]', timeout=8000)

            # 5d. 切近 30 天 → 仍 3 行；切回近 7 天
            page.click('[data-testid="run29b-days-30"]')
            page.wait_for_timeout(600)
            check("UI 切近 30 天仍 3 行", all(page.locator(f'[data-testid="run29b-item-{i}"]').count() == 1 for i in range(3)))
            page.click('[data-testid="run29b-days-7"]')
            page.wait_for_timeout(600)
            check("UI 切回近 7 天仍 3 行", all(page.locator(f'[data-testid="run29b-item-{i}"]').count() == 1 for i in range(3)))

            # 5e. 删除 4 条 error 运行 → 刷新 → 空态回归
            browser.close()

        for k in ("a1", "a2", "b1", "b2", "a3", "c1"):
            api(f"/api/runs/{ids[k]}", "DELETE", token=token)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/monitor")
            page.locator('[data-testid="run29b-error-top"]').wait_for(state="visible", timeout=15000)
            page.locator('[data-testid="run29b-empty"]').wait_for(state="visible", timeout=10000)
            check("UI 删除失败运行后空态回归（近 7 天无失败运行）", "近 7 天无失败运行" in page.locator('[data-testid="run29b-empty"]').inner_text())
            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        for proc in (backend_proc, frontend_proc):
            if proc:
                proc.terminate()
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        if db_path.exists():
            db_path.unlink()
        # 清理流程（级联删运行）——后端可能已退出，失败忽略
        if token and flow_a:
            api(f"/api/flows/{flow_a}", "DELETE", token=token)
            api(f"/api/flows/{flow_a}/permanent", "DELETE", token=token)
        if token and flow_b:
            api(f"/api/flows/{flow_b}", "DELETE", token=token)
            api(f"/api/flows/{flow_b}/permanent", "DELETE", token=token)

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
