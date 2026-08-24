// 手机页头：sticky 顶栏（标题 + 可选副标题 + 右侧主操作区）
// 契约：docs/iterations/mobile-ux/01-轨道文本.md §四（字段级冻结，M0 实现、各页消费）
// 仅在手机视口由各页挂载（架构 §P5：移动形态新增 DOM 只在手机分支出现，桌面零回归）
import type { ReactNode } from 'react'

type Props = { title: string; subtitle?: string; actions?: ReactNode }

export function MobilePageHeader({ title, subtitle, actions }: Props) {
  return (
    <header
      className="sticky top-0 z-40 border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--bg1)_88%,transparent)] backdrop-blur-xl"
      style={{ paddingTop: 'env(safe-area-inset-top)' }}
    >
      <div className="flex min-h-[52px] items-center justify-between gap-2 pl-4 pr-2">
        <div className="min-w-0 py-2">
          <h1 className="truncate text-[17px] font-semibold leading-tight text-[var(--text)]">{title}</h1>
          {subtitle && <p className="truncate text-[11px] leading-snug text-[var(--text-3)]">{subtitle}</p>}
        </div>
        {actions && <div className="flex shrink-0 items-center gap-1">{actions}</div>}
      </div>
    </header>
  )
}
