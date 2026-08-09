"""E4：AI 辅助生成流程 — 自然语言 → 可运行 DSL（旗舰体验）。

- 调 OpenAI 兼容 /chat/completions（httpx，超时 30s）；
- 返回的 DSL 必须通过现有 validator + sqlguard 只读校验：非法则带错误回退重试 1 次，
  仍非法则 422 逐条列出错误；
- 未配置 AI_API_KEY 时返回 501（前端据此隐藏入口并提示原因）。

配置来自 .env：AI_BASE_URL / AI_API_KEY / AI_MODEL（见 app/config.py Settings）。
"""
from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from httpx import Client, RequestError
from pydantic import BaseModel, Field, ValidationError

from ..config import settings
from ..engine.dsl import Edge, Flow, Node
from ..engine.sqlguard import SqlGuardError, validate_readonly_sql
from ..engine.validator import DslValidationError, validate
from ..models import User
from .deps import get_current_user

router = APIRouter(prefix="/api/ai", tags=["ai"])

AI_TIMEOUT = 30.0
AI_MAX_RETRIES = 1  # 校验失败回退重试次数（共 2 次调用）

# DataSail DSL 说明 + 节点谱系 + 安全约束（注入 system prompt）
SYSTEM_PROMPT = """你是 DataSail 数帆低代码平台的数据流程设计师。用户用中文描述需求，你输出一份可直接运行的流程 DSL（JSON）。

DSL 结构：
{"nodes": [{"id": "n1", "type": "...", "label": "中文名", "config": {...}}], "edges": [{"id": "e1", "source": "n1", "target": "n2"}]}

节点类型与 config 字段（节点谱系）：
- start 开始（可选）：{"params": [{"name": "city", "type": "string", "required": false, "default": null, "description": "说明"}]}，声明请求参数
- sql_source 数据查询：{"datasource_id": null, "sql": "SELECT ...", "params": {}}，从数据库读数据
- csv_source CSV 数据：{"csv_text": "列1,列2\\n值1,值2", "has_header": true}，粘贴即数据源
- constant 常量数据：{"fields": ["name", "amount"], "rows": [{"name": "A", "amount": 100}]}，手工数据
- http_source HTTP 请求：{"method": "GET", "url": "https://...", "headers": {}, "body": "", "params": {}, "data_path": ""}
- transform 数据转换：{"operation": "map|filter|aggregate|dedup|compute|sort|limit", ...}
  - map 映射选字段：{"fields": [{"field": "name", "as": "姓名"}]}
  - filter 过滤：{"rules": [{"expr": "amount > 100"}]}（expr 是 Python 表达式，可引用记录字段）
  - aggregate 聚合：{"group_by": ["product"], "aggregations": [{"field": "amount", "func": "sum", "as": "total"}]}（func: sum|avg|min|max|count|count_distinct）
  - dedup 去重：{"dedup_on": ["id"]}
  - compute 计算列：{"expressions": [{"as": "gross", "expr": "price * qty"}]}
  - sort 排序：{"sort_by": [{"field": "total", "order": "desc"}]}
  - limit 限量：{"limit": 10}
- join 表连接：{"left_node": "n2", "right_node": "n3", "join_type": "inner|left", "left_key": "id", "right_key": "id", "right_prefix": ""}
- union 集合运算：{"operation": "union|intersect|except"}，多路输入合并
- branch 条件分支：{"condition": "amount > 100"}，真/假出边分别加 {"condition": true} / {"condition": false}
- output 输出：{"fields": [{"field": "name", "as": "客户名"}]}，空数组 = 输出全部字段
- note 便签：{"text": "说明"}，仅注释不执行

硬性约束（违反会被系统拒绝）：
1. SQL 只允许单条只读 SELECT：禁止分号、禁止 INSERT/UPDATE/DELETE/DROP/ALTER/CREATE 等任何写操作；
2. 节点 id 全局唯一；edges 的 source/target 必须引用已存在的节点 id；流程不允许存在循环依赖；
3. 通常从「开始」或数据源节点出发，链到「输出」节点结束；聚合、排序等中间处理用 transform；
4. 只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。"""


class GenerateFlowRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000, description="中文自然语言描述")
    flow_name: str | None = Field(default=None, max_length=100, description="可选：生成流程的名称")


@router.get("/status")
def ai_status(user: User = Depends(get_current_user)):
    """AI 生成可用性探测：前端据此决定是否渲染「AI 生成」按钮。"""
    enabled = bool(settings.ai_api_key)
    return {
        "enabled": enabled,
        "model": settings.ai_model if enabled else None,
        "reason": None if enabled else "AI 未配置：请在 .env 设置 AI_API_KEY 后重启",
    }


@router.post("/generate-flow")
def generate_flow(body: GenerateFlowRequest, user: User = Depends(get_current_user)):
    """自然语言 → 校验通过的 DSL。非法时带错误回退重试 1 次，仍非法则 422 逐条列出。"""
    if not settings.ai_api_key:
        raise HTTPException(status_code=501, detail="AI 未配置：请在 .env 设置 AI_API_KEY 后重启")

    dsl, errors, warnings = _generate_valid_dsl(body.prompt, body.flow_name)
    if dsl is None:
        detail = "DSL 校验失败（AI 重试后仍不通过）：\n" + "\n".join(f"- {e}" for e in errors)
        raise HTTPException(status_code=422, detail=detail)

    nodes_summary = [
        {"name": n["id"], "type": n["type"], "label": n.get("label") or n["id"]} for n in dsl["nodes"]
    ]
    return {
        "flow_dsl": dsl,
        "nodes_summary": nodes_summary,
        "edges_count": len(dsl["edges"]),
        "warnings": warnings or None,
    }


