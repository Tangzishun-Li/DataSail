#!/usr/bin/env python3
"""Run55-D 冒烟：运行详情抽屉「复制 JSON」——请求参数一键复制（脱敏快照 / 截断键名清单 / 无参不渲染）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5384/8134，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run55-D 验收）：
1) 正常参数运行（含敏感键 api_key）→ 抽屉出现「复制 JSON」（data-testid=run-params-copy），
   渲染 JSON 与 API 脱敏快照一致（api_key 打码 ******）；
2) 点击复制 → 剪贴板 == 渲染 JSON、含 ****** 且不含明文、按钮变「已复制 ✓」、
   toast「已复制参数 JSON（脱敏）」；
3) 截断场景（直改库 request_params_masked={"__truncated__": true, keys:[...]}）→
   警告块 + 键名徽标 3 个，复制内容含 __truncated__ 与 keys，toast「结果过大，已复制键名列表（共 3 个）」；
4) 无参数运行 → 复制按钮不渲染（count=0），显示「无参数」，也无「重新运行」；
5) L5「重新运行」确认弹窗与导出菜单不受影响（弹窗预览脱敏无明文；导出菜单 3 项齐全）；
6) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm + 预览配置，并复核端口无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run55_d_smoke.py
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
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E55D_API_PORT", "5384"))
WEB_PORT = int(os.environ.get("E2E55D_WEB_PORT", "8134"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run55D 参数复制冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def http(path: str, method: str = "GET", body: dict | None = None, token: str = "", timeout: int = 60):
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


def _truncate_run_db(db_path: Path, run_id: int, keys: list[str]) -> None:
    """直改隔离库把 request_params_masked 换成截断快照（等价于参数序列化超 64KB 的后端降级结果）。"""
    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE flow_runs SET request_params_masked = ? WHERE id = ?",
        (json.dumps({"__truncated__": True, "keys": keys}), run_id),
    )
    conn.commit()
    conn.close()


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run55d_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d55d-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []
    flow_prefix = f"Run55D冒烟-{stamp}"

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
        env["DATASAIL_JWT_SECRET"] = f"run55d-{stamp}-secret-0123456789abcdef"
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
            st2, _ = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200)
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"
        check("admin 登录成功", bool(admin_token))

        # ---------- 2. 造数据：带参流程 A（含敏感键）+ 无参流程 B ----------
        dsl_a = {
            "nodes": [
                {
                    "id": "n1", "type": "start", "label": "开始",
                    "config": {"params": [
                        {"name": "name", "type": "string", "required": True},
                        {"name": "count", "type": "integer", "required": False, "default": 1},
                        {"name": "api_key", "type": "string", "required": False},
                    ]},
                },
                {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["name", "count"], "rows": [{"name": "张三", "count": 3}]}},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ],
        }
        dsl_b = {
            "nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "constant", "label": "常量", "config": {"fields": ["x"], "rows": [{"x": 1}]}},
                {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ],
        }
        params_a = {"name": "张三", "count": 3, "api_key": "sk-123456"}
        for tag, dsl, params in (("A", dsl_a, params_a), ("B", dsl_b, {})):
            st, fl = http("/api/flows", "POST", {"name": f"{flow_prefix}-{tag}", "description": "Run55D 冒烟", "dsl": dsl}, token=admin_token)
            assert st == 201, fl
            fid = fl["id"]
            flow_ids.append(fid)
            st, pub = http(f"/api/flows/{fid}/publish", "POST", token=admin_token)
            assert st == 200, pub
            st, dbg = http(f"/api/flows/{fid}/debug-run", "POST", {"params": params}, token=admin_token)
            assert st == 200, dbg
        st, runs = http("/api/runs?limit=20", token=admin_token)
        assert st == 200
        run_a = next(r for r in runs["items"] if r["flow_id"] == flow_ids[0])
        run_b = next(r for r in runs["items"] if r["flow_id"] == flow_ids[1])
        check("流程 A 带参运行落库", isinstance(run_a["id"], int) and run_a["id"] > 0, f"run_id={run_a['id']}")
        check("流程 B 无参运行落库", isinstance(run_b["id"], int) and run_b["id"] > 0, f"run_id={run_b['id']}")

        st, detail_a = http(f"/api/runs/{run_a['id']}", token=admin_token)
        masked_a = detail_a.get("request_params_masked") or {}
        check("脱敏快照：api_key 已打码（API 层）", masked_a.get("api_key") == "******", json.dumps(masked_a, ensure_ascii=False))
        check("脱敏快照：普通键保留原值", masked_a.get("name") == "张三" and masked_a.get("count") == 3)
        check("带参运行 has_snapshot=true（导出按钮可渲染）", detail_a.get("has_snapshot") is True)

        # ---------- 3. UI：正常参数复制 / L5 重跑 / 导出 / 截断 / 无参 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 1600, "height": 950},
                permissions=["clipboard-read", "clipboard-write"],
            )
            page = ctx.new_page()
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            page.goto(BASE + "/#/monitor")
            page.wait_for_selector("h1:has-text('运行监控')", timeout=15000)

            # ---- 3a. 正常参数：渲染 JSON == 脱敏快照；复制 == 渲染 JSON ----
            row_a = page.locator("tr", has_text=f"{flow_prefix}-A").first
            row_a.wait_for(timeout=20000)
            row_a.click()
            page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=10000)
            drawer = page.locator("[data-testid=run-detail-drawer]")
            copy_btn = page.locator("[data-testid=run-params-copy]")
            copy_btn.wait_for(timeout=10000)
            check("正常参数：复制按钮渲染", copy_btn.is_visible())
            check("正常参数：L5「重新运行」按钮仍在", page.locator("[data-testid=run-rerun]").is_visible())

            rendered = page.locator("[data-testid=run-params-json]").inner_text()
            expected = json.dumps(masked_a, ensure_ascii=False, indent=2)
            check("渲染 JSON 与 API 脱敏快照一致", rendered == expected, f"len={len(rendered)}")

            copy_btn.click()
            page.wait_for_selector("text=已复制参数 JSON（脱敏）", timeout=8000)
            check("toast「已复制参数 JSON（脱敏）」", True)
            check("点击后按钮文案「已复制 ✓」", "已复制" in copy_btn.inner_text(), copy_btn.inner_text().strip())

            clip = ""
            for _ in range(6):
                try:
                    clip = page.evaluate("navigator.clipboard.readText()") or ""
                except Exception:
                    clip = ""
                if clip:
                    break
                time.sleep(0.5)
            check("剪贴板 == 渲染 JSON", clip == rendered, f"len={len(clip)}")
            check("剪贴板含敏感值打码 ******", "******" in clip)
            check("剪贴板不含明文 sk-123456", "sk-123456" not in clip)

            # ---- 3b. L5 重跑确认弹窗不受影响（预览脱敏无明文）----
            page.locator("[data-testid=run-rerun]").click()
            dialog = page.locator("[role=dialog][aria-label='重新运行']")
            dialog.wait_for(timeout=8000)
            dtext = dialog.inner_text()
            check("L5 重跑弹窗仍可打开（含流程名）", f"{flow_prefix}-A" in dtext)
            check("重跑弹窗参数预览脱敏（****** 且无明文）", "******" in dtext and "sk-123456" not in dtext)
            dialog.get_by_role("button", name="取消").click()
            page.wait_for_selector("[role=dialog][aria-label='重新运行']", state="detached", timeout=8000)

            # ---- 3c. 导出菜单不受影响（3 项齐全）----
            page.locator("[data-testid=run-export-btn]").click()
            page.wait_for_selector("[data-testid=run-export-csv]", timeout=5000)
            export_ok = (
                page.locator("[data-testid=run-export-csv]").count() == 1
                and page.locator("[data-testid=run-export-xlsx]").count() == 1
                and page.locator("[data-testid=run-export-json]").count() == 1
            )
            check("导出菜单 3 项齐全（CSV/Excel/JSON）", export_ok)
            # 点击抽屉标题空白处关闭菜单（useClickOutside）
            drawer.locator("text=运行详情").click()
            page.wait_for_timeout(300)
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=run-detail-drawer]", state="detached", timeout=8000)

            # ---- 3d. 截断场景：直改库换截断快照 → 警告块 + 键名徽标 + 复制键名清单 ----
            _truncate_run_db(db_path, run_a["id"], ["api_key", "count", "name"])
            row_a.click()
            page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=10000)
            page.wait_for_selector("text=参数较大（序列化超过 64KB）", timeout=10000)
            check("截断场景：警告块「参数较大…仅记录参数名」", True)
            keys_badges = page.locator("[data-testid=run-detail-drawer] span", has_text="api_key")
            check("截断场景：键名徽标渲染（api_key/count/name）",
                  keys_badges.count() >= 1 and page.locator("[data-testid=run-detail-drawer] span", has_text="count").count() >= 1
                  and page.locator("[data-testid=run-detail-drawer] span", has_text="name").count() >= 1)
            page.locator("[data-testid=run-params-copy]").click()
            page.wait_for_selector("text=结果过大，已复制键名列表（共 3 个）", timeout=8000)
            check("截断 toast「结果过大，已复制键名列表（共 3 个）」", True)
            clip2 = ""
            for _ in range(6):
                try:
                    clip2 = page.evaluate("navigator.clipboard.readText()") or ""
                except Exception:
                    clip2 = ""
                if clip2:
                    break
                time.sleep(0.5)
            check("截断复制内容含 __truncated__: true", '"__truncated__": true' in clip2)
            check("截断复制内容含 keys 键名数组", '"keys"' in clip2 and '"api_key"' in clip2 and '"name"' in clip2)
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=run-detail-drawer]", state="detached", timeout=8000)

            # ---- 3e. 无参数运行：复制按钮不渲染 + 无参数块 + 无重跑按钮 ----
            row_b = page.locator("tr", has_text=f"{flow_prefix}-B").first
            row_b.wait_for(timeout=20000)
            row_b.click()
            page.wait_for_selector("[data-testid=run-detail-drawer]", timeout=10000)
            # 等详情加载完成（无参数占位块出现后再断言按钮不渲染，避免打到骨架屏）
            drawer.locator("text=无参数").wait_for(timeout=10000)
            check("无参数：显示「无参数」占位", True)
            check("无参数：复制按钮不渲染", page.locator("[data-testid=run-params-copy]").count() == 0)
            check("无参数：L5「重新运行」按钮也不渲染", page.locator("[data-testid=run-rerun]").count() == 0)
            page.keyboard.press("Escape")
            page.wait_for_selector("[data-testid=run-detail-drawer]", state="detached", timeout=8000)

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 4. 清理冒烟数据（UI/API 建的流程永久删除） ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
            http(f"/api/flows/{fid}/permanent", "DELETE", token=admin_token)
        st, fls = http("/api/flows", token=admin_token)
        names = [f["name"] for f in fls]
        check("冒烟流程已清理（无 Run55D 前缀）", all(not n.startswith("Run55D") for n in names), str(names[:3]))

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
