#!/usr/bin/env python3
"""Run56-B E2E 冒烟：流程列表「上次运行」状态筛选——失败流程一眼可见。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5386/8136，可用环境变量 E2E56B_API_PORT / E2E56B_WEB_PORT 覆盖；
被占用时退出码 2，绝不误杀其他进程，也不动用用户 :8000/:8777）。
结束后清理进程、预览配置、临时库（含 wal/shm）。用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 \
    scripts/e2e_run56_b_smoke.py

覆盖（对照验收清单，断言 28）：
1) 数据预置 5 种状态流程：ok（试运行成功）/ error（坏 DSL 试运行 400 记录
   error）/ never（从未运行）/ rate_limited + cancelled（直插 flow_runs 行，
   后端 list 聚合 max(id) 即生效）——API 断言 5 流程 last_run_status 全对；
2) UI 流程列表出现「上次运行」筛选条（flow-run-filter-bar）：
   - 各状态 chip 出现且计数=1（基于搜索后集合，未受状态筛选影响）；
   - 点「失败」→ 卡片视图仅 error 流程可见（其余 4 卡消失）；
   - 标签聚合联动：失败筛选后标签条计数收窄（tagChips 基于「当前可见流程」）；
   - 与关键词搜索 AND 叠加：失败 + 匹配词仍可见；失败 + 乱词 → 空状态
     「没有匹配的流程」，点「清除搜索与筛选」→ 全量 5 卡恢复；
   - 「全部」一键清除 → 全量恢复；从未运行/成功/限流/已取消各自精确命中；
   - 列表视图同样生效（失败筛选下表格仅 1 行）；
3) 全程 0 JS console error / 0 pageerror；结束零残留（进程、预览配置、
   临时库含 wal/shm、冒烟流程已删）。

服务自管模式照 scripts/e2e_run54_b_smoke.py（端口约定 5386/8136）。
"""
from __future__ import annotations

