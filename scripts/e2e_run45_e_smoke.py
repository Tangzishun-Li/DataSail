#!/usr/bin/env python3
"""Run45-E 冒烟：我的模板导出/导入（JSON 备份 → 清空恢复 → 坏文件容错 → 超限跳过）。

自管模式（无需外部服务）：本脚本自己启动全新隔离库后端 + vite preview 前端
（端口 5369/8119，仅动这两个端口），结束清理进程、临时库与预览配置。

覆盖（Run45-E 验收）：
1) 注入 2 个我的模板 → UI 弹窗「导出模板」下载 JSON → 断言结构
   （schema_version:1 / exported_at / templates 含 name/category/dsl/description/tags，dsl.nodes 数组）；
2) 清 localStorage → 弹窗空态出现；
3) 导入刚导出的 JSON → toast「导入成功：2 个模板」→ 卡片恢复 2 个 + localStorage 恢复 2 条；
4) 导入损坏 JSON（非 JSON）→ toast 明确错误、弹窗不崩溃、数据不受影响；
5) 导入结构不符 JSON → toast 明确错误、不崩溃；
6) 导入 25 条同名模板（超上限 20）→ toast「导入成功 18 个，跳过 7 个」→
   localStorage 恰好 20 条且同名模板并存（同名字段 18 条）；
7) 全程 0 JS error；结束清理（进程 + 临时库 + 预览配置 + 临时文件）。

用法：
  env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/e2e_run45_e_smoke.py
"""
from __future__ import annotations

import json
import os
import re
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
API_PORT = int(os.environ.get("E2E45E_API_PORT", "5369"))
WEB_PORT = int(os.environ.get("E2E45E_WEB_PORT", "8119"))
BASE = f"http://127.0.0.1:{WEB_PORT}"
API = f"http://127.0.0.1:{API_PORT}"
PORTS = (API_PORT, WEB_PORT)

PREFIX = "Run45E 模板导出/导入冒烟"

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


# 注入的 2 个我的模板（与真实「存为模板」产物同构：category=我的模板）
def _mk_tpl(name: str, desc: str, requires: list[str], sql: str) -> dict:
    return {
        "key": f"my-template-inject-{name}",
        "name": name,
        "description": desc,
        "category": "我的模板",
        "demo": False,
        "requires": requires,
        "field_notes": {"order_date": "下单日期（YYYY-MM-DD）"},
        "tags": ["冒烟"],
        "dsl": {
            "nodes": [
                {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
                {"id": "n2", "type": "sql_source", "label": "SQL", "config": {"sql": sql}},
                {"id": "n3", "type": "end", "label": "结束", "config": {}},
            ],
            "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n3"},
            ],
        },
    }


MY_TPL_1 = _mk_tpl("Run45E-销售日报", "按日汇总销售额与销量（冒烟注入 A）", ["orders"], "SELECT * FROM orders")
MY_TPL_2 = _mk_tpl("Run45E-库存盘点", "进销存库存汇总（冒烟注入 B）", ["products"], "SELECT * FROM products")
STORAGE_KEY = "ds_my_templates_v1"

# 临时文件（坏 JSON / 结构不符 / 超限导入）
BAD_JSON = Path("/tmp/datasail_run45e_bad.json")
WRONG_SHAPE_JSON = Path("/tmp/datasail_run45e_wrongshape.json")
OVERLIMIT_JSON = Path("/tmp/datasail_run45e_overlimit.json")


