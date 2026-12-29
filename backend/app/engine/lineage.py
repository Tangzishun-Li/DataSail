"""调试时的文件单元格溯源。仅保存列关系和行下标，失败时再反向查找。

行映射以 0 为起点。面向编辑器的 input_row 从 1 开始，row 是读取器记录的
原文件物理行号。映射不存在时中断该路径，绝不假设输出序号等于原表行号。
"""
from __future__ import annotations

from array import array
from collections.abc import Callable, Iterable, Sequence
from typing import Any

_MAX_CELLS = 12
_MAX_STEPS = 2048
_MAX_FIELD_LENGTH = 512


class Lineage:
    """每个帧共享一份映射。回调只闭包引用上游映射、下标和字段名。"""

    def __init__(self, parents: Callable[[int, str], Iterable[Reference]] | None = None) -> None:
        self._resolve = parents

    def parents(self, row: int, field: str) -> Iterable[Reference]:
        return self._resolve(row, field) if self._resolve is not None else ()

    def __deepcopy__(self, memo: dict) -> Lineage:
        # 来源在对应帧产出后不再修改，concat / 透传不应复制整条来源链。
        return self


Reference = tuple[Lineage | None, int, str]


class FileRows(Lineage):
    def __init__(self, source_node_id: str, file_id: int) -> None:
        super().__init__()
        self.source_node_id = source_node_id
        self.file_id = file_id
        self.rows = array("I")
        self.revision = ""
        self.sheet = ""
        self.columns: dict[str, tuple[int, str]] = {}

    def bind(self, revision: str, sheet: str, columns: dict[str, tuple[int, str]]) -> None:
        self.revision, self.sheet, self.columns = revision, sheet, columns

    def invalid(self, message: str, field: str) -> CellError:
        return CellError(message, self, len(self.rows) - 1, (field,), field=field)

    def cell(self, row: int, field: str) -> dict[str, Any] | None:
        if field not in self.columns or not self.revision or not 0 <= row < len(self.rows):
            return None
        index, header = self.columns[field]
        if max(len(header), len(self.source_node_id), len(self.sheet)) > _MAX_FIELD_LENGTH:
            # 截断名字会导致重新定位到错误的列或节点。
            return None
        return {
            "source_node_id": self.source_node_id, "file_id": self.file_id,
            "revision": self.revision, "sheet": self.sheet,
            "row": self.rows[row], "index": index, "field": header,
        }


class ExpressionRows(Lineage):
    """同一个计算列通常只有一组依赖。出现不同求值分支时才分配行索引。"""

    def __init__(self, source: Lineage, target: str) -> None:
        super().__init__()
        self.source = source
        self.target = target
        self.patterns: dict[tuple[str, ...], int] = {}
        self.options: list[tuple[str, ...]] = []
        self.indexes = array("I")

    def add(self, row: int, fields: tuple[str, ...]) -> None:
        if fields not in self.patterns:
            if len(self.options) == 1:
                self.indexes = array("I", [0]) * row
            self.patterns[fields] = len(self.options)
            self.options.append(fields)
        if len(self.options) > 1:
            self.indexes.append(self.patterns[fields])

    def parents(self, row: int, field: str) -> Iterable[Reference]:
        if field == self.target:
            for name in self.options[self.indexes[row] if self.indexes else 0]:
                yield self.source, row, name
        else:
            yield self.source, row, field


class GroupRows(Lineage):
    """按组串联输入下标，不保留实际分组值或原始记录。"""

    def __init__(self, source: Lineage, keys: list[str], columns: dict[str, str | None]) -> None:
        super().__init__()
        self.source = source
        self.keys = set(keys)
        self.columns = columns
        self.first = array("I")
        self.last = array("I")
        self.following = array("i")
        self.selected: dict[str, array] = {}
        self.ignored: dict[str, bytearray] = {}

    def add(self, group: int, row: int) -> None:
        if group == len(self.first):
            self.first.append(row)
            self.last.append(row)
        else:
            self.following[self.last[group]] = row
            self.last[group] = row
        self.following.append(-1)

    def members(self, group: int) -> Iterable[int]:
        row = self.first[group]
        while row >= 0:
            yield row
            row = self.following[row]

    def ignore(self, field: str, row: int) -> None:
        """跳过空值的聚合不应把空单元格当作结果来源。每行仅占一位。"""
        bits = self.ignored.setdefault(field, bytearray())
        pos, bit = divmod(row, 8)
        if len(bits) <= pos:
            bits.extend(bytes(pos + 1 - len(bits)))
        bits[pos] |= 1 << bit

    def parents(self, row: int, field: str) -> Iterable[Reference]:
        if field in self.columns:
            name = self.columns[field]
            if name is None:
                return
            if field in self.selected:
                yield self.source, self.selected[field][row], name
            else:
                ignored = self.ignored.get(field)
                for member in self.members(row):
                    if ignored and member // 8 < len(ignored) and ignored[member // 8] & (1 << (member % 8)):
                        continue
                    yield self.source, member, name
        elif field in self.keys:
            yield self.source, self.first[row], field


def project(
    source: Lineage | None,
    rows: Sequence[int] | None = None,
    columns: dict[str, tuple[str, ...]] | None = None,
    *,
    keep: bool = True,
) -> Lineage | None:
    """行选择、重排及列投影。keep=False 时仅保留显式映射的列。"""
    if source is None:
        return None
    if rows is None and columns is None and keep:
        return source

    def parents(row: int, field: str) -> Iterable[Reference]:
        if rows is not None:
            row = rows[row]
        names = columns.get(field) if columns is not None else None
        if names is None:
            names = (field,) if keep else ()
        for name in names:
            yield source, row, name

    return Lineage(parents)


def concat(left: Lineage | None, count: int, right: Lineage | None) -> Lineage | None:
    if left is None and right is None:
        return None

    def parents(row: int, field: str) -> Iterable[Reference]:
        if row < count:
            yield left, row, field
        else:
            yield right, row - count, field

    return Lineage(parents)


def _collect(refs: Iterable[Reference]) -> tuple[list[dict[str, Any]], bool]:
    """迭代追溯，限制分组、宽表达式和多次合并造成的扇出。"""
    cells = []
    visited: set[Reference] = set()
    stack = [iter(refs)]
    steps = 0
    while stack:
        ref = next(stack[-1], None)
        if ref is None:
            stack.pop()
            continue
        steps += 1
        if steps > _MAX_STEPS:
            return cells, True
        source, row, field = ref
        if source is None or row < 0 or ref in visited:
            continue
        visited.add(ref)
        if isinstance(source, FileRows):
            cell = source.cell(row, field)
            if cell is None or cell in cells:
                continue
            if len(cells) == _MAX_CELLS:
                return cells, True
            cells.append(cell)
        else:
            stack.append(iter(source.parents(row, field)))
    return cells, False


class CellError(ValueError):
    """仅携带可展示的消息和坐标。不能把原始异常或单元格内容放入 issue。"""

    def __init__(
        self, message: str, source: Lineage, row: int, fields: Iterable[str],
        *, field: str | None = None, show_row: bool = True,
    ) -> None:
        if len(message) > _MAX_FIELD_LENGTH:
            message = message[:_MAX_FIELD_LENGTH - 1] + "…"
        super().__init__(message)
        cells, truncated = _collect((source, row, name) for name in fields)
        self.issue: dict[str, Any] = {"message": message, "cells": cells}
        if show_row and row >= 0:
            self.issue["input_row"] = row + 1
        if field and len(field) <= _MAX_FIELD_LENGTH:
            self.issue["field"] = field
        if truncated:
            self.issue["truncated"] = True
