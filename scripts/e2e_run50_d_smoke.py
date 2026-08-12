#!/usr/bin/env python3
"""Run50-D 冒烟：测试用例复制——「{原名} 副本」快速派生相似断言。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5384/8134，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run50-D 验收）：
1) API：自建专用流程（常量 3 行 → filter 按参数 min_a 过滤 → 输出）+ 原用例
   （params={"min_a": 1}，期望 3 行）→ duplicate → 断言副本字段齐整：名带
   「 副本」后缀、params/expected 深拷贝、last_pass 重置、created_at 刷新、
   id 为新行 → 跑原用例通过 → PATCH 副本（params min_a=3、期望 1 行）→
   原用例不受影响（深拷贝独立性）→ 跑副本通过 1 行、原用例再跑仍通过 3 行 →
   连续复制允许重名 → 审计 detail 含 {case_name, new_id}；
2) UI：进流程编辑器 → 测试用例弹窗 → 用例行「复制」图标按钮 → 点击后新副本行
   立即出现（「{原名} 副本」）→ 行内「运行」副本 → 上次结果徽标变绿；
3) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm，并复核
   5384/8134 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run50_d_smoke.py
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
API_PORT = int(os.environ.get("E2E50D_API_PORT", "5384"))
WEB_PORT = int(os.environ.get("E2E50D_WEB_PORT", "8134"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run50D 用例复制冒烟"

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
    """开始（声明参数 min_a）→ 常量 3 行 → filter（expr 引用 min_a）→ 输出：
    输出行数随参数变化，用于验证「修改副本参数/期望不影响原用例」。
    （参数上下文由开始节点解析，filter 表达式才能引用 min_a。）"""
    return {
        "nodes": [
            {"id": "n0", "type": "start", "label": "开始", "config": {"params": [{"name": "min_a", "type": "integer", "required": False, "default": 1}]}},
            {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a", "b"], "rows": [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}, {"a": 3, "b": "z"}]}},
            {"id": "n2", "type": "transform", "label": "过滤", "config": {"operation": "filter", "rules": [{"expr": "a >= min_a"}]}},
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [
            {"id": "e0", "source": "n0", "target": "n1"},
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3"},
        ],
    }


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run50d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d50d-preview.config.ts"
    admin_token = ""
    flow_id: int | None = None
    orig_id = copy_id = 0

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
        env["DATASAIL_JWT_SECRET"] = f"run50d-{stamp}-secret-0123456789abcdef"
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

        st, fl = http("/api/flows", "POST", {"name": f"Run50D冒烟-{stamp}", "description": "", "dsl": _make_flow_dsl()}, admin_token)
        assert st == 201, f"建流程失败 {st}: {fl}"
        flow_id = fl["id"]
        st, orig = http(
            f"/api/flows/{flow_id}/testcases", "POST",
            {"name": "全量断言", "params": {"min_a": 1},
             "expected": {"records": [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}, {"a": 3, "b": "z"}], "count": 3}},
            admin_token,
        )
        assert st == 201, orig
        orig_id = orig["id"]
        check("自建专用流程 + 原用例（min_a=1 期望 3 行）", flow_id and orig_id, f"flow={flow_id} case={orig_id}")

        # ---------- 2. API：复制 → 字段齐整（名后缀 / 深拷贝 / 状态重置） ----------
        st, copy = http(f"/api/flows/{flow_id}/testcases/{orig_id}/duplicate", "POST", token=admin_token)
        check("duplicate 返回 201 新用例行", st == 201, str(st))
        copy_id = copy.get("id", 0)
        check(
            "副本名带「 副本」后缀",
            copy.get("name") == "全量断言 副本",
            copy.get("name", ""),
        )
        check(
            "params/expected 深拷贝完整携带",
            copy.get("params") == {"min_a": 1}
            and copy.get("expected") == {"records": [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}, {"a": 3, "b": "z"}], "count": 3},
            json.dumps({"params": copy.get("params"), "expected": copy.get("expected")}, ensure_ascii=False)[:100],
        )
        check(
            "副本为新行：id 不同 / last_pass 重置 / created_at 刷新",
            copy_id != orig_id
            and copy.get("last_pass") is None
            and copy.get("last_run_at") is None
            and copy.get("created_at") and copy.get("created_at") != orig.get("created_at"),
            f"id {orig_id}→{copy_id}",
        )

        # 副本跑通（继承原参数 min_a=1 → 3 行全过）
        st, r = http(f"/api/testcases/{copy_id}/run", "POST", token=admin_token)
        check("复制后原样运行副本通过（3 行）", st == 200 and r.get("pass") is True and r.get("row_count") == 3, f"row_count={r.get('row_count')}")

        # 命名冲突：原用例再复制一次 → 两条「全量断言 副本」共存（允许重名）
        st2, copy2 = http(f"/api/flows/{flow_id}/testcases/{orig_id}/duplicate", "POST", token=admin_token)
        st, rows = http(f"/api/flows/{flow_id}/testcases", token=admin_token)
        same_name = [x for x in rows if x["name"] == "全量断言 副本"]
        check("连续复制允许重名（两条「全量断言 副本」共存）", st2 == 201 and len(same_name) == 2, f"count={len(same_name)}")

        # ---------- 3. API：修改副本不影响原用例（深拷贝独立性） ----------
        st, r = http(
            f"/api/testcases/{copy_id}", "PATCH",
            {"name": "只留大值", "params": {"min_a": 3},
             "expected": {"records": [{"a": 3, "b": "z"}], "count": 1}},
            admin_token,
        )
        check("PATCH 副本（min_a=3 期望 1 行）成功", st == 200, str(st))
        st, rows = http(f"/api/flows/{flow_id}/testcases", token=admin_token)
        orig_after = next(x for x in rows if x["id"] == orig_id)
        copy_after = next(x for x in rows if x["id"] == copy_id)
        check(
            "改副本后原用例完全不受影响",
            orig_after["name"] == "全量断言" and orig_after["params"] == {"min_a": 1}
            and orig_after["expected"]["count"] == 3 and copy_after["name"] == "只留大值",
            f"orig={orig_after['name']} copy={copy_after['name']}",
        )
        st, r = http(f"/api/testcases/{copy_id}/run", "POST", token=admin_token)
        check("改后副本运行通过（1 行）", st == 200 and r.get("pass") is True and r.get("row_count") == 1, f"row_count={r.get('row_count')}")
        st, r = http(f"/api/testcases/{orig_id}/run", "POST", token=admin_token)
        check("原用例再跑仍通过（3 行）", st == 200 and r.get("pass") is True and r.get("row_count") == 3, f"row_count={r.get('row_count')}")

        # 审计 detail：{case_name, new_id} + source_id/flow_id
        st, logs = http("/api/admin/audit-logs?action=duplicate&resource=testcase", token=admin_token)
        dup_logs = [x for x in logs.get("items", []) if x.get("resource_id") == copy_id]
        d = dup_logs[-1]["detail"] if dup_logs else {}
        check(
            "审计 detail 含 {case_name, new_id} + source_id/flow_id",
            bool(dup_logs) and d.get("case_name") == "全量断言 副本" and d.get("new_id") == copy_id
            and d.get("source_id") == orig_id and d.get("flow_id") == flow_id,
            json.dumps(d, ensure_ascii=False)[:100],
        )

        # ---------- 4. UI：复制图标按钮 → 新副本行立即出现 → 行内运行变绿 ----------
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
            page.wait_for_selector(f"[data-testid=testcases-dup-{orig_id}]", timeout=10000)
            check("测试用例弹窗打开（原用例行含「复制」图标按钮）", page.locator(f"[data-testid=testcases-dup-{orig_id}]").count() == 1)

            n_before = page.locator("[data-testid^=testcases-dup-]").count()
            page.locator(f"[data-testid=testcases-dup-{orig_id}]").click()
            page.wait_for_function(
                f"() => document.querySelectorAll('[data-testid^=testcases-dup-]').length === {n_before + 1}",
                timeout=10000,
            )
            check("点「复制」后新副本行立即出现（行数 +1）", page.locator("[data-testid^=testcases-dup-]").count() == n_before + 1)

            # 新副本行名带「 副本」后缀，且是独立行（可运行）
            new_row = page.locator("tbody tr", has_text="全量断言 副本").last
            check("新副本行可见且名带「 副本」后缀", new_row.count() == 1 and "副本" in new_row.inner_text(), new_row.inner_text()[:40].replace("\n", " "))
            new_row.locator("button:has-text('运行')").click()
            page.wait_for_selector("tbody tr:has-text('全量断言 副本') .badge-green", timeout=20000)
            check("行内运行副本 → 上次结果徽标变绿（通过）", page.locator("tbody tr:has-text('全量断言 副本') .badge-green").count() >= 1)
            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 5. 清理冒烟数据（流程永久删除，用例随之清理） ----------
        if flow_id:
            http(f"/api/flows/{flow_id}", "DELETE", token=admin_token)
            http(f"/api/flows/{flow_id}/permanent", "DELETE", token=admin_token)
        st, flows = http("/api/flows", token=admin_token)
        names = [f["name"] for f in flows]
        check("冒烟流程已清理（列表中无 Run50D 前缀）", all(not n.startswith("Run50D冒烟") for n in names), str(names[:3]))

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