def main():
    # ---------- 0a. 端口自管：被占用直接退出码 2（不误杀并行冒烟进程） ----------
    if not _ports_free():
        print(f"{PREFIX}：端口 {PORTS} 被占用，退出码 2")
        sys.exit(2)

    stamp = str(int(time.time()))[-6:]
    db_path = Path(f"/tmp/datasail_run45e_{stamp}.db")
    preview_cfg = ROOT / "frontend" / "d45e-preview.config.ts"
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
        env["DATASAIL_JWT_SECRET"] = f"run45e-{stamp}-secret-0123456789abcdef"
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

        # ---------- 1. O4 首登改密适配 ----------
        st, login = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
        admin_token = login.get("access_token", "")
        if login.get("must_change_password"):
            st2, raw2 = http("/api/me/password", "POST", {"old_password": "admin123", "new_password": "admin123"}, admin_token)
            check("O4 首登改密（admin123→admin123 清标志）", st2 == 200, str(raw2)[:80])
            _, login2 = http("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})
            admin_token = login2.get("access_token", "")
        assert admin_token, "登录失败"

        # ---------- 2. UI：注入 2 个模板 → 导出 JSON → 断言结构 ----------
        js_errors: list[str] = []
        page_errors: list[str] = []
        exported_path: Path | None = None
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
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
            page.wait_for_selector("button[title='从场景模板库新建流程']", timeout=10000)
            check("UI 登录并到达流程列表页（头部「从模板新建」入口）", True)

            # 注入 2 个我的模板 → 重载使页面读取到
            page.evaluate(
                "localStorage.setItem(%r, JSON.stringify(%s))" % (STORAGE_KEY, json.dumps([MY_TPL_1, MY_TPL_2], ensure_ascii=False))
            )
            page.reload()
            page.wait_for_selector("button[title='从场景模板库新建流程']", timeout=10000)

            page.locator("button[title='从场景模板库新建流程']").click()
            page.wait_for_selector("[data-testid=tpl-export-btn]", timeout=6000)
            check("UI 模板弹窗打开（含导出/导入按钮）",
                  page.locator("[data-testid=tpl-export-btn]").count() == 1
                  and page.locator("[data-testid=tpl-import-btn]").count() == 1)

            # 切到「我的模板」分类：2 张卡片
            page.locator("[data-testid='tpl-cat-我的模板']").click()
            page.wait_for_selector("[data-testid^='my-template-card-']", timeout=6000)
            check("UI 我的模板分类显示 2 张卡片（注入生效）",
                  page.locator("[data-testid^='my-template-card-']").count() == 2)

            # 导出：捕获下载 → 断言文件名 + JSON 结构
            with page.expect_download() as dl_info:
                page.locator("[data-testid=tpl-export-btn]").click()
            dl = dl_info.value
            check("导出文件名 datasail_templates_{ts}.json",
                  re.match(r"^datasail_templates_\d+\.json$", dl.suggested_filename) is not None,
                  dl.suggested_filename)
            exported_path = Path(dl.path())
            payload = json.loads(exported_path.read_text(encoding="utf-8"))
            tpls = payload.get("templates", [])
            check("导出结构 schema_version:1 + exported_at + templates 数组",
                  payload.get("schema_version") == 1 and isinstance(payload.get("exported_at"), str) and isinstance(tpls, list))
            check("导出 2 条模板（name/category/dsl/description/tags/requires/field_notes 全字段）",
                  len(tpls) == 2
                  and {t["name"] for t in tpls} == {MY_TPL_1["name"], MY_TPL_2["name"]}
                  and all(
                      t.get("name") and t.get("category") == "我的模板" and isinstance(t.get("description"), str)
                      and isinstance(t.get("tags"), list) and isinstance(t.get("requires"), list)
                      and isinstance(t.get("field_notes"), dict) and isinstance(t.get("dsl", {}).get("nodes"), list)
                      for t in tpls
                  ),
                  str([t["name"] for t in tpls]))

            # 清 localStorage → 重载 → 空态
            page.evaluate("localStorage.removeItem(%r)" % STORAGE_KEY)
            page.reload()
            page.wait_for_selector("button[title='从场景模板库新建流程']", timeout=10000)
            page.locator("button[title='从场景模板库新建流程']").click()
            page.wait_for_selector("[data-testid=tpl-export-btn]", timeout=6000)
            page.locator("[data-testid='tpl-cat-我的模板']").click()
            page.wait_for_selector("[data-testid=my-template-empty]", timeout=6000)
            check("清空后我的模板空态提示出现", True)

            # ---------- 3. 导入导出的 JSON → 2 个恢复 ----------
            page.set_input_files("[data-testid=tpl-import-file]", str(exported_path))
            page.locator("[role=status]", has_text="导入成功：2 个模板").wait_for(timeout=6000)
            check("导入成功 toast「导入成功：2 个模板」", True)
            page.wait_for_selector("[data-testid^='my-template-card-']", timeout=6000)
            check("导入后卡片恢复 2 个", page.locator("[data-testid^='my-template-card-']").count() == 2)
            n = page.evaluate("JSON.parse(localStorage.getItem(%r)||'[]').length" % STORAGE_KEY)
            check("导入后 localStorage 恢复 2 条", n == 2, f"count={n}")

            # ---------- 4. 导入损坏 JSON → 明确错误 toast，不崩溃 ----------
            BAD_JSON.write_text("{这不是有效的JSON!!", encoding="utf-8")
            page.set_input_files("[data-testid=tpl-import-file]", str(BAD_JSON))
            page.locator("[role=status]", has_text="导入失败：文件不是有效的 JSON").wait_for(timeout=6000)
            check("损坏 JSON toast 明确错误", True)
            page.wait_for_selector("[data-testid=tpl-export-btn]", timeout=4000)  # 弹窗仍活着
            n = page.evaluate("JSON.parse(localStorage.getItem(%r)||'[]').length" % STORAGE_KEY)
            check("损坏导入后数据不受影响（仍 2 条）", n == 2, f"count={n}")

            # 结构不符（缺 templates 数组）→ 同样明确报错
            WRONG_SHAPE_JSON.write_text(json.dumps({"foo": 1, "bar": 2}), encoding="utf-8")
            page.set_input_files("[data-testid=tpl-import-file]", str(WRONG_SHAPE_JSON))
            page.locator("[role=status]", has_text="导入失败：文件结构不符").wait_for(timeout=6000)
            check("结构不符 JSON toast 明确错误", True)

            # ---------- 5. 导入超限：25 条同名 → 18 入 7 跳（上限 20，同名并存） ----------
            overlimit = {"schema_version": 1, "exported_at": "2026-08-12T00:00:00Z", "templates": []}
            for i in range(25):
                overlimit["templates"].append(
                    _mk_tpl("Run45E-超限同名", f"同名模板 {i}", [], f"SELECT {i}")
                )
            OVERLIMIT_JSON.write_text(json.dumps(overlimit, ensure_ascii=False), encoding="utf-8")
            page.set_input_files("[data-testid=tpl-import-file]", str(OVERLIMIT_JSON))
            page.locator("[role=status]", has_text="导入成功 18 个，跳过 7 个").wait_for(timeout=8000)
            check("超限导入 toast「成功 18 个，跳过 7 个（上限 20）」", True)
            page.locator("[role=status]", has_text="超过 20 个模板上限").first.wait_for(timeout=6000)
            check("跳过原因 toast 逐条说明（超过上限）", True)
            stored = json.loads(page.evaluate("localStorage.getItem(%r)||'[]'" % STORAGE_KEY))
            names = [t["name"] for t in stored]
            check("导入后 localStorage 恰好 20 条（2 原 + 18 新）", len(stored) == 20, f"count={len(stored)}")
            check("同名模板并存（超限同名 18 条）", names.count("Run45E-超限同名") == 18, f"同名={names.count('Run45E-超限同名')}")

            browser.close()

        check("UI 全程 0 JS error / 0 pageerror", not js_errors and not page_errors, f"js={js_errors[:2]} pg={page_errors[:2]}")

        print(f"  PASSED {len(passed)}  FAILED {len(failed)}")
        if failed:
            for f in failed:
                print(f"  FAIL: {f}")
            return 1
        return 0
    finally:
        _kill_ports()
        for pth in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm"), preview_cfg, BAD_JSON, WRONG_SHAPE_JSON, OVERLIMIT_JSON):
            try:
                pth.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
