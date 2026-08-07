#!/usr/bin/env python3
"""思维链基准验证：用 DataSail 搭建 18 节点「电商经营分析」长链并端到端跑通。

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

import sys
from pathlib import Path

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
DB_PATH = (Path(__file__).parent / "ecommerce.db").resolve()

c = httpx.Client(base_url=BASE, timeout=60)


def check(resp: httpx.Response, what: str) -> None:
    if resp.status_code >= 400:
        raise SystemExit(f"[失败] {what}: HTTP {resp.status_code} {resp.text[:300]}")
    print(f"  [ok] {what}")


def build_dsl(ds_id: int) -> dict:
    """18 节点长链 DSL（不带 position：前端打开时自动分层布局，验证「自动生成不重叠」）。"""
    def n(id_: str, type_: str, label: str, config: dict) -> dict:
        return {"id": id_, "type": type_, "label": label, "config": config}

    def e(id_: str, src: str, tgt: str, condition: bool | None = None) -> dict:
        edge = {"id": id_, "source": src, "target": tgt}
        if condition is not None:
            edge["condition"] = condition
        return edge

    nodes = [
        n("n1", "start", "开始", {"params": [
            {"name": "month", "type": "string", "required": True, "default": "2026-01", "description": "统计月份（YYYY-MM）"},
            {"name": "threshold", "type": "float", "required": False, "default": 5000, "description": "重点商品销售额阈值"},
            {"name": "top_n", "type": "integer", "required": False, "default": 10, "description": "输出条数"},
        ]}),
        n("n2", "sql_source", "订单明细", {
            "datasource_id": ds_id,
            "sql": "SELECT o.id, o.product_id, o.user_id, o.qty, o.amount, o.status, o.order_month FROM orders o WHERE o.order_month = '{{month}}'",
            "params": {"month": "input.month"},
        }),
        n("n3", "transform", "过滤已支付", {"operation": "filter", "rules": [{"expr": "status == 'PAID'"}]}),
        n("n4", "transform", "月度聚合", {
            "operation": "aggregate",
            "group_by": ["product_id", "user_id"],
            "aggregations": [
                {"field": "amount", "func": "sum", "as": "amount"},
                {"field": "qty", "func": "sum", "as": "qty"},
                {"field": "id", "func": "count", "as": "order_cnt"},
            ],
        }),
        n("n5", "sql_source", "商品目录", {
            "datasource_id": ds_id,
            "sql": "SELECT id, name, category, cost_price, sale_price FROM products",
            "params": {},
        }),
        n("n6", "transform", "类目映射", {
            "operation": "map",
            "fields": [
                {"field": "id", "as": "pid"},
                {"field": "name", "as": "product_name"},
                {"field": "category", "as": "category"},
                {"field": "cost_price", "as": "cost_price"},
            ],
        }),
        n("n7", "sql_source", "用户画像", {
            "datasource_id": ds_id,
            "sql": "SELECT id, name, vip, city FROM users",
            "params": {},
        }),
        n("n8", "transform", "高价值用户", {"operation": "filter", "rules": [{"expr": "vip == 1"}]}),
        n("n9", "join", "订单×商品", {
            "left_node": "n4", "right_node": "n6", "join_type": "inner",
            "left_key": "product_id", "right_key": "pid", "right_prefix": "",
        }),
        n("n10", "join", "订单×用户", {
            "left_node": "n9", "right_node": "n8", "join_type": "inner",
            "left_key": "user_id", "right_key": "id", "right_prefix": "",
        }),
        n("n11", "script", "毛利计算", {"expressions": [
            {"as": "gross", "expr": "amount"},
            {"as": "cost", "expr": "cost_price * qty"},
            {"as": "margin", "expr": "gross - cost"},
            {"as": "margin_rate", "expr": "round(margin / gross * 100, 1)"},
        ]}),
        n("n12", "transform", "销售额分层", {
            "operation": "aggregate",
            "group_by": ["product_name", "category"],
            "aggregations": [
                {"field": "gross", "func": "sum", "as": "sales"},
                {"field": "qty", "func": "sum", "as": "qty"},
                {"field": "margin", "func": "sum", "as": "margin"},
                {"field": "order_cnt", "func": "sum", "as": "order_cnt"},
            ],
        }),
        n("n13", "branch", "销售额阈值", {"condition": "sales >= threshold", "variables": {}}),
        n("n14", "transform", "重点商品标记", {
            "operation": "compute",
            "expressions": [{"as": "label", "expr": "'重点'"}, {"as": "priority", "expr": "1"}],
        }),
        n("n15", "transform", "潜力商品标记", {
            "operation": "compute",
            "expressions": [{"as": "label", "expr": "'潜力'"}, {"as": "priority", "expr": "0"}],
        }),
        n("n16", "union", "合并两路", {"operation": "union"}),
        n("n17", "transform", "按销售额排序", {
            "operation": "sort",
            "sort_by": [{"field": "sales", "order": "desc"}, {"field": "label", "order": "asc"}],
        }),
        n("n18", "transform", "TopN 截取", {
            "operation": "limit",
            "limit": "input.top_n",
            "offset": 0,
        }),
        n("n19", "output", "输出", {"fields": [
            {"field": "product_name", "as": "product"},
            {"field": "category", "as": "category"},
            {"field": "label", "as": "label"},
            {"field": "sales", "as": "sales"},
            {"field": "qty", "as": "qty"},
            {"field": "margin", "as": "margin"},
            {"field": "order_cnt", "as": "order_cnt"},
        ]}),
    ]
    edges = [
        e("e1", "n1", "n2"), e("e2", "n2", "n3"), e("e3", "n3", "n4"),
        e("e4", "n1", "n5"), e("e5", "n5", "n6"),
        e("e6", "n1", "n7"), e("e7", "n7", "n8"),
        e("e8", "n4", "n9"), e("e9", "n6", "n9"),
        e("e10", "n9", "n10"), e("e11", "n8", "n10"),
        e("e12", "n10", "n11"), e("e13", "n11", "n12"), e("e14", "n12", "n13"),
        e("e15", "n13", "n14", True), e("e16", "n13", "n15", False),
        e("e17", "n14", "n16"), e("e18", "n15", "n16"),
        e("e19", "n16", "n17"), e("e20", "n17", "n18"), e("e21", "n18", "n19"),
    ]
    return {"nodes": nodes, "edges": edges}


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

    r = c.post("/api/flows", headers=h, json={
        "name": "电商经营分析（思维链基准）",
        "description": "18 节点长链：订单×商品×用户 → 毛利计算 → 阈值分支 → 双路合并 → TopN。打开时自动分层布局。",
        "dsl": build_dsl(ds_id),
    })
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