# ---------- 内部实现 ----------

def _generate_valid_dsl(prompt: str, flow_name: str | None) -> tuple[dict | None, list[str], list[str]]:
    """最多 2 次调用（首次 + 校验失败回退 1 次）。返回 (dsl, errors, warnings)。"""
    last_errors: list[str] = []
    for attempt in range(AI_MAX_RETRIES + 1):
        user_msg = f"流程名称：{flow_name}\n\n{prompt}" if flow_name else prompt
        if last_errors:
            user_msg += (
                "\n\n【上一次输出的 DSL 未通过校验，错误如下】\n"
                + "\n".join(f"- {e}" for e in last_errors)
                + "\n请修正后重新输出完整的 DSL JSON。"
            )
        content = _call_chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ]
        )
        dsl, errors, warnings = _validate_generated_dsl(content)
        if dsl is not None:
            return dsl, [], warnings
        last_errors = errors
    return None, last_errors, []


def _call_chat(messages: list[dict]) -> str:
    """调 OpenAI 兼容 /chat/completions，返回 assistant 文本内容。"""
    url = f"{settings.ai_base_url.rstrip('/')}/chat/completions"
    payload: dict[str, Any] = {
        "model": settings.ai_model,
        "messages": messages,
        "temperature": 0.2,
    }
    try:
        with Client(timeout=AI_TIMEOUT) as client:
            resp = client.post(
                url,
                headers={"Authorization": f"Bearer {settings.ai_api_key}", "Content-Type": "application/json"},
                json=payload,
            )
        if resp.status_code >= 400:
            raise HTTPException(status_code=502, detail=f"AI 服务返回错误 {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        return data["choices"][0]["message"]["content"]
    except RequestError as exc:
        raise HTTPException(status_code=502, detail=f"AI 服务调用失败: {exc}") from exc
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"AI 服务响应格式异常: {exc}") from exc


def _strip_code_fence(text: str) -> str:
    """去掉 ```json ... ``` 围栏（部分模型习惯性输出 markdown）。"""
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    # 无围栏：截取首个 { 到最后一个 } 之间的内容
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        return text[start : end + 1]
    return text


def _validate_generated_dsl(raw: str) -> tuple[dict | None, list[str], list[str]]:
    """校验 AI 返回的 DSL：JSON 解析 → 节点/连线模型 → 拓扑/引用 → SQL 只读。

    返回 (dsl, errors, warnings)；errors 非空即非法，逐条可读。
    """
    errors: list[str] = []
    warnings: list[str] = []

    try:
        dsl = json.loads(_strip_code_fence(raw))
    except json.JSONDecodeError as exc:
        return None, [f"AI 返回的不是有效 JSON（{exc}）"], []

    if not isinstance(dsl, dict):
        return None, ["AI 返回的 JSON 顶层必须是对象 { nodes, edges }"], []
    if not isinstance(dsl.get("nodes"), list):
        return None, ["DSL 缺少 nodes 数组"], []
    if not isinstance(dsl.get("edges"), list):
        return None, ["DSL 缺少 edges 数组"], []

    # 1) 节点 / 连线模型逐条校验（收集全部错误，不中断）
    nodes: list[Node] = []
    try:
        nodes = [Node(**n) for n in dsl["nodes"]]
    except ValidationError as exc:
        for e in exc.errors():
            loc = ".".join(str(x) for x in e["loc"])
            errors.append(f"节点 {loc}: {e['msg']}")
    edges: list[Edge] = []
    try:
        edges = [Edge(**e) for e in dsl["edges"]]
    except ValidationError as exc:
        for e in exc.errors():
            loc = ".".join(str(x) for x in e["loc"])
            errors.append(f"连线 {loc}: {e['msg']}")
    if errors:
        return None, errors, []

    # 2) 拓扑 / 引用 / 环
    flow = Flow(name="AI 生成", nodes=nodes, edges=edges)
    try:
        validate(flow)
    except DslValidationError as exc:
        errors.append(str(exc))

    # 3) SQL 只读校验（每个 sql_source 都查）
    for n in nodes:
        if n.type == "sql_source":
            sql = n.config.get("sql", "")
            try:
                validate_readonly_sql(sql)
            except SqlGuardError as exc:
                errors.append(f"节点「{n.label or n.id}」SQL 非法: {exc}")
            if n.config.get("datasource_id") is None:
                warnings.append(f"节点「{n.label or n.id}」的数据源未配置，上画布后请在属性面板选择数据源")

    if errors:
        return None, errors, []

    # 4) 结构提示（不阻塞）
    if not any(n.type == "output" for n in nodes):
        warnings.append("流程没有「输出」节点，试运行将没有最终输出（可拖入「输出」节点）")
    if not any(n.type == "start" for n in nodes):
        warnings.append("流程没有「开始」节点，无法声明请求参数（如无需参数可忽略）")

    return dsl, [], warnings
