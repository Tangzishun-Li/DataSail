/**
 * ds-motion —— DataSail 轻量动效库（入场 / 过渡 / 骨架屏 / 数字滚动）
 * =====================================================================
 *
 * 设计约束：
 *  - 纯 TS + CSS，零第三方依赖（不装 framer-motion），包体 ~4KB。
 *  - 全部使用 transform / opacity 动画（GPU 合成），入场时长 120-350ms。
 *  - 全部自动尊重 prefers-reduced-motion：系统开启「减弱动态效果」时，
 *    JS 层直接渲染终态（不挂动画类），CSS 层再用媒体查询兜底强制终态。
 *  - keyframes 与 T1 的 ds-* 同族命名（ds-pop / ds-check / ds-modal-in 已由
 *    T1 合入 index.css；ds-fade-in / ds-slide-up / ds-shimmer 由本文件内联注入，
 *    若未来 T1 合并同名类，删除下方注入 CSS 即可无缝切换）。
 *
 * 使用示例（照抄即可）：
 * ---------------------------------------------------------------------
 * // 1) 视口进入检测（不带动画，只拿信号）
 * import { useInView } from '../lib/motion'
 * const ref = useRef<HTMLDivElement>(null)
 * const inView = useInView(ref, { once: true, threshold: 0.2 })
 *
 * // 2) 入场：元素进入视口时淡入/上滑
 * import { Reveal } from '../lib/motion'
 * <Reveal variant="slide-up" delay={120}>
 *   <div className="...">卡片内容</div>
 * </Reveal>
 * <Reveal variant="fade-in">...</Reveal>
 *
 * // 3) 列表级联入场：子项每 60ms 依次入场
 * import { Stagger } from '../lib/motion'
 * <Stagger step={60} variant="slide-up">
 *   <div>第 1 项</div>
 *   <div>第 2 项</div>
 *   <div>第 3 项</div>
 * </Stagger>
 *
 * // 4) 数字滚动：监控页指标卡
 * import { useCountUp } from '../lib/motion'
 * const { ref, display } = useCountUp(128, { duration: 900, decimals: 0 })
 * <div ref={ref} className="text-2xl font-semibold">{display}</div>
 * //   display 已按 decimals 格式化（"128"）；想要千分位自行 Intl.NumberFormat 包一层
 *
 * // 5) 骨架屏：加载态占位（shimmer 微光）
 * import { Skeleton } from '../lib/motion'
 * <div className="flex gap-3">
 *   <Skeleton w={40} h={40} r={10} />
 *   <div className="flex-1 space-y-2">
 *     <Skeleton h={14} w="60%" r={6} />
 *     <Skeleton h={14} w="80%" r={6} />
 *   </div>
 * </div>
 *
 * // 6) 直接使用 CSS 类（不经过组件，适合已有的静态元素）：
 * //    className="ds-fade-in"  或  className="ds-slide-up"
 * //    （T1 ds-* 同族命名，可直接与其他 ds-* 类混用）
 * ---------------------------------------------------------------------
 */
/* oxlint-disable react/only-export-components -- 按任务要求：动效库单文件同时导出 hooks 与组件，混排是设计使然 */
import { Children, useEffect, useRef, useState } from 'react'
import type { CSSProperties, ElementType, Key, ReactElement, ReactNode, RefObject } from 'react'

/* ============================ 内联样式注入 ============================ */
const MOTION_STYLE_ID = 'ds-motion-styles'

const motionCss = `
/* ---- ds-motion 内联 keyframes（与 T1 ds-* 同族命名，T1 未合并前由本文件注入） ---- */
@keyframes ds-fade-in {
  from { opacity: 0; }
  to   { opacity: 1; }
}
@keyframes ds-slide-up {
  from { opacity: 0; transform: translateY(14px); }
  to   { opacity: 1; transform: none; }
}
.ds-fade-in  { animation: ds-fade-in 0.28s cubic-bezier(0.2, 0.8, 0.3, 1) both; }
.ds-slide-up { animation: ds-slide-up 0.32s cubic-bezier(0.2, 0.8, 0.3, 1) both; }

/* ---- 骨架屏 shimmer ---- */
@keyframes ds-shimmer {
  from { background-position: 200% 0; }
  to   { background-position: -200% 0; }
}
.ds-skeleton {
  background: linear-gradient(100deg,
    rgba(255, 255, 255, 0.05) 40%,
    rgba(255, 255, 255, 0.12) 50%,
    rgba(255, 255, 255, 0.05) 60%);
  background-size: 200% 100%;
  animation: ds-shimmer 1.4s linear infinite;
}

/* ---- 减弱动态效果：CSS 层兜底强制终态 ---- */
@media (prefers-reduced-motion: reduce) {
  .ds-fade-in, .ds-slide-up {
    animation: none !important;
    opacity: 1 !important;
    transform: none !important;
  }
  .ds-skeleton { animation: none !important; }
}
`

