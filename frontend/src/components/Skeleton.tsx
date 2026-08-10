// 全局骨架屏组件（D2）：替换裸「加载中…」文字
// 三态：卡片列表 CardListSkeleton / 表格行 TableSkeleton / 画布加载 CanvasSkeleton
// 失败态统一 LoadError（带「重试」按钮）
import type { ReactNode } from 'react'

/** 基础闪烁块（shimmer） */
export function SkeletonBlock({ className = '' }: { className?: string }) {
  return <div className={`ds-skeleton ${className}`} aria-hidden="true" />
}

/** 卡片列表骨架：流程列表 / 数据源列表 */
export function CardListSkeleton({ count = 6 }: { count?: number }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3" data-testid="skeleton" role="status" aria-busy="true" aria-label="加载中">
      {Array.from({ length: count }).map((_, i) => (
        <div key={i} className="card p-4">
          <div className="flex items-start justify-between gap-2">
            <SkeletonBlock className="h-4 w-2/3" />
            <SkeletonBlock className="h-4 w-12 shrink-0" />
          </div>
          <SkeletonBlock className="mt-2.5 h-3 w-full" />
          <SkeletonBlock className="mt-1.5 h-3 w-5/6" />
          <div className="mt-3 flex items-center justify-between border-t border-[var(--border)] pt-2.5">
            <SkeletonBlock className="h-3 w-28" />
            <SkeletonBlock className="h-3 w-14" />
          </div>
        </div>
      ))}
    </div>
  )
}

/** 表格行骨架：API Key 列表 / 定时任务列表 / 弹窗内的记录列表 */
export function TableSkeleton({ rows = 6, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <div className="space-y-2" data-testid="skeleton" role="status" aria-busy="true" aria-label="加载中">
      {Array.from({ length: rows }).map((_, r) => (
        <div key={r} className="flex items-center gap-4 rounded-lg border border-[var(--border)] bg-[var(--bg1)] px-4 py-3">
          {Array.from({ length: cols }).map((_, c) => (
            <SkeletonBlock key={c} className={`h-3 flex-1 ${c === 0 ? 'max-w-32' : ''}`} />
          ))}
        </div>
      ))}
    </div>
  )
}

/** 画布加载骨架：编辑器加载流程 DSL 时的占位画布（节点 + 连线轮廓） */
export function CanvasSkeleton() {
  return (
    <div className="relative h-full w-full overflow-hidden" data-testid="skeleton" role="status" aria-busy="true" aria-label="加载中">
      {/* 画布网格底 */}
      <div
        className="absolute inset-0 opacity-40"
        style={{ backgroundImage: 'radial-gradient(#2b2b31 1px, transparent 1px)', backgroundSize: '24px 24px' }}
      />
      {/* 节点占位：开始 → 中间 → 输出 */}
      <div className="absolute left-6 top-8 w-44 rounded-lg border border-[var(--border)] bg-[var(--bg1)] p-3 shadow-[0_8px_24px_rgba(0,0,0,.4)]">
        <SkeletonBlock className="h-3.5 w-2/3" />
      </div>
      <div className="absolute left-[15.5rem] top-[3.4rem] h-px w-16 bg-[var(--border)]" />
      <div className="absolute left-[23.5rem] top-8 w-44 rounded-lg border border-[var(--border)] bg-[var(--bg1)] p-3 shadow-[0_8px_24px_rgba(0,0,0,.4)]">
        <SkeletonBlock className="h-3.5 w-1/2" />
        <SkeletonBlock className="mt-2 h-3 w-full" />
        <SkeletonBlock className="mt-1.5 h-3 w-3/4" />
      </div>
      <div className="absolute left-[38rem] top-[3.4rem] h-px w-16 bg-[var(--border)]" />
      <div className="absolute left-[46rem] top-8 w-44 rounded-lg border border-[var(--border)] bg-[var(--bg1)] p-3 shadow-[0_8px_24px_rgba(0,0,0,.4)]">
        <SkeletonBlock className="h-3.5 w-3/5" />
        <SkeletonBlock className="mt-2 h-3 w-full" />
      </div>
      {/* 右下角加载提示 */}
      <div className="absolute bottom-4 right-5 flex items-center gap-2 text-[11px] text-[var(--text-3)]">
        <span className="inline-block h-3 w-3 animate-spin rounded-full border-[2px] border-[var(--border-strong)] border-t-[#3b82f6]" />
        正在加载流程…
      </div>
    </div>
  )
}

/** 加载失败统一态：错误信息 + 「重试」按钮（compact 用于弹窗内部） */
export function LoadError({
  message,
  onRetry,
  compact = false,
  children,
}: {
  message: string
  onRetry: () => void
  compact?: boolean
  children?: ReactNode
}) {
  return (
    <div
      className={`flex flex-col items-center justify-center gap-2.5 ${compact ? 'py-4' : 'py-14'}`}
      data-testid="load-error"
      role="alert"
    >
      <div className="flex max-w-full items-start gap-1.5 text-[13px] text-[var(--text-danger)]">
        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" className="mt-0.5 shrink-0">
          <path
            d="M8 1.5a6.5 6.5 0 100 13 6.5 6.5 0 000-13zM8 5.5v3.5M8 11.6h.01"
            stroke="currentColor"
            strokeWidth="1.4"
            strokeLinecap="round"
          />
        </svg>
        <span className="break-all">{message || '加载失败'}</span>
      </div>
      <button onClick={onRetry} className="btn px-4 text-[12px]" data-testid="retry-btn">
        重试
      </button>
      {children}
    </div>
  )
}
