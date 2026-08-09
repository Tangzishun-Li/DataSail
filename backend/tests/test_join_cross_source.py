"""F5 跨库 JOIN：引擎跨数据源 join 行为固化 + 冲突列命名规则文档化断言。

覆盖场景：
1. 左输入来自 sqlite 库 A、右输入来自 sqlite 库 B（不同 datasource_id）→ join 正常执行；
2. 左输入来自 sqlite 库、右输入来自文件类数据源（csv_source 内联文本）→ join 正常执行；
3. 冲突列命名规则（文档化断言，与 joins.py 的 _rename_right 一一对应）：
   - join key 列（右表）不输出（与左 key 同值，避免冗余）；
   - 右表非 key 列与左表重名且未指定 right_prefix → 自动加 "r_" 前缀；
   - 指定 right_prefix → 右侧字段统一加该前缀（重名与否都加）；
   - 与左表不冲突的右表列保持原名；
   - 重命名后仍与左表冲突（左表已存在 r_xxx / 前缀列）→ 追加 _2/_3 序号保唯一，不覆盖左表列；
   - 命名规则同样体现在结果 DataFrame.schema 中（schema 列名 = 实际输出列名）。
"""
from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy import create_engine

from app.engine import Engine, Flow, Node, Edge
from app.engine.dsl import DataFrame, JoinConfig
from app.engine.nodes import execute_join


def _mk_sqlite_db(path, ddl: str):
    conn = sqlite3.connect(path)
    conn.executescript(ddl)
    conn.commit()
    conn.close()


