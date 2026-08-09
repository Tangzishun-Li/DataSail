#!/usr/bin/env python3
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
"""Run 14 E2E 冒烟：A3 试运行结果面板（截断提示 + 单元格悬浮全文 + 导出 CSV/JSON）

覆盖：500 行 × 13 列大结果集 → 面板默认 8 列 × 20 行 + 「已截断」提示 →
单元格 title 悬浮完整值 → 查看全部（全列 + 200 行/段分段加载）→ 加载更多 →
收起复位 → 导出 CSV（BOM/引号转义/完整行数）→ 导出 JSON（完整记录）→
节点中间输出预览截断提示 → 全程 0 JS 错误。
=======
"""Run 14 E2E 冒烟：数据源编辑（PATCH + 编辑弹窗 + 引用流程提示）

覆盖：数据源卡片「编辑」按钮 → 弹窗预填表单（密码留空提示）→ 改名保存 →
保存后提示引用该数据源的流程 → 卡片展示更新 → 无 JS 错误。
>>>>>>> data/t_7bbfc16d-ui-a1-patch
=======
"""Run 14 E2E 冒烟：C5 节点分组 + 批量操作 逐项验证

覆盖验收点：
- 框选多选 → 工具栏「创建分组」（命名/选色）→ 分组随 DSL 持久化
- 分组重命名 / 改色 / 折叠（成员节点隐藏）/ 展开
- 组内拖动任意节点 → 整组偏移同步
- 批量对齐（左对齐）→ 多选复制（Ctrl+C/V，连线重映射）→ 批量删除（分组剪枝）
- undo/redo 覆盖分组操作
- 老流程（无 groups）打开无异常
>>>>>>> data/t_3e9cc9bb-c5
=======
"""Run 14 E2E 冒烟：D4 审计日志 逐项验证

覆盖：登录/登出/登录失败留痕 → 数据源（密码不落库）→ 流程 建/改/发/删 →
API Key（明文不落库）→ 定时任务（参数值不落库）→ 用户管理 → 管理员筛选/
分页 → 普通用户 403 → 前端审计日志页渲染 + 筛选。
>>>>>>> data/t_b314ebd6-d4
=======
"""Run 14 E2E 冒烟：D2 两次运行结果对比（diff）逐项验证

覆盖：两次试运行（常量节点，一次改数据）→ 调用记录弹窗「与上次对比」→
差异视图（+N/-N/改 N 汇总、新增绿/删除红/修改黄 行高亮、按主键配对提示）→
失败运行显示「无快照」不可对比 → 空结果边界（API）。
>>>>>>> data/t_cd5a658a-d2-diff
=======
"""D1 E2E 冒烟：OpenAPI 文档自动生成 + 在线调试台 逐项验证