if (typeof document !== 'undefined' && !document.getElementById(MOTION_STYLE_ID)) {
  const style = document.createElement('style')
  style.id = MOTION_STYLE_ID
  style.textContent = motionCss
  document.head.appendChild(style)
}

/* ============================ 工具：减弱动态 ============================ */

/** 系统是否开启「减弱动态效果」（非 hook，适合在渲染期直接判断）。 */
export function prefersReducedMotion(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  )
}

/** 响应式监听 prefers-reduced-motion；开启时所有动效组件直接渲染终态。 */
export function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState<boolean>(prefersReducedMotion)
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)')
    const onChange = (): void => setReduced(mq.matches)
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])
  return reduced
}

/* ============================ useInView ============================ */

export interface InViewOptions {
  /** 只触发一次（默认 true）：进入后断开观察器，inView 保持 true。 */
  once?: boolean
  /** 可见比例阈值，默认 0.15。 */
  threshold?: number | number[]
  /** 视口收缩/扩展边距，默认 '0px'（例：'-40px 0px' 可让元素进入 40px 后才触发）。 */
  rootMargin?: string
  /** 观察根元素，默认浏览器视口。 */
  root?: Element | null
}

/**
 * 视口进入检测（IntersectionObserver）。
 *  - 环境不支持 IO 时直接返回 true（保证内容不因动画而丢失）。
 *  - once=true（默认）：进入后断开，性能零开销。
 */
export function useInView<T extends Element>(ref: RefObject<T | null>, options?: InViewOptions): boolean {
  const { once = true, threshold = 0.15, rootMargin = '0px', root = null } = options ?? {}
  const [inView, setInView] = useState<boolean>(false)

  useEffect(() => {
    const el = ref.current
    if (!el) return
    if (typeof IntersectionObserver === 'undefined') {
      setInView(true)
      return
    }
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (once) {
            if (entry.isIntersecting) {
              setInView(true)
              io.disconnect()
            }
          } else {
            setInView(entry.isIntersecting)
          }
        }
      },
      { threshold, rootMargin, root },
    )
    io.observe(el)
    return () => io.disconnect()
  }, [ref, once, threshold, rootMargin, root])

  return inView
}

/* ============================ Reveal 入场 ============================ */

export type RevealVariant = 'fade-in' | 'slide-up'

export interface RevealProps {
  /** 入场变体：slide-up 上滑淡入（默认）/ fade-in 纯淡入。 */
  variant?: RevealVariant
  /** 额外延迟（ms），配合 Stagger 做级联；默认 0。 */
  delay?: number
  /** 只入场一次（默认 true）；false 时每次重新进入视口都重播。 */
  once?: boolean
  /** IntersectionObserver 可见比例阈值，默认 0.15。 */
  threshold?: number
  /** 视口收缩边距，默认 '0px'。 */
  rootMargin?: string
  /** 渲染标签，默认 div（列表语义需要可传 'li' / 'section' 等）。 */
  as?: ElementType
  className?: string
  style?: CSSProperties
  children?: ReactNode
}

/**
 * 入场组件：子元素进入视口时挂载 ds-fade-in / ds-slide-up 类播放入场动画。
 * 未进入前保持 opacity:0（slide-up 额外预置位移），避免闪一下；
 * 开启减弱动态时直接渲染终态，永不隐藏。
 */
export function Reveal({
  variant = 'slide-up',
  delay = 0,
  once = true,
  threshold = 0.15,
  rootMargin = '0px',
  as,
  className,
  style,
  children,
}: RevealProps) {
  const ref = useRef<HTMLDivElement | null>(null)
  const inView = useInView(ref, { once, threshold, rootMargin })
  const reduced = useReducedMotion()
  const shown = reduced || inView

  const Tag = as ?? 'div'
  const hiddenStyle: CSSProperties =
    variant === 'slide-up' ? { opacity: 0, transform: 'translateY(14px)' } : { opacity: 0 }

  return (
    <Tag
      ref={ref}
      className={shown ? `ds-${variant}${className ? ` ${className}` : ''}` : className}
      style={
        shown
          ? delay
            ? { ...style, animationDelay: `${delay}ms` }
            : style
          : { ...style, ...hiddenStyle }
      }
    >
      {children}
    </Tag>
  )
}

/* ============================ Stagger 级联 ============================ */

export interface StaggerProps {
  /** 相邻项入场间隔（ms），默认 60。 */
  step?: number
  /** 首项统一前置延迟（ms），默认 0。 */
  delay?: number
  /** 级联变体，默认 slide-up。 */
  variant?: RevealVariant
  /** 只入场一次（默认 true）。 */
  once?: boolean
  /** 可见比例阈值，默认 0.15。 */
  threshold?: number
  /** 视口收缩边距，默认 '0px'。 */
  rootMargin?: string
  /** 容器标签，默认 div。 */
  as?: ElementType
  className?: string
  style?: CSSProperties
  children?: ReactNode
}

