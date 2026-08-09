#!/usr/bin/env python3
"""示例流程一键校验：examples/**/*.json 逐个过「pydantic 解析 + validator 拓扑校验 + 引擎真实试运行」。

用法（仓库根目录）：
    env -u PYTHONPATH /Users/litz/codespace/DataSail/.venv/bin/python3 scripts/validate_examples.py

对每个示例流程包（{name, description, dsl, example_run?}）依次执行：
  1. Flow(**dsl) pydantic 解析        —— 节点类型 / 配置字段与当前引擎 schema 是否兼容
  2. validator.validate() 拓扑校验     —— 节点唯一、无环、join 左右表引用存在
  3. Engine 真实试运行                 —— SQLite 引擎注入（占位符 datasource_id=-1
                                         映射到该示例目录 seed.py 生成的演示库），
                                         按 example_run.params 传参，断言无异常、
                                         输出行数 ≥ example_run.expect.min_rows（若有）

约定：
  - sql_source 节点 datasource_id = -1 表示「需配置数据源」占位符（导入到平台后
    会被置空、需重新选择；本脚本把它映射到示例自带的 SQLite 演示库）。
  - 演示库由各示例目录的 seed.py 现场生成（确定性数据，输出 *.db 已被 .gitignore 排除）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import create_engine  # noqa: E402

from app.engine.dsl import Flow  # noqa: E402
from app.engine.engine import Engine  # noqa: E402
from app.engine.validator import DslValidationError, validate  # noqa: E402

PLACEHOLDER_DS_ID = -1  # 与 examples/*/setup_demo.py 同约定


def _seed_example_db(example_dir: Path) -> Path | None:
    """运行示例目录的 seed.py 生成演示库，返回 db 路径（无 seed.py 返回 None）。"""
    seed = example_dir / "seed.py"
    if not seed.exists():
        return None
    subprocess.run([sys.executable, "seed.py"], cwd=example_dir, check=True, capture_output=True)
    dbs = sorted(example_dir.glob("*.db"))
    if not dbs:
        raise RuntimeError(f"{seed} 运行后未生成 .db 文件")
    return dbs[0]


def _run_one(pkg_path: Path) -> None:
    """校验单个示例流程包：解析 → 拓扑 → 引擎试运行。失败抛异常。"""
    pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
    dsl = pkg["dsl"]
    name = pkg.get("name") or pkg_path.stem

    # 1) pydantic 解析（schema 兼容性：节点类型改名 / 配置字段迁移都会在这里炸）
    flow = Flow(name=name, description=pkg.get("description", ""), **dsl)
    # 2) 拓扑校验
    ordered = validate(flow)
    print(f"  [schema] {name}: {len(flow.nodes)} 节点 / {len(flow.edges)} 边，拓扑序 {len(ordered)} 通过")

    # 3) 引擎试运行（无 sql_source 的流程不需要演示库）
    example_dir = pkg_path.parent.parent
    engine_for = None
    if any(n.get("type") == "sql_source" for n in dsl["nodes"]):
        db_path = _seed_example_db(example_dir)
        assert db_path is not None, "seed.py 未生成 .db"
        engine_for = create_engine(f"sqlite:///{db_path}")
        print(f"  [seed]  {db_path.name}（{example_dir.name} 示例库）")

    def provider(ds_id: int):
        # 占位符与真实 id 一律映射到示例自带库（mock 模式：不连外部数据源）
        if engine_for is None:
            raise RuntimeError(f"流程含 sql_source 节点但示例目录没有 seed.py 演示库（datasource_id={ds_id}）")
        return engine_for

    run_params = (pkg.get("example_run") or {}).get("params") or {}
    result = Engine(connection_provider=provider).run(flow, run_params)
    if result.error:
        detail = "; ".join(f"{nid}: {err}" for nid, err in (result.node_errors or {}).items()) or result.error
        raise RuntimeError(f"试运行失败: {detail}")

    rows = 0
    if isinstance(result.output, dict) and isinstance(result.output.get("records"), list):
        rows = len(result.output["records"])
    elif isinstance(result.output, list):
        rows = len(result.output)
    expect = (pkg.get("example_run") or {}).get("expect") or {}
    min_rows = expect.get("min_rows")
    note = expect.get("note", "")
    ok = "OK" if min_rows is None or rows >= min_rows else f"行数不足: 期望 ≥{min_rows}，实际 {rows}"
    print(f"  [run]   params={run_params} -> {rows} 行, {result.duration_ms}ms  {ok}  {note}")
    if isinstance(ok, str) and ok != "OK":
        raise AssertionError(f"{name}: {ok}")


def main() -> None:
    pkgs = sorted((ROOT / "examples").rglob("*.json"))
    if not pkgs:
        print("未找到示例流程包（examples/**/*.json）")
        sys.exit(1)
    print(f"== DataSail 示例流程校验：{len(pkgs)} 个流程包 ==")
    failed: list[str] = []
    for p in pkgs:
        print(f"\n[{p.relative_to(ROOT)}]")
        try:
            _run_one(p)
        except (DslValidationError, RuntimeError, AssertionError, ValueError) as exc:
            failed.append(f"{p.relative_to(ROOT)}: {exc}")
            print(f"  [FAIL] {exc}")
    print(f"\n== 结果：{len(pkgs) - len(failed)}/{len(pkgs)} 通过 ==")
    if failed:
        print("失败清单：")
        for f in failed:
            print(f"  - {f}")
        sys.exit(1)


if __name__ == "__main__":
    main()
