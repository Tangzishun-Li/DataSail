// 贴底操作菜单：手机形态的卡片操作入口（点卡片弹出，替代桌面行内小按钮）
// 契约：docs/iterations/mobile-ux/01-轨道文本.md §四 —— 贴底圆角顶 / 滑入动效 ≤200ms / 点遮罩关闭
// 视觉复用现有 Modal 遮罩风格（bg-black/60 + backdrop-blur）与令牌色，不发明新色
import { useEffect, useRef } from 'react'

export type Action = { label: string; danger?: boolean; disabled?: boolean; onSelect: () => void }
type Props = { open: boolean; onClose: () => void; title?: string; actions: Action[] }

export function ActionSheet({ open, onClose, title, actions }: Props) {
  // onClose 取最新引用（父组件重渲染不重挂 effect，Escape 监听稳定）
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

  useEffect(() => {
    if (!open) return
    const esc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCloseRef.current()
    }
    document.addEventListener('keydown', esc)
    return () => document.removeEventListener('keydown', esc)
  }, [open])

  if (!open) return null

  return (
    <div className="fixed inset-0 z-[100] flex flex-col justify-end bg-black/60 backdrop-blur-sm" onMouseDown={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title ?? '操作菜单'}
        className="ds-sheet-in mx-2 overflow-hidden rounded-t-[20px] border border-b-0 border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_97%,transparent)] pb-[env(safe-area-inset-bottom)] shadow-[0_-16px_48px_rgba(0,0,0,.6),inset_0_1px_0_rgba(255,255,255,.05)] backdrop-blur-xl motion-reduce:animate-none sm:mx-auto sm:max-w-md sm:rounded-b-[20px]"
        onMouseDown={(e) => e.stopPropagation()}
      >
        {/* 抓握条 */}
        <div className="flex justify-center pt-2.5 pb-1" style={{ WebkitTouchCallout: 'none' }}>
          <span className="h-1 w-9 rounded-full bg-[var(--border-strong)]" />
        </div>
        {title && (
          <div className="px-4 pt-0.5 pb-1.5 text-center text-[12px] text-[var(--text-3)]">
            <span className="line-clamp-1">{title}</span>
          </div>
        )}
        <div className="px-2 pt-1 pb-3">
          {actions.map((a) => (
            <button
              key={a.label}
              type="button"
              disabled={a.disabled}
              onClick={() => {
                onClose()
                a.onSelect()
              }}
              className="flex min-h-[48px] w-full items-center justify-center rounded-[14px] px-4 text-[15px] font-medium transition-colors duration-150 disabled:opacity-40 active:bg-[color-mix(in_srgb,var(--accent)_14%,transparent)] motion-reduce:transition-none"
              style={{
                color: a.danger ? 'color-mix(in srgb, var(--danger) 72%, white)' : 'var(--text)',
              }}
            >
              {a.label}
            </button>
          ))}
        </div>
      </div>
      {/* 动效内联定义：index.css 所有权归 INTEG/元任务，M0 不改既有文件之外的全局样式 */}
      <style>{`
@keyframes ds-sheet-in{from{transform:translateY(100%)}to{transform:translateY(0)}}
.ds-sheet-in{animation:ds-sheet-in 180ms cubic-bezier(.32,.72,.24,1)}
@media (prefers-reduced-motion: reduce){.ds-sheet-in{animation:none}}
`}</style>
    </div>
  )
}
