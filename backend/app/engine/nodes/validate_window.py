'''validate（E1 数据校验）与 window（E2 窗口函数）节点执行器。
自 main 的 E1/E2 批次移植（main 侧实现位于单文件 nodes.py，A6 拆包后补回）。'''
from __future__ import annotations

import ipaddress
import re
from array import array
from collections import Counter
from datetime import datetime
from functools import cmp_to_key
from typing import Any, Callable

from ..dsl import (
    ColumnSchema, DataFrame, ValidateConfig, ValidateRule, WindowConfig, WindowOrderField,
)
from ..lineage import Lineage, project

# ---------- validate（E1：数据校验节点） ----------


def execute_validate(cfg: ValidateConfig, df: DataFrame) -> DataFrame:
    """数据校验节点：按规则逐行检查，拒绝脏数据。

    mode='report'：校验报告帧，每规则一行（field/rule/type/pass_count/fail_count/sample_fail_values）；
    mode='rows'：异常行（原字段 + _errors 列，逗号分隔错误信息）；全部通过时输出空帧但保留 schema。

    规则语义（value 取记录字段，缺失视为 None）：
      - not_null:    None / 空字符串 判失败
      - type:        params.expect ∈ integer/float/string/boolean（bool 不算 integer/float）
      - range:       params.min / params.max 闭区间，至少一侧；非数值判失败
      - enum:        params.values 白名单，值不在其中判失败
      - regex:       params.pattern 用 re.search 匹配字符串；非字符串判失败
      - unique:      全列范围检查值唯一（重复行判失败）；None 重复也算重复
      - min_length:  str(value) 长度 >= params.min_length；None 跳过
      - max_length:  str(value) 长度 <= params.max_length；None 跳过
    """
    if cfg.mode == "rows":
        return _validate_rows(cfg, df)
    return _validate_report(cfg, df)


def _col_value_counts(df: DataFrame, field: str) -> Counter[Any]:
    """整列值频次统计（用于 unique 规则全列扫描）。"""
    return Counter(rec.get(field) for rec in df.records)


def _validate_report(cfg: ValidateConfig, df: DataFrame) -> DataFrame:
    records: list[dict[str, Any]] = []
    for rule in cfg.rules:
        col_counts = _col_value_counts(df, rule.field) if rule.type == "unique" else None
        compiled = _compile_rule(rule)
        fail_values: list[Any] = []
        pass_count = fail_count = 0
        for rec in df.records:
            if _check_rule(compiled, rec.get(rule.field), col_value_counts=col_counts):
                pass_count += 1
            else:
                fail_count += 1
                if len(fail_values) < 5:
                    fail_values.append(rec.get(rule.field))
        records.append({
            "field": rule.field,
            "rule": rule.type,
            "type": _rule_param_summary(rule),
            "pass_count": pass_count,
            "fail_count": fail_count,
            "sample_fail_values": fail_values,
        })
    return DataFrame.from_records(records)


def _validate_rows(cfg: ValidateConfig, df: DataFrame) -> DataFrame:
    compiled = [_compile_rule(r) for r in cfg.rules]
    # 预算每字段 value_counts（用于 unique 规则）
    field_counts: dict[str, Counter[Any]] = {}
    for rule in cfg.rules:
        if rule.type == "unique" and rule.field not in field_counts:
            field_counts[rule.field] = _col_value_counts(df, rule.field)
    out: list[dict[str, Any]] = []
    rows = array("I") if df._lineage is not None else None
    for i, rec in enumerate(df.records):
        errors: list[str] = []
        for rule, checker in zip(cfg.rules, compiled):
            col_counts = field_counts.get(rule.field) if rule.type == "unique" else None
            if not _check_rule(checker, rec.get(rule.field), col_value_counts=col_counts):
                errors.append(_rule_message(rule, rec.get(rule.field)))
        if errors:
            row = dict(rec)
            row["_errors"] = ", ".join(errors)
            out.append(row)
            if rows is not None:
                rows.append(i)
    # 全部通过：输出空帧但保留 schema（含 _errors 列，与有异常时的形状一致）
    names = [c.name for c in df.schema] + ["_errors"]
    if out:
        return DataFrame.from_records(out, lineage=project(df._lineage, rows, {"_errors": ()}))
    return DataFrame(
        schema=[ColumnSchema(name=n, type="string" if n == "_errors" else _schema_type(n, df)) for n in names],
        records=[],
    )