import json
import os
import select
import signal
import sqlite3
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
API_PORT = int(os.environ.get("E2E56B_API_PORT", "5386"))
WEB_PORT = int(os.environ.get("E2E56B_WEB_PORT", "8136"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run56B状态筛选冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    path = urllib.parse.quote(path, safe="/:?&=%")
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
            return e.code, (json.loads(e.read() or b"null"))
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


def admin_login() -> str:
    """管理员登录（O4 首登改密适配：改同密码后重登，返回正式 token）。"""
    st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
    token = login.get("access_token", "")
    if login.get("must_change_password"):
        api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
        st, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login2.get("access_token", "")
    assert token, f"管理员登录失败 {login}"
    return token


def wait_for(page, sel: str, timeout: float = 15.0) -> bool:
    """轮询等待选择器出现（React 状态更新后 DOM 重渲染）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def wait_gone(page, sel: str, timeout: float = 10.0) -> bool:
    """轮询等待选择器消失（弹窗关闭等）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if page.locator(sel).count() == 0:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run56_b_{stamp}.db")  # 后端应用库（隔离）
    preview_cfg = ROOT / "frontend" / "d56b-preview.config.ts"
    flow_ids: list[int] = []
    js_errors: list[str] = []
    page_errors: list[str] = []

    try:
        # ---------- 0b. 临时 preview 配置 + 建库 ----------
        for p in (db_path,):
            if p.exists():
                p.unlink()
        preview_cfg.write_text(
            "import { defineConfig } from 'vite'\n"
            "export default defineConfig({\n"
            "  preview: {\n"
            f"    port: {WEB_PORT},\n"
            "    host: '127.0.0.1',\n"
            "    strictPort: true,\n"
            "    proxy: {\n"
            f"      '/api': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            f"      '/share': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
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
        env["DATASAIL_JWT_SECRET"] = f"run56b-{stamp}-secret-0123456789abcdef"
        backend_log: list[str] = []
        frontend_log: list[str] = []

        def _spawn(cmd, cwd):
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            _our_pgids.append(proc.pid)
            return proc

        backend_proc = _spawn(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            ROOT / "backend",
        )
        frontend_proc = _spawn(
            ["npx", "vite", "preview", "--config", preview_cfg.name],
            ROOT / "frontend",
        )
        time.sleep(6)
        ready = _wait_ready()
        for log, proc in ((backend_log, backend_proc), (frontend_log, frontend_proc)):
            if proc.stdout is None:
                continue
            try:
                r, _, _ = select.select([proc.stdout], [], [], 2)
                if r:
                    log.append(os.read(proc.stdout.fileno(), 65536).decode("utf-8", "replace"))
            except Exception:
                pass
        check("自管服务就绪（后端 %d + 前端 %d）" % (API_PORT, WEB_PORT), ready, f"db={db_path.name}")
        if not ready:
            print("  [backend log]", " | ".join(backend_log)[-1500:])
            print("  [frontend log]", " | ".join(frontend_log)[-1500:])

        # ---------- 1. 管理员登录 + 预置 5 状态流程 ----------
        admin = admin_login()
        check("管理员登录成功（O4 首登改密适配）", True)

        ok_dsl = {
            "nodes": [
                {"id": "n1", "type": "constant", "label": "常量", "config": {"fields": ["a"], "rows": [{"a": 1}]}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        bad_dsl = {
            "nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
                {"id": "n3", "type": "script", "label": "脚本", "config": {"expressions": [{"as": "boom", "expr": "1/0"}]}},
                {"id": "n4", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
                {"id": "e3", "source": "n3", "target": "n4"},
            ],
        }
        names = {
            "ok": f"Run56B成功-{stamp}",
            "error": f"Run56B失败-{stamp}",
            "never": f"Run56B从未运行-{stamp}",
            "rate_limited": f"Run56B限流-{stamp}",
            "cancelled": f"Run56B已取消-{stamp}",
        }
        created: dict[str, int] = {}
        for key, nm in names.items():
            st, f = api("/api/flows", "POST", {"name": nm, "description": f"Run56B {key} 冒烟", "dsl": ok_dsl if key != "error" else bad_dsl}, admin)
            assert st == 201, f"创建 {key} 流程失败 {st} {f}"
            created[key] = f["id"]
        flow_ids = list(created.values())
        check("预置：创建 5 个流程（成功/失败/从未运行/限流/已取消）", len(created) == 5, str(created))

        # ok → 试运行成功；error → 坏 DSL（script 1/0）试运行——引擎容错 200/400 均可，
        # 运行历史必记录 status=error（最终状态由下一步 5 流程 API 断言把关）
        s4, _ = api(f"/api/flows/{created['ok']}/debug-run", "POST", {"params": {}}, admin)
        s5, _ = api(f"/api/flows/{created['error']}/debug-run", "POST", {"params": {}}, admin)
        check("预置：成功流程试运行 200", s4 == 200, f"http {s4}")
        check("预置：坏流程试运行已记录（引擎容错 %s）" % s5, s5 in (200, 400))

        # rate_limited / cancelled：停后端 → 直插 flow_runs 行 → 重启后端
        # （后端 list 按 max(id) 聚合最近运行，插入即生效；停库写入避免 sqlite 跨进程写锁竞争）
        try:
            os.killpg(backend_proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        for _ in range(20):
            if backend_proc.poll() is not None:
                break
            time.sleep(0.2)

        def _inject_run(flow_id: int, status: str) -> bool:
            try:
                con = sqlite3.connect(str(db_path), timeout=15)
                try:
                    # cancel_requested 为 Python 侧默认（无 DB 级 default），须显式给出；
                    # 失败路径也必须关连接，否则残留连接持有写锁导致后续 database is locked
                    con.execute(
                        "INSERT INTO flow_runs (flow_id, version, source, status, duration_ms, row_count, params_keys, error, cancel_requested, created_at) "
                        "VALUES (?, 'draft', 'debug', ?, 0, 0, '[]', '', 0, datetime('now'))",
                        (flow_id, status),
                    )
                    con.commit()
                finally:
                    con.close()
                return True
            except sqlite3.Error as e:
                print("  [dbg] inject run failed:", e)
                return False

        check("预置：注入 rate_limited 运行记录", _inject_run(created["rate_limited"], "rate_limited"))
        check("预置：注入 cancelled 运行记录", _inject_run(created["cancelled"], "cancelled"))
        backend_proc = _spawn(
            [VENV_PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
            ROOT / "backend",
        )
        check("预置：重启后端就绪", _wait_ready(timeout=60))

        # 标签：全部 5 个流程打 run56b；error 流程额外打 run56b-error（标签聚合联动断言用）
        for fid in flow_ids:
            api(f"/api/flows/{fid}", "PATCH", {"tags": ["run56b"]}, admin)
        api(f"/api/flows/{created['error']}", "PATCH", {"tags": ["run56b", "run56b-error"]}, admin)
        _, items_t = api("/api/flows", token=admin)
        by_id_t = {f.get("id"): f.get("tags") for f in items_t}
        check(
            "预置：标签就位（run56b×5，run56b-error×1）",
            all(by_id_t.get(fid) == ["run56b"] for fid in flow_ids if fid != created["error"])
            and sorted(by_id_t.get(created["error"], [])) == ["run56b", "run56b-error"],
            str(by_id_t.get(created["error"])),
        )

        # ---------- 2. API 校验：flows list 聚合 last_run_status ----------
        _, items = api("/api/flows", token=admin)
        by_id = {f.get("id"): f for f in items}
        want = {"ok": "ok", "error": "error", "never": None, "rate_limited": "rate_limited", "cancelled": "cancelled"}
        got = {k: by_id.get(v, {}).get("last_run_status") for k, v in created.items()}
        check("API：5 流程 last_run_status 精确命中", got == want, json.dumps(got, ensure_ascii=False))

        # ---------- 3. UI：筛选条 + 各状态精确过滤 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.wait_for_selector('[data-testid="dashboard-page"]', timeout=10000)
            check("UI：登录成功进入工作台", True)

            page.goto(BASE + "/#/flows")
            check("UI：流程列表加载（筛选条出现）", wait_for(page, '[data-testid="flow-run-filter-bar"]', 15))

            # 各状态 chip 出现且计数=1（基于搜索后全量集合）
            chip_ok = all(
                wait_for(page, f'[data-testid="flow-run-filter-{k}"]', 5)
                for k in ("ok", "error", "rate_limited", "cancelled", "never")
            )
            check("UI：5 个状态 chip 全部出现", chip_ok)
            counts_ok = all(
                page.locator(f'[data-testid="flow-run-filter-{k}"] .tnum').inner_text() == "1"
                for k in ("ok", "error", "rate_limited", "cancelled", "never")
            )
            check("UI：各状态计数=1（未受状态筛选影响）", counts_ok)
            # 标签条聚合基线：未筛选时 run56b 计数=5
            check("UI：标签条出现（run56b）", wait_for(page, '[data-testid="flow-tag-filter-run56b"]', 5))
            check("UI：标签聚合基线 run56b=5", page.locator('[data-testid="flow-tag-filter-run56b"] .tnum').inner_text() == "5")

            # 点「失败」→ 仅 error 流程卡片可见
            page.click('[data-testid="flow-run-filter-error"]')
            check("UI：失败筛选激活（aria-pressed）", page.locator('[data-testid="flow-run-filter-error"]').get_attribute("aria-pressed") == "true")
            check("UI：失败筛选后仅 error 卡可见", wait_for(page, f'[data-testid="flow-card-{created["error"]}"]', 5))
            hidden_ok = all(
                page.locator(f'[data-testid="flow-card-{created[k]}"]').count() == 0
                for k in ("ok", "never", "rate_limited", "cancelled")
            )
            check("UI：其余 4 卡全部隐藏", hidden_ok)

            # 标签聚合联动：tagChips 基于「当前可见流程」（失败筛选后 = 仅 error 卡，计数 5→1）
            tag_cnt = page.locator('[data-testid="flow-tag-filter-run56b"] .tnum').inner_text()
            check("UI：标签计数收窄为 1（仅失败流程含该标签）", tag_cnt == "1", f"count={tag_cnt}")
            check("UI：专属标签 run56b-error 出现", page.locator('[data-testid="flow-tag-filter-run56b-error"] .tnum').inner_text() == "1")

            # 与关键词搜索 AND 叠加：失败 + 匹配词仍可见
            page.fill("input[placeholder='搜索流程…']", "Run56B失败")
            check("UI：失败筛选 + 关键词 AND 仍可见", wait_for(page, f'[data-testid="flow-card-{created["error"]}"]', 5))
            # 失败 + 乱词 → 空状态（含清除按钮，一键清搜索+状态筛选）
            page.fill("input[placeholder='搜索流程…']", "zzz-乱词")
            check("UI：失败 + 乱词 → 空状态", wait_for(page, "text=没有匹配的流程", 5))
            page.click("text=清除搜索与筛选")
            all_back = all(
                wait_for(page, f'[data-testid="flow-card-{created[k]}"]', 5)
                for k in ("ok", "error", "never", "rate_limited", "cancelled")
            )
            check("UI：空状态清除后全量 5 卡恢复（状态筛选同清）", all_back)

            # 各状态精确命中 + 「全部」一键清除
            for k, v in (("ok", "ok"), ("never", "never"), ("rate_limited", "rate_limited"), ("cancelled", "cancelled")):
                page.click(f'[data-testid="flow-run-filter-{v}"]')
                only = wait_for(page, f'[data-testid="flow-card-{created[k]}"]', 5) and all(
                    page.locator(f'[data-testid="flow-card-{created[j]}"]').count() == 0
                    for j in ("ok", "error", "never", "rate_limited", "cancelled")
                    if j != k
                )
                check(f"UI：「{v}」筛选精确命中", only)
            page.click('[data-testid="flow-run-filter-all"]')
            check("UI：「全部」一键清除恢复全量", all(
                wait_for(page, f'[data-testid="flow-card-{created[k]}"]', 5)
                for k in ("ok", "error", "never", "rate_limited", "cancelled")
            ))

            # 列表视图同样生效：失败筛选下表格仅 1 行
            page.click('[data-testid="flows-view-list"]')
            page.click('[data-testid="flow-run-filter-error"]')
            check("UI：列表视图出现（flows-list）", wait_for(page, '[data-testid="flows-list"]', 5))
            row_cnt = page.locator('[data-testid="flows-list"] tbody tr').count()
            check("UI：列表视图失败筛选仅 1 行", row_cnt == 1, f"rows={row_cnt}")
            row_ok = page.locator('[data-testid="flows-list"] tbody tr', has_text=names["error"]).count() == 1
            check("UI：列表视图该行为失败流程", row_ok)
            # 切回卡片 + 全部 → 全量
            page.click('[data-testid="flow-run-filter-all"]')
            page.click('[data-testid="flows-view-card"]')
            check("UI：切回卡片视图全量恢复", all(
                wait_for(page, f'[data-testid="flow-card-{created[k]}"]', 5)
                for k in ("ok", "error", "never", "rate_limited", "cancelled")
            ))

            check("全程 0 console error", len(js_errors) == 0, "; ".join(js_errors[:3]))
            check("全程 0 pageerror", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()

        # ---------- 4. 清理冒烟流程（软删，tmp 库随后整体删除） ----------
        for fid in flow_ids:
            api(f"/api/flows/{fid}", "DELETE", token=admin)
        _, after = api("/api/flows", token=admin)
        remain = [f for f in after if f["id"] in flow_ids]
        check("清理：冒烟流程已删除", len(remain) == 0, f"remain={len(remain)}")

    except Exception as e:
        import traceback

        traceback.print_exc()
        failed.append(f"异常中断：{e}")
    finally:
        _kill_ports()
        for p in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm"), preview_cfg):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass

    total = len(passed) + len(failed)
    print(f"\nRun56-B E2E 汇总：PASS {len(passed)} / FAIL {len(failed)} / 共 {total}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