@pytest.fixture()
def db_a(tmp_path):
    """库 A：用户主表。"""
    p = tmp_path / "db_a.db"
    _mk_sqlite_db(
        p,
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            name TEXT,
            region TEXT
        );
        INSERT INTO users (id, name, region) VALUES
            (1, 'alice', 'east'),
            (2, 'bob', 'west'),
            (3, 'carol', 'north');
        """,
    )
    return p


@pytest.fixture()
def db_b(tmp_path):
    """库 B：订单表（与库 A 是不同数据库文件）。"""
    p = tmp_path / "db_b.db"
    _mk_sqlite_db(
        p,
        """
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY,
            user_id INTEGER,
            amount REAL
        );
        INSERT INTO orders (id, user_id, amount) VALUES
            (10, 1, 99.5),
            (11, 2, 50.0),
            (12, 9, 7.0);
        """,
    )
    return p


def _engine_for(db_a, db_b):
    """datasource_id 1 → 库 A，2 → 库 B。"""
    return Engine(
        lambda ds_id: create_engine(f"sqlite:///{db_a if ds_id == 1 else db_b}")
    )


def _flow(name, nodes, edges) -> Flow:
    return Flow(id=1, name=name, nodes=nodes, edges=edges)


# ---------- 跨库 join：sqlite 库 A × sqlite 库 B ----------


def test_join_across_two_sqlite_dbs(db_a, db_b):
    """左表来自库 A（users）、右表来自库 B（orders），inner join 正常执行。"""
    flow = _flow(
        "cross-db",
        [
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1,
                "sql": "SELECT id, name FROM users",
                "params": {},
            }),
            Node(id="n2", type="sql_source", config={
                "datasource_id": 2,
                "sql": "SELECT id AS order_id, user_id, amount FROM orders",
                "params": {},
            }),
            Node(id="n3", type="join", config={
                "left_node": "n1", "right_node": "n2", "join_type": "inner",
                "left_key": "id", "right_key": "user_id",
            }),
            Node(id="n4", type="output", config={"fields": []}),
        ],
        [
            Edge(id="e1", source="n1", target="n3"),
            Edge(id="e2", source="n2", target="n3"),
            Edge(id="e3", source="n3", target="n4"),
        ],
    )
    result = _engine_for(db_a, db_b).run(flow)
    assert result.error is None, result.error
    assert result.output["count"] == 2  # alice/bob 有订单，carol(3)/user 9 无匹配
    assert result.output["records"] == [
        {"id": 1, "name": "alice", "order_id": 10, "amount": 99.5},
        {"id": 2, "name": "bob", "order_id": 11, "amount": 50.0},
    ]
    # 右表 join key（user_id）不输出，order_id/amount 无冲突保持原名
    assert [c.name for c in result.node_outputs["n3"].schema] == [
        "id", "name", "order_id", "amount",
    ]


def test_join_across_two_sqlite_dbs_left_join(db_a, db_b):
    """跨库 left join：右库无匹配时右侧字段补 None，左表行全保留。"""
    flow = _flow(
        "cross-db-left",
        [
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1, "sql": "SELECT id, name FROM users", "params": {},
            }),
            Node(id="n2", type="sql_source", config={
                "datasource_id": 2,
                "sql": "SELECT id AS order_id, user_id, amount FROM orders",
                "params": {},
            }),
            Node(id="n3", type="join", config={
                "left_node": "n1", "right_node": "n2", "join_type": "left",
                "left_key": "id", "right_key": "user_id",
            }),
            Node(id="n4", type="output", config={"fields": []}),
        ],
        [
            Edge(id="e1", source="n1", target="n3"),
            Edge(id="e2", source="n2", target="n3"),
            Edge(id="e3", source="n3", target="n4"),
        ],
    )
    result = _engine_for(db_a, db_b).run(flow)
    assert result.error is None, result.error
    assert result.output["count"] == 3
    by_id = {r["id"]: r for r in result.output["records"]}
    assert by_id[3] == {"id": 3, "name": "carol", "order_id": None, "amount": None}


# ---------- 跨源 join：sqlite 库 × 文件类数据源（csv_source） ----------


def test_join_sqlite_db_cross_file_source(db_a):
    """左表来自 sqlite 库、右表来自 csv_source（文件类内联文本）→ join 正常执行。"""
    flow = _flow(
        "cross-source",
        [
            Node(id="n1", type="sql_source", config={
                "datasource_id": 1, "sql": "SELECT id, name FROM users", "params": {},
            }),
            Node(id="n2", type="csv_source", config={
                "csv_text": "uid,level\n1,vip\n3,normal\n",
                "has_header": True,
            }),
            Node(id="n3", type="join", config={
                "left_node": "n1", "right_node": "n2", "join_type": "inner",
                "left_key": "id", "right_key": "uid",
            }),
            Node(id="n4", type="output", config={"fields": []}),
        ],
        [
            Edge(id="e1", source="n1", target="n3"),
            Edge(id="e2", source="n2", target="n3"),
            Edge(id="e3", source="n3", target="n4"),
        ],
    )
    result = _engine_for(db_a, None).run(flow)
    assert result.error is None, result.error
    assert result.output["records"] == [
        {"id": 1, "name": "alice", "level": "vip"},
        {"id": 3, "name": "carol", "level": "normal"},
    ]


# ---------- 冲突列命名规则（文档化断言，schema 同步体现） ----------


def test_join_conflict_default_r_prefix():
    """右表非 key 列与左表重名且未指定 right_prefix → 自动加 r_ 前缀。"""
    left = DataFrame.from_records([{"id": 1, "qty": 5}])
    right = DataFrame.from_records([{"id": 1, "qty": 10, "price": 9.9}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="inner", left_key="id", right_key="id")
    out = execute_join(cfg, left, right)
    assert out.records == [{"id": 1, "qty": 5, "r_qty": 10, "price": 9.9}]
    # 命名规则在结果 schema 中体现
    assert [c.name for c in out.schema] == ["id", "qty", "r_qty", "price"]


def test_join_conflict_with_right_prefix():
    """指定 right_prefix → 右侧字段统一加该前缀（重名与否都加）。"""
    left = DataFrame.from_records([{"id": 1, "name": "a"}])
    right = DataFrame.from_records([{"pid": 1, "name": "b", "qty": 3}])
    cfg = JoinConfig(
        left_node="l", right_node="r", join_type="inner",
        left_key="id", right_key="pid", right_prefix="inv_",
    )
    out = execute_join(cfg, left, right)
    assert out.records == [{"id": 1, "name": "a", "inv_name": "b", "inv_qty": 3}]
    assert [c.name for c in out.schema] == ["id", "name", "inv_name", "inv_qty"]


def test_join_rename_collision_appends_suffix_keeps_left():
    """重命名后仍与左表冲突（左表已存在 r_qty）→ 追加 _2 保唯一，绝不覆盖左表列。

    回归用例：旧实现里右侧 qty 被重命名为 r_qty 后直接覆盖左表 r_qty 列，左表数据静默丢失。
    """
    left = DataFrame.from_records([{"id": 1, "qty": 5, "r_qty": "LEFT"}])
    right = DataFrame.from_records([{"id": 1, "qty": 10}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="inner", left_key="id", right_key="id")
    out = execute_join(cfg, left, right)
    assert out.records == [{"id": 1, "qty": 5, "r_qty": "LEFT", "r_qty_2": 10}]
    assert [c.name for c in out.schema] == ["id", "qty", "r_qty", "r_qty_2"]


def test_join_prefix_collision_appends_suffix_keeps_left():
    """指定 right_prefix 后仍与左表冲突（左表已存在 inv_qty）→ 追加 _2 保唯一。"""
    left = DataFrame.from_records([{"id": 1, "qty": 5, "inv_qty": "LEFT"}])
    right = DataFrame.from_records([{"id": 1, "qty": 10}])
    cfg = JoinConfig(
        left_node="l", right_node="r", join_type="inner",
        left_key="id", right_key="id", right_prefix="inv_",
    )
    out = execute_join(cfg, left, right)
    assert out.records == [{"id": 1, "qty": 5, "inv_qty": "LEFT", "inv_qty_2": 10}]
    assert [c.name for c in out.schema] == ["id", "qty", "inv_qty", "inv_qty_2"]


def test_join_rename_collision_multiple_suffixes():
    """左表同时存在 r_qty 与 r_qty_2 → 右侧 qty 追加到 r_qty_3。"""
    left = DataFrame.from_records([{"id": 1, "qty": 5, "r_qty": "A", "r_qty_2": "B"}])
    right = DataFrame.from_records([{"id": 1, "qty": 10}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="inner", left_key="id", right_key="id")
    out = execute_join(cfg, left, right)
    assert out.records == [{"id": 1, "qty": 5, "r_qty": "A", "r_qty_2": "B", "r_qty_3": 10}]


def test_join_right_key_column_not_output():
    """右表 join key 列不输出（与左 key 同值，避免冗余）；不冲突列保持原名。"""
    left = DataFrame.from_records([{"id": 1, "name": "a"}])
    right = DataFrame.from_records([{"pid": 1, "qty": 10, "note": "ok"}])
    cfg = JoinConfig(left_node="l", right_node="r", join_type="inner", left_key="id", right_key="pid")
    out = execute_join(cfg, left, right)
    assert out.records == [{"id": 1, "name": "a", "qty": 10, "note": "ok"}]
    # pid（右 key）不输出
    assert [c.name for c in out.schema] == ["id", "name", "qty", "note"]


def test_join_schema_type_of_renamed_columns():
    """重命名列的类型（schema.type）随右表原列，不被左表同名列污染。"""
    left = DataFrame.from_records([{"id": 1, "qty": 5}])
    right = DataFrame.from_records([{"id": 1, "qty": 10.5}])  # 右侧 qty 是浮点
    cfg = JoinConfig(left_node="l", right_node="r", join_type="inner", left_key="id", right_key="id")
    out = execute_join(cfg, left, right)
    types = {c.name: c.type for c in out.schema}
    assert types["qty"] == "integer"  # 左表列
    assert types["r_qty"] == "float"  # 右表重名列（保持右表类型）
