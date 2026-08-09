/**
 * ds-motion 用法示例 —— 仅作参考，不接入路由，不参与 bundle。
 * 其他子任务照抄这里每个区块的写法即可。
 * 全部组件自动尊重 prefers-reduced-motion（开启时直接渲染终态，无动画）。
 */
import { useRef } from 'react'
import type { JSX } from 'react'
import { Reveal, Skeleton, Stagger, useCountUp, useInView } from './motion'

/** 指标卡：数字滚动 + 卡片入场 */
function MetricCard({ label, target }: { label: string; target: number }): JSX.Element {
  const { ref, display } = useCountUp(target, { duration: 900 })
  return (
    <Reveal variant="slide-up" delay={80}>
      <div className="rounded-xl border border-[#333338] bg-[#1e1e22] p-4">
        <div className="text-[12px] text-[#8a8a93]">{label}</div>
        <div ref={ref} className="mt-1 font-mono text-[26px] font-semibold text-[#e4e4e7]">
          {display}
        </div>
      </div>
    </Reveal>
  )
}

/** 加载态：骨架屏占位 */
function LoadingBlock(): JSX.Element {
  return (
    <div className="flex items-center gap-3 rounded-xl border border-[#333338] bg-[#1e1e22] p-4">
      <Skeleton w={40} h={40} r={10} />
      <div className="flex-1 space-y-2">
        <Skeleton h={14} w="60%" r={6} />
        <Skeleton h={14} w="80%" r={6} />
      </div>
    </div>
  )
}

/** useInView 裸用法：拿到信号后自己决定渲染 */
function ViewSignal(): JSX.Element {
  const ref = useRef<HTMLDivElement>(null)
  const inView = useInView(ref, { once: true, threshold: 0.2 })
  return (
    <div ref={ref} className="rounded-xl border border-[#333338] bg-[#1e1e22] p-4 text-[13px] text-[#a1a1aa]">
      {inView ? '✅ 已进入视口（信号为 true，可自由做任何事）' : '⏳ 尚未进入视口'}
    </div>
  )
}

/** 完整演示面板（想本地看效果时临时挂到某个页面即可，用完删） */
export function MotionDemo(): JSX.Element {
  return (
    <div className="mx-auto max-w-3xl space-y-6 p-6">
      <Reveal variant="fade-in">
        <h2 className="text-lg font-semibold text-[#e4e4e7]">ds-motion 演示</h2>
      </Reveal>

      {/* 指标卡：useCountUp 数字滚动（进入视口才滚） */}
      <Stagger step={70} variant="slide-up">
        <MetricCard label="累计运行次数" target={1284} />
        <MetricCard label="成功流程" target={96} />
        <MetricCard label="平均耗时 (ms)" target={842} />
      </Stagger>

      {/* 加载态：Skeleton 骨架屏 */}
      <LoadingBlock />

      {/* useInView 裸信号 */}
      <ViewSignal />

      {/* Reveal 单独控制延迟 */}
      <Reveal variant="slide-up" delay={150}>
        <div className="rounded-xl border border-[#333338] bg-[#1e1e22] p-4 text-[13px] text-[#a1a1aa]">
          最后入场的 Reveal 块
        </div>
      </Reveal>
    </div>
  )
}
