// Run65-P2-3：多页表单填写页（section 分页 + 进度条 + 前进/后退导航）
// 路由：/form/:token → FormFillPage
// API：GET /form/{token} → 表单定义 | POST /form/{token}/responses → 提交回复
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'
import { getApiBase } from '../api/client'
import addressData from '../data/china-addresses.json'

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

interface FormField {
  id: string
  type: string
  label: string
  placeholder?: string
  required?: boolean
  order?: number
  config?: Record<string, any>
  visible?: boolean
  conditions?: FieldCondition[]
  condition_logic?: 'and' | 'or'
}

interface FormLayout {
  columns?: number
  submit_text?: string
  success_message?: string
  success_redirect?: string
}

interface FormDefinition {
  title: string
  description?: string
  fields: FormField[]
  layout: FormLayout
}

interface FieldErrors {
  [fieldId: string]: string
}

/* ── 字段类型常量 ── */

const RATING_MAX_DEFAULT = 5

const CURRENCY_SYMBOLS: Record<string, string> = {
  CNY: '¥', USD: '$', EUR: '€', GBP: '£', JPY: '¥',
}

/* ── 条件逻辑求值 ── */

function evaluateSingleCondition(cond: FieldCondition, answers: Record<string, any>): boolean {
  const answer = answers[cond.field_id]
  const condVal = cond.value

  switch (cond.operator) {
    case 'eq': {
      // 兼容数字和字符串比较
      if (answer === undefined || answer === null) return false
      const a = String(answer)
      const b = String(condVal)
      return a === b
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

function evaluateConditions(field: FormField, answers: Record<string, any>): boolean {
  const conditions = field.conditions || []
  if (conditions.length === 0) return true

  const logic = field.condition_logic || 'and'
  if (logic === 'and') {
    return conditions.every((c) => evaluateSingleCondition(c, answers))
  } else {
    return conditions.some((c) => evaluateSingleCondition(c, answers))
  }
}

/* ── Logo（品牌一致性） ── */
function Logo() {
  return (
    <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-[var(--accent)] to-[var(--accent-dim)] shadow-[0_0_0_1px_rgba(59,130,246,0.35),0_2px_8px_rgba(59,130,246,0.25)]">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
        <path d="M3 17 L9 7 L14 13 L21 4" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
        <path d="M3 21 L21 21" stroke="#fff" strokeWidth="2" strokeLinecap="round" opacity="0.6" />
      </svg>
    </span>
  )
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

/* ── 字段渲染器 ── */

function TextField({ field, value, onChange, error }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string
}) {
  return (
    <div>
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={field.placeholder || `请输入${field.label}`}
        maxLength={field.config?.max_length || undefined}
        className={`w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        }`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function TextareaField({ field, value, onChange, error }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string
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
        className={`w-full resize-y rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        }`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function NumberField({ field, value, onChange, error }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string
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
        className={`w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        }`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function DateField({ field, value, onChange, error }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string
}) {
  return (
    <div>
      <input
        type="date"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        min={field.config?.min_date || undefined}
        max={field.config?.max_date || undefined}
        className={`w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        }`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function SelectField({ field, value, onChange, error }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string
}) {
  const options: FieldOption[] = field.config?.options || []
  return (
    <div>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={`w-full appearance-none rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        }`}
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

function MultiselectField({ field, value, onChange, error }: {
  field: FormField; value: string[]; onChange: (v: string[]) => void; error?: string
}) {
  const options: FieldOption[] = field.config?.options || []
  const toggle = (v: string) => {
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
              }`}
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

function RadioField({ field, value, onChange, error }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string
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
          }`}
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
            onChange={() => onChange(opt.value)}
            className="sr-only"
          />
        </label>
      ))}
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function CheckboxField({ field, value, onChange, error }: {
  field: FormField; value: string[]; onChange: (v: string[]) => void; error?: string
}) {
  const options: FieldOption[] = field.config?.options || []
  const toggle = (v: string) => {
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
            }`}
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
              className="sr-only"
            />
          </label>
        )
      })}
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function EmailField({ field, value, onChange, error }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string
}) {
  return (
    <div>
      <input
        type="email"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={field.placeholder || '请输入邮箱地址'}
        className={`w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        }`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function RatingField({ field, value, onChange, error }: {
  field: FormField; value: number; onChange: (v: number) => void; error?: string
}) {
  const max = field.config?.max || RATING_MAX_DEFAULT
  return (
    <div>
      <div className="flex gap-1.5">
        {Array.from({ length: max }, (_, i) => i + 1).map((n) => (
          <button
            key={n}
            type="button"
            onClick={() => onChange(n)}
            className={`flex h-10 w-10 items-center justify-center rounded-lg text-[16px] font-medium transition-all duration-150 ${
              n <= value
                ? 'bg-[var(--accent)] text-white shadow-[0_2px_8px_rgba(59,130,246,0.35)]'
                : 'border border-[var(--border)] bg-[var(--bg-input)] text-[var(--text-3)] hover:border-[var(--border-strong)] hover:text-[var(--text)]'
            }`}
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

function PhoneField({ field, value, onChange, error }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string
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
          className={`flex-1 rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
            error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
          }`}
        />
      </div>
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function SignatureField({ field, value, onChange, error }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string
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
    isDrawing.current = true
    lastPos.current = getPos(e)
  }, [getPos])

  const draw = useCallback((e: React.MouseEvent<HTMLCanvasElement> | React.TouchEvent<HTMLCanvasElement>) => {
    if (!isDrawing.current) return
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
  }, [getPos, penColor, penWidth])

  const endDraw = useCallback(() => {
    if (!isDrawing.current) return
    isDrawing.current = false
    // 导出为 base64
    const canvas = canvasRef.current!
    const dataUrl = canvas.toDataURL('image/png')
    onChange(dataUrl)
  }, [onChange])

  const clear = useCallback(() => {
    const canvas = canvasRef.current!
    const ctx = canvas.getContext('2d')!
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, width, height)
    onChange('')
  }, [width, height, onChange])

  return (
    <div>
      <div
        className="relative inline-block rounded-lg border border-[var(--border)] bg-white"
        style={{ width: '100%', maxWidth: width }}
      >
        <canvas
          ref={canvasRef}
          width={width}
          height={height}
          className="block w-full cursor-crosshair rounded-lg touch-none"
          onMouseDown={startDraw}
          onMouseMove={draw}
          onMouseUp={endDraw}
          onMouseLeave={endDraw}
          onTouchStart={startDraw}
          onTouchMove={draw}
          onTouchEnd={endDraw}
        />
      </div>
      <div className="mt-2 flex items-center gap-2">
        <button
          type="button"
          onClick={clear}
          className="rounded-lg border border-[var(--border)] bg-[var(--bg-input)] px-3 py-1.5 text-[12px] text-[var(--text-2)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text)]"
        >
          清除
        </button>
        {value && (
          <span className="text-[11px] text-[var(--ok)]">✓ 已签名</span>
        )}
      </div>
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function UrlField({ field, value, onChange, error }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string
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
          // 自动补全协议
          if (value && !value.match(/^[a-zA-Z]+:\/\//)) {
            onChange(defaultScheme + value)
          }
        }}
        className={`w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        }`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

function formatIdCard(raw: string): string {
  // 格式化身份证号为 XXXXXXXX-XXXXXXXX-XX
  const digits = raw.replace(/[\s\-]/g, '')
  if (digits.length <= 6) return digits
  if (digits.length <= 14) return digits.slice(0, 6) + '-' + digits.slice(6)
  return digits.slice(0, 6) + '-' + digits.slice(6, 14) + '-' + digits.slice(14, 18)
}

function IdCardField({ field: _field, value, onChange, error }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string
}) {
  return (
    <div>
      <input
        type="text"
        value={formatIdCard(value)}
        onChange={(e) => {
          // 存储时去掉格式化字符
          onChange(e.target.value.replace(/[\s\-]/g, ''))
        }}
        placeholder="XXXXXXXX-XXXXXXXX-XX"
        maxLength={22} // 18 digits + 2 dashes + 2 buffer
        className={`w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] tracking-wider text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
          error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
        }`}
      />
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

/* ── 地址字段：省/市/区/街道级联选择 ── */

interface AddressValue {
  province: string
  city: string
  district: string
  street: string
}

interface AddressDistrict { name: string }
interface AddressCity { name: string; districts: AddressDistrict[] }
interface AddressProvince { name: string; cities: AddressCity[] }
interface AddressData { provinces: AddressProvince[] }

function AddressField({ field, value, onChange, error }: {
  field: FormField; value: AddressValue; onChange: (v: AddressValue) => void; error?: string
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
    const next = { ...v, ...patch }
    // 级联重置：省变→清市区，市变→清区
    if (patch.province !== undefined && patch.province !== v.province) {
      next.city = ''
      next.district = ''
    }
    if (patch.city !== undefined && patch.city !== v.city) {
      next.district = ''
    }
    onChange(next)
  }

  const selectClass = `flex-1 min-w-0 appearance-none rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
    error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
  }`

  return (
    <div>
      <div className="flex flex-col gap-2.5 sm:flex-row">
        {levels.includes('province') && (
          <select
            value={v.province}
            onChange={(e) => update({ province: e.target.value })}
            className={selectClass}
          >
            <option value="">省/市</option>
            {provinces.map((p: AddressProvince) => (
              <option key={p.name} value={p.name}>{p.name}</option>
            ))}
          </select>
        )}
        {levels.includes('city') && (
          <select
            value={v.city}
            onChange={(e) => update({ city: e.target.value })}
            disabled={!v.province}
            className={selectClass}
          >
            <option value="">市/区</option>
            {cities.map((c: AddressCity) => (
              <option key={c.name} value={c.name}>{c.name}</option>
            ))}
          </select>
        )}
        {levels.includes('district') && (
          <select
            value={v.district}
            onChange={(e) => update({ district: e.target.value })}
            disabled={!v.city}
            className={selectClass}
          >
            <option value="">区/县</option>
            {districts.map((d: AddressDistrict) => (
              <option key={d.name} value={d.name}>{d.name}</option>
            ))}
          </select>
        )}
      </div>
      {levels.includes('street') && (
        <input
          type="text"
          value={v.street}
          onChange={(e) => update({ street: e.target.value })}
          placeholder="街道/详细地址（选填）"
          className={`mt-2.5 w-full rounded-[10px] border bg-[var(--bg-input)] px-3.5 py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${
            error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
          }`}
        />
      )}
function MoneyField({ field, value, onChange, error }: {
  field: FormField; value: string; onChange: (v: string) => void; error?: string
}) {
  const config = field.config || {}
  const currency = config.currency || 'CNY'
  const precision = config.precision ?? 2
  const showSymbol = config.symbol !== false
  const symbol = CURRENCY_SYMBOLS[currency] || '¥'
  const [displayValue, setDisplayValue] = useState(value || '')
  const [isFocused, setIsFocused] = useState(false)

  // 格式化为千分位显示
  const formatNumber = (raw: string): string => {
    if (!raw) return ''
    // 只保留数字和小数点
    const cleaned = raw.replace(/[^0-9.]/g, '')
    const parts = cleaned.split('.')
    // 整数部分加千分位
    parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',')
    // 限制小数位数
    if (parts.length > 1) {
      parts[1] = parts[1].slice(0, precision)
    }
    return parts.join('.')
  }

  // 还原为纯数字（提交给后端）
  const toRawNumber = (formatted: string): string => {
    return formatted.replace(/,/g, '')
  }

  // 同步外部 value
  useEffect(() => {
    if (!isFocused) {
      setDisplayValue(formatNumber(value || ''))
    }
  }, [value, isFocused, precision])

  const handleChange = (raw: string) => {
    // 允许输入：数字、小数点、且最多一个小数点
    const cleaned = raw.replace(/[^0-9.]/g, '').replace(/(\..*)\./g, '$1')
    const formatted = formatNumber(cleaned)
    setDisplayValue(formatted)
    // 将纯数字传给父组件
    const numStr = toRawNumber(formatted)
    onChange(numStr)
  }

  const handleFocus = () => {
    setIsFocused(true)
  }

  const handleBlur = () => {
    setIsFocused(false)
    // 失焦时格式化显示
    setDisplayValue(formatNumber(toRawNumber(displayValue)))
  }

  return (
    <div>
      <div className="relative">
        {showSymbol && (
          <span className="absolute left-3.5 top-1/2 -translate-y-1/2 text-[14px] text-[var(--text-3)] pointer-events-none select-none">
            {symbol}
          </span>
        )}
        <input
          type="text"
          inputMode="decimal"
          value={displayValue}
          onChange={(e) => handleChange(e.target.value)}
          onFocus={handleFocus}
          onBlur={handleBlur}
          placeholder={`0${precision > 0 ? '.' + '0'.repeat(precision) : ''}`}
          className={`w-full rounded-[10px] border bg-[var(--bg-input)] py-2.5 text-[14px] text-[var(--text)] outline-none transition-all duration-150 placeholder:text-[var(--text-3)] focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] focus:ring-2 focus:ring-[color-mix(in_srgb,var(--accent)_20%,transparent)] ${showSymbol ? 'pl-8 pr-3.5' : 'px-3.5'} ${
            error ? 'border-[var(--danger)]' : 'border-[var(--border)]'
          }`}
        />
      </div>
      {error && <p className="mt-1.5 text-[12px] text-[var(--danger)]">{error}</p>}
    </div>
  )
}

/* ── 字段路由：type → 组件 ── */

function FieldRenderer({ field, value, onChange, error }: {
  field: FormField
  value: any
  onChange: (v: any) => void
  error?: string
}) {
  switch (field.type) {
    case 'text':
      return <TextField field={field} value={value ?? ''} onChange={onChange} error={error} />
    case 'textarea':
      return <TextareaField field={field} value={value ?? ''} onChange={onChange} error={error} />
    case 'number':
      return <NumberField field={field} value={value ?? ''} onChange={onChange} error={error} />
    case 'date':
      return <DateField field={field} value={value ?? ''} onChange={onChange} error={error} />
    case 'select':
      return <SelectField field={field} value={value ?? ''} onChange={onChange} error={error} />
    case 'multiselect':
      return <MultiselectField field={field} value={value ?? []} onChange={onChange} error={error} />
    case 'radio':
      return <RadioField field={field} value={value ?? ''} onChange={onChange} error={error} />
    case 'checkbox':
      return <CheckboxField field={field} value={value ?? []} onChange={onChange} error={error} />
    case 'email':
      return <EmailField field={field} value={value ?? ''} onChange={onChange} error={error} />
    case 'rating':
      return <RatingField field={field} value={value ?? 0} onChange={onChange} error={error} />
    case 'phone':
      return <PhoneField field={field} value={value ?? ''} onChange={onChange} error={error} />
    case 'url':
      return <UrlField field={field} value={value ?? ''} onChange={onChange} error={error} />
    case 'id_card':
      return <IdCardField field={field} value={value ?? ''} onChange={onChange} error={error} />
    case 'address':
      return <AddressField field={field} value={value ?? { province: '', city: '', district: '', street: '' }} onChange={onChange} error={error} />
    case 'signature':
      return <SignatureField field={field} value={value ?? ''} onChange={onChange} error={error} />
    case 'money':
      return <MoneyField field={field} value={value ?? ''} onChange={onChange} error={error} />
    default:
      return <TextField field={field} value={value ?? ''} onChange={onChange} error={error} />
  }
}

/* ── 校验 ── */

function validate(fields: FormField[], answers: Record<string, any>): FieldErrors {
  const errors: FieldErrors = {}
  for (const f of fields) {
    if (f.visible === false) continue
    if (f.type === 'section') continue // section 不需要校验
    const v = answers[f.id]
    const cfg = f.config || {}
    // 必填
    if (f.required) {
      if (f.type === 'address') {
        const addr = v as AddressValue | undefined
        const levels: string[] = cfg.levels || ['province', 'city', 'district', 'street']
        if (!addr || typeof addr !== 'object') {
          errors[f.id] = '此项为必填'
          continue
        }
        const requiredLevels = ['province', 'city', 'district']
        for (const lvl of levels) {
          if (requiredLevels.includes(lvl) && !(addr as unknown as Record<string, string>)[lvl]?.trim()) {
            const lvlLabels: Record<string, string> = { province: '省/市', city: '市/区', district: '区/县' }
            const lvlLabel = lvlLabels[lvl] || lvl
            errors[f.id] = `${lvlLabel}为必填`
            break
          }
        }
        if (errors[f.id]) continue
      } else if (v === undefined || v === null || v === '' || (Array.isArray(v) && v.length === 0) || v === 0) {
        errors[f.id] = '此项为必填'
        continue
      }
    }
    // 空值跳过后续校验
    if (v === undefined || v === null || v === '') continue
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
        const phoneFmt = cfg.format ?? 'cn'
        if (phoneFmt === 'cn') {
          const digits = s.replace(/[\s\-+]/g, '')
          if (!/^(86)?1[3-9]\d{9}$/.test(digits) && !/^0\d{2,3}\d{7,8}$/.test(digits)) {
            errors[f.id] = '手机号格式不正确'
          }
        } else {
          const digits = s.replace(/[\s\-+()]/g, '')
          if (!/^\d{8,15}$/.test(digits)) {
            errors[f.id] = '电话格式不正确'
          }
        }
        break
      }
      case 'url': {
        const s = String(v)
        const schemes = cfg.schemes ?? ['http', 'https']
        const pattern = schemes.map((sc: string) => sc.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')
        if (!new RegExp(`^(${pattern})://[^\\s]+$`).test(s)) {
          errors[f.id] = '请输入有效 URL'
        }
        break
      }
      case 'id_card': {
        const raw = String(v).replace(/[\s\-]/g, '')
        if (raw.length !== 18 || !/^[0-9Xx]{17}[\dXx]$/.test(raw)) {
          errors[f.id] = '身份证号必须是 18 位'
        } else {
          const weights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
          const checkChars = '10X98765432'
          let total = 0
          for (let i = 0; i < 17; i++) total += parseInt(raw[i]) * weights[i]
          const expected = checkChars[total % 11]
          if (raw[17].toUpperCase() !== expected) {
            errors[f.id] = '身份证校验位不正确'
          }
        }
      case 'signature': {
        const s = String(v)
        if (!s.startsWith('data:image/')) errors[f.id] = '请完成签名'
        break
      }
      case 'money': {
        const raw = String(v).replace(/,/g, '')
        const n = Number(raw)
        if (Number.isNaN(n)) {
          errors[f.id] = '请输入有效金额'
        } else {
          if (cfg.min !== undefined && n < Number(cfg.min)) errors[f.id] = `最小值为 ${cfg.min}`
          else if (cfg.max !== undefined && n > Number(cfg.max)) errors[f.id] = `最大值为 ${cfg.max}`
        }
        break
      }
    }
  }
  return errors
}

