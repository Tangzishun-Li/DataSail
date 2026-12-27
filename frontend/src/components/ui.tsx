// 现代化 UI 控件库：自定义下拉 / 多选 / 菜单 / 模态框 / 分段控件 / 开关
// 全站唯一控件来源：不再出现任何原生 <select>/<option>/<input type=checkbox>
// 风格：深色 + 毛玻璃面板 + 微动效（ds-pop 弹出 / ds-check 勾选 / ds-modal-in 入场）
// 令牌：统一引用 index.css 的 T1 设计变量（--bg-panel / --accent / --border 等），不出现硬编码色值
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

/* ---------- 共享样式 ---------- */
// 下拉面板：毛玻璃 + 高阴影 + 细边框 + 上缘高光 + 弹出动画（150-200ms 入场）
const PANEL_CLS =
  'absolute left-0 right-0 z-50 mt-1.5 overflow-hidden rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_92%,transparent)] shadow-[0_16px_48px_rgba(0,0,0,.6),0_2px_8px_rgba(0,0,0,.4),inset_0_1px_0_rgba(255,255,255,.05)] backdrop-blur-xl ds-pop motion-reduce:animate-none'
// 下拉触发钮：圆角 10px、hover 变边变色、active 按压微缩、focus 光环
const TRIGGER_CLS =
  'flex w-full items-center justify-between gap-2 rounded-[10px] border border-[var(--border)] bg-[var(--bg-input)] px-2.5 py-1.5 text-left text-[13px] text-[var(--text)] transition-all duration-150 hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color-mix(in_srgb,var(--accent)_40%,transparent)] disabled:opacity-50 motion-reduce:transition-none'
// 下拉搜索框
const SEARCH_INPUT_CLS =
  'w-full rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2.5 py-1.5 text-xs text-[var(--text)] outline-none transition-colors focus:border-[color-mix(in_srgb,var(--accent)_70%,transparent)] motion-reduce:transition-none'
// 次级按钮（取消 / 清空等）
const BTN_SECONDARY_CLS =
  'rounded-[10px] border border-[var(--border)] bg-[var(--bg-card)] px-3 py-1.5 text-[13px] text-[var(--text-2)] transition-colors duration-150 hover:bg-[var(--bg-hover)] hover:text-[var(--text)] active:scale-[0.98] motion-reduce:transition-none'
// 主按钮（确认 / 危险确认）
const BTN_PRIMARY_CLS =
  'rounded-[10px] bg-[var(--accent)] px-3 py-1.5 text-[13px] font-medium text-white transition-colors duration-150 hover:bg-[color-mix(in_srgb,var(--accent)_85%,black)] active:scale-[0.98] motion-reduce:transition-none max-md:py-2.5 max-md:text-[15px]'

