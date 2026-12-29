"""SQL 节点结果缓存（E3）：进程内 LRU + TTL。

引擎是单进程 FastAPI，无需跨进程缓存。同一参数组合的查询结果在 TTL 内复用，
避免定时任务 / 开放端口高频调用重复压库（NAS 场景尤其敏感）。

缓存键 = flow_id + node_id + 节点配置指纹 + 参数稳定序列化 hash：
  - 配置指纹含 SQL 文本 / 数据源 / 参数映射 —— 改 SQL 或换数据源不会吃到旧结果；
  - 参数值递归按 key 排序序列化，dict 顺序噪声不会造成误 miss。

命中返回深拷贝：下游节点 mutate 数据帧不会污染缓存帧。
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from typing import Any, Callable

from .dsl import DataFrame


def _json_default(value: Any) -> Any:
    """非 JSON 标量（datetime 等）统一转字符串，保证序列化确定性。"""
    return str(value)


def _stable_json(value: Any) -> str:
    """稳定序列化：dict 键递归排序（sort_keys 对嵌套 dict 同样生效）。"""
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=_json_default,
    )


def cache_key(
    flow_id: int | None, node_id: str, cfg: dict[str, Any], params: dict[str, Any]
) -> str:
    """缓存键 = flow_id + node_id + 节点配置指纹 + 参数稳定序列化 hash。"""
    payload = {
        "flow_id": flow_id,
        "node_id": node_id,
        "cfg": cfg,
        "params": params,
    }
    raw = _stable_json(payload)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class ResultCache:
    """进程内 LRU 结果缓存：上限 max_entries 条，TTL 过期即失效。

    get 命中返回深拷贝（防下游 mutate 污染缓存帧）；set 存入时也做深拷贝。
    线程安全：FastAPI 同步端点跑在线程池，用锁保护 OrderedDict。
    """

    def __init__(
        self,
        max_entries: int = 64,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_entries = max_entries
        self._clock = clock or time.monotonic
        self._items: OrderedDict[str, tuple[float, DataFrame]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> DataFrame | None:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            expires_at, frame = item
            if self._clock() >= expires_at:
                # TTL 过期即失效
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return frame.model_copy(deep=True)

    def set(self, key: str, frame: DataFrame, ttl: float) -> None:
        with self._lock:
            expires_at = self._clock() + ttl
            cached = frame.model_copy(deep=True)
            # 调试来源只属于当前运行，不随跨请求复用的结果保存。
            cached._lineage = None
            self._items[key] = (expires_at, cached)
            self._items.move_to_end(key)
            while len(self._items) > self.max_entries:
                # 淘汰最久未使用（LRU）
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        return len(self._items)


# 进程内共享单例：所有 Engine 实例共用（多请求复用同一份缓存）
result_cache = ResultCache()
