"""E3 SQL 节点 TTL 结果缓存：命中/参数区分/过期失效/深拷贝隔离/LRU 淘汰。

所有测试注入独立 ResultCache（带假时钟），互不污染、不依赖模块级单例。
provider 调用次数 = SQL 真实执行次数（每次 sql_source 执行都会重新取连接）。
"""
from __future__ import annotations

from sqlalchemy import create_engine

from app.engine import Edge, Engine, Flow, Node
from app.engine.cache import ResultCache


class FakeClock:
    """可手动拨动的假时钟（替代 time.monotonic）。"""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def _counting_engine(external_db, cache):
    """统计 provider 调用次数（= SQL 节点真实执行次数）的引擎。"""
    calls = {"n": 0}

    def provider(datasource_id: int):
        calls["n"] += 1
        assert datasource_id == 1
        return create_engine(f"sqlite:///{external_db}")

    return Engine(provider, cache=cache), calls


def _flow(name, nodes, edges) -> Flow:
    return Flow(id=1, name=name, nodes=nodes, edges=edges)


def _sql_flow(
    sql: str = "SELECT user_id, amount, status FROM orders WHERE status = '{{status}}'",
    ttl: int = 60,
    params: dict | None = None,
) -> Flow:
    return _flow(
        "cache-flow",
        [
            Node(
                id="n1",
                type="sql_source",
                config={
                    "datasource_id": 1,
                    "sql": sql,
                    "params": params or {"status": "input.status"},
                    "cache_ttl": ttl,
                },
            ),
            Node(id="n2", type="output", config={}),
        ],
        [Edge(id="e1", source="n1", target="n2")],
    )


# ---------- TTL 内命中 ----------

def test_cache_hit_within_ttl_same_rows(external_db):
    """同参二次运行：TTL 内命中、行数一致、SQL 只真执行一次。"""
    engine, calls = _counting_engine(external_db, ResultCache())
    flow = _sql_flow()

    r1 = engine.run(flow, {"status": "PAID"})
    assert r1.error is None
    assert not r1.node_cached.get("n1")  # 首次必然未命中

    r2 = engine.run(flow, {"status": "PAID"})
    assert r2.error is None
    assert r2.node_cached["n1"] is True  # 命中标记
    assert len(r2.node_outputs["n1"].records) == len(r1.node_outputs["n1"].records)
    assert r2.node_outputs["n1"].records == r1.node_outputs["n1"].records
    assert r2.output["records"] == r1.output["records"]
    assert calls["n"] == 1  # 只真正执行了一次 SQL


def test_cache_hit_regardless_of_dict_order(external_db):
    """参数 dict 键顺序噪声不造成误 miss（稳定排序序列化）。"""
    engine, calls = _counting_engine(external_db, ResultCache())
    flow = _sql_flow(
        sql="SELECT user_id, amount FROM orders WHERE status = '{{status}}' AND amount > {{min_amount}}",
        params={"status": "input.status", "min_amount": "input.min_amount"},
    )
    engine.run(flow, {"status": "PAID", "min_amount": 100})
    r2 = engine.run(flow, {"min_amount": 100, "status": "PAID"})  # 键顺序调换
    assert r2.node_cached["n1"] is True
    assert calls["n"] == 1


def test_cache_disabled_when_ttl_zero(external_db):
    """cache_ttl=0（默认）不缓存：同参每次都真查。"""
    engine, calls = _counting_engine(external_db, ResultCache())
    flow = _sql_flow(ttl=0)
    engine.run(flow, {"status": "PAID"})
    engine.run(flow, {"status": "PAID"})
    assert calls["n"] == 2
    assert not engine.run(flow, {"status": "PAID"}).node_cached.get("n1")


# ---------- 参数区分 ----------

def test_cache_miss_different_params(external_db):
    """不同参数组合不误命中，结果语义各自正确。"""
    engine, calls = _counting_engine(external_db, ResultCache())
    flow = _sql_flow()

    r1 = engine.run(flow, {"status": "PAID"})
    r2 = engine.run(flow, {"status": "REFUNDED"})
    assert not r2.node_cached.get("n1")
    assert calls["n"] == 2
    assert {r["status"] for r in r1.node_outputs["n1"].records} == {"PAID"}
    assert {r["status"] for r in r2.node_outputs["n1"].records} == {"REFUNDED"}

    # 回到第一组参数：LRU 未淘汰，条目仍在 → 命中且结果正确
    r3 = engine.run(flow, {"status": "PAID"})
    assert r3.node_cached["n1"] is True
    assert calls["n"] == 2
    assert {r["status"] for r in r3.node_outputs["n1"].records} == {"PAID"}


# ---------- 过期失效 ----------

def test_cache_ttl_expiry_invalidates(external_db):
    """TTL 过期即失效：过期后同参重新执行。"""
    clock = FakeClock()
    engine, calls = _counting_engine(external_db, ResultCache(clock=clock))
    flow = _sql_flow(ttl=10)

    engine.run(flow, {"status": "PAID"})
    clock.advance(9)  # TTL 内
    r2 = engine.run(flow, {"status": "PAID"})
    assert r2.node_cached["n1"] is True
    assert calls["n"] == 1

    clock.advance(2)  # 累计 11s > TTL 10s
    r3 = engine.run(flow, {"status": "PAID"})
    assert not r3.node_cached.get("n1")
    assert calls["n"] == 2


# ---------- 缓存帧隔离 ----------

def test_cached_frame_not_mutated_by_downstream(external_db):
    """命中返回深拷贝：下游 mutate 拿到的帧，不会污染缓存里的帧。"""
    engine, calls = _counting_engine(external_db, ResultCache())
    flow = _sql_flow()

    r1 = engine.run(flow, {"status": "PAID"})
    original_amount = r1.node_outputs["n1"].records[0]["amount"]
    assert calls["n"] == 1

    # 第二次同参运行命中缓存，拿到的是缓存帧的深拷贝
    r2 = engine.run(flow, {"status": "PAID"})
    assert r2.node_cached["n1"] is True
    # 模拟下游恶意/意外 mutate：直接改这次拿到的节点输出
    r2.node_outputs["n1"].records[0]["amount"] = 999999

    # 第三次同参运行：缓存帧未被污染，仍是原始值
    r3 = engine.run(flow, {"status": "PAID"})
    assert r3.node_cached["n1"] is True
    assert r3.node_outputs["n1"].records[0]["amount"] == original_amount
    assert r3.output["records"][0]["amount"] == original_amount
    assert calls["n"] == 1  # 全程只真正执行了一次 SQL


# ---------- LRU 淘汰 ----------

def test_cache_lru_eviction(external_db):
    """超过 max_entries 后淘汰最久未使用条目。"""
    engine, calls = _counting_engine(external_db, ResultCache(max_entries=2))
    flow = _sql_flow()

    engine.run(flow, {"status": "PAID"})
    engine.run(flow, {"status": "REFUNDED"})
    engine.run(flow, {"status": "PENDING"})  # 挤掉最早入的 PAID
    assert calls["n"] == 3

    r4 = engine.run(flow, {"status": "PAID"})  # 已被淘汰 → 重新执行
    assert not r4.node_cached.get("n1")
    assert calls["n"] == 4

    r5 = engine.run(flow, {"status": "PENDING"})  # 仍存活 → 命中
    assert r5.node_cached["n1"] is True
    assert calls["n"] == 4
