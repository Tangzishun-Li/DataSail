import type { ReactNode } from 'react'

/**
 * 空状态引导卡片：标题 + 场景文案 + 「下一步动作」按钮（可多个）。
 * 用于各页无数据时引导新用户一键开始正确动作。
 *
 * - 默认：虚线卡片（页面级空状态，如流程/数据源/监控页）
 * - bare：无卡片边框，用于表格内的空行（API Key / 定时任务页）
 * - compact：紧凑内边距，配合 bare 在表格行内使用
 */
interface EmptyStateProps {
  title: string
  description?: ReactNode
  /** 标题上方的图标（可选；如空状态插画、警示图标） */
  icon?: ReactNode
  /** 主操作按钮（<button> 元素，由调用方绑定动作） */
  action?: ReactNode
  /** 次要操作按钮 */
  secondaryAction?: ReactNode
  /** 表格内使用：去掉卡片边框 */
  bare?: boolean
  /** 紧凑内边距（表格行内） */
  compact?: boolean
  className?: string
}

export default function EmptyState({
  title,
  description,
  icon,
  action,
  secondaryAction,
  bare = false,
  compact = false,
  className = '',
}: EmptyStateProps) {
  return (
    <div
      className={`${bare ? '' : 'card !border-dashed rounded-xl! border-[color-mix(in_srgb,var(--border-strong)_50%,transparent)]! ds-pop motion-reduce:animate-none'} flex flex-col items-center gap-2 text-center ${
        compact ? 'px-4 py-10' : 'px-6 py-14'
      } ${className}`}
    >
      {icon && <div className="mb-1">{icon}</div>}
      <div className="text-sm font-medium text-[var(--text-2)]">{title}</div>
      {description && (
        <div className="max-w-md text-xs leading-relaxed text-[var(--text-3)]">{description}</div>
      )}
      {(action || secondaryAction) && (
        <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
          {action}
          {secondaryAction}
        </div>
      )}
    </div>
  )
}
