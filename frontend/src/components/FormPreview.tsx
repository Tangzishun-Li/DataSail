// Run65-P3-6：共享表单预览组件
// 从 FormFillPage 提取纯渲染逻辑，支持条件逻辑 + 多页
// 用途：FormEditorPage 预览模式 + FormFillPage 填写页
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import addressData from '../data/china-addresses.json'
import { formsApi } from '../api/client'
import i18nLocales from '../data/i18n-locale.json'


/* ── 类型定义 ── */

interface FieldOption {
  label: string
  value: string
}

interface FieldCondition {
  field_id: string
  operator: 'eq' | 'neq' | 'contains' | 'gt' | 'lt'
  value: any
}

export interface FormField {
  id: string
  type: string
  label: string
  placeholder?: string
  required?: boolean
  order?: number
  config?: Record<string, any>
  visible?: boolean
  description?: string
  conditions?: FieldCondition[]
  condition_logic?: 'and' | 'or'
  /** P4-5/P4-6: 多语言文本覆盖 */
  i18n?: Record<string, { label?: string; placeholder?: string; description?: string }>
}

interface FormLayout {
  columns?: number
  submit_text?: string
  success_message?: string
  success_redirect?: string
}

export interface FormI18nTranslation {
  fields?: Record<string, {
    label?: string
    placeholder?: string
    description?: string
  }>
  layout?: {
    submit_text?: string
    success_message?: string
  }
}

export interface FormI18n {
  supported_languages: string[]
  default_language: string
  translations: Record<string, FormI18nTranslation>
}

export interface FormDefinition {
  title: string
  description?: string
  fields: FormField[]
  layout: FormLayout
  i18n?: FormI18n
  /** P4-5/P4-6: 支持的语言列表 */
  supported_languages?: string[]
  /** P4-5/P4-6: 默认语言 */
  default_language?: string

}

/* ── 条件逻辑求值 ── */

function evaluateSingleCondition(cond: FieldCondition, answers: Record<string, any>): boolean {
  const answer = answers[cond.field_id]
  const condVal = cond.value

  switch (cond.operator) {
    case 'eq': {
      if (answer === undefined || answer === null) return false
      return String(answer) === String(condVal)
    }
    case 'neq': {
      if (answer === undefined || answer === null) return true
      return String(answer) !== String(condVal)
    }
    case 'contains': {
      if (!answer) return false
      if (Array.isArray(answer)) return answer.includes(String(condVal))
      return String(answer).includes(String(condVal))
    }
    case 'gt': {
      const numA = Number(answer)
      const numB = Number(condVal)
      if (Number.isNaN(numA) || Number.isNaN(numB)) return false
      return numA > numB
    }
    case 'lt': {
      const numA = Number(answer)
      const numB = Number(condVal)
      if (Number.isNaN(numA) || Number.isNaN(numB)) return false
      return numA < numB
    }
    default:
      return true
  }
}

export function evaluateConditions(field: FormField, answers: Record<string, any>): boolean {
  const conditions = field.conditions || []
  if (conditions.length === 0) return true

  const logic = field.condition_logic || 'and'
  if (logic === 'and') {
    return conditions.every((c) => evaluateSingleCondition(c, answers))
  } else {
    return conditions.some((c) => evaluateSingleCondition(c, answers))
  }
}

/* ── i18n 字段翻译解析 ── */

/**
 * 根据 locale 和 i18n 配置，解析字段的翻译文本。
 * 有翻译 → 用翻译；无翻译 → 用默认语言原值。
 */
