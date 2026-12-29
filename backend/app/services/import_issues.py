"""为文件导入生成完整的问题清单。先完成校验与写入，再开始发送响应。"""
from __future__ import annotations

import codecs
import csv
import re
from collections.abc import Iterator
from tempfile import SpooledTemporaryFile
from typing import Any, BinaryIO

from ..engine.dsl import ImportColumn
from ..engine.nodes.file_import import PreparedFile

_MAX_BYTES = 256 * 1024 * 1024
_FORMULA = re.compile(r"^[\t\r\n]|^[\s\x00-\x1f\x7f-\x9f\ufeff\u200b-\u200f]*[=+@＝＋－＠-]")
_KINDS = {"empty": "为空", "number": "非数字", "range": "数值越界"}


def _safe(value: str) -> str:
    # 表格软件会跳过开头的空白或控制字符。CSV 引号本身不能阻止公式执行。
    return "'" + value if _FORMULA.match(value) else value


def _letter(index: int) -> str:
    result = ""
    number = index + 1
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


class _Utf8Rows:
    def __init__(self, stream: BinaryIO):
        self.stream = stream

    def write(self, text: str) -> int:
        data = text.encode("utf-8")
        if self.stream.tell() + len(data) > _MAX_BYTES:
            raise ValueError("问题清单超过 256 MiB，请按列或原值筛选后分批下载")
        return self.stream.write(data)


class IssueCsv:
    def __init__(self):
        self.stream = SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b")
        self.stream.write(codecs.BOM_UTF8)
        self.writer = csv.writer(_Utf8Rows(self.stream), quoting=csv.QUOTE_ALL)
        self.writer.writerow([
            "工作表", "原始行号", "原始列号", "原始单元格", "原始列名",
            "输出字段", "原值", "当前值", "问题类型", "问题描述",
        ])

    def append(self, report: PreparedFile, column: ImportColumn, issue: dict[str, Any]) -> None:
        row = issue["row"]
        index = column.index
        self.writer.writerow([
            _safe(report.sheet), row, index + 1, f"{_letter(index)}{row}",
            _safe(report.headers[index]), _safe(column.target), _safe(issue["value"]),
            _safe(issue["current"]), _KINDS[issue["code"]], _safe(issue["message"]),
        ])

    def rewind(self) -> int:
        size = self.stream.tell()
        self.stream.seek(0)
        return size

    def chunks(self) -> Iterator[bytes]:
        try:
            while block := self.stream.read(64 * 1024):
                yield block
        finally:
            self.stream.close()
