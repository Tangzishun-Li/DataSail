"""回复数据归档服务（Run65 P5-6）。

将 date_before 之前的回复导出为 JSON 文件并标记 archived_at，
可选物理删除已归档记录以减少数据库体积。

文件路径: storage/archives/{form_id}_{timestamp}.json
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from ..models.forms import Form, FormResponse, _now


ARCHIVE_DIR = Path("storage/archives")


def _get_archive_dir(archive_dir: Path | None = None) -> Path:
    """返回归档目录，确保存在。支持测试注入。"""
    d = archive_dir or ARCHIVE_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def archive_responses(
    db: Session,
    form_id: int,
    date_before: str,
    archive_dir: Path | None = None,
) -> dict[str, Any]:
    """将 date_before 之前的回复导出为 JSON 文件并标记 archived_at。

    Args:
        db: 数据库会话
        form_id: 表单 ID
        date_before: 截止日期（ISO 格式，如 "2026-01-01"）
        archive_dir: 归档目录（测试用，默认 storage/archives）

    Returns:
        {"archived_count": int, "file_path": str}
    """
    # 解析截止日期
    cutoff = datetime.fromisoformat(date_before).replace(tzinfo=timezone.utc)

    # 查询未归档且早于截止日期的回复
    responses = (
        db.query(FormResponse)
        .filter(
            FormResponse.form_id == form_id,
            FormResponse.created_at < cutoff,
            FormResponse.archived_at.is_(None),
        )
        .order_by(FormResponse.created_at)
        .all()
    )

    if not responses:
        return {"archived_count": 0, "file_path": ""}

    # 构建导出数据
    archived_at = _now()
    export_data = {
        "form_id": form_id,
        "archived_at": archived_at.isoformat(),
        "count": len(responses),
        "responses": [
            {
                "id": r.id,
                "answers": r.answers,
                "files": r.files,
                "status": r.status,
                "respondent_ip": r.respondent_ip,
                "respondent_ua": r.respondent_ua,
                "respondent_info": r.respondent_info,
                "created_at": r.created_at.isoformat(),
            }
            for r in responses
        ],
    }

    # 写入 JSON 文件
    target_dir = _get_archive_dir(archive_dir)
    timestamp = int(archived_at.timestamp())
    filename = f"{form_id}_{timestamp}.json"
    file_path = target_dir / filename
    file_path.write_text(json.dumps(export_data, ensure_ascii=False, indent=2), encoding="utf-8")

    # 标记已归档
    for r in responses:
        r.archived_at = archived_at
    db.commit()

    return {"archived_count": len(responses), "file_path": str(file_path)}


def archive_and_cleanup(
    db: Session,
    form_id: int,
    date_before: str,
    archive_dir: Path | None = None,
) -> dict[str, Any]:
    """归档 + 物理删除已归档记录（从 DB 中删除，减少体积）。

    先执行 archive_responses 导出并标记，然后删除已标记的记录。

    Returns:
        {"archived_count": int, "file_path": str, "deleted_count": int}
    """
    # 先归档
    result = archive_responses(db, form_id, date_before, archive_dir=archive_dir)

    if result["archived_count"] == 0:
        return {**result, "deleted_count": 0}

    # 删除已归档记录
    deleted = (
        db.query(FormResponse)
        .filter(
            FormResponse.form_id == form_id,
            FormResponse.archived_at.isnot(None),
        )
        .delete(synchronize_session="fetch")
    )
    db.commit()

    return {**result, "deleted_count": deleted}


def list_archives(form_id: int, archive_dir: Path | None = None) -> list[dict[str, Any]]:
    """列出指定表单的所有归档文件。

    Returns:
        [{"filename": str, "size": int, "archived_at": str, "count": int}, ...]
    """
    target_dir = _get_archive_dir(archive_dir)
    prefix = f"{form_id}_"
    archives = []

    for f in sorted(target_dir.glob(f"{prefix}*.json"), reverse=True):
        if not f.is_file():
            continue
        # 解析文件名获取时间戳
        stem = f.stem  # form_id_timestamp
        parts = stem.split("_", 1)
        ts_str = parts[1] if len(parts) > 1 else "0"

        try:
            ts = int(ts_str)
            archived_at = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        except (ValueError, OSError):
            archived_at = "unknown"

        # 读取 count 字段
        count = 0
        try:
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
                count = data.get("count", 0)
        except Exception:
            pass

        archives.append({
            "filename": f.name,
            "size": f.stat().st_size,
            "archived_at": archived_at,
            "count": count,
        })

    return archives


def delete_archive(form_id: int, filename: str, archive_dir: Path | None = None) -> bool:
    """删除指定的归档文件。

    Args:
        form_id: 表单 ID（用于路径安全校验）
        filename: 文件名
        archive_dir: 归档目录（测试用，默认 storage/archives）

    Returns:
        True 如果删除成功，False 如果文件不存在
    """
    target_dir = _get_archive_dir(archive_dir)
    file_path = target_dir / filename

    # 安全校验：文件名必须以 form_id_ 开头
    if not filename.startswith(f"{form_id}_"):
        return False

    if not file_path.exists() or not file_path.is_file():
        return False

    file_path.unlink()
    return True