def _schema_type(name: str, df: DataFrame) -> str:
    for c in df.schema:
        if c.name == name:
            return c.type
    return "string"


def _compile_rule(rule: ValidateRule) -> dict[str, Any]:
    """预编译规则参数：正则提前编译，非法 pattern 直接给出可读错误。"""
    compiled: dict[str, Any] = {"rule": rule, "expect": rule.params.get("expect")}
    if rule.type == "regex":
        pattern = rule.params.get("pattern", "")
        try:
            compiled["regex"] = re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"校验规则「{rule.field}」的正则不合法: {pattern!r}（{exc}）") from exc
    if rule.type == "min_length":
        compiled["min_len"] = rule.params.get("min_length")
    if rule.type == "max_length":
        compiled["max_len"] = rule.params.get("max_length")
    # --- format rules: email / phone / url ---
    if rule.type == "email":
        compiled["regex"] = re.compile(
            r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
        )
    if rule.type == "phone":
        country = rule.params.get("country", "international")
        if country == "cn":
            # 中国手机号 11 位 / 座机 0+区号+号码
            compiled["regex"] = re.compile(
                r"^(1[3-9]\d{9}|0\d{2,3}-?\d{7,8})$"
            )
        else:
            # 国际格式：可选 + 号，7-20 位数字/空格/横杠/括号
            compiled["regex"] = re.compile(
                r"^\+?[\d\s\-\(\)]{7,20}$"
            )
    if rule.type == "url":
        schemes = rule.params.get("schemes", ["http", "https"])
        # 构造 scheme 匹配正则：^https?://... 或 ^ftp://...
        scheme_alt = "|".join(re.escape(s) for s in schemes) if schemes else "https?"
        compiled["regex"] = re.compile(
            rf"^(?:{scheme_alt})://[^\s/$.?#].[^\s]*$"
        )
    # --- date rule ---
    if rule.type == "date":
        fmt = rule.params.get("format", "")
        if fmt:
            compiled["date_format"] = fmt
        else:
            # 无 format 时自动检测：ISO YYYY-MM-DD + 常见格式
            compiled["date_format"] = None
            compiled["date_auto_formats"] = [
                "%Y-%m-%d",
                "%Y/%m/%d",
                "%d/%m/%Y",
                "%m/%d/%Y",
                "%Y-%m-%d %H:%M:%S",
                "%Y/%m/%d %H:%M:%S",
            ]
    return compiled


def _luhn_check(digits: str) -> bool:
    """Luhn algorithm: verify credit card number format (not issuer validation)."""
    total = 0
    for i, d in enumerate(reversed(digits)):
        n = int(d)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _check_rule(
    compiled: dict[str, Any],
    value: Any,
    *,
    col_value_counts: Counter[Any] | None = None,
) -> bool:
    rule: ValidateRule = compiled["rule"]
    t = rule.type
    if t == "not_null":
        return not (value is None or (isinstance(value, str) and not value.strip()))
    if t == "type":
        return _matches_expected_type(value, compiled.get("expect"))
    if t == "range":
        if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        params = rule.params
        if params.get("min") is not None and value < params["min"]:
            return False
        if params.get("max") is not None and value > params["max"]:
            return False
        return True
    if t == "enum":
        return value in (rule.params.get("values") or [])
    if t == "regex":
        if value is None or not isinstance(value, str):
            return False
        return compiled["regex"].search(value) is not None
    if t == "unique":
        if col_value_counts is None:
            return True  # 无全列上下文时保守通过
        return col_value_counts.get(value, 0) <= 1
    if t == "min_length":
        if value is None:
            return True  # None 跳过（不参与长度校验）
        n = len(str(value))
        min_len = compiled.get("min_len")
        if min_len is not None:
            return n >= min_len
        return True  # 未设 min_length 参数时保守通过
    if t == "max_length":
        if value is None:
            return True  # None 跳过
        n = len(str(value))
        max_len = compiled.get("max_len")
        if max_len is not None:
            return n <= max_len
        return True  # 未设 max_length 参数时保守通过
    if t in ("email", "phone", "url"):
        if value is None:
            return True  # None 跳过（不参与格式校验）
        if not isinstance(value, str):
            return False
        return compiled["regex"].search(value) is not None
    if t == "positive":
        if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        return value > 0
    if t == "negative":
        if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        return value < 0
    if t == "date":
        if value is None:
            return True  # None 跳过
        s = str(value).strip()
        if not s:
            return True  # 空字符串跳过
        explicit_fmt = compiled.get("date_format")
        if explicit_fmt:
            try:
                datetime.strptime(s, explicit_fmt)
                return True
            except ValueError:
                return False
        # 自动检测：逐一尝试常见格式
        for fmt in compiled.get("date_auto_formats", []):
            try:
                datetime.strptime(s, fmt)
                return True
            except ValueError:
                continue
        return False
    if t == "ip_address":
        if value is None:
            return True  # None 跳过
        s = str(value).strip()
        if not s:
            return True  # 空字符串跳过
        try:
            ipaddress.ip_address(s)
            return True
        except ValueError:
            return False
    if t == "credit_card":
        if value is None:
            return True  # None 跳过
        s = str(value).strip()
        if not s:
            return True  # 空字符串跳过
        # 去除空格和横杠
        digits = re.sub(r"[\s\-]", "", s)
        if not digits.isdigit():
            return False
        return _luhn_check(digits)
    return False  # 未知期望类型：一律判失败（validator 已拦，双保险）


