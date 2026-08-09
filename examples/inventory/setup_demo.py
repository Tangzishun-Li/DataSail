#!/usr/bin/env python3
"""进销存验证：用 DataSail 低代码平台搭建三个进销存流程并端到端跑通。

流程 DSL 见 flows/*.json（stock_query / stock_alert / sales_summary）——
这三个文件可直接在流程页点「导入」使用（导入后数据源引用会被置空，需重新选择；
本脚本则自动替换占位符后走 API 创建）。

流程：
  1. 库存查询    start(分类筛选) -> SQL(商品+入库+出库汇总) -> 计算库存/库存金额 -> 过滤 -> 输出
  2. 库存预警    start(阈值) -> SQL -> 计算库存 -> 条件分支(库存<阈值) -> 是/否标记 -> 单输出
  3. 销售汇总    start(月份/分页) -> SQL(按月分组+LIMIT/OFFSET 绑定参数) -> 排序 -> 输出

前置条件：
  1. python3 seed.py            # 生成演示库
  2. 后端已启动（默认 http://127.0.0.1:8000）

用法：
  python3 setup_demo.py [base_url]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
DB_PATH = (Path(__file__).parent / "inventory.db").resolve()
FLOW_DIR = Path(__file__).parent / "flows"
# sql_source 节点里的数据源占位符（-1 表示「需配置数据源」；scripts/validate_examples.py 同约定）
PLACEHOLDER_DS_ID = -1
FLOW_FILES = {
    "库存查询": "stock_query.json",
    "库存预警": "stock_alert.json",
    "销售汇总": "sales_summary.json",
}

c = httpx.Client(base_url=BASE, timeout=30)


def check(resp: httpx.Response, what: str) -> None:
    if resp.status_code >= 400:
        raise SystemExit(f"[失败] {what}: HTTP {resp.status_code} {resp.text[:300]}")
    print(f"  [ok] {what}")


def load_flow(ds_id: int, name: str) -> dict:
    """读取示例流程包，把数据源占位符替换为真实 datasource id。

    返回可直接 POST /api/flows 的 {name, description, dsl}。
    """
    pkg = json.loads((FLOW_DIR / FLOW_FILES[name]).read_text(encoding="utf-8"))
    dsl = pkg["dsl"]
    for node in dsl["nodes"]:
        if node.get("type") == "sql_source" and node["config"].get("datasource_id") == PLACEHOLDER_DS_ID:
            node["config"]["datasource_id"] = ds_id
    return {"name": pkg["name"], "description": pkg["description"], "dsl": dsl}


def main() -> None:
    print(f"== DataSail 进销存验证 @ {BASE} ==")

    # 1. 登录
    r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    check(r, "登录")
    token = r.json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}

    # 2. 数据源
    r = c.post("/api/datasources", headers=h, json={
        "name": "进销存演示库", "db_type": "sqlite", "host": "", "port": 0,
        "database": "", "username": "", "password": "",
        "options": {"path": str(DB_PATH)},
    })
    check(r, "创建 SQLite 数据源")
    ds_id = r.json()["id"]
    r = c.post(f"/api/datasources/{ds_id}/test", headers=h)
    check(r, f"测试连接: {r.json()['message']}")

    # 3. 创建三个流程（DSL 含节点坐标，画布可直接编辑）
    flow_ids = {}
    for name in FLOW_FILES:
        r = c.post("/api/flows", headers=h, json=load_flow(ds_id, name))
        check(r, f"创建流程「{name}」")
        flow_ids[name] = r.json()["id"]

    # 4. 试运行（debug-run，含节点中间输出）
    debug_cases = [
        ("库存查询", {"category_filter": "饮料"}, "库存查询(饮料)"),
        ("库存查询", {}, "库存查询(全部)"),
        ("库存预警", {}, "库存预警(默认阈值20)"),
        ("销售汇总", {"month": "2026-07"}, "销售汇总(2026-07)"),
        ("销售汇总", {}, "销售汇总(全部,默认分页)"),
    ]
    for name, params, label in debug_cases:
        r = c.post(f"/api/flows/{flow_ids[name]}/debug-run", headers=h, json={"params": params})
        check(r, f"试运行 {label}")
        body = r.json()
        rows = body["output"]["records"] if body["output"] else []
        print(f"        -> {body['output']['count'] if body['output'] else 0} 行, 耗时 {body['duration_ms']}ms")
        for row in rows[:3]:
            print(f"        {row}")

    # 5. 发布 v1
    versions = {}
    for name in FLOW_FILES:
        r = c.post(f"/api/flows/{flow_ids[name]}/publish", headers=h)
        check(r, f"发布「{name}」")
        versions[name] = r.json()["version"]
        print(f"        -> {r.json()['url']}")

    # 6. API Key（绑定流程）
    keys = {}
    for name in FLOW_FILES:
        r = c.post("/api/apikeys", headers=h, json={"name": f"{name}-key", "flow_id": flow_ids[name], "rate_limit_per_minute": 60})
        check(r, f"创建 API Key「{name}-key」")
        keys[name] = r.json()["key"]

    # 7. 开放端口调用（无登录态，仅 Key）
    print("\n== 开放端口调用（模拟第三方系统）==")
    open_cases = [
        ("库存查询", {"category_filter": "零食"}, "库存查询(零食)"),
        ("库存查询", {}, "库存查询(全部)"),
        ("库存预警", {"threshold": 50}, "库存预警(阈值50)"),
        ("销售汇总", {"month": "2026-06", "page_size": 5, "offset": 0}, "销售汇总(2026-06 前5)"),
    ]
    for name, params, label in open_cases:
        r = c.post(f"/api/open/{flow_ids[name]}/{versions[name]}", json=params, headers={"Authorization": f"Bearer {keys[name]}"})
        check(r, f"POST /api/open/{flow_ids[name]}/{versions[name]} {label}")
        body = r.json()["result"]
        print(f"        -> {body['count']} 行")
        for row in body["records"][:4]:
            print(f"        {row}")

    # 8. 错误 Key / 越权 Key
    r = c.post(f"/api/open/{flow_ids['库存查询']}/{versions['库存查询']}", json={}, headers={"Authorization": "Bearer wrong-key"})
    assert r.status_code == 401, f"错误 Key 应 401，实际 {r.status_code}"
    print("  [ok] 错误 Key -> 401")
    r = c.post(f"/api/open/{flow_ids['库存查询']}/{versions['库存查询']}", json={}, headers={"Authorization": f"Bearer {keys['库存预警']}"})
    assert r.status_code == 403, f"越权 Key 应 403，实际 {r.status_code}"
    print("  [ok] 绑定其它流程的 Key -> 403")

    print("\n== 进销存验证全部通过 ==")
    print(f"  流程 ID: 库存查询={flow_ids['库存查询']} 库存预警={flow_ids['库存预警']} 销售汇总={flow_ids['销售汇总']}")
    print("  打开 http://127.0.0.1:8000 登录后在「流程」页可看到并编辑这三个流程")


if __name__ == "__main__":
    main()
