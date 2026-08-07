#!/usr/bin/env python3
"""进销存验证：用 DataSail 低代码平台搭建三个进销存流程并端到端跑通。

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

import sys
from pathlib import Path

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
DB_PATH = (Path(__file__).parent / "inventory.db").resolve()

c = httpx.Client(base_url=BASE, timeout=30)


def check(resp: httpx.Response, what: str) -> None:
    if resp.status_code >= 400:
        raise SystemExit(f"[失败] {what}: HTTP {resp.status_code} {resp.text[:300]}")
    print(f"  [ok] {what}")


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

    # 注意：两个明细表不能直接 JOIN（行数会笛卡尔放大导致 SUM 虚高），
    # 正确做法是先各自聚合再用子查询关联 —— 真实进销存查询的标准写法
    STOCK_SQL = """SELECT p.id, p.name, p.category, p.cost_price, p.sale_price,
        COALESCE(pi_sum.qty, 0) AS in_qty,
        COALESCE(so_sum.qty, 0) AS out_qty
    FROM products p
    LEFT JOIN (SELECT product_id, SUM(qty) AS qty FROM purchase_in GROUP BY product_id) pi_sum
        ON pi_sum.product_id = p.id
    LEFT JOIN (SELECT product_id, SUM(qty) AS qty FROM sale_out GROUP BY product_id) so_sum
        ON so_sum.product_id = p.id"""

    # 3. 流程 1：库存查询
    flow1 = {
        "name": "库存查询",
        "description": "按分类查当前库存与库存金额（进销存-查询）",
        "dsl": {
            "nodes": [
                {"id": "start", "type": "start", "label": "开始", "position": {"x": 40, "y": 200}, "config": {"params": [
                    {"name": "category_filter", "type": "string", "required": False, "default": "", "description": "按分类过滤（饮料/零食/日用/食品），留空查全部"},
                ]}},
                {"id": "stock_query", "type": "sql_source", "label": "库存汇总查询", "position": {"x": 260, "y": 200}, "config": {
                    "datasource_id": ds_id, "sql": STOCK_SQL, "params": {},
                }},
                {"id": "calc", "type": "transform", "label": "计算库存", "position": {"x": 480, "y": 200}, "config": {
                    "operation": "compute",
                    "expressions": [
                        {"as": "stock", "expr": "in_qty - out_qty"},
                        {"as": "stock_value", "expr": "stock * cost_price"},
                    ],
                }},
                {"id": "filter_cat", "type": "transform", "label": "分类过滤", "position": {"x": 700, "y": 200}, "config": {
                    "operation": "filter",
                    "rules": [{"expr": "stock > 0"}, {"expr": "category_filter == '' or category == category_filter"}],
                }},
                {"id": "out", "type": "output", "label": "输出", "position": {"x": 920, "y": 200}, "config": {"fields": [
                    {"field": "id", "as": "productId"}, {"field": "name", "as": "name"},
                    {"field": "category", "as": "category"}, {"field": "stock", "as": "stock"},
                    {"field": "cost_price", "as": "costPrice"}, {"field": "sale_price", "as": "salePrice"},
                    {"field": "stock_value", "as": "stockValue"},
                ]}},
            ],
            "edges": [
                {"id": "e1", "source": "start", "target": "stock_query"},
                {"id": "e2", "source": "stock_query", "target": "calc"},
                {"id": "e3", "source": "calc", "target": "filter_cat"},
                {"id": "e4", "source": "filter_cat", "target": "out"},
            ],
        },
    }
    r = c.post("/api/flows", headers=h, json=flow1)
    check(r, "创建流程「库存查询」")
    f1 = r.json()["id"]

    # 4. 流程 2：库存预警（条件分支）
    flow2 = {
        "name": "库存预警",
        "description": "库存低于阈值自动标记预警/正常（进销存-预警）",
        "dsl": {
            "nodes": [
                {"id": "start", "type": "start", "label": "开始", "position": {"x": 40, "y": 200}, "config": {"params": [
                    {"name": "threshold", "type": "integer", "required": False, "default": 20, "description": "库存低于该值触发预警"},
                ]}},
                {"id": "stock_query", "type": "sql_source", "label": "库存汇总查询", "position": {"x": 260, "y": 200}, "config": {
                    "datasource_id": ds_id, "sql": STOCK_SQL, "params": {},
                }},
                {"id": "calc", "type": "transform", "label": "计算库存", "position": {"x": 480, "y": 200}, "config": {
                    "operation": "compute", "expressions": [{"as": "stock", "expr": "in_qty - out_qty"}],
                }},
                {"id": "warn", "type": "branch", "label": "库存是否低于阈值", "position": {"x": 700, "y": 200}, "config": {
                    "condition": "stock < threshold",
                }},
                {"id": "mark_warn", "type": "transform", "label": "标记预警", "position": {"x": 640, "y": 40}, "config": {
                    "operation": "compute",
                    "expressions": [{"as": "level", "expr": "'预警'"}, {"as": "note", "expr": "'库存低于阈值，请补货'"}],
                }},
                {"id": "mark_ok", "type": "transform", "label": "标记正常", "position": {"x": 640, "y": 360}, "config": {
                    "operation": "compute",
                    "expressions": [{"as": "level", "expr": "'正常'"}, {"as": "note", "expr": "'库存充足'"}],
                }},
                {"id": "out", "type": "output", "label": "输出", "position": {"x": 920, "y": 200}, "config": {"fields": [
                    {"field": "id", "as": "productId"}, {"field": "name", "as": "name"},
                    {"field": "category", "as": "category"}, {"field": "stock", "as": "stock"},
                    {"field": "level", "as": "level"}, {"field": "note", "as": "note"},
                ]}},
            ],
            "edges": [
                {"id": "e1", "source": "start", "target": "stock_query"},
                {"id": "e2", "source": "stock_query", "target": "calc"},
                {"id": "e3", "source": "calc", "target": "warn"},
                {"id": "e4", "source": "warn", "target": "mark_warn", "condition": True},
                {"id": "e5", "source": "warn", "target": "mark_ok", "condition": False},
                {"id": "e6", "source": "mark_warn", "target": "out"},
                {"id": "e7", "source": "mark_ok", "target": "out"},
            ],
        },
    }
    r = c.post("/api/flows", headers=h, json=flow2)
    check(r, "创建流程「库存预警」")
    f2 = r.json()["id"]

    # 5. 流程 3：销售汇总（分页参数进 SQL 绑定）
    flow3 = {
        "name": "销售汇总",
        "description": "按月汇总销售额，支持月份过滤与分页（进销存-报表）",
        "dsl": {
            "nodes": [
                {"id": "start", "type": "start", "label": "开始", "position": {"x": 40, "y": 200}, "config": {"params": [
                    {"name": "month", "type": "string", "required": False, "default": "", "description": "YYYY-MM 过滤，留空查全部"},
                    {"name": "page_size", "type": "integer", "required": False, "default": 10, "description": "每页条数"},
                    {"name": "offset", "type": "integer", "required": False, "default": 0, "description": "跳过条数"},
                ]}},
                {"id": "sales", "type": "sql_source", "label": "销售按月分组", "position": {"x": 260, "y": 200}, "config": {
                    "datasource_id": ds_id,
                    "sql": """SELECT strftime('%Y-%m', so.created_at) AS month,
                            p.name AS product_name,
                            SUM(so.qty) AS qty,
                            SUM(so.qty * so.unit_price) AS amount
                        FROM sale_out so
                        JOIN products p ON p.id = so.product_id
                        WHERE ({{month}} = '' OR strftime('%Y-%m', so.created_at) = {{month}})
                        GROUP BY month, p.name
                        ORDER BY month DESC
                        LIMIT {{page_size}} OFFSET {{offset}}""",
                    "params": {},
                }},
                {"id": "sort_amount", "type": "transform", "label": "按销售额排序", "position": {"x": 480, "y": 200}, "config": {
                    "operation": "sort", "sort_by": [{"field": "amount", "order": "desc"}],
                }},
                {"id": "out", "type": "output", "label": "输出", "position": {"x": 700, "y": 200}, "config": {"fields": [
                    {"field": "month", "as": "month"}, {"field": "product_name", "as": "product"},
                    {"field": "qty", "as": "qty"}, {"field": "amount", "as": "amount"},
                ]}},
            ],
            "edges": [
                {"id": "e1", "source": "start", "target": "sales"},
                {"id": "e2", "source": "sales", "target": "sort_amount"},
                {"id": "e3", "source": "sort_amount", "target": "out"},
            ],
        },
    }
    r = c.post("/api/flows", headers=h, json=flow3)
    check(r, "创建流程「销售汇总」")
    f3 = r.json()["id"]

    # 6. 试运行（debug-run，含节点中间输出）
    for fid, params, label in [
        (f1, {"category_filter": "饮料"}, "库存查询(饮料)"),
        (f1, {}, "库存查询(全部)"),
        (f2, {}, "库存预警(默认阈值20)"),
        (f3, {"month": "2026-07"}, "销售汇总(2026-07)"),
        (f3, {}, "销售汇总(全部,默认分页)"),
    ]:
        r = c.post(f"/api/flows/{fid}/debug-run", headers=h, json={"params": params})
        check(r, f"试运行 {label}")
        body = r.json()
        rows = body["output"]["records"] if body["output"] else []
        print(f"        -> {body['output']['count'] if body['output'] else 0} 行, 耗时 {body['duration_ms']}ms")
        for row in rows[:3]:
            print(f"        {row}")

    # 7. 发布 v1
    versions = {}
    for fid, name in [(f1, "库存查询"), (f2, "库存预警"), (f3, "销售汇总")]:
        r = c.post(f"/api/flows/{fid}/publish", headers=h)
        check(r, f"发布「{name}」")
        versions[fid] = r.json()["version"]
        print(f"        -> {r.json()['url']}")

    # 8. API Key（绑定流程）
    keys = {}
    for fid, name in [(f1, "库存查询-key"), (f2, "库存预警-key"), (f3, "销售汇总-key")]:
        r = c.post("/api/apikeys", headers=h, json={"name": name, "flow_id": fid, "rate_limit_per_minute": 60})
        check(r, f"创建 API Key「{name}」")
        keys[fid] = r.json()["key"]

    # 9. 开放端口调用（无登录态，仅 Key）
    print("\n== 开放端口调用（模拟第三方系统）==")
    cases = [
        (f1, {"category_filter": "零食"}, "库存查询(零食)"),
        (f1, {}, "库存查询(全部)"),
        (f2, {"threshold": 50}, "库存预警(阈值50)"),
        (f3, {"month": "2026-06", "page_size": 5, "offset": 0}, "销售汇总(2026-06 前5)"),
    ]
    for fid, params, label in cases:
        r = c.post(f"/api/open/{fid}/{versions[fid]}", json=params, headers={"Authorization": f"Bearer {keys[fid]}"})
        check(r, f"POST /api/open/{fid}/{versions[fid]} {label}")
        body = r.json()["result"]
        print(f"        -> {body['count']} 行")
        for row in body["records"][:4]:
            print(f"        {row}")

    # 10. 错误 Key / 越权 Key
    r = c.post(f"/api/open/{f1}/{versions[f1]}", json={}, headers={"Authorization": "Bearer wrong-key"})
    assert r.status_code == 401, f"错误 Key 应 401，实际 {r.status_code}"
    print("  [ok] 错误 Key -> 401")
    r = c.post(f"/api/open/{f1}/{versions[f1]}", json={}, headers={"Authorization": f"Bearer {keys[f2]}"})
    assert r.status_code == 403, f"越权 Key 应 403，实际 {r.status_code}"
    print("  [ok] 绑定其它流程的 Key -> 403")

    print("\n== 进销存验证全部通过 ==")
    print(f"  流程 ID: 库存查询={f1} 库存预警={f2} 销售汇总={f3}")
    print("  打开 http://127.0.0.1:8000 登录后在「流程」页可看到并编辑这三个流程")


if __name__ == "__main__":
    main()
