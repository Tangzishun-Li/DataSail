"""DSL 数据模型：流程定义 = nodes + edges，节点间传递统一数据帧 DataFrame。"""
from __future__ import annotations

from array import array
from collections.abc import Iterable
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from .lineage import Lineage, concat, project

# ---------- 运行取消（L2） ----------


class RunCancelled(Exception):
    """运行取消信号：引擎检查点命中取消请求时抛出。

    由 Engine.run 捕获并标记 result.cancelled=True（error 置「运行已取消」），
    调用方据此落 status='cancelled'（终态），不触发失败重试/失败通知。
    """


# ---------- 数据帧 ----------

NodeType = Literal[
    "start", "sql_source", "join", "transform", "branch", "output",
    "union", "constant", "script", "http_source", "csv_source",
    "excel_source", "note", "chart", "validate", "window", "subflow",
    "notify", "form_source",
]


class ColumnSchema(BaseModel):
    name: str
    type: str = "string"


class DataFrame(BaseModel):
    """节点间传递的统一数据帧。"""

    # 仅供同一次调试中下游定位错误。来源不入 schema、records、序列化结果。
    _lineage: Lineage | None = PrivateAttr(default=None)
    schema: list[ColumnSchema] = Field(default_factory=list)
    records: list[dict[str, Any]] = Field(default_factory=list)
    # W1 引擎护栏：结果超过 max_rows 被截断时置 True（JSON 序列化为 _truncated），
    # warning 携带「结果超过 N 行已截断」提示文案（试运行面板/开放端口可见）
    truncated: bool = Field(default=False, serialization_alias="_truncated")
    warning: str = ""
    # Run60-F：HTTP 数据源响应元数据——出站请求的状态码/响应头/耗时透出到
    # node_outputs 摘要，方便调试分页/限流/错误；非 HTTP 节点为 None
    http_status: int | None = None
    http_headers: dict[str, str] | None = None
    http_elapsed_ms: int | None = None

    @classmethod
    def from_records(cls, records: list[dict], *, lineage: Lineage | None = None) -> "DataFrame":
        # P1-3：入库即清理浮点噪声（round 6 位），保证结果/试运行/开放端口输出一致无噪声
        records = clean_records(records)
        schema: list[ColumnSchema] = []
        seen: set[str] = set()
        for rec in records:
            for k, v in rec.items():
                if k not in seen:
                    seen.add(k)
                    schema.append(ColumnSchema(name=k, type=_pytype(v)))
        frame = cls(schema=schema, records=records)
        if lineage is not None:
            frame._lineage = lineage
        return frame

    @classmethod
    def empty(cls) -> "DataFrame":
        return cls()

    def take(self, indices: Iterable[int]) -> "DataFrame":
        """按位置选行，内容相同的记录也能区分原始行号。"""
        if self._lineage is None:
            return DataFrame.from_records([self.records[i] for i in indices])
        rows = indices if isinstance(indices, (range, array)) else array("I", indices)
        return DataFrame.from_records(
            [self.records[i] for i in rows], lineage=project(self._lineage, rows),
        )

    def concat(self, other: "DataFrame") -> "DataFrame":
        """合并两个数据帧（多入边场景）。schema 取并集，类型冲突取后出现的。"""
        merged = self.model_copy(deep=True)
        names = {c.name for c in merged.schema}
        for c in other.schema:
            if c.name not in names:
                merged.schema.append(c)
                names.add(c.name)
        merged.records.extend(other.records)
        merged._lineage = concat(self._lineage, len(self.records), other._lineage)
        # W1：截断标记沿数据流传递（任一侧截断即整体截断，warning 取先出现的）
        merged.truncated = self.truncated or other.truncated
        merged.warning = self.warning or other.warning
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


def clean_value(v: Any) -> Any:
    """消除浮点噪声：SQLite REAL / 累加产生的 12779.609999999999 统一保留 6 位小数。"""
    if isinstance(v, float):
        return round(v, 6)
    return v


def clean_records(records: list[dict]) -> list[dict]:
    """逐行清理浮点噪声（from_records 与直构 DataFrame 的节点执行器共用）。"""
    return [{k: clean_value(v) for k, v in rec.items()} for rec in records]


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
    # P1-4：模板骨架允许数据源为空（int | None），运行期由 provider 给出可读提示
    datasource_id: int | None = None
    sql: str
    # 参数名 -> 来源表达式（如 "input.status" / "input.min_amount" / 常量）
    params: dict[str, str] = Field(default_factory=dict)
    # E3：结果缓存有效期（秒），0 = 关闭；同参数组合在 TTL 内复用结果，避免重复压库
    cache_ttl: int = Field(default=0, ge=0)
    # W1 SQL 护栏：执行超时（秒，0=不限，默认 30）；结果行数上限（0=不限，默认 5 万，超出截断并提示）
    timeout: float = Field(default=30.0, ge=0)
    max_rows: int = Field(default=50000, ge=0)
    # W8：示例数据（mock）模式——mock_rows > 0 时不连接数据库，
    # 按 mock_columns 字段字典生成 N 行确定性假数据（种子 = flow_id+node_id，可复现）
    mock_rows: int = Field(default=0, ge=0)
    mock_columns: list["MockColumn"] = Field(default_factory=list)


