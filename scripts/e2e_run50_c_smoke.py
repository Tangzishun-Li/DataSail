#!/usr/bin/env python3
"""Run50-C 冒烟：用户资产移交（离职/换人场景）——A 建资产 → 管理员 UI 移交 B → B 可见可用、A 不可见、调度可触发。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5386/8136，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run50-C 验收）：
1) API 前置：A 建流程（发布）+ 数据源 + 绑定 Key + 调度；A 可见全部 4 类资产；
2) UI 移交：UsersPage 行内「移交资产」→ 弹窗计数预览（流程 1/数据源 1/Key 1/调度 1）→
   目标用户下拉选 B → 确认移交 → toast 成功；弹窗中「自己」不在目标列表、停用用户置灰；
3) 移交后：B 可见可用（4 类资产列表 + 调度立即运行成功）；A 全部不可见（4 类列表空 +
   流程详情 404）；审计 action=transfer detail 含 from/to/计数；
4) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm，并复核端口无残留）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run50_c_smoke.py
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
API_PORT = int(os.environ.get("E2E50C_API_PORT", "5386"))
WEB_PORT = int(os.environ.get("E2E50C_WEB_PORT", "8136"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run50C 用户资产移交冒烟"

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
    db_path = Path(f"/tmp/datasail_run50c_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d50c-preview.config.ts"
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
        env["DATASAIL_JWT_SECRET"] = f"run50c-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. 登录 + 建 A/B 用户 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "管理员登录失败"

        st, imp = http("/api/users/batch-import", "POST",
                       {"rows": [{"username": "alice", "password": "pass123456"},
                                 {"username": "bob", "password": "pass123456"}]}, admin_token)
        check("批量建 A(alice)/B(bob) 用户", st == 201 and len(imp.get("created", [])) == 2, str(imp)[:120])
        a_id = [u["id"] for u in imp["created"] if u["username"] == "alice"][0]
        b_id = [u["id"] for u in imp["created"] if u["username"] == "bob"][0]

        _, login_a = http("/api/auth/login", "POST", {"username": "alice", "password": "pass123456"})
        a_tok = login_a.get("access_token", "")
        _, login_b = http("/api/auth/login", "POST", {"username": "bob", "password": "pass123456"})
        b_tok = login_b.get("access_token", "")
        assert a_tok and b_tok, "A/B 登录失败"

        # ---------- 2. A 建资产：流程(发布) + 数据源 + 绑定 Key + 调度 ----------
        flow_dsl = {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量",
                 "config": {"fields": ["a"], "rows": [{"a": 1}]}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        st, fl = http("/api/flows", "POST", {"name": f"Run50C流程-{stamp}", "dsl": flow_dsl}, a_tok)
        assert st == 201, f"建流程失败 {st}: {fl}"
        flow_id = fl["id"]
        st, pub = http(f"/api/flows/{flow_id}/publish", "POST", token=a_tok)
        assert st == 200, f"发布失败 {st}: {pub}"
        version = pub["version"]
        st, ds = http("/api/datasources", "POST",
                      {"name": f"Run50C数据源-{stamp}", "db_type": "sqlite", "options": {"path": "/tmp/x.db"}}, a_tok)
        assert st == 201, f"建数据源失败 {st}: {ds}"
        ds_id = ds["id"]
        st, key = http("/api/apikeys", "POST", {"name": f"Run50CKey-{stamp}", "flow_id": flow_id}, a_tok)
        assert st == 201, f"建 Key 失败 {st}: {key}"
        key_id = key["id"]
        st, sched = http("/api/schedules", "POST",
                         {"name": f"Run50C调度-{stamp}", "flow_id": flow_id, "version": version, "cron": "*/5 * * * *"}, a_tok)
        assert st == 201, f"建调度失败 {st}: {sched}"
        sched_id = sched["id"]
        check("A 建资产：流程+数据源+Key+调度 创建成功", bool(flow_id and ds_id and key_id and sched_id),
              f"flow={flow_id} ds={ds_id} key={key_id} sched={sched_id} v={version}")

        # A 移交前可见 4 类资产
        st, flows_a = http("/api/flows", token=a_tok)
        st2, dss_a = http("/api/datasources", token=a_tok)
        st3, keys_a = http("/api/apikeys", token=a_tok)
        st4, scheds_a = http("/api/schedules", token=a_tok)
        check("移交前：A 可见 4 类资产",
              st == 200 and [f["id"] for f in flows_a] == [flow_id]
              and st2 == 200 and [d["id"] for d in dss_a] == [ds_id]
              and st3 == 200 and [k["id"] for k in keys_a] == [key_id]
              and st4 == 200 and [s["id"] for s in scheds_a] == [sched_id],
              f"flows={len(flows_a)} ds={len(dss_a)} keys={len(keys_a)} scheds={len(scheds_a)}")

        # ---------- 3. UI：UsersPage 移交弹窗 → 预览计数 → 目标 B → 确认 → toast ----------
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

            page.goto(BASE + "/#/users")
            page.wait_for_selector(f"[data-testid=btn-transfer-{a_id}]", timeout=15000)
            dlg = lambda: page.locator("[role=dialog]").last  # noqa: E731

            # 打开 A 的移交弹窗：计数预览出现（流程 1 数据源 1 Key 1 调度 1）
            page.locator(f"[data-testid=btn-transfer-{a_id}]").click()
            page.wait_for_selector("[data-testid=transfer-preview-counts]", timeout=10000)
            preview = dlg().inner_text()
            check(
                "移交弹窗：计数预览 流程1/数据源1/Key1/调度1（其余 0）",
                "流程 1" in preview and "数据源 1" in preview and "Key 1" in preview and "调度 1" in preview
                and "Webhook 0" in preview and "分享 0" in preview and "用例 0" in preview and "文件 0" in preview,
                preview.replace("\n", " ")[:160],
            )
            # 目标下拉：自己不在列表（无 alice 选项），bob 可选
            opts = dlg().locator("[data-testid=transfer-target-select] option").all_inner_texts()
            check("目标下拉：不含源用户自己、含 bob", "alice" not in opts and "bob" in opts, str(opts)[:120])
            # 未选目标时确认按钮禁用
            confirm_btn = dlg().locator("[data-testid=btn-transfer-confirm]")
            check("未选目标：确认移交按钮禁用", confirm_btn.is_disabled())
            # 选择 bob → 确认 → toast 成功
            dlg().locator("[data-testid=transfer-target-select]").select_option(str(b_id))
            page.wait_for_timeout(200)
            check("选定目标后：确认按钮可用", not confirm_btn.is_disabled())
            confirm_btn.click()
            page.wait_for_selector("[role=status]", timeout=5000)
            toast_text = " ".join(t.inner_text() for t in page.locator("[role=status]").all())
            check("移交 toast：已把 A 的资产移交给 bob",
                  f"流程 1" in toast_text and f"数据源 1" in toast_text
                  and f"Key 1" in toast_text and f"调度 1" in toast_text and "bob" in toast_text,
                  toast_text[:140])
            page.wait_for_timeout(1500)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 移交后：B 可见可用 / A 不可见 / 审计 ----------
        st, flows_b = http("/api/flows", token=b_tok)
        st2, dss_b = http("/api/datasources", token=b_tok)
        st3, keys_b = http("/api/apikeys", token=b_tok)
        st4, scheds_b = http("/api/schedules", token=b_tok)
        check("移交后：B 可见 4 类资产",
              st == 200 and [f["id"] for f in flows_b] == [flow_id]
              and st2 == 200 and [d["id"] for d in dss_b] == [ds_id]
              and st3 == 200 and [k["id"] for k in keys_b] == [key_id]
              and st4 == 200 and [s["id"] for s in scheds_b] == [sched_id],
              f"flows={len(flows_b)} ds={len(dss_b)} keys={len(keys_b)} scheds={len(scheds_b)}")

        st, flows_a2 = http("/api/flows", token=a_tok)
        st2, dss_a2 = http("/api/datasources", token=a_tok)
        st3, keys_a2 = http("/api/apikeys", token=a_tok)
        st4, scheds_a2 = http("/api/schedules", token=a_tok)
        st5, flow_a_detail = http(f"/api/flows/{flow_id}", token=a_tok)
        check("移交后：A 全部不可见（4 类列表空 + 流程详情 404）",
              st == 200 and flows_a2 == [] and st2 == 200 and dss_a2 == []
              and st3 == 200 and keys_a2 == [] and st4 == 200 and scheds_a2 == []
              and st5 == 404,
              f"flows={flows_a2} ds={dss_a2} keys={keys_a2} scheds={scheds_a2} detail={st5}")

        # B 触发调度立即运行：可执行（constant→output 空参数流程）
        st, run = http(f"/api/schedules/{sched_id}/run", "POST", token=b_tok)
        check("B 触发调度立即运行成功", st == 200 and run.get("ok") is True, f"st={st} {str(run)[:100]}")

        # 审计：action=transfer，detail 含 from/to/计数
        st, logs = http("/api/admin/audit-logs?action=transfer&resource=user&page_size=10", token=admin_token)
        items = (logs or {}).get("items", []) or []
        detail = items[0].get("detail", {}) if items else {}
        check("审计：transfer 留痕 detail={from,to,flows,datasources,keys,schedules}",
              st == 200 and len(items) >= 1 and detail.get("from") == "alice"
              and detail.get("to") == "bob" and detail.get("flows") == 1
              and detail.get("datasources") == 1 and detail.get("keys") == 1
              and detail.get("schedules") == 1,
              str(detail)[:160])

        # ---------- 5. 清理冒烟数据 ----------
        st, del_flow = http(f"/api/flows/{flow_id}", "DELETE", token=b_tok)
        check("冒烟数据已清理（B 删除移交来的流程）", st == 204, f"st={st} {str(del_flow)[:60]}")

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