/**
 * 列表级联入场容器：每个子项被 <Reveal> 包裹，按 i*step 依次延迟入场。
 * 注意：子项会被包一层 div（动画载体），flex/grid 的 gap 间距不受影响；
 * 若子项自身带 grid-area / col-span 定位，请改用逐个 <Reveal delay={i*step}>。
 */
export function Stagger({
  step = 60,
  delay = 0,
  variant = 'slide-up',
  once = true,
  threshold = 0.15,
  rootMargin = '0px',
  as,
  className,
  style,
  children,
}: StaggerProps) {
  const items = Children.toArray(children)
  const Tag = as ?? 'div'
  return (
    <Tag className={className} style={style}>
      {items.map((child, i) => {
        const childKey: Key | null =
          typeof child === 'object' && child !== null ? (child as ReactElement).key : null
        return (
          <Reveal
            key={childKey ?? i}
            variant={variant}
            delay={delay + i * step}
            once={once}
            threshold={threshold}
            rootMargin={rootMargin}
          >
            {child}
          </Reveal>
        )
      })}
    </Tag>
  )
}

/* ============================ useCountUp 数字滚动 ============================ */

/** 缓动：先快后慢（三次缓出），数字滚动最自然。 */
export const easeOutCubic = (t: number): number => 1 - Math.pow(1 - t, 3)

export interface CountUpOptions {
  /** 滚动时长（ms），默认 800。 */
  duration?: number
  /** 小数位，默认 0。 */
  decimals?: number
  /** 进入视口后额外延迟（ms），默认 0。 */
  delay?: number
  /** 是否在元素进入视口后才开始（默认 true，指标卡场景）；false 则挂载即开始。 */
  startOnInView?: boolean
  /** 自定义缓动函数，默认 easeOutCubic。 */
  easing?: (t: number) => number
}

export interface CountUpResult {
  /** 挂到要滚动的元素上（useInView 的观察目标）。 */
  ref: RefObject<HTMLDivElement | null>
  /** 当前原始数值（未格式化）。 */
  value: number
  /** 已按 decimals 格式化好的字符串（直接渲染即可）。 */
  display: string
  /** 是否已滚动到目标并结束。 */
  done: boolean
}

/**
 * 数字滚动 hook（监控页指标卡用）。
 *  - 默认元素进入视口后开始，一次到位；target 变化会从 0 重新滚动。
 *  - 减弱动态开启时直接输出终值。
 *  - 想要千分位：`new Intl.NumberFormat('zh-CN').format(value)`。
 */
export function useCountUp(target: number, options?: CountUpOptions): CountUpResult {
  const {
    duration = 800,
    decimals = 0,
    delay = 0,
    startOnInView = true,
    easing = easeOutCubic,
  } = options ?? {}
  const reduced = useReducedMotion()
  const ref = useRef<HTMLDivElement | null>(null)
  const inView = useInView(ref, { once: true, threshold: 0.15 })
  const [value, setValue] = useState<number>(0)
  const [done, setDone] = useState<boolean>(false)

  useEffect(() => {
    if (reduced) {
      setValue(target)
      setDone(true)
      return
    }
    if (startOnInView && !inView) return
    if (duration <= 0) {
      setValue(target)
      setDone(true)
      return
    }
    let raf = 0
    let startTs: number | null = null
    const tick = (ts: number): void => {
      if (startTs === null) startTs = ts
      const elapsed = ts - startTs - delay
      if (elapsed < 0) {
        raf = requestAnimationFrame(tick)
        return
      }
      const t = Math.min(elapsed / duration, 1)
      setValue(target * easing(t))
      if (t < 1) {
        raf = requestAnimationFrame(tick)
      } else {
        setDone(true)
      }
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [target, duration, decimals, delay, startOnInView, inView, reduced, easing])

  return { ref, value, display: value.toFixed(decimals), done }
}

/* ============================ Skeleton 骨架屏 ============================ */

export interface SkeletonProps {
  /** 宽度：数字按 px、字符串原样（如 '60%'），默认 '100%'。 */
  w?: number | string
  /** 高度：数字按 px、字符串原样，默认 16。 */
  h?: number | string
  /** 圆角：数字按 px、字符串原样，默认 8。 */
  r?: number | string
  className?: string
  style?: CSSProperties
}

/**
 * 骨架屏占位块：深色主题 shimmer 微光（浅色主题下建议传入自定义浅灰背景 className 覆盖）。
 * 减弱动态开启时由 CSS 媒体查询停掉 shimmer。
 */
export function Skeleton({ w = '100%', h = 16, r = 8, className, style }: SkeletonProps) {
  const size = (v: number | string): string => (typeof v === 'number' ? `${v}px` : v)
  return (
    <div
      aria-hidden="true"
      className={`ds-skeleton${className ? ` ${className}` : ''}`}
      style={{ width: size(w), height: size(h), borderRadius: size(r), ...style }}
    />
  )
}
