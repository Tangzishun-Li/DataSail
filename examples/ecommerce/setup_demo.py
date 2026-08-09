#!/usr/bin/env python3
"""思维链基准验证：用 DataSail 搭建 18 节点「电商经营分析」长链并端到端跑通。

流程 DSL 见 flows/ecommerce_analysis.json —— 该文件可直接在流程页点「导入」使用
（导入后数据源引用会被置空，需重新选择；本脚本则自动替换占位符后走 API 创建）。

思维链（对应文档页的思维导图）：
  start(月份/阈值/TopN)
    ├─ 订单明细 SQL ─ 过滤(已支付) ─ 月度聚合(商品×用户)
    ├─ 商品目录 SQL ─ 字段映射
    ├─ 用户画像 SQL ─ 过滤(高价值用户)
    ├─ 订单×商品 join ─ 订单×用户 join ─ 脚本计算(毛利/折扣) ─ 销售额分层聚合
    └─ 条件分支(≥阈值) ─ 是:重点商品 / 否:潜力商品 ─ 集合合并 union ─ 排序 ─ TopN 分页 ─ 输出

前置条件：
  1. python3 seed.py            # 生成演示库（可重复执行，自动重建）
  2. 后端已启动（默认 http://127.0.0.1:8000）

用法：python3 setup_demo.py [base_url]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
DB_PATH = (Path(__file__).parent / "ecommerce.db").resolve()
FLOW_FILE = Path(__file__).parent / "flows" / "ecommerce_analysis.json"
# sql_source 节点里的数据源占位符（-1 表示「需配置数据源」；scripts/validate_examples.py 同约定）
PLACEHOLDER_DS_ID = -1

c = httpx.Client(base_url=BASE, timeout=60)


def check(resp: httpx.Response, what: str) -> None:
    if resp.status_code >= 400:
        raise SystemExit(f"[失败] {what}: HTTP {resp.status_code} {resp.text[:300]}")
    print(f"  [ok] {what}")


def load_flow(ds_id: int) -> dict:
    """读取示例流程包，把数据源占位符替换为真实 datasource id。

    返回可直接 POST /api/flows 的 {name, description, dsl}。
    """
    pkg = json.loads(FLOW_FILE.read_text(encoding="utf-8"))
    dsl = pkg["dsl"]
    for node in dsl["nodes"]:
        if node.get("type") == "sql_source" and node["config"].get("datasource_id") == PLACEHOLDER_DS_ID:
            node["config"]["datasource_id"] = ds_id
    return {"name": pkg["name"], "description": pkg["description"], "dsl": dsl}


def main() -> None:
    print(f"== DataSail 思维链基准验证（18 节点长链）@ {BASE} ==")

    r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    check(r, "登录")
    token = r.json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}

    r = c.post("/api/datasources", headers=h, json={
        "name": "电商演示库", "db_type": "sqlite", "host": "", "port": 0,
        "database": "", "username": "", "password": "",
        "options": {"path": str(DB_PATH)},
    })
    check(r, "创建 SQLite 数据源")
    ds_id = r.json()["id"]
    r = c.post(f"/api/datasources/{ds_id}/test", headers=h)
    check(r, f"测试连接: {r.json()['message']}")

    flow = load_flow(ds_id)
    r = c.post("/api/flows", headers=h, json=flow)
    check(r, "创建流程（DSL 校验通过）")
    flow_id = r.json()["id"]

    r = c.post(f"/api/flows/{flow_id}/debug-run", headers=h, json={
        "params": {"month": "2026-01", "threshold": 5000, "top_n": 5},
    })
    check(r, "试运行（debug-run 全节点中间输出）")
    result = r.json()
    outs = result["node_outputs"]
    print(f"        节点数: {len(outs)}，总耗时 {result['duration_ms']}ms")
    for nid, df in outs.items():
        print(f"        {nid}: {len(df['records'])} 行")

    r = c.post(f"/api/flows/{flow_id}/publish", headers=h)
    check(r, "发布 v1")
    version = r.json()["version"]

    r = c.post("/api/apikeys", headers=h, json={"name": "电商演示 Key", "flow_id": flow_id, "rate_limit_per_minute": 100})
    check(r, "创建 API Key（绑定该流程）")
    api_key = r.json()["key"]

    # 开放端口调用
    r = c.post(
        f"/api/open/{flow_id}/{version}",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"month": "2026-01", "threshold": 5000, "top_n": 5},
    )
    check(r, f"开放端口调用 POST /api/open/{flow_id}/{version}")
    data = r.json()
    result = data["result"]
    print(f"        输出 {result['count']} 条（meta: {data['meta']}）：")
    for row in result["records"]:
        print(f"        {row['label']}  {row['product']:<14} 销售 {row['sales']:>9.2f}  毛利 {row['margin']:>9.2f}  单量 {row['order_cnt']}")

    # 版本隔离：再发布 v2 后，v1 仍可调用
    r = c.post(f"/api/flows/{flow_id}/publish", headers=h)
    check(r, "再次发布 v2（自然迭代）")
    r = c.post(
        f"/api/open/{flow_id}/v1",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"month": "2026-02", "threshold": 3000, "top_n": 3},
    )
    check(r, "v1 旧版本仍可调用（版本隔离）")
    print(f"        2026-02 Top3: {[x['product'] for x in r.json()['result']['records']]}")

    print(f"\n[done] 浏览器打开流程 #{flow_id} 查看自动分层布局；文档页「6. 思维链示例」含对应思维导图")


if __name__ == "__main__":
    main()
