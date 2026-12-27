"""公开表单端点：GET /form/{token} + POST /form/{token}/responses + POST /form/{token}/upload + GET /form/{token}/status + GET /form/{token}/embed。

无需鉴权，通过 token 哈希匹配 form_shares 表访问表单。
参考轨道文本 4.4-4.5 + 架构文档 5.2-5.3。
"""
from __future__ import annotations

import ast
import json as _json
import operator
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form as FastAPIForm, HTTPException, Request, Response as FastAPIResponse, UploadFile
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import DATA_DIR
from ..db import get_db
from ..events import publish_form_response
from ..models.forms import Form, FormFile, FormResponse, FormShare
from ..ratelimit import check_rate_limit_full
from ..services.captcha_service import generate_captcha, verify_captcha
from ..services.encryption_service import encrypt_dict_answers
from ..share import hash_token

router = APIRouter(prefix="/form", tags=["form-public"])

# ── 常量 ──

_MAX_UPLOAD_SIZE_MB = 10
_MAX_UPLOAD_SIZE_BYTES = _MAX_UPLOAD_SIZE_MB * 1024 * 1024
_UPLOAD_DIR = DATA_DIR / "uploads" / "forms"
ALLOWED_MIME_PREFIXES = ("image/", "application/pdf", "text/", "application/msword",
                          "application/vnd.openxmlformats-", "application/vnd.ms-excel",
                          "application/vnd.ms-powerpoint")


# ── 请求/响应模型 ──


class ResponseSubmit(BaseModel):
    """提交回复请求体。"""
    answers: dict[str, Any]
    files: dict[str, list[int]] | None = None
    captcha_id: str | None = None
    captcha_answer: str | None = None
    department_id: int | None = None


class FormDefinition(BaseModel):
    """表单定义（公开）。"""
    title: str
    description: str
    fields: list[dict[str, Any]]
    layout: dict[str, Any]


class ResponseCreated(BaseModel):
    """回复创建成功响应。"""
    id: int
    created_at: str


class UploadResult(BaseModel):
    """文件上传成功响应。"""
    file_id: int
    field_id: str
    original_name: str


class FormStatus(BaseModel):
    """表单状态。"""
    fillable: bool
    reason: str | None = None

# ── 辅助函数 ──


def _resolve_share(token: str, db: Session) -> tuple[FormShare, Form]:
    """根据 token 查找活跃的分享链接，返回 (share, form)。"""
    token_hash = hash_token(token)
    share = db.query(FormShare).filter(FormShare.token_hash == token_hash).first()
    if not share or not share.is_active:
        raise HTTPException(status_code=404, detail="表单链接无效或已失效")
    form = db.get(Form, share.form_id)
    if not form:
        raise HTTPException(status_code=404, detail="表单不存在")
    return share, form


def _check_form_state(form: Form, share: FormShare, db: Session) -> None:
    """检查表单是否可填写：published + 未过期 + 未超最大回复数。"""
    # P11-4：回收站中的表单不可公开填写
    if form.deleted_at is not None:
        raise HTTPException(status_code=404, detail="表单不存在")
    if form.status != "published":
        raise HTTPException(status_code=410, detail="表单未发布或已关闭")

    # 过期时间检查（share.expires_at 或 form settings.deadline）
    settings_data = form.settings or {}
    deadline = settings_data.get("deadline")
    now = datetime.now(timezone.utc)

    if share.expires_at:
        exp = share.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < now:
            raise HTTPException(status_code=410, detail="表单链接已过期")

    if deadline:
        if isinstance(deadline, str):
            try:
                deadline_dt = datetime.fromisoformat(deadline)
            except ValueError:
                deadline_dt = None
        else:
            deadline_dt = deadline
        if deadline_dt:
            if deadline_dt.tzinfo is None:
                deadline_dt = deadline_dt.replace(tzinfo=timezone.utc)
            if deadline_dt < now:
                raise HTTPException(status_code=410, detail="表单已过截止时间")

    # 最大回复数
    max_responses = settings_data.get("max_responses", 0)
    if max_responses > 0:
        count = db.query(FormResponse).filter(
            FormResponse.form_id == form.id, FormResponse.deleted_at.is_(None)
        ).count()
        if count >= max_responses:
            raise HTTPException(status_code=410, detail="表单已达到最大回复数上限")


# ── 公式安全求值 ──

