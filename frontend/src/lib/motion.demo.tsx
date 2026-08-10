// ============================================================
// UI-T3 动效库使用示例（仅供参考 —— 未接入路由，不会被打包）
// 其他子任务照抄这里的写法即可，完整 API 见 ./motion.tsx 顶部注释。
// ============================================================

import { useRef } from 'react'
import { Reveal, Skeleton, Stagger, motionClasses, useCountUp, useInView, useSkeleton } from './motion'

/** 示例组件：区块入场 + 指标卡数字滚动 + 列表级联 + 骨架屏（全部自动尊重 prefers-reduced-motion）。 */
export function MotionDemo() {
  // 指标卡：进入视口才触发数字滚动
  const metricRef = useRef<HTMLDivElement | null>(null)
  const inView = useInView(metricRef, { once: true })
  const total = useCountUp(1280, { duration: 600, enabled: inView })

  // 骨架屏类名直用
  const skeletonCls = useSkeleton(true)

  return (
    <div className="space-y-6 p-6">
      {/* 1) 区块入场：滚动到视口时 ds-slide-up 滑入，可配 delay */}
      <Reveal variant="slide-up" delay={80}>
        <div className="card p-4">区块入场示例（slide-up，delay 80ms）</div>
      </Reveal>

      {/* 2) 指标卡：视口进入后数字从 0 滚动到 1280 */}
      <div ref={metricRef} className="card p-4">
        <div className="text-[11px] text-[var(--text-3)]">总运行次数</div>
        <div className="mt-1 text-[26px] font-bold leading-none">{total.toLocaleString()}</div>
      </div>

      {/* 3) 列表级联：每项依次延迟 60ms 入场 */}
      <Stagger delay={60} variant="fade">
        {[1, 2, 3, 4].map((n) => (
          <div key={n} className="card mb-2 p-3">
            第 {n} 项
          </div>
        ))}
      </Stagger>

      {/* 4) 骨架屏组件：shimmer 扫光 */}
      <div className="space-y-2">
        <Skeleton w="100%" h={14} r={6} />
        <Skeleton w="70%" h={14} r={6} />
      </div>

      {/* 5) 骨架屏类名 hook 直用 */}
      <div className={skeletonCls ?? ''} style={{ width: 120, height: 14 }} />

      {/* 6) 纯 CSS 类直用：挂载即播（不进视口），适合弹层/页签 */}
      <div className={`${motionClasses.fadeIn} card p-3`}>CSS 类直用（ds-fade-in）</div>
    </div>
  )
}
