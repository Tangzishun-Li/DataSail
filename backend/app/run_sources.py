"""一次流程执行的资源。子流程共享，最外层退出时释放。"""
from __future__ import annotations

import logging
from collections import OrderedDict
from collections.abc import Iterable

from sqlalchemy import Engine
from sqlalchemy.orm import Session, load_only

from .datasource import build_engine_from_record
from .engine.dsl import Node
from .models import DataSource, FileAsset

log = logging.getLogger(__name__)


class RunSources:
    def __init__(self, db: Session, owner_id: int | None):
        self._db = db
        self._owner_id = owner_id
        self._sources: dict[int, DataSource] = {}
        self._engines: dict[int, Engine] = {}
        self._files: OrderedDict[int, bytes] = OrderedDict()

    def prepare(self, nodes: Iterable[Node]) -> None:
        # 只取本层可能用到的配置。子流程执行时再补齐，纯文件流程不用查数据源。
        ids = {
            raw for node in nodes if node.type == "sql_source"
            and isinstance(raw := node.config.get("datasource_id"), int)
        }
        self._load(ids - self._sources.keys())

    def _load(self, ids: set[int]) -> None:
        ids = {key for key in ids if 0 < key <= 2**63 - 1}
        if not ids:
            return
        query = self._db.query(DataSource).options(load_only(
            DataSource.id, DataSource.mask_fields, DataSource.db_type, DataSource.username,
            DataSource.password_encrypted, DataSource.host, DataSource.port, DataSource.database,
            DataSource.options,
        ))
        if self._owner_id is not None:
            query = query.filter(DataSource.owner_id == self._owner_id)
        # 兼容 SQLite 的绑定参数上限。
        keys = list(ids)
        for start in range(0, len(keys), 500):
            for source in query.filter(DataSource.id.in_(keys[start:start + 500])):
                self._sources[source.id] = source

    def _source(self, ds_id: int) -> DataSource | None:
        if ds_id not in self._sources:
            # 旧 DSL 的字符串 ID 由节点配置解析为整数后才可用。
            self._load({ds_id})
        return self._sources.get(ds_id)

    def require_source(self, ds_id: int | None) -> DataSource:
        if ds_id is None:
            raise RuntimeError("数据源未配置：请在「数据查询」节点的属性面板中选择数据源后重试")
        source = self._source(ds_id)
        if source is None:
            raise RuntimeError(f"数据源 #{ds_id} 不存在或无权访问，请先到「数据源」页创建/检查")
        return source

    def connection(self, ds_id: int) -> Engine:
        if ds_id not in self._engines:
            # 仅真正执行 SQL 才解密连接信息、创建连接池。命中结果缓存时无需连接。
            self._engines[ds_id] = build_engine_from_record(self.require_source(ds_id))
        return self._engines[ds_id]

    def masks(self, ds_id: int) -> list[str]:
        source = self._source(ds_id)
        return (source.mask_fields or []) if source is not None else []

    def file(self, file_id: int) -> bytes:
        if file_id in self._files:
            self._files.move_to_end(file_id)
            return self._files[file_id]
        query = self._db.query(FileAsset.content).filter(FileAsset.id == file_id)
        if self._owner_id is not None:
            query = query.filter(FileAsset.owner_id == self._owner_id)
        row = query.one_or_none()
        if row is None:
            raise RuntimeError(f"文件 #{file_id} 不存在或无权访问")
        # 不把整个工作区的文件常驻内存。多工作表和相邻节点可复用相同文件的原始字节。
        if len(self._files) >= 2:
            self._files.popitem(last=False)
        self._files[file_id] = row.content
        return row.content

    def close(self) -> None:
        self._files.clear()
        self._sources.clear()
        for engine in self._engines.values():
            try:
                engine.dispose()
            except Exception:
                # 释放异常不能掩盖节点原有的报错，也不能阻止其它连接池的释放。
                log.warning("无法释放本次运行使用的数据源连接池")
        self._engines.clear()
