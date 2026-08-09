// 现代化 UI 控件库：自定义下拉 / 多选 / 菜单 / 模态框 / 分段控件 / 开关
// 全站唯一控件来源：不再出现任何原生 <select>/<option>/<input type=checkbox>
// 风格：深色 + 毛玻璃面板 + 微动效（ds-pop 弹出 / ds-check 勾选 / ds-modal-in 入场）
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'

/* ---------- 点击外部关闭 ---------- */
function useClickOutside(onClose: () => void) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose()
    }
    const esc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    document.addEventListener('mousedown', handler)
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('mousedown', handler)
      document.removeEventListener('keydown', esc)
    }
  }, [onClose])
  return ref
}

const PANEL_CLS =
  'absolute left-0 right-0 z-50 mt-1.5 overflow-hidden rounded-lg border border-[#3a3a41] bg-[#1e1e22]/95 shadow-[0_16px_48px_rgba(0,0,0,.6),0_2px_8px_rgba(0,0,0,.4)] backdrop-blur-md ds-pop'
const TRIGGER_CLS =
  'flex w-full items-center justify-between gap-2 rounded-lg border border-[#333338] bg-[#2b2b31] px-2.5 py-1.5 text-left text-[13px] text-[#e4e4e7] transition-all hover:border-[#4a4a52] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#3b82f6]/40 disabled:opacity-50'