_SAFE_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _safe_eval_formula(expression: str, answers: dict[str, Any]) -> float | None:
    """安全求值公式表达式。

    只允许数字、运算符 (+,-,*,/,% )、括号和 {field_id} 引用。
    返回计算结果或 None（解析失败时）。
    """
    if not expression:
        return None

    # 1) 替换 {field_id} → 实际值
    def _replace_ref(m: re.Match) -> str:
        fid = m.group(1)
        val = answers.get(fid)
        if val is None or val == "":
            raise ValueError(f"field {fid} not answered")
        return str(float(val))

    try:
        expr = re.sub(r"\{(\w+)\}", _replace_ref, expression)
    except (ValueError, TypeError):
        return None

    # 2) 校验字符白名单：数字、运算符、括号、空格、小数点
    if re.search(r"[^0-9+\-*/%().\s]", expr):
        return None

    # 3) AST 求值
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError):
        return None

    def _eval_node(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval_node(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPERATORS:
            left = _eval_node(node.left)
            right = _eval_node(node.right)
            if isinstance(node.op, ast.Div) and right == 0:
                raise ZeroDivisionError
            return _SAFE_OPERATORS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPERATORS:
            return _SAFE_OPERATORS[type(node.op)](_eval_node(node.operand))
        raise ValueError("unsupported node")

    try:
        return _eval_node(tree)
    except (ValueError, ZeroDivisionError, TypeError, AttributeError):
        return None


def _validate_field_answer(field: dict, value: Any) -> str | None:
    """校验单个字段的答案，返回错误信息或 None（通过）。"""
    field_id = field.get("id", "")
    field_type = field.get("type", "text")
    label = field.get("label", field_id)
    config = field.get("config", {})

    # 必填检查
    if field.get("required", False):
        if value is None or (isinstance(value, str) and not value.strip()):
            return f"「{label}」为必填项"
        if isinstance(value, list) and len(value) == 0:
            return f"「{label}」为必填项"
        if isinstance(value, dict):
            # address 类型：province/city/district 必填
            if field_type == "address":
                required_levels = config.get("levels", ["province", "city", "district"])
                for lvl in required_levels:
                    if lvl in ("province", "city", "district"):
                        if not value.get(lvl, "").strip():
                            level_label = {"province": "省/市", "city": "市/区", "district": "区/县"}[lvl]
                            return f"「{label}」的{level_label}为必填项"

    # 非必填且为空，跳过后续校验
    if value is None or (isinstance(value, str) and not value.strip()):
        return None

    # 类型校验
    if field_type == "number":
        if not isinstance(value, (int, float)):
            try:
                float(value)
            except (ValueError, TypeError):
                return f"「{label}」需要是数字"
        num = float(value)
        min_val = config.get("min")
        max_val = config.get("max")
        if min_val is not None and num < min_val:
            return f"「{label}」不能小于 {min_val}"
        if max_val is not None and num > max_val:
            return f"「{label}」不能大于 {max_val}"

    elif field_type in ("text", "textarea"):
        if not isinstance(value, str):
            return f"「{label}」需要是文本"
        max_len = config.get("max_length", 0)
        if max_len and len(value) > max_len:
            return f"「{label}」不能超过 {max_len} 个字符"
        pattern = config.get("pattern", "")
        if pattern:
            if not re.match(pattern, value):
                return f"「{label}」格式不正确"

    elif field_type == "select":
        options = config.get("options", [])
        valid_values = [opt.get("value", opt.get("label")) for opt in options]
        if value not in valid_values:
            return f"「{label}」的选项无效"

    elif field_type == "multiselect":
        if not isinstance(value, list):
            return f"「{label}」需要是列表"
        options = config.get("options", [])
        valid_values = [opt.get("value", opt.get("label")) for opt in options]
        for v in value:
            if v not in valid_values:
                return f"「{label}」包含无效选项: {v}"
        min_select = config.get("min_select", 0)
        max_select = config.get("max_select", 0)
        if min_select and len(value) < min_select:
            return f"「{label}」至少选择 {min_select} 项"
        if max_select and len(value) > max_select:
            return f"「{label}」最多选择 {max_select} 项"

    elif field_type == "rating":
        if not isinstance(value, (int, float)):
            try:
                value = int(value)
            except (ValueError, TypeError):
                return f"「{label}」需要是数字"
        r_min = config.get("min", 1)
        r_max = config.get("max", 5)
        if not (r_min <= int(value) <= r_max):
            return f"「{label}」需要在 {r_min}-{r_max} 之间"

    elif field_type == "email":
        if not isinstance(value, str):
            return f"「{label}」需要是文本"
        if not re.match(r"^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", value):
            return f"「{label}」邮箱格式不正确"

    elif field_type == "date":
        if not isinstance(value, str):
            return f"「{label}」需要是文本"
        try:
            datetime.fromisoformat(value)
        except ValueError:
            # 允许纯日期格式 YYYY-MM-DD
            if not re.match(r"^\\d{4}-\\d{2}-\\d{2}$", value):
                return f"「{label}」日期格式不正确"

    elif field_type == "radio":
        options = config.get("options", [])
        valid_values = [opt.get("value", opt.get("label")) for opt in options]
        if value not in valid_values:
            return f"「{label}」的选项无效"

    elif field_type == "checkbox":
        if not isinstance(value, list):
            return f"「{label}」需要是列表"
        options = config.get("options", [])
        valid_values = [opt.get("value", opt.get("label")) for opt in options]
        for v in value:
            if v not in valid_values:
                return f"「{label}」包含无效选项: {v}"

    elif field_type == "url":
        if not isinstance(value, str):
            return f"「{label}」需要是文本"
        schemes = config.get("schemes", ["http", "https"])
        scheme_pattern = "|".join(re.escape(s) for s in schemes)
        if not re.match(rf"^({scheme_pattern})://[^\s]+$", value):
            return f"「{label}」需要是有效的 URL（支持: {'/'.join(schemes)}）"

    elif field_type == "phone":
        if not isinstance(value, str):
            return f"「{label}」需要是文本"
        phone_fmt = config.get("format", "cn")
        if phone_fmt == "cn":
            # 中国手机号：+86-1xx-xxxx-xxxx / 1xx-xxxx-xxxx / 0xxx-xxxx-xxxx
            digits = re.sub(r"[\s\-+]", "", value)
            if re.match(r"^(86)?1[3-9]\d{9}$", digits) or re.match(r"^0\d{2,3}\d{7,8}$", digits):
                pass  # valid
            else:
                return f"「{label}」手机号格式不正确（示例: 13800138000 或 +86-13800138000）"
        else:
            # 国际格式：+<country_code><number>，至少 8 位数字
            digits = re.sub(r"[\s\-+()]", "", value)
            if not re.match(r"^\d{8,15}$", digits):
                return f"「{label}」电话格式不正确（国际格式示例: +1-202-555-0123）"

    elif field_type == "id_card":
        if not isinstance(value, str):
            return f"「{label}」需要是文本"
        # 去除空格后校验
        id_val = value.strip().replace(" ", "").replace("-", "")
        country = config.get("country", "cn")
        if country == "cn":
            # 中国身份证 18 位：6 位地区 + 8 位出生日期 + 3 位顺序 + 1 位校验码
            if len(id_val) != 18:
                return f"「{label}」身份证号必须是 18 位"
            if not re.match(r"^[0-9Xx]{17}[\dXx]$", id_val):
                return f"「{label}」身份证号格式不正确"
            # 校验位算法 (GB 11643-1999)
            weights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
            check_chars = "10X98765432"
            try:
                total = sum(int(id_val[i]) * weights[i] for i in range(17))
                expected = check_chars[total % 11]
                if id_val[17].upper() != expected:
                    return f"「{label}」身份证校验位不正确"
            except (ValueError, IndexError):
                return f"「{label}」身份证号格式不正确"

    elif field_type == "address":
        if not isinstance(value, dict):
            return f"「{label}」需要是地址对象"
        levels = config.get("levels", ["province", "city", "district", "street"])
        for lvl in levels:
            val = value.get(lvl, "")
            if lvl == "street":
                # street 自由输入，非必填，跳过校验
                continue
            if not isinstance(val, str):
                return f"「{label}」的{lvl}需要是文本"

    elif field_type == "signature":
        if not isinstance(value, str):
            return f"「{label}」需要是签名数据"
        if not value.startswith("data:image/"):
            return f"「{label}」签名格式无效，需为 data URL"

    elif field_type == "reference":
        if not isinstance(value, str):
            return f"「{label}」需要是文本"
        # reference 值应来自来源表单的数据
        # 简单校验：值不为空即可（详细校验需要查来源表单，太重）
        if not value.strip():
            return f"「{label}」请选择一个选项"

    elif field_type == "money":
        # value 为数字（int/float）
        if not isinstance(value, (int, float)):
            try:
                value = float(value)
            except (ValueError, TypeError):
                return f"「{label}」需要是数字"
        num = float(value)
        # 校验 min/max 范围
        min_val = config.get("min")
        max_val = config.get("max")
        if min_val is not None and num < float(min_val):
            return f"「{label}」不能小于 {min_val}"
        if max_val is not None and num > float(max_val):
            return f"「{label}」不能大于 {max_val}"
        # 校验精度（config.precision 位小数）
        precision = config.get("precision", 2)
        if precision is not None:
            multiplier = 10 ** int(precision)
            if abs(round(num * multiplier) - num * multiplier) > 1e-9:
                return f"「{label}」最多支持 {precision} 位小数"

    elif field_type == "formula":
        # formula 字段不接受用户输入，自动计算
        # 如果有值，校验是否为有效数字
        if value is not None and value != "" and not isinstance(value, (dict, list)):
            try:
                float(value)  # type: ignore[arg-type]
            except (ValueError, TypeError):
                return f"「{label}」计算结果无效"

    return None

def _evaluate_conditions(conditions: list[dict], logic: str, answers: dict[str, Any]) -> bool:
    """评估字段的条件显示规则。
    
    返回 True 表示字段应该显示（条件满足）。
    """
    if not conditions:
        return True
    
    results = []
    for cond in conditions:
        field_id = cond.get("field_id", "")
        operator = cond.get("operator", "eq")
        cond_val = cond.get("value")
        answer = answers.get(field_id)
        
        if operator == "eq":
            # 兼容数字和字符串比较
            if answer is None:
                results.append(False)
            else:
                results.append(str(answer) == str(cond_val))
        elif operator == "neq":
            if answer is None:
                results.append(True)
            else:
                results.append(str(answer) != str(cond_val))
        elif operator == "contains":
            if not answer:
                results.append(False)
            elif isinstance(answer, list):
                results.append(str(cond_val) in answer)
            else:
                results.append(str(cond_val) in str(answer))
        elif operator == "gt":
            try:
                results.append(float(answer) > float(cond_val))
            except (ValueError, TypeError):
                results.append(False)
        elif operator == "lt":
            try:
                results.append(float(answer) < float(cond_val))
            except (ValueError, TypeError):
                results.append(False)
        else:
            results.append(True)
    
    if logic == "and":
        return all(results)
    else:
        return any(results)


def _validate_answers(answers: dict[str, Any], definition: dict) -> list[str]:
    """校验所有字段的答案，返回错误列表。
    
    条件显示逻辑：当字段有条件时，根据当前 answers 评估条件，
    不满足条件的字段跳过校验（隐藏字段不需要提交/校验）。
    """
    errors = []
    fields = definition.get("fields", [])

    # 按字段定义校验
    for field in fields:
        if not field.get("visible", True):
            continue
        # 布局元素不校验
        if field.get("type") in ("section", "divider", "description", "hidden"):
            continue
        field_id = field.get("id", "")
        value = answers.get(field_id)
        
        # 条件显示评估：不满足条件的字段跳过校验
        conditions = field.get("conditions", [])
        if conditions:
            logic = field.get("condition_logic", "and")
            if not _evaluate_conditions(conditions, logic, answers):
                continue
        
        error = _validate_field_answer(field, value)
        if error:
            errors.append(error)

    # 检查回答中是否有不在定义中的字段（可选：忽略未知字段）
    defined_ids = {f.get("id") for f in fields}
    for answer_id in answers:
        if answer_id not in defined_ids:
            # 未知字段，忽略（不报错）
            pass

    return errors


# ── 端点 ──

# ── PWA（P8-1）：动态 manifest / Service Worker（注册在 /{token} 之前，优先匹配）──

import base64 as _base64
import hashlib as _hashlib
import io as _io

# SW 静态资源缓存版本号：资源结构变更时递增，旧缓存由 activate 事件清理
_SW_CACHE_VERSION = "v1"

# 内存 icon 缓存：token:title → {size: png_bytes}（进程内复用，避免重复渲染）
_icon_cache: dict[str, dict[int, bytes]] = {}


def _pwa_theme_color(form: Form) -> str:
    """PWA 主题色：settings.theme_color 合法时优先，否则按主题明暗取默认值。"""
    settings_data = form.settings or {}
    custom = settings_data.get("theme_color")
    if isinstance(custom, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", custom):
        return custom
    theme = settings_data.get("theme", "dark")
    return "#f7f7f8" if theme == "light" else "#151517"


def _generate_pwa_icons(token: str, title: str) -> list[dict[str, Any]]:
    """Pillow 现场生成 192/512 PNG 图标（首字符 + token 派生底色），以 data URL 内嵌。

    无外部字体文件依赖：依次尝试常见 CJK 字体路径（Linux 容器/macOS/Windows），
    全部缺失时退回 Pillow 内置位图字体——NAS Docker 部署同样可用。
    """
    cache_key = f"{token}:{title}"
    png_by_size = _icon_cache.get(cache_key)
    if png_by_size is None:
        from PIL import Image, ImageDraw, ImageFont

        # 底色从 token 派生：同 token 稳定，不同 token 可区分
        digest = _hashlib.sha256(token.encode()).hexdigest()
        bg = (int(digest[0:2], 16), int(digest[2:4], 16), int(digest[4:6], 16))
        char = (title or "表")[0]

        png_by_size = {}
        for size in (512, 192):
            img = Image.new("RGB", (size, size), bg)
            draw = ImageDraw.Draw(img)
            font = None
            for font_path in (
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",  # Linux/Docker
                "/System/Library/Fonts/PingFang.ttc",                      # macOS
                "C:/Windows/Fonts/msyh.ttc",                               # Windows
            ):
                try:
                    font = ImageFont.truetype(font_path, int(size * 0.5))
                    break
                except OSError:
                    continue
            if font is None:
                font = ImageFont.load_default()
            left, top, right, bottom = draw.textbbox((0, 0), char, font=font)
            draw.text(
                ((size - (right - left)) / 2 - left, (size - (bottom - top)) / 2 - top),
                char,
                fill="white",
                font=font,
            )
            buf = _io.BytesIO()
            img.save(buf, format="PNG")
            png_by_size[size] = buf.getvalue()
        _icon_cache[cache_key] = png_by_size

    return [
        {
            "src": f"data:image/png;base64,{_base64.b64encode(png_by_size[size]).decode()}",
            "sizes": f"{size}x{size}",
            "type": "image/png",
            "purpose": "any",
        }
        for size in (192, 512)
    ]


def _build_manifest(token: str, form: Form) -> dict[str, Any]:
    """构建 web app manifest 对象（P8-1）。"""
    title = form.title or form.name or "表单"
    theme_color = _pwa_theme_color(form)
    return {
        "name": title,
        "short_name": title[:12],
        "description": form.description or "",
        "start_url": f"/form/{token}?source=pwa",
        "scope": f"/form/{token}/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": theme_color,
        "theme_color": theme_color,
        "icons": _generate_pwa_icons(token, title),
    }


# Service Worker 模板（P8-1）：__*__ 占位符统一经 _json.dumps 后替换，防注入。
# 缓存策略：
#   - GET /form/{token}（表单定义）：network-first，离线回退最近一次成功响应；
#   - 其他同源 GET（JS/CSS/图片等静态资源）：cache-first，同时后台刷新；
#   - 一切非 GET（POST /form/{token}/responses 提交、POST upload 等）：
#     在任何 respondWith 之前直接放行给网络——绝不拦截、绝不缓存。
_SW_TEMPLATE = """\
// DataSail Form Service Worker (P8-1, generated per-form)
const CACHE_NAME = __CACHE_NAME__;
const FORM_URL = __FORM_URL__;
const CACHE_PREFIX = __CACHE_PREFIX__;

self.addEventListener('install', function (event) {
  self.skipWaiting();
});

self.addEventListener('activate', function (event) {
  // 清理本表单的历史版本缓存后接管页面
  event.waitUntil(
    caches.keys().then(function (names) {
      return Promise.all(names.filter(function (n) {
        return n.indexOf(CACHE_PREFIX) === 0 && n !== CACHE_NAME;
      }).map(function (n) { return caches.delete(n); }));
    }).then(function () { return self.clients.claim(); })
  );
});

self.addEventListener('fetch', function (event) {
  var request = event.request;
  var url = new URL(request.url);

  // 非 GET（提交/上传等写请求）：不拦截、不缓存，直接走网络
  if (request.method !== 'GET') return;

  // 表单定义：network-first，离线回退缓存
  if (url.pathname === FORM_URL) {
    event.respondWith(
      fetch(request).then(function (resp) {
        if (resp && resp.ok) {
          var clone = resp.clone();
          caches.open(CACHE_NAME).then(function (c) { c.put(request, clone); });
        }
        return resp;
      }).catch(function () {
        return caches.match(request).then(function (cached) {
          return cached || new Response(JSON.stringify({ error: 'offline' }), {
            status: 503,
            headers: { 'Content-Type': 'application/json' }
          });
        });
      })
    );
    return;
  }

  // 同源静态资源：cache-first，命中后仍后台刷新
  if (url.origin === self.location.origin) {
    event.respondWith(
      caches.match(request).then(function (cached) {
        var refresh = fetch(request).then(function (resp) {
          if (resp && resp.ok) {
            var clone = resp.clone();
            caches.open(CACHE_NAME).then(function (c) { c.put(request, clone); });
          }
          return resp;
        }).catch(function () { return cached; });
        return cached || refresh;
      })
    );
  }
  // 其余（跨域请求）不干预
});
"""


def _build_sw(token: str) -> str:
    """生成该表单专属 Service Worker JS（token 内嵌，缓存名含 token+版本号）。"""
    prefix = f"form-{token}-"
    js = _SW_TEMPLATE
    js = js.replace("__CACHE_NAME__", _json.dumps(f"{prefix}{_SW_CACHE_VERSION}"))
    js = js.replace("__FORM_URL__", _json.dumps(f"/form/{token}"))
    js = js.replace("__CACHE_PREFIX__", _json.dumps(prefix))
    return js


def _check_form_available(form: Form, share: FormShare, db: Session) -> None:
    """PWA 端点可用性检查：无效 token 404；未发布/关闭/过期一律 404（不泄露存在性）。"""
    try:
        _check_form_state(form, share, db)
    except HTTPException as exc:
        if exc.status_code == 410:
            raise HTTPException(status_code=404, detail="表单链接无效或已失效") from None
        raise


@router.get("/{token}/manifest.webmanifest")
def get_form_manifest(token: str, db: Session = Depends(get_db)):
    """PWA manifest（P8-1）：名称/图标/主题色随表单动态生成，未发布/过期 404。"""
    share, form = _resolve_share(token, db)
    _check_form_available(form, share, db)
    return Response(
        content=_json.dumps(_build_manifest(token, form), ensure_ascii=False),
        media_type="application/manifest+json; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/{token}/sw.js")
def get_form_sw(token: str, db: Session = Depends(get_db)):
    """Service Worker（P8-1）：token 内嵌动态生成，未发布/过期 404。

    默认作用域即 /form/{token}/，天然隔离其他表单与站内页面。
    """
    share, form = _resolve_share(token, db)
    _check_form_available(form, share, db)
    return Response(
        content=_build_sw(token),
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/{token}")
def get_form(
    token: str,
    request: Request,
    lang: str | None = None,
    db: Session = Depends(get_db),
):
    """获取表单定义（公开填写入口）。
    支持 ?lang=en 查询参数或 Accept-Language 头进行多语言渲染。
    """
    share, form = _resolve_share(token, db)

    # 增加浏览计数
    share.view_count += 1
    db.commit()

    definition = form.definition or {}
    fields = definition.get("fields", [])
    layout = definition.get("layout", {})

    # ── i18n 语言解析 ──
    i18n = definition.get("i18n")
    if i18n and fields:
        # 1. 显式 ?lang= 参数优先
        # 2. Accept-Language 请求头
        # 3. i18n.default_language
        # 4. fields 原始语言（default_language）
        resolved_lang = lang
        if not resolved_lang and request:
            accept_lang = request.headers.get("accept-language", "")
            supported = i18n.get("supported_languages", [])
            # 简单解析：取第一个匹配的支持语言
            for part in accept_lang.split(","):
                part = part.strip().lower()
                if not part:
                    continue
                # 去掉质量值 q=0.9
                code = part.split(";")[0].split("-")[0].strip()
                if code in supported:
                    resolved_lang = code
                    break
                    # 也匹配 "en-US" → "en"
                base = code[:2] if len(code) > 2 else code
                if base in supported:
                    resolved_lang = base
                    break
        default_lang = i18n.get("default_language", "zh")
        if not resolved_lang:
            resolved_lang = default_lang

        # 如果请求语言不是 default_language 且有翻译，替换字段文本
        if resolved_lang != default_lang:
            translations = i18n.get("translations", {}).get(resolved_lang, {})
            field_trans = translations.get("fields", {})
            layout_trans = translations.get("layout", {})

            translated_fields = []
            for f in fields:
                f_trans = field_trans.get(f.get("id", ""), {})
                if f_trans:
                    tf = {**f}
                    if f_trans.get("label"):
                        tf["label"] = f_trans["label"]
                    if f_trans.get("placeholder") is not None:
                        tf["placeholder"] = f_trans["placeholder"]
                    if f_trans.get("description") is not None:
                        tf["description"] = f_trans["description"]
                    translated_fields.append(tf)
                else:
                    translated_fields.append(f)
            fields = translated_fields

            # 替换 layout 文本
            if layout_trans:
                if layout_trans.get("submit_text"):
                    layout = {**layout, "submit_text": layout_trans["submit_text"]}
                if layout_trans.get("success_message"):
                    layout = {
                        **layout,
                        "success_message": layout_trans["success_message"],
                    }

    return {
        "title": form.title,
        "description": form.description,
        "fields": fields,
        "layout": layout,
        "require_captcha": (form.settings or {}).get("require_captcha", False),
    }


@router.post("/{token}/responses", status_code=201)
def submit_response(
    token: str,
    body: ResponseSubmit,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    _resp: FastAPIResponse = None,
):
    """提交表单回复（核心端点）。"""
    share, form = _resolve_share(token, db)
    _check_form_state(form, share, db)

    settings_data = form.settings or {}
    ip = request.client.host if request.client else ""

    # ── P8-2: 幂等键重放保护（离线队列恢复联网后自动重放，同 key 返回首次结果） ──
    idem_key = request.headers.get("x-idempotency-key", "").strip()[:64]
    if idem_key:
        existing = (
            db.query(FormResponse)
            .filter(FormResponse.form_id == form.id, FormResponse.client_nonce == idem_key)
            .first()
        )
        if existing is not None:
            # 重放：不新建、不重复计数/触发 Webhook，返回首次结果（200 区别于首提 201）
            if _resp is not None:
                _resp.status_code = 200
            return {"id": existing.id, "created_at": existing.created_at.isoformat()}

    # ── P6-3: 频率限制（IP 级，per hour） ──
    rate_limit_per_ip = settings_data.get("rate_limit_per_ip", 0)
    if rate_limit_per_ip > 0:
        rl_key = f"form:{form.id}:{ip}"
        allowed, remaining, retry_after = check_rate_limit_full(rl_key, rate_limit_per_ip)
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="提交过于频繁，请稍后再试",
                headers={"Retry-After": str(retry_after)},
            )

    # ── P6-3: 验证码校验（可选） ──
    require_captcha = settings_data.get("require_captcha", False)
    if require_captcha:
        if not body.captcha_id or not body.captcha_answer:
            raise HTTPException(status_code=400, detail="请提供验证码")
        if not verify_captcha(body.captcha_id, body.captcha_answer):
            raise HTTPException(status_code=400, detail="验证码错误或已过期")

    definition = form.definition or {}

    # 自动计算 formula 字段
    fields = definition.get("fields", [])
    computed_answers = dict(body.answers)
    for f in fields:
        if f.get("type") == "formula":
            expression = (f.get("config") or {}).get("expression", "")
            result = _safe_eval_formula(expression, computed_answers)
            if result is not None:
                precision = (f.get("config") or {}).get("precision", 2)
                computed_answers[f["id"]] = round(result, int(precision))

    # 字段级校验
    errors = _validate_answers(computed_answers, definition)
    if errors:
        raise HTTPException(status_code=400, detail={"errors": errors})

    # 处理文件引用
    file_refs = body.files or {}
    if file_refs:
        for field_id, file_ids in file_refs.items():
            for fid in file_ids:
                file_rec = db.query(FormFile).filter(FormFile.id == fid, FormFile.form_id == form.id).first()
                if not file_rec:
                    raise HTTPException(status_code=400, detail=f"文件 ID {fid} 不存在或不属于此表单")

    # 收集客户端信息（匿名模式下跳过）
    is_anonymous = (form.settings or {}).get("anonymous_mode", False)
    if is_anonymous:
        ip = ""
        ua = ""
        respondent_info: dict[str, Any] = {}
    else:
        ip = request.client.host if request.client else ""
        ua = request.headers.get("user-agent", "")
        respondent_info = {}

    # 加密敏感字段（Run65 P6-4）
    computed_answers = encrypt_dict_answers(computed_answers, fields)
    # 保存回复（包含自动计算的 formula 值）
    # P8-2: 记录幂等键（离线队列重放去重依据；无 key 时为 NULL，行为不变）
    response = FormResponse(
        form_id=form.id,
        share_token=token[:16],
        respondent_ip=ip,
        respondent_ua=ua,
        respondent_info=respondent_info,
        answers=computed_answers,
        files=file_refs,
        client_nonce=(idem_key or None),
        department_id=body.department_id,
    )
    db.add(response)
    db.commit()
    db.refresh(response)

    # 发布 SSE 事件：新回复推送到管理端
    publish_form_response(form_id=form.id, form_owner_id=form.owner_id, response=response)

    # P5-4：触发表单 Webhook 回调（异步 BackgroundTasks，与 P9 企微/飞书推送同位置）
    from ..models.webhook_config import WebhookConfig
    from ..services.webhook_service import fire_webhook as _fire_wh

    def _trigger_webhooks() -> None:
        from ..db import SessionLocal
        _db = SessionLocal()
        try:
            configs = (
                _db.query(WebhookConfig)
                .filter(WebhookConfig.form_id == form.id, WebhookConfig.enabled == True)
                .all()
            )
            payload = {
                "event": "form.response.submitted",
                "form_id": form.id,
                "form_title": form.title,
                "response_id": response.id,
                "answers": computed_answers,
                "submitted_at": response.created_at.isoformat(),
            }
            for cfg in configs:
                try:
                    _fire_wh(
                        config_url=cfg.url,
                        config_method=cfg.method,
                        config_headers=cfg.headers,
                        config_secret_enc=cfg.secret_enc,
                        config_retry_count=cfg.retry_count,
                        payload=payload,
                    )
                except Exception:
                    pass  # webhook 失败不影响表单提交
        finally:
            _db.close()

    background_tasks.add_task(_trigger_webhooks)

    # P9-4 审批流：检查表单是否关联了审批链
    from ..models.form_approval import FormApprovalChain
    from ..services.approval_service import create_approval_for_response, get_active_chain
    active_chain = get_active_chain(form.id, db)
    if active_chain:
        response.status = "pending_approval"
        db.commit()
        create_approval_for_response(response, active_chain, db)

    # P9-1/P9-2 异步推送通知（企微/飞书等），不阻塞响应
    import asyncio
    from ..services.form_service import _notify_push_configs
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_notify_push_configs(form.id, response, db, token))
    except RuntimeError:
        pass  # 无事件循环时跳过（测试环境等）

    return {"id": response.id, "created_at": response.created_at.isoformat()}


@router.get("/{token}/captcha")
def get_captcha(
    token: str,
    db: Session = Depends(get_db),
):
    """获取图形验证码（P6-3）。返回 captcha_id + SVG 图片 data URI。"""
    share, form = _resolve_share(token, db)
    _check_form_state(form, share, db)

    settings_data = form.settings or {}
    if not settings_data.get("require_captcha", False):
        raise HTTPException(status_code=400, detail="此表单未启用验证码")

    captcha_id, data_uri = generate_captcha()
    return {"captcha_id": captcha_id, "image": data_uri}


@router.post("/{token}/upload")
async def upload_file(
    token: str,
    file: UploadFile = File(...),
    field_id: str = FastAPIForm(""),
    db: Session = Depends(get_db),
):
    """上传文件到表单（返回 file_id，附带在 responses 提交时引用）。"""
    share, form = _resolve_share(token, db)
    _check_form_state(form, share, db)

    # MIME 校验
    content_type = file.content_type or ""
    if not any(content_type.startswith(prefix) for prefix in ALLOWED_MIME_PREFIXES):
        raise HTTPException(status_code=400, detail=f"不支持的文件类型: {content_type}")

    # 读取文件内容
    content = await file.read()
    if len(content) > _MAX_UPLOAD_SIZE_BYTES:
        raise HTTPException(status_code=413, detail=f"文件大小超过 {_MAX_UPLOAD_SIZE_MB}MB 限制")

    # 存储文件
    _UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}_{file.filename}"
    stored_path = str(_UPLOAD_DIR / stored_name)
    with open(stored_path, "wb") as f:
        f.write(content)

    # 保存记录
    file_record = FormFile(
        form_id=form.id,
        field_id=field_id,
        original_name=file.filename or "unknown",
        stored_path=stored_path,
        mime_type=content_type,
        size_bytes=len(content),
    )
    db.add(file_record)
    db.commit()
    db.refresh(file_record)

    return {
        "file_id": file_record.id,
        "field_id": field_id,
        "original_name": file_record.original_name,
    }


@router.get("/{token}/status")
def get_form_status(token: str, db: Session = Depends(get_db)):
    """获取表单状态（是否可填写）。"""
    share, form = _resolve_share(token, db)

    if form.status != "published":
        return {"fillable": False, "reason": "表单未发布或已关闭"}

    # 检查过期
    settings_data = form.settings or {}
    deadline = settings_data.get("deadline")
    now = datetime.now(timezone.utc)

    if share.expires_at:
        exp = share.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < now:
            return {"fillable": False, "reason": "表单链接已过期"}

    if deadline:
        if isinstance(deadline, str):
            try:
                deadline_dt = datetime.fromisoformat(deadline)
            except ValueError:
                deadline_dt = None
        else:
            deadline_dt = deadline
        if deadline_dt:
            if deadline_dt.tzinfo is None:
                deadline_dt = deadline_dt.replace(tzinfo=timezone.utc)
            if deadline_dt < now:
                return {"fillable": False, "reason": "表单已过截止时间"}

    # 检查最大回复数
    max_responses = settings_data.get("max_responses", 0)
    if max_responses > 0:
        count = db.query(FormResponse).filter(
            FormResponse.form_id == form.id, FormResponse.deleted_at.is_(None)
        ).count()
        if count >= max_responses:
            return {"fillable": False, "reason": "表单已达到最大回复数上限"}

    return {"fillable": True}


# ── 嵌入页 ──


def _escape(s: str) -> str:
    """HTML 转义。"""
    return (s.replace("&", "&amp;").replace("<", "&lt;")
             .replace(">", "&gt;").replace('"', "&quot;"))


def _js_str(s: str) -> str:
    """将 Python 字符串安全嵌入到 JavaScript 单引号字符串字面量中。"""
    return s.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace("\r", "\\r").replace("<", "\\x3c")


def _js_json(obj: Any) -> str:
    """将 Python 对象序列化为 JSON 字符串，可直接嵌入 JS 代码。"""
    return _json.dumps(obj, ensure_ascii=False)


@router.get("/{token}/embed", response_class=HTMLResponse)
def get_form_embed(token: str, request: Request, db: Session = Depends(get_db)):
    """嵌入式精简版表单页面（iframe 友好，无品牌头，自适应高度）。"""
    share, form = _resolve_share(token, db)

    # 增加浏览计数
    share.view_count += 1
    db.commit()

    definition = form.definition or {}
    fields_data = definition.get("fields", [])
    layout_data = definition.get("layout", {})
    title = form.title or "表单"
    description = form.description or ""

    # 用于前端提交时的 API 基地址
    origin = str(request.base_url).rstrip("/")

    # 把字段/布局转为 JSON 嵌入 JS；title/description 注入 layout 供 JS 读取
    layout_with_meta = {**layout_data, "_title": title, "_desc": description}
    js_fields = _js_json(fields_data)
    js_layout = _js_json(layout_with_meta)

    html = _build_embed_html(
        title=title,
        description=description,
        fields_json=js_fields,
        layout_json=js_layout,
        token=token,
        origin=origin,
        submit_text=layout_data.get("submit_text", "提交"),
    )
    return HTMLResponse(content=html)


def _build_embed_html(
    *,
    title: str,
    description: str,
    fields_json: str,
    layout_json: str,
    token: str,
    origin: str,
    submit_text: str,
) -> str:
    """拼接嵌入页完整 HTML。使用字符串拼接避免 .format() 转义地狱。"""
    # CSS 是静态模板（无需转义），直接写死
    css = _EMBED_CSS

    # JS 模板：用占位符替换，避免 Python format 与 JS/CSS 花括号冲突
    js = _EMBED_JS
    js = js.replace("__FIELDS_JSON__", fields_json)
    js = js.replace("__LAYOUT_JSON__", layout_json)
    js = js.replace("__TOKEN__", _js_str(token))
    js = js.replace("__ORIGIN__", _js_str(origin))
    js = js.replace("__SUBMIT_TEXT__", _js_str(submit_text))

    # HTML 模板
    html = (
        '<!DOCTYPE html>\n'
        '<html lang="zh-CN">\n'
        '<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f'<title>{_escape(title)}</title>\n'
        '<style>\n'
        f'{css}\n'
        '</style>\n'
        '</head>\n'
        '<body>\n'
        '<div class="ds-embed" id="ds-embed">\n'
        '  <div class="ds-loading">加载中…</div>\n'
        '</div>\n'
        '<script>\n'
        f'{js}\n'
        '</script>\n'
        '</body>\n'
        '</html>'
    )
    return html


# ── 嵌入页 CSS（静态，无转义问题）──

_EMBED_CSS = """\
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
  background:transparent;color:#1a1a2e;line-height:1.6;padding:0;margin:0}
.ds-embed{max-width:640px;margin:0 auto;padding:16px}
.ds-title{font-size:18px;font-weight:700;margin-bottom:4px;color:#1a1a2e}
.ds-desc{font-size:13px;color:#6b7280;margin-bottom:16px}
.ds-field{margin-bottom:14px}
.ds-label{display:block;font-size:13px;font-weight:600;color:#374151;margin-bottom:5px}
.ds-label .ds-req{color:#ef4444;margin-left:2px}
.ds-input,.ds-select,.ds-textarea{width:100%;padding:8px 12px;font-size:14px;border:1px solid #d1d5db;
  border-radius:8px;background:#fff;color:#1a1a2e;outline:none;transition:border-color .15s}
.ds-input:focus,.ds-select:focus,.ds-textarea:focus{border-color:#3b82f6;box-shadow:0 0 0 3px rgba(59,130,246,.12)}
.ds-textarea{resize:vertical;min-height:80px}
.ds-select{appearance:none;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='%236b7280' stroke-width='2'%3E%3Cpath d='M6 9l6 6 6-6'/%3E%3C/svg%3E");
  background-repeat:no-repeat;background-position:right 12px center;padding-right:32px}
.ds-options{display:flex;flex-wrap:wrap;gap:8px}
.ds-opt-btn{padding:6px 14px;font-size:13px;border:1px solid #d1d5db;border-radius:8px;background:#fff;
  color:#374151;cursor:pointer;transition:all .15s}
.ds-opt-btn:hover{border-color:#9ca3af}
.ds-opt-btn.active{border-color:#3b82f6;background:#eff6ff;color:#2563eb}
.ds-rating{display:flex;gap:6px}
.ds-rating-btn{width:36px;height:36px;display:flex;align-items:center;justify-content:center;
  border:1px solid #d1d5db;border-radius:8px;background:#fff;color:#6b7280;font-size:14px;font-weight:600;
  cursor:pointer;transition:all .15s}
.ds-rating-btn:hover{border-color:#3b82f6;color:#3b82f6}
.ds-rating-btn.active{border-color:#3b82f6;background:#3b82f6;color:#fff;
  box-shadow:0 2px 8px rgba(59,130,246,.3)}
.ds-err{font-size:12px;color:#ef4444;margin-top:4px}
.ds-submit{width:100%;padding:10px;font-size:15px;font-weight:600;color:#fff;
  background:#3b82f6;border:none;border-radius:10px;cursor:pointer;transition:all .15s;
  box-shadow:0 4px 12px rgba(59,130,246,.3)}
.ds-submit:hover{background:#2563eb}
.ds-submit:disabled{opacity:.5;cursor:not-allowed}
.ds-success{text-align:center;padding:32px 16px}
.ds-success-icon{width:56px;height:56px;border-radius:50%;background:#ecfdf5;
  display:inline-flex;align-items:center;justify-content:center;margin-bottom:12px}
.ds-success h2{font-size:18px;color:#1a1a2e;margin-bottom:6px}
.ds-success p{font-size:14px;color:#6b7280}
.ds-error-box{padding:12px;border:1px solid #fca5a5;border-radius:10px;background:#fef2f2;
  color:#dc2626;font-size:13px;margin-bottom:12px;text-align:center}
.ds-loading{text-align:center;padding:32px;color:#6b7280;font-size:14px}
.ds-radio-group{display:flex;flex-direction:column;gap:8px}
.ds-radio-opt{display:flex;align-items:center;gap:10px;padding:8px 12px;border:1px solid #d1d5db;
  border-radius:8px;background:#fff;cursor:pointer;transition:all .15s}
.ds-radio-opt:hover{border-color:#9ca3af}
.ds-radio-opt.active{border-color:#3b82f6;background:#eff6ff}
.ds-radio-dot{width:18px;height:18px;border-radius:50%;border:2px solid #d1d5db;display:flex;
  align-items:center;justify-content:center;transition:all .15s;flex-shrink:0}
.ds-radio-opt.active .ds-radio-dot{border-color:#3b82f6}
.ds-radio-dot-inner{width:8px;height:8px;border-radius:50%;background:#3b82f6;display:none}
.ds-radio-opt.active .ds-radio-dot-inner{display:block}
.ds-check-group{display:flex;flex-direction:column;gap:8px}
.ds-check-opt{display:flex;align-items:center;gap:10px;padding:8px 12px;border:1px solid #d1d5db;
  border-radius:8px;background:#fff;cursor:pointer;transition:all .15s}
.ds-check-opt:hover{border-color:#9ca3af}
.ds-check-opt.active{border-color:#3b82f6;background:#eff6ff}
.ds-check-box{width:18px;height:18px;border-radius:4px;border:2px solid #d1d5db;display:flex;
  align-items:center;justify-content:center;transition:all .15s;flex-shrink:0}
.ds-check-opt.active .ds-check-box{border-color:#3b82f6;background:#3b82f6}
.ds-check-tick{display:none;color:#fff}
.ds-check-opt.active .ds-check-tick{display:block}
.ds-section-title{font-size:16px;font-weight:700;color:#1a1a2e;margin:20px 0 8px}
.ds-divider{border:none;border-top:1px solid #e5e7eb;margin:16px 0}
.ds-description-text{font-size:13px;color:#6b7280;line-height:1.5}"""


# ── 嵌入页 JS（用 __ 占位符，由 _build_embed_html 替换）──

_EMBED_JS = r"""\
(function(){
  var FIELDS = __FIELDS_JSON__;
  var LAYOUT = __LAYOUT_JSON__;
  var TOKEN = '__TOKEN__';
  var API = '__ORIGIN__';
  var SUBMIT_TEXT = '__SUBMIT_TEXT__';
  var answers = {};
  var errors = {};

  // 初始化答案
  FIELDS.forEach(function(f){
    if(f.type==='multiselect'||f.type==='checkbox') answers[f.id]=[];
    else if(f.type==='rating') answers[f.id]=0;
    else if(f.type==='address') answers[f.id]={province:'',city:'',district:'',street:''};
    else answers[f.id]='';
  });

  function esc(s){return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;')}

  function setVal(id,val){answers[id]=val;errors[id]=null;render();}
  function toggleArr(id,val){
    var arr=Array.isArray(answers[id])?answers[id]:[];
    var idx=arr.indexOf(val);
    if(idx>=0) arr.splice(idx,1); else arr.push(val);
    answers[id]=arr;errors[id]=null;render();
  }
  // 暴露到 window 供 onclick 调用
  window._dsSet=setVal;
  window._dsToggleArr=toggleArr;

  function render(){
    var c=document.getElementById('ds-embed');
    var h='';
    h+='<div class="ds-title">'+esc(LAYOUT._title||'表单')+'</div>';
    if(LAYOUT._desc) h+='<div class="ds-desc">'+esc(LAYOUT._desc)+'</div>';

    FIELDS.forEach(function(f){
      if(f.visible===false) return;
      if(f.type==='section'){h+='<div class="ds-section-title">'+esc(f.label)+'</div>';return;}
      if(f.type==='divider'){h+='<hr class="ds-divider">';return;}
      if(f.type==='description'){h+='<div class="ds-description-text">'+esc(f.config&&f.config.text||f.label)+'</div>';return;}
      if(f.type==='hidden') return;
      h+='<div class="ds-field">';
      h+='<label class="ds-label">'+esc(f.label)+(f.required?'<span class="ds-req">*</span>':'')+'</label>';
      h+=renderField(f);
      if(errors[f.id]) h+='<div class="ds-err">'+esc(errors[f.id])+'</div>';
      h+='</div>';
    });

    h+='<button class="ds-submit" id="ds-submit-btn">'+esc(LAYOUT.submit_text||SUBMIT_TEXT)+'</button>';
    c.innerHTML=h;
    document.getElementById('ds-submit-btn').onclick=submitForm;
    notifyHeight();
  }

  function renderField(f){
    var v=answers[f.id], cfg=f.config||{};
    var fid=f.id;
    switch(f.type){
      case 'textarea':
        return '<textarea class="ds-textarea" rows="'+(cfg.rows||4)+'" placeholder="'+esc(f.placeholder||'请输入'+f.label)+'" oninput="window._dsSet(\''+fid+'\',this.value)">'+esc(v)+'</textarea>';
      case 'number':
        return '<input class="ds-input" type="number" value="'+esc(v)+'" placeholder="'+esc(f.placeholder||'请输入'+f.label)+'" '+(cfg.min!==undefined?'min="'+cfg.min+'"':'')+' '+(cfg.max!==undefined?'max="'+cfg.max+'"':'')+' oninput="window._dsSet(\''+fid+'\',this.value)">';
      case 'date':
        return '<input class="ds-input" type="date" value="'+esc(v)+'" '+(cfg.min_date?'min="'+cfg.min_date+'"':'')+' '+(cfg.max_date?'max="'+cfg.max_date+'"':'')+' oninput="window._dsSet(\''+fid+'\',this.value)">';
      case 'email':
        return '<input class="ds-input" type="email" value="'+esc(v)+'" placeholder="'+esc(f.placeholder||'请输入邮箱')+'" oninput="window._dsSet(\''+fid+'\',this.value)">';
      case 'select':
        var opts=(cfg.options||[]).map(function(o){return '<option value="'+esc(o.value||o.label)+'"'+(v===(o.value||o.label)?' selected':'')+'>'+esc(o.label)+'</option>'}).join('');
        return '<select class="ds-select" onchange="window._dsSet(\''+fid+'\',this.value)"><option value="">请选择</option>'+opts+'</select>';
      case 'multiselect':
        return renderMultiSelect(f,v,cfg);
      case 'radio':
        return renderRadio(f,v,cfg);
      case 'checkbox':
        return renderCheckbox(f,v,cfg);
      case 'rating':
        return renderRating(f,v,cfg);
      case 'address':
        return '<input class="ds-input" type="text" value="'+esc(typeof v==='object'?((v.province||'')+(v.city||'')+(v.district||'')+(v.street||'')):v)+'" placeholder="'+esc(f.placeholder||'请输入地址')+'" oninput="window._dsSet(\''+fid+'\',this.value)">';
      default:
        return '<input class="ds-input" type="text" value="'+esc(v)+'" placeholder="'+esc(f.placeholder||'请输入'+f.label)+'" oninput="window._dsSet(\''+fid+'\',this.value)">';
    }
  }

  function renderMultiSelect(f,v,cfg){
    var arr=Array.isArray(v)?v:[];
    return '<div class="ds-options">'+(cfg.options||[]).map(function(o){
      var val=o.value||o.label;
      var active=arr.indexOf(val)>=0;
      return '<button type="button" class="ds-opt-btn'+(active?' active':'')+'" onclick="window._dsToggleArr(\''+f.id+'\',\''+esc(val)+'\')">'+esc(o.label)+'</button>';
    }).join('')+'</div>';
  }

  function renderRadio(f,v,cfg){
    return '<div class="ds-radio-group">'+(cfg.options||[]).map(function(o){
      var val=o.value||o.label;
      var active=v===val;
      return '<div class="ds-radio-opt'+(active?' active':'')+'" onclick="window._dsSet(\''+f.id+'\',\''+esc(val)+'\')"'
        +'<div class="ds-radio-dot"><div class="ds-radio-dot-inner"></div></div>'
        +'<span>'+esc(o.label)+'</span></div>';
    }).join('')+'</div>';
  }

  function renderCheckbox(f,v,cfg){
    var arr=Array.isArray(v)?v:[];
    return '<div class="ds-check-group">'+(cfg.options||[]).map(function(o){
      var val=o.value||o.label;
      var active=arr.indexOf(val)>=0;
      return '<div class="ds-check-opt'+(active?' active':'')+'" onclick="window._dsToggleArr(\''+f.id+'\',\''+esc(val)+'\')"'
        +'<div class="ds-check-box"><svg class="ds-check-tick" width="10" height="10" viewBox="0 0 10 10" fill="none"><path d="M2 5.5L4 7.5L8 3" stroke="#fff" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg></div>'
        +'<span>'+esc(o.label)+'</span></div>';
    }).join('')+'</div>';
  }

  function renderRating(f,v,cfg){
    var max=cfg.max||5;
    var btns='';
    for(var i=1;i<=max;i++){
      btns+='<button type="button" class="ds-rating-btn'+(i<=v?' active':'')+'" onclick="window._dsSet(\''+f.id+'\','+i+')">'+i+'</button>';
    }
    return '<div class="ds-rating">'+btns+'</div>';
  }

  // 校验
  function validate(){
    var errs={};
    FIELDS.forEach(function(f){
      if(f.visible===false||f.type==='section'||f.type==='divider'||f.type==='description'||f.type==='hidden') return;
      var v=answers[f.id];
      if(f.required){
        if(v===undefined||v===null||v===''||(Array.isArray(v)&&v.length===0)||v===0){
          errs[f.id]='此项为必填';return;
        }
      }
      if(v===undefined||v===null||v==='') return;
      var cfg=f.config||{};
      if(f.type==='email'&&!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(v))) errs[f.id]='请输入有效邮箱';
      if(f.type==='number'){var n=Number(v);if(isNaN(n))errs[f.id]='请输入有效数字';else{if(cfg.min!==undefined&&n<Number(cfg.min))errs[f.id]='最小值为 '+cfg.min;else if(cfg.max!==undefined&&n>Number(cfg.max))errs[f.id]='最大值为 '+cfg.max;}}
    });
    return errs;
  }

  // 提交
  window.submitForm=function(){
    var e=validate();errors=e;
    if(Object.keys(e).length>0){render();return;}
    var btn=document.getElementById('ds-submit-btn');
    btn.disabled=true;btn.textContent='提交中…';
    fetch(API+'/form/'+TOKEN+'/responses',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({answers:answers})
    }).then(function(r){
      if(!r.ok) return r.json().then(function(j){throw new Error(typeof j.detail==='string'?j.detail:(j.detail&&j.detail.errors&&j.detail.errors.join('；'))||r.statusText)});
      return r.json();
    }).then(function(resp){
      var msg=LAYOUT.success_message||'感谢您的填写！';
      document.getElementById('ds-embed').innerHTML=
        '<div class="ds-success"><div class="ds-success-icon"><svg width="28" height="28" viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="10" stroke="#16a34a" stroke-width="2"/><path d="M8 12.5l2.5 2.5L16 9.5" stroke="#16a34a" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></div>'
        +'<h2>提交成功</h2><p>'+esc(msg)+'</p></div>';
      // P7-3: 通知父页面（SDK 的 onComplete 回调）
      try{parent.postMessage({type:'ds-form-submitted',response_id:resp&&resp.id||null},'*')}catch(e){}
      notifyHeight();
    }).catch(function(err){
      btn.disabled=false;btn.textContent=SUBMIT_TEXT;
      var box=document.createElement('div');box.className='ds-error-box';box.textContent=err.message||'提交失败';
      btn.parentNode.insertBefore(box,btn);
      // P7-3: 通知父页面（SDK 的 onError 回调）
      try{parent.postMessage({type:'ds-form-error',message:err.message||'提交失败'},'*')}catch(e){}
      notifyHeight();
    });
  };

  function notifyHeight(){
    try{var h=document.body.scrollHeight;parent.postMessage({type:'ds-embed-height',height:h},'*')}catch(e){}
  }

  render();
})();"""

# ── JS SDK（P7-3：form/{token}/sdk.js 动态生成，自包含纯 JS 无框架依赖）──
#
# 使用方式：
#   <div id="datasail-form"></div>
#   <script src="https://your-host/form/{token}/sdk.js"></script>
#   <script>DatasailForm.mount('#datasail-form', { height: 600 });</script>
#
# __TOKEN__ 由端点替换为当前表单 token；其余为静态代码。
# mount()：在 selector 容器内创建 sandbox iframe 加载 /form/{token}/embed，
# 监听 embed 页的 ds-embed-height 消息做高度自适应，提交成功后触发 onComplete。
# unmount()：移除 iframe 与 message 监听。
_SDK_JS = r"""\
(function(){
  'use strict';
  var TOKEN = '__TOKEN__';
  var ORIGIN = '__ORIGIN__';
  var instances = {};
  var seq = 0;

  function resolveTarget(selector) {
    if (typeof selector === 'string') return document.querySelector(selector);
    return selector || null;
  }

  function handleMessage(event) {
    var data = event.data;
    if (!data || typeof data !== 'object') return;
    // 找到发送消息的 iframe 对应的实例（embed 页只发 ds-embed-height / ds-form-submitted）
    for (var key in instances) {
      if (!Object.prototype.hasOwnProperty.call(instances, key)) continue;
      var inst = instances[key];
      if (event.source !== inst.iframe.contentWindow) continue;
      if (data.type === 'ds-embed-height' && typeof data.height === 'number') {
        if (inst.options.height) {
          // 固定高度模式：不跟随内容高度
        } else {
          inst.iframe.style.height = (data.height + 8) + 'px';
        }
      } else if (data.type === 'ds-form-submitted') {
        if (typeof inst.options.onComplete === 'function') {
          try { inst.options.onComplete(data.response_id || null); } catch (e) {}
        }
      } else if (data.type === 'ds-form-error') {
        if (typeof inst.options.onError === 'function') {
          try { inst.options.onError(data.message || '提交失败'); } catch (e) {}
        }
      }
      break;
    }
  }

  window.DatasailForm = {
    /** 在 selector 容器内嵌入表单 iframe。options: { height, onComplete, onError } */
    mount: function(selector, options) {
      var target = resolveTarget(selector);
      if (!target) return null;
      // 重复 mount 同一容器：先卸载旧实例
      for (var key in instances) {
        if (Object.prototype.hasOwnProperty.call(instances, key) && instances[key].container === target) {
          this.unmount(selector);
          break;
        }
      }
      options = options || {};
      var id = 'ds-form-' + (++seq);
      var iframe = document.createElement('iframe');
      iframe.id = id;
      iframe.src = ORIGIN + '/form/' + encodeURIComponent(TOKEN) + '/embed';
      iframe.setAttribute('title', 'DataSail Form');
      iframe.setAttribute('frameborder', '0');
      // sandbox：allow-scripts 运行表单脚本 + allow-same-origin 读取自身高度/提交 fetch；
      // 不加 allow-top-navigation / allow-popups，嵌入方页面不被 iframe 操作。
      iframe.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-forms');
      iframe.style.width = '100%';
      iframe.style.border = '0';
      iframe.style.borderRadius = '8px';
      iframe.style.background = 'transparent';
      iframe.style.colorScheme = 'light';
      if (options.height) {
        iframe.style.height = (typeof options.height === 'number' ? options.height : parseInt(options.height, 10) || 600) + 'px';
      } else {
        iframe.style.height = '320px'; // 初始高度，收到 ds-embed-height 后自适应
      }
      target.innerHTML = '';
      target.appendChild(iframe);

      var inst = { id: id, container: target, iframe: iframe, options: options };
      instances[id] = inst;
      if (Object.keys(instances).length === 1) {
        window.addEventListener('message', handleMessage, false);
      }
      return id;
    },

    /** 移除 selector（或容器元素）对应的 iframe 与事件监听。 */
    unmount: function(selector) {
      var target = resolveTarget(selector);
      for (var key in instances) {
        if (!Object.prototype.hasOwnProperty.call(instances, key)) continue;
        var inst = instances[key];
        if (!target || inst.container === target) {
          if (inst.iframe.parentNode) inst.iframe.parentNode.removeChild(inst.iframe);
          delete instances[key];
        }
      }
      if (Object.keys(instances).length === 0) {
        window.removeEventListener('message', handleMessage, false);
      }
    }
  };
})();"""


@router.get("/{token}/sdk.js")
def get_form_sdk(token: str, request: Request, db: Session = Depends(get_db)):
    """动态生成自包含 JS SDK（P7-3）。

    返回 Content-Type: application/javascript; charset=utf-8，
    Cache-Control: public, max-age=3600（token 即密钥，缓存安全）。
    未发布表单返回 410，无效 token 返回 404（与 embed 端点一致）。
    """
    share, form = _resolve_share(token, db)

    # SDK 是公开分发物：未发布/已关闭的表单不应继续对外提供可嵌入代码
    if form.status != "published":
        raise HTTPException(status_code=410, detail="表单未发布或已关闭")

    origin = str(request.base_url).rstrip("/")
    js = _SDK_JS.replace("__TOKEN__", _js_str(token))
    js = js.replace("__ORIGIN__", _js_str(origin))

    return Response(
        content=js,
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "public, max-age=3600"},
    )
