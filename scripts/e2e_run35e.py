#!/usr/bin/env python3
"""Run35-E E2E 冒烟：流程列表排序（最近编辑/创建时间/名称 三态循环 + 星标置顶兼容）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5300/8050，仅动这两个端口；被占用时退出码 2，绝不误杀其他进程），
结束后清理进程与临时文件。用法：
  /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run35e.py

覆盖（验收标准逐条，断言 ≥25）：
1) 默认顺序 = 服务端 id 倒序（[D,C,B,A]），排序条三按钮存在；
2) 最近编辑：三态循环 升序（updated_at 旧→新）→ 降序 → 取消恢复默认；
3) 名称：升序（zh-CN pinyin：阿<比<车<的）→ 降序 → 取消恢复默认；
4) 创建时间：升序/降序断言（与最近编辑同源但维度不同）；
5) 星标兼容：排序激活时星标组恒排前、组内同维度排序；取消排序后星标仍置顶、
   未星标恢复原顺序（服务端序）；
6) 回收站视图不展示排序条（保持服务端 deleted_at 倒序）；
7) O4 首登改密适配（must_change_password 清标志）；全程 0 JS 错误；
   结束清理（删除进程、预览配置与隔离库）。
"""
from __future__ import annotations

import json
import os
import signal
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
# 端口可用环境变量覆盖（并行冒烟时避开其他 worker 占用的 5300/8050）
API_PORT = int(os.environ.get("E2E35E_API_PORT", "5300"))
WEB_PORT = int(os.environ.get("E2E35E_WEB_PORT", "8050"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run35E流程列表排序冒烟"

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print((f"  PASS {name}" if ok else f"  FAIL {name}") + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str = ""):
    # 中文等非 ASCII 需百分号编码（urllib 不自动编码 path/query）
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
    """清理本脚本自起的进程组；兜底扫端口（启动前已确认空闲，残留只可能是本脚本孤儿）。"""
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


BLANK_DSL = {"nodes": [{"id": "n1", "type": "start", "label": "开始", "config": {"params": []}}], "edges": []}


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run35e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d35e-preview.config.ts"
    backend_proc = frontend_proc = None
    token = ""
    ids: dict[str, int] = {}

    try:
        # ---------- 0b. 自管服务：全新隔离库 + 全新后端 + vite preview ----------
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
            f"      '/share': {{ target: 'http://127.0.0.1:{API_PORT}', changeOrigin: true }},\n"
            "    },\n"
            "  },\n"
            "})\n",
            encoding="utf-8",
        )
        # dist 缺失时先构建（worktree 前端通常无产物）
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
        env["DATASAIL_JWT_SECRET"] = f"run35e-{stamp}-secret-0123456789abcdef"
        env["VITE_PROXY_TARGET"] = f"http://127.0.0.1:{API_PORT}"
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

        # ---------- 1. O4 首登改密适配（新建库默认 must_change_password=True） ----------
        st, login = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        token = login.get("access_token", "")
        check("O4 登录响应带 must_change_password 标志", st == 200 and "must_change_password" in login, str(login.get("must_change_password")))
        if login.get("must_change_password"):
            st2, r2c = api("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200 and r2c.get("ok") is True, str(r2c))
            _, login2 = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            check("O4 改密后重新登录标志已清", login2.get("must_change_password") is False)
        assert token, "登录失败"

        # ---------- 2. API：造 4 个流程（顺序创建 → id/created_at 递增；名称拼音序 阿<比<车<的） ----------
        # 注意：A 创建后用 PATCH 重命名，使其 updated_at 变为最新（其余流程 updated_at = 创建时刻）
        def mk(name: str) -> int:
            nonlocal token
            st, r = api("/api/flows", "POST", {"name": name, "dsl": BLANK_DSL}, token)
            assert st == 201, (st, r)
            return r["id"]

        ids["A"] = mk("阿流程")
        ids["B"] = mk("比流程")
        ids["C"] = mk("车流程")
        ids["D"] = mk("的流程")
        st, r = api(f"/api/flows/{ids['A']}", "PATCH", {"name": "阿流程甲"}, token)
        check("API：PATCH 重命名 A（触发 updated_at 刷新）", st == 200 and r["name"] == "阿流程甲", str(r.get("name")))
        # 期望时间序：created_at A<B<C<D；updated_at B<C<D<A（A 重命名后最新）
        lst = api("/api/flows", token=token)[1]
        by_id = {x["id"]: x for x in lst}
        times = {k: by_id[ids[k]]["updated_at"] for k in "ABCD"}
        check("API：列表透出 4 个流程且 updated_at 有序（B<C<D<A）",
              times["B"] < times["C"] < times["D"] < times["A"],
              ", ".join(f"{k}={times[k][11:19]}" for k in "ABCD"))

        # ---------- 3. UI：默认顺序 + 排序条存在性 ----------
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page_errors: list[str] = []
            page.on("console", lambda m: js_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.locator("input:not([type=password])").fill("admin")
            page.locator("input[type=password]").fill("admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/dashboard", timeout=10000)
            page.goto(BASE + "/#/flows")
            page.wait_for_url("**/#/flows", timeout=10000)

            for k in "ABCD":
                page.locator(f'[data-testid="flow-card-{ids[k]}"]').wait_for(state="visible", timeout=10000)
            sort_bar = page.locator('[data-testid="flows-sort-bar"]')
            sort_bar.wait_for(state="visible", timeout=10000)
            for key in ("updated_at", "created_at", "name"):
                assert page.locator(f'[data-testid="flows-sort-{key}"]').count() == 1, key
            check("UI：排序条存在（最近编辑/创建时间/名称 三按钮）", True)

            def card_order() -> list[str]:
                """卡片 DOM 序（Stagger 包装层内，DOM 序 = 视觉序）。"""
                return page.eval_on_selector_all(
                    '[data-testid^="flow-card-"]',
                    "els => els.map(e => e.getAttribute('data-testid').replace('flow-card-', ''))",
                )

            def expect_order(desc: str, want: list[str], timeout: float = 6.0):
                """轮询等待卡片序变为 want（排序触发后 DOM 立即重排，动画不影响序）。"""
                deadline = time.time() + timeout
                got: list[str] = []
                while time.time() < deadline:
                    got = card_order()
                    if got == want:
                        check(desc, True, "→".join(got))
                        return
                    time.sleep(0.2)
                check(desc, False, f"want {want} got {got}")

            # 默认顺序 = 服务端 id 倒序（未排序时星标置顶不改变原顺序）
            expect_order("默认顺序 = 服务端 id 倒序 [D,C,B,A]", [str(ids[k]) for k in "DCBA"])

            # ---------- 4. 最近编辑三态循环：升序 → 降序 → 取消 ----------
            btn_upd = page.locator('[data-testid="flows-sort-updated_at"]')
            btn_upd.click()
            expect_order("最近编辑 升序（updated_at 旧→新）= [B,C,D,A]", [str(ids[k]) for k in "BCDA"])
            check("最近编辑 按钮进入选中态（aria-pressed）", btn_upd.get_attribute("aria-pressed") == "true")
            btn_upd.click()
            expect_order("最近编辑 降序（updated_at 新→旧）= [A,D,C,B]", [str(ids[k]) for k in "ADCB"])
            btn_upd.click()
            expect_order("最近编辑 取消 → 恢复默认 [D,C,B,A]", [str(ids[k]) for k in "DCBA"])
            check("取消后全部按钮退出选中态", all(
                page.locator(f'[data-testid="flows-sort-{k}"]').get_attribute("aria-pressed") == "false"
                for k in ("updated_at", "created_at", "name")
            ))

            # ---------- 5. 名称三态循环（zh-CN 拼音序：阿<比<车<的） ----------
            btn_name = page.locator('[data-testid="flows-sort-name"]')
            btn_name.click()
            expect_order("名称 升序（zh-CN）= [A,B,C,D]", [str(ids[k]) for k in "ABCD"])
            btn_name.click()
            expect_order("名称 降序 = [D,C,B,A]", [str(ids[k]) for k in "DCBA"])
            btn_name.click()
            expect_order("名称 取消 → 恢复默认 [D,C,B,A]", [str(ids[k]) for k in "DCBA"])

            # ---------- 6. 创建时间三态循环 ----------
            btn_cre = page.locator('[data-testid="flows-sort-created_at"]')
            btn_cre.click()
            expect_order("创建时间 升序（created_at 旧→新）= [A,B,C,D]", [str(ids[k]) for k in "ABCD"])
            btn_cre.click()
            expect_order("创建时间 降序 = [D,C,B,A]", [str(ids[k]) for k in "DCBA"])
            btn_cre.click()
            expect_order("创建时间 取消 → 恢复默认 [D,C,B,A]", [str(ids[k]) for k in "DCBA"])

            # ---------- 7. 星标兼容：排序激活时星标组恒排前、组内同维度排序 ----------
            btn_name.click()  # 名称升序 [A,B,C,D]
            expect_order("准备态：名称升序 [A,B,C,D]", [str(ids[k]) for k in "ABCD"])
            page.locator(f'[data-testid="flow-card-{ids["C"]}"] button[aria-label="星标 车流程"]').click()
            expect_order("星标 C 后名称升序 → 星标组置顶 [C,A,B,D]", [str(ids[k]) for k in "CABD"])
            btn_name.click()  # 名称降序：星标 C 置顶 + 其余降序
            expect_order("星标 C + 名称降序 → [C,D,B,A]", [str(ids[k]) for k in "CDBA"])
            btn_name.click()  # 取消：星标仍置顶 + 未星标原顺序（服务端序）
            expect_order("取消排序 → 星标 C 仍置顶 + 未星标原序 [C,D,B,A]", [str(ids[k]) for k in "CDBA"])
            check("星标按钮 aria-pressed=true", page.locator(f'[data-testid="flow-card-{ids["C"]}"] button[aria-label="取消星标 车流程"]').count() == 1)

            # 纯星标置顶（无排序态）：星标 B → B 跳到最前
            page.locator(f'[data-testid="flow-card-{ids["C"]}"] button[aria-label="取消星标 车流程"]').click()
            page.locator(f'[data-testid="flow-card-{ids["B"]}"] button[aria-label="星标 比流程"]').click()
            expect_order("取消星标 C + 星标 B（无排序）→ [B,D,C,A]", [str(ids[k]) for k in "BDCA"])
            page.locator(f'[data-testid="flow-card-{ids["B"]}"] button[aria-label="取消星标 比流程"]').click()
            expect_order("取消星标 B → 恢复纯原序 [D,C,B,A]", [str(ids[k]) for k in "DCBA"])

            # ---------- 8. 回收站视图不展示排序条（保持服务端 deleted_at 倒序） ----------
            st, r = api("/api/flows", "POST", {"name": "废弃流程", "dsl": BLANK_DSL}, token)
            ids["E"] = r["id"]
            st, r = api(f"/api/flows/{ids['E']}", "DELETE", token=token)
            check("API：软删除 E 成功（移入回收站）", st in (200, 204), str(st))
            page.goto(BASE + "/#/flows")  # 刷新列表（API 侧变更，前端需重载）
            page.wait_for_url("**/#/flows", timeout=10000)
            page.locator(f'[data-testid="flow-card-{ids["E"]}"]').wait_for(state="hidden", timeout=10000)
            page.click('[data-testid="flows-filter-trash"]')
            # 回收站卡片无 data-testid（H6 既有设计），按名称文本断言
            page.get_by_text("废弃流程", exact=True).first.wait_for(state="visible", timeout=10000)
            check("回收站视图展示已删流程 E", True)
            check("回收站视图不展示排序条", page.locator('[data-testid="flows-sort-bar"]').count() == 0)
            # 回「全部」排序条恢复（排序态因刷新而重置，属预期）
            page.click('[data-testid="flows-filter-all"]')
            page.locator('[data-testid="flows-sort-bar"]').wait_for(state="visible", timeout=10000)
            check("回到「全部」排序条恢复", True)

            real_errors = [e for e in js_errors if "ERR_CONNECTION_REFUSED" not in e]
            check("全程 0 JS console error", len(real_errors) == 0, "; ".join(real_errors[:3]))
            check("全程 0 页面异常", len(page_errors) == 0, "; ".join(page_errors[:3]))
            browser.close()
    finally:
        for proc in (backend_proc, frontend_proc):
            if proc and proc.poll() is None:
                proc.terminate()
        _kill_ports()
        preview_cfg.unlink(missing_ok=True)
        if db_path.exists():
            db_path.unlink()

    print(f"\n{PREFIX}：{len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