function Chevron({ open }: { open: boolean }) {
  return (
    <svg
      width="10"
      height="10"
      viewBox="0 0 10 10"
      fill="none"
      className={`shrink-0 text-[#6f6f78] transition-transform duration-200 ${open ? 'rotate-180' : ''}`}
    >
      <path d="M2 3.5L5 6.5L8 3.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

function CheckDot({ active }: { active: boolean }) {
  // 现代「圆点勾选」：选中时填充色圆 + 白色对勾（带弹入动效）
  return (
    <span
      className={`flex h-[16px] w-[16px] shrink-0 items-center justify-center rounded-full border transition-all duration-150 ${
        active ? 'border-[#3b82f6] bg-[#3b82f6] shadow-[0_0_8px_rgba(59,130,246,.45)]' : 'border-[#4a4a52] bg-transparent'
      }`}
    >
      {active && (
        <svg width="9" height="9" viewBox="0 0 9 9" fill="none" className="ds-check text-white">
          <path d="M2 4.6L3.7 6.4L7 2.6" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      )}
    </span>
  )
}

/* ---------- 下拉选择 Select ---------- */
export function Select({
  value,
  options,
  onChange,
  optionLabels,
  placeholder = '选择…',
  searchable = true,
  mono,
  disabled,
}: {
  value: any
  options: (string | number)[]
  onChange: (v: any) => void
  optionLabels?: Record<string, string>
  placeholder?: string
  searchable?: boolean
  mono?: boolean
  disabled?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const ref = useClickOutside(() => setOpen(false))
  const current = options.find((o) => String(o) === String(value))
  const filtered = options.filter((o) => {
    const label = optionLabels?.[String(o)] ?? String(o)
    return label.toLowerCase().includes(query.toLowerCase())
  })

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        data-testid="ds-select"
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
        className={`${TRIGGER_CLS} ${open ? '!border-[#3b82f6]/60' : ''} ${mono ? 'font-mono text-xs' : ''}`}
      >
        <span className={`truncate ${current === undefined ? 'text-[#6f6f78]' : ''}`}>
          {current !== undefined ? (optionLabels?.[String(current)] ?? String(current)) : placeholder}
        </span>
        <Chevron open={open} />
      </button>
      {open && (
        <div className={PANEL_CLS}>
          {searchable && options.length > 7 && (
            <div className="border-b border-[#333338] p-2">
              <input
                autoFocus
                className="w-full rounded-lg border border-[#333338] bg-[#161618] px-2.5 py-1.5 text-xs text-[#e4e4e7] outline-none transition-colors focus:border-[#3b82f6]/70"
                placeholder="搜索…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>
          )}
          <div className="max-h-64 overflow-y-auto p-1.5">
            {filtered.length === 0 && <div className="px-2 py-3 text-center text-xs text-[#6f6f78]">无匹配项</div>}
            {filtered.map((o) => {
              const label = optionLabels?.[String(o)] ?? String(o)
              const active = String(o) === String(value)
              return (
                <button
                  key={String(o)}
                  type="button"
                  onClick={() => {
                    onChange(o)
                    setOpen(false)
                    setQuery('')
                  }}
                  className={`flex w-full items-center justify-between gap-2 rounded-md px-2.5 py-2 text-left text-[13px] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#3b82f6]/40 ${
                    active ? 'bg-[#3b82f6]/15 text-[#93c5fd]' : 'text-[#d4d4d8] hover:bg-white/[0.05]'
                  } ${mono ? 'font-mono text-xs' : ''}`}
                >
                  <span className="truncate">{label}</span>
                  {active && (
                    <svg width="13" height="13" viewBox="0 0 13 13" fill="none" className="ds-check shrink-0 text-[#3b82f6]">
                      <path d="M2.8 6.8L5.2 9.2L10.2 3.8" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  )}
                </button>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}

/* ---------- 多选 MultiSelect（圆点勾选 + 已选胶囊） ---------- */
export function MultiSelect({
  value,
  options,
  onChange,
  optionLabels,
  placeholder = '选择…',
}: {
  value: (string | number)[]
  options: (string | number)[]
  onChange: (v: (string | number)[]) => void
  optionLabels?: Record<string, string>
  placeholder?: string
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const ref = useClickOutside(() => setOpen(false))
  const filtered = options.filter((o) => {
    const label = optionLabels?.[String(o)] ?? String(o)
    return label.toLowerCase().includes(query.toLowerCase())
  })
  const toggle = (o: string | number) => {
    const has = value.some((v) => String(v) === String(o))
    onChange(has ? value.filter((v) => String(v) !== String(o)) : [...value, o])
  }

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        data-testid="ds-multiselect"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className={`flex min-h-[32px] w-full flex-wrap items-center gap-1.5 rounded-lg border border-[#333338] bg-[#2b2b31] px-2 py-1 text-left transition-all hover:border-[#4a4a52] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#3b82f6]/40 ${open ? '!border-[#3b82f6]/60' : ''}`}
      >
        {value.length === 0 && <span className="px-1 text-[13px] text-[#6f6f78]">{placeholder}</span>}
        {value.map((v) => (
          <span
            key={String(v)}
            className="flex items-center gap-1.5 rounded-full border border-[#3b82f6]/30 bg-[#3b82f6]/10 py-0.5 pl-2 pr-1 text-[11px] text-[#93c5fd]"
          >
            {optionLabels?.[String(v)] ?? String(v)}
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation()
                toggle(v)
              }}
              aria-label={`移除 ${optionLabels?.[String(v)] ?? String(v)}`}
              className="rounded-full p-0.5 text-[#93c5fd]/60 transition-colors hover:bg-[#3b82f6]/20 hover:text-[#93c5fd]"
              title="移除"
            >
              <svg width="7" height="7" viewBox="0 0 8 8" fill="none">
                <path d="M2 2L6 6M6 2L2 6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
            </button>
          </span>
        ))}
        {value.length > 0 && (
          <span className="ml-1 rounded-full bg-[#3a3a41] px-1.5 py-0.5 text-[10px] font-medium text-[#a1a1aa]">{value.length}</span>
        )}
        <Chevron open={open} />
      </button>
      {open && (
        <div className={PANEL_CLS}>
          <div className="flex items-center gap-1.5 border-b border-[#333338] p-2">
            <input
              autoFocus
              className="w-full rounded-lg border border-[#333338] bg-[#161618] px-2.5 py-1.5 text-xs text-[#e4e4e7] outline-none transition-colors focus:border-[#3b82f6]/70"
              placeholder="搜索…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            {value.length > 0 && (
              <button
                type="button"
                onClick={() => onChange([])}
                className="shrink-0 rounded-md px-1.5 py-1 text-[10px] text-[#6f6f78] transition-colors hover:bg-white/[0.05] hover:text-[#e4e4e7]"
              >
                清空
              </button>
            )}
          </div>
          <div className="max-h-64 overflow-y-auto p-1.5">
            {filtered.length === 0 && <div className="px-2 py-3 text-center text-xs text-[#6f6f78]">无匹配项</div>}
            {filtered.map((o) => {
              const checked = value.some((v) => String(v) === String(o))
              return (
                <button
                  key={String(o)}
                  type="button"
                  onClick={() => toggle(o)}
                  className={`flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-[13px] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#3b82f6]/40 ${
                    checked ? 'bg-[#3b82f6]/10 text-[#e4e4e7]' : 'text-[#d4d4d8] hover:bg-white/[0.05]'
                  }`}
                >
                  <CheckDot active={checked} />
                  <span className="truncate">{optionLabels?.[String(o)] ?? String(o)}</span>
                </button>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}

/* ---------- 操作菜单 Menu ---------- */
export function Menu({
  items,
  align = 'right',
  width = 160,
}: {
  items: { key: string; label: string; danger?: boolean; disabled?: boolean; onClick: () => void }[]
  align?: 'left' | 'right'
  width?: number
}) {
  const [open, setOpen] = useState(false)
  const ref = useClickOutside(() => setOpen(false))
  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-label="更多操作"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={(e) => {
          e.stopPropagation()
          setOpen((v) => !v)
        }}
        className="flex h-6 w-6 items-center justify-center rounded-md text-[#6f6f78] transition-colors hover:bg-[#2b2b30] hover:text-[#e4e4e7] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#3b82f6]/40"
        title="更多操作"
        aria-label="更多操作"
      >
        <svg width="14" height="14" viewBox="0 0 14 14" fill="currentColor">
          <circle cx="7" cy="2.8" r="1.3" />
          <circle cx="7" cy="7" r="1.3" />
          <circle cx="7" cy="11.2" r="1.3" />
        </svg>
      </button>
      {open && (
        <div
          className={`absolute top-full z-50 mt-1.5 overflow-hidden rounded-lg border border-[#3a3a41] bg-[#1e1e22]/95 py-1 shadow-[0_16px_48px_rgba(0,0,0,.6),0_2px_8px_rgba(0,0,0,.4)] backdrop-blur-md ds-pop ${align === 'right' ? 'right-0' : 'left-0'}`}
          style={{ width }}
        >
          {items.map((it) => (
            <button
              key={it.key}
              type="button"
              disabled={it.disabled}
              onClick={(e) => {
                e.stopPropagation()
                setOpen(false)
                it.onClick()
              }}
              className={`flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] transition-colors disabled:opacity-40 ${
                it.danger ? 'text-[#f87171] hover:bg-[#ef4444]/10' : 'text-[#d4d4d8] hover:bg-white/[0.05]'
              }`}
            >
              {it.label}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

/* ---------- 模态框 ---------- */
export function Modal({
  title,
  children,
  footer,
  onClose,
  width = 420,
}: {
  title: string
  children: ReactNode
  footer?: ReactNode
  onClose: () => void
  width?: number
}) {
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', esc)
    return () => document.removeEventListener('keydown', esc)
  }, [onClose])
  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/65 p-4 backdrop-blur-sm" onMouseDown={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="ds-modal-in flex max-h-[85vh] flex-col overflow-hidden rounded-xl border border-[#3a3a41] bg-[#1c1c1f] shadow-[0_24px_64px_rgba(0,0,0,.65)]"
        style={{ width }}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-[#333338] px-4 py-3">
          <div className="text-[14px] font-semibold text-[#e4e4e7]">{title}</div>
          <button
            onClick={onClose}
            aria-label="关闭"
            className="rounded-md p-1 text-[#6f6f78] transition-colors hover:bg-[#2b2b30] hover:text-[#e4e4e7] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#3b82f6]/40"
            title="关闭"
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
              <path d="M2 2L10 10M10 2L2 10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        </div>
        <div className="flex-1 overflow-y-auto px-4 py-3">{children}</div>
        {footer && <div className="flex justify-end gap-2 border-t border-[#333338] px-4 py-3">{footer}</div>}
      </div>
    </div>
  )
}

/* ---------- 确认对话框 ---------- */
export function ConfirmDialog({
  title,
  message,
  confirmText = '确认',
  danger = false,
  extraText,
  onExtra,
  onConfirm,
  onClose,
}: {
  title: string
  message: ReactNode
  confirmText?: string
  danger?: boolean
  /** 可选第三按钮（如「保存并离开」），点击后不自动关闭，由调用方自行处理 */
  extraText?: string
  onExtra?: () => void
  onConfirm: () => void
  onClose: () => void
}) {
  return (
    <Modal
      title={title}
      width={380}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className="btn-dialog">
            取消
          </button>
          {extraText && onExtra && (
            <button onClick={() => onExtra()} className="btn-dialog btn-dialog-primary">
              {extraText}
            </button>
          )}
          <button
            onClick={() => {
              onConfirm()
              onClose()
            }}
            className={`btn-dialog ${danger ? 'btn-dialog-danger' : 'btn-dialog-primary'}`}
          >
            {confirmText}
          </button>
        </>
      }
    >
      <div className="text-[13px] leading-relaxed text-[#a1a1aa]">{message}</div>
    </Modal>
  )
}

/* ---------- 全局 Toast（A4：操作反馈闭环——成功/失败都有明确提示，自动消失） ---------- */
import { setToastPush } from '../lib/toast'

type ToastItem = { id: number; kind: 'ok' | 'err'; text: string }

/** 挂载在 App 根部的 Toast 容器：右上角堆叠，4 秒自动消失 */
export function ToastHost() {
  const [items, setItems] = useState<ToastItem[]>([])
  useEffect(() => {
    let seq = 0
    setToastPush((kind, text) => {
      const id = ++seq
      setItems((prev) => [...prev.slice(-3), { id, kind, text }])
      setTimeout(() => setItems((prev) => prev.filter((t) => t.id !== id)), 4000)
    })
    return () => {
      setToastPush(null)
    }
  }, [])
  return (
    <div className="pointer-events-none fixed right-4 top-14 z-[200] flex w-[320px] flex-col gap-2" data-testid="toast-host">
      {items.map((t) => (
        <div
          key={t.id}
          role="status"
          data-testid={`toast-${t.kind}`}
          className={`ds-pop pointer-events-auto flex items-start gap-2 rounded-lg border px-3 py-2.5 text-[12px] leading-snug shadow-[0_12px_40px_rgba(0,0,0,.55)] backdrop-blur-md ${
            t.kind === 'ok'
              ? 'border-[#22c55e]/40 bg-[#14532d]/90 text-[#86efac]'
              : 'border-[#ef4444]/40 bg-[#450a0a]/90 text-[#fca5a5]'
          }`}
        >
          <span className={`mt-0.5 shrink-0 ${t.kind === 'ok' ? 'text-[#22c55e]' : 'text-[#ef4444]'}`}>
            {t.kind === 'ok' ? '✓' : '✕'}
          </span>
          <span className="min-w-0 break-words">{t.text}</span>
        </div>
      ))}
    </div>
  )
}

/* ---------- 分段控件（横向，杜绝竖排文字） ---------- */
export function Segmented<T extends string>({
  value,
  options,
  onChange,
}: {
  value: T
  options: { value: T; label: string }[]
  onChange: (v: T) => void
}) {
  return (
    <div className="flex items-center gap-0.5 whitespace-nowrap rounded-lg border border-[#333338] bg-[#1c1c1f] p-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          className={`rounded-md px-2.5 py-1 text-[12px] font-medium whitespace-nowrap transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#3b82f6]/40 ${
            value === o.value
              ? 'bg-[#3b82f6] text-white shadow-[0_2px_8px_rgba(59,130,246,.35)]'
              : 'text-[#6f6f78] hover:text-[#a1a1aa]'
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

/* ---------- 开关 Toggle（替换所有原生 checkbox） ---------- */
export function Toggle({
  checked,
  onChange,
  title,
}: {
  checked: boolean
  onChange: (v: boolean) => void
  title?: string
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      title={title}
      onClick={(e) => {
        e.stopPropagation()
        onChange(!checked)
      }}
      className={`relative h-[18px] w-[32px] shrink-0 rounded-full transition-colors duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#3b82f6]/40 ${
        checked ? 'bg-[#3b82f6]' : 'bg-[#3a3a41]'
      }`}
    >
      <span
        className={`absolute top-[2px] h-[14px] w-[14px] rounded-full bg-white shadow-sm transition-all duration-200 ${
          checked ? 'left-[16px]' : 'left-[2px]'
        }`}
      />
    </button>
  )
}
