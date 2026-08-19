"""Run63-E 分组重编号 reindex 操作测试。

覆盖（对照验收清单）：
- test_basic_reindex: 全表一个分组，从 1 开始连续编号
- test_reindex_start_0: start=0 起始
- test_reindex_custom_alias: 自定义 alias
- test_reindex_group_by: group_by 分组内编号，每组独立从 start 递增
- test_reindex_order_by_asc: 组内按字段升序排序后编号
- test_reindex_order_by_desc: 组内按字段降序排序后编号
- test_reindex_order_by_multi: 多字段排序
- test_reindex_none_in_sort: 排序字段含 None（恒排最后）
- test_reindex_empty_input: 空输入返回空
- test_reindex_group_by_with_none: 分组字段含 None
- test_reindex_single_row: 单行输入
- test_reindex_preserves_original_fields: 原始字段保留
"""
from __future__ import annotations

from app.engine.dsl import DataFrame, SortField, TransformConfig
from app.engine.nodes import execute_transform


def _df(records: list[dict]) -> DataFrame:
    return DataFrame.from_records(records)


def _reindex(
    records: list[dict],
    group_by: list[str] | None = None,
    order_by: list[dict] | None = None,
    start: int = 1,
    alias: str = "row_index",
) -> list[dict]:
    cfg = TransformConfig(
        operation="reindex",
        reindex_group_by=group_by or [],
        reindex_order_by=[SortField(**s) for s in (order_by or [])],
        reindex_start=start,
        reindex_alias=alias,
    )
    return execute_transform(cfg, _df(records)).records


# ---------- 基本重编号（全表） ----------


class TestBasicReindex:
    """全表一个分组，从 1 开始连续编号。"""

    def test_basic_reindex(self):
        """全表编号 1,2,3。"""
        out = _reindex([{"a": 1}, {"a": 2}, {"a": 3}])
        assert [r["row_index"] for r in out] == [1, 2, 3]
        assert len(out) == 3

    def test_reindex_start_0(self):
        """start=0 起始编号。"""
        out = _reindex([{"a": 1}, {"a": 2}, {"a": 3}], start=0)
        assert [r["row_index"] for r in out] == [0, 1, 2]

    def test_reindex_custom_alias(self):
        """自定义 alias 列名。"""
        out = _reindex([{"a": 1}, {"a": 2}], alias="seq")
        assert [r["seq"] for r in out] == [1, 2]
        assert "row_index" not in out[0]

    def test_reindex_single_row(self):
        """单行输入。"""
        out = _reindex([{"a": 42}])
        assert out[0]["row_index"] == 1
        assert len(out) == 1


# ---------- group_by 分组编号 ----------


class TestGroupBy:
    """按 group_by 分组，每组独立编号。"""

    def test_reindex_group_by(self):
        """按 category 分组，每组独立编号。"""
        out = _reindex(
            [
                {"cat": "A", "v": 10},
                {"cat": "B", "v": 20},
                {"cat": "A", "v": 30},
                {"cat": "B", "v": 40},
                {"cat": "A", "v": 50},
            ],
            group_by=["cat"],
        )
        # A 组：3 行 → 1,2,3；B 组：2 行 → 1,2
        a_rows = [r for r in out if r["cat"] == "A"]
        b_rows = [r for r in out if r["cat"] == "B"]
        assert [r["row_index"] for r in a_rows] == [1, 2, 3]
        assert [r["row_index"] for r in b_rows] == [1, 2]

    def test_reindex_group_by_start_0(self):
        """分组 + start=0。"""
        out = _reindex(
            [
                {"cat": "X", "v": 1},
                {"cat": "Y", "v": 2},
                {"cat": "X", "v": 3},
            ],
            group_by=["cat"],
            start=0,
        )
        x_rows = [r for r in out if r["cat"] == "X"]
        y_rows = [r for r in out if r["cat"] == "Y"]
        assert [r["row_index"] for r in x_rows] == [0, 1]
        assert [r["row_index"] for r in y_rows] == [0]

    def test_reindex_group_by_multi_field(self):
        """多字段分组。"""
        out = _reindex(
            [
                {"a": 1, "b": "x", "v": 10},
                {"a": 1, "b": "y", "v": 20},
                {"a": 2, "b": "x", "v": 30},
            ],
            group_by=["a", "b"],
        )
        # 3 个分组各 1 行 → 各从 1 开始
        assert [r["row_index"] for r in out] == [1, 1, 1]

    def test_reindex_group_by_with_none(self):
        """分组字段含 None（独立成组）。"""
        out = _reindex(
            [
                {"cat": "A", "v": 1},
                {"cat": None, "v": 2},
                {"cat": "A", "v": 3},
            ],
            group_by=["cat"],
        )
        a_rows = [r for r in out if r["cat"] == "A"]
        none_rows = [r for r in out if r["cat"] is None]
        assert [r["row_index"] for r in a_rows] == [1, 2]
        assert [r["row_index"] for r in none_rows] == [1]


