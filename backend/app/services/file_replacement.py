"""文件替换核对。只提取表头和引用风险，不运行流程、不返回样本或修正值。"""
from __future__ import annotations

import hashlib
import io
import json
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..engine.dsl import ExcelSourceConfig
from ..engine.nodes.file_import import (
    PreparedFile, _bind_columns, _nonempty, _open_rows, _sheet_rows, _text,
)

if TYPE_CHECKING:
    from .flow_links import FileImpact


@dataclass
class FileReference:
    id: int
    name: str
    draft: list[dict] = field(default_factory=list)
    published_version: str | None = None
    published: dict[str, list[dict]] = field(default_factory=dict)
    can_reuse: bool = False
    state: str = "active"

    def summary(self) -> dict:
        """所有命中版本按发布时间倒序。当前发布版未命中时，仍要展示保留的旧版。"""
        return {
            "id": self.id, "name": self.name, "draft": bool(self.draft),
            "published_version": self.published_version, "published_versions": list(self.published),
            "can_reuse": self.can_reuse,
        }

    def nodes(self):
        for node in self.draft:
            yield "草稿", node
        for version, nodes in self.published.items():
            for node in nodes:
                yield version, node


def reference_revision(current: dict, refs: list[FileReference], impact: FileImpact) -> str:
    """删除和替换都核对元数据、直接引用节点、可见调用路径和调度，不加载无关节点。"""
    digest = hashlib.sha256()

    def add(value: Any):
        digest.update(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())
        digest.update(b"\0")

    add(current)
    add(impact.revision)
    for ref in refs:
        add(ref.summary())
        add(ref.state)
        for version, node in ref.nodes():
            add([version, node])
    return digest.hexdigest()