def _matches_expected_type(value: Any, expect: Any) -> bool:
    if value is None:
        return False
    if expect == "boolean":
        return isinstance(value, bool)
    if isinstance(value, bool):
        return False  # bool 不算 integer/float/string
    if expect == "integer":
        return isinstance(value, int)
    if expect == "float":
        return isinstance(value, (int, float))
    if expect == "string":
        return isinstance(value, str)
    return False  # 未知期望类型：一律判失败（validator 已拦，双保险）


def _rule_param_summary(rule: ValidateRule) -> str:
    p = rule.params
    if rule.type == "not_null":
        return "-"
    if rule.type == "type":
        return f"expect={p.get('expect', '?')}"
    if rule.type == "range":
        parts = []
        if p.get("min") is not None:
            parts.append(f"min={p['min']}")
        if p.get("max") is not None:
            parts.append(f"max={p['max']}")
        return ", ".join(parts) or "-"
    if rule.type == "enum":
        values = p.get("values") or []
        return f"values={values}（{len(values)}项）"
    if rule.type == "regex":
        return f"pattern={p.get('pattern', '')}"
    if rule.type == "unique":
        return "全局唯一"
    if rule.type == "min_length":
        return f"≥{p.get('min_length', '?')}字符"
    if rule.type == "max_length":
        return f"≤{p.get('max_length', '?')}字符"
    if rule.type == "email":
        return "邮箱格式"
    if rule.type == "phone":
        country = p.get("country", "international")
        return f"电话格式({country})"
    if rule.type == "url":
        schemes = p.get("schemes", ["http", "https"])
        return f"URL格式({'+'.join(schemes)})"
    if rule.type == "positive":
        return "严格正数(>0)"
    if rule.type == "negative":
        return "严格负数(<0)"
    if rule.type == "date":
        fmt = p.get("format", "")
        return f"日期格式({fmt})" if fmt else "日期格式(自动检测)"
    if rule.type == "ip_address":
        return "IP地址格式"
    if rule.type == "credit_card":
        return "信用卡号(Luhn)"
    return "-"


def _rule_message(rule: ValidateRule, value: Any) -> str:
    """规则失败信息：优先用自定义 msg，否则按规则类型生成。"""
    if rule.msg.strip():
        return rule.msg.strip()
    field = rule.field
    p = rule.params
    if rule.type == "not_null":
        return f"字段 {field} 不能为空"
    if rule.type == "type":
        return f"字段 {field} 需要 {p.get('expect', '?')} 类型"
    if rule.type == "range":
        parts = []
        if p.get("min") is not None:
            parts.append(f"≥ {p['min']}")
        if p.get("max") is not None:
            parts.append(f"≤ {p['max']}")
        return f"字段 {field} 需满足 {', '.join(parts)}"
    if rule.type == "enum":
        return f"字段 {field} 必须是 {p.get('values') or []} 之一"
    if rule.type == "regex":
        return f"字段 {field} 不符合格式要求"
    if rule.type == "unique":
        return f"字段 {field} 存在重复值"
    if rule.type == "min_length":
        return f"字段 {field} 长度不足 {p.get('min_length', '?')} 字符"
    if rule.type == "max_length":
        return f"字段 {field} 长度超过 {p.get('max_length', '?')} 字符"
    if rule.type == "email":
        return f"字段 {field} 不是合法邮箱格式"
    if rule.type == "phone":
        return f"字段 {field} 不是合法电话号码格式"
    if rule.type == "url":
        return f"字段 {field} 不是合法 URL 格式"
    if rule.type == "positive":
        return f"字段 {field} 需要 > 0 的正数"
    if rule.type == "negative":
        return f"字段 {field} 需要 < 0 的负数"
    if rule.type == "date":
        fmt = p.get("format", "")
        return f"字段 {field} 不是合法日期格式" + (f"（期望 {fmt}）" if fmt else "")
    if rule.type == "ip_address":
        return f"字段 {field} 不是合法 IP 地址"
    if rule.type == "credit_card":
        return f"字段 {field} 不是合法信用卡号（Luhn 校验失败）"
    return f"字段 {field} 校验未通过"


