#!/usr/bin/env python3
"""Run54-E 冒烟：分享链接批量撤销——多选 + 全选 + 二次确认（含过期计数）+ toast 反馈。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5385/8135，仅动这两个端口），结束清理进程、临时库（含 wal/shm）与预览配置。

覆盖（Run54-E 验收）：
1) 三条分享（其中一条直改 DB 过期）→ 弹窗列出 3 条，过期行带「已过期」徽标高亮；
2) 勾选 2 条（1 过期 + 1 未过期混合）→ 工具条「已选 2 条（含 1 条已过期）」+
   「撤销（2）」→ 二次确认文案含「2 条分享」「1 条已过期」→ 确认 → toast「已撤销 2 条分享」，
   列表剩 1 条，被撤销链接 API 404；
3) 全选 + 撤销（1）→ 列表清空显示空态；API 一览为空；
4) 全程 0 JS error；结束清理（冒烟流程 + 进程 + 临时库含 wal/shm，并复核 5385/8135 无残留监听）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run54_e_smoke.py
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

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = sys.executable  # 调用方约定用 DataSail .venv 的 python3
API_PORT = int(os.environ.get("E2E54E_API_PORT", "5385"))
WEB_PORT = int(os.environ.get("E2E54E_WEB_PORT", "8135"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run54E 分享批量撤销冒烟"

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


def _expire_share_db(db_path: Path, flow_id: int) -> None:
    """直改隔离库把分享到期时间改到过去（等价于时间流逝；后端 WAL 允许并发写）。"""
    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE flow_shares SET expires_at = ? WHERE flow_id = ?",
        ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), flow_id),
    )
    conn.commit()
    conn.close()


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run54e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d54e-preview.config.ts"
    admin_token = ""
    flow_ids: list[int] = []
    share_tokens: dict[int, str] = {}
    flow_prefix = f"Run54E冒烟-{stamp}"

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
        env["DATASAIL_JWT_SECRET"] = f"run54e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 2. 造数据：三条分享，其中 C 直改 DB 过期 ----------
        for tag in ("A", "B", "C"):
            st, fl = http("/api/flows", "POST",
                          {"name": f"{flow_prefix}-{tag}", "description": "Run54E 冒烟", "dsl": {"nodes": [], "edges": []}},
                          token=admin_token)
            assert st == 201, fl
            fid = fl["id"]
            flow_ids.append(fid)
            st, sh = http(f"/api/flows/{fid}/share", "POST", {}, token=admin_token)
            assert st == 200, sh
            share_tokens[fid] = sh["token"]
        check("三个分享均生成成功（token 非空）", all(share_tokens.values()))
        _expire_share_db(db_path, flow_ids[2])  # C 过期
        st, lst = http("/api/shares", token=admin_token)
        assert st == 200
        expired_visible = any(it["flow_id"] == flow_ids[2] and it["remaining_days"] == 0 for it in lst)
        check("过期分享以 remaining_days=0 出现在一览（Run54-E 高亮行）", expired_visible, f"count={len(lst)}")

        # ---------- 3. UI：弹窗列 3 条 + 过期行高亮 + 混合多选 + 批量撤销 ----------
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
            page.locator("input[type=password]").press("Enter")
            page.wait_for_timeout(1200)

            page.goto(BASE + "/#/flows")
            page.wait_for_selector("button:has-text('新建流程')", timeout=15000)
            page.get_by_role("button", name="分享管理", exact=True).click()
            page.wait_for_selector("[role=dialog]", timeout=8000)
            dialog = page.locator("[role=dialog]")
            page.wait_for_selector("text=当前共有 3 条分享", timeout=8000)
            check("分享管理弹窗列出 3 条分享", dialog.locator("text=当前共有 3 条分享").count() > 0)
            check("过期行带「已过期」徽标高亮", dialog.locator("[data-testid=run54e-expired-badge]").count() == 1,
                  f"badges={dialog.locator('[data-testid=run54e-expired-badge]').count()}")
            check("未过期行仍显示剩余天数", dialog.locator("text=剩余 7 天").count() >= 2)

            # 混合多选：过期行 C + 未过期行 B
            dialog.locator(f"[data-testid=run54e-check-{flow_ids[2]}]").click()
            dialog.locator(f"[data-testid=run54e-check-{flow_ids[1]}]").click()
            page.wait_for_selector("[data-testid=run54e-batch-toolbar]", timeout=5000)
            toolbar = dialog.locator("[data-testid=run54e-batch-toolbar]")
            check("工具条「已选 2 条（含 1 条已过期）」", toolbar.locator("text=已选").count() > 0
                  and toolbar.locator("text=含 1 条已过期").count() > 0)
            revoke_btn = dialog.locator("[data-testid=run54e-batch-revoke]")
            check("工具条按钮「撤销（2）」", revoke_btn.inner_text().strip() == "撤销（2）",
                  revoke_btn.inner_text().strip())

            # 二次确认弹窗：影响面文案含「2 条分享」「1 条已过期」
            revoke_btn.click()
            page.wait_for_selector("text=批量撤销分享", timeout=5000)
            confirm = page.locator('[role=dialog][aria-label="批量撤销分享"]')
            check("二次确认文案含「2 条分享」", confirm.locator("text=2 条分享").count() > 0)
            check("二次确认文案含「1 条已过期」", confirm.locator("text=1 条已过期").count() > 0)
            check("确认弹窗影响面明细含过期行流程名", confirm.locator(f"text={flow_prefix}-C").count() > 0)

            confirm.get_by_role("button", name="撤销 2 条", exact=True).click()
            page.wait_for_selector("text=已撤销 2 条分享", timeout=8000)
            check("toast 反馈「已撤销 2 条分享」", page.locator("text=已撤销 2 条分享").count() > 0)
            page.wait_for_selector("text=当前共有 1 条分享", timeout=8000)
            check("批量撤销后列表剩 1 条（B/C 行消失）",
                  dialog.locator("text=当前共有 1 条分享").count() > 0
                  and dialog.locator(f"text={flow_prefix}-B").count() == 0
                  and dialog.locator(f"text={flow_prefix}-C").count() == 0)
            check("剩余行 A 仍在列表", dialog.locator(f"text={flow_prefix}-A").count() > 0)

            # ---------- 4. 全选 + 撤销 → 列表清空 ----------
            dialog.locator("[data-testid=run54e-select-all]").click()
            page.wait_for_selector("[data-testid=run54e-batch-toolbar]", timeout=5000)
            check("全选后工具条「撤销（1）」",
                  dialog.locator("[data-testid=run54e-batch-revoke]").inner_text().strip() == "撤销（1）")
            dialog.locator("[data-testid=run54e-batch-revoke]").click()
            page.wait_for_selector("text=批量撤销分享", timeout=5000)
            confirm2 = page.locator('[role=dialog][aria-label="批量撤销分享"]')
            check("全选撤销确认文案含「1 条分享」", confirm2.locator("text=1 条分享").count() > 0)
            confirm2.get_by_role("button", name="撤销 1 条", exact=True).click()
            page.wait_for_selector("text=暂无分享", timeout=8000)
            check("全选撤销后列表清空显示空态「暂无分享」",
                  dialog.locator("text=暂无分享").count() > 0)

            # ---------- 5. 后端核对：一览为空、被撤销链接 404 ----------
            st, lst = http("/api/shares", token=admin_token)
            check("API 一览为空（全部撤销）", st == 200 and lst == [], str(lst)[:80])
            st_b, _ = http(f"/share/{share_tokens[flow_ids[1]]}")
            st_c, _ = http(f"/share/{share_tokens[flow_ids[2]]}")
            check("被撤销分享原链接 404（B）", st_b == 404, f"got={st_b}")
            check("被撤销分享原链接 404（C）", st_c == 404, f"got={st_c}")

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        # ---------- 6. 清理冒烟数据（UI/API 建的流程永久删除） ----------
        for fid in flow_ids:
            http(f"/api/flows/{fid}", "DELETE", token=admin_token)
            http(f"/api/flows/{fid}/permanent", "DELETE", token=admin_token)
        st, fls = http("/api/flows", token=admin_token)
        names = [f["name"] for f in fls]
        check("冒烟流程已清理（无 Run54E 前缀）", all(not n.startswith("Run54E") for n in names), str(names[:3]))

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
