"""运行取消登记表（L2）：进程内「活跃运行」与「取消请求」双集合，线程安全。

设计说明（内存集合 + 落库双保险）：
- 活跃集合（_active）：执行器在 engine.run 之前登记 run_id、结束时注销，
  用于区分「正在执行的运行」与「进程重启后残留的 running 行」；
- 取消请求集合（_requested）：POST /api/runs/{id}/cancel 写入（同时落库
  flow_runs.cancel_requested 双保险），引擎检查点在每节点前 / SQL 分批读取
  循环内查询——命中即抛 RunCancelled，由 record_run 落终态 cancelled；
- 取消时若 run_id 不在活跃集合（无执行器在跑，如残留 running 行），
  由端点直接落终态 cancelled，避免 UI 上出现永远「运行中」的死行。

测试隔离：reset() 清空两个集合（生产不调用）。
"""
from __future__ import annotations

import threading

_lock = threading.Lock()
_active: set[int] = set()
_requested: set[int] = set()


def register(run_id: int) -> None:
    """执行器登记：引擎开始执行前调用（运行行已落库 status='running'）。"""
    with _lock:
        _active.add(run_id)


def finish(run_id: int) -> None:
    """执行器注销：引擎执行结束（无论成功/失败/取消）后调用，同时清取消标记。"""
    with _lock:
        _active.discard(run_id)
        _requested.discard(run_id)


def is_active(run_id: int) -> bool:
    """该运行当前是否有执行器在跑（供 cancel 端点判断「残留 running 行」）。"""
    with _lock:
        return run_id in _active


def request(run_id: int) -> None:
    """提出取消请求（与落库 cancel_requested 成对调用）。"""
    with _lock:
        _requested.add(run_id)


def is_requested(run_id: int) -> bool:
    """引擎检查点查询：是否已收到取消请求。"""
    with _lock:
        return run_id in _requested


def reset() -> None:
    """清空两个集合（测试隔离用；生产不调用）。"""
    global _active, _requested
    with _lock:
        _active.clear()
        _requested.clear()