def replacement_revision(
    current: dict, original: bytes, incoming: dict, replacement: bytes, refs: list[FileReference],
    impact: FileImpact,
) -> str:
    """替换时额外绑定两份文件内容，区分同名同大小的不同上传。"""
    digest = hashlib.sha256()
    digest.update(reference_revision(current, refs, impact).encode())
    digest.update(hashlib.sha256(original).digest())
    digest.update(hashlib.sha256(replacement).digest())
    digest.update(json.dumps(incoming, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())
    return digest.hexdigest()


def _read_header(report: PreparedFile, rows) -> None:
    for _, cells in rows:
        if _nonempty(cells):
            report.headers = [_text(cell).strip() for cell in cells]
            if "" in report.headers or len(report.headers) != len(set(report.headers)):
                report.warnings.append("表头为空或重名，请按位置核对映射")
            return
    report.warnings.append("没有可读取的表头")


def _csv_header(content: bytes, encoding: str) -> PreparedFile:
    try:
        with _open_rows(content, "file.csv", "", encoding) as (report, rows):
            _read_header(report, rows)
            return report
    except (ValueError, RuntimeError):
        return PreparedFile("", "", warnings=["无法按指定编码或 CSV 格式读取表头"])


def _headers(meta: dict, content: bytes) -> dict[str, PreparedFile]:
    if meta["filename"].lower().endswith(".csv"):
        return {"": _csv_header(content, "auto")}

    import openpyxl

    # 每个工作簿只打开一次。与导入向导的 _open_rows 使用同一文件与工作表修订口径。
    reports = {name: PreparedFile(name, "", warnings=["无法读取该工作表"]) for name in meta["sheet_names"]}
    try:
        book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        # 旧文件损坏时仍允许用户换入可用文件，解析异常可能含原始单元格内容。
        return reports
    try:
        base = hashlib.sha256(content)
        for ws in book.worksheets:
            digest = base.copy()
            digest.update(b"\0excel\0" + ws.title.encode())
            report = PreparedFile(ws.title, digest.hexdigest())
            try:
                _read_header(report, _sheet_rows(ws))
            except ValueError:
                report.warnings.append("无法读取该工作表的表头")
            reports[ws.title] = report
    finally:
        book.close()
    return reports


def _extra(columns: list[str], other: list[str]) -> list[str]:
    """按出现次序比较，两个同名列变成一个也能识别。"""
    remaining = Counter(other)
    result = []
    for name in columns:
        if remaining[name]:
            remaining[name] -= 1
        else:
            result.append(name)
    return result


def _sheet_diff(
    name: str, before: PreparedFile | None, after: PreparedFile | None, positional: bool,
) -> dict:
    warnings = [
        f"{side} · {msg}" for side, report in (("原文件", before), ("新文件", after))
        if report for msg in report.warnings
    ]
    old = before.headers if before else []
    new = after.headers if after else []
    if positional:
        # 该表有无表头节点。首行可能就是用户数据，不能作为列名发回客户端。
        old = [f"col{i}" for i in range(len(old))]
        new = [f"col{i}" for i in range(len(new))]
        warnings = ["有节点按无表头读取，仅按首个非空行的列数显示位置"] + warnings
    if old != new and Counter(old) == Counter(new):
        warnings.append("列顺序发生变化")
    comparable = not any(report and not report.headers for report in (before, after))
    return {
        "name": name, "old_columns": old, "new_columns": new,
        "added_columns": _extra(new, old) if comparable else [],
        "removed_columns": _extra(old, new) if comparable else [],
        "warnings": warnings,
    }


def _node_risks(
    cfg: ExcelSourceConfig, before: PreparedFile | None, after: PreparedFile | None,
) -> list[str]:
    risks = []
    spec = cfg.import_spec
    if spec and spec.fixes and (not after or spec.revision != after.revision):
        risks.append(f"{len(spec.fixes)} 处旧修正无法沿用，请清除后重新核对")
    if not after:
        risks.append("指定工作表已移除，请重新选择工作表")
        return risks
    if before and before.sheet != after.sheet:
        risks.append(f"默认工作表从「{before.sheet}」变为「{after.sheet}」")
    if not after.headers:
        risks.append("无法读取新表的列，请检查工作表和编码")
        return risks
    if spec:
        if not cfg.has_header:
            risks.append("映射字段需要启用首行作为表头")
            return risks
        # 先单独提示修正失效，再用执行引擎的规则查映射，避免前者遮住缺列。
        try:
            _bind_columns(after, spec.model_copy(update={"fixes": []}))
        except ValueError:
            # 不回传旧节点内的配置原文，历史配置可能包含敏感字段。
            headers = set(after.headers)
            missing = [col.index + 1 for col in spec.columns if col.source not in headers]
            if missing:
                risks.append(f"有 {len(missing)} 个映射列缺失或改名，请从原表第 {missing[0]} 列开始核对")
            else:
                risks.append("映射不再适用，请核对空白或重名表头、列的位置与输出字段")
    elif before:
        if cfg.has_header and _extra(before.headers, after.headers):
            risks.append("原有列减少或改名，请核对下游节点使用的字段")
        elif not cfg.has_header and len(before.headers) != len(after.headers):
            risks.append("无表头数据的首行列数变化，请核对列的位置")
    return risks


def replacement_preview(
    current: dict, original: bytes, incoming: dict, replacement: bytes, refs: list[FileReference],
    impact: FileImpact,
) -> dict[str, Any]:
    old = _headers(current, original)
    new = _headers(incoming, replacement)
    old_first = next(iter(old), "")
    new_first = next(iter(new), "")
    warnings = []
    if old_first != new_first:
        warnings.append("首张工作表已变更，未指定工作表的节点会读取新的首张表")
    positional = set()
    encodings = {"auto": (old.get(""), new.get(""))}
    flows = []
    for ref in refs:
        affected: dict[str, list[str]] = {}
        for version, node in ref.nodes():
            label = node.get("label")
            if not isinstance(label, str) or not label.strip():
                label = "文件数据"
            config = node["config"]
            try:
                cfg = ExcelSourceConfig.model_validate(config)
            except ValueError:
                # 无法确认首行用途的旧配置也不回传首行内容。
                positional.update(old)
                positional.update(new)
                issue = f"{label} · 节点配置无法识别，请手动核对映射"
                affected.setdefault(issue, []).append(version)
                continue
            if "" in new:
                encoding = cfg.encoding.strip().lower() or "auto"
                if encoding not in encodings:
                    encodings[encoding] = (_csv_header(original, encoding), _csv_header(replacement, encoding))
                before, after = encodings[encoding]
            else:
                before, after = old.get(cfg.sheet or old_first), new.get(cfg.sheet or new_first)
            if not cfg.has_header:
                # 普通文件节点找不到原工作表时可能退回第一张表。
                positional.add(before.sheet if before else old_first)
                positional.add(after.sheet if after else new_first)
            for msg in _node_risks(cfg, before, after):
                affected.setdefault(f"{label} · {msg}", []).append(version)
        risks = [f"{'、'.join(dict.fromkeys(versions))} · {msg}" for msg, versions in affected.items()]
        flows.append({**ref.summary(), "risks": risks})
    return {
        "revision": replacement_revision(current, original, incoming, replacement, refs, impact),
        "impact": impact.data,
        "current": current, "incoming": incoming,
        "added_sheets": [name for name in new if name not in old],
        "removed_sheets": [name for name in old if name not in new],
        "sheets": [_sheet_diff(name, old.get(name), new.get(name), name in positional) for name in old | new],
        "flows": flows, "warnings": warnings,
    }