/* ── Spinner ── */

function Spinner() {
  return (
    <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
  )
}

/* ── 分页逻辑：按 section 字段拆分页面 ── */

interface FormPage {
  title: string
  fields: FormField[]
}

function splitIntoPages(fields: FormField[]): FormPage[] {
  const pages: FormPage[] = []
  let currentFields: FormField[] = []

  for (const field of fields) {
    if (field.type === 'section') {
      // section 前的内容为一页
      if (currentFields.length > 0) {
        pages.push({ title: '', fields: currentFields })
      }
      // section 自身开启新页
      currentFields = []
    } else {
      currentFields.push(field)
    }
  }

  // 最后一页
  if (currentFields.length > 0) {
    pages.push({ title: '', fields: currentFields })
  }

  // 如果没有任何 section，整个表单为一页
  if (pages.length === 0) {
    pages.push({ title: '', fields: fields.filter(f => f.type !== 'section') })
  }

  return pages
}

/* ── 主组件 ── */

export default function FormFillPage() {
  const { token } = useParams<{ token: string }>()

  const [formDef, setFormDef] = useState<FormDefinition | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [answers, setAnswers] = useState<Record<string, any>>({})
  const [errors, setErrors] = useState<FieldErrors>({})
  const [submitting, setSubmitting] = useState(false)
  const [submitted, setSubmitted] = useState(false)
  const [submitError, setSubmitError] = useState('')
  const [currentPage, setCurrentPage] = useState(0)

  // 加载表单定义
  useEffect(() => {
    if (!token) return
    let cancelled = false
    const load = async () => {
      setLoading(true)
      setError('')
      try {
        const res = await fetch(`${getApiBase()}/form/${token}`)
        if (!res.ok) {
          if (res.status === 410) throw new Error('此表单已关闭或已过期')
          if (res.status === 404) throw new Error('表单链接无效或已过期')
          throw new Error(res.statusText)
        }
        const data = await res.json()
        if (!cancelled) {
          setFormDef(data)
          // 初始化答案
          const init: Record<string, any> = {}
          for (const f of data.fields ?? []) {
            if (f.type === 'multiselect' || f.type === 'checkbox') init[f.id] = []
            else if (f.type === 'rating') init[f.id] = 0
            else if (f.type === 'address') init[f.id] = { province: '', city: '', district: '', street: '' }
            else init[f.id] = ''
          }
          setAnswers(init)
        }
      } catch (err: any) {
        if (!cancelled) setError(err.message || '加载失败')
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    load()
    return () => { cancelled = true }
  }, [token])

  // 分页计算
  const pages = useMemo(() => {
    const allFields = (formDef?.fields ?? []).filter(f => f.visible !== false)
    return splitIntoPages(allFields)
  }, [formDef])

  const totalPages = pages.length
  const isMultiPage = totalPages > 1

  const updateAnswer = useCallback((fieldId: string, value: any) => {
    setAnswers((prev) => ({ ...prev, [fieldId]: value }))
    // 清除该字段的错误
    setErrors((prev) => {
      if (prev[fieldId]) {
        const next = { ...prev }
        delete next[fieldId]
        return next
      }
      return prev
    })
  }, [])

  // 可见字段：手动隐藏(visible=false) + 条件逻辑评估
  const visibleFields = useMemo(() => {
    return (formDef?.fields ?? []).filter((f) => {
      if (f.visible === false) return false
      return evaluateConditions(f, answers)
    })
  }, [formDef, answers])

  // 校验当前页的字段
  const validateCurrentPage = useCallback((): boolean => {
    if (!isMultiPage) return true
    const pageFields = pages[currentPage]?.fields ?? []
    const pageErrors = validate(pageFields, answers)
    setErrors(pageErrors)
    return Object.keys(pageErrors).length === 0
  }, [isMultiPage, pages, currentPage, answers])

  // 下一页
  const goNext = useCallback(() => {
    if (!validateCurrentPage()) {
      // 滚动到第一个错误字段
      const pageFields = pages[currentPage]?.fields ?? []
      const firstErrId = pageFields.find(f => errors[f.id])?.id
      const el = document.getElementById(`field-${firstErrId}`)
      el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
      return
    }
    if (currentPage < totalPages - 1) {
      setCurrentPage(prev => prev + 1)
      window.scrollTo({ top: 0, behavior: 'smooth' })
    }
  }, [validateCurrentPage, pages, currentPage, errors, totalPages])

  // 上一页
  const goPrev = useCallback(() => {
    if (currentPage > 0) {
      setCurrentPage(prev => prev - 1)
      window.scrollTo({ top: 0, behavior: 'smooth' })
    }
  }, [currentPage])

  const handleSubmit = useCallback(async () => {
    if (!formDef || !token) return
    // 校验所有页
    const allFields = (formDef.fields ?? []).filter(f => f.visible !== false && f.type !== 'section')
    const errs = validate(allFields, answers)
    setErrors(errs)
    if (Object.keys(errs).length > 0) {
      // 找到第一个错误所在的页
      const firstErrField = allFields.find(f => errs[f.id])
      if (firstErrField && isMultiPage) {
        for (let i = 0; i < pages.length; i++) {
          if (pages[i].fields.some(f => f.id === firstErrField.id)) {
            setCurrentPage(i)
            break
          }
        }
      }
      const firstErrId = Object.keys(errs)[0]
      const el = document.getElementById(`field-${firstErrId}`)
      el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
      return
    }

    setSubmitting(true)
    setSubmitError('')
    try {
      // 只提交可见字段的答案
      const visibleIds = new Set(visibleFields.map((f) => f.id))
      const visibleAnswers: Record<string, any> = {}
      for (const [k, v] of Object.entries(answers)) {
        if (visibleIds.has(k)) visibleAnswers[k] = v
      }
      const res = await fetch(`${getApiBase()}/form/${token}/responses`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ answers: visibleAnswers }),
      })
      if (!res.ok) {
        let detail = res.statusText
        try {
          const j = await res.json()
          detail = j.detail || j.message || detail
        } catch { /* ignore */ }
        if (res.status === 410) throw new Error('此表单已关闭')
        if (res.status === 429) throw new Error('提交过于频繁，请稍后再试')
        throw new Error(detail)
      }
      setSubmitted(true)
    } catch (err: any) {
      setSubmitError(err.message || '提交失败，请稍后重试')
    } finally {
      setSubmitting(false)
    }
  }, [formDef, token, answers, isMultiPage, pages])

  /* ── 渲染 ── */

  // 加载中
  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--bg0)]">
        <div className="flex flex-col items-center gap-3">
          <Spinner />
          <span className="text-[13px] text-[var(--text-3)]">加载表单中…</span>
        </div>
      </div>
    )
  }

  // 加载失败
  if (error) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--bg0)]">
        <div className="mx-4 w-full max-w-md rounded-2xl border border-[var(--border)] bg-[var(--bg1)] p-8 text-center shadow-2xl">
          <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-full bg-[var(--danger-soft)]">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none" aria-hidden>
              <circle cx="12" cy="12" r="10" stroke="var(--danger)" strokeWidth="2" />
              <path d="M15 9l-6 6M9 9l6 6" stroke="var(--danger)" strokeWidth="2" strokeLinecap="round" />
            </svg>
          </div>
          <h2 className="mb-2 text-[16px] font-semibold text-[var(--text)]">无法加载表单</h2>
          <p className="text-[13px] text-[var(--text-3)]">{error}</p>
        </div>
      </div>
    )
  }

  // 提交成功
  if (submitted) {
    const successMsg = formDef?.layout?.success_message || '感谢您的填写！'
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--bg0)]">
        <div className="mx-4 w-full max-w-md rounded-2xl border border-[var(--border)] bg-[var(--bg1)] p-8 text-center shadow-2xl">
          <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-full bg-[var(--ok-soft)]">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none" aria-hidden>
              <circle cx="12" cy="12" r="10" stroke="var(--ok)" strokeWidth="2" />
              <path d="M8 12.5l2.5 2.5L16 9.5" stroke="var(--ok)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <h2 className="mb-2 text-[16px] font-semibold text-[var(--text)]">提交成功</h2>
          <p className="text-[13px] text-[var(--text-3)]">{successMsg}</p>
        </div>
      </div>
    )
  }

  // 正常表单
  const title = formDef?.title || '表单'
  const description = formDef?.description || ''
  const submitText = formDef?.layout?.submit_text || '提交'
  const isLastPage = currentPage === totalPages - 1
  const currentFields = isMultiPage ? (pages[currentPage]?.fields ?? []) : (formDef?.fields ?? []).filter(f => f.visible !== false)

  return (
    <div className="flex min-h-screen flex-col bg-[var(--bg0)]">
      {/* 顶部品牌条 */}
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-[var(--border)] bg-[var(--bg1)]/90 px-4 backdrop-blur">
        <Logo />
        <span className="text-[14px] font-bold tracking-wide text-[var(--text)]">
          DataSail <span className="font-normal text-[var(--text-3)]">数帆</span>
        </span>
      </header>

      {/* 表单主体 */}
      <main className="flex flex-1 justify-center px-4 py-8 sm:px-6">
        <div className="w-full max-w-2xl">
          {/* 表单标题卡 */}
          <div className="mb-6 rounded-2xl border border-[var(--border)] bg-[var(--bg1)] p-6 shadow-xl">
            <h1 className="mb-2 text-[20px] font-bold text-[var(--text)]">{title}</h1>
            {description && (
              <p className="text-[13px] leading-relaxed text-[var(--text-3)]">{description}</p>
            )}
          </div>

          {/* 进度条（仅多页时显示） */}
          {isMultiPage && <ProgressBar current={currentPage} total={totalPages} />}

          {/* 字段列表 */}
          <div className="flex flex-col gap-5">
            {currentFields.map((field) => (
              <div
                key={field.id}
                id={`field-${field.id}`}
                className="rounded-2xl border border-[var(--border)] bg-[var(--bg1)] p-5 shadow-sm transition-all duration-150 hover:shadow-md"
              >
                <label className="mb-3 flex items-baseline gap-1.5 text-[14px] font-medium text-[var(--text)]">
                  {field.label}
                  {field.required && <span className="text-[var(--danger)]">*</span>}
                </label>
                <FieldRenderer
                  field={field}
                  value={answers[field.id]}
                  onChange={(v) => updateAnswer(field.id, v)}
                  error={errors[field.id]}
                />
              </div>
            ))}
          </div>

          {/* 导航按钮 */}
          <div className="mt-8 flex flex-col items-center gap-3">
            {submitError && (
              <div className="w-full rounded-xl border border-[var(--danger)] bg-[var(--danger-soft)] px-4 py-3 text-[13px] text-[var(--danger)]">
                {submitError}
              </div>
            )}

            {isMultiPage ? (
              <div className="flex w-full items-center justify-between gap-4">
                {/* 上一步 */}
                <button
                  type="button"
                  onClick={goPrev}
                  disabled={currentPage === 0}
                  className="flex items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--bg1)] px-6 py-3 text-[14px] font-medium text-[var(--text-2)] transition-all duration-150 hover:border-[var(--border-strong)] hover:text-[var(--text)] active:scale-[0.98] disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
                    <path d="M15 18l-6-6 6-6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  上一步
                </button>

                {/* 下一步 / 提交 */}
                {isLastPage ? (
                  <button
                    type="button"
                    onClick={handleSubmit}
                    disabled={submitting}
                    className="flex items-center gap-2 rounded-xl bg-[var(--accent)] px-6 py-3 text-[14px] font-semibold text-white shadow-[0_4px_16px_rgba(59,130,246,0.35)] transition-all duration-150 hover:bg-[var(--accent-hover)] hover:shadow-[0_6px_24px_rgba(59,130,246,0.45)] active:scale-[0.98] disabled:opacity-60 disabled:cursor-not-allowed"
                  >
                    {submitting ? <Spinner /> : submitText}
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={goNext}
                    className="flex items-center gap-2 rounded-xl bg-[var(--accent)] px-6 py-3 text-[14px] font-semibold text-white shadow-[0_4px_16px_rgba(59,130,246,0.35)] transition-all duration-150 hover:bg-[var(--accent-hover)] hover:shadow-[0_6px_24px_rgba(59,130,246,0.45)] active:scale-[0.98]"
                  >
                    下一步
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
                      <path d="M9 18l6-6-6-6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </button>
                )}
              </div>
            ) : (
              /* 单页模式：直接提交按钮 */
              <button
                type="button"
                onClick={handleSubmit}
                disabled={submitting}
                className="w-full rounded-xl bg-[var(--accent)] px-6 py-3 text-[15px] font-semibold text-white shadow-[0_4px_16px_rgba(59,130,246,0.35)] transition-all duration-150 hover:bg-[var(--accent-hover)] hover:shadow-[0_6px_24px_rgba(59,130,246,0.45)] active:scale-[0.98] disabled:opacity-60 disabled:cursor-not-allowed sm:w-auto sm:px-12"
              >
                {submitting ? <Spinner /> : submitText}
              </button>
            )}
          </div>

          {/* 底部留白（手机端安全区） */}
          <div className="h-8 sm:h-12" />
        </div>
      </main>
    </div>
  )
}
