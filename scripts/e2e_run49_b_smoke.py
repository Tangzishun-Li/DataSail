#!/usr/bin/env python3
"""Run49-B 冒烟：API Key 删除前引用检查——绑定流程影响面提示（单删 + 批量删）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5382/8132，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run49-B 验收，后端部分 pytest 已覆盖，此处补 API 与前端可观测断言）：
1) API 前置：建 2 个流程 → 3 个 Key（flow_id 单流程 / flow_ids 白名单 / 无绑定）→
   GET /api/keys/{id}/refs 分别命中 total 1 / total 2 / total 0；
   batch-delete include_flows=true 响应附加 flows 汇总（key_id → 绑定流程）；
2) UI 单删：有绑定 Key 删除弹窗出现红色警示「删除后以下流程的开放端口调用将失效」
   + 流程名列表；无绑定 Key 删除弹窗保持现状文案（无警示）；
3) UI 批量删：勾选 3 个 Key → 批量删除弹窗汇总警示（按 Key 分组列出绑定流程）→
   确认后 toast「已删除 3 个 Key，3 个流程的开放端口调用已失效」→ 列表清空；
4) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm，
   并复核 5382/8132 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run49_b_smoke.py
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
API_PORT = int(os.environ.get("E2E49B_API_PORT", "5382"))
WEB_PORT = int(os.environ.get("E2E49B_WEB_PORT", "8132"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run49B API Key 删除引用检查冒烟"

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
    db_path = Path(f"/tmp/datasail_run49b_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d49b-preview.config.ts"
    admin_token = ""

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
        env["DATASAIL_JWT_SECRET"] = f"run49b-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 + API 前置 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(st2))
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        blank_dsl = {"nodes": [], "edges": []}

        def make_flow(name: str) -> int:
            st, fl = http("/api/flows", "POST", {"name": name, "dsl": blank_dsl}, admin_token)
            assert st == 201, f"建流程失败 {st}: {fl}"
            return fl["id"]

        def make_key(name: str, **scope) -> int:
            st, k = http("/api/apikeys", "POST", {"name": name, **scope}, admin_token)
            assert st == 201, f"建 Key 失败 {st}: {k}"
            return k["id"]

        f1 = make_flow(f"Run49B流程A-{stamp}")
        f2 = make_flow(f"Run49B流程B-{stamp}")
        k1 = make_key(f"Run49B单流程-{stamp}", flow_id=f1)
        k2 = make_key(f"Run49B白名单-{stamp}", flow_ids=[f1, f2])
        k3 = make_key(f"Run49B无绑定-{stamp}")
        check("API 前置：2 流程 + 3 Key 创建成功", bool(f1 and f2 and k1 and k2 and k3), f"f1={f1} f2={f2} k1={k1} k2={k2} k3={k3}")

        st, r1 = http(f"/api/keys/{k1}/refs", token=admin_token)
        check("refs：flow_id 单流程命中 total=1", st == 200 and r1.get("total") == 1 and r1["flows"][0]["id"] == f1, str(r1))
        st, r2 = http(f"/api/keys/{k2}/refs", token=admin_token)
        check("refs：flow_ids 白名单命中 total=2", st == 200 and r2.get("total") == 2, str(r2))
        st, r3 = http(f"/api/keys/{k3}/refs", token=admin_token)
        check("refs：无绑定 total=0", st == 200 and r3.get("total") == 0, str(r3))

        # batch-delete include_flows=true：响应附加 flows 汇总（临时 Key 用完即删）
        k4 = make_key(f"Run49B临时批删-{stamp}", flow_id=f1)
        st, rb = http("/api/keys/batch-delete?include_flows=true", "POST", {"ids": [k4]}, admin_token)
        flows_map = {int(k): v for k, v in (rb.get("flows") or {}).items()}
        check(
            "batch-delete include_flows=true：deleted=1 + flows 汇总含绑定流程",
            st == 200 and rb.get("deleted") == 1 and flows_map.get(k4) == [{"id": f1, "name": f"Run49B流程A-{stamp}"}],
            str(rb),
        )
        # 无 include_flows 时结构不变（仍是 {updated, deleted, skipped}）
        k5 = make_key(f"Run49B临时结构-{stamp}")
        st, rb2 = http("/api/keys/batch-delete", "POST", {"ids": [k5]}, admin_token)
        check("batch-delete 默认响应结构不变", st == 200 and set(rb2.keys()) == {"updated", "deleted", "skipped"}, str(rb2))

        # ---------- 2. UI：单删警示 / 无绑定现状 / 批量删汇总 ----------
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

            page.goto(BASE + "/#/apikeys")
            page.wait_for_selector(f"[data-testid=apikey-check-{k1}]", timeout=15000)
            dlg = lambda: page.locator("[role=dialog]").last  # noqa: E731

            # 单删：有绑定 Key → 红色警示 + 流程名
            page.locator("tr").filter(has_text=f"Run49B单流程-{stamp}").locator("button", has_text="删除").click()
            page.wait_for_selector("[data-testid=key-delete-refs-warning]", timeout=10000)
            warn = dlg().inner_text()
            check(
                "单删弹窗：红色警示文案 + 绑定流程名",
                "删除后以下流程的开放端口调用将失效" in warn and f"Run49B流程A-{stamp}" in warn,
                warn.replace("\n", " ")[:120],
            )
            dlg().locator("button", has_text="取消").click()
            page.wait_for_timeout(400)

            # 单删：无绑定 Key → 现状文案（无警示块）
            page.locator("tr").filter(has_text=f"Run49B无绑定-{stamp}").locator("button", has_text="删除").click()
            page.wait_for_timeout(800)
            plain = dlg().inner_text()
            check(
                "单删弹窗：无绑定保持现状文案（无警示）",
                "删除后以下流程" not in plain and "将立即无法访问开放端口" in plain and "删除 API Key" in plain,
                plain.replace("\n", " ")[:120],
            )
            dlg().locator("button", has_text="取消").click()
            page.wait_for_timeout(400)

            # 批量删：勾选 3 个 Key → 弹窗按 Key 分组汇总警示
            for kid in (k1, k2, k3):
                page.locator(f"[data-testid=apikey-check-{kid}]").click()
            page.wait_for_selector("[data-testid=btn-batch-delete-open]", timeout=5000)
            page.locator("[data-testid=btn-batch-delete-open]").click()
            page.wait_for_selector("[data-testid=key-batch-refs-warning]", timeout=10000)
            bwarn = dlg().inner_text()
            check(
                "批量删弹窗：警示文案 + 两个绑定 Key 的流程名",
                "删除后以下流程的开放端口调用将失效" in bwarn
                and f"Run49B单流程-{stamp}" in bwarn
                and f"Run49B白名单-{stamp}" in bwarn
                and f"Run49B流程A-{stamp}" in bwarn
                and f"Run49B流程B-{stamp}" in bwarn,
                bwarn.replace("\n", " ")[:160],
            )
            dlg().locator("button", has_text="批量删除").click()
            page.wait_for_selector("[role=status]", timeout=5000)
            toast_text = " ".join(t.inner_text() for t in page.locator("[role=status]").all())
            check("批量删除 toast：已删除 3 个 Key + 3 个流程失效提示", "已删除 3 个 Key" in toast_text and "3 个流程的开放端口调用已失效" in toast_text, toast_text[:120])
            page.wait_for_timeout(1500)
            check("批量删除后列表清空（K1/K2/K3 行消失）", page.locator(f"[data-testid=apikey-check-{k1}]").count() == 0 and page.locator(f"[data-testid=apikey-check-{k3}]").count() == 0)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 3. 清理冒烟数据（剩余流程） ----------
        for fid in (f1, f2):
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
        st, keys = http("/api/apikeys", token=admin_token)
        check("冒烟数据已清理（Key 0 个 / 流程已删）", st == 200 and keys == [], str(keys)[:80])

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
