/**
 * DataSail 移动端 — 表单本地校验（D1，从 formLogic 拆出）
 *
 * 规则镜像后端 _validate_field_answer
 * （backend/app/routers/form_public.py:205-426）与桌面端 FormPreview.validate
 * （frontend/src/components/FormPreview.tsx:901-1021），文案对齐移动端口吻。
 */

import type {PublicFormField} from '../../api/types';
import {
  isFieldVisible,
  isLayoutType,
  type AnswerMap,
  type AddressValue,
  type AnswerValue,
  type ErrorMap,
} from './formLogic';

function optionsOf(field: PublicFormField): string[] {
  const opts = field.config?.options ?? [];
  // 后端取值口径：opt.get("value", opt.get("label"))（form_public.py:260）
  return opts.map(o => o.value ?? o.label ?? '');
}

function labelOf(field: PublicFormField): string {
  return field.label || field.id;
}

/**
 * 单字段校验，返回错误文案或 null。镜像 form_public.py:205-426：
 * 必填空判（含数组/地址层级）、数字 min/max、文本 max_length/pattern、
 * select/radio 选项合法性、multiselect/checkbox 数量、rating 区间、
 * email/url/phone/id_card 格式。
 */
export function validateField(
  field: PublicFormField,
  value: AnswerValue | undefined,
): string | null {
  const cfg = field.config ?? {};
  const label = labelOf(field);

  // —— 必填（form_public.py:213-226）——
  if (field.required) {
    const emptyStr =
      value === undefined ||
      value === null ||
      (typeof value === 'string' && value.trim() === '');
    const emptyArr = Array.isArray(value) && value.length === 0;
    const emptyAddr =
      typeof value === 'object' &&
      value !== null &&
      !Array.isArray(value) &&
      (['province', 'city', 'district'] as const).every(
        lvl => !(value as AddressValue)[lvl]?.trim?.(),
      );
    if (emptyStr || emptyArr || emptyAddr) {
      return `「${label}」为必填项`;
    }
  }

  // —— 非必填且为空跳过后续（form_public.py:228-230）——
  const blank =
    value === undefined ||
    value === null ||
    (typeof value === 'string' && value.trim() === '');
  if (blank) {
    return null;
  }

  switch (field.type) {
    case 'number':
    case 'money': {
      const n = Number(value);
      if (Number.isNaN(n)) {
        return `「${label}」需要是数字`;
      }
      if (cfg.min !== undefined && n < Number(cfg.min)) {
        return `「${label}」不能小于 ${cfg.min}`;
      }
      if (cfg.max !== undefined && n > Number(cfg.max)) {
        return `「${label}」不能大于 ${cfg.max}`;
      }
      return null;
    }
    case 'text':
    case 'textarea': {
      if (typeof value !== 'string') {
        return `「${label}」需要是文本`;
      }
      if (cfg.max_length && value.length > Number(cfg.max_length)) {
        return `「${label}」不能超过 ${cfg.max_length} 个字符`;
      }
      if (cfg.pattern) {
        try {
          if (!new RegExp(cfg.pattern).test(value)) {
            return `「${label}」格式不正确`;
          }
        } catch {
          // 非法正则按后端口径忽略（后端 re.match 异常会 500，这里宽容处理）
        }
      }
      return null;
    }
    case 'select':
    case 'radio': {
      const valid = optionsOf(field);
      if (!valid.includes(String(value))) {
        return `「${label}」的选项无效`;
      }
      return null;
    }
    case 'multiselect': {
      if (!Array.isArray(value)) {
        return `「${label}」需要是列表`;
      }
      const valid = optionsOf(field);
      for (const v of value) {
        if (!valid.includes(v)) {
          return `「${label}」包含无效选项: ${v}`;
        }
      }
      if (cfg.min_select && value.length < Number(cfg.min_select)) {
        return `「${label}」至少选择 ${cfg.min_select} 项`;
      }
      if (cfg.max_select && value.length > Number(cfg.max_select)) {
        return `「${label}」最多选择 ${cfg.max_select} 项`;
      }
      return null;
    }
    case 'checkbox': {
      if (!Array.isArray(value)) {
        return `「${label}」需要是列表`;
      }
      const valid = optionsOf(field);
      for (const v of value) {
        if (!valid.includes(v)) {
          return `「${label}」包含无效选项: ${v}`;
        }
      }
      if (cfg.min_check && value.length < Number(cfg.min_check)) {
        return `「${label}」至少勾选 ${cfg.min_check} 项`;
      }
      if (cfg.max_check && value.length > Number(cfg.max_check)) {
        return `「${label}」最多勾选 ${cfg.max_check} 项`;
      }
      return null;
    }
    case 'rating': {
      const n = Number(value);
      const rMin = cfg.min !== undefined ? Number(cfg.min) : 1;
      const rMax = cfg.max !== undefined ? Number(cfg.max) : 5;
      if (Number.isNaN(n) || n < rMin || n > rMax) {
        return `「${label}」需要在 ${rMin}-${rMax} 之间`;
      }
      return null;
    }
    case 'email': {
      if (typeof value !== 'string') {
        return `「${label}」需要是文本`;
      }
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value)) {
        return `「${label}」邮箱格式不正确`;
      }
      return null;
    }
    case 'date': {
      if (typeof value !== 'string') {
        return `「${label}」需要是文本`;
      }
      if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
        return `「${label}」日期格式不正确`;
      }
      if (cfg.min_date && value < cfg.min_date) {
        return `「${label}」不能早于 ${cfg.min_date}`;
      }
      if (cfg.max_date && value > cfg.max_date) {
        return `「${label}」不能晚于 ${cfg.max_date}`;
      }
      return null;
    }
    case 'url': {
      if (typeof value !== 'string') {
        return `「${label}」需要是文本`;
      }
      const schemes = cfg.schemes ?? ['http', 'https'];
      const pattern = schemes
        .map(s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
        .join('|');
      if (!new RegExp(`^(${pattern})://[^\\s]+$`).test(value)) {
        return `「${label}」需要是有效的 URL`;
      }
      return null;
    }
    case 'phone': {
      if (typeof value !== 'string') {
        return `「${label}」需要是文本`;
      }
      const digits = value.replace(/[\s\-+()]/g, '');
      if ((cfg.format ?? 'cn') === 'cn') {
        if (/^(86)?1[3-9]\d{9}$/.test(digits) || /^0\d{2,3}\d{7,8}$/.test(digits)) {
          return null;
        }
        return `「${label}」手机号格式不正确`;
      }
      if (!/^\d{8,15}$/.test(digits)) {
        return `「${label}」电话格式不正确`;
      }
      return null;
    }
    case 'id_card': {
      if (typeof value !== 'string') {
        return `「${label}」需要是文本`;
      }
      const idv = value.trim().replace(/[ -]/g, '');
      if ((cfg.country ?? 'cn') === 'cn') {
        if (idv.length !== 18 || !/^[0-9Xx]{17}[\dXx]$/.test(idv)) {
          return `「${label}」身份证号格式不正确`;
        }
        // GB 11643-1999 校验位（form_public.py:358-367）
        const weights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2];
        const checkChars = '10X98765432';
        let total = 0;
        for (let i = 0; i < 17; i++) {
          total += Number(idv[i]) * weights[i];
        }
        if (idv[17].toUpperCase() !== checkChars[total % 11]) {
          return `「${label}」身份证校验位不正确`;
        }
      }
      return null;
    }
    case 'address': {
      if (typeof value !== 'object' || value === null || Array.isArray(value)) {
        return `「${label}」需要是地址对象`;
      }
      const av = value as AddressValue;
      const levels = cfg.levels ?? ['province', 'city', 'district', 'street'];
      const levelLabel: Record<string, string> = {
        province: '省/市',
        city: '市/区',
        district: '区/县',
      };
      for (const lvl of levels) {
        if (lvl in levelLabel && !av[lvl as keyof AddressValue]?.trim?.()) {
          return `「${label}」的${levelLabel[lvl]}为必填项`;
        }
      }
      return null;
    }
    default:
      // 未知题型不做本地类型校验（降级文本输入），交由后端把关
      return null;
  }
}

/**
 * 全量本地校验（提交前拦截）：仅校验当前可见的非布局字段，
 * 返回 {fieldId: 错误文案}；空对象=通过。
 */
export function validateAll(
  fields: PublicFormField[],
  answers: AnswerMap,
): ErrorMap {
  const errors: ErrorMap = {};
  for (const f of fields) {
    if (!isFieldVisible(f, answers)) {
      continue; // 隐藏字段不校验（form_public.py:498-502 同语义）
    }
    if (isLayoutType(f.type) || f.type === 'formula') {
      continue; // 布局元素/formula 不参与校验（form_public.py:494）
    }
    const err = validateField(f, answers[f.id]);
    if (err) {
      errors[f.id] = err;
    }
  }
  return errors;
}

