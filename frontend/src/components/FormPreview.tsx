// Run65-P3-6：共享表单预览组件
// 从 FormFillPage 提取纯渲染逻辑，支持条件逻辑 + 多页
// 用途：FormEditorPage 预览模式 + FormFillPage 填写页
import { useCallback, useMemo, useState } from 'react'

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
}

interface FormLayout {
  columns?: number
  submit_text?: string
  success_message?: string
  success_redirect?: string
}

export interface FormDefinition {
  title: string
  description?: string
  fields: FormField[]
  layout: FormLayout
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

/* ── 字段路由：type → 组件 ── */

function FieldRenderer({ field, value, onChange, error, readOnly }: {
  field: FormField
  value: any
  onChange: (v: any) => void
  error?: string
  readOnly?: boolean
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
}: FormPreviewProps) {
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

  // 分页计算
  const pages = useMemo(() => {
    return splitIntoPages(visibleFields)
  }, [visibleFields])

  const totalPages = pages.length
  const isMultiPage = totalPages > 1
  const isLastPage = currentPage === totalPages - 1
  const currentFields = isMultiPage
    ? (pages[currentPage]?.fields ?? [])
    : visibleFields

  return (
    <div className="flex h-full flex-col overflow-y-auto bg-[var(--bg0)] p-6">
      <div className="mx-auto w-full max-w-lg">
        {/* 表单标题 */}
        <div className="mb-6 text-center">
          <h2 className="text-[20px] font-bold text-[var(--text)]">{definition.title || '未命名表单'}</h2>
          {definition.description && (
            <p className="mt-1 text-[13px] text-[var(--text-3)]">{definition.description}</p>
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
                />
              </div>
            ))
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
              {submitting ? <FormSpinner /> : (submitText || definition.layout?.submit_text || '提交')}
            </button>
          ) : (
            <button
              type="button"
              className="mt-6 w-full rounded-xl bg-[var(--accent)] py-2.5 text-[14px] font-medium text-white shadow-sm transition-colors hover:opacity-90"
            >
              {submitText || definition.layout?.submit_text || '提交'}
            </button>
          )
        )}

        {/* 底部留白 */}
        <div className="h-8 sm:h-12" />
      </div>
    </div>
  )
}
