#!/usr/bin/env python3
"""Run51-C 冒烟：运行历史按 API Key 筛选——开放端口调用按 Key 追溯（成功/失败/限流三态）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5383/8133，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run51-C 验收）：
1) API 前置：alice 建流程A(发布)+失败流程(发布)+KeyA(限流2/双流程)+KeyB；
   open 调用造数——KeyA 三态（error 坏SQL / ok / rate_limited 429），KeyB 一次 ok；
2) API 过滤：alice ?api_key_id=KeyA → total 3 且状态集 {ok,error,rate_limited}；
   ?api_key_id=KeyB → 1；不传 → 4（行为不变）；bob 查 KeyA → 404（越权防枚举）；
   不存在 Key → 404；管理员全量 → 3；
3) UI：MonitorPage 新增「API Key」下拉（本人 Key 列表，含「全部 Key」默认）——
   alice 选 KeyA 仅显示该 Key 3 行（成功/失败/限流各行可见）、选 KeyB 1 行、
   全部 Key 4 行；bob 无 Key → 控件隐藏；全程 0 JS error；
4) 软删 Key 兼容：删除 KeyB 后旧运行仍保留（全量 4 条，api_key_id 原样），
   按已删 Key 过滤 → 404；
5) 结束清理（冒烟流程 + 进程 + 临时库含 wal/shm 与 preview 配置，复核端口无残留）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run51_c_smoke.py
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
API_PORT = int(os.environ.get("E2E51C_API_PORT", "5383"))
WEB_PORT = int(os.environ.get("E2E51C_WEB_PORT", "8133"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run51C 运行历史按 Key 筛选冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", key: str = "", timeout: int = 30):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if key:
        req.add_header("X-API-Key", key)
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
    db_path = Path(f"/tmp/datasail_run51c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d51c-preview.config.ts"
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
            "      '/api': { target: 'http://127.0.0.1:" + str(API_PORT) + "', changeOrigin: true },\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run51c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 登录 + 建 alice/bob 用户 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "管理员登录失败"

        def make_user(username: str) -> str:
            st, r = http("/api/users", "POST",
                         {"username": username, "password": "pass123456", "is_admin": False}, admin_token)
            assert st == 201, f"建用户失败 {st}: {r}"
            _, lg = http("/api/auth/login", "POST", {"username": username, "password": "pass123456"})
            return lg.get("access_token", "")

        a_tok = make_user("alice")
        b_tok = make_user("bob")
        check("建 A(alice)/B(bob) 用户并登录", bool(a_tok and b_tok))

        # ---------- 2. alice 建流程 + Key ----------
        flow_dsl = {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量",
                 "config": {"fields": ["a"], "rows": [{"a": 1}]}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        fail_dsl = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "坏SQL",
                 "config": {"datasource_id": None, "sql": "SELECT 1 AS a", "timeout": 30, "max_rows": 50000}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }

        def make_flow(name: str, dsl: dict) -> tuple[int, str]:
            st, fl = http("/api/flows", "POST", {"name": name, "dsl": dsl}, a_tok)
            assert st == 201, f"建流程失败 {st}: {fl}"
            st, pub = http(f"/api/flows/{fl['id']}/publish", "POST", token=a_tok)
            assert st == 200, f"发布失败 {st}: {pub}"
            return fl["id"], pub["version"]

        flow_id, version = make_flow(f"Run51C流程-{stamp}", flow_dsl)
        fail_id, _ = make_flow(f"Run51C失败流程-{stamp}", fail_dsl)
        st, key_a = http("/api/apikeys", "POST",
                         {"name": f"Run51C-KeyA-{stamp}", "flow_ids": [flow_id, fail_id],
                          "rate_limit_per_minute": 2}, a_tok)
        assert st == 201, f"建 KeyA 失败 {st}: {key_a}"
        st, key_b = http("/api/apikeys", "POST",
                         {"name": f"Run51C-KeyB-{stamp}", "flow_id": flow_id}, a_tok)
        assert st == 201, f"建 KeyB 失败 {st}: {key_b}"
        key_a_id, key_b_id = key_a["id"], key_b["id"]
        raw_a, raw_b = key_a["key"], key_b["key"]
        check("alice 建资产：流程A+失败流程+KeyA(限流2)+KeyB",
              bool(flow_id and fail_id and key_a_id and key_b_id),
              f"flow={flow_id} fail={fail_id} keyA={key_a_id} keyB={key_b_id} v={version}")

        # ---------- 3. open 调用造数：KeyA 三态（error/ok/rate_limited）+ KeyB ok ----------
        st, r = http(f"/api/open/{fail_id}/{version}", "POST", {}, key=raw_a)
        check("KeyA 调失败流程 → 400 落 error 运行", st == 400, f"st={st}")
        st, r = http(f"/api/open/{flow_id}/{version}", "POST", {}, key=raw_a)
        check("KeyA 调流程A → 200 落 ok 运行", st == 200, f"st={st}")
        st, r = http(f"/api/open/{flow_id}/{version}", "POST", {}, key=raw_a)
        check("KeyA 第 3 次（限流 2/分钟）→ 429 落 rate_limited 运行", st == 429, f"st={st}")
        st, r = http(f"/api/open/{flow_id}/{version}", "POST", {}, key=raw_b)
        check("KeyB 调流程A → 200 落 ok 运行", st == 200, f"st={st}")

        # ---------- 4. API 过滤断言 ----------
        st, body = http("/api/runs?api_key_id=%d" % key_a_id, token=a_tok)
        statuses = {i["status"] for i in body.get("items", [])}
        check("alice ?api_key_id=KeyA → total 3（含成功/失败/限流三态）",
              st == 200 and body.get("total") == 3 and statuses == {"ok", "error", "rate_limited"}
              and all(i["api_key_id"] == key_a_id for i in body["items"]),
              f"st={st} total={body.get('total')} statuses={sorted(statuses)}")
        st, body = http("/api/runs?api_key_id=%d" % key_b_id, token=a_tok)
        check("alice ?api_key_id=KeyB → total 1（仅该 Key 调用）",
              st == 200 and body.get("total") == 1 and body["items"][0]["api_key_id"] == key_b_id,
              f"st={st} total={body.get('total')}")
        st, body = http("/api/runs", token=a_tok)
        check("alice 不传 api_key_id → total 4（行为不变，Key 运行 + 全量可见）",
              st == 200 and body.get("total") == 4, f"st={st} total={body.get('total')}")
        st, _ = http("/api/runs?api_key_id=%d" % key_a_id, token=b_tok)
        check("bob 查 alice 的 Key → 404（越权防枚举）", st == 404, f"st={st}")
        st, _ = http("/api/runs?api_key_id=999999", token=a_tok)
        check("不存在的 Key → 404", st == 404, f"st={st}")
        st, body = http("/api/runs?api_key_id=%d" % key_a_id, token=admin_token)
        check("管理员 ?api_key_id=KeyA → total 3（全量可见）",
              st == 200 and body.get("total") == 3, f"st={st} total={body.get('total')}")

        # ---------- 5. UI：MonitorPage 按 Key 筛选 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            def ui_login(username: str):
                page.goto(BASE + "/#/login")
                page.wait_for_selector("input[type=password]", timeout=10000)
                page.locator("input:not([type=password])").fill(username)
                page.locator("input[type=password]").fill("pass123456")
                page.locator("input[type=password]").press("Enter")
                page.wait_for_timeout(1200)

            def open_filter_dropdown(value_text: str):
                page.locator("[data-testid=run51c-key-filter] [data-testid=ds-select]").click()
                page.wait_for_timeout(250)
                page.locator("[data-testid=run51c-key-filter] button", has_text=value_text).last.click()
                page.wait_for_timeout(400)

            # alice：Key 下拉可见，含「全部 Key」+ 两个 Key 名称
            ui_login("alice")
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("[data-testid=run51c-key-filter]", timeout=15000)
            page.wait_for_selector("table.tbl tbody tr", timeout=15000)
            key_box = page.locator("[data-testid=run51c-key-filter]")
            key_box.locator("[data-testid=ds-select]").click()
            page.wait_for_timeout(250)
            opts = key_box.locator("button").all_inner_texts()
            key_a_name = key_a["name"]
            key_b_name = key_b["name"]
            check("UI：Key 下拉选项 = 全部 Key + KeyA + KeyB",
                  "全部 Key" in opts and key_a_name in opts and key_b_name in opts, str(opts)[:140])
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)

            # 选 KeyA → 3 行（成功/失败/限流状态均可见）
            open_filter_dropdown(key_a_name)
            rows = page.locator("table.tbl tbody tr")
            body_text = page.locator("table.tbl tbody").inner_text()
            check("UI：选 KeyA → 表格 3 行且三态（成功/失败/限流）均在列",
                  rows.count() == 3 and "成功" in body_text and "失败" in body_text and "限流" in body_text,
                  f"rows={rows.count()} text={body_text[:120]!r}")

            # 选 KeyB → 1 行
            open_filter_dropdown(key_b_name)
            check("UI：选 KeyB → 表格 1 行", page.locator("table.tbl tbody tr").count() == 1,
                  f"rows={page.locator('table.tbl tbody tr').count()}")

            # 全部 Key → 4 行
            open_filter_dropdown("全部 Key")
            check("UI：全部 Key → 表格 4 行", page.locator("table.tbl tbody tr").count() == 4,
                  f"rows={page.locator('table.tbl tbody tr').count()}")

            # bob：无 Key → 控件隐藏（bob 无运行记录，表格区渲染空态——等筛选区出现即可）
            ui_login("bob")
            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("[data-testid=run28e-keyword]", timeout=15000)
            page.wait_for_timeout(800)
            check("UI：bob 无 Key → API Key 筛选控件隐藏",
                  page.locator("[data-testid=run51c-key-filter]").count() == 0)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 6. 软删 Key 兼容：删除 KeyB 后旧运行仍可查（全量），按 id 过滤 404 ----------
        st, _ = http(f"/api/apikeys/{key_b_id}", "DELETE", token=a_tok)
        check("删除 KeyB → 204", st == 204, f"st={st}")
        st, body = http("/api/runs", token=a_tok)
        b_runs = [i for i in body.get("items", []) if i["api_key_id"] == key_b_id]
        check("删 KeyB 后：全量仍 4 条且 KeyB 旧运行保留（api_key_id 原样，无级联）",
              st == 200 and body.get("total") == 4 and len(b_runs) == 1 and b_runs[0]["status"] == "ok",
              f"st={st} total={body.get('total')} b_runs={len(b_runs)}")
        st, _ = http("/api/runs?api_key_id=%d" % key_b_id, token=a_tok)
        check("按已删 KeyB 过滤 → 404（与 /api/apikeys/{id}/runs 同语义）", st == 404, f"st={st}")
        st, body = http("/api/runs?api_key_id=%d" % key_a_id, token=a_tok)
        check("未删 KeyA 过滤不受影响 → total 3", st == 200 and body.get("total") == 3, f"st={st} total={body.get('total')}")

        # ---------- 7. 清理冒烟数据 ----------
        st, _ = http(f"/api/flows/{flow_id}", "DELETE", token=a_tok)
        st2, _ = http(f"/api/flows/{fail_id}", "DELETE", token=a_tok)
        check("冒烟数据已清理（alice 删除两个流程）", st == 204 and st2 == 204, f"st={st}/{st2}")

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
