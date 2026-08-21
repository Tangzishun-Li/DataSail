"""表单 OpenAPI 文档（P7-1）。

为单个表单生成专属 OpenAPI 3.0 schema（GET /api/forms/{id}/openapi.json），
覆盖三类端点，供第三方系统（Postman / curl / SDK 生成器）自动发现和调用：

- 公开填写：GET /form/{token}、POST /form/{token}/responses（token 需发布后获取）
- 管理端：GET/PUT /api/forms/{id}、GET /api/forms/{id}/responses、POST /api/forms/{id}/publish
- 开放数据：GET /api/open/form/{id}/data（Bearer FormApiKey，P5-5）

fields 部分动态从 form.definition.fields 生成：每种字段类型映射到
对应的 JSON Schema type/format（与 form_public._validate_field_answer 的
服务端校验语义一致）。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..config import APP_VERSION
from ..db import get_db
from ..models import User
from ..models.forms import Form
from .deps import get_current_user, get_owned_or_404

router = APIRouter(prefix="/api/forms", tags=["form-openapi"])

# ── 字段类型 → JSON Schema 映射 ──────────────────────────────────────────────
# 与 form_public._validate_field_answer 的类型校验语义对齐：
#   number/money/rating/formula → number（rating 另有 min/max 默认 1-5）
#   select/radio → enum（options[].value 优先，回退 label）
#   multiselect/checkbox → array of enum
#   email → string + format=email；date → string + format=date
#   url/phone/id_card/text/textarea/reference/signature → string
#   address → object（province/city/district/street）
#   file → string（file_id 引用，上传走 POST /form/{token}/upload）


def _options_enum(config: dict[str, Any]) -> list[Any] | None:
    """select/radio/multiselect/checkbox 的合法值列表（value 优先，回退 label）。"""
    options = config.get("options") or []
    values: list[Any] = []
    for opt in options:
        if not isinstance(opt, dict):
            continue
        val = opt.get("value", opt.get("label"))
        if val is not None and val not in values:
            values.append(val)
    return values or None


def field_json_schema(field: dict[str, Any]) -> dict[str, Any]:
    """单个表单字段定义 → JSON Schema 片段。

    config 中的 min/max/max_length/pattern 同步映射到 schema 约束，
    使第三方 SDK 生成的校验与服务端一致。
    """
    ftype = str(field.get("type", "text"))
    config = field.get("config") or {}
    schema: dict[str, Any] = {"description": field.get("label") or field.get("id", "")}

    if ftype in ("number", "money", "formula"):
        schema["type"] = "number"
        if config.get("min") is not None:
            schema["minimum"] = config["min"]
        if config.get("max") is not None:
            schema["maximum"] = config["max"]
        if ftype == "money" and config.get("currency"):
            schema["description"] = f"{schema['description']}（货币: {config['currency']}）"
    elif ftype == "rating":
        schema["type"] = "integer"
        schema["minimum"] = config.get("min", 1)
        schema["maximum"] = config.get("max", 5)
    elif ftype in ("select", "radio"):
        schema["type"] = "string"
        enum_vals = _options_enum(config)
        if enum_vals:
            schema["enum"] = enum_vals
    elif ftype in ("multiselect", "checkbox"):
        schema["type"] = "array"
        enum_vals = _options_enum(config)
        item: dict[str, Any] = {"type": "string"}
        if enum_vals:
            item["enum"] = enum_vals
        schema["items"] = item
        if config.get("min_select"):
            schema["minItems"] = config["min_select"]
        if config.get("max_select"):
            schema["maxItems"] = config["max_select"]
    elif ftype == "email":
        schema["type"] = "string"
        schema["format"] = "email"
    elif ftype == "date":
        schema["type"] = "string"
        schema["format"] = "date"
        schema["description"] = f"{schema['description']}（ISO 8601，如 2026-08-21）"
    elif ftype == "url":
        schema["type"] = "string"
        schema["format"] = "uri"
    elif ftype == "address":
        schema["type"] = "object"
        schema["properties"] = {
            "province": {"type": "string", "description": "省/市"},
            "city": {"type": "string", "description": "市/区"},
            "district": {"type": "string", "description": "区/县"},
            "street": {"type": "string", "description": "街道（选填）"},
        }
        levels = config.get("levels") or ["province", "city", "district"]
        required_levels = [lv for lv in levels if lv in ("province", "city", "district")]
        if required_levels:
            schema["required"] = required_levels
    elif ftype == "signature":
        schema["type"] = "string"
        schema["description"] = (
            f"{schema['description']}（data URL，image/png;base64 画布签名）"
        )
    elif ftype == "file":
        schema["type"] = "string"
        schema["description"] = (
            f"{schema['description']}（先 POST /form/{{token}}/upload 上传，"
            "提交时通过 files 字段引用 file_id）"
        )
    else:
        # text / textarea / phone / id_card / reference 及未知类型 → string
        schema["type"] = "string"
        if ftype == "phone":
            schema["description"] = f"{schema['description']}（手机号，如 13800138000）"
        elif ftype == "id_card":
            schema["description"] = f"{schema['description']}（18 位身份证号）"
        if config.get("max_length"):
            schema["maxLength"] = config["max_length"]
        if config.get("pattern"):
            schema["pattern"] = config["pattern"]
    return schema


def answers_object_schema(definition: dict[str, Any]) -> dict[str, Any]:
    """form.definition → answers 对象的完整 JSON Schema。"""
    fields = definition.get("fields") or []
    properties = {f["id"]: field_json_schema(f) for f in fields if f.get("id")}
    required = [f["id"] for f in fields if f.get("id") and f.get("required")]
    schema: dict[str, Any] = {
        "type": "object",
        "description": "表单答案，key 为字段 id",
        "properties": properties,
    }
    if required:
        schema["required"] = required
    return schema


# ── 文档生成 ─────────────────────────────────────────────────────────────────


def _error_response(description: str) -> dict[str, Any]:
    return {
        "description": description,
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "properties": {"detail": {"type": "string"}},
                }
            }
        },
    }


def generate_form_openapi(form: Form) -> dict[str, Any]:
    """生成表单专属 OpenAPI 3.0 文档。

    未发布表单也可生成（帮助开发者调试），但公开端点标注需先发布获取 token。
    """
    definition = form.definition or {}
    answers_schema = answers_object_schema(definition)
    form_id = form.id
    is_published = form.status == "published"

    # ── 公开端点：GET /form/{token} ──
    get_form_def_op: dict[str, Any] = {
        "summary": f"获取表单「{form.title}」的公开定义",
        "description": (
            "公开填写入口：返回表单标题、描述、字段定义和布局，用于渲染填写页面。\n"
            "无需鉴权。token 为发布表单时生成的分享令牌"
            f"（POST /api/forms/{form_id}/publish 返回 share_token）。\n"
            + ("" if is_published else f"\n⚠️ 当前表单状态为 {form.status}，需先发布才能通过 token 访问。")
        ),
        "parameters": [
            {
                "name": "token",
                "in": "path",
                "required": True,
                "description": "分享令牌（发布时生成）",
                "schema": {"type": "string"},
            },
            {
                "name": "lang",
                "in": "query",
                "required": False,
                "description": "多语言渲染（P4-5，如 zh/en）",
                "schema": {"type": "string"},
            },
        ],
        "responses": {
            "200": {
                "description": "表单定义",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "description": {"type": "string"},
                                "fields": {
                                    "type": "array",
                                    "items": {"type": "object"},
                                    "description": "字段定义列表",
                                },
                                "layout": {"type": "object"},
                                "require_captcha": {"type": "boolean"},
                            },
                        }
                    }
                },
            },
            "404": _error_response("token 无效"),
            "410": _error_response("表单已过期/关闭/达到回复上限"),
        },
    }

    # ── 公开端点：POST /form/{token}/responses ──
    submit_op: dict[str, Any] = {
        "summary": f"提交「{form.title}」回复",
        "description": (
            "核心填写端点：提交 answers（key 为字段 id）。\n"
            "服务端按表单定义校验类型/必填/范围；formula 字段自动计算。\n"
            "文件字段先调 POST /form/{token}/upload 拿 file_id，再在 files 里引用。\n"
            + ("" if is_published else f"\n⚠️ 当前表单状态为 {form.status}，需先发布才能提交。")
        ),
        "parameters": [
            {
                "name": "token",
                "in": "path",
                "required": True,
                "description": "分享令牌（发布时生成）",
                "schema": {"type": "string"},
            }
        ],
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "answers": answers_schema,
                            "files": {
                                "type": "object",
                                "description": "{field_id: [file_id, ...]}，文件字段引用上传结果",
                                "additionalProperties": {
                                    "type": "array",
                                    "items": {"type": "integer"},
                                },
                            },
                            "captcha_id": {"type": "string", "description": "验证码 id（启用验证码时必填）"},
                            "captcha_answer": {"type": "string", "description": "验证码答案"},
                        },
                        "required": ["answers"],
                    },
                    "example": {
                        "answers": {
                            f["id"]: _example_value(f)
                            for f in (definition.get("fields") or [])
                            if f.get("id") and f.get("type") != "file"
                        }
                    },
                }
            },
        },
        "responses": {
            "201": {
                "description": "提交成功",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "integer", "description": "回复 id"},
                                "created_at": {"type": "string", "format": "date-time"},
                            },
                        }
                    }
                },
            },
            "400": _error_response("校验失败（detail.errors 为字段级错误列表）"),
            "404": _error_response("token 无效"),
            "410": _error_response("表单已关闭/过期/达到上限"),
            "429": _error_response("提交频率超限（Retry-After 头给出秒数）"),
        },
    }

    # ── 管理端点：GET/PUT /api/forms/{id} ──
    form_obj_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "id": {"type": "integer"},
            "name": {"type": "string"},
            "title": {"type": "string"},
            "description": {"type": "string"},
            "definition": {
                "type": "object",
                "description": "表单字段定义（fields + layout）",
            },
            "status": {
                "type": "string",
                "enum": ["draft", "published", "closed", "expired"],
            },
            "settings": {"type": "object"},
            "theme": {"type": "string"},
            "linked_flow_id": {"type": "integer", "nullable": True},
            "created_at": {"type": "string", "format": "date-time"},
            "updated_at": {"type": "string", "format": "date-time"},
            "published_at": {"type": "string", "format": "date-time", "nullable": True},
            "response_count": {"type": "integer"},
            "share_count": {"type": "integer"},
        },
    }
    get_form_op: dict[str, Any] = {
        "summary": f"获取表单「{form.title}」详情（管理）",
        "description": "返回完整字段定义与回复/分享统计。需登录态（Bearer JWT）。",
        "responses": {
            "200": {
                "description": "表单详情",
                "content": {"application/json": {"schema": form_obj_schema}},
            },
            "401": _error_response("未登录"),
            "404": _error_response("表单不存在或无权访问"),
        },
    }
    put_form_op: dict[str, Any] = {
        "summary": f"更新表单「{form.title}」（管理）",
        "description": "部分更新：仅传需要修改的字段。definition 变更会走服务端校验。",
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "maxLength": 128},
                            "title": {"type": "string", "maxLength": 256},
                            "description": {"type": "string"},
                            "definition": {
                                "type": "object",
                                "description": "{fields: [{id,type,label,required,config}], layout}",
                            },
                            "settings": {"type": "object"},
                            "theme": {"type": "string"},
                        },
                    }
                }
            },
        },
        "responses": {
            "200": {
                "description": "更新后的表单",
                "content": {"application/json": {"schema": form_obj_schema}},
            },
            "401": _error_response("未登录"),
            "404": _error_response("表单不存在或无权访问"),
            "409": _error_response("name 已被其他表单占用"),
            "422": _error_response("definition 校验失败"),
        },
    }

    # ── 管理端点：GET /api/forms/{id}/responses ──
    list_responses_op: dict[str, Any] = {
        "summary": f"查询「{form.title}」回复列表（管理）",
        "description": (
            "分页返回回复；支持全文搜索、状态筛选、时间范围。\n"
            "匿名模式（P6-1）下不返回 respondent_* 字段；已删除/已归档回复默认排除。"
        ),
        "parameters": [
            {
                "name": "page",
                "in": "query",
                "schema": {"type": "integer", "minimum": 1, "default": 1},
            },
            {
                "name": "page_size",
                "in": "query",
                "schema": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            {
                "name": "q",
                "in": "query",
                "schema": {"type": "string"},
                "description": "全文搜索 answers JSON 任意字段值",
            },
            {
                "name": "status",
                "in": "query",
                "schema": {"type": "string"},
                "description": "按状态筛选（submitted/...）",
            },
            {
                "name": "date_from",
                "in": "query",
                "schema": {"type": "string", "format": "date-time"},
                "description": "起始时间 ISO 8601",
            },
            {
                "name": "date_to",
                "in": "query",
                "schema": {"type": "string", "format": "date-time"},
                "description": "截止时间 ISO 8601",
            },
        ],
        "responses": {
            "200": {
                "description": "回复列表（items 内 answers 的字段 schema 见 FormAnswers）",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "total": {"type": "integer"},
                                "page": {"type": "integer"},
                                "page_size": {"type": "integer"},
                                "items": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "integer"},
                                            "answers": {"$ref": "#/components/schemas/FormAnswers"},
                                            "status": {"type": "string"},
                                            "created_at": {"type": "string", "format": "date-time"},
                                            "respondent_ip": {"type": "string"},
                                            "respondent_ua": {"type": "string"},
                                        },
                                    },
                                },
                            },
                        }
                    }
                },
            },
            "401": _error_response("未登录"),
            "404": _error_response("表单不存在或无权访问"),
        },
    }

    # ── 管理端点：POST /api/forms/{id}/publish ──
    publish_op: dict[str, Any] = {
        "summary": f"发布表单「{form.title}」（管理）",
        "description": (
            "draft→published，返回 share_token（即公开端点的 token）。\n"
            "仅 draft 状态可发布；重复发布返回 400。"
        ),
        "responses": {
            "200": {
                "description": "发布成功",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "integer"},
                                "status": {"type": "string"},
                                "published_at": {"type": "string", "format": "date-time"},
                                "share_token": {
                                    "type": "string",
                                    "description": "分享令牌，用于公开填写端点 /form/{token}",
                                },
                            },
                            "required": ["id", "status", "published_at", "share_token"],
                        }
                    }
                },
            },
            "400": _error_response("当前状态不允许发布（仅 draft 可发布）"),
            "401": _error_response("未登录"),
            "404": _error_response("表单不存在或无权访问"),
        },
    }

    # ── 开放数据端点：GET /api/open/form/{id}/data ──
    open_data_op: dict[str, Any] = {
        "summary": f"读取「{form.title}」回复数据（开放 API）",
        "description": (
            "第三方系统通过表单 API Key（非登录态）读取回复数据。\n"
            "鉴权：Authorization: Bearer <FormApiKey>（在「开放 API」页创建）。\n"
            "支持 JSON（默认）/ CSV 格式与 limit/offset 分页。"
        ),
        "parameters": [
            {
                "name": "form_id",
                "in": "path",
                "required": True,
                "schema": {"type": "integer"},
            },
            {
                "name": "format",
                "in": "query",
                "schema": {"type": "string", "enum": ["json", "csv"], "default": "json"},
            },
            {
                "name": "limit",
                "in": "query",
                "schema": {"type": "integer", "minimum": 1, "maximum": 10000, "default": 100},
            },
            {
                "name": "offset",
                "in": "query",
                "schema": {"type": "integer", "minimum": 0, "default": 0},
            },
        ],
        "responses": {
            "200": {
                "description": "回复数据（csv 格式时返回 text/csv 附件）",
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "form_id": {"type": "integer"},
                                "total": {"type": "integer"},
                                "data": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "integer"},
                                            "answers": {"$ref": "#/components/schemas/FormAnswers"},
                                            "status": {"type": "string"},
                                            "created_at": {"type": "string", "format": "date-time"},
                                        },
                                    },
                                },
                            },
                        }
                    },
                    "text/csv": {"schema": {"type": "string"}},
                },
            },
            "401": _error_response("缺少/无效 Bearer Token"),
            "403": _error_response("Key 被禁用/已过期/无权访问此表单"),
            "404": _error_response("表单不存在"),
        },
    }

    return {
        "openapi": "3.0.3",
        "info": {
            "title": f"{form.title}（DataSail 表单）",
            "version": "1.0.0",
            "description": (
                f"表单「{form.title}」（id={form_id}，当前状态 {form.status}）的专属 API 文档。\n\n"
                f"- 公开填写：无需鉴权，token 为发布时返回的 share_token\n"
                f"- 管理端点：需登录态（Bearer JWT）\n"
                f"- 开放数据：需表单 API Key（Bearer，管理端「开放 API」页创建）\n"
                f"- 平台版本：DataSail v{APP_VERSION}\n"
                f"- 生成时间戳：文档随表单定义实时生成，fields schema 与服务端校验一致"
            ),
        },
        "servers": [
            {
                "url": "/",
                "description": "DataSail 服务（相对路径，导入 Postman 后请设置 baseUrl）",
            }
        ],
        "paths": {
            "/form/{token}": {
                "parameters": [
                    {
                        "name": "token",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
                "get": get_form_def_op,
            },
            "/form/{token}/responses": {"post": submit_op},
            f"/api/forms/{form_id}": {
                "parameters": [
                    {
                        "name": "form_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "get": get_form_op,
                "put": put_form_op,
            },
            f"/api/forms/{form_id}/responses": {"get": list_responses_op},
            f"/api/forms/{form_id}/publish": {"post": publish_op},
            f"/api/open/form/{form_id}/data": {"get": open_data_op},
        },
        "components": {
            "schemas": {
                "FormAnswers": answers_schema,
                "FormObject": form_obj_schema,
            },
            "securitySchemes": {
                "FormApiKeyBearer": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "表单数据开放 API Key（ds_ 前缀，仅创建时显示一次）",
                },
                "JwtBearer": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "管理端登录态 JWT（/api/auth/login 获取）",
                },
            },
        },
        # 管理端/开放数据端点在 operation 级声明 security；文档本身无需鉴权
        "security": [],
        "tags": [
            {"name": "public", "description": "公开填写（token 鉴权）"},
            {"name": "manage", "description": "管理端（JWT 鉴权）"},
            {"name": "open-data", "description": "开放数据（FormApiKey 鉴权）"},
        ],
    }


def _example_value(field: dict[str, Any]) -> Any:
    """按字段类型生成提交示例值（用于 requestBody.example）。"""
    ftype = str(field.get("type", "text"))
    config = field.get("config") or {}
    if ftype in ("number", "money"):
        return config.get("min") if config.get("min") is not None else 1
    if ftype in ("rating", "formula"):
        return config.get("min", 1)
    if ftype in ("select", "radio", "reference"):
        options = config.get("options") or []
        if options:
            opt = options[0]
            return opt.get("value", opt.get("label"))
        return "选项A"
    if ftype in ("multiselect", "checkbox"):
        options = config.get("options") or []
        if options:
            opt = options[0]
            return [opt.get("value", opt.get("label"))]
        return []
    if ftype == "email":
        return "user@example.com"
    if ftype == "date":
        return "2026-08-21"
    if ftype == "url":
        return "https://example.com"
    if ftype == "phone":
        return "13800138000"
    if ftype == "id_card":
        return "110101199003070000"
    if ftype == "address":
        return {"province": "北京市", "city": "北京市", "district": "朝阳区", "street": ""}
    if ftype == "signature":
        return "data:image/png;base64,..."
    return "示例内容"


# ── 端点 ─────────────────────────────────────────────────────────────────────


@router.get("/{form_id}/openapi.json")
def form_openapi_doc(
    form_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """表单专属 OpenAPI 3.0 文档。

    - 未发布表单也可生成（帮助开发者调试），公开端点处标注状态提示
    - openapi_enabled=False 时返回 404（表单级开关）
    - 需登录态（文档含管理端点，不对外暴露）
    """
    form = get_owned_or_404(db, Form, form_id, user)
    settings = form.settings or {}
    # P7-1：开关——模型列优先（None=未设置），settings.openapi_enabled 兜底；默认启用
    enabled = form.openapi_enabled
    if enabled is None:
        enabled = settings.get("openapi_enabled", True)
    if not enabled:
        raise HTTPException(status_code=404, detail="该表单未启用 OpenAPI 文档")

    doc = generate_form_openapi(form)
    return JSONResponse(content=doc, headers={"Cache-Control": "no-store"})