覆盖（后端）：openapi.json 结构（参数 schema/示例/响应字段/安全方案）、API Key 与登录态双鉴权、
登录态真实调用开放端口、无参数流程可调、调用历史记录。
覆盖（前端）：API Key 页「调试」入口 → 抽屉参数表单（默认值预填）→ 真实调用 → 状态/耗时/行数 →
复制 curl → 历史列表渲染。
>>>>>>> data/t_dfeae908-d1-openapi
用法: /Users/litz/codespace/请帖/.venv/bin/python3 scripts/e2e_run14.py [base_url] [api_url]
"""
import sys
import json
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
import os
import tempfile
import time
import urllib.request

<<<<<<< HEAD
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8013"
=======
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5179"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8014"
>>>>>>> data/t_7bbfc16d-ui-a1-patch
=======
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5178"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8013"
>>>>>>> data/t_3e9cc9bb-c5
=======
import os
import tempfile
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5179"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8014"
>>>>>>> data/t_b314ebd6-d4
=======
=======
import os
import re
import tempfile
import time
import sqlite3
>>>>>>> data/t_dfeae908-d1-openapi
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5177"
API = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8012"
<<<<<<< HEAD
>>>>>>> data/t_cd5a658a-d2-diff
=======
>>>>>>> data/t_dfeae908-d1-openapi

from playwright.sync_api import sync_playwright

passed: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, extra: str = ""):
    (passed if ok else failed).append(name)
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{extra}]" if extra else ""))


def api(path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    with urllib.request.urlopen(req, data=data, timeout=30) as r:
=======
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
>>>>>>> data/t_7bbfc16d-ui-a1-patch
=======
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
>>>>>>> data/t_3e9cc9bb-c5
=======
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
>>>>>>> data/t_b314ebd6-d4
=======
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
>>>>>>> data/t_cd5a658a-d2-diff
=======
    with urllib.request.urlopen(req, data=data, timeout=20) as r:
>>>>>>> data/t_dfeae908-d1-openapi
        raw = r.read()
        return json.loads(raw) if raw else {}


<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

<<<<<<< HEAD
<<<<<<< HEAD
    # 测试数据源（SQLite 空文件）+ 大结果集流程：递归 CTE 生成 500 行 × 13 列
    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_e2e14_{int(time.time())}.db")
    open(tmp_db, "w").close()
    ds_id = api("/api/datasources", "POST",
                {"name": "E2E14 演示库", "db_type": "sqlite", "options": {"path": tmp_db}}, token=token)["id"]

    BIG_SQL = (
        "WITH RECURSIVE seq(n) AS ("
        "SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 500"
        ") SELECT n AS id,"
        " '客户' || n AS customerName,"
        " n * 100.0 AS amount,"
        " '2026-08-' || printf('%02d', (n % 28) + 1) AS orderDate,"
        " CASE n % 3 WHEN 0 THEN '华东' WHEN 1 THEN '华北' ELSE '华南' END AS region,"
        " '备注内容第' || n || '行：这是一段比较长的说明文字，用来验证单元格悬浮时能看到完整内容' AS note,"
        " n * 1.1 AS score,"
        " n % 2 AS flag,"
        " 'SKU-' || (n % 50) AS sku,"
        " n * n AS squared,"
        " '供应商' || (n % 7) AS supplier,"
        " '地址' || n || ', 单元' || (n % 10) AS address,"
        " '值带引号\"' || n AS quoted"
        " FROM seq"
    )
=======
    # 测试数据源（PostgreSQL 类型，展示主机/端口/密码字段；不做真实连接）
    ds = api("/api/datasources", "POST",
             {"name": "E2E14 演示库", "db_type": "postgresql", "host": "10.0.0.9", "port": 5432,
              "database": "e2edb", "username": "e2euser", "password": "E2EPass!1", "options": {}}, token=token)
    DS_ID = ds["id"]

    # 引用该数据源的专用测试流程
>>>>>>> data/t_7bbfc16d-ui-a1-patch
    test_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
<<<<<<< HEAD
             "config": {"datasource_id": ds_id, "sql": BIG_SQL, "params": {}}},
=======
             "config": {"datasource_id": DS_ID, "sql": "SELECT 1 AS id", "params": {}}},
>>>>>>> data/t_7bbfc16d-ui-a1-patch
=======
def api_status(path: str, method: str = "GET", body: dict | None = None, token: str | None = None) -> int:
=======
def api_raw(path: str, method: str = "GET", body: dict | None = None, token: str | None = None):
    """返回 (status, bytes) —— 预期非 200 时用。"""
>>>>>>> data/t_cd5a658a-d2-diff
=======
def api_status(path: str, method: str = "GET", body: dict | None = None, token: str | None = None) -> int:
>>>>>>> data/t_dfeae908-d1-openapi
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as r:
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> data/t_dfeae908-d1-openapi
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


<<<<<<< HEAD
def audit(token: str, **params) -> dict:
    qs = "&".join(f"{k}={v}" for k, v in params.items() if v)
    return api(f"/api/admin/audit-logs?{qs}" if qs else "/api/admin/audit-logs", token=token)


def main():
    # ---------- 前置：登录 + 专用测试资源 ----------
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_e2e14_{int(time.time())}.db")
    open(tmp_db, "w").close()

    ds = api("/api/datasources", "POST", {
        "name": "E2E14 审计库", "db_type": "sqlite", "options": {"path": tmp_db},
        "password": "ds-e2e14-S3cret"}, token=token)
    DS_ID = ds["id"]

    flow_dsl = {
        "nodes": [
            {"id": "n1", "type": "start", "label": "开始", "config": {"params": []}},
            {"id": "n2", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": DS_ID, "sql": "SELECT 1 AS id, 'a' AS name", "params": {}}},
>>>>>>> data/t_b314ebd6-d4
            {"id": "n3", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}, {"id": "e2", "source": "n2", "target": "n3"}],
    }
<<<<<<< HEAD
<<<<<<< HEAD
    FLOW_ID = api("/api/flows", "POST",
                  {"name": "E2E A3 大结果集流程", "description": "A3 冒烟备注", "dsl": test_dsl}, token=token)["id"]
    created_ids = [FLOW_ID]
    try:
        # ============ 1. API 层：大结果集完整返回（无服务端截断） ============
        run = api(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)
        records = run.get("output", {}).get("records", [])
        check("API 返回完整 500 行", len(records) == 500, f"{len(records)}")
        check("API 返回 13 字段", len(records[0]) == 13, str(len(records[0])))

        # ============ 2. 前端面板 ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 950}, accept_downloads=True)
=======
    created = api("/api/flows", "POST",
                  {"name": "E2E14 引用流程", "description": "", "dsl": test_dsl}, token=token)
    FLOW_ID = created["id"]

    created_ids = [FLOW_ID]
    try:
        # ============ 1. API 层：PATCH 密码留空 = 不变 ============
        r = api(f"/api/datasources/{DS_ID}", "PATCH", {"name": "E2E14 演示库-API改", "password": ""}, token=token)
        check("PATCH 改名成功且不回显密码", r["name"] == "E2E14 演示库-API改" and "password" not in r)
        # 改回原名，供 UI 阶段使用
        api(f"/api/datasources/{DS_ID}", "PATCH", {"name": "E2E14 演示库"}, token=token)

        refs = api(f"/api/datasources/{DS_ID}/flows", token=token)
        check("引用流程接口返回引用它的流程", [f["name"] for f in refs] == ["E2E14 引用流程"], str(refs))

        # ============ 2. UI：编辑弹窗 ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
>>>>>>> data/t_7bbfc16d-ui-a1-patch
=======
    # 专用测试流程：6 节点（位置故意散乱），供框选/分组/对齐/复制/删除
    def mk_dsl(prefix: str = "") -> dict:
        ids = [f"{prefix}n{i}" for i in range(1, 7)]
        nodes = [
            {"id": ids[0], "type": "start", "label": "开始", "config": {"params": []}, "position": {"x": 48, "y": 320}},
            {"id": ids[1], "type": "constant", "label": "常量A", "config": {"fields": ["a"], "rows": [{"a": 1}]}, "position": {"x": 320, "y": 96}},
            {"id": ids[2], "type": "transform", "label": "转换B", "config": {"operation": "filter", "rules": []}, "position": {"x": 620, "y": 208}},
            {"id": ids[3], "type": "transform", "label": "转换C", "config": {"operation": "filter", "rules": []}, "position": {"x": 320, "y": 400}},
            {"id": ids[4], "type": "constant", "label": "常量D", "config": {"fields": ["b"], "rows": [{"b": 2}]}, "position": {"x": 620, "y": 512}},
            {"id": ids[5], "type": "output", "label": "输出", "config": {"fields": []}, "position": {"x": 960, "y": 320}},
        ]
        edges = [
            {"id": f"{prefix}e1", "source": ids[0], "target": ids[1]},
            {"id": f"{prefix}e2", "source": ids[1], "target": ids[2]},
            {"id": f"{prefix}e3", "source": ids[0], "target": ids[3]},
            {"id": f"{prefix}e4", "source": ids[3], "target": ids[4]},
            {"id": f"{prefix}e5", "source": ids[2], "target": ids[5]},
            {"id": f"{prefix}e6", "source": ids[4], "target": ids[5]},
        ]
        return {"nodes": nodes, "edges": edges}

    created = api("/api/flows", "POST", {"name": "E2E C5 分组流程", "description": "", "dsl": mk_dsl()}, token=token)
    FLOW_ID = created["id"]
    # 老流程兼容：不带 groups 键
    old = api("/api/flows", "POST", {"name": "E2E C5 老流程", "description": "", "dsl": mk_dsl("o")}, token=token)
    OLD_ID = old["id"]
    created_ids = [FLOW_ID, OLD_ID]

    def dsl_of(fid: int) -> dict:
        return api(f"/api/flows/{fid}/dsl", token=token)

    def pos_of(d: dict, nid: str) -> dict:
        return next(n["position"] for n in d["nodes"] if n["id"] == nid)

    def save_wait():
        """Ctrl+S 保存（画布变更只在保存后进入 API 存储）。"""
        page.keyboard.press("Control+s")
        page.wait_for_timeout(700)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1600, "height": 1000}, permissions=["clipboard-read", "clipboard-write"])
>>>>>>> data/t_3e9cc9bb-c5
=======
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def constant_dsl(rows: list[dict]) -> dict:
    return {
        "nodes": [
            {"id": "n1", "type": "constant", "label": "常量数据", "config": {"rows": rows}},
            {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }


def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    created = api("/api/flows", "POST",
                  {"name": "E2E D2 对比流程", "description": "", "dsl": constant_dsl(
                      [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])}, token=token)
    FLOW_ID = created["id"]
    created_ids = [FLOW_ID]
    try:
        # ============ 1. 两次运行：一次改数据（改 id=2、删 id=1、增 id=3） ============
        api(f"/api/flows/{FLOW_ID}", "PUT",
            {"name": "E2E D2 对比流程", "description": "",
             "dsl": constant_dsl([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])}, token=token)
        r1 = api(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)
        check("第一次试运行输出 2 行", r1["output"]["count"] == 2)

        api(f"/api/flows/{FLOW_ID}", "PUT",
            {"name": "E2E D2 对比流程", "description": "",
             "dsl": constant_dsl([{"id": 2, "name": "b2"}, {"id": 3, "name": "c"}])}, token=token)
        r2 = api(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)
        check("第二次试运行输出 2 行", r2["output"]["count"] == 2)

        runs = api("/api/runs?flow_id=%d" % FLOW_ID, token=token)["items"]
        check("两次运行均带结果快照", len(runs) == 2 and all(r["has_snapshot"] for r in runs))

        # ============ 2. API diff：+1 / -1 / 改 1 ============
        new_id, old_id = runs[0]["id"], runs[1]["id"]
        diff = api(f"/api/runs/{new_id}/diff?against={old_id}", token=token)
        s = diff["summary"]
        check("API diff 计数正确（+1/-1/改1）",
              s["added"] == 1 and s["removed"] == 1 and s["modified"] == 1, str(s))
        check("API diff 按主键 id 配对", s["key"] == "id")
        check("API diff 返回差异行", len(diff["rows"]) == 3 and {r["state"] for r in diff["rows"]} == {"added", "removed", "modified"})

        # 空结果边界：清空数据再跑一次 → diff 全为删除
        api(f"/api/flows/{FLOW_ID}", "PUT",
            {"name": "E2E D2 对比流程", "description": "", "dsl": constant_dsl([])}, token=token)
        r3 = api(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)
        check("空结果试运行输出 0 行", r3["output"]["count"] == 0)
        runs = api("/api/runs?flow_id=%d" % FLOW_ID, token=token)["items"]
        diff2 = api(f"/api/runs/{runs[0]['id']}/diff?against={runs[1]['id']}", token=token)
        check("空结果边界：全部为删除", diff2["summary"]["removed"] == 2 and diff2["summary"]["added"] == 0, str(diff2["summary"]))

        # 制造一次失败运行（坏 SQL）→ 无快照
        bad_dsl = {
            "nodes": [
                {"id": "n1", "type": "sql_source", "label": "查库",
                 "config": {"datasource_id": 99999, "sql": "SELECT * FROM nope", "params": {}}},
                {"id": "n2", "type": "output", "label": "输出", "config": {"fields": []}},
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
        }
        api(f"/api/flows/{FLOW_ID}", "PUT",
            {"name": "E2E D2 对比流程", "description": "", "dsl": bad_dsl}, token=token)
        st, _ = api_raw(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)
        check("坏 SQL 试运行失败（400）", st == 400)
        runs = api("/api/runs?flow_id=%d" % FLOW_ID, token=token)["items"]
        check("失败运行无结果快照", runs[0]["has_snapshot"] is False and runs[0]["status"] == "error")
        st2, raw2 = api_raw(f"/api/runs/{runs[0]['id']}/diff?against={runs[1]['id']}", token=token)
        check("无快照对比降级为汇总（200）", st2 == 200 and json.loads(raw2)["summary"]["full"] is False)

        # ============ 3. 前端：调用记录 → 与上次对比 → 差异视图 ============
        # 恢复数据：让最近两次运行都有快照（空结果 → 2 行）
        api(f"/api/flows/{FLOW_ID}", "PUT",
            {"name": "E2E D2 对比流程", "description": "",
             "dsl": constant_dsl([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}])}, token=token)
        api(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)
        api(f"/api/flows/{FLOW_ID}", "PUT",
            {"name": "E2E D2 对比流程", "description": "",
             "dsl": constant_dsl([{"id": 2, "name": "b2"}, {"id": 3, "name": "c"}])}, token=token)
        api(f"/api/flows/{FLOW_ID}/debug-run", "POST", {"params": {}}, token=token)

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
>>>>>>> data/t_cd5a658a-d2-diff
=======
def main():
    token = api("/api/auth/login", "POST", {"username": "admin", "password": "admin123"})["access_token"]

    # 测试数据源（SQLite，真实表数据）
    tmp_db = os.path.join(tempfile.gettempdir(), f"datasail_e2e14_{int(time.time())}.db")
    conn = sqlite3.connect(tmp_db)
    conn.executescript(
        "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, amount REAL, city TEXT);"
        "INSERT INTO customers VALUES (1,'Alice',1200.0,'Beijing');"
        "INSERT INTO customers VALUES (2,'Bob',300.0,'Shanghai');"
        "INSERT INTO customers VALUES (3,'Carol',880.0,'Beijing');"
    )
    conn.commit()
    conn.close()
    ds_id = api("/api/datasources", "POST",
                {"name": "E2E14 演示库", "db_type": "sqlite", "options": {"path": tmp_db}}, token=token)["id"]

    # 专用测试流程：start（参数声明）→ SQL → 输出
    test_dsl = {
        "nodes": [
            {"id": "n0", "type": "start", "label": "开始", "config": {"params": [
                {"name": "city", "type": "string", "required": True, "description": "城市"},
                {"name": "min_amount", "type": "integer", "required": False, "default": 100, "description": "最小金额"},
            ]}},
            {"id": "n1", "type": "sql_source", "label": "数据查询",
             "config": {"datasource_id": ds_id,
                        "sql": "SELECT name, amount, city FROM customers WHERE city = '{{city}}' AND amount >= {{min_amount}}",
                        "params": {"city": "input.city", "min_amount": "input.min_amount"}}},
            {"id": "n2", "type": "output", "label": "输出",
             "config": {"fields": [{"field": "name", "as": "customerName"}, {"field": "amount", "as": "total"}]}},
        ],
        "edges": [{"id": "e1", "source": "n0", "target": "n1"}, {"id": "e2", "source": "n1", "target": "n2"}],
    }
    created = api("/api/flows", "POST", {"name": "E2E14 客户查询", "dsl": test_dsl}, token=token)
    FLOW_ID = created["id"]
    api(f"/api/flows/{FLOW_ID}/publish", "POST", token=token)
    raw_key = api("/api/apikeys", "POST",
                  {"name": "e2e14key", "flow_id": FLOW_ID, "rate_limit_per_minute": 60}, token=token)["key"]

    # 无参数流程（常量 → 输出）
    no_param_dsl = {
        "nodes": [
            {"id": "c1", "type": "constant", "label": "常量", "config": {
                "fields": ["name", "value"],
                "rows": [{"name": "alpha", "value": 1}, {"name": "beta", "value": 2}]}},
            {"id": "o1", "type": "output", "label": "输出", "config": {"fields": []}},
        ],
        "edges": [{"id": "e1", "source": "c1", "target": "o1"}],
    }
    np_created = api("/api/flows", "POST", {"name": "E2E14 无参流程", "dsl": no_param_dsl}, token=token)
    NP_ID = np_created["id"]
    api(f"/api/flows/{NP_ID}/publish", "POST", token=token)

    created_ids = [FLOW_ID, NP_ID]
    try:
        # ============ 1. openapi.json 结构（API Key） ============
        doc = api(f"/api/open/{FLOW_ID}/v1/openapi.json", token=raw_key)
        path = f"/api/open/{FLOW_ID}/v1"
        check("openapi 3.0 文档可获取", doc.get("openapi", "").startswith("3.0"), doc.get("openapi", ""))
        check("info 标题/版本来自流程", doc["info"]["title"].startswith("E2E14 客户查询") and doc["info"]["version"] == "v1")
        ops = doc["paths"][path]
        check("同时含 POST+GET 两个 operation", "post" in ops and "get" in ops)
        body = ops["post"]["requestBody"]["content"]["application/json"]["schema"]
        check("请求参数来自 start 节点", set(body["properties"]) == {"city", "min_amount"})
        check("必填参数标记正确", body["required"] == ["city"])
        check("默认值作为 example（导入即带示例）",
              body["properties"]["min_amount"].get("example") == 100 and body["properties"]["min_amount"].get("default") == 100)
        check("参数 description 保留", body["properties"]["city"].get("description") == "城市")
        get_params = {p["name"]: p for p in ops["get"]["parameters"]}
        check("GET 含 query 参数与分页保留参数",
              "city" in get_params and "page" in get_params and "page_size" in get_params and "format" in get_params)
        resp = ops["post"]["responses"]["200"]["content"]["application/json"]["schema"]["properties"]
        rec_props = resp["result"]["properties"]["records"]["items"]["properties"]
        check("响应 schema 来自 output 节点字段（as 别名）", set(rec_props) == {"customerName", "total"})
        schemes = doc["components"]["securitySchemes"]
        check("安全方案 Bearer + X-API-Key",
              schemes["ApiKeyBearer"]["scheme"] == "bearer" and schemes["ApiKeyHeader"]["name"] == "X-API-Key")
        check("security 声明为二选一", doc["security"] == [{"ApiKeyBearer": []}, {"ApiKeyHeader": []}])

        # ============ 2. 鉴权三态 ============
        check("登录态（JWT）可取文档", api_status(f"/api/open/{FLOW_ID}/v1/openapi.json", token=token) == 200)
        check("无凭证 401", api_status(f"/api/open/{FLOW_ID}/v1/openapi.json") == 401)
        check("错误 Key 401", api_status(f"/api/open/{FLOW_ID}/v1/openapi.json", token="ds_live_bad_key") == 401)

        # ============ 3. 登录态真实调用开放端口 ============
        r = api(f"/api/open/{FLOW_ID}/v1", "POST", {"city": "Beijing", "min_amount": 500}, token=token)
        check("登录态 POST 真实调用成功", r["result"]["count"] == 2, str(r["result"]["count"]))
        check("响应字段走 output 别名", r["result"]["records"][0]["customerName"] == "Alice")
        check("meta 含耗时", isinstance(r["meta"].get("duration_ms"), int))
        r2 = api(f"/api/open/{FLOW_ID}/v1?city=Beijing&min_amount=1200", "GET", token=token)
        check("登录态 GET 调用成功", r2["result"]["count"] == 1, str(r2["result"]["count"]))
        check("API Key 调用仍正常", api(f"/api/open/{FLOW_ID}/v1", "POST",
                                        {"city": "Beijing", "min_amount": 100}, token=raw_key)["result"]["count"] == 2)
        runs = api(f"/api/runs?flow_id={FLOW_ID}&source=open&limit=10", token=token)
        check("调用历史记录（source=open）", runs["total"] >= 3, f"total={runs['total']}")
        check("登录态调用记录 api_key_id 为空",
              any(it["api_key_id"] is None and it["status"] == "ok" for it in runs["items"]))

        # ============ 4. 无参数流程 ============
        # 注：raw_key 绑定在 FLOW_ID 上，无参流程用登录态调（作用域 Key 越权 403 已有单测覆盖）
        np_doc = api(f"/api/open/{NP_ID}/v1/openapi.json", token=token)
        np_ops = np_doc["paths"][f"/api/open/{NP_ID}/v1"]
        check("无参流程文档无 requestBody", "requestBody" not in np_ops["post"])
        check("无参流程 GET 只剩分页保留参数",
              {p["name"] for p in np_ops["get"]["parameters"]} == {"page", "page_size", "format"})
        np_r = api(f"/api/open/{NP_ID}/v1", "POST", {}, token=token)
        check("无参流程直接调用成功", np_r["result"]["count"] == 2, str(np_r["result"]["count"]))
        np_g = api(f"/api/open/{NP_ID}/v1", "GET", token=token)
        check("无参流程 GET 调用成功", np_g["result"]["records"][0]["name"] == "alpha")

        # ============ 5. 前端调试台 ============
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900},
                                      permissions=["clipboard-read", "clipboard-write"])
>>>>>>> data/t_dfeae908-d1-openapi
            page = ctx.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))

<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
            # 登录
>>>>>>> data/t_7bbfc16d-ui-a1-patch
=======
            # 登录
>>>>>>> data/t_3e9cc9bb-c5
=======
>>>>>>> data/t_cd5a658a-d2-diff
=======
>>>>>>> data/t_dfeae908-d1-openapi
            page.goto(BASE + "/#/login")
            page.wait_for_selector("input[type=password]", timeout=10000)
            page.fill("input:not([type=password])", "admin")
            page.fill("input[type=password]", "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)

<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)

            # 试运行（默认运行功能区）
            page.click("button:has-text('试运行')")
            page.wait_for_selector("text=试运行结果", timeout=15000)

            # 截断提示
            hint = page.locator("text=仅显示前 8 列 · 前 20 行（共 500 行 13 列）")
            check("显示截断提示（8 列 × 20 行，共 500 行 13 列）", hint.count() > 0)

            # 默认只渲染 8 列 × 20 行
            th_count = page.locator("table.tbl thead th").count()
            td_count = page.locator("table.tbl tbody td").count()
            check("默认表头 8 列", th_count == 8, str(th_count))
            check("默认 20 行数据", td_count == 160, str(td_count))

            # 单元格 title 悬浮完整值（note 列第 1 行：完整长文本）
            title = page.locator("table.tbl tbody tr").first.locator("td").nth(5).get_attribute("title")
            check("单元格 title 含完整长文本", bool(title) and "备注内容第1行" in title and len(title) > 30,
                  f"len={len(title) if title else 0}")

            # 查看全部 → 全列 + 分段加载
            page.click("button:has-text('查看全部')")
            page.wait_for_selector("text=已展开全部 13 列 · 已加载 200 / 500 行", timeout=8000)
            check("展开后提示 13 列 · 200/500 行", page.locator("text=已展开全部 13 列 · 已加载 200 / 500 行").count() > 0)
            check("展开后表头全 13 列", page.locator("table.tbl thead th").count() == 13,
                  str(page.locator("table.tbl thead th").count()))
            # 引号字段的 title 原样保留（quoted 列在 8 列截断之外，需展开后可见）
            q = page.locator("table.tbl tbody tr").first.locator("td").nth(12).get_attribute("title")
            check("引号字段 title 保留原值", q == '值带引号"1', str(q))
            more_btn = page.locator("button:has-text('加载更多')")
            check("分段加载按钮出现", more_btn.count() == 1 and "已显示 200 / 500 行" in more_btn.inner_text())

            # 加载更多 → 400 → 500 → 按钮消失
            more_btn.click()
            page.wait_for_selector("button:has-text('已显示 400 / 500 行')", timeout=8000)
            check("加载更多后 400/500", page.locator("button:has-text('已显示 400 / 500 行')").count() > 0)
            page.click("button:has-text('已显示 400 / 500 行')")
            page.wait_for_selector("text=已加载 500 / 500 行", timeout=8000)
            check("全部加载后 500/500", page.locator("text=已加载 500 / 500 行").count() > 0)
            check("全部加载后按钮消失", page.locator("button:has-text('加载更多')").count() == 0)

            # 收起 → 回到预览
            page.click("button:has-text('收起')")
            page.wait_for_selector("text=仅显示前 8 列 · 前 20 行（共 500 行 13 列）", timeout=8000)
            check("收起后回到截断预览", page.locator("text=仅显示前 8 列 · 前 20 行（共 500 行 13 列）").count() > 0)

            # 节点中间输出预览截断提示
            page.locator("details summary", has_text="数据查询").click()
            check("节点预览显示 仅预览前 15 条", page.locator("text=仅预览前 15 条（共 500 条）").count() > 0)

            # ============ 3. 导出 CSV ============
            csv_path = os.path.join(tempfile.gettempdir(), "datasail_e2e14_out.csv")
            with page.expect_download() as dl:
                page.click("button:has-text('导出 CSV')")
            dl.value.save_as(csv_path)
            with open(csv_path, "rb") as f:
                raw = f.read().decode("utf-8")  # 保留 BOM 以便断言
            lines = raw.split("\r\n")
            check("CSV 带 BOM 且 501 行（表头+500）", raw.startswith("\ufeff") and len(lines) == 501, f"{len(lines)}")
            check("CSV 表头 13 字段", len(lines[0].split(",")) == 13, lines[0][:80])
            check("CSV 含逗号字段引号转义", any('"地址1, 单元1"' in ln for ln in lines[:2]),
                  lines[1][:100])
            check("CSV 含引号字段双引号转义", any('"值带引号""1"' in ln for ln in lines[:2]),
                  lines[1][-60:])
            check("CSV 最后一行是第 500 行", lines[500].startswith("500,"), lines[500][:60])

            # ============ 4. 导出 JSON ============
            json_path = os.path.join(tempfile.gettempdir(), "datasail_e2e14_out.json")
            with page.expect_download() as dl:
                page.click("button:has-text('导出 JSON')")
            dl.value.save_as(json_path)
            with open(json_path, "r", encoding="utf-8") as f:
                rows = json.load(f)
            check("JSON 完整 500 条记录", len(rows) == 500, str(len(rows)))
            check("JSON 记录含 13 字段", len(rows[0]) == 13 and rows[0]["id"] == 1 and rows[0]["quoted"] == '值带引号"1',
                  str(rows[0].get("quoted"))[:40])
=======
            # 数据源页：卡片 + 编辑按钮
            page.goto(BASE + "/#/datasources")
            page.wait_for_selector("text=E2E14 演示库", timeout=10000)
            check("数据源卡片展示", page.locator("text=E2E14 演示库").count() >= 1)
            card = page.locator(".card", has_text="E2E14 演示库")
            check("卡片上有「编辑」按钮", card.locator("button:has-text('编辑')").count() == 1)
            check("卡片上有「测试连接」和「删除」", card.locator("button:has-text('测试连接')").count() == 1
                  and card.locator("button:has-text('删除')").count() == 1)

            # 打开编辑弹窗
            card.locator("button:has-text('编辑')").click()
            page.wait_for_selector("text=编辑数据源", timeout=8000)
            check("编辑弹窗标题含数据源名", page.locator("text=编辑数据源「E2E14 演示库」").count() >= 1)
            name_val = page.input_value('input[placeholder="名称（必填）"]')
            check("表单预填名称", name_val == "E2E14 演示库", name_val)
            host_val = page.input_value('input[placeholder="主机"]')
            check("表单预填主机/端口", host_val == "10.0.0.9"
                  and page.input_value('input[placeholder="端口"]') == "5432", host_val)
            check("编辑模式密码留空提示", page.locator('input[placeholder="密码（留空则保持原密码不变）"]').count() == 1)
            check("编辑模式有留空说明文案", page.locator("text=修改连接信息后").count() >= 1)

            # 改名保存 → 提示引用流程
            page.fill('input[placeholder="名称（必填）"]', "E2E14 演示库-改")
            page.click("button[type=submit]")
            page.wait_for_selector("text=已保存", timeout=8000)
            check("保存后提示引用该数据源的流程", page.locator("text=E2E14 引用流程").count() >= 1)
            check("提示文案含流程引用说明", page.locator("text=被 1 个流程引用").count() >= 1)

            # 弹窗关闭、卡片更新
            page.wait_for_selector("text=编辑数据源", state="detached", timeout=8000)
            check("保存后弹窗关闭", page.locator("text=编辑数据源").count() == 0)
            check("卡片展示更新后的名称", page.locator("text=E2E14 演示库-改").count() >= 1)

            # 再次打开编辑：新名称已生效
            page.locator(".card", has_text="E2E14 演示库-改").locator("button:has-text('编辑')").click()
            page.wait_for_selector("text=编辑数据源", timeout=8000)
            check("二次编辑预填新名称", page.input_value('input[placeholder="名称（必填）"]') == "E2E14 演示库-改")
            page.keyboard.press("Escape")
            page.wait_for_selector("text=编辑数据源", state="detached", timeout=8000)

            # 新增入口仍在
            check("「新增数据源」按钮可用", page.locator("button:has-text('新增数据源')").count() == 1)
>>>>>>> data/t_7bbfc16d-ui-a1-patch
=======
            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)

            # 打开调用记录
            page.click("text=调用记录")
            page.wait_for_selector("text=最近 50 次", timeout=10000)
            check("调用记录弹窗打开", page.locator("text=最近 50 次").count() > 0)

            # 最新一条运行（2 行数据）有「与上次对比」按钮
            rows = page.locator("tbody tr")
            check("调用记录表格有行", rows.count() >= 2)
            btn = rows.first.locator("button:has-text('与上次对比')")
            check("最新运行行有「与上次对比」按钮", btn.count() == 1)

            # 点击 → 差异视图（等数据加载完成：按主键配对提示仅在拿到结果后渲染）
            btn.click()
            page.wait_for_selector("text=结果对比", timeout=10000)
            page.wait_for_selector("text=按主键 id 配对", timeout=10000)
            check("差异弹窗打开", page.locator("text=结果对比").count() > 0)
            check("汇总 +1", page.locator("text=+1").count() > 0)
            check("汇总 -1", page.locator("text=-1").count() > 0)
            check("汇总 改 1", page.locator("text=改 1").count() > 0)
            check("按主键配对提示", page.locator("text=按主键 id 配对").count() > 0)
            check("新增/删除/修改徽标齐全",
                  page.locator("text=新增").count() > 0 and page.locator("text=删除").count() > 0
                  and page.locator("text=修改").count() > 0)
            # 修改行：旧值 → 新值 同格显示（b → b2；DOM 文本为 b→b2 无空格）
            check("修改行显示旧值→新值", page.locator("text=b→b2").count() >= 1)

            # 默认「仅显示变化行」：差异表内 3 行变化全显示（限定在差异弹窗内统计）
            diff_modal = page.locator("div.fixed.inset-0", has_text="结果对比")
            diff_rows = diff_modal.locator("tbody tr")
            check("差异表默认只显示变化行（3 行）", diff_rows.count() == 3)

            # 关闭弹窗
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            check("差异弹窗可关闭", page.locator("text=结果对比").count() == 0)

            # 失败运行显示「无快照」（最近 5 条里含坏 SQL 那次失败运行）
            page.reload()
            page.wait_for_selector(".react-flow", timeout=15000)
            page.click("text=调用记录")
            page.wait_for_selector("text=最近 50 次", timeout=10000)
            page.wait_for_timeout(500)
            check("失败运行行显示「无快照」", page.locator("text=无快照").count() >= 1)
>>>>>>> data/t_cd5a658a-d2-diff

            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()
<<<<<<< HEAD
<<<<<<< HEAD

        for f in (tmp_db, csv_path, json_path):
            try:
                os.remove(f)
            except OSError:
                pass
    finally:
=======
    finally:
        # 清理：删除测试流程 + 数据源
>>>>>>> data/t_7bbfc16d-ui-a1-patch
=======
            # ============ 1. 打开流程：画布渲染 + 无分组 ============
            page.goto(f"{BASE}/#/flows/{FLOW_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1200)
            check("画布渲染 6 个节点", page.locator(".react-flow__node").count() == 6,
                  str(page.locator(".react-flow__node").count()))
            check("初始无分组标题条", page.locator("text=数据准备区").count() == 0)

            # ============ 2. 框选 3 个节点 → 创建分组 ============
            # 用节点实际包围盒算出框选矩形（框住 n2/n3/n4：常量A/转换B/转换C）
            boxes = {}
            for nid in ["n2", "n3", "n4"]:
                bb = page.locator(f'.react-flow__node[data-id="{nid}"]').bounding_box()
                boxes[nid] = bb
            xs = [boxes[k]["x"] for k in boxes]
            ys = [boxes[k]["y"] for k in boxes]
            pane = page.locator(".react-flow__pane").bounding_box()
            sx = max(min(xs) - 30, pane["x"] + 5)
            sy = max(min(ys) - 30, pane["y"] + 5)
            ex = min(max(xs) + max(boxes[k]["width"] for k in boxes) + 30, pane["x"] + pane["width"] - 5)
            ey = min(max(ys) + max(boxes[k]["height"] for k in boxes) + 30, pane["y"] + pane["height"] - 5)
            page.mouse.move(sx, sy)
            page.mouse.down()
            page.mouse.move(ex, ey, steps=12)
            page.mouse.up()
            page.wait_for_timeout(400)
            sel_count = page.locator(".react-flow__node.selected").count()
            check("框选后 3 个节点处于选中态", sel_count == 3, str(sel_count))

            # 编辑功能区 → 创建分组 → 弹窗命名/选色
            page.click("text=编辑")
            page.wait_for_timeout(300)
            page.click("button:has-text('创建分组')")
            page.wait_for_selector("text=创建分组", timeout=5000)
            page.fill("input[placeholder*='分组名称']", "数据准备区")
            page.click("button[title='#10b981']")  # 绿色
            page.click("div.fixed.inset-0 button:text-is('创建')")
            page.wait_for_timeout(500)
            page.keyboard.press("Control+s")  # 保存后再核对 DSL
            page.wait_for_timeout(700)
            d = dsl_of(FLOW_ID)
            gs = d.get("groups", [])
            check("DSL 已写入分组", len(gs) == 1 and gs[0]["label"] == "数据准备区", json.dumps(gs, ensure_ascii=False)[:120])
            check("分组包含框选的 3 个节点", sorted(gs[0]["node_ids"]) == ["n2", "n3", "n4"] if gs else False)
            check("分组颜色为所选绿色", gs and gs[0]["color"] == "#10b981")
            check("画布出现分组标题条", page.locator("text=数据准备区").count() >= 1)

            # ============ 3. 分组随保存持久化（Ctrl+S）+ 重载仍在 ============
            page.keyboard.press("Control+s")
            page.wait_for_timeout(800)
            check("保存后分组仍在 DSL", len(dsl_of(FLOW_ID).get("groups", [])) == 1)
            page.reload()
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1000)
            check("重载后分组标题条恢复", page.locator("text=数据准备区").count() >= 1)
            check("重载后节点数仍为 6", page.locator(".react-flow__node").count() == 6)

            # ============ 4. 重命名 / 改色 ============
            page.click("button[title*='重命名 / 改色']")
            page.wait_for_selector("text=编辑分组", timeout=5000)
            page.fill("input[placeholder*='分组名称']", "清洗区")
            page.click("button[title='#f59e0b']")  # 橙色
            page.click("div.fixed.inset-0 button:text-is('保存')")
            page.wait_for_timeout(500)
            page.keyboard.press("Control+s")
            page.wait_for_timeout(700)
            d = dsl_of(FLOW_ID)
            check("重命名生效", d["groups"][0]["label"] == "清洗区", d["groups"][0]["label"])
            check("改色生效", d["groups"][0]["color"] == "#f59e0b")
            check("画布标题条已更新", page.locator("text=清洗区").count() >= 1)

            # ============ 5. 折叠 / 展开 ============
            page.click("button[title='折叠分组（成员节点隐藏）']")
            page.wait_for_timeout(500)
            hidden_gone = all(page.locator(f'.react-flow__node[data-id="{nid}"]').count() == 0 for nid in ["n2", "n3", "n4"])
            check("折叠后成员节点隐藏", hidden_gone)
            check("折叠后分组只剩标题条", page.locator("text=清洗区").count() >= 1)
            page.keyboard.press("Control+s")
            page.wait_for_timeout(700)
            check("折叠状态写入 DSL", dsl_of(FLOW_ID)["groups"][0].get("collapsed") is True)
            check("折叠后非成员节点仍在", page.locator('.react-flow__node[data-id="n1"]').count() == 1)
            page.click("button[title='展开分组']")
            page.wait_for_timeout(500)
            check("展开后成员节点恢复", all(page.locator(f'.react-flow__node[data-id="{nid}"]').count() == 1 for nid in ["n2", "n3", "n4"]))
            save_wait()
            check("展开状态写回 DSL", dsl_of(FLOW_ID)["groups"][0].get("collapsed") is False)

            # ============ 6. 组内整体移动（拖 n3，n2/n4 同步平移） ============
            before = {nid: pos_of(dsl_of(FLOW_ID), nid) for nid in ["n2", "n3", "n4"]}
            bb3 = page.locator('.react-flow__node[data-id="n3"]').bounding_box()
            page.mouse.move(bb3["x"] + bb3["width"] / 2, bb3["y"] + bb3["height"] / 2)
            page.mouse.down()
            page.mouse.move(bb3["x"] + bb3["width"] / 2 + 96, bb3["y"] + bb3["height"] / 2 + 64, steps=10)
            page.mouse.up()
            page.wait_for_timeout(600)
            save_wait()
            after = {nid: pos_of(dsl_of(FLOW_ID), nid) for nid in ["n2", "n3", "n4"]}
            moved_all = all(after[nid] != before[nid] for nid in ["n2", "n3", "n4"])
            dxs = [after[nid]["x"] - before[nid]["x"] for nid in ["n2", "n3", "n4"]]
            dys = [after[nid]["y"] - before[nid]["y"] for nid in ["n2", "n3", "n4"]]
            consistent = moved_all and max(dxs) - min(dxs) <= 16 and len(set(dys)) == 1
            check("组内拖动任意节点 → 整组偏移同步", consistent,
                  json.dumps({k: [before[k], after[k]] for k in before}, ensure_ascii=False)[:160])

            # ============ 7. 对齐（Cmd 多选 3 节点 → 左对齐） ============
            page.mouse.click(pane["x"] + pane["width"] / 2, pane["y"] + 40)  # 空白处取消选择
            page.wait_for_timeout(300)
            bb2 = page.locator('.react-flow__node[data-id="n2"]').bounding_box()
            page.mouse.click(bb2["x"] + bb2["width"] / 2, bb2["y"] + bb2["height"] / 2)
            for nid in ["n5", "n3"]:
                bb = page.locator(f'.react-flow__node[data-id="{nid}"]').bounding_box()
                page.keyboard.down("Meta")
                page.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
                page.keyboard.up("Meta")
            page.wait_for_timeout(300)
            page.click("text=编辑")
            page.wait_for_timeout(200)
            page.click("button:has-text('对齐')")
            page.wait_for_selector("text=左对齐", timeout=5000)
            page.click("text=左对齐")
            page.wait_for_timeout(500)
            save_wait()
            d = dsl_of(FLOW_ID)
            xs_after = {nid: pos_of(d, nid)["x"] for nid in ["n2", "n5", "n3"]}
            check("左对齐后 3 节点 x 相同", len(set(xs_after.values())) == 1, json.dumps(xs_after))

            # ============ 8. 组内自动布局（点分组标题选中 → 组内整理） ============
            page.click("text=清洗区")
            page.wait_for_timeout(300)
            before_lay = {nid: pos_of(dsl_of(FLOW_ID), nid) for nid in ["n2", "n3", "n4"]}
            page.click("text=编辑")
            page.wait_for_timeout(200)
            page.click("button:has-text('组内整理')")
            page.wait_for_timeout(600)
            save_wait()
            after_lay = {nid: pos_of(dsl_of(FLOW_ID), nid) for nid in ["n2", "n3", "n4"]}
            moved = any(after_lay[nid] != before_lay[nid] for nid in ["n2", "n3", "n4"])
            check("组内整理重排了成员节点", moved)
            # 子图重排后组内无重叠（用尺寸估算）
            sizes = {"constant": (190, 110), "transform": (200, 100), "output": (190, 76), "start": (190, 76)}
            rects = []
            for nid in ["n2", "n3", "n4"]:
                w, h = sizes.get(next(n["type"] for n in dsl_of(FLOW_ID)["nodes"] if n["id"] == nid), (200, 100))
                p = after_lay[nid]
                rects.append((p["x"], p["y"], p["x"] + w, p["y"] + h))
            overlap = any(
                a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
                for i, a in enumerate(rects) for b in rects[i + 1:]
            )
            check("组内整理后零重叠", not overlap)

            # ============ 9. 批量复制（Cmd 多选 n1+n2 → Ctrl+C/V：新 id + 连线重映射） ============
            page.mouse.click(pane["x"] + pane["width"] / 2, pane["y"] + 40)
            page.wait_for_timeout(300)
            for i, nid in enumerate(["n1", "n2"]):
                bb = page.locator(f'.react-flow__node[data-id="{nid}"]').bounding_box()
                if i > 0:
                    page.keyboard.down("Meta")
                page.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
                if i > 0:
                    page.keyboard.up("Meta")
            # 连上 n1→n2 的边也一并选中（复制时连线重映射需要）
            eb = page.locator('.react-flow__edge[data-id="e1"]').bounding_box()
            if eb:
                page.keyboard.down("Meta")
                page.mouse.click(eb["x"] + eb["width"] / 2, eb["y"] + eb["height"] / 2)
                page.keyboard.up("Meta")
            page.wait_for_timeout(200)
            page.keyboard.press("Control+c")
            page.wait_for_timeout(300)
            page.keyboard.press("Control+v")
            page.wait_for_timeout(600)
            save_wait()
            d = dsl_of(FLOW_ID)
            check("复制后节点数 +2", len(d["nodes"]) == 8, str(len(d["nodes"])))
            # 新节点 id 不含旧 id（deep clone + 新 id）
            new_ids = [n["id"] for n in d["nodes"] if n["id"] not in ("n1", "n2", "n3", "n4", "n5", "n6")]
            check("副本使用新 id", len(new_ids) == 2, str(new_ids))
            # 复制出来的节点不自动进分组（分组只含原 3 节点）
            check("副本未混入原分组", sorted(d["groups"][0]["node_ids"]) == ["n2", "n3", "n4"])
            # 副本连线重映射：新节点都有入边（n1 副本是源）
            edges_ok = any(e["source"] in new_ids for e in d["edges"]) and any(e["target"] in new_ids for e in d["edges"])
            check("副本连线重映射", edges_ok)

            # ============ 10. 批量删除（Cmd 多选 n3 + 副本 → 分组剪枝） ============
            page.mouse.click(pane["x"] + pane["width"] / 2, pane["y"] + 40)
            page.wait_for_timeout(300)
            for i, nid in enumerate(["n3"] + new_ids[:1]):
                bb = page.locator(f'.react-flow__node[data-id="{nid}"]').bounding_box()
                if i > 0:
                    page.keyboard.down("Meta")
                page.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
                if i > 0:
                    page.keyboard.up("Meta")
            page.keyboard.press("Delete")
            page.wait_for_timeout(600)
            save_wait()
            d = dsl_of(FLOW_ID)
            check("删除后节点数 -2", len(d["nodes"]) == 6, str(len(d["nodes"])))
            check("分组剪枝：移除被删成员", d["groups"][0]["node_ids"] == ["n2", "n4"],
                  json.dumps(d["groups"][0]["node_ids"]))

            # ============ 11. undo / redo 覆盖分组操作 ============
            page.keyboard.press("Control+z")
            page.wait_for_timeout(500)
            save_wait()
            d = dsl_of(FLOW_ID)
            check("Undo 恢复被删节点", len(d["nodes"]) == 8, str(len(d["nodes"])))
            check("Undo 恢复分组剪枝前状态", sorted(d["groups"][0]["node_ids"]) == ["n2", "n3", "n4"],
                  json.dumps(d["groups"][0]["node_ids"]))
            page.keyboard.press("Control+Shift+z")
            page.wait_for_timeout(500)
            save_wait()
            d = dsl_of(FLOW_ID)
            check("Redo 重新删除", len(d["nodes"]) == 6, str(len(d["nodes"])))
            check("Redo 分组再次剪枝", d["groups"][0]["node_ids"] == ["n2", "n4"])

            # ============ 12. 老流程打开无异常 ============
            page.goto(f"{BASE}/#/flows/{OLD_ID}")
            page.wait_for_selector(".react-flow", timeout=15000)
            page.wait_for_timeout(1000)
            check("老流程（无 groups）画布正常渲染", page.locator(".react-flow__node").count() == 6,
                  str(page.locator(".react-flow__node").count()))
            check("老流程无分组标题条", page.locator("text=清洗区").count() == 0)

            real_errors = [e for e in console_errors if "favicon" not in e.lower()]
            check("全程无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()

        # ============ 13. 后端校验兜底：坏分组引用 → 422 ============
        bad = mk_dsl()
        bad["groups"] = [{"id": "gx", "label": "坏", "color": "#ef4444", "node_ids": ["ghost"]}]
        try:
            api("/api/flows", "POST", {"name": "坏分组", "description": "", "dsl": bad}, token=token)
            check("坏分组引用被后端拦截", False)
        except urllib.error.HTTPError as e:
            check("坏分组引用被后端拦截", e.code == 422, f"HTTP {e.code}")

    finally:
        # 清理：删除测试流程
>>>>>>> data/t_3e9cc9bb-c5
=======
    finally:
>>>>>>> data/t_cd5a658a-d2-diff
=======
            # API Key 页：顶部「打开调试台」
            page.goto(BASE + "/#/apikeys")
            page.wait_for_selector("text=API Key", timeout=10000)
            check("API Key 页有「打开调试台」按钮", page.locator("button:has-text('打开调试台')").count() > 0)
            check("Key 行有「调试」按钮", page.locator("button:has-text('调试')").count() >= 1)

            page.click("button:has-text('打开调试台')")
            page.wait_for_selector("text=在线调试台", timeout=10000)
            # 抽屉面板作用域（避免点到页面上的其他 Select，如建 Key 表单）
            drawer = page.locator(".ds-modal-in")
            page.wait_for_timeout(600)
            check("抽屉标题渲染", page.locator("text=在线调试台").count() > 0)
            check("调用历史区渲染", page.locator("text=调用历史").count() > 0)

            # 选择 E2E14 客户查询流程（列表按 id 倒序，默认可能是无参流程）
            flow_sel = drawer.locator("[data-testid=ds-select]").first
            cur = flow_sel.inner_text()
            if "客户查询" not in cur:
                flow_sel.click()
                page.wait_for_timeout(300)
                page.locator("button:has-text('E2E14 客户查询')").first.click()
                page.wait_for_timeout(800)
            check("流程已选 E2E14 客户查询", "客户查询" in drawer.locator("[data-testid=ds-select]").first.inner_text())

            # 参数表单出现（schema 驱动，默认值预填）
            check("参数表单由 schema 驱动（city）", drawer.locator("text=city").count() > 0)
            check("默认值预填（min_amount=100）", drawer.locator("input[value='100']").count() > 0)

            # 填参数 → 调用
            city_input = drawer.locator("input[placeholder='城市']")
            if city_input.count() > 0:
                city_input.fill("Beijing")
            else:  # placeholder 兜底（description 为空时用参数名）
                drawer.locator("input[placeholder='city']").fill("Beijing")
            drawer.locator("input[value='100']").fill("500")
            drawer.get_by_role("button", name="▶ 调用").click()
            page.wait_for_selector("text=HTTP 200", timeout=15000)
            check("调试台真实调用成功（HTTP 200）", page.locator("text=HTTP 200").count() > 0)
            check("显示耗时", page.locator("text=耗时").count() > 0)
            check("显示行数", page.locator("text=行数").count() > 0)
            check("响应 JSON 渲染", page.locator("text=customerName").count() > 0)

            # 复制 curl
            drawer.get_by_role("button", name="复制 curl").click()
            page.wait_for_timeout(300)
            clipped = page.evaluate("navigator.clipboard.readText()")
            check("复制 curl 成功且含鉴权头", "curl" in clipped and "Authorization" in clipped and str(FLOW_ID) in clipped,
                  clipped[:100])

            # 查看 OpenAPI 文档
            drawer.get_by_role("button", name="查看 OpenAPI 文档").click()
            page.wait_for_timeout(400)
            check("抽屉内可查看 openapi.json", page.locator("text=openapi.json").count() > 0)

            # 错误调用（空参数 → 400 执行错误）
            drawer.locator("input[placeholder='城市']").fill("")
            drawer.get_by_role("button", name="▶ 调用").click()
            page.wait_for_selector("text=HTTP 400", timeout=15000)
            check("缺必填参数显示 HTTP 400 + 错误信息", page.locator("text=HTTP 400").count() > 0)

            real_errors = [
                e
                for e in console_errors
                if "favicon" not in e.lower()
                and not re.search(r"Failed to load resource.*status of (4\d\d|429)", e)
            ]
            check("页面无 JS 错误", len(real_errors) == 0, "; ".join(real_errors[:3]))
            browser.close()
    finally:
>>>>>>> data/t_dfeae908-d1-openapi
        for fid in created_ids:
            try:
                api(f"/api/flows/{fid}", "DELETE", token=token)
            except Exception:
                pass
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        try:
<<<<<<< HEAD
            api(f"/api/datasources/{ds_id}", "DELETE", token=token)
=======
            api(f"/api/datasources/{DS_ID}", "DELETE", token=token)
>>>>>>> data/t_7bbfc16d-ui-a1-patch
        except Exception:
            pass
=======
>>>>>>> data/t_cd5a658a-d2-diff
=======
        try:
            api(f"/api/datasources/{ds_id}", "DELETE", token=token)
        except Exception:
            pass
>>>>>>> data/t_dfeae908-d1-openapi

    print(f"\n结果: {len(passed)} 通过, {len(failed)} 失败")
    if failed:
        print("失败项:", "; ".join(failed))
        sys.exit(1)
<<<<<<< HEAD
<<<<<<< HEAD
=======

    print(f"\n结果：{len(passed)} 通过 / {len(failed)} 失败")
    if failed:
        print("失败项：")
        for f in failed:
            print("  - " + f)
    sys.exit(1 if failed else 0)
>>>>>>> data/t_3e9cc9bb-c5
=======
    flow = api("/api/flows", "POST", {"name": "E2E14 审计流程", "dsl": flow_dsl}, token=token)
    FLOW_ID = flow["id"]
    api(f"/api/flows/{FLOW_ID}", "PUT", {"name": "E2E14 审计流程v2", "dsl": flow_dsl}, token=token)
    api(f"/api/flows/{FLOW_ID}/publish", "POST", token=token)
    key = api("/api/apikeys", "POST", {"name": "E2E14 Key", "flow_id": FLOW_ID, "rate_limit_per_minute": 60}, token=token)
    KEY_ID = key["id"]
    KEY_RAW = key["key"]
    api(f"/api/apikeys/{KEY_ID}?enabled=false", "PATCH", token=token)
    sched = api("/api/schedules", "POST", {
        "name": "E2E14 定时", "flow_id": FLOW_ID, "version": "v1", "cron": "0 9 * * *",
        "params": {"secret": "sched-e2e14-S3cret"}, "enabled": True}, token=token)
    SID = sched["id"]
    api(f"/api/schedules/{SID}", "PATCH", {"enabled": False}, token=token)
    alice = api("/api/users", "POST", {"username": "alice14", "password": "alice-pass-1", "is_admin": False}, token=token)
    ALICE_ID = alice["id"]
    api(f"/api/users/{ALICE_ID}", "PATCH", {"password": "alice-pass-2", "is_active": False}, token=token)

    try:
        # ============ 1. 登录 / 登出 / 登录失败 ============
        logs = audit(token, resource="auth")["items"]
        check("登录成功留痕", any(i["action"] == "login" and i["username"] == "admin" for i in logs))
        api_status("/api/auth/login", "POST", {"username": "admin", "password": "wrong-e2e14-pw"})
        api_status("/api/auth/login", "POST", {"username": "ghost14", "password": "nope-nope"})
        logs = audit(token, action="login_failed")["items"]
        check("登录失败留痕（错误密码）", any(i["detail"].get("username") == "admin" and i["detail"].get("reason") == "bad_credentials" for i in logs))
        ghost = [i for i in logs if i["detail"].get("username") == "ghost14"]
        check("不存在的用户登录失败留痕且 user_id 为空", len(ghost) == 1 and ghost[0]["user_id"] is None)
        api_status("/api/auth/logout", "POST", token=token)
        logs = audit(token, action="logout")["items"]
        check("登出留痕", len(logs) >= 1 and logs[0]["username"] == "admin")
        blob = json.dumps(logs, ensure_ascii=False)
        check("登录失败日志不含密码明文", "wrong-e2e14-pw" not in blob and "nope-nope" not in blob)

        # ============ 2. 数据源 ============
        logs = audit(token, resource="datasource")["items"]
        check("数据源创建留痕", logs[0]["action"] == "create" and logs[0]["detail"]["name"] == "E2E14 审计库")
        check("数据源审计不含密码", "ds-e2e14-S3cret" not in json.dumps(logs, ensure_ascii=False))

        # ============ 3. 流程 建/改/发 ============
        logs = audit(token, resource="flow")["items"]
        actions = {i["action"] for i in logs}
        check("流程创建留痕", "create" in actions)
        check("流程编辑留痕（新名）", any(i["action"] == "update" and i["detail"]["name"] == "E2E14 审计流程v2" for i in logs))
        check("流程发布留痕（v1）", any(i["action"] == "publish" and i["detail"]["version"] == "v1" for i in logs))

        # ============ 4. API Key ============
        logs = audit(token, resource="api_key")["items"]
        check("API Key 创建/禁用留痕", [i["action"] for i in logs] == ["disable", "create"])
        check("API Key 明文不落审计", KEY_RAW not in json.dumps(logs, ensure_ascii=False))

        # ============ 5. 定时任务 ============
        logs = audit(token, resource="schedule")["items"]
        sched_create = next(i for i in logs if i["action"] == "create")
        sched_update = next(i for i in logs if i["action"] == "update")
        check("定时任务创建留痕（含 cron）", sched_create["detail"]["cron"] == "0 9 * * *")
        check("定时任务参数值不落审计", "sched-e2e14-S3cret" not in json.dumps(logs, ensure_ascii=False))
        check("定时任务变更留痕（字段名）", sched_update["detail"]["changed"] == ["enabled"])

        # ============ 6. 用户管理 ============
        logs = audit(token, resource="user")["items"]
        user_create = next(i for i in logs if i["action"] == "create")
        user_update = next(i for i in logs if i["action"] == "update")
        check("用户创建留痕", user_create["detail"]["username"] == "alice14")
        check("用户变更留痕（字段名）", user_update["detail"]["changed"] == ["password", "is_active"])
        blob = json.dumps(logs, ensure_ascii=False)
        check("用户密码不落审计", "alice-pass-1" not in blob and "alice-pass-2" not in blob)

        # ============ 7. 管理员筛选 / 分页 / 权限 ============
        p = audit(token, action="publish", resource="flow")
        check("按操作+资源筛选", len(p["items"]) == 1 and p["items"][0]["detail"]["version"] == "v1")
        p1 = audit(token, page=1, page_size=2)
        p2 = audit(token, page=2, page_size=2)
        check("分页返回 total", p1["total"] == p2["total"] and len(p1["items"]) == 2)
        check("分页不重叠且倒序", not ({i["id"] for i in p1["items"]} & {i["id"] for i in p2["items"]})
              and p1["items"][0]["id"] > p1["items"][1]["id"])

        check("禁用用户登录被拒（403）",
              api_status("/api/auth/login", "POST", {"username": "alice14", "password": "alice-pass-2"}) == 403)
        # 改回启用再登录
        api(f"/api/users/{ALICE_ID}", "PATCH", {"is_active": True}, token=token)
        t2 = api("/api/auth/login", "POST", {"username": "alice14", "password": "alice-pass-2"})["access_token"]
        check("普通用户访问审计接口 → 403", api_status("/api/admin/audit-logs", token=t2) == 403)
        check("未登录访问审计接口 → 401", api_status("/api/admin/audit-logs") == 401)
        # alice 登录后才有自己的留痕，此时按用户名筛选
        by_user = audit(token, user="alice14")["items"]
        check("按用户名筛选", by_user and all(i["username"] == "alice14" for i in by_user))

        # ============ 8. 删除留痕 ============
        api_status(f"/api/apikeys/{KEY_ID}", "DELETE", token=token)
        api_status(f"/api/schedules/{SID}", "DELETE", token=token)
        api_status(f"/api/datasources/{DS_ID}", "DELETE", token=token)
        api_status(f"/api/flows/{FLOW_ID}", "DELETE", token=token)
        logs = audit(token, action="delete")["items"]
        check("删除全部留痕", {i["resource_type"] for i in logs} == {"api_key", "schedule", "datasource", "flow"})

        # ============ 9. 前端审计日志页 ============
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(BASE + "/#/login", wait_until="networkidle")
            page.fill('input[type="text"], input:not([type="password"])', "admin")
            page.fill('input[type="password"]', "admin123")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)
            check("管理员登录成功进入首页", True)
            # 管理员导航出现「审计日志」
            nav = page.text_content("header")
            check("管理员导航含「审计日志」入口", nav is not None and "审计日志" in nav)
            page.click("header >> text=审计日志")
            page.wait_for_selector("table.tbl tbody tr", timeout=10000)
            check("审计日志页表格渲染", True)
            row_count = page.locator("table.tbl tbody tr").count()
            check("表格有日志行", row_count >= 1)
            # 筛选：按操作「发布」筛选
            page.select_option("select.input >> nth=0", "publish")
            page.click("button:has-text('查询')")
            page.wait_for_timeout(800)
            rows = page.locator("table.tbl tbody tr")
            check("筛选后表格仍渲染", rows.count() >= 1)
            first_row = rows.first.text_content() or ""
            check("筛选结果含「发布」徽标", "发布" in first_row)
            # 详情列有内容
            check("详情列渲染字段", "name=" in first_row)
            # 普通用户看不到导航入口
            page.goto(BASE + "/#/login", wait_until="networkidle")
            page.fill('input[type="text"], input:not([type="password"])', "alice14")
            page.fill('input[type="password"]', "alice-pass-2")
            page.click("button[type=submit], button:has-text('登录')")
            page.wait_for_url("**/#/flows", timeout=10000)
            nav2 = page.text_content("header") or ""
            check("普通用户导航无「审计日志」入口", "审计日志" not in nav2)
            browser.close()
    finally:
        pass  # 测试库随临时 DB 清理，无需额外回收

    print(f"\n结果: {len(passed)} passed, {len(failed)} failed")
    if failed:
        sys.exit(1)
>>>>>>> data/t_b314ebd6-d4
=======
>>>>>>> data/t_cd5a658a-d2-diff
=======
>>>>>>> data/t_dfeae908-d1-openapi


if __name__ == "__main__":
    main()