class MockColumn(BaseModel):
    """示例数据模式的字段字典：name + 类型（string/number/date/bool）。

    mock_columns 未声明时，引擎从 SQL SELECT 投影列表解析列名（类型默认 string）。
    """

    name: str
    type: Literal["string", "number", "date", "bool"] = "string"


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
    func: Literal[
        "sum", "avg", "min", "max", "count", "count_distinct",
        "median", "percentile", "string_agg", "first", "last",
        "array_agg", "variance", "stddev", "mode", "skew", "kurtosis", "product",
    ]
    as_: str = Field(default="", alias="as")
    # Run60-A 新函数专属配置（对其它函数无影响）：
    #   percentile_p: percentile 分位点（0-100，线性插值，默认 50 = 中位数）
    #   separator:    string_agg / array_agg 拼接分隔符（string_agg 默认逗号，array_agg 不使用）
    #   order_by:     first/last 组内排序（SortField 列表；缺省 = 输入顺序）
    percentile_p: float = Field(default=50.0, ge=0, le=100)
    separator: str = ","
    order_by: list["SortField"] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_percentile(self):
        if self.func == "percentile" and not (0 <= self.percentile_p <= 100):
            raise ValueError("percentile 的 p 值需要在 0-100 之间")
        return self


class ComputeExpr(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    as_: str = Field(alias="as")
    expr: str


class SortField(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    field: str
    order: Literal["asc", "desc"] = "asc"


class FillSpec(BaseModel):
    """Run60-B 空值填充：单列填充策略。"""

    field: str
    strategy: Literal["value", "ffill", "bfill", "mean", "median"] = "value"
    # value 策略的填充常量（其余策略忽略）
    value: Any = None

    @model_validator(mode="after")
    def _check(self):
        if not self.field.strip():
            raise ValueError("空值填充需要提供字段名（field）")
        return self


class ConditionalRule(BaseModel):
    """Run61-C 条件赋值规则：按顺序匹配 when 条件，首个命中写 then 值。"""

    model_config = ConfigDict(populate_by_name=True)

    when: str
    then: Any = None
    else_: Any = Field(default=None, alias="else")

    @model_validator(mode="after")
    def _check(self):
        if not self.when.strip():
            raise ValueError("条件赋值 when 不能为空")
        return self


class TransformConfig(BaseModel):
    operation: Literal["map", "filter", "aggregate", "dedup", "compute", "sort", "limit", "sample", "pivot", "unpivot", "flatten", "fill", "conditional", "split_rows", "rolling", "reindex"]
    # map
    fields: list[MapField] = Field(default_factory=list)
    # filter
    rules: list[FilterRule] = Field(default_factory=list)
    # aggregate / pivot
    group_by: list[str] = Field(default_factory=list)
    aggregations: list[Aggregation] = Field(default_factory=list)
    # dedup
    dedup_on: list[str] = Field(default_factory=list)
    # dedup 保留策略（Run60-D）：first = 保留首行（原行为，输入序输出）；
    # last = 保留尾行。dedup_order_by 为 last 时的排序依据（SortField 列表，
    # 多字段按顺序生效）：先按 order_by 排序再取每组最后一行（升序取组内
    # 最大、降序取组内最小）；order_by 为空时按输入顺序保留每组最后一次出现。
    # first 策略忽略 dedup_order_by。两组输出皆按各组首见序（pandas
    # drop_duplicates(keep=first/last) 语义）。
    dedup_strategy: Literal["first", "last"] = "first"
    dedup_order_by: list[SortField] = Field(default_factory=list)
    # compute
    expressions: list[ComputeExpr] = Field(default_factory=list)
    # sort
    sort_by: list[SortField] = Field(default_factory=list)
    # limit（支持数字或表达式字符串，如 "input.top_n"，运行时按参数解析）
    limit: int | str = 0
    offset: int = 0
    # sample（随机抽样，Run57-C）：n 行数优先（精确取 n 行），pct 比例兜底
    # （0-100，按全量行数比例向上取整 ceil）；seed 固定可复现（random.Random(seed)），
    # null/缺省 = 每次随机。n 或 pct 计算结果超过全量行数时按全量返回（上限保护）。
    n: Optional[int] = None
    pct: Optional[float] = None
    seed: Optional[int] = None
    # pivot（行转列，Run59-A）：长表转宽表
    #   group_by    保留列（分组键，与 aggregate 共用字段）
    #   pivot_field 做列头的字段（其唯一值 → 动态列名）
    #   value_field 做值的字段（按 agg 聚合填充单元格）
    #   agg         聚合方式：sum/avg/count/min/max（缺省 sum）
    pivot_field: str = ""
    value_field: str = ""
    agg: Literal["sum", "avg", "count", "min", "max"] = "sum"
    # unpivot（列转行，Run59-A）：宽表转长表
    #   id_fields   保留列（每行展开时原样透传）
    #   value_fields 要展开的列（每列 → 一行 key/value）
    #   key_name    键列名（缺省 variable）
    #   value_name  值列名（缺省 value）
    id_fields: list[str] = Field(default_factory=list)
    value_fields: list[str] = Field(default_factory=list)
    key_name: str = "variable"
    value_name: str = "value"
    # flatten（Run59-C：展开嵌套 JSON/数组）：flatten_separator 点号分隔嵌套键
    # （"." 默认；自定义如 "__" 防键名冲突）；flatten_arrays 数组处理策略：
    #   expand = 每个元素一行（笛卡尔展开，无数组的字段复制到每行）
    #   json   = 数组整体保留为 JSON 字符串（如 "[1, 2]"）
    #   index  = 列名带下标（tags[0]/tags[1]）
    flatten_separator: str = "."
    flatten_arrays: Literal["expand", "json", "index"] = "expand"
    # fill（Run60-B 空值填充）：整列级空值填充，每列一条 FillSpec
    #   策略 strategy：
    #     value  用户指定常量（fill_value，任意 JSON 标量）
    #     ffill  前值填充（pad：沿用最近一个非空值，开头连续空保持 None）
    #     bfill  后值填充（backfill：沿用最近一个非空值，结尾连续空保持 None）
    #     mean   列均值（仅数值列；全空列保持 None）
    #     median 列中位数（仅数值列；全空列保持 None）
    fill_fields: list[FillSpec] = Field(default_factory=list)
    # conditional（Run61-C 条件赋值 case/when）：按顺序匹配 when 条件，
    # 首个命中行写 then 值到输出列（列名 = alias，默认 "condition"），
    # 无匹配时用 else_ 值（默认 None）
    conditional_rules: list[ConditionalRule] = Field(default_factory=list)
    conditional_alias: str = "condition"
    # split_rows（Run64-A）：分列展开/一列拆多行
    #   split_rows_field      要展开的字段名（必填）
    #   split_rows_separator  分隔符（默认 ","）
    #   split_rows_output     输出列名（默认 "value"）
    split_rows_field: str = ""
    split_rows_separator: str = ","
    split_rows_output: str = "value"
    # rolling（Run63-A 滑动窗口聚合）：
    #   rolling_func       聚合函数：moving_avg / moving_sum / moving_count
    #   rolling_field      聚合字段（取值列名）
    #   rolling_window     窗口大小（行数，含当前行，向前取 window 行）
    #   rolling_min_periods 最少需要多少个非空值才计算（不足时输出 None）
    rolling_func: Literal["moving_avg", "moving_sum", "moving_count"] = "moving_avg"
    rolling_field: str = ""
    rolling_window: int = Field(default=7, ge=1)
    rolling_min_periods: int = Field(default=1, ge=1)
    # reindex（Run63-E 分组重编号）：每行生成分组内连续编号
    reindex_group_by: list[str] = Field(default_factory=list)
    reindex_order_by: list[SortField] = Field(default_factory=list)
    reindex_start: int = 1
    reindex_alias: str = "row_index"

    @model_validator(mode="after")
    def _check_sample(self):
        if self.operation == "sample":
            if self.n is None and self.pct is None:
                raise ValueError("随机抽样需要提供 n（行数）或 pct（比例），至少一个")
            if self.n is not None and self.n < 0:
                raise ValueError("随机抽样的 n 需要是非负整数")
            if self.pct is not None and not (0 <= self.pct <= 100):
                raise ValueError("随机抽样的 pct 需要在 0-100 之间")
        elif self.operation == "flatten":
            if not self.flatten_separator.strip():
                raise ValueError("展开嵌套需要非空的 separator（默认 .）")
        elif self.operation == "fill":
            if not self.fill_fields:
                raise ValueError("空值填充需要至少提供一个字段（fill_fields）")
        elif self.operation == "conditional":
            if not self.conditional_rules:
                raise ValueError("条件赋值需要至少提供一条规则（conditional_rules）")
        elif self.operation == "split_rows":
            if not self.split_rows_field.strip():
                raise ValueError("分列展开 split_rows 需要提供要展开的字段（split_rows_field）")
        elif self.operation == "rolling":
            if not self.rolling_field.strip():
                raise ValueError("滑动窗口聚合需要提供聚合字段（rolling_field）")
        return self

    @model_validator(mode="after")
    def _check_pivot_unpivot(self):
        if self.operation == "pivot":
            if not self.pivot_field.strip():
                raise ValueError("行转列 pivot 需要提供做列头的字段（pivot_field）")
            if not self.value_field.strip():
                raise ValueError("行转列 pivot 需要提供做值的字段（value_field）")
        elif self.operation == "unpivot":
            if not self.value_fields:
                raise ValueError("列转行 unpivot 需要提供要展开的字段（value_fields）")
            if not self.key_name.strip():
                raise ValueError("列转行 unpivot 的键列名（key_name）不能为空")
            if not self.value_name.strip():
                raise ValueError("列转行 unpivot 的值列名（value_name）不能为空")
        return self


class JoinConfig(BaseModel):
    """连接节点：按 key 合并两个上游节点的输出。

    left_node / right_node 直接引用节点 id（显式、不依赖连线顺序）。
    right_prefix 非空时右侧字段统一加前缀；留空且字段名与左侧冲突时自动加 "r_"。
    重命名后仍与左表冲突（左表已存在 r_xxx / 前缀列）时追加 _2/_3 序号保唯一。

    join_type（Run60-C）：
      inner 内连接（只保留左右都命中的行）
      left  左连接（保留左侧全部行，右侧缺失补 None）
      right 右连接（保留右侧全部行，左侧缺失补 None——翻转 left 语义）
      full  全连接（左右未命中均补 None）
      cross 笛卡尔积（左行 × 右行，需 max_rows 上限保护，默认 10000，超出截断并提示）
    """

    left_node: str
    right_node: str
    join_type: Literal["inner", "left", "right", "full", "cross"] = "inner"
    left_key: str
    right_key: str
    right_prefix: str = ""
    # Run60-C cross 笛卡尔积行数上限（0 = 不限；默认 10000，超出截断并提示）。
    # 与其他连接类型共用该字段（right/full 最多为左+右行数，通常不触发）。
    max_rows: int = Field(default=10000, ge=0)


class BranchConfig(BaseModel):
    # 逐条记录求值的条件表达式
    condition: str
    # 可选：从记录取值注入条件表达式的局部变量
    variables: dict[str, str] = Field(default_factory=dict)


class OutputField(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    field: str
    as_: str = Field(default="", alias="as")
    # Run62-E 字段格式化
    decimal_places: int | None = None        # 数值小数位数
    date_format: str | None = None           # 日期格式化模板
    string_max_length: int | None = None     # 字符串最大长度（超出截断 + "…")


class OutputConfig(BaseModel):
    # 为空 = 原样输出全部字段
    fields: list[OutputField] = Field(default_factory=list)


class UnionConfig(BaseModel):
    """集合运算节点：合并多个上游输出。

    operation:
      - union:      全部记录合并（自动按字段名对齐，缺字段补 null）
      - intersect:  只保留「第一个输入」中出现在其余所有输入里的记录（按字段子集匹配）
      - except:     保留「第一个输入」中未出现在其余任何输入里的记录
    注意：union 是集合并集（不去重）；需要去重请在后接 transform(dedup)。
    """

    operation: Literal["union", "intersect", "except"] = "union"


class ConstantConfig(BaseModel):
    """常量/手工数据节点：直接内联一组行，可被下游 join/union 引用。

    fields 声明列名与顺序（空则从 rows 推断）；rows 为数据行。
    """

    fields: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)


# Run40-A：脚本节点代码长度上限（20KB，超限 422）
SCRIPT_CODE_MAX_LEN = 20 * 1024


class ScriptConfig(BaseModel):
    """脚本节点（Run40-A：自定义 Python 代码，受限沙箱执行）。

    两种模式，code 非空时优先：
    - code 模式（新）：多行 Python 代码。输入帧绑定变量 data（list[dict]，无上游
      时 data=[]），「开始」节点参数绑定 params（dict）；把最终结果赋给 data
      （必须是 list[dict]）。沙箱约束：仅白名单内置函数（len/str/int/float/
      sorted/zip/round 等），禁 import/open/exec/eval/compile 与文件/网络/OS
      访问；执行超时 2 秒硬中断；输出上限 10000 行截断；异常报
      「CodeError line N: msg」（用户可见行号）。
      例: result = []
          for r in data:
              result.append({**r, "gross": r["price"] * r["qty"]})
          data = result
    - expressions 模式（旧，兼容存量 DSL/模板）：逐条表达式顺序求值，每条可用前
      一条的结果（与 transform.compute 同一实现）。安全约束与 filter/compute
      一致：AST 白名单沙箱，禁止属性访问与方法调用。
    """

    code: str = ""
    expressions: list[ComputeExpr] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self):
        if len(self.code) > SCRIPT_CODE_MAX_LEN:
            raise ValueError(f"脚本代码超过长度上限 {SCRIPT_CODE_MAX_LEN} 字符")
        return self


class WindowOrderField(BaseModel):
    """窗口节点排序键：单行 {field, direction}。"""

    model_config = ConfigDict(populate_by_name=True)
    field: str
    direction: Literal["asc", "desc"] = "asc"


class WindowConfig(BaseModel):
    """窗口函数节点：over() 分区排序语义。

    function:
      - row_number:  分区内 1 起连续编号（唯一）
      - rank:        并列同号、后续跳号（1,1,3）
      - dense_rank:  并列同号、后续不跳号（1,1,2）
      - lag:         取排序后前 offset 行 field 的值（越界填 default）
      - lead:        取排序后后 offset 行 field 的值（越界填 default）
      - running_sum:  分区内按 order_by 排序后累计求和（到当前行为止的所有值之和）
      - running_avg:  分区内按 order_by 排序后累计平均（到当前行为止的所有值的平均）
      - running_count: 分区内按 order_by 排序后累计计数（到当前行为止的行数，按分区重置）
      - ntile:        分区内按 order_by 排序后等频分桶，输出桶号 1~n（余数分配到前几桶）
      - first_value:  取窗口框架内第一行的 field 值（默认到当前行为止）
      - last_value:   取窗口框架内最后一行的 field 值（即当前行）
      - percent_rank:  百分位排名（SQL PERCENT_RANK），值域 [0, 1]
    partition_by 为空 = 全表一个分区；order_by 为空 = 保持输入行序（rank 全并列）。
    lag/lead 的 field 为空时取第一个排序字段；两者都为空则报错。
    running_sum/running_avg/running_count 需要 order_by（排序确定累计顺序）+ field（取值字段）。
    ntile 需要 order_by（排序确定分桶顺序）；first_value/last_value 需要 field（取值字段）。
    输出 = 原帧 + 追加 alias 列，行序与输入一致（与 SQL 窗口一致）。
    """

    function: Literal["row_number", "rank", "dense_rank", "lag", "lead", "running_sum", "running_avg", "running_count", "ntile", "first_value", "last_value", "percent_rank"]
    partition_by: list[str] = Field(default_factory=list)
    order_by: list[WindowOrderField] = Field(default_factory=list)
    # 输出列名（必填）
    alias: str = ""
    # ntile 专属：分桶数（≥ 2）
    n_buckets: int = Field(default=4, ge=2)
    # lag/lead 专属：取值字段（空 = 第一个排序字段）与偏移/缺省值
    field: str = ""
    offset: int = 1
    default: Any = None

    @model_validator(mode="after")
    def _check(self):
        if not self.alias.strip():
            raise ValueError("窗口函数节点缺少输出列名（alias 必填）")
        if self.function in ("lag", "lead"):
            if self.offset < 1:
                raise ValueError(f"{self.function} 的 offset 必须 ≥ 1，收到: {self.offset}")
            if not self.field.strip() and not self.order_by:
                raise ValueError(f"{self.function} 需要取值字段 field 或排序字段 order_by（至少一项）")
        if self.function in ("running_sum", "running_avg", "running_count"):
            if not self.order_by:
                raise ValueError(f"{self.function} 需要 order_by（排序确定累计顺序）")
            if not self.field.strip():
                raise ValueError(f"{self.function} 需要 field（取值字段）")
        if self.function == "ntile":
            if not self.order_by:
                raise ValueError("ntile 需要 order_by（排序确定分桶顺序）")
        if self.function in ("first_value", "last_value"):
            if not self.field.strip():
                raise ValueError(f"{self.function} 需要 field（取值字段）")
        for f in self.partition_by:
            if not f.strip():
                raise ValueError("分区字段（partition_by）不能包含空字段名")
        for o in self.order_by:
            if not o.field.strip():
                raise ValueError("排序字段（order_by）不能包含空字段名")
        return self


class HttpSourceConfig(BaseModel):
    """HTTP 请求节点：调用外部 REST API，JSON 响应自动转为数据帧。

    url / headers / body 中可用 {{name}} 引用开始节点参数（经 params 映射取值）。
    响应解析规则：
      - data_path 为空时：JSON 数组 → 多行；JSON 对象 → 单行
      - data_path 非空（如 "data.items"）：先按点路径提取再按上述规则解析

    Run38-A 分页抓取（默认关闭，老 DSL 零感知）：
      pagination = "none" 走单次请求（与旧行为逐字节一致）；
      "offset"  循环翻页：每轮 URL 写 offset_param（偏移 = 页序号×page_size）
                或 page_param（页码 1/2/3…），page_size > 0 时同时写
                page_size_param=page_size；直到返回行数 < page_size（页大小
                为 0 时按空页判定）或达到 max_pages；
      "cursor"  循环翻页：每轮把上一轮响应里探测到的游标写入 cursor_param，
                无游标/游标为空停止；
      "next_url" 循环翻页：按 next_url_path 取响应中的下一页完整 URL 直接请求，
                无值停止；下一页 URL 与当前 URL 字节相同立即停止（防死循环）。
    ssl_verify=False 时跳过证书校验（仅限内网自签证书的可信环境，默认开启校验）。
    """

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str
    headers: dict[str, str] = Field(default_factory=dict)
    body: str = ""
    # 模板参数名 -> 来源表达式（"input.xxx" / 常量）
    params: dict[str, str] = Field(default_factory=dict)
    # 响应提取路径（点分路径，如 "data.items"；空 = 响应整体）
    data_path: str = ""
    timeout: float = 10.0
    # ---------- Run38-A：分页抓取（默认 none = 关闭，老 DSL 零感知） ----------
    pagination: Literal["none", "offset", "cursor", "next_url"] = "none"
    # 每页条数；0 = 用接口默认页大小（offset 模式按空页判定结束）
    page_size: int = 0
    # offset 模式的每页条数参数名（limit / page_size 二选一；page_size>0 时写入 URL）
    page_size_param: str = "limit"
    # offset 模式偏移参数名（值 = 页序号 × page_size）
    offset_param: str = "offset"
    # offset 模式页码参数名（非空时按页码 1/2/3… 翻页，替代偏移量）
    page_param: str = ""
    # cursor 模式游标参数名（游标值自动从响应探测 next_cursor/next/cursor 等键）
    cursor_param: str = "cursor"
    # next_url 模式响应中下一页 URL 的点分路径（如 "data.next"；空 = 自动探测
    # "next" / "next_url" / "links.next" 键）
    next_url_path: str = ""
    # 循环页数上限（防死循环；达到时置 warning「已达最大页数 N」）
    max_pages: int = Field(default=10, ge=1, le=100)
    # HTTPS 证书校验开关（默认开；内网自签证书 API 可关闭，仅限可信环境）
    ssl_verify: bool = True


class CsvSourceConfig(BaseModel):
    """CSV 数据节点：粘贴 CSV 文本即成为数据源（无需数据库）。

    has_header=True 时首行为列名；否则自动命名 col0/col1/...。
    单元格自动识别类型（int / float / 原样字符串）。
    encoding 仅对「字节流形式的 CSV」（excel_source 文件节点）生效：
    auto=自动检测（BOM→UTF-8→GB18030，检测失败回退 UTF-8 宽松解码并 warning）；
    粘贴文本（csv_text 已是 str）无编码问题，保持行为。
    """

    csv_text: str = ""
    delimiter: str = ","
    has_header: bool = True
    # 文件编码：auto / utf-8 / gbk / gb18030 / latin-1（仅字节流解析生效）
    encoding: str = "auto"


class ImportColumn(BaseModel):
    """原表列号从 0 开始，列名用于重新导入后识别顺序变化。"""

    index: int = Field(ge=0, strict=True)
    source: str
    target: str
    kind: Literal["auto", "text", "number"] = "auto"


class ImportFix(BaseModel):
    """行号为原文件行号（从 1 开始，包含表头和空行）。"""

    row: int = Field(ge=1, strict=True)
    index: int = Field(ge=0, strict=True)
    value: str = Field(max_length=32767)


class ImportSpec(BaseModel):
    mode: Literal["sales", "inventory", "custom"]
    columns: list[ImportColumn]
    fixes: list[ImportFix] = Field(default_factory=list)
    revision: str = ""


class ExcelSourceConfig(BaseModel):
    """Excel/CSV 文件数据节点（Run 13）：引用上传的文件资产，解析成数据帧。

    file_id 指向 /api/files 上传的文件（xlsx / csv，上限 10MB）；
    filename 保存原始文件名（决定解析方式：.csv 走 csv 模块，其余走 openpyxl）；
    sheet 为空时取第一个 sheet（xlsx 专用，csv 忽略）；
    has_header=True 时首行为列名。
    encoding 仅 .csv 分支生效（Windows Excel 另存 CSV 常见 GBK/GB18030）；
    xlsx 为 zip 二进制，忽略 encoding，行为不变。
    """

    file_id: int | None = None
    filename: str = ""
    sheet: str = ""
    has_header: bool = True
    # 文件编码：auto / utf-8 / gbk / gb18030 / latin-1（仅 .csv 生效，xlsx 忽略）
    encoding: str = "auto"
    # 仅导入向导创建的节点携带列映射和修正。原文件始终保留原值。
    import_spec: ImportSpec | None = None


class NoteConfig(BaseModel):
    """便签节点（Run 13）：纯注释，不参与数据流执行。

    仅编辑态渲染；引擎执行时直接跳过（不产生数据帧、不参与拓扑）。
    color / font_size / width / collapsed / icon 为画布样式偏好（前端透传，引擎不读取）。
    """

    text: str = ""
    # 预设底色：yellow / pink / blue / green
    color: str = "yellow"
    # 字号：sm / md / lg
    font_size: str = "md"
    # M4：便签宽度（px，默认 224，范围 160-480，前端收敛）
    width: int = 224
    # M4：折叠态（标题条常驻折叠按钮 / 选中浮条共用，随 DSL 持久化）
    collapsed: bool = False
    # M5：便签 emoji 图标（画布左上角 16px 渲染；空 = 无图标）
    icon: str = ""

class FormSourceConfig(BaseModel):
    """表单数据源配置（Run65-P1-5）：表单回复 → DataFrame（与 csv_source 同级数据源）。

    form_id 指向已创建的表单（forms 表）；mode 控制读取范围：
    - all: 读取全部回复（默认）
    - recent: 按 limit 倒序取最近 N 条
    - since: 按 ISO 时间戳增量读取（params.since / cfg.since_time 二选一）
    fields 为空时输出全部字段（answers 展开列 + 可选元数据列）；
    include_metadata=True 时追加 _submitted_at / _response_id / _ip 列；
    filter 为安全沙箱表达式（复用 safe_eval 语义），过滤展平后的行。
    """

    form_id: int
    mode: Literal["all", "recent", "since"] = "all"
    limit: int = Field(default=10000, ge=0, le=100000)
    fields: list[str] = Field(default_factory=list)  # 空 = 全部
    include_metadata: bool = True
    filter: str = ""
    since_time: str = ""  # ISO 格式时间戳（mode="since" 时生效）

class SubflowConfig(BaseModel):
    """不指定版本时沿用原来的草稿引用。固定版本只读取指定的发布定义。"""

    target_flow_id: int = Field(..., gt=0, le=2**63 - 1, description="被引用的目标流程 id")
    target_version: str | None = Field(
        default=None, max_length=16, pattern=r"^(?:v[0-9]+(?:\.[0-9]+)*)?$",
        description="发布版本号，如 v2。留空时跟随草稿。",
    )

    @model_validator(mode="before")
    @classmethod
    def _check_flow_id(cls, data):
        # 旧客户端会发送字符串编号，布尔值不能被隐式转成流程 #1。
        if isinstance(data, dict):
            raw_id = data.get("target_flow_id")
            if isinstance(raw_id, bool) or (data.get("target_version") and isinstance(raw_id, float)):
                raise ValueError("目标流程编号须为正整数")
            if data.get("target_version") and isinstance(raw_id, str):
                # 固定引用必须能由数据库的版本清理保护查询无损识别。
                digits = raw_id.strip(" ").removeprefix("+")
                if not digits.isascii() or not digits.isdigit():
                    raise ValueError("固定版本的目标流程编号须为正整数")
        return data


class ChartSeries(BaseModel):
    """图表节点系列：一个数值字段对应一条柱/线/扇区。"""

    model_config = ConfigDict(populate_by_name=True)
    field: str
    # 聚合结果列名（默认即字段名）
    as_: str = Field(default="", alias="as")
    # 图例显示名（默认取 as_ 或 field）
    label: str = ""



class ChartConfig(BaseModel):
    """图表节点（输出类）：输入数据帧 + 图表配置 → 引擎侧聚合出图。

    chart_type: bar（柱状）/ line（折线）/ pie（饼图）
    x_field:   x 轴分组字段（饼图为分类字段）
    series:    数值字段列表（可多系列；pie 仅用第一个系列）
    aggregate: 聚合方式，聚合发生在引擎侧（sum/avg/count/min/max/median）

    输出结构 {schema, records, chart:{type, x, x_values, series[]}}，
    其中 chart 为可直接交给前端渲染的配置 JSON。
    """

    chart_type: Literal["bar", "line", "pie"] = "bar"
    x_field: str = ""
    series: list[ChartSeries] = Field(default_factory=list)
    aggregate: Literal["sum", "avg", "count", "min", "max", "median"] = "sum"




ValidateRuleType = Literal["not_null", "type", "range", "enum", "regex", "unique", "min_length", "max_length", "email", "phone", "url", "positive", "negative", "date", "ip_address", "credit_card"]


class ValidateRule(BaseModel):
    """数据校验规则（E1）。

    field: 待校验字段；type: 规则类型；params: 随类型变化的参数；msg: 自定义失败信息。
      - not_null:    无参数（字段值不能为 None/空）
      - type:        params.expect ∈ integer/float/string/boolean（期望数据类型）
      - range:       params.min / params.max 至少其一（数值区间，闭区间）
      - enum:        params.values 非空数组（允许值白名单）
      - regex:       params.pattern 合法正则（字符串匹配，re.search 语义）
      - unique:      无参数（字段值全局唯一；重复行计入 fail_count）
      - min_length:  params.min_length ≥ 0 整数（字符串最小长度，None 跳过）
      - max_length:  params.max_length ≥ 0 整数（字符串最大长度，None 跳过）
      - email:       无参数（RFC 5322 简化版正则匹配邮箱格式）
      - phone:       params.country 可选（默认 international；支持 cn 中国手机号/座机）
      - url:         params.schemes 可选（默认 ["http", "https"]；校验 URL 格式）
    """

    model_config = ConfigDict(populate_by_name=True)
    field: str
    type: ValidateRuleType
    params: dict[str, Any] = Field(default_factory=dict)
    msg: str = ""


class ValidateConfig(BaseModel):
    """数据校验节点（E1）：拒绝脏数据。

    mode:
      - report: 输出校验报告帧（每规则一行：field/rule/type/通过数/失败数/示例失败值）
      - rows:   输出异常行（原字段 + _errors 列，逗号分隔错误信息；全通过时输出空帧但保留 schema）
    """

    mode: Literal["report", "rows"] = "report"
    rules: list[ValidateRule] = Field(default_factory=list)


class NotifyConfig(BaseModel):
    """消息推送节点（B4）：把上游数据帧逐条渲染为消息并推送到外部通道。

    channel:
      - wecom:     企业微信机器人（官方 {msgtype:"text", text:{content}} 格式）
      - dingtalk:  钉钉机器人（与企微一致的 text 消息格式）
      - webhook:   通用 Webhook（template 为自定义 JSON 模板，渲染后作为请求体）
    url:          节点级 Webhook URL（直存节点配置，不做凭据库——凭据管理见 B4 可选收窄）
    template:     消息模板，支持 {{字段}} 引用上游记录字段：
                  - wecom/dingtalk 为纯文本消息内容（多行）
                  - webhook 为 JSON 模板（渲染后必须是合法 JSON 对象）
    max_messages: 单次运行最多推送条数（默认 20，防大帧刷爆通道）

    容错约定（参考 notify.py push_external_alert 风格）：空帧跳过不推送；
    渲染/推送失败（含非 2xx / 超时 / 网络错误）逐条跳过并在节点输出 warning
    汇总「成功/失败条数」，绝不阻断主流程；输出 = 上游数据帧原样透传。
    """

    channel: Literal["wecom", "dingtalk", "webhook"] = "wecom"
    url: str = ""
    template: str = ""
    max_messages: int = Field(default=20, ge=1, le=100)


class NodeConfig(BaseModel):
    """任意节点类型共用的 config 容器（按 type 再解析为具体配置）。"""

    raw: dict[str, Any] = Field(default_factory=dict)


class Node(BaseModel):
    id: str
    type: NodeType
    label: str = ""
    config: dict[str, Any] = Field(default_factory=dict)
    # Run32-C：节点禁用开关——disabled=True 时引擎跳过执行器、输出空数据帧
    # {schema: [], records: []} 并标记 skipped（node_status="skipped"，runs 详情
    # 可见「已跳过」）；不切断连线，下游节点照常执行（空输入语义由各节点既有行为决定）。
    # 默认 False（向后兼容：旧 DSL 无该字段按启用处理，行为不变）。
    # 兼容 Run21-D 遗留的 enabled 字段：enabled=False ≡ disabled=True（显式 disabled 优先）。
    disabled: bool = False

    @model_validator(mode="before")
    @classmethod
    def _legacy_enabled_alias(cls, data):
        if isinstance(data, dict) and "disabled" not in data and "enabled" in data:
            data = dict(data)
            data["disabled"] = not bool(data["enabled"])
        return data


class Edge(BaseModel):
    id: str
    source: str
    target: str
    # branch 节点专用：true / false 路由标记
    condition: Optional[bool] = None


class FlowGroup(BaseModel):
    """画布节点分组（仅前端可视组织，引擎执行忽略）。可选字段，老流程不写 groups 行为不变。"""

    id: str
    label: str = "分组"
    color: str = "#3b82f6"
    node_ids: list[str] = Field(default_factory=list)
    collapsed: bool = False


class Flow(BaseModel):
    id: Optional[int] = None
    name: str
    description: str = ""
    nodes: list[Node]
    edges: list[Edge]
    groups: list[FlowGroup] = Field(default_factory=list)

    def node_map(self) -> dict[str, Node]:
        return {n.id: n for n in self.nodes}


# ---------- 运行结果 ----------

class RunResult(BaseModel):
    flow_id: Optional[int] = None
    version: Optional[str] = None
    output: Any = None
    # 多输出节点：node_id -> 该节点最终输出（Run 13：输出节点 CSV 下载 / 多输出端点）
    outputs: dict[str, Any] = Field(default_factory=dict)
    # node_id -> 该节点的输出 DataFrame（debug run 用；禁用节点 = 空帧）
    node_outputs: dict[str, DataFrame] = Field(default_factory=dict)
    # 在节点执行时记录命中列。展示和落库时打码，不修改计算用的输入或缓存。
    node_masks: dict[str, list[str]] = Field(default_factory=dict, exclude=True)
    masked_frames: set[str] = Field(default_factory=set, exclude=True)
    # Run32-B：node_id -> 参数渲染后的最终 SQL（含参数真实值，仅展示用，敏感——
    # 落库后仅 owner/管理员可见，见 routers/runs.py get_run；不参与执行路径）
    node_sqls: dict[str, str] = Field(default_factory=dict)
    # node_id -> 执行状态：ok / error / skipped（Run 13：试运行节点着色；
    # Run32-C：skipped = 节点被禁用跳过执行，输出空帧；未出现在字典里 = 未执行）
    node_status: dict[str, str] = Field(default_factory=dict)
    # node_id -> 错误信息（失败节点）
    node_errors: dict[str, str] = Field(default_factory=dict)
    # 只由调试和历史记录按节点取出，不能随通用结果对外返回。
    node_issues: dict[str, dict[str, Any]] = Field(default_factory=dict, exclude=True)
    # node_id -> 耗时毫秒（Run 13：运行详情页节点耗时瀑布）
    node_durations: dict[str, int] = Field(default_factory=dict)
    # E3: node_id -> 该节点是否命中结果缓存（试运行「缓存命中」徽标）
    node_cached: dict[str, bool] = Field(default_factory=dict)
    # W8: node_id -> 该节点本次是否使用示例数据（mock）模式（试运行「示例数据」徽标）
    node_mocked: dict[str, bool] = Field(default_factory=dict)
    duration_ms: int = 0
    error: Optional[str] = None
    # L2：运行是否被用户取消（检查点命中 RunCancelled）。为 True 时 error 为「运行已取消」，
    # 调用方据此落 status='cancelled'（终态），与普通执行失败区分（不触发重试/失败通知）。
    cancelled: bool = False