# ---------- order_by 排序后编号 ----------


class TestOrderBy:
    """组内按 order_by 排序后编号。"""

    def test_reindex_order_by_asc(self):
        """升序排序后编号。"""
        out = _reindex(
            [
                {"cat": "A", "v": 30},
                {"cat": "A", "v": 10},
                {"cat": "A", "v": 20},
            ],
            group_by=["cat"],
            order_by=[{"field": "v", "order": "asc"}],
        )
        # 排序后：10,20,30 → 编号 1,2,3
        a_rows = sorted([r for r in out if r["cat"] == "A"], key=lambda r: r["v"])
        assert [r["row_index"] for r in a_rows] == [1, 2, 3]

    def test_reindex_order_by_desc(self):
        """降序排序后编号。"""
        out = _reindex(
            [
                {"cat": "A", "v": 10},
                {"cat": "A", "v": 30},
                {"cat": "A", "v": 20},
            ],
            group_by=["cat"],
            order_by=[{"field": "v", "order": "desc"}],
        )
        # 降序：30,20,10 → 编号 1,2,3
        a_rows = sorted([r for r in out if r["cat"] == "A"], key=lambda r: -r["v"])
        assert [r["row_index"] for r in a_rows] == [1, 2, 3]

    def test_reindex_order_by_multi(self):
        """多字段排序。"""
        out = _reindex(
            [
                {"cat": "A", "x": 2, "y": "b"},
                {"cat": "A", "x": 1, "y": "a"},
                {"cat": "A", "x": 1, "y": "c"},
                {"cat": "A", "x": 2, "y": "a"},
            ],
            group_by=["cat"],
            order_by=[
                {"field": "x", "order": "asc"},
                {"field": "y", "order": "asc"},
            ],
        )
        # 排序：(1,a),(1,c),(2,a),(2,b) → 编号 1,2,3,4
        a_rows = [r for r in out if r["cat"] == "A"]
        assert [r["row_index"] for r in a_rows] == [1, 2, 3, 4]

    def test_reindex_none_in_sort(self):
        """排序字段含 None（恒排最后）。"""
        out = _reindex(
            [
                {"cat": "A", "v": 20},
                {"cat": "A", "v": None},
                {"cat": "A", "v": 10},
            ],
            group_by=["cat"],
            order_by=[{"field": "v", "order": "asc"}],
        )
        a_rows = [r for r in out if r["cat"] == "A"]
        # None 排最后：10,20,None → 编号 1,2,3
        assert [r["row_index"] for r in a_rows] == [1, 2, 3]

    def test_reindex_order_by_no_group(self):
        """无分组 + 排序。"""
        out = _reindex(
            [{"v": 30}, {"v": 10}, {"v": 20}],
            order_by=[{"field": "v", "order": "asc"}],
        )
        # 排序：10,20,30 → 编号 1,2,3
        assert [r["row_index"] for r in out] == [1, 2, 3]


# ---------- 边界与保留 ----------


class TestEdgeCases:
    """边界情况与原始字段保留。"""

    def test_reindex_empty_input(self):
        """空输入返回空。"""
        out = _reindex([])
        assert out == []

    def test_reindex_preserves_original_fields(self):
        """原始字段保留，只新增 row_index。"""
        out = _reindex([{"a": 1, "b": "x"}])
        assert out[0] == {"a": 1, "b": "x", "row_index": 1}

    def test_reindex_group_preserves_order(self):
        """分组后输出保持分组顺序（A 在 B 前）。"""
        out = _reindex(
            [
                {"cat": "B", "v": 1},
                {"cat": "A", "v": 2},
                {"cat": "B", "v": 3},
            ],
            group_by=["cat"],
        )
        # 分组排序后 A 在 B 前（字符串排序）
        cats = [r["cat"] for r in out]
        a_idx = cats.index("A")
        b_first_idx = cats.index("B")
        assert a_idx < b_first_idx