function Chevron({ open }: { open: boolean }) {
  return (
    <svg
      width="10"
      height="10"
      viewBox="0 0 10 10"
      fill="none"
      className={`shrink-0 text-[var(--text-3)] transition-transform duration-200 ${open ? 'rotate-180' : ''} motion-reduce:transition-none`}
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
        active
          ? 'border-[var(--accent)] bg-[var(--accent)] shadow-[0_0_10px_color-mix(in_srgb,var(--accent)_45%,transparent)]'
          : 'border-[var(--border-strong)] bg-transparent'
      } motion-reduce:transition-none`}
    >
      {active && (
        <svg width="9" height="9" viewBox="0 0 9 9" fill="none" className="ds-check text-white motion-reduce:animate-none">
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
  testid,
}: {
  value: any
  options: (string | number)[]
  onChange: (v: any) => void
  optionLabels?: Record<string, string>
  placeholder?: string
  searchable?: boolean
  mono?: boolean
  disabled?: boolean
  /** E2E 冒烟定位用；缺省 ds-select（历史兼容） */
  testid?: string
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
        data-testid={testid ?? 'ds-select'}
        onClick={() => setOpen((v) => !v)}
        className={`${TRIGGER_CLS} ${open ? 'border-[color-mix(in_srgb,var(--accent)_60%,transparent)]!' : ''} ${mono ? 'font-mono text-xs' : ''}`}
      >
        <span className={`truncate ${current === undefined ? 'text-[var(--text-3)]' : ''}`}>
          {current !== undefined ? (optionLabels?.[String(current)] ?? String(current)) : placeholder}
        </span>
        <Chevron open={open} />
      </button>
      {open && (
        <div className={PANEL_CLS}>
          {searchable && options.length > 7 && (
            <div className="border-b border-[var(--border)] p-2">
              <input
                autoFocus
                className={SEARCH_INPUT_CLS}
                placeholder="搜索…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>
          )}
          <div className="max-h-64 overflow-y-auto p-1.5">
            {filtered.length === 0 && <div className="px-2 py-3 text-center text-xs text-[var(--text-3)]">无匹配项</div>}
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
                  className={`flex w-full items-center justify-between gap-2 rounded-md px-2.5 py-2 text-left text-[13px] transition-colors duration-100 active:bg-[color-mix(in_srgb,white_8%,transparent)] ${
                    active
                      ? 'bg-[color-mix(in_srgb,var(--accent)_15%,transparent)] text-[color-mix(in_srgb,var(--accent)_70%,white)]'
                      : 'text-[color-mix(in_srgb,var(--text)_92%,transparent)] hover:bg-[color-mix(in_srgb,white_5%,transparent)]'
                  } ${mono ? 'font-mono text-xs' : ''}`}
                >
                  <span className="truncate">{label}</span>
                  {active && (
                    <svg
                      width="13"
                      height="13"
                      viewBox="0 0 13 13"
                      fill="none"
                      className="ds-check shrink-0 text-[var(--accent)] motion-reduce:animate-none"
                    >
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
        className={`flex min-h-[32px] w-full flex-wrap items-center gap-1.5 rounded-[10px] border border-[var(--border)] bg-[var(--bg-input)] px-2 py-1 text-left transition-all duration-150 hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color-mix(in_srgb,var(--accent)_40%,transparent)] motion-reduce:transition-none ${
          open ? 'border-[color-mix(in_srgb,var(--accent)_60%,transparent)]!' : ''
        }`}
      >
        {value.length === 0 && <span className="px-1 text-[13px] text-[var(--text-3)]">{placeholder}</span>}
        {value.map((v) => (
          <span
            key={String(v)}
            className="flex items-center gap-1.5 rounded-full border border-[color-mix(in_srgb,var(--accent)_30%,transparent)] bg-[color-mix(in_srgb,var(--accent)_10%,transparent)] py-0.5 pl-2 pr-1 text-[11px] text-[color-mix(in_srgb,var(--accent)_70%,white)]"
          >
            {optionLabels?.[String(v)] ?? String(v)}
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation()
                toggle(v)
              }}
              className="rounded-full p-0.5 text-[color-mix(in_srgb,var(--accent)_60%,white)] transition-colors hover:bg-[color-mix(in_srgb,var(--accent)_20%,transparent)] hover:text-[color-mix(in_srgb,var(--accent)_70%,white)]"
              title="移除"
            >
              <svg width="7" height="7" viewBox="0 0 8 8" fill="none">
                <path d="M2 2L6 6M6 2L2 6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
            </button>
          </span>
        ))}
        {value.length > 0 && (
          <span className="ml-1 rounded-full bg-[color-mix(in_srgb,var(--border)_80%,white)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-2)]">
            {value.length}
          </span>
        )}
        <Chevron open={open} />
      </button>
      {open && (
        <div className={PANEL_CLS}>
          <div className="flex items-center gap-1.5 border-b border-[var(--border)] p-2">
            <input
              autoFocus
              className={SEARCH_INPUT_CLS}
              placeholder="搜索…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            {value.length > 0 && (
              <button
                type="button"
                onClick={() => onChange([])}
                className="shrink-0 rounded-md px-1.5 py-1 text-[10px] text-[var(--text-3)] transition-colors hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)]"
              >
                清空
              </button>
            )}
          </div>
          <div className="max-h-64 overflow-y-auto p-1.5">
            {filtered.length === 0 && <div className="px-2 py-3 text-center text-xs text-[var(--text-3)]">无匹配项</div>}
            {filtered.map((o) => {
              const checked = value.some((v) => String(v) === String(o))
              return (
                <button
                  key={String(o)}
                  type="button"
                  onClick={() => toggle(o)}
                  className={`flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-[13px] transition-colors duration-100 active:bg-[color-mix(in_srgb,white_8%,transparent)] ${
                    checked ? 'bg-[color-mix(in_srgb,var(--accent)_10%,transparent)] text-[var(--text)]' : 'text-[var(--text-2)] hover:bg-[color-mix(in_srgb,white_5%,transparent)]'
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
  label,
  disabled = false,
  testId,
}: {
  items: { key: string; label: string; danger?: boolean; disabled?: boolean; testId?: string; onClick: () => void }[]
  align?: 'left' | 'right'
  width?: number
  /** 提供 label 时渲染为文字触发按钮（如「导出结果 ▾」）；缺省为三点图标按钮 */
  label?: string
  disabled?: boolean
  testId?: string
}) {
  const [open, setOpen] = useState(false)
  const ref = useClickOutside(() => setOpen(false))
  return (
    <div ref={ref} className="relative">
      {label ? (
        <button
          type="button"
          data-testid={testId}
          aria-label={label}
          aria-haspopup="menu"
          aria-expanded={open}
          disabled={disabled}
          onClick={(e) => {
            e.stopPropagation()
            setOpen((v) => !v)
          }}
          className="btn btn-ghost flex items-center gap-1 px-2.5 py-1 text-[11px] disabled:cursor-not-allowed disabled:opacity-60"
        >
          {label}
          <svg width="9" height="9" viewBox="0 0 16 16" fill="none" aria-hidden className="opacity-70">
            <path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
      ) : (
        <button
          type="button"
          aria-label="更多操作"
          aria-haspopup="menu"
          aria-expanded={open}
          onClick={(e) => {
            e.stopPropagation()
            setOpen((v) => !v)
          }}
          className="flex h-6 w-6 items-center justify-center rounded-md text-[var(--text-3)] transition-colors duration-150 hover:bg-[var(--bg-hover)] hover:text-[var(--text)] active:scale-95 motion-reduce:transition-none"
          title="更多操作"
        >
          <svg width="14" height="14" viewBox="0 0 14 14" fill="currentColor">
            <circle cx="7" cy="2.8" r="1.3" />
            <circle cx="7" cy="7" r="1.3" />
            <circle cx="7" cy="11.2" r="1.3" />
          </svg>
        </button>
      )}
      {open && (
        <div
          className={`absolute top-full z-50 mt-1.5 overflow-hidden rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_92%,transparent)] py-1 shadow-[0_16px_48px_rgba(0,0,0,.6),0_2px_8px_rgba(0,0,0,.4),inset_0_1px_0_rgba(255,255,255,.05)] backdrop-blur-xl ds-pop motion-reduce:animate-none ${
            align === 'right' ? 'right-0' : 'left-0'
          }`}
          style={{ width }}
        >
          {items.map((it) => (
            <button
              key={it.key}
              type="button"
              data-testid={it.testId}
              disabled={it.disabled}
              onClick={(e) => {
                e.stopPropagation()
                setOpen(false)
                it.onClick()
              }}
              className={`flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] transition-colors duration-100 disabled:opacity-40 active:bg-[color-mix(in_srgb,white_8%,transparent)] ${
                it.danger
                  ? 'text-[color-mix(in_srgb,var(--danger)_65%,white)] hover:bg-[color-mix(in_srgb,var(--danger)_12%,transparent)]'
                  : 'text-[var(--text-2)] hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)]'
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
// M5 移动适配（架构 §6.3 / 轨道 §三）：props 零变化，仅渲染形态按视口分叉——
// <768px：贴底 sheet（items-end + 顶部圆角 + 全宽 + 下滑手势关闭）；
// ≥768px：现状桌面居中弹窗，DOM/样式路径一字不改（桌面零回归红线）。
const modalStack: HTMLDivElement[] = []

export function Modal({
  title,
  ariaLabel,
  children,
  footer,
  onClose,
  width = 420,
  stopKeyPropagation = false,
}: {
  /** 缺省时不渲染标题栏（H1：命令面板等无标题模态直接复用本组件） */
  title?: string
  ariaLabel?: string
  children: ReactNode
  footer?: ReactNode
  onClose: () => void
  width?: number
  /** 嵌套弹窗用：面板拦截键盘事件冒泡，避免外层弹窗的 Escape 监听同时触发 */
  stopKeyPropagation?: boolean
}) {
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  const sheetRef = useRef<HTMLDivElement>(null)
  // 只注册一次（挂载时）：onClose 用 ref 取最新值，避免父组件高频重渲染时
  // effect 反复注销/注册导致监听器在事件派发中途被移除（Escape 偶发失灵）
  useEffect(() => {
    const dialog = sheetRef.current
    if (!dialog) return
    const previousFocus = document.activeElement
    modalStack.push(dialog)
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.defaultPrevented || e.repeat) return
      if (modalStack.at(-1) !== dialog) return
      e.preventDefault()
      onCloseRef.current()
    }
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('keydown', esc)
      const idx = modalStack.indexOf(dialog)
      if (idx >= 0) modalStack.splice(idx, 1)
      if (previousFocus instanceof HTMLElement && previousFocus.isConnected &&
          (!modalStack.length || modalStack.at(-1)?.contains(previousFocus)) &&
          (document.activeElement === document.body || dialog.contains(document.activeElement))) {
        previousFocus.focus({ preventScroll: true })
      }
    }
  }, [])
  // 只从手机抓握条开始拖动，避免在长表格中回滚时误关整个向导。
  const touch = useRef<{ startY: number; active: boolean }>({ startY: 0, active: false })
  const [dragY, setDragY] = useState(0)
  const onTouchStart = (e: React.TouchEvent) => {
    if (e.touches.length !== 1) return
    touch.current = { startY: e.touches[0].clientY, active: true }
  }
  const onTouchMove = (e: React.TouchEvent) => {
    if (!touch.current.active) return
    const dy = e.touches[0].clientY - touch.current.startY
    setDragY(Math.max(0, dy))
  }
  const onTouchEnd = () => {
    if (!touch.current.active) return
    touch.current.active = false
    if (dragY > 56) onClose()
    setDragY(0)
  }
  return (
    <div
      className="fixed inset-0 z-[100] flex items-center justify-center bg-slate-950/45 p-4 backdrop-blur-[2px] max-md:items-end max-md:p-0 max-md:pb-[env(safe-area-inset-bottom)]"
      onMouseDown={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={ariaLabel ?? title}
        className="ds-modal-in flex max-h-[92dvh] flex-col overflow-hidden border border-(--border) bg-(--bg-panel) shadow-(--shadow-high) motion-reduce:animate-none max-md:w-full! max-md:max-w-none! max-md:rounded-t-[20px] max-md:border-b-0 max-md:ds-sheet-in md:max-h-[85dvh] md:max-w-[calc(100vw-48px)] md:rounded-xl"
        style={{ width, transform: dragY ? `translateY(${dragY}px)` : undefined, transition: dragY ? 'none' : 'transform 200ms ease-out' }}
        onMouseDown={(e) => e.stopPropagation()}
        onKeyDown={stopKeyPropagation ? (e) => {
          e.stopPropagation()
          if (e.key === 'Escape' && !e.nativeEvent.isComposing && !e.defaultPrevented && !e.repeat) {
            e.preventDefault()
            onCloseRef.current()
          }
        } : undefined}
        ref={sheetRef}
      >
        <div
          className="flex shrink-0 cursor-grab touch-none justify-center py-2.5 md:hidden"
          onTouchStart={onTouchStart}
          onTouchMove={onTouchMove}
          onTouchEnd={onTouchEnd}
          onTouchCancel={() => { touch.current.active = false; setDragY(0) }}
        >
          <span className="h-1 w-9 rounded-full bg-[var(--border-strong)]" />
        </div>
        {title && (
          <div className="flex shrink-0 items-center justify-between gap-3 border-b border-(--border) px-4 py-2">
            <div className="min-w-0 truncate text-[15px] font-semibold text-(--text)" title={title}>{title}</div>
            <button
              type="button"
              onClick={onClose}
              className="-mr-2 grid h-9 w-9 shrink-0 place-items-center rounded-md text-(--text-3) transition-colors hover:bg-(--bg-hover) hover:text-(--text) active:scale-95"
              title="关闭"
            >
              <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
                <path d="M2 2L10 10M10 2L2 10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
            </button>
          </div>
        )}
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-3">{children}</div>
        {footer && (
          <div className="flex shrink-0 justify-end gap-2 border-t border-(--border) px-4 py-3 max-md:flex-wrap">{footer}</div>
        )}
      </div>
    </div>
  )
}

/* ---------- 确认对话框 ---------- */
export function ConfirmDialog({
  title,
  message,
  confirmText = '确认',
  confirmDisabled = false,
  danger = false,
  extraText,
  onExtra,
  onConfirm,
  onClose,
}: {
  title: string
  message: ReactNode
  confirmText?: string
  confirmDisabled?: boolean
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
          <button onClick={onClose} className={BTN_SECONDARY_CLS}>
            取消
          </button>
          {extraText && onExtra && (
            <button onClick={() => onExtra()} className={BTN_PRIMARY_CLS}>
              {extraText}
            </button>
          )}
          <button
            disabled={confirmDisabled}
            onClick={() => {
              onConfirm()
              onClose()
            }}
            className={`${BTN_PRIMARY_CLS} ${
              danger ? 'bg-[var(--danger)]! hover:bg-[color-mix(in_srgb,var(--danger)_85%,black)]!' : ''
            }`}
          >
            {confirmText}
          </button>
        </>
      }
    >
      <div className="text-[13px] leading-relaxed text-[var(--text-2)]">{message}</div>
    </Modal>
  )
}

/* ---------- 分段控件（横向，杜绝竖排文字） ---------- */
export function Segmented<T extends string | number>({
  value,
  options,
  onChange,
  testIdPrefix,
}: {
  value: T
  options: { value: T; label: string }[]
  onChange: (v: T) => void
  /** Run23-A：可选测试锚点，生成 data-testid=`${testIdPrefix}-${value}` */
  testIdPrefix?: string
}) {
  return (
    <div className="flex items-center gap-0.5 whitespace-nowrap rounded-[10px] border border-[var(--border)] bg-[var(--bg-panel)] p-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          data-testid={testIdPrefix ? `${testIdPrefix}-${o.value}` : undefined}
          onClick={() => onChange(o.value)}
          className={`rounded-md px-2.5 py-1 text-[12px] font-medium whitespace-nowrap transition-all duration-150 active:scale-95 motion-reduce:transition-none ${
            value === o.value
              ? 'bg-[var(--accent)] text-white shadow-[0_2px_10px_color-mix(in_srgb,var(--accent)_35%,transparent)]'
              : 'text-[var(--text-3)] hover:bg-[color-mix(in_srgb,white_4%,transparent)] hover:text-[var(--text-2)]'
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

/* ---------- 开关 Toggle（替换所有原生 checkbox；disabled 用于权限被拒等不可用态） ---------- */
export function Toggle({
  checked,
  onChange,
  title,
  disabled,
}: {
  checked: boolean
  onChange: (v: boolean) => void
  title?: string
  disabled?: boolean
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-disabled={disabled}
      title={title}
      disabled={disabled}
      onClick={(e) => {
        e.stopPropagation()
        if (disabled) return
        onChange(!checked)
      }}
      className={`relative h-[18px] w-[32px] shrink-0 rounded-full transition-colors duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color-mix(in_srgb,var(--accent)_40%,transparent)] motion-reduce:transition-none ${
        disabled
          ? 'cursor-not-allowed opacity-40'
          : checked
            ? 'bg-[var(--accent)] shadow-[0_0_10px_color-mix(in_srgb,var(--accent)_40%,transparent)]'
            : 'bg-[color-mix(in_srgb,var(--border)_80%,white)]'
      }`}
    >
      <span
        key={checked ? 'on' : 'off'}
        className={`ds-check motion-reduce:animate-none absolute top-[2px] h-[14px] w-[14px] rounded-full bg-white shadow-sm transition-all duration-200 motion-reduce:transition-none ${
          checked ? 'left-[16px]' : 'left-[2px]'
        }`}
      />
    </button>
  )
}