# ---------- window（Run 16 E2：窗口函数节点） ----------


def _window_cmp(order: list[WindowOrderField]) -> Callable[[dict, dict], int]:
    """窗口排序比较器：与 _transform_sort 同约定（None 恒排最后，升降序一致）。"""

    def _cmp(a: dict, b: dict) -> int:
        for o in order:
            va, vb = a.get(o.field), b.get(o.field)
            if va is None and vb is None:
                continue
            if va is None:
                return 1  # None 恒排最后（升降序一致）
            if vb is None:
                return -1
            try:
                if va == vb:
                    continue
                less = va < vb
            except TypeError:
                less = str(va) < str(vb)
            if o.direction == "desc":
                less = not less
            return -1 if less else 1
        return 0

    return _cmp


def execute_window(cfg: WindowConfig, df: DataFrame) -> DataFrame:
    """窗口函数节点：over() 分区排序语义（row_number/rank/dense_rank/lag/lead/running_*/percent_rank）。

    - 分区（partition_by 为空 = 全表一个分区）内按 order_by 排序后计算；
    - rank 并列同号、后续跳号；dense_rank 并列同号、后续不跳号；
    - lag/lead 取排序后前/后 offset 行 field 的值，越界填 default；
    - 输出保持输入行序（与 SQL 窗口一致：只追加列，不重排行）；
    - 浮点值沿用 DataFrame.from_records 的 round 6 位清理。
    """
    # 空帧：直接返回（不校验字段，避免 schema 为空时误报）
    if not df.records:
        return DataFrame.from_records([])
    known = {c.name for c in df.schema}
    checked_fields = list(cfg.partition_by) + [o.field for o in cfg.order_by]
    if cfg.function in ("lag", "lead") and cfg.field.strip():
        checked_fields.append(cfg.field)
    if cfg.function in ("running_sum", "running_avg", "running_count") and cfg.field.strip():
        checked_fields.append(cfg.field)
    if cfg.function in ("first_value", "last_value") and cfg.field.strip():
        checked_fields.append(cfg.field)
    unknown = [f for f in checked_fields if f not in known]
    if unknown:
        raise ValueError(
            f"窗口函数字段不存在于上游数据: {', '.join(unknown)}"
            f"（可用字段: {', '.join(sorted(known)) or '无'}）"
        )
    if cfg.alias in known:
        raise ValueError(f"输出列名 {cfg.alias!r} 与上游字段重名，请换一个别名")

    # 分区（保持首次出现顺序）；行元组 = (原输入下标, 记录)，输出严格按输入行序
    partitions: dict[tuple, list[tuple[int, dict]]] = {}
    order_seen: list[tuple] = []
    for i, rec in enumerate(df.records):
        key = tuple(rec.get(f) for f in cfg.partition_by)
        if key not in partitions:
            partitions[key] = []
            order_seen.append(key)
        partitions[key].append((i, rec))

    cmp_fn = _window_cmp(cfg.order_by)
    fn = cfg.function
    # lag/lead/running_* 的取值字段：显式 field 优先，否则取第一个排序字段
    value_field = cfg.field.strip() or (cfg.order_by[0].field if cfg.order_by else "")

    source = df._lineage
    alias = cfg.alias
    running = fn in ("running_sum", "running_avg", "running_count")
    indexed = running or fn in ("lag", "lead", "first_value", "last_value")
    selected = array("i", [-1]) * df.row_count if source is not None and indexed else None
    previous = array("i", [-1]) * df.row_count if selected is not None and running else None
    values: dict[int, Any] = {}
    for key in order_seen:
        rows = partitions[key]
        n = len(rows)
        # 分区内排序：只排原下标，输出仍按输入行序（与 SQL 窗口一致：不重排行）
        if cfg.order_by and n > 1:
            idx_sorted = sorted(range(n), key=cmp_to_key(lambda a, b: cmp_fn(rows[a][1], rows[b][1])))
        else:
            idx_sorted = list(range(n))
        if fn == "row_number":
            for pos, k in enumerate(idx_sorted):
                values[rows[k][0]] = pos + 1
        elif fn in ("rank", "dense_rank"):
            rank = 0
            prev_k: int | None = None
            for pos, k in enumerate(idx_sorted):
                if prev_k is None or cmp_fn(rows[prev_k][1], rows[k][1]) != 0:
                    # rank：并列组内同号，下一组跳号到「1 + 前面行数」；dense_rank 只 +1
                    rank = pos + 1 if fn == "rank" else rank + 1
                values[rows[k][0]] = rank
                prev_k = k
        elif fn in ("lag", "lead"):
            off = cfg.offset
            for pos, k in enumerate(idx_sorted):
                j = pos - off if fn == "lag" else pos + off
                values[rows[k][0]] = rows[idx_sorted[j]][1].get(value_field) if 0 <= j < n else cfg.default
                if selected is not None and 0 <= j < n:
                    selected[rows[k][0]] = rows[idx_sorted[j]][0]
        elif fn in ("first_value", "last_value"):
            value_field_fv = cfg.field.strip() or (cfg.order_by[0].field if cfg.order_by else "")
            for pos, k in enumerate(idx_sorted):
                if fn == "first_value":
                    values[rows[k][0]] = rows[idx_sorted[0]][1].get(value_field_fv)
                else:  # last_value — 取当前行在排序序列中的值
                    values[rows[k][0]] = rows[k][1].get(value_field_fv)
                if selected is not None:
                    selected[rows[k][0]] = rows[idx_sorted[0] if fn == "first_value" else k][0]
        elif fn == "ntile":
            n_buckets = cfg.n_buckets
            part_n = len(idx_sorted)
            for pos, k in enumerate(idx_sorted):
                # 等频分桶：余数行分配到前几个桶（1 桶多 1 行）
                values[rows[k][0]] = (pos * n_buckets) // part_n + 1 if part_n >= n_buckets else pos + 1
        elif fn == "percent_rank":
            # SQL PERCENT_RANK: (rank_pos) / (total - 1), rank_pos 从 0 起
            # 单行分区 → 0.0（避免 0/0）；并列行输出相同百分位
            total = n
            if total == 1:
                values[rows[idx_sorted[0]][0]] = 0.0
            else:
                rank = 0
                prev_k: int | None = None
                for pos, k in enumerate(idx_sorted):
                    if prev_k is None or cmp_fn(rows[prev_k][1], rows[k][1]) != 0:
                        rank = pos  # rank_pos 从 0 起
                    values[rows[k][0]] = rank / (total - 1)
                    prev_k = k
        else:  # running_sum / running_avg / running_count
            running_sum = 0.0
            running_count = 0
            last = -1
            for pos, k in enumerate(idx_sorted):
                val = rows[k][1].get(value_field)
                if val is not None and isinstance(val, (int, float)):
                    running_sum += float(val)
                    running_count += 1
                    if previous is not None:
                        previous[rows[k][0]] = last
                        last = rows[k][0]
                if selected is not None:
                    selected[rows[k][0]] = last
                if fn == "running_sum":
                    values[rows[k][0]] = running_sum
                elif fn == "running_avg":
                    values[rows[k][0]] = running_sum / running_count if running_count else None
                else:  # running_count
                    values[rows[k][0]] = running_count

    def parents(row: int, field: str):
        if field != alias:
            yield source, row, field
        elif selected is not None:
            index = selected[row]
            while index >= 0:
                yield source, index, value_field
                index = previous[index] if previous is not None else -1

    return DataFrame.from_records(
        [{**rec, alias: values[i]} for i, rec in enumerate(df.records)],
        lineage=Lineage(parents) if source is not None else None,
    )