export function resolveFieldTranslation(
  field: FormField,
  i18n: FormI18n | undefined,
  locale: string | undefined,
): FormField {
  if (!i18n || !locale || locale === i18n.default_language) return field
  const trans = i18n.translations?.[locale]?.fields?.[field.id]
  if (!trans) return field
  return {
    ...field,
    label: trans.label || field.label,
    placeholder: trans.placeholder !== undefined ? trans.placeholder : field.placeholder,
    description: trans.description !== undefined ? trans.description : field.description,
  }
/* ── P4-6: locale 检测 + i18n 文本解析 ── */

/** 从 URL ?lang=xx 或 navigator.language 检测 locale，返回 2 字母代码 */
export function detectLocale(available: string[], fallback = 'zh'): string {
  // 1. URL 参数优先
  const params = new URLSearchParams(window.location.search)
  const urlLang = params.get('lang')
  if (urlLang && available.includes(urlLang)) return urlLang
  // 2. 浏览器语言（取前 2 字母匹配）
  const nav = navigator.language || navigator.languages?.[0] || ''
  const base = nav.split('-')[0].toLowerCase()
  if (available.includes(base)) return base
  // 3. 兜底
  return available.includes(fallback) ? fallback : (available[0] ?? fallback)
}

/** 获取字段的本地化文本（label / placeholder / description） */
export function getI18nText(
  field: FormField,
  locale: string,
  key: 'label' | 'placeholder' | 'description',
  fallback?: string,
): string {
  if (locale && field.i18n?.[locale]?.[key]) return field.i18n[locale][key]!
  return fallback ?? (key === 'label' ? field.label : (field[key] ?? ''))

}

/* ── 字段渲染器 ── */

const RATING_MAX_DEFAULT = 5

function TextField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string; readOnly?: boolean
}) {
  return (
    <div>
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={field.placeholder || `请输入${field.label}`}
        maxLength={field.config?.max_length || undefined}
        readOnly={readOnly}
        className={`w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        } ${readOnly ? 'cursor-default opacity-60' : ''}`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function TextareaField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string; readOnly?: boolean
}) {
  const rows = field.config?.rows || 4
  return (
    <div>
      <textarea
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={field.placeholder || `请输入${field.label}`}
        maxLength={field.config?.max_length || undefined}
        rows={rows}
        readOnly={readOnly}
        className={`w-full resize-y rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        } ${readOnly ? 'cursor-default opacity-60' : ''}`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function NumberField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string; readOnly?: boolean
}) {
  const min = field.config?.min
  const max = field.config?.max
  const step = field.config?.step || 1
  return (
    <div>
      <input
        type="number"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={field.placeholder || `请输入${field.label}`}
        min={min !== undefined ? Number(min) : undefined}
        max={max !== undefined ? Number(max) : undefined}
        step={step}
        readOnly={readOnly}
        className={`w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        } ${readOnly ? 'cursor-default opacity-60' : ''}`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function DateField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string; readOnly?: boolean
}) {
  return (
    <div>
      <input
        type="date"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        min={field.config?.min_date || undefined}
        max={field.config?.max_date || undefined}
        readOnly={readOnly}
        className={`w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        } ${readOnly ? 'cursor-default opacity-60' : ''}`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function SelectField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string; readOnly?: boolean
}) {
  const options: FieldOption[] = field.config?.options || []
  return (
    <div>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={readOnly}
        className={`w-full appearance-none rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        } ${readOnly ? 'cursor-default opacity-60' : ''}`}
      >
        <option value="">请选择</option>
        {options.map((opt) => (
          <option key={opt.value} value={opt.value}>{opt.label}</option>
        ))}
      </select>
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function MultiselectField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string[]; onChange: (v: string[]) => void; error?: string; readOnly?: boolean
}) {
  const options: FieldOption[] = field.config?.options || []
  const toggle = (v: string) => {
    if (readOnly) return
    onChange(value.includes(v) ? value.filter((x) => x !== v) : [...value, v])
  }
  return (
    <div>
      <div className="flex flex-wrap gap-2">
        {options.map((opt) => {
          const selected = value.includes(opt.value)
          return (
            <button
              key={opt.value}
              type="button"
              onClick={() => toggle(opt.value)}
              className={`rounded-lg border px-3 py-1.5 text-[13px] transition-all duration-150 ${
                selected
                  ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent-hover)]'
                  : 'border-[var(--border)] bg-[var(--bg-input)] text-[var(--text-2)] hover:border-[var(--border-strong)] hover:text-[var(--text)]'
              } ${readOnly ? 'cursor-default opacity-60 hover:border-[var(--border)] hover:text-[var(--text-2)]' : ''}`}
            >
              {opt.label}
            </button>
          )
        })}
      </div>
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function RadioField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string; readOnly?: boolean
}) {
  const options: FieldOption[] = field.config?.options || []
  return (
    <div className="flex flex-col gap-2">
      {options.map((opt) => (
        <label
          key={opt.value}
          className={`flex cursor-pointer items-center gap-3 rounded-lg border px-3.5 py-2.5 transition-all duration-150 ${
            value === opt.value
              ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
              : 'border-[var(--border)] bg-[var(--bg-input)] hover:border-[var(--border-strong)]'
          } ${readOnly ? 'cursor-default opacity-60 hover:border-[var(--border)]' : ''}`}
        >
          <span className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full border-2 transition-all duration-150 ${
            value === opt.value ? 'border-[var(--accent)]' : 'border-[var(--border-strong)]'
          }`}>
            {value === opt.value && <span className="h-2 w-2 rounded-full bg-[var(--accent)]" />}
          </span>
          <span className="text-[14px] text-[var(--text)]">{opt.label}</span>
          <input
            type="radio"
            name={field.id}
            value={opt.value}
            checked={value === opt.value}
            onChange={() => !readOnly && onChange(opt.value)}
            disabled={readOnly}
            className="sr-only"
          />
        </label>
      ))}
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function CheckboxField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string[]; onChange: (v: string[]) => void; error?: string; readOnly?: boolean
}) {
  const options: FieldOption[] = field.config?.options || []
  const toggle = (v: string) => {
    if (readOnly) return
    onChange(value.includes(v) ? value.filter((x) => x !== v) : [...value, v])
  }
  return (
    <div className="flex flex-col gap-2">
      {options.map((opt) => {
        const checked = value.includes(opt.value)
        return (
          <label
            key={opt.value}
            className={`flex cursor-pointer items-center gap-3 rounded-lg border px-3.5 py-2.5 transition-all duration-150 ${
              checked
                ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                : 'border-[var(--border)] bg-[var(--bg-input)] hover:border-[var(--border-strong)]'
            } ${readOnly ? 'cursor-default opacity-60 hover:border-[var(--border)]' : ''}`}
          >
            <span className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border-2 transition-all duration-150 ${
              checked ? 'border-[var(--accent)] bg-[var(--accent)]' : 'border-[var(--border-strong)]'
            }`}>
              {checked && (
                <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
                  <path d="M2 5.5L4 7.5L8 3" stroke="#fff" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              )}
            </span>
            <span className="text-[14px] text-[var(--text)]">{opt.label}</span>
            <input
              type="checkbox"
              checked={checked}
              onChange={() => toggle(opt.value)}
              disabled={readOnly}
              className="sr-only"
            />
          </label>
        )
      })}
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function EmailField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string; readOnly?: boolean
}) {
  return (
    <div>
      <input
        type="email"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={field.placeholder || '请输入邮箱地址'}
        readOnly={readOnly}
        className={`w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        } ${readOnly ? 'cursor-default opacity-60' : ''}`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function RatingField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: number; onChange: (v: number) => void; error?: string; readOnly?: boolean
}) {
  const max = field.config?.max || RATING_MAX_DEFAULT
  return (
    <div>
      <div className="flex gap-1.5">
        {Array.from({ length: max }, (_, i) => i + 1).map((n) => (
          <button
            key={n}
            type="button"
            onClick={() => !readOnly && onChange(n)}
            className={`flex h-10 w-10 items-center justify-center rounded-lg text-[16px] font-medium transition-all duration-150 ${
              n <= value
                ? 'bg-[var(--accent)] text-white shadow-[0_2px_8px_rgba(59,130,246,0.35)]'
                : 'border border-[var(--border)] bg-[var(--bg-input)] text-[var(--text-3)] hover:border-[var(--border-strong)] hover:text-[var(--text)]'
            } ${readOnly ? 'cursor-default opacity-60 hover:border-[var(--border)] hover:text-[var(--text-3)]' : ''}`}
          >
            {n}
          </button>
        ))}
      </div>
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

const PHONE_PREFIX_CN = '+86'

function PhoneField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string; readOnly?: boolean
}) {
  const isCn = (field.config?.format ?? 'cn') === 'cn'
  return (
    <div>
      <div className="flex gap-2">
        {isCn && (
          <span className="flex items-center rounded-[10px] border border-[var(--border)] bg-[var(--bg2)] px-3 text-[14px] font-medium text-[var(--text-3)]">
            {PHONE_PREFIX_CN}
          </span>
        )}
        <input
          type="tel"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={isCn ? '13800138000' : '+1-202-555-0123'}
          readOnly={readOnly}
          className={`flex-1 rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
            error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
          } ${readOnly ? 'cursor-default opacity-60' : ''}`}
        />
      </div>
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function UrlField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string; readOnly?: boolean
}) {
  const schemes = field.config?.schemes ?? ['http', 'https']
  const defaultScheme = schemes.includes('https') ? 'https://' : (schemes[0] ?? 'https://')
  return (
    <div>
      <input
        type="url"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={field.placeholder || 'https://example.com'}
        onBlur={() => {
          if (!readOnly && value && !value.match(/^[a-zA-Z]+:\/\//)) {
            onChange(defaultScheme + value)
          }
        }}
        readOnly={readOnly}
        className={`w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        } ${readOnly ? 'cursor-default opacity-60' : ''}`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function formatIdCard(raw: string): string {
  const digits = raw.replace(/[\s\-]/g, '')
  if (digits.length <= 6) return digits
  if (digits.length <= 14) return digits.slice(0, 6) + '-' + digits.slice(6)
  return digits.slice(0, 6) + '-' + digits.slice(6, 14) + '-' + digits.slice(14, 18)
}

function IdCardField({ field: _field, value, onChange, error, readOnly }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string; readOnly?: boolean
}) {
  return (
    <div>
      <input
        type="text"
        value={formatIdCard(value)}
        onChange={(e) => onChange(e.target.value.replace(/[\s\-]/g, ''))}
        placeholder="XXXXXXXX-XXXXXXXX-XX"
        maxLength={22}
        readOnly={readOnly}
        className={`w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] tracking-wider text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        } ${readOnly ? 'cursor-default opacity-60' : ''}`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

interface AddressValue { province: string; city: string; district: string; street: string }
interface AddressDistrict { name: string }
interface AddressCity { name: string; districts: AddressDistrict[] }
interface AddressProvince { name: string; cities: AddressCity[] }
interface AddressData { provinces: AddressProvince[] }

function AddressField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: AddressValue; onChange: (v: AddressValue) => void; error?: string; readOnly?: boolean
}) {
  const levels: string[] = field.config?.levels || ['province', 'city', 'district', 'street']
  const v: AddressValue = value || { province: '', city: '', district: '', street: '' }
  const data = addressData as unknown as AddressData
  const provinces = data.provinces || []
  const selectedProvince = provinces.find((p: AddressProvince) => p.name === v.province)
  const cities = selectedProvince?.cities || []
  const selectedCity = cities.find((c: AddressCity) => c.name === v.city)
  const districts = selectedCity?.districts || []

  const update = (patch: Partial<AddressValue>) => {
    if (readOnly) return
    const next = { ...v, ...patch }
    if (patch.province !== undefined && patch.province !== v.province) { next.city = ''; next.district = '' }
    if (patch.city !== undefined && patch.city !== v.city) { next.district = '' }
    onChange(next)
  }

  const selectClass = `flex-1 min-w-0 appearance-none rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
    error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
  } ${readOnly ? 'cursor-default opacity-60' : ''}`

  return (
    <div>
      <div className="flex flex-col gap-2.5 sm:flex-row">
        {levels.includes('province') && (
          <select value={v.province} onChange={(e) => update({ province: e.target.value })} disabled={readOnly} className={selectClass}>
            <option value="">省/市</option>
            {provinces.map((p: AddressProvince) => <option key={p.name} value={p.name}>{p.name}</option>)}
          </select>
        )}
        {levels.includes('city') && (
          <select value={v.city} onChange={(e) => update({ city: e.target.value })} disabled={readOnly || !v.province} className={selectClass}>
            <option value="">市/区</option>
            {cities.map((c: AddressCity) => <option key={c.name} value={c.name}>{c.name}</option>)}
          </select>
        )}
        {levels.includes('district') && (
          <select value={v.district} onChange={(e) => update({ district: e.target.value })} disabled={readOnly || !v.city} className={selectClass}>
            <option value="">区/县</option>
            {districts.map((d: AddressDistrict) => <option key={d.name} value={d.name}>{d.name}</option>)}
          </select>
        )}
      </div>
      {levels.includes('street') && (
        <input type="text" value={v.street} onChange={(e) => update({ street: e.target.value })} placeholder="街道/详细地址（选填）" readOnly={readOnly}
          className={`mt-2.5 w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
            error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
          } ${readOnly ? 'cursor-default opacity-60' : ''}`} />
      )}
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function SignatureField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string; readOnly?: boolean
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const isDrawing = useRef(false)
  const lastPos = useRef({ x: 0, y: 0 })
  const width = field.config?.width || 300
  const height = field.config?.height || 150
  const penColor = field.config?.pen_color || '#000000'
  const penWidth = field.config?.pen_width || 2

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, width, height)
  }, [width, height])

  const getPos = useCallback((e: React.MouseEvent<HTMLCanvasElement> | React.TouchEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current!
    const rect = canvas.getBoundingClientRect()
    const scaleX = canvas.width / rect.width
    const scaleY = canvas.height / rect.height
    if ('touches' in e) {
      const touch = e.touches[0]
      return { x: (touch.clientX - rect.left) * scaleX, y: (touch.clientY - rect.top) * scaleY }
    }
    return { x: (e.clientX - rect.left) * scaleX, y: (e.clientY - rect.top) * scaleY }
  }, [])

  const startDraw = useCallback((e: React.MouseEvent<HTMLCanvasElement> | React.TouchEvent<HTMLCanvasElement>) => {
    if (readOnly) return
    isDrawing.current = true
    lastPos.current = getPos(e)
  }, [getPos, readOnly])

  const draw = useCallback((e: React.MouseEvent<HTMLCanvasElement> | React.TouchEvent<HTMLCanvasElement>) => {
    if (!isDrawing.current || readOnly) return
    const canvas = canvasRef.current!
    const ctx = canvas.getContext('2d')!
    const pos = getPos(e)
    ctx.beginPath()
    ctx.strokeStyle = penColor
    ctx.lineWidth = penWidth
    ctx.lineCap = 'round'
    ctx.lineJoin = 'round'
    ctx.moveTo(lastPos.current.x, lastPos.current.y)
    ctx.lineTo(pos.x, pos.y)
    ctx.stroke()
    lastPos.current = pos
  }, [getPos, penColor, penWidth, readOnly])

  const endDraw = useCallback(() => {
    if (!isDrawing.current) return
    isDrawing.current = false
    const canvas = canvasRef.current!
    onChange(canvas.toDataURL('image/png'))
  }, [onChange])

  const clear = useCallback(() => {
    if (readOnly) return
    const canvas = canvasRef.current!
    const ctx = canvas.getContext('2d')!
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, width, height)
    onChange('')
  }, [width, onChange, readOnly])

  return (
    <div>
      <div className="relative inline-block rounded-lg border border-[var(--border)] bg-white" style={{ width: '100%', maxWidth: width }}>
        <canvas
          ref={canvasRef} width={width} height={height}
          className={`block w-full cursor-crosshair rounded-lg ${readOnly ? 'cursor-default opacity-60' : 'touch-none'}`}
          onMouseDown={startDraw} onMouseMove={draw} onMouseUp={endDraw} onMouseLeave={endDraw}
          onTouchStart={startDraw} onTouchMove={draw} onTouchEnd={endDraw}
        />
      </div>
      {!readOnly && (
        <div className="mt-2 flex items-center gap-2">
          <button type="button" onClick={clear}
            className="rounded-lg border border-[var(--border)] bg-[var(--bg-input)] px-3 py-1.5 text-[12px] text-[var(--text-2)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text)]">
            清除
          </button>
          {value && <span className="text-[11px] text-[var(--ok)]">✓ 已签名</span>}
        </div>
      )}
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

const CURRENCY_SYMBOLS: Record<string, string> = { CNY: '¥', USD: '$', EUR: '€', GBP: '£', JPY: '¥' }

/* ── Formula 公式字段 ── */

function computeFormula(expression: string, answers: Record<string, any>): number | null {
  if (!expression) return null
  try {
    // 替换 {field_id} → 实际数值
    let expr = expression.replace(/\{(\w+)\}/g, (_m, fid: string) => {
      const val = answers[fid]
      if (val === undefined || val === null || val === '') throw new Error(`field ${fid} not answered`)
      return String(Number(val))
    })
    // 白名单校验：只允许数字、运算符、括号、空格、小数点
    if (/[^0-9+\-*/%().\s]/.test(expr)) return null
    // eslint-disable-next-line no-eval
    const result = Function(`"use strict"; return (${expr})`)()
    if (typeof result !== 'number' || !isFinite(result)) return null
    return result
  } catch {
    return null
  }
}

function FormulaField({ field, answers }: {
  field: FormField; answers: Record<string, any>
}) {
  const expression = field.config?.expression || ''
  const precision = field.config?.precision ?? 2
  const result = computeFormula(expression, answers)

  const formatResult = (n: number) => {
    return n.toLocaleString('en-US', {
      minimumFractionDigits: precision,
      maximumFractionDigits: precision,
    })
  }

  return (
    <div>
      <div className="w-full rounded-[10px] border border-[var(--border)] bg-[var(--bg2)]/50 px-3.5 py-2.5 text-[14px] text-[var(--text)] cursor-default opacity-80">
        {result !== null ? (
          <span className="font-medium">{formatResult(result)}</span>
        ) : (
          <span className="text-[var(--text-3)]">—</span>
        )}
      </div>
      {expression && (
        <div className="mt-1 text-[11px] text-[var(--text-3)] font-mono">
          fx: {expression}
        </div>
      )}
    </div>
  )
}

function MoneyField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string; readOnly?: boolean
}) {
  const currency = field.config?.currency || 'CNY'
  const symbol = field.config?.symbol !== false ? (CURRENCY_SYMBOLS[currency] || currency) : ''
  const precision = field.config?.precision ?? 2
  const showSymbol = symbol ? `${symbol} ` : ''

  const formatMoney = (raw: string) => {
    const num = parseFloat(raw.replace(/[^0-9.\-]/g, ''))
    if (isNaN(num)) return raw
    return num.toLocaleString('en-US', { minimumFractionDigits: precision, maximumFractionDigits: precision })
  }

  return (
    <div>
      <div className="relative">
        {showSymbol && (
          <span className="absolute left-3.5 top-1/2 -translate-y-1/2 text-[14px] text-[var(--text-3)]">{showSymbol}</span>
        )}
        <input
          type="text"
          value={typeof value === 'number' ? formatMoney(String(value)) : (value || '')}
          onChange={(e) => {
            const raw = e.target.value.replace(/[^0-9.\-]/g, '')
            const num = parseFloat(raw)
            onChange(isNaN(num) ? raw : String(num))
          }}
          placeholder="0.00"
          readOnly={readOnly}
          className={`w-full rounded-[10px] border bg-[var(--bg-input)] py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
            error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
          } ${showSymbol ? 'pl-10' : 'px-3.5'} ${readOnly ? 'cursor-default opacity-60' : ''}`}
        />
      </div>
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function ReferenceField({ field, value, onChange, error, readOnly }: {
  field: FormField; value: string | string[]; onChange: (v: string | string[]) => void; error?: string; readOnly?: boolean
}) {
  const config = field.config || {}
  const sourceFormId = config.source_form_id
  const sourceFieldId = config.source_field_id
  const multiple = config.multiple || false
  const [options, setOptions] = useState<{ value: string; label: string }[]>([])
  const [loading, setLoading] = useState(false)
  const [search, setSearch] = useState('')

  useEffect(() => {
    if (!sourceFormId || !sourceFieldId) return
    setLoading(true)
    formsApi.referenceData(sourceFormId, sourceFieldId)
      .then((res) => setOptions(res.options || []))
      .catch(() => setOptions([]))
      .finally(() => setLoading(false))
  }, [sourceFormId, sourceFieldId])

  const filtered = search
    ? options.filter((o) => o.label.toLowerCase().includes(search.toLowerCase()) || o.value.toLowerCase().includes(search.toLowerCase()))
    : options

  if (multiple) {
    const selected: string[] = Array.isArray(value) ? value : []
    const toggle = (v: string) => {
      if (readOnly) return
      onChange(selected.includes(v) ? selected.filter((x) => x !== v) : [...selected, v])
    }
    return (
      <div>
        {loading ? (
          <div className="flex items-center gap-2 text-[13px] text-[var(--text-3)]">
            <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-[var(--border)] border-t-[var(--accent)]" />
            加载中...
          </div>
        ) : options.length === 0 ? (
          <div className="rounded-lg border border-dashed border-[var(--border)] py-3 text-center text-[13px] text-[var(--text-3)]">
            暂无数据
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            {options.length > 5 && (
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="搜索..."
                className="w-full rounded-[10px] border border-[var(--border)] bg-[var(--bg-input)] px-3 py-1.5 text-[12px] text-[var(--text)] outline-none placeholder:text-[var(--text-3)]"
              />
            )}
            <div className="flex flex-wrap gap-2">
              {filtered.map((opt) => {
                const sel = selected.includes(opt.value)
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => toggle(opt.value)}
                    disabled={readOnly}
                    className={`rounded-lg border px-3 py-1.5 text-[13px] transition-all duration-150 ${
                      sel
                        ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent-hover)]'
                        : 'border-[var(--border)] bg-[var(--bg-input)] text-[var(--text-2)] hover:border-[var(--border-strong)] hover:text-[var(--text)]'
                    } ${readOnly ? 'cursor-default opacity-60 hover:border-[var(--border)] hover:text-[var(--text-2)]' : ''}`}
                  >
                    {opt.label}
                  </button>
                )
              })}
            </div>
          </div>
        )}
        {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
      </div>
    )
  }

  // 单选模式
  return (
    <div>
      {loading ? (
        <div className="flex items-center gap-2 text-[13px] text-[var(--text-3)]">
          <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-[var(--border)] border-t-[var(--accent)]" />
          加载中...
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          {options.length > 5 && (
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜索..."
              className="w-full rounded-[10px] border border-[var(--border)] bg-[var(--bg-input)] px-3 py-1.5 text-[12px] text-[var(--text)] outline-none placeholder:text-[var(--text-3)]"
            />
          )}
          <select
            value={typeof value === 'string' ? value : ''}
            onChange={(e) => !readOnly && onChange(e.target.value)}
            disabled={readOnly || options.length === 0}
            className={`w-full appearance-none rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
              error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
            } ${readOnly ? 'cursor-default opacity-60' : ''}`}
          >
            <option value="">{options.length === 0 ? '暂无数据' : '请选择'}</option>
            {filtered.map((opt) => (
              <option key={opt.value} value={opt.value}>{opt.label}</option>
            ))}
          </select>
        </div>
      )}
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

/* ── 字段路由：type → 组件 ── */

function FieldRenderer({ field, value, onChange, error, readOnly, answers }: {
  field: FormField
  value: any
  onChange: (v: any) => void
  error?: string
  readOnly?: boolean
  answers?: Record<string, any>
}) {
  switch (field.type) {
    case 'text':
      return <TextField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
    case 'textarea':
      return <TextareaField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
    case 'number':
      return <NumberField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
    case 'date':
      return <DateField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
    case 'select':
      return <SelectField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
    case 'multiselect':
      return <MultiselectField field={field} value={value ?? []} onChange={onChange} error={error} readOnly={readOnly} />
    case 'radio':
      return <RadioField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
    case 'checkbox':
      return <CheckboxField field={field} value={value ?? []} onChange={onChange} error={error} readOnly={readOnly} />
    case 'email':
      return <EmailField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
    case 'rating':
      return <RatingField field={field} value={value ?? 0} onChange={onChange} error={error} readOnly={readOnly} />
    case 'phone':
      return <PhoneField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
    case 'url':
      return <UrlField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
    case 'id_card':
      return <IdCardField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
    case 'address':
      return <AddressField field={field} value={value ?? { province: '', city: '', district: '', street: '' }} onChange={onChange} error={error} readOnly={readOnly} />
    case 'signature':
      return <SignatureField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
    case 'money':
      return <MoneyField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
    case 'formula':
      return <FormulaField field={field} answers={answers ?? {}} />
    case 'reference':
      return <ReferenceField field={field} value={value ?? (field.config?.multiple ? [] : '')} onChange={onChange} error={error} readOnly={readOnly} />
    default:
      return <TextField field={field} value={value ?? ''} onChange={onChange} error={error} readOnly={readOnly} />
  }
}

/* ── 校验 ── */

export type FieldErrors = Record<string, string>

export function validate(fields: FormField[], answers: Record<string, any>): FieldErrors {
  const errors: FieldErrors = {}
  for (const f of fields) {
    if (f.visible === false) continue
    if (f.type === 'section') continue
    if (f.type === 'formula') continue  // formula 字段不参与用户校验
    const v = answers[f.id]
    if (f.required) {
      if (v === undefined || v === null || v === '' || (Array.isArray(v) && v.length === 0) || v === 0) {
        errors[f.id] = '此项为必填'
        continue
      }
    }
    if (v === undefined || v === null || v === '') continue

    const cfg = f.config || {}
    switch (f.type) {
      case 'text':
      case 'textarea': {
        const s = String(v)
        if (cfg.max_length && s.length > cfg.max_length) {
          errors[f.id] = `最多 ${cfg.max_length} 个字符`
        } else if (cfg.pattern) {
          try {
            if (!new RegExp(cfg.pattern).test(s)) errors[f.id] = '格式不正确'
          } catch { /* invalid regex, skip */ }
        }
        break
      }
      case 'number': {
        const n = Number(v)
        if (Number.isNaN(n)) {
          errors[f.id] = '请输入有效数字'
        } else {
          if (cfg.min !== undefined && n < Number(cfg.min)) errors[f.id] = `最小值为 ${cfg.min}`
          else if (cfg.max !== undefined && n > Number(cfg.max)) errors[f.id] = `最大值为 ${cfg.max}`
        }
        break
      }
      case 'date': {
        const d = String(v)
        if (cfg.min_date && d < cfg.min_date) errors[f.id] = `日期不能早于 ${cfg.min_date}`
        else if (cfg.max_date && d > cfg.max_date) errors[f.id] = `日期不能晚于 ${cfg.max_date}`
        break
      }
      case 'email': {
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(v))) errors[f.id] = '请输入有效邮箱'
        break
      }
      case 'multiselect': {
        const arr = v as string[]
        if (cfg.min_select && arr.length < cfg.min_select) errors[f.id] = `至少选择 ${cfg.min_select} 项`
        else if (cfg.max_select && arr.length > cfg.max_select) errors[f.id] = `最多选择 ${cfg.max_select} 项`
        break
      }
      case 'checkbox': {
        const arr = v as string[]
        if (cfg.min_check && arr.length < cfg.min_check) errors[f.id] = `至少勾选 ${cfg.min_check} 项`
        else if (cfg.max_check && arr.length > cfg.max_check) errors[f.id] = `最多勾选 ${cfg.max_check} 项`
        break
      }
      case 'rating': {
        const n = Number(v)
        const min = cfg.min || 1
        const max = cfg.max || RATING_MAX_DEFAULT
        if (n < min || n > max) errors[f.id] = `请选择 ${min}-${max} 之间的值`
        break
      }
      case 'phone': {
        const s = String(v)
        const fmt = cfg.format || 'cn'
        if (fmt === 'cn') {
          if (!/^1[3-9]\d{9}$/.test(s)) errors[f.id] = '请输入有效的中国手机号'
        } else {
          if (!/^\+?[\d\s\-().]{7,20}$/.test(s)) errors[f.id] = '请输入有效的电话号码'
        }
        break
      }
      case 'url': {
        const s = String(v)
        const schemes = cfg.schemes || ['http', 'https']
        const pattern = (schemes as string[]).map((s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')
        if (!new RegExp(`^(${pattern})://.+`).test(s)) errors[f.id] = '请输入有效的URL'
        break
      }
      case 'id_card': {
        const s = String(v).replace(/[\s\-]/g, '')
        if (!/^\d{18}$/.test(s)) { errors[f.id] = '身份证号必须为18位'; break }
        const weights = [7,9,10,5,8,4,2,1,6,3,7,9,10,5,8,4,2]
        const checkChars = '10X98765432'
        let sum = 0
        for (let i = 0; i < 17; i++) sum += parseInt(s[i]) * weights[i]
        const expected = checkChars[sum % 11]
        if (s[17].toUpperCase() !== expected) errors[f.id] = '身份证校验位不正确'
        break
      }
      case 'address': {
        const av = v as { province?: string; city?: string; district?: string }
        const levels = cfg.levels || ['province', 'city', 'district', 'street']
        if (levels.includes('province') && !av.province) errors[f.id] = '请选择省/市'
        else if (levels.includes('city') && !av.city) errors[f.id] = '请选择市/区'
        else if (levels.includes('district') && !av.district) errors[f.id] = '请选择区/县'
        break
      }
      case 'money': {
        const n = Number(v)
        if (isNaN(n)) { errors[f.id] = '请输入有效金额'; break }
        if (cfg.min !== undefined && n < Number(cfg.min)) errors[f.id] = `最小金额为 ${cfg.min}`
        else if (cfg.max !== undefined && n > Number(cfg.max)) errors[f.id] = `最大金额为 ${cfg.max}`
        break
      }
    }
  }
  return errors
}

/* ── 分页逻辑：按 section 字段拆分页面 ── */

interface FormPage {
  title: string
  fields: FormField[]
}

export function splitIntoPages(fields: FormField[]): FormPage[] {
  const pages: FormPage[] = []
  let currentFields: FormField[] = []

  for (const field of fields) {
    if (field.type === 'section') {
      if (currentFields.length > 0) {
        pages.push({ title: '', fields: currentFields })
      }
      currentFields = []
    } else {
      currentFields.push(field)
    }
  }

  if (currentFields.length > 0) {
    pages.push({ title: '', fields: currentFields })
  }

  if (pages.length === 0) {
    pages.push({ title: '', fields: fields.filter(f => f.type !== 'section') })
  }

  return pages
}

/* ── 进度条组件 ── */

function ProgressBar({ current, total }: { current: number; total: number }) {
  const pct = total > 0 ? Math.round(((current + 1) / total) * 100) : 0
  return (
    <div className="mb-6">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-[13px] font-medium text-[var(--text-2)]">
          第 {current + 1} / {total} 步
        </span>
        <span className="text-[12px] text-[var(--text-3)]">{pct}%</span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-[var(--bg2)]">
        <div
          className="h-full rounded-full bg-gradient-to-r from-[var(--accent)] to-[var(--accent-dim)] transition-all duration-500 ease-out"
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  )
}

/* ── 提交按钮内 Spinner ── */

function FormSpinner() {
  return (
    <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-white/30 border-t-white" />
  )
}

/* ── FormPreview 主组件 ── */

export interface FormPreviewProps {
  definition: FormDefinition
  /** 当前答案（用于条件逻辑评估）。如果不传则所有字段都显示 */
  answers?: Record<string, any>
  /** 答案变更回调 */
  onAnswerChange?: (fieldId: string, value: any) => void
  /** 是否只读模式（编辑器预览用），默认 false */
  readOnly?: boolean
  /** 字段错误信息 */
  errors?: FieldErrors
  /** 当前页（外部控制，如 FormFillPage 的分页导航） */
  currentPage?: number
  /** 页码变更回调 */
  onPageChange?: (page: number) => void
  /** 提交回调（提供时显示提交按钮） */
  onSubmit?: () => void
  /** 提交中状态 */
  submitting?: boolean
  /** 提交按钮文本 */
  submitText?: string
  /** 全局错误信息（显示在按钮上方） */
  submitError?: string
  /** 当前语言（用于 i18n 渲染），如 "zh" 或 "en" */
  locale?: string
  /** P4-6: 当前语言代码 */
  locale?: string
  /** P4-6: 语言切换回调 */
  onLocaleChange?: (locale: string) => void

}

export default function FormPreview({
  definition,
  answers: externalAnswers,
  onAnswerChange,
  readOnly = false,
  errors: externalErrors,
  currentPage: externalPage,
  onPageChange,
  onSubmit,
  submitting = false,
  submitText,
  submitError,
  locale,
  locale: externalLocale,
  onLocaleChange,

}: FormPreviewProps) {
  // P4-6: locale 管理
  const supportedLangs = definition.supported_languages || []
  const hasI18n = supportedLangs.length > 1
  const defaultLang = definition.default_language || 'zh'
  const [internalLocale, setInternalLocale] = useState(() =>
    hasI18n ? detectLocale(supportedLangs, defaultLang) : defaultLang,
  )
  const currentLocale = externalLocale ?? internalLocale
  const [langMenuOpen, setLangMenuOpen] = useState(false)

  const handleLocaleSwitch = useCallback((lang: string) => {
    if (onLocaleChange) onLocaleChange(lang)
    else setInternalLocale(lang)
    setLangMenuOpen(false)
  }, [onLocaleChange])

  // P4-6: 点击外部关闭语言菜单
  const langMenuRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!langMenuOpen) return
    const handler = (e: MouseEvent) => {
      if (langMenuRef.current && !langMenuRef.current.contains(e.target as Node)) {
        setLangMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [langMenuOpen])
  // 内部状态：编辑器预览模式自行管理答案和页码
  const [internalAnswers, setInternalAnswers] = useState<Record<string, any>>(() => {
    const init: Record<string, any> = {}
    for (const f of definition.fields ?? []) {
      if (f.type === 'multiselect' || f.type === 'checkbox') init[f.id] = []
      else if (f.type === 'rating') init[f.id] = 0
      else init[f.id] = ''
    }
    return init
  })

  const answers = externalAnswers ?? internalAnswers
  const [internalPage, setInternalPage] = useState(0)
  const currentPage = externalPage ?? internalPage

  const handleAnswerChange = useCallback((fieldId: string, value: any) => {
    if (onAnswerChange) {
      onAnswerChange(fieldId, value)
    } else {
      setInternalAnswers((prev) => ({ ...prev, [fieldId]: value }))
    }
  }, [onAnswerChange])

  const handlePageChange = useCallback((page: number) => {
    if (onPageChange) {
      onPageChange(page)
    } else {
      setInternalPage(page)
    }
  }, [onPageChange])

  // 可见字段：手动隐藏(visible=false) + 条件逻辑评估
  const visibleFields = useMemo(() => {
    return (definition?.fields ?? []).filter((f) => {
      if (f.visible === false) return false
      return evaluateConditions(f, answers)
    })
  }, [definition, answers])

  // i18n 字段翻译：根据 locale 解析字段的 label/placeholder/description
  const translatedFields = useMemo(() => {
    if (!locale || !definition?.i18n) return visibleFields
    return visibleFields.map((f) => resolveFieldTranslation(f, definition.i18n, locale))
  }, [visibleFields, locale, definition?.i18n])

  // i18n layout 翻译
  const resolvedLayout = useMemo(() => {
    if (!locale || !definition?.i18n) return definition?.layout
    const layoutTrans = definition.i18n.translations?.[locale]?.layout
    if (!layoutTrans) return definition?.layout
    return {
      ...definition?.layout,
      ...(layoutTrans.submit_text ? { submit_text: layoutTrans.submit_text } : {}),
      ...(layoutTrans.success_message ? { success_message: layoutTrans.success_message } : {}),
    }
  }, [locale, definition?.i18n, definition?.layout])

  // 分页计算
  const pages = useMemo(() => {
    return splitIntoPages(translatedFields)
  }, [translatedFields])

  const totalPages = pages.length
  const isMultiPage = totalPages > 1
  const isLastPage = currentPage === totalPages - 1
  const currentFields = isMultiPage
    ? (pages[currentPage]?.fields ?? [])
    : translatedFields

  return (
    <div className="flex h-full flex-col overflow-y-auto bg-[var(--bg0)] p-6">
      <div className="mx-auto w-full max-w-lg">
        {/* 表单标题 */}
        <div className="mb-6 text-center">
          <h2 className="text-[20px] font-bold text-[var(--text)]">{definition.title || '未命名表单'}</h2>
          {definition.description && (
            <p className="mt-1 text-[13px] text-[var(--text-3)]">{definition.description}</p>
          )}
          {/* P4-6: 语言切换按钮 */}
          {hasI18n && (
            <div ref={langMenuRef} className="relative mt-3 inline-block">
              <button
                type="button"
                onClick={() => setLangMenuOpen((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--bg1)] px-3 py-1.5 text-[12px] text-[var(--text-2)] transition-all duration-150 hover:border-[var(--border-strong)] hover:text-[var(--text)]"
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden>
                  <circle cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="1.5" />
                  <path d="M2 12h20M12 2a15.3 15.3 0 014 10 15.3 15.3 0 01-4 10 15.3 15.3 0 01-4-10 15.3 15.3 0 014-10z" stroke="currentColor" strokeWidth="1.5" />
                </svg>
                {i18nLocales[currentLocale as keyof typeof i18nLocales] || currentLocale}
                <svg width="10" height="10" viewBox="0 0 24 24" fill="none" aria-hidden>
                  <path d="M6 9l6 6 6-6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>
              {langMenuOpen && (
                <div className="absolute left-1/2 z-50 mt-1 w-32 -translate-x-1/2 rounded-xl border border-[var(--border)] bg-[var(--bg1)] py-1 shadow-xl">
                  {supportedLangs.map((lang) => (
                    <button
                      key={lang}
                      type="button"
                      onClick={() => handleLocaleSwitch(lang)}
                      className={`flex w-full items-center gap-2 px-3 py-1.5 text-[12px] transition-colors hover:bg-[var(--bg2)] ${
                        lang === currentLocale ? 'font-medium text-[var(--accent)]' : 'text-[var(--text-2)]'
                      }`}
                    >
                      {lang === currentLocale && <span className="text-[10px]">✓</span>}
                      {i18nLocales[lang as keyof typeof i18nLocales] || lang}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* 进度条（仅多页时显示） */}
        {isMultiPage && <ProgressBar current={currentPage} total={totalPages} />}

        {/* 字段列表 */}
        <div className="flex flex-col gap-5">
          {currentFields.length === 0 ? (
            <div className="rounded-xl border border-dashed border-[var(--border)] py-12 text-center text-[13px] text-[var(--text-3)]">
              添加字段来构建你的表单
            </div>
          ) : (
            currentFields.map((field) => (
              <div
                key={field.id}
                className="rounded-2xl border border-[var(--border)] bg-[var(--bg1)] p-5 shadow-sm transition-all duration-150 hover:shadow-md"
              >
                <label className="mb-3 flex items-baseline gap-1.5 text-[14px] font-medium text-[var(--text)]">
                  {field.label}
                  {field.required && <span className="text-[var(--danger)]">*</span>}
                </label>
                {field.description && (
                  <p className="mb-1.5 text-[11px] text-[var(--text-3)]">{field.description}</p>
                )}
                <FieldRenderer
                  field={field}
                  value={answers[field.id]}
                  onChange={(v) => handleAnswerChange(field.id, v)}
                  error={externalErrors?.[field.id]}
                  readOnly={readOnly}
                  answers={answers}
                />
              </div>
            ))
            currentFields.map((field) => {
              // P4-6: 应用 i18n 到字段文本
              const displayLabel = getI18nText(field, currentLocale, 'label', field.label)
              const displayDesc = getI18nText(field, currentLocale, 'description')
              const displayPlaceholder = getI18nText(field, currentLocale, 'placeholder')
              const resolvedField: FormField = {
                ...field,
                label: displayLabel,
                description: displayDesc || undefined,
                placeholder: displayPlaceholder || undefined,
              }
              return (
                <div
                  key={field.id}
                  className="rounded-2xl border border-[var(--border)] bg-[var(--bg1)] p-5 shadow-sm transition-all duration-150 hover:shadow-md"
                >
                  <label className="mb-3 flex items-baseline gap-1.5 text-[14px] font-medium text-[var(--text)]">
                    {displayLabel}
                    {field.required && <span className="text-[var(--danger)]">*</span>}
                  </label>
                  {displayDesc && (
                    <p className="mb-1.5 text-[11px] text-[var(--text-3)]">{displayDesc}</p>
                  )}
                  <FieldRenderer
                    field={resolvedField}
                    value={answers[field.id]}
                    onChange={(v) => handleAnswerChange(field.id, v)}
                    error={externalErrors?.[field.id]}
                    readOnly={readOnly}
                  />
                </div>
              )
            })

          )}
        </div>

        {/* 导航按钮 */}
        {isMultiPage && (
          <div className="mt-8 flex items-center justify-between gap-4">
            <button
              type="button"
              onClick={() => handlePageChange(currentPage - 1)}
              disabled={currentPage === 0}
              className="flex items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--bg1)] px-6 py-3 text-[14px] font-medium text-[var(--text-2)] transition-all duration-150 hover:border-[var(--border-strong)] hover:text-[var(--text)] active:scale-[0.98] disabled:opacity-40 disabled:cursor-not-allowed"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
                <path d="M15 18l-6-6 6-6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              上一步
            </button>

            {!isLastPage ? (
              <button
                type="button"
                onClick={() => handlePageChange(currentPage + 1)}
                className="flex items-center gap-2 rounded-xl bg-[var(--accent)] px-6 py-3 text-[14px] font-semibold text-white shadow-[0_4px_16px_rgba(59,130,246,0.35)] transition-all duration-150 hover:bg-[var(--accent-hover)] hover:shadow-[0_6px_24px_rgba(59,130,246,0.45)] active:scale-[0.98]"
              >
                下一步
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
                  <path d="M9 18l6-6-6-6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>
            ) : onSubmit ? (
              <button
                type="button"
                onClick={onSubmit}
                disabled={submitting}
                className="flex items-center gap-2 rounded-xl bg-[var(--accent)] px-6 py-3 text-[14px] font-semibold text-white shadow-[0_4px_16px_rgba(59,130,246,0.35)] transition-all duration-150 hover:bg-[var(--accent-hover)] hover:shadow-[0_6px_24px_rgba(59,130,246,0.45)] active:scale-[0.98] disabled:opacity-60 disabled:cursor-not-allowed"
              >
                {submitting ? <FormSpinner /> : (submitText || '提交')}
              </button>
            ) : null}
          </div>
        )}

        {/* 全局错误提示 */}
        {submitError && (
          <div className="mt-4 w-full rounded-xl border border-[var(--danger)] bg-[var(--danger-soft)] px-4 py-3 text-[13px] text-[var(--danger)]">
            {submitError}
          </div>
        )}

        {/* 提交按钮（单页模式或最后一页且无 onSubmit 时） */}
        {!isMultiPage && definition.fields.length > 0 && (
          onSubmit ? (
            <button
              type="button"
              onClick={onSubmit}
              disabled={submitting}
              className="mt-6 w-full rounded-xl bg-[var(--accent)] py-2.5 text-[14px] font-medium text-white shadow-sm transition-colors hover:opacity-90 disabled:opacity-60 disabled:cursor-not-allowed"
            >
              {submitting ? <FormSpinner /> : (submitText || resolvedLayout?.submit_text || '提交')}
            </button>
          ) : (
            <button
              type="button"
              className="mt-6 w-full rounded-xl bg-[var(--accent)] py-2.5 text-[14px] font-medium text-white shadow-sm transition-colors hover:opacity-90"
            >
              {submitText || resolvedLayout?.submit_text || '提交'}
            </button>
          )
        )}

        {/* 底部留白 */}
        <div className="h-8 sm:h-12" />
      </div>
    </div>
  )
}
