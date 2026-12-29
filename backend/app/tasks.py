"""Celery 异步任务：debug run / 长流程执行。"""
from __future__ import annotations

from celery import Celery

from .config import settings
from .logging_config import setup_logging

setup_logging()  # W11：Celery worker 独立进程，同样需要日志落盘（不经过 app.main）

celery_app = Celery("datasail", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(task_track_started=True, timezone="Asia/Shanghai")


def run_flow_sync(flow_dsl: dict, params: dict, datasource_engine_map: dict[int, object]):
    """同步执行流程（供 API 直接调用，也供 Celery 任务包装）。"""
    from .datasource import safe_connection_provider
    from .engine import Engine
    from .engine.dsl import Edge, Flow as FlowModel, Node

    flow = FlowModel(
        name="celery-run",
        nodes=[Node(**n) for n in flow_dsl.get("nodes", [])],
        edges=[Edge(**e) for e in flow_dsl.get("edges", [])],
    )
    engine = Engine(connection_provider=safe_connection_provider(datasource_engine_map))
    return engine.run(flow, params)


@celery_app.task(name="datasail.run_flow")
def run_flow_task(flow_dsl: dict, params: dict, datasource_engines: dict):
    """Celery 版：datasource_engines 由 worker 侧自行构建（生产环境）。"""
    from .datasource import build_engine_map

    engine_map = build_engine_map(datasource_engines)
    return run_flow_sync(flow_dsl, params, engine_map)


@celery_app.task(name="datasail.schedule_tick")
def schedule_tick():
    """定时任务心跳：扫描到期任务并执行（Celery beat 每 30s 触发）。"""
    from .scheduler import tick_due_schedules

    return tick_due_schedules()


@celery_app.task(name="datasail.form_sync_tick")
def form_sync_tick():
    """表单同步心跳：扫描到期的同步配置并执行（Celery beat 每 60s 触发）。"""
    from .scheduler import tick_form_sync

    return tick_form_sync()


celery_app.conf.beat_schedule = {
    "datasail-schedule-tick": {
        "task": "datasail.schedule_tick",
        "schedule": 30.0,
    },
    "datasail-form-sync-tick": {
        "task": "datasail.form_sync_tick",
        "schedule": 60.0,
    },
}
