// 卡片网格容器：统一列数 / 间距 / 圆角口径，防各页手机形态漂移（架构 §6.1）
// 契约：docs/iterations/mobile-ux/01-轨道文本.md §四 —— cols 默认 2 列 gap-3
import type { ReactNode } from 'react'

type Props = { children: ReactNode; cols?: 1 | 2 }

export function CardGrid({ children, cols = 2 }: Props) {
  return (
    <div
      className={`grid items-stretch gap-3 ${cols === 2 ? 'grid-cols-2' : 'grid-cols-1'}`}
    >
      {children}
    </div>
  )
}
