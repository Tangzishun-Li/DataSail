// 底部悬浮批量操作条：手机批量模式（勾选后浮底，承载下载 zip / 删除等动作）
// 契约：docs/iterations/mobile-ux/01-轨道文本.md §四 —— count + onClose + children，safe-area-inset-bottom 适配
import type { ReactNode } from 'react'

type Props = { count: number; onClose: () => void; children: ReactNode }

export function BatchActionBar({ count, onClose, children }: Props) {
  return (
    <div
      className="fixed inset-x-0 bottom-0 z-[90] border-t border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_94%,transparent)] backdrop-blur-xl"
      style={{ paddingBottom: 'max(env(safe-area-inset-bottom), 10px)' }}
    >
      <div className="mx-auto flex max-w-xl items-center gap-2 px-3 pt-2.5">
        <span
          className="flex shrink-0 items-center gap-1.5 rounded-full bg-[color-mix(in_srgb,var(--accent)_14%,transparent)] px-3 py-1.5 text-[12px] font-medium text-[var(--text-info)]"
          aria-live="polite"
        >
          已选 {count}
        </span>
        <div className="flex min-w-0 flex-1 items-center gap-2">{children}</div>
        <button
          type="button"
          onClick={onClose}
          className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-[var(--text-3)] transition-colors duration-150 hover:bg-[var(--bg-hover)] hover:text-[var(--text)] active:scale-90 motion-reduce:transition-none"
          aria-label="取消批量模式"
          title="取消"
        >
          <svg width="14" height="14" viewBox="0 0 12 12" fill="none" aria-hidden>
            <path d="M2 2L10 10M10 2L2 10" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
        </button>
      </div>
    </div>
  )
}
