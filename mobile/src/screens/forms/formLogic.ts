/**
 * DataSail 移动端 — 表单填答纯逻辑（D1）
 *
 * 与 UI 解耦的可测核心：题型映射 / 答案初始化 / 条件显隐 / 提交载荷过滤；
 * 本地校验规则拆到同目录 formValidate.ts（镜像后端 _validate_field_answer，
 * backend/app/routers/form_public.py:205-426）。
 * 架构 §5.2 第 8 条：必填星标、提交前本地拦截、失败保留已填内容。
 */

import type {
  FieldCondition,
  PublicFormField,
  PublicFormDefinition,
} from '../../api/types';

/* ---------------- 题型支持面 ---------------- */

/** 移动端原生渲染的题型（与 web 端 FieldRenderer 对齐，FormPreview.tsx:857-894） */
export const KNOWN_FIELD_TYPES = [
  'text',
  'textarea',
  'number',
  'select',
  'multiselect',
  'radio',
  'checkbox',
  'date',
  'rating',
  'email',
  'url',
  'phone',
  'id_card',
  'money',
] as const;

export type KnownFieldType = (typeof KNOWN_FIELD_TYPES)[number];

/** 布局元素：不渲染输入、不参与校验（form_public.py:494 同名单） */
const LAYOUT_TYPES = new Set(['section', 'divider', 'description', 'hidden']);

/** 是否已知可渲染题型 */
export function isKnownType(type: string): boolean {
  return (KNOWN_FIELD_TYPES as readonly string[]).includes(type);
}

/** 布局元素判定（section 渲染为分组标题，divider/description/hidden 跳过输入） */
export function isLayoutType(type: string): boolean {
  return LAYOUT_TYPES.has(type);
}

/**
 * 字段渲染分类：
 *   known   → 原生题型组件
 *   section → 分组标题条
 *   skip    → divider/description/hidden 等纯布局元素
 *   fallback→ 未知题型降级文本输入 + 「请在 Web 端填写」标注（路线图 D1 需求 2）
 *   formula → 后端自动计算（form_public.py:884-893），只读展示占位
 */
export type RenderKind = 'known' | 'section' | 'skip' | 'fallback' | 'formula';

export function renderKindOf(field: PublicFormField): RenderKind {
  if (field.type === 'formula') {
    return 'formula';
  }
  if (field.type === 'section') {
    return 'section';
  }
  if (isLayoutType(field.type)) {
    return 'skip';
  }
  return isKnownType(field.type) ? 'known' : 'fallback';
}

/* ---------------- 答案模型 ---------------- */

/** answers[fieldId] 的值形状：string | number | string[] | AddressValue */
export interface AddressValue {
  province?: string;
  city?: string;
  district?: string;
  street?: string;
}
export type AnswerValue = string | number | string[] | AddressValue;
export type AnswerMap = Record<string, AnswerValue>;
export type ErrorMap = Record<string, string>;

/** 按 schema 初始化答案（镜像 FormFillPage.tsx:266-271 的初值规则） */
export function initAnswers(fields: PublicFormField[]): AnswerMap {
  const init: AnswerMap = {};
  for (const f of fields) {
    if (
      f.type === 'multiselect' ||
      f.type === 'checkbox'
    ) {
      init[f.id] = [];
    } else if (f.type === 'rating') {
      init[f.id] = 0;
    } else if (f.type === 'address') {
      init[f.id] = {province: '', city: '', district: '', street: ''};
    } else if (!isLayoutType(f.type)) {
      init[f.id] = '';
    }
  }
  return init;
}

/* ---------------- 条件显隐 ---------------- */

function evalCondition(
  cond: FieldCondition,
  answers: AnswerMap,
): boolean {
  const answer = answers[cond.field_id];
  switch (cond.operator) {
    case 'eq':
      return answer !== undefined && answer !== null
        ? String(answer) === String(cond.value)
        : false;
    case 'neq':
      return answer === undefined || answer === null
        ? true
        : String(answer) !== String(cond.value);
    case 'contains': {
      if (!answer) {
        return false;
      }
      return Array.isArray(answer)
        ? answer.includes(String(cond.value))
        : String(answer).includes(String(cond.value));
    }
    case 'gt': {
      const a = Number(answer);
      const b = Number(cond.value);
      return !Number.isNaN(a) && !Number.isNaN(b) && a > b;
    }
    case 'lt': {
      const a = Number(answer);
      const b = Number(cond.value);
      return !Number.isNaN(a) && !Number.isNaN(b) && a < b;
    }
    default:
      return true;
  }
}

/**
 * 字段当前是否应显示（条件满足）。无 conditions 恒 true；
 * logic and/or（form_public.py:474-477）。
 */
export function isFieldVisible(
  field: PublicFormField,
  answers: AnswerMap,
): boolean {
  if (field.visible === false) {
    return false;
  }
  const conditions = field.conditions ?? [];
  if (conditions.length === 0) {
    return true;
  }
  return field.condition_logic === 'or'
    ? conditions.some(c => evalCondition(c, answers))
    : conditions.every(c => evalCondition(c, answers));
}

/** 参与渲染的可见字段序列（保持 schema 原序） */
export function visibleRenderableFields(
  def: PublicFormDefinition,
  answers: AnswerMap,
): PublicFormField[] {
  return (def.fields ?? []).filter(f => isFieldVisible(f, answers));
}

/* ---------------- 提交载荷 ---------------- */

/**
 * 过滤出应提交的答案：只保留当前可见字段（条件隐藏的字段不上送，
 * form_public.py:_validate_answers 对隐藏字段跳过校验，送了反而可能误伤）；
 * 空串/未作答的键剔除，减轻后端加密与存储负担。
 */
export function buildSubmissionAnswers(
  fields: PublicFormField[],
  answers: AnswerMap,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const f of fields) {
    if (!isFieldVisible(f, answers) || isLayoutType(f.type)) {
      continue;
    }
    const v = answers[f.id];
    if (v === undefined || v === null) {
      continue;
    }
    if (typeof v === 'string' && v.trim() === '') {
      continue;
    }
    if (Array.isArray(v) && v.length === 0) {
      continue;
    }
    out[f.id] = v;
  }
  return out;
}

/**
 * 幂等键：同一次「意图提交」复用同一 key（重试不换新），
 * 成功或用户修改答案后才生成新的。格式 nonce-{随机}（≤64 字符，
 * form_public.py:849 服务端会截断）。
 */
export function makeNonce(): string {
  const rand = Math.random().toString(36).slice(2, 10);
  return `nonce-${Date.now().toString(36)}-${rand}`;
}
