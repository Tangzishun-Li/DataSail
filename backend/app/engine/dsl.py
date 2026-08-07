"""DSL 数据模型：流程定义 = nodes + edges，节点间传递统一数据帧 DataFrame。"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

# ---------- 数据帧 ----------

NodeType = Literal["start", "sql_source", "join", "transform", "branch", "output"]


class ColumnSchema(BaseModel):
    name: str
    type: str = "string"


class DataFrame(BaseModel):
    """节点间传递的统一数据帧。"""

    schema: list[ColumnSchema] = Field(default_factory=list)
    records: list[dict[str, Any]] = Field(default_factory=list)

    @classmethod
    def from_records(cls, records: list[dict]) -> "DataFrame":
        schema: list[ColumnSchema] = []
        seen: set[str] = set()
        for rec in records:
            for k, v in rec.items():
                if k not in seen:
                    seen.add(k)
                    schema.append(ColumnSchema(name=k, type=_pytype(v)))
        return cls(schema=schema, records=records)

    @classmethod
    def empty(cls) -> "DataFrame":
        return cls()

    def concat(self, other: "DataFrame") -> "DataFrame":
        """合并两个数据帧（多入边场景）。schema 取并集，类型冲突取后出现的。"""
        merged = self.model_copy(deep=True)
        names = {c.name for c in merged.schema}
        for c in other.schema:
            if c.name not in names:
                merged.schema.append(c)
                names.add(c.name)
        merged.records.extend(other.records)
        return merged

    @property
    def row_count(self) -> int:
        return len(self.records)


def _pytype(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "float"
    if isinstance(v, (list, dict)):
        return "json"
    return "string"


# ---------- 节点配置 ----------

class StartParam(BaseModel):
    """开始节点声明的请求参数。"""

    model_config = ConfigDict(populate_by_name=True)
    name: str
    type: Literal["string", "integer", "float", "boolean", "json"] = "string"
    required: bool = False
    default: Any = None
    description: str = ""


class StartConfig(BaseModel):
    params: list[StartParam] = Field(default_factory=list)


class SqlSourceConfig(BaseModel):
    datasource_id: int
    sql: str
    # 参数名 -> 来源表达式（如 "input.status" / "input.min_amount" / 常量）
    params: dict[str, str] = Field(default_factory=dict)


class MapField(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    field: str
    as_: str = Field(default="", alias="as")
    # 可选：目标类型转换
    cast: Optional[str] = None


class FilterRule(BaseModel):
    # 支持两种写法：
    #   1) expr: 单条记录上的 Python 表达式，如 "amount > 100"
    #   2) field/op/value 结构化：field=amount, op=gt, value=100
    expr: Optional[str] = None
    field: Optional[str] = None
    op: Optional[Literal["eq", "ne", "gt", "gte", "lt", "lte", "contains", "in", "not_in", "is_null", "not_null"]] = None
    value: Any = None

    @model_validator(mode="after")
    def _check(self):
        if self.expr is None and self.field is None:
            raise ValueError("FilterRule 需要 expr 或 field/op/value 二选一")
        return self


class Aggregation(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    field: str
    func: Literal["sum", "avg", "min", "max", "count", "count_distinct"]
    as_: str = Field(default="", alias="as")


class ComputeExpr(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    as_: str = Field(alias="as")
    expr: str


class SortField(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    field: str
    order: Literal["asc", "desc"] = "asc"


class TransformConfig(BaseModel):
    operation: Literal["map", "filter", "aggregate", "dedup", "compute", "sort", "limit"]
    # map
    fields: list[MapField] = Field(default_factory=list)
    # filter
    rules: list[FilterRule] = Field(default_factory=list)
    # aggregate
    group_by: list[str] = Field(default_factory=list)
    aggregations: list[Aggregation] = Field(default_factory=list)
    # dedup
    dedup_on: list[str] = Field(default_factory=list)
    # compute
    expressions: list[ComputeExpr] = Field(default_factory=list)
    # sort
    sort_by: list[SortField] = Field(default_factory=list)
    # limit
    limit: int = 0
    offset: int = 0


class JoinConfig(BaseModel):
    """连接节点：按 key 合并两个上游节点的输出。

    left_node / right_node 直接引用节点 id（显式、不依赖连线顺序）。
    right_prefix 非空时右侧字段统一加前缀；留空且字段名与左侧冲突时自动加 "r_"。
    """

    left_node: str
    right_node: str
    join_type: Literal["inner", "left"] = "inner"
    left_key: str
    right_key: str
    right_prefix: str = ""


class BranchConfig(BaseModel):
    # 逐条记录求值的条件表达式
    condition: str
    # 可选：从记录取值注入条件表达式的局部变量
    variables: dict[str, str] = Field(default_factory=dict)


class OutputField(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    field: str
    as_: str = Field(default="", alias="as")


class OutputConfig(BaseModel):
    # 为空 = 原样输出全部字段
    fields: list[OutputField] = Field(default_factory=list)


class NodeConfig(BaseModel):
    """任意节点类型共用的 config 容器（按 type 再解析为具体配置）。"""

    raw: dict[str, Any] = Field(default_factory=dict)


class Node(BaseModel):
    id: str
    type: NodeType
    label: str = ""
    config: dict[str, Any] = Field(default_factory=dict)


class Edge(BaseModel):
    id: str
    source: str
    target: str
    # branch 节点专用：true / false 路由标记
    condition: Optional[bool] = None


class Flow(BaseModel):
    id: Optional[int] = None
    name: str
    description: str = ""
    nodes: list[Node]
    edges: list[Edge]

    def node_map(self) -> dict[str, Node]:
        return {n.id: n for n in self.nodes}


# ---------- 运行结果 ----------

class RunResult(BaseModel):
    flow_id: Optional[int] = None
    version: Optional[str] = None
    output: Any = None
    # node_id -> 该节点的输出 DataFrame（debug run 用）
    node_outputs: dict[str, DataFrame] = Field(default_factory=dict)
    duration_ms: int = 0
    error: Optional[str] = None
