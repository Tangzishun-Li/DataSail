#!/usr/bin/env python3
"""Run57-B 冒烟：监控页「节点失败分布」TOP 榜——node_outputs 跨运行聚合。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5388/8138，仅动这两个端口，可用环境变量覆盖），结束清理进程、临时库
（含 wal/shm）与预览配置。造数采用「停后端 → 直插 flow_runs → 重启后端」的
既有模式：先经 API 建流程（拿 flow_id），停后端避免 sqlite 跨进程写锁，sqlite3
直插运行记录（node_outputs 存 JSON 文本），再重启同一后端。

覆盖（Run57-B 验收，断言 ≥15）：
1) 造数前 API/UI 空态：days=7 返回 []，监控页卡片显示「窗口内无失败节点」；
2) 造数（停后端直插 9 条运行：多运行多节点 / 同 label 跨流程 / 老记录无
   node_outputs / 窗口外 8 天前 / 仅成功运行）→ API days=7 返回 3 组：
   查订单表 failures=3 runs_containing=5 rate=0.6 flow_count=2（跨流程合并，
   A3/B2 中该节点 ok 出现也计入容器数）、字段清洗与拉取外部接口 failures=1
   rate=0.5（runs_containing=2：含成功出现的运行）；
3) days=30 窗口：8 天前的失败计入 → 查订单表 failures=4；days=2 白名单外 422；
4) UI：卡片 3 行（label + 失败次数 + 失败率徽章 + 涉及流程数），切近 30 天 →
   首行「4 次」，切回近 7 天 →「3 次」；
5) 全程 0 JS error；结束清理：冒烟流程永久删除、进程与临时文件（含 wal/shm）
   清理并复核端口无残留监听。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run57_b_smoke.py
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E57B_API_PORT", "5388"))
WEB_PORT = int(os.environ.get("E2E57B_WEB_PORT", "8138"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run57B 节点失败分布冒烟"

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


def _start_backend(env: dict, db_path: Path):
    proc = subprocess.Popen(
        [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
        cwd=ROOT / "backend",
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    _our_pgids.append(proc.pid)
    return proc


def _stop_backend(proc):
    """停后端（SIGTERM 优雅退出 → 兜底 kill），等待端口释放，避免直插期间写锁。"""
    if proc is None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    for _ in range(30):
        if not _ports_free():
            time.sleep(0.5)
        else:
            break
    subprocess.run(f"lsof -ti tcp:{API_PORT} | xargs kill -9 2>/dev/null", shell=True)
    time.sleep(0.5)


def _insert_run(db_path: Path, flow_id: int | None, status: str, node_outputs, days_ago: int = 0) -> int:
    """直插一条运行记录（created_at 为 naive UTC；上海正午时刻，保证日桶稳定）。

    node_outputs 传 dict/None/任意 JSON 值（None 模拟 M4 之前老记录）。
    """
    sh_now = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Shanghai"))
    noon_sh = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    created = noon_sh.astimezone(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")
    conn = sqlite3.connect(db_path)
    no_json = json.dumps(node_outputs, ensure_ascii=False) if node_outputs is not None else None
    cur = conn.execute(
        "INSERT INTO flow_runs (flow_id, version, source, status, duration_ms, row_count,"
        " params_keys, error, cancel_requested, node_outputs, created_at)"
        " VALUES (?, 'draft', 'debug', ?, 100, 0, '[]', ?, 0, ?, ?)",
        (flow_id, status, "boom" if status == "error" else "", no_json, created),
    )
    conn.commit()
    rid = cur.lastrowid
    conn.close()
    return rid if rid is not None else 0


def _node(status: str = "ok", error: str = "") -> dict:
    """M4 摘要形状的节点输出条目。"""
    return {"schema": [], "records": [], "row_count": 0, "cached": False, "_truncated": False, "warning": "", "mocked": False, "status": status, "error": error}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run57b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d57b-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []
    flow_prefix = f"Run57B冒烟-{stamp}"
    backend_proc = None

    try:
        # ---------- 0b. 自管服务：全新隔离库后端 + vite preview（代理 /api） ----------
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
        env["DATASAIL_JWT_SECRET"] = f"run57b-{stamp}-secret-0123456789abcdef"
        backend_proc = _start_backend(env, db_path)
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
            st2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200)
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"
        check("admin 登录成功", bool(admin_token))

        # ---------- 2. 造数①（无运行）：2 流程（同 label「查订单表」跨流程复用） ----------
        dsl_a = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查订单表", "config": {"sql": "SELECT 1", "datasource_id": None}},
                {"id": "n2", "type": "output", "label": "输出结果", "config": {"fields": []}},
                {"id": "n3", "type": "transform", "label": "字段清洗", "config": {"operation": "dedup"}},
            ],
            "edges": [],
        }
        dsl_b = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查订单表", "config": {"sql": "SELECT 1", "datasource_id": None}},
                {"id": "n4", "type": "http_source", "label": "拉取外部接口", "config": {"url": "http://example.com"}},
            ],
            "edges": [],
        }
        for tag, dsl in (("A", dsl_a), ("B", dsl_b)):
            st, fl = http("/api/flows", "POST",
                          {"name": f"{flow_prefix}-{tag}", "description": "Run57B 冒烟", "dsl": dsl},
                          token=admin_token)
            assert st == 201, fl
            flow_ids.append(fl["id"])
        check("造数①：2 流程已建（同 label 跨流程复用「查订单表」）", len(flow_ids) == 2, f"ids={flow_ids}")

        # ---------- 3. 造数②①：停后端 → 直插 1 条 ok 运行（让统计区渲染）→ 重启后端 ----------
        _stop_backend(backend_proc)
        backend_proc = None
        _insert_run(db_path, flow_ids[0], "ok", {"n1": _node()}, days_ago=0)
        backend_proc = _start_backend(env, db_path)
        check("造数①：停后端直插 1 条 ok 运行后重启后端", _wait_ready())

        # ---------- 4. 空态：有运行、无失败 → API [] + UI「窗口内无失败节点」 ----------
        st, empty = http("/api/stats/node-failures?days=7", token=admin_token)
        check("空态 API days=7 → []（有运行、无失败）", st == 200 and empty == [], str(empty)[:60])

        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/monitor")
            page.wait_for_url("**/#/monitor", timeout=15000)
            page.wait_for_selector("[data-testid=run57b-node-failures]", timeout=15000)
            page.wait_for_selector("[data-testid=run57b-empty]", timeout=10000)
            check("UI 空态「窗口内无失败节点」", page.locator("[data-testid=run57b-empty]").inner_text().strip() == "窗口内无失败节点")
            browser.close()

        # ---------- 5. 造数②：停后端 → 直插 8 条运行 → 重启后端 ----------
        #   A1/A2/A3：流程A 失败运行（n1 两次失败；n3 一次失败、n2 一次成功出现）
        #   B1/B2/B3：流程B 失败运行（n1 失败→跨流程合并；n4 失败；B3 在 8 天前=7 天窗口外）
        #   老记录：node_outputs=NULL 的 error 运行（M4 之前）→ 容错跳过
        #   ok 运行：status=ok 不进失败窗口
        fa, fb = flow_ids
        _stop_backend(backend_proc)
        backend_proc = None
        _insert_run(db_path, fa, "error", {"n1": _node("error", "connect timeout"), "n2": _node()}, days_ago=0)
        _insert_run(db_path, fa, "error", {"n1": _node("error", "connect timeout"), "n3": _node()}, days_ago=0)
        _insert_run(db_path, fa, "error", {"n1": _node(), "n2": _node(), "n3": _node("error", "type mismatch")}, days_ago=6)
        _insert_run(db_path, fb, "error", {"n1": _node("error", "connect timeout"), "n4": _node()}, days_ago=0)
        _insert_run(db_path, fb, "error", {"n1": _node(), "n4": _node("error", "http 502")}, days_ago=0)
        _insert_run(db_path, fb, "error", {"n1": _node("error", "connect timeout")}, days_ago=8)  # 7 天窗口外
        _insert_run(db_path, fa, "error", None, days_ago=0)  # 老记录无 node_outputs
        _insert_run(db_path, fa, "ok", {"n1": _node()}, days_ago=0)
        backend_proc = _start_backend(env, db_path)
        check("造数②：停后端直插 8 条运行后重启后端", _wait_ready())

        # ---------- 6. API 聚合核对 ----------
        st, d7 = http("/api/stats/node-failures?days=7", token=admin_token)
        assert st == 200, d7
        by_label = {x["label"]: x for x in d7}
        check("days=7 → 3 组失败节点", len(d7) == 3, f"labels={list(by_label)}")
        top = by_label.get("查订单表")
        check("首榜「查订单表」failures=3（A1+A2+B1，跨流程合并）", top is not None and top["failures"] == 3, str(top))
        check("「查订单表」runs_containing=5 rate=0.6（A3/B2 中该节点 ok 出现也计入）",
              top is not None and top["runs_containing"] == 5 and top["failure_rate"] == round(3 / 5, 4), str(top))
        check("「查订单表」flow_count=2（同 label 跨流程）", top is not None and top["flow_count"] == 2)
        wc = by_label.get("字段清洗")
        check("「字段清洗」failures=1 rate=0.5（含成功出现 1 次→runs_containing=2）",
              wc is not None and wc["failures"] == 1 and wc["runs_containing"] == 2 and wc["failure_rate"] == 0.5, str(wc))
        ext = by_label.get("拉取外部接口")
        check("「拉取外部接口」failures=1 flow_count=1", ext is not None and ext["failures"] == 1 and ext["flow_count"] == 1, str(ext))
        check("排序：failures 降序、首行即「查订单表」", len(d7) > 0 and d7[0]["label"] == "查订单表", str([x["label"] for x in d7]))
        st, d30 = http("/api/stats/node-failures?days=30", token=admin_token)
        top30 = next((x for x in d30 if x["label"] == "查订单表"), None)
        check("days=30 → 8 天前失败计入「查订单表」failures=4", top30 is not None and top30["failures"] == 4, str(top30))
        st_bad, _ = http("/api/stats/node-failures?days=2", token=admin_token)
        check("days=2 白名单外 → 422", st_bad == 422, f"got={st_bad}")
        st_no, _ = http("/api/stats/node-failures")
        check("匿名访问 → 401", st_no == 401, f"got={st_no}")

        # ---------- 7. UI：卡片 3 行 + 失败次数/率徽章/流程数 + 7|30 天切换 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/monitor")
            page.wait_for_url("**/#/monitor", timeout=15000)
            page.wait_for_selector("[data-testid=run57b-node-failures]", timeout=15000)
            page.wait_for_selector("[data-testid=run57b-item-2]", timeout=10000)
            card = page.locator("[data-testid=run57b-node-failures]")
            row0 = card.locator("[data-testid=run57b-item-0]")
            check("卡片渲染 3 行（TOP3）", card.locator("[data-testid^=run57b-item-]").count() == 3)
            row0_text = row0.inner_text()
            check("首行「查订单表 3 次 60.0% 2 流程」", "查订单表" in row0_text and "3 次" in row0_text
                  and "60.0%" in row0_text and "2 流程" in row0_text, row0_text.replace("\n", " | "))
            card.locator("[data-testid=run57b-days-30]").click()
            page.wait_for_timeout(800)
            check("切近 30 天 → 首行「4 次」", "4 次" in row0.inner_text(), row0.inner_text().replace("\n", " | "))
            card.locator("[data-testid=run57b-days-7]").click()
            page.wait_for_timeout(800)
            check("切回近 7 天 → 首行「3 次」", "3 次" in row0.inner_text(), row0.inner_text().replace("\n", " | "))
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 7. 清理冒烟数据（API 建的流程永久删除） ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
            http(f"/api/flows/{fid}/permanent", "DELETE", token=admin_token)
        st, fls = http("/api/flows", token=admin_token)
        names = [f["name"] for f in fls]
        check("冒烟流程已清理（无 Run57B 前缀）", all(not n.startswith("Run57B") for n in names), str(names[:3]))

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
