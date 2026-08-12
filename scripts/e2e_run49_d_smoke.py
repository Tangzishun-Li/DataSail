#!/usr/bin/env python3
"""Run49-D 冒烟：测试用例运行历史——每次 run / run-all 落一条，回归结果可追溯。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5384/8134，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run49-D 验收）：
1) API 前置：自建专用流程 + 2 个用例（通过/失败）→ 单用例 run 两次 → 历史 2 条
   （pass/error/row_count/duration_ms/params 快照内容正确，倒序）→ limit=1 取最新 →
   run-all 各用例 +1 条 → 按流程聚合端点 total 累计、runs 带 case_name 倒序；
2) UI：进流程编辑器 → 测试用例弹窗 → 点用例行「历史」图标 → 历史弹窗列出最近运行
   （成败色点 + 行数/耗时 + 错误摘要）→ 点「一键回归」→ 汇总条（N 通过/M 失败）
   可点开 → 聚合历史弹窗显示本次各用例运行；
3) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm，并复核
   5384/8134 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run49_d_smoke.py
"""
from __future__ import annotations

import json
import os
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
API_PORT = int(os.environ.get("E2E49D_API_PORT", "5384"))
WEB_PORT = int(os.environ.get("E2E49D_WEB_PORT", "8134"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run49D 用例运行历史冒烟"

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


def _make_flow_dsl() -> dict:
    """常量 2 行 → 输出（test_run13 同款基准流程）。"""
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": 2}, {"a": 3, "b": 4}]}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run49d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d49d-preview.config.ts"
    admin_token = ""
    flow_id: int | None = None
    c1 = c2 = 0  # 通过用例 / 失败用例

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
        env["DATASAIL_JWT_SECRET"] = f"run49d-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + 自建流程与用例 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        st, fl = http("/api/flows", "POST", {"name": f"Run49D冒烟-{stamp}", "description": "", "dsl": _make_flow_dsl()}, admin_token)
        assert st == 201, f"建流程失败 {st}: {fl}"
        flow_id = fl["id"]
        st, body = http(f"/api/flows/{flow_id}/testcases", "POST", {"name": "通过用例", "params": {"region": "all"}, "expected": {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}], "count": 2}}, admin_token)
        assert st == 201, body
        c1 = body["id"]
        st, body = http(f"/api/flows/{flow_id}/testcases", "POST", {"name": "失败用例", "params": {}, "expected": {"records": [{"a": 1, "b": 2}, {"a": 3, "b": 4}, {"a": 5, "b": 6}], "count": 3}}, admin_token)
        assert st == 201, body
        c2 = body["id"]
        check("自建专用流程 + 通过/失败 2 用例", flow_id and c1 and c2, f"flow={flow_id} c1={c1} c2={c2}")

        # ---------- 2. API：单用例 run 两次 → 历史 2 条（内容正确 + 倒序） ----------
        st, r1 = http(f"/api/testcases/{c1}/run", "POST", token=admin_token)
        check("单跑通过用例：pass=True", st == 200 and r1.get("pass") is True, str(r1.get("pass")))
        st, hist = http(f"/api/testcases/{c1}/runs", token=admin_token)
        check("第一次 run 后历史 1 条", st == 200 and len(hist) == 1, f"count={len(hist)}")
        h = hist[0]
        check(
            "历史内容正确（pass/error/row_count/duration/params 快照）",
            h["pass"] is True and h["error"] == "" and h["row_count"] == 2 and h["duration_ms"] >= 0 and h["params"] == {"region": "all"},
            json.dumps({k: h[k] for k in ("pass", "error", "row_count", "duration_ms", "params")}, ensure_ascii=False),
        )
        st, r2 = http(f"/api/testcases/{c1}/run", "POST", token=admin_token)
        st, hist = http(f"/api/testcases/{c1}/runs", token=admin_token)
        check("运行两次 → 历史 2 条", st == 200 and len(hist) == 2, f"count={len(hist)}")
        check("倒序（最新在前）", hist[0]["id"] > hist[1]["id"], f"{hist[0]['id']} > {hist[1]['id']}")
        st, one = http(f"/api/testcases/{c1}/runs?limit=1", token=admin_token)
        check("limit=1 只回最新一条", st == 200 and len(one) == 1 and one[0]["id"] == hist[0]["id"], str(one[0]["id"]))

        # 失败用例：error 存差异摘要
        st, r3 = http(f"/api/testcases/{c2}/run", "POST", token=admin_token)
        st, hist2 = http(f"/api/testcases/{c2}/runs", token=admin_token)
        check(
            "失败用例历史：pass=False + error 差异摘要 + row_count=2",
            st == 200 and len(hist2) == 1 and hist2[0]["pass"] is False and "行数不一致" in hist2[0]["error"] and hist2[0]["row_count"] == 2,
            str(hist2[0]["error"])[:60],
        )

        # ---------- 3. API：run-all 各落一条 + 按流程聚合 ----------
        st, reg = http(f"/api/flows/{flow_id}/testcases/run-all", "POST", token=admin_token)
        check("run-all：1 通过 / 1 失败", st == 200 and reg.get("passed") == 1 and reg.get("failed") == 1, f"{reg.get('passed')}/{reg.get('failed')}")
        st, hist = http(f"/api/testcases/{c1}/runs", token=admin_token)
        st2, hist2 = http(f"/api/testcases/{c2}/runs", token=admin_token)
        check("run-all 后各用例 +1 条（c1=3 / c2=2）", st == 200 and st2 == 200 and len(hist) == 3 and len(hist2) == 2, f"c1={len(hist)} c2={len(hist2)}")
        st, agg = http(f"/api/flows/{flow_id}/testcases/runs", token=admin_token)
        check(
            "按流程聚合：total=5、runs 带 case_name 倒序",
            st == 200 and agg.get("total") == 5 and len(agg["runs"]) == 5 and {h["case_name"] for h in agg["runs"]} == {"通过用例", "失败用例"} and [h["id"] for h in agg["runs"]] == sorted([h["id"] for h in agg["runs"]], reverse=True),
            f"total={agg.get('total')} runs={len(agg.get('runs', []))}",
        )
        st, nf = http("/api/testcases/99999/runs", token=admin_token)
        check("不存在用例历史 404", st == 404, str(st))

        # ---------- 4. UI：历史图标 → 历史弹窗；回归汇总条 → 聚合历史弹窗 ----------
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

            page.goto(BASE + f"/#/flows/{flow_id}")
            page.wait_for_selector("[data-testid=ribbon-testcases]", timeout=15000)
            page.locator("[data-testid=ribbon-testcases]").click()
            page.wait_for_selector(f"[data-testid=testcases-history-{c1}]", timeout=10000)
            check("测试用例弹窗打开（用例行含历史图标按钮）", page.locator(f"[data-testid=testcases-history-{c1}]").count() == 1 and page.locator(f"[data-testid=testcases-history-{c2}]").count() == 1)

            # 单用例历史弹窗：3 条运行记录（c1 全通过）
            page.locator(f"[data-testid=testcases-history-{c1}]").click()
            page.wait_for_selector("[data-testid=tc-history-list]", timeout=10000)
            rows = page.locator("[data-testid^=tc-run-]")
            check("历史弹窗列出最近 3 次运行", rows.count() == 3, f"count={rows.count()}")
            check("通过行 data-state=ok（绿色徽标）", rows.first.get_attribute("data-state") == "ok", rows.first.get_attribute("data-state"))
            ok_text = rows.first.inner_text()
            check("历史行含 行数/耗时/时间（2 行 · N ms）", "2 行" in ok_text and "ms" in ok_text, ok_text[:60].replace("\n", " "))
            # 关闭单用例历史弹窗（点其标题栏关闭按钮：DOM 最后一个 dialog）
            page.locator("[role=dialog]").last.locator("button[title=关闭]").click()
            page.wait_for_timeout(300)

            # 失败用例历史：错误摘要可见
            page.locator(f"[data-testid=testcases-history-{c2}]").click()
            page.wait_for_selector("[data-testid=tc-history-list]", timeout=10000)
            fail_row = page.locator(f"[data-testid=tc-run-{hist2[0]['id']}]")
            check("失败行 data-state=fail 且显示错误摘要", fail_row.get_attribute("data-state") == "fail" and "行数不一致" in fail_row.inner_text(), fail_row.inner_text()[:50].replace("\n", " "))
            page.locator("[role=dialog]").last.locator("button[title=关闭]").click()
            page.wait_for_timeout(300)

            # 一键回归 → 汇总条（2 通过 / 0 失败 → 不，本流程 1 通过 1 失败）→ 点开聚合历史
            page.locator("[data-testid=testcases-run-all-btn], button:has-text('一键回归')").first.click()
            page.wait_for_selector("[data-testid=testcases-runall-summary]", timeout=20000)
            summary_text = page.locator("[data-testid=testcases-runall-summary]").inner_text()
            check("回归汇总条：1 通过 / 1 失败 共 2 个", "1 通过" in summary_text and "1 失败" in summary_text and "共 2 个" in summary_text, summary_text.replace("\n", " "))
            page.locator("[data-testid=testcases-runall-summary]").click()
            page.wait_for_selector("[data-testid=tc-flow-history-list]", timeout=10000)
            flow_rows = page.locator("[data-testid^=tc-run-]")
            check("聚合历史弹窗：最近 7 条（含本次回归 2 条）", flow_rows.count() == 7, f"count={flow_rows.count()}")
            first_flow = flow_rows.first.inner_text()
            check("聚合历史行带用例名（通过用例/失败用例）", ("通过用例" in first_flow or "失败用例" in first_flow), first_flow[:40].replace("\n", " "))
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 5. 清理冒烟数据（流程永久删除，历史随用例级联清理） ----------
        if flow_id:
            http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
            http(f"/api/flows/{flow_id}/permanent", "DELETE", token=admin_token)
        st, flows = http("/api/flows", token=admin_token)
        names = [f["name"] for f in flows]
        check("冒烟流程已清理（列表中无 Run49D 前缀）", all(not n.startswith("Run49D冒烟") for n in names), str(names[:3]))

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
