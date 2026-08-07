// 现代化 UI 控件库：自定义下拉 / 多选 / 菜单 / 模态框 / 分段控件
// 替换原生 <select>/<option>/confirm 等「古老」控件，风格与深色主题统一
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
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
        className={`flex w-full items-center justify-between gap-2 rounded-md border border-[#333338] bg-[#2b2b31] px-2.5 py-1.5 text-left text-[13px] text-[#e4e4e7] transition-colors hover:border-[#4a4a52] disabled:opacity-50 ${
          mono ? 'font-mono text-xs' : ''
        } ${open ? '!border-[#3b82f6]' : ''}`}
      >
        <span className={`truncate ${current === undefined ? 'text-[#6f6f78]' : ''}`}>
          {current !== undefined ? (optionLabels?.[String(current)] ?? String(current)) : placeholder}
        </span>
        <svg width="10" height="10" viewBox="0 0 10 10" fill="none" className={`shrink-0 text-[#6f6f78] transition-transform ${open ? 'rotate-180' : ''}`}>
          <path d="M2 3.5L5 6.5L8 3.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      {open && (
        <div className="absolute left-0 right-0 z-50 mt-1 overflow-hidden rounded-md border border-[#3a3a41] bg-[#232327] shadow-xl shadow-black/40">
          {searchable && options.length > 7 && (
            <div className="border-b border-[#333338] p-1.5">
              <input
                autoFocus
                className="w-full rounded border border-[#333338] bg-[#1c1c1f] px-2 py-1 text-xs text-[#e4e4e7] outline-none focus:border-[#3b82f6]"
                placeholder="搜索…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>
          )}
          <div className="max-h-56 overflow-y-auto p-1">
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
                  className={`flex w-full items-center justify-between gap-2 rounded px-2 py-1.5 text-left text-[13px] transition-colors ${
                    active ? 'bg-[#3b82f6]/15 text-[#93c5fd]' : 'text-[#d4d4d8] hover:bg-[#2b2b30]'
                  } ${mono ? 'font-mono text-xs' : ''}`}
                >
                  <span className="truncate">{label}</span>
                  {active && (
                    <svg width="12" height="12" viewBox="0 0 12 12" fill="none" className="shrink-0 text-[#3b82f6]">
                      <path d="M2.5 6.5L5 9L9.5 3.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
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

/* ---------- 多选 MultiSelect（带勾选框） ---------- */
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
        onClick={() => setOpen((v) => !v)}
        className={`flex min-h-[30px] w-full flex-wrap items-center gap-1 rounded-md border border-[#333338] bg-[#2b2b31] px-1.5 py-1 text-left transition-colors hover:border-[#4a4a52] ${open ? '!border-[#3b82f6]' : ''}`}
      >
        {value.length === 0 && <span className="px-1 text-[13px] text-[#6f6f78]">{placeholder}</span>}
        {value.map((v) => (
          <span key={String(v)} className="flex items-center gap-1 rounded bg-[#3b82f6]/15 px-1.5 py-0.5 text-[11px] text-[#93c5fd]">
            {optionLabels?.[String(v)] ?? String(v)}
            <button type="button" onClick={(e) => { e.stopPropagation(); toggle(v) }} className="text-[#93c5fd]/70 hover:text-[#93c5fd]" title="移除">
              <svg width="8" height="8" viewBox="0 0 8 8" fill="none">
                <path d="M2 2L6 6M6 2L2 6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
            </button>
          </span>
        ))}
        <svg width="10" height="10" viewBox="0 0 10 10" fill="none" className={`ml-auto shrink-0 text-[#6f6f78] transition-transform ${open ? 'rotate-180' : ''}`}>
          <path d="M2 3.5L5 6.5L8 3.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      {open && (
        <div className="absolute left-0 right-0 z-50 mt-1 overflow-hidden rounded-md border border-[#3a3a41] bg-[#232327] shadow-xl shadow-black/40">
          <div className="border-b border-[#333338] p-1.5">
            <input
              autoFocus
              className="w-full rounded border border-[#333338] bg-[#1c1c1f] px-2 py-1 text-xs text-[#e4e4e7] outline-none focus:border-[#3b82f6]"
              placeholder="搜索…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <div className="max-h-56 overflow-y-auto p-1">
            {filtered.length === 0 && <div className="px-2 py-3 text-center text-xs text-[#6f6f78]">无匹配项</div>}
            {filtered.map((o) => {
              const checked = value.some((v) => String(v) === String(o))
              return (
                <button
                  key={String(o)}
                  type="button"
                  onClick={() => toggle(o)}
                  className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-[13px] text-[#d4d4d8] transition-colors hover:bg-[#2b2b30]"
                >
                  <span className={`flex h-3.5 w-3.5 items-center justify-center rounded border transition-colors ${checked ? 'border-[#3b82f6] bg-[#3b82f6]' : 'border-[#4a4a52] bg-transparent'}`}>
                    {checked && (
                      <svg width="9" height="9" viewBox="0 0 9 9" fill="none">
                        <path d="M2 4.5L3.8 6.5L7 2.5" stroke="white" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    )}
                  </span>
                  {optionLabels?.[String(o)] ?? String(o)}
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
        onClick={(e) => {
          e.stopPropagation()
          setOpen((v) => !v)
        }}
        className="flex h-6 w-6 items-center justify-center rounded-md text-[#6f6f78] transition-colors hover:bg-[#2b2b30] hover:text-[#e4e4e7]"
        title="更多操作"
      >
        <svg width="14" height="14" viewBox="0 0 14 14" fill="currentColor">
          <circle cx="7" cy="2.8" r="1.3" />
          <circle cx="7" cy="7" r="1.3" />
          <circle cx="7" cy="11.2" r="1.3" />
        </svg>
      </button>
      {open && (
        <div
          className={`absolute top-full z-50 mt-1 overflow-hidden rounded-md border border-[#3a3a41] bg-[#232327] py-1 shadow-xl shadow-black/40 ${align === 'right' ? 'right-0' : 'left-0'}`}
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
              className={`flex w-full items-center gap-2 px-3 py-1.5 text-left text-[13px] transition-colors disabled:opacity-40 ${
                it.danger ? 'text-[#f87171] hover:bg-[#ef4444]/10' : 'text-[#d4d4d8] hover:bg-[#2b2b30]'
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
    <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/60 p-4 backdrop-blur-[2px]" onMouseDown={onClose}>
      <div
        className="flex max-h-[85vh] flex-col overflow-hidden rounded-lg border border-[#3a3a41] bg-[#1c1c1f] shadow-2xl shadow-black/50"
        style={{ width }}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-[#333338] px-4 py-3">
          <div className="text-[14px] font-semibold text-[#e4e4e7]">{title}</div>
          <button onClick={onClose} className="rounded p-1 text-[#6f6f78] hover:bg-[#2b2b30] hover:text-[#e4e4e7]" title="关闭">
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
  onConfirm,
  onClose,
}: {
  title: string
  message: string
  confirmText?: string
  danger?: boolean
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
          <button onClick={onClose} className="rounded-md border border-[#333338] bg-[#232327] px-3 py-1.5 text-[13px] text-[#d4d4d8] hover:bg-[#2b2b30]">
            取消
          </button>
          <button
            onClick={() => {
              onConfirm()
              onClose()
            }}
            className={`rounded-md px-3 py-1.5 text-[13px] font-medium text-white transition-colors ${
              danger ? 'bg-[#ef4444] hover:bg-[#dc2626]' : 'bg-[#3b82f6] hover:bg-[#2563eb]'
            }`}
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
    <div className="flex items-center gap-0.5 whitespace-nowrap rounded-md border border-[#333338] bg-[#1c1c1f] p-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          onClick={() => onChange(o.value)}
          className={`rounded px-2.5 py-1 text-[12px] font-medium whitespace-nowrap transition-colors ${
            value === o.value ? 'bg-[#3b82f6]/20 text-[#93c5fd]' : 'text-[#6f6f78] hover:text-[#a1a1aa]'
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}
