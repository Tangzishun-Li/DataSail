"""Run 20 (C9) 测试：便签节点（画布注释不进引擎）。

覆盖：
- validator 放行：便签可无连线独立存在（孤立节点拓扑排序通过）
- 引擎跳过：仅便签的流程试运行干净返回（无输出、不产生数据帧）
- 样式字段透传：color / font_size / icon 随 config 原样保存（保存路径 Node(**raw) 不丢键）
- 混合流程：便签 + 正常节点照常执行（便签不阻塞、不影响输出）
"""
from __future__ import annotations

from app.engine import Engine
from app.engine.dsl import Edge, Flow, Node, NoteConfig
from app.engine.validator import validate


def _note(nid: str = "n1", text: str = "此 SQL 依赖财务月结后数据", **extra) -> Node:
    config = {"text": text, **extra}
    return Node(id=nid, type="note", label="便签", config=config)


def test_validator_allows_standalone_note():
    """C9：便签允许无连线独立存在——拓扑排序通过，不要求进出边。"""
    flow = Flow(id=1, name="note-only", nodes=[_note()], edges=[])
    ordered = validate(flow)
    assert [n.id for n in ordered] == ["n1"]


def test_engine_skips_isolated_note():
    """C9：仅便签的流程试运行干净返回：无错误、状态 ok、不产生数据帧与输出。"""
    flow = Flow(id=1, name="note-only", nodes=[_note()], edges=[])
    result = Engine(lambda ds_id: None).run(flow)
    assert result.error is None
    assert result.node_status == {"n1": "ok"}
    assert "n1" not in result.node_outputs
    assert result.output is None
    assert result.outputs == {}


def test_note_style_fields_survive_save_path():
<<<<<<< HEAD
    """C9：底色/字号是画布样式偏好，随 config 原样持久化（保存路径不解析 NoteConfig）。
    M4 扩展：width / collapsed 同样透传保存。"""
    raw = {"text": "待办：核对口径", "color": "pink", "font_size": "lg", "width": 320, "collapsed": True}
=======
    """C9：底色/字号/图标是画布样式偏好，随 config 原样持久化（保存路径不解析 NoteConfig）。"""
    raw = {"text": "待办：核对口径", "color": "pink", "font_size": "lg", "icon": "📌"}
>>>>>>> data/t_0833e97a-affine-m5-emoji
    node = Node(id="n1", type="note", label="便签", config=raw)
    # 保存路径（_dsl_to_flow）只做 Node(**raw) 透传：config 键原样保留
    assert node.config == raw
    # NoteConfig 模型同步支持新字段（类型文档与校验一致）
    cfg = NoteConfig(**raw)
    assert cfg.color == "pink"
    assert cfg.font_size == "lg"
<<<<<<< HEAD
    assert cfg.width == 320
    assert cfg.collapsed is True
    # 缺省回落默认值（旧便签数据兼容）
    assert NoteConfig(**{"text": "x"}).color == "yellow"
    assert NoteConfig(**{"text": "x"}).font_size == "md"
    assert NoteConfig(**{"text": "x"}).width == 224
    assert NoteConfig(**{"text": "x"}).collapsed is False
=======
    assert cfg.icon == "📌"
    # 缺省回落默认值（旧便签数据兼容）
    assert NoteConfig(**{"text": "x"}).color == "yellow"
    assert NoteConfig(**{"text": "x"}).font_size == "md"
    assert NoteConfig(**{"text": "x"}).icon == ""
>>>>>>> data/t_0833e97a-affine-m5-emoji


def test_mixed_flow_with_note_still_runs():
    """C9：便签与正常节点共存时，正常节点照常执行，便签不阻塞也不污染输出。"""
    flow = Flow(
        id=1,
        name="mixed",
        nodes=[
            Node(id="n1", type="constant", label="常量", config={"fields": ["a"], "rows": [{"a": 1}, {"a": 2}]}),
            _note("n2", text="说明"),
            Node(id="n3", type="output", label="输出", config={"fields": []}),
        ],
        edges=[Edge(id="e1", source="n1", target="n3"), Edge(id="e2", source="n2", target="n3")],
    )
    result = Engine(lambda ds_id: None).run(flow)
    assert result.error is None
    assert result.outputs["n3"]["count"] == 2
    assert result.node_status == {"n1": "ok", "n2": "ok", "n3": "ok"}
