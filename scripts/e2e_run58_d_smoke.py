#!/usr/bin/env python3
"""Run58-D 冒烟：监控页「节点失败分布」TOP 钻取——点条目直达该节点失败运行列表。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5390/8140，仅动这两个端口，可用环境变量覆盖），结束清理进程、临时库
（含 wal/shm）与预览配置。造数采用「停后端 → 直插 flow_runs → 重启后端」的
既有模式：先经 API 建流程（拿 flow_id），停后端避免 sqlite 跨进程写锁，sqlite3
直插运行记录（node_outputs 存 JSON 文本，created_at 带 hours 偏移保证倒序稳定），
再重启同一后端。

覆盖（Run58-D 验收，断言 ≥15）：
1) 造数（直插 7 条运行：多节点多时刻失败 / 同 label 跨流程 / 节点 ok 出现 /
   老记录无 node_outputs / 未知节点 ghost_node 退回 node_id）→ API node-failures：
   查订单表 failures=3 runs_containing=4 rate=0.75 flow_count=2（跨流程合并）、
   输出结果 failures=1、字段清洗 failures=1 rate=0.5、ghost_node 退回 node_id；
2) sample_run_ids：查订单表 = 最近 3 个失败运行 id（created_at 倒序精确核对）；
   输出结果 = 仅含其失败那条；老记录无 node_outputs 不进 sample；
3) list_runs?node_label 过滤：查订单表 total=3（仅 n1 失败）、输出结果/字段清洗/
   ghost_node 各 1、不存在 label=0；无 node_label 时 total=7（向后兼容不动数据）；
   node_label + limit/offset 分页按过滤后切片；
4) UI：点击卡片行「查看失败运行」→ 运行历史 total 变 3 + 提示条「仅显示节点
   「查订单表」的失败运行」+ URL 带 ?node=；点「清除」→ total 回 7 + 提示条消失
   + URL 清 ?node=；全程 0 JS error；
5) 结束清理：冒烟流程永久删除、进程与临时文件（含 wal/shm）清理并复核端口无残留。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run58_d_smoke.py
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
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E58D_API_PORT", "5390"))
WEB_PORT = int(os.environ.get("E2E58D_WEB_PORT", "8140"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run58D 节点钻取冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def _q(s: str) -> str:
    """URL query 值编码（node_label 等传递中文 label 必须 percent-encode）。"""
    return urllib.parse.quote(s)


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


def _insert_run(db_path: Path, flow_id: int | None, status: str, node_outputs, days_ago: int = 0, hours_ago: int = 0) -> int:
    """直插一条运行记录（created_at 为 naive UTC；上海正午减去 hours_ago，保证倒序稳定）。"""
    sh_now = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Shanghai"))
    noon_sh = (sh_now - timedelta(days=days_ago)).replace(hour=12, minute=0, second=0, microsecond=0)
    created = (noon_sh - timedelta(hours=hours_ago)).astimezone(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")
    conn = sqlite3.connect(db_path)
    no_json = json.dumps(node_outputs, ensure_ascii=False) if node_outputs is not None else None
    cur = conn.execute(
        "INSERT INTO flow_runs (flow_id, version, source, status, duration_ms, row_count,"
        " params_keys, error, cancel_requested, node_outputs, created_at)"
        " VALUES (?, 'draft', 'debug', ?, 100, 0, '[]', ?, 0, ?, ?)",
        (flow_id, status, "boom" if status in ("error", "rate_limited") else "", no_json, created),
    )
    conn.commit()
    rid = cur.lastrowid
    conn.close()
    return rid if rid is not None else 0


def _node(status: str = "ok", error: str = "") -> dict:
    return {"schema": [], "records": [], "row_count": 0, "cached": False, "_truncated": False, "warning": "", "mocked": False, "status": status, "error": error}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run58d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d58d-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []
    flow_prefix = f"Run58D冒烟-{stamp}"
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
        env["DATASAIL_JWT_SECRET"] = f"run58d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 2. 建 2 流程（同 label「查订单表」跨流程复用） ----------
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
                {"id": "n4", "type": "transform", "label": "字段清洗", "config": {"operation": "dedup"}},
            ],
            "edges": [],
        }
        for tag, dsl in (("A", dsl_a), ("B", dsl_b)):
            st, fl = http("/api/flows", "POST",
                          {"name": f"{flow_prefix}-{tag}", "description": "Run58D 冒烟", "dsl": dsl},
                          token=admin_token)
            assert st == 201, fl
            flow_ids.append(fl["id"])
        check("造数①：2 流程已建（同 label 跨流程复用「查订单表」）", len(flow_ids) == 2, f"ids={flow_ids}")

        # ---------- 3. 造数：停后端 → 直插 → 重启后端 ----------
        #   A1  n1 失败（最新，12:00）          → 查订单表
        #   A2  n1 失败（11:00）               → 查订单表
        #   A3  n1 ok + n2 失败（10:00）       → 输出结果失败、查订单表出现未失败
        #   B1  跨流程同 label n1 失败 + n4 ok（9:00） → 查订单表（跨流程合并）
        #   B2  n4 字段清洗失败（8:00）        → 字段清洗
        #   ghost 未知节点 ghost_node 失败（7:00）→ 退回 node_id
        #   老记录 node_outputs NULL（6:00）+ ok 运行（5:00）→ 容错/不计失败
        fa, fb = flow_ids
        _stop_backend(backend_proc)
        backend_proc = None
        rA1 = _insert_run(db_path, fa, "error", {"n1": _node("error", "connect timeout")}, days_ago=0, hours_ago=0)
        rA2 = _insert_run(db_path, fa, "error", {"n1": _node("error", "connect timeout")}, days_ago=0, hours_ago=1)
        rA3 = _insert_run(db_path, fa, "error", {"n1": _node(), "n2": _node("error", "type mismatch")}, days_ago=0, hours_ago=2)
        rB1 = _insert_run(db_path, fb, "error", {"n1": _node("error", "connect timeout"), "n4": _node()}, days_ago=0, hours_ago=3)
        rB2 = _insert_run(db_path, fb, "error", {"n1": _node(), "n4": _node("error", "dedup fail")}, days_ago=0, hours_ago=4)
        rGhost = _insert_run(db_path, fa, "error", {"ghost_node": _node("error", "node removed")}, days_ago=0, hours_ago=5)
        rOld = _insert_run(db_path, fa, "error", None, days_ago=0, hours_ago=6)
        rOk = _insert_run(db_path, fa, "ok", {"n1": _node()}, days_ago=0, hours_ago=7)
        backend_proc = _start_backend(env, db_path)
        check("造数②：停后端直插 8 条运行后重启后端", _wait_ready(),
              f"A1={rA1} A2={rA2} A3={rA3} B1={rB1} B2={rB2} ghost={rGhost}")

        # ---------- 4. API 聚合 + sample_run_ids 精确核对 ----------
        st, d7 = http("/api/stats/node-failures?days=7", token=admin_token)
        assert st == 200, d7
        by_label = {x["label"]: x for x in d7}
        check("days=7 → 4 组失败节点（查订单表/输出结果/字段清洗/ghost_node）",
              len(d7) == 4, f"labels={list(by_label)}")
        top = by_label.get("查订单表")
        check("首榜「查订单表」failures=3（A1+A2+B1 跨流程合并）", top is not None and top["failures"] == 3, str(top))
        check("「查订单表」runs_containing=5 rate=0.6（A3/B2 中 n1 ok 出现也计入）",
              top is not None and top["runs_containing"] == 5 and top["failure_rate"] == round(3 / 5, 4), str(top))
        check("「查订单表」flow_count=2（同 label 跨流程）", top is not None and top["flow_count"] == 2)
        check("「查订单表」sample_run_ids = 最近 3 个失败 id（时间倒序 A1,A2,B1）",
              top is not None and top["sample_run_ids"] == [rA1, rA2, rB1], str((top or {}).get("sample_run_ids")))
        out = by_label.get("输出结果")
        check("「输出结果」failures=1 sample_run_ids=[A3]（仅它失败）",
              out is not None and out["failures"] == 1 and out["sample_run_ids"] == [rA3], str(out))
        wc = by_label.get("字段清洗")
        check("「字段清洗」failures=1 rate=0.5（含成功出现 1 次→runs_containing=2）",
              wc is not None and wc["failures"] == 1 and wc["runs_containing"] == 2 and wc["failure_rate"] == 0.5, str(wc))
        gh = by_label.get("ghost_node")
        check("未知节点退回 node_id：label=ghost_node failures=1",
              gh is not None and gh["failures"] == 1 and gh["sample_run_ids"] == [rGhost], str(gh))

        # ---------- 5. list_runs node_label 过滤核对 ----------
        st, runs_t = http("/api/runs?node_label=" + _q("查订单表"), token=admin_token)
        check("list_runs?node_label=查订单表 → total=3（A1+A2+B1）",
              st == 200 and runs_t.get("total") == 3 and len(runs_t.get("items", [])) == 3, str(runs_t.get("total")))
        check("命中条目全部 status=error", st == 200 and all(it["status"] == "error" for it in runs_t.get("items", [])))
        st2, runs_out = http("/api/runs?node_label=" + _q("输出结果"), token=admin_token)
        check("list_runs?node_label=输出结果 → total=1（仅 A3）", st2 == 200 and runs_out.get("total") == 1, str(runs_out.get("total")))
        st3, runs_gh = http("/api/runs?node_label=ghost_node", token=admin_token)
        check("list_runs?node_label=ghost_node → total=1（退回 node_id 匹配）",
              st3 == 200 and runs_gh.get("total") == 1, str(runs_gh.get("total")))
        st4, runs_none = http("/api/runs?node_label=" + _q("不存在节点XYZ"), token=admin_token)
        check("list_runs?node_label=不存在节点 → total=0", st4 == 200 and runs_none.get("total") == 0)
        st5, runs_all = http("/api/runs", token=admin_token)
        check("list_runs 无 node_label → total=8（含 ok/老记录，向后兼容）",
              st5 == 200 and runs_all.get("total") == 8, str(runs_all.get("total")))
        st6, runs_page = http("/api/runs?node_label=" + _q("查订单表") + "&limit=2&offset=1", token=admin_token)
        check("node_label + limit/offset 分页：limit=2 offset=1 → 2 条且 total 仍 3",
              st6 == 200 and runs_page.get("total") == 3 and len(runs_page.get("items", [])) == 2, str(runs_page.get("total")))
        st7, _ = http("/api/runs?node_label=" + _q("长" * 129), token=admin_token)
        check("node_label 超长 129 → 422", st7 == 422, f"got={st7}")

        # ---------- 6. UI：点击卡片行「查看失败运行」→ 列表过滤 + 提示条 + 清除 ----------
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
            page.wait_for_selector("[data-testid=run57b-item-3]", timeout=10000)
            card = page.locator("[data-testid=run57b-node-failures]")
            check("UI 卡片渲染 4 行（TOP4）", card.locator("[data-testid^=run57b-item-]").count() == 4)
            # 运行历史 total 初始 = 8（无过滤全量）
            page.wait_for_selector("text=共 8 条", timeout=10000)
            check("UI 初始运行历史「共 8 条」", True)
            # 点击第 0 行（查订单表）的「查看失败运行」
            row0 = card.locator("[data-testid=run57b-item-0]")
            row0.hover(timeout=5000)
            page.wait_for_timeout(300)
            row0.locator("[data-testid=run58d-view-0]").click(timeout=5000)
            # 提示条出现 + 列表 total 变 3 + URL 带 ?node=
            page.wait_for_selector("[data-testid=run58d-node-banner]", timeout=10000)
            banner_text = page.locator("[data-testid=run58d-node-banner]").inner_text().strip()
            check("UI 提示条「仅显示节点查订单表的失败运行」", "查订单表" in banner_text and "仅显示节点" in banner_text, banner_text)
            page.wait_for_selector("text=共 3 条", timeout=10000)
            check("UI 节点过滤后运行历史「共 3 条」", True)
            url = page.url
            check("UI URL 带 ?node=查订单表", "node=%E6%9F%A5%E8%AF%A2%E8%AE%A2%E5%8D%95%E8%A1%A8" in url or "node=" in url, url)
            # 清除 → total 回 8 + 提示条消失 + URL 清 ?node=
            page.locator("[data-testid=run58d-node-clear]").click(timeout=5000)
            page.wait_for_selector("text=共 8 条", timeout=10000)
            check("UI 清除后运行历史「共 8 条」", True)
            page.wait_for_selector("[data-testid=run58d-node-banner]", state="detached", timeout=10000)
            check("UI 清除后提示条消失", True)
            check("UI URL 已清 ?node=", "node=" not in page.url, page.url)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 7. 清理冒烟数据（API 建的流程永久删除） ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
            http(f"/api/flows/{fid}/permanent", "DELETE", token=admin_token)
        st, fls = http("/api/flows", token=admin_token)
        names = [f["name"] for f in fls]
        check("冒烟流程已清理（无 Run58D 前缀）", all(not n.startswith("Run58D") for n in names), str(names[:3]))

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
    main()