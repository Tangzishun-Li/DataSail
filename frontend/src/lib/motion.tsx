// ============================================================
// DataSail 轻量动效库（UI-T3 动效体系）
// ------------------------------------------------------------
// 纯 TS + CSS 类，零第三方依赖（不装 framer-motion）；
// 全部动画只动 transform/opacity（GPU 加速），时长 120-350ms；
// 所有组件/hook 自动尊重 prefers-reduced-motion：直接渲染终态。
//
// 使用示例（其他子任务照抄即可）：
//
//   /* 1) 区块入场：进入视口时 ds-slide-up 滑入，可配 delay */
//   import { Reveal } from '../lib/motion'
//   <Reveal variant="slide-up" delay={80}>
//     <div className="card p-4">区块内容</div>
//   </Reveal>
//
//   /* 2) 指标卡数字滚动：视口进入后从 0 滚到目标值 */
//   import { useCountUp, useInView } from '../lib/motion'
//   const ref = useRef<HTMLDivElement | null>(null)
//   const inView = useInView(ref, { once: true })
//   const total = useCountUp(overview?.total_runs ?? 0, { duration: 600, enabled: inView })
//   <div ref={ref} className="text-[26px] font-bold">{total.toLocaleString()}</div>
//
//   /* 3) 列表级联入场：每项依次延迟 delay ms */
//   import { Stagger } from '../lib/motion'
//   <Stagger delay={60} variant="fade">
//     {items.map((it) => <Card key={it.id} {...it} />)}
//   </Stagger>
//
//   /* 4) 骨架屏：数据加载中占位（shimmer 扫光） */
//   import { Skeleton } from '../lib/motion'
//   {loading ? <Skeleton w="100%" h={14} r={6} /> : <div>真实内容</div>}
//
//   /* 5) 纯 CSS 类直用（不进视口就播，适合弹层/页签切换） */
//   import { motionClasses } from '../lib/motion'
//   <div className={`${motionClasses.fadeIn} card`}>入场即播</div>
//
// 动效 CSS（@keyframes ds-fade-in / ds-slide-up / ds-skeleton-shimmer）
// 由本文件在模块加载时注入一次，类名与 T1 的 ds-* 同族兼容。
// ============================================================

/* oxlint-disable react/only-export-components -- 动效库按任务要求单文件导出 hooks+组件；开发期编辑此文件触发全量刷新可接受 */

import {
  Children,
  cloneElement,
  isValidElement,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type ElementType,
  type ReactElement,
  type ReactNode,
  type RefObject,
} from 'react'

/* ================= 内联动效样式（只注入一次） ================= */

const MOTION_CSS = `
/* ---- UI-T3 动效体系：由 frontend/src/lib/motion.tsx 注入 ---- */
@keyframes ds-fade-in {
  from { opacity: 0; }
  to { opacity: 1; }
}
@keyframes ds-slide-up {
  from { opacity: 0; transform: translateY(12px); }
  to { opacity: 1; transform: none; }
}
/* 注意：fill-mode 不可用 both/forwards —— 动画结束后的「填充态」会让元素永久保留
   stacking context（opacity 动画），把页面内 fixed z-[100] 的抽屉/遮罩困在页面包装层
   之下（顶栏 z-20 反而盖住抽屉，关闭按钮被顶栏按钮截获）。与 index.css 的
   .ds-fade-in 保持一致：无 delay、结束态即自然态，默认 none 即可。 */
.ds-fade-in { animation: ds-fade-in 0.22s cubic-bezier(0.2, 0.8, 0.3, 1); }
.ds-slide-up { animation: ds-slide-up 0.28s cubic-bezier(0.2, 0.8, 0.3, 1) both; }
/* Reveal 隐藏态（与对应 keyframes 的 from 帧一致，入场无跳变） */
.ds-reveal { opacity: 0; }
.ds-reveal-up { opacity: 0; transform: translateY(12px); }
/* 骨架屏 shimmer：伪元素 transform 平移（GPU 加速），不动 background-position */
.ds-skeleton {
  position: relative;
  overflow: hidden;
  background: var(--bg-input, #2b2b31);
  border-radius: 6px;
}
.ds-skeleton::after {
  content: '';
  position: absolute;
  inset: 0;
  transform: translateX(-150%);
  background: linear-gradient(100deg, transparent 20%, rgba(255, 255, 255, 0.07) 50%, transparent 80%);
  animation: ds-skeleton-shimmer 1.5s ease-in-out infinite;
}
@keyframes ds-skeleton-shimmer {
  to { transform: translateX(150%); }
}
@media (prefers-reduced-motion: reduce) {
  .ds-reveal, .ds-reveal-up { opacity: 1; transform: none; }
  .ds-skeleton::after { animation: none; }
  .ds-fade-in, .ds-slide-up { animation-duration: 0.01ms !important; animation-delay: 0ms !important; }
}
`

let stylesInjected = false
function ensureStyles(): void {
  if (stylesInjected || typeof document === 'undefined') return
  stylesInjected = true
  const style = document.createElement('style')
  style.id = 'ds-motion'
  style.textContent = MOTION_CSS
  document.head.appendChild(style)
}
ensureStyles()

/* ================= 基础工具 ================= */

/** 轻量 className 合并（等价 clsx 的最小实现，零依赖） */
const cx = (...parts: Array<string | undefined | null | false>): string => parts.filter(Boolean).join(' ')

/** 可直接用于 className 的动效类名（纯 CSS 用法，不经过组件） */
export const motionClasses = {
  /** 淡入：0.22s */
  fadeIn: 'ds-fade-in',
  /** 上滑淡入：0.28s */
  slideUp: 'ds-slide-up',
  /** 骨架屏 shimmer 容器类 */
  skeleton: 'ds-skeleton',
  /** Reveal 淡入隐藏态（内部使用） */
  reveal: 'ds-reveal',
  /** Reveal 上滑隐藏态（内部使用） */
  revealUp: 'ds-reveal-up',
} as const

/* ================= prefers-reduced-motion ================= */

/** 系统是否开启「减弱动态效果」；跟随系统设置实时变化。 */
export function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState<boolean>(
    () => typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches,
  )
  useEffect(() => {
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)')
    const onChange = (e: MediaQueryListEvent) => setReduced(e.matches)
    mq.addEventListener('change', onChange)
    setReduced(mq.matches)
    return () => mq.removeEventListener('change', onChange)
  }, [])
  return reduced
}

/* ================= useInView：视口进入检测 ================= */

export interface InViewOptions {
  /** 观察根元素，默认视口 */
  root?: Element | null
  /** 收缩/扩张视口边界的 margin，默认 '0px'。入场建议 '0px 0px -32px 0px'（进入 32px 才触发） */
  rootMargin?: string
  /** 可见比例阈值，默认 0（任意一像素可见即触发） */
  threshold?: number | number[]
  /** 是否只触发一次（默认 true；false 时离开视口会回到隐藏态，再进入重新播放） */
  once?: boolean
}

/**
 * IntersectionObserver 视口进入检测。返回是否已进入视口。
 * 系统开启「减弱动态效果」时直接返回 true（渲染终态，不做入场动画）。
 * 注意：options 建议用稳定值或 useMemo 包裹，避免每帧重建 observer。
 */
export function useInView<T extends Element = HTMLElement>(
  ref: RefObject<T | null>,
  options: InViewOptions = {},
): boolean {
  const { root = null, rootMargin = '0px', threshold = 0, once = true } = options
  const reduced = usePrefersReducedMotion()
  const [inView, setInView] = useState<boolean>(() => reduced)

  useEffect(() => {
    if (reduced) {
      setInView(true)
      return
    }
    const el = ref.current
    if (!el) return
    if (typeof IntersectionObserver === 'undefined') {
      // 极老环境兜底：直接视为可见
      setInView(true)
      return
    }
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            setInView(true)
            if (once) io.disconnect()
          } else if (!once) {
            setInView(false)
          }
        }
      },
      { root, rootMargin, threshold },
    )
    io.observe(el)
    return () => io.disconnect()
    // 把 ref.current 放进依赖：元素晚挂载（条件渲染）时 effect 会重跑并补上 observer
  }, [ref, ref.current, root, rootMargin, once, reduced, threshold])

  return inView
}

/* ================= Reveal：进入视口入场 ================= */

export type RevealVariant = 'fade' | 'slide-up'

export interface RevealProps {
  /** 渲染的标签/组件，默认 div */
  as?: ElementType
  /** 入场方式：'fade' 淡入 | 'slide-up' 上滑淡入（默认） */
  variant?: RevealVariant
  /** 延迟 ms，默认 0 */
  delay?: number
  /** 动画时长 ms，默认 280（规范区间 120-350） */
  duration?: number
  /** 只入场一次（默认 true；false 时离开视口隐藏、再进入重播） */
  once?: boolean
  /** 视口进入判定 margin，默认 '0px 0px -32px 0px' */
  rootMargin?: string
  /** 可见比例阈值 */
  threshold?: number | number[]
  className?: string
  style?: CSSProperties
  children?: ReactNode
}

const HIDDEN_CLASS: Record<RevealVariant, string> = { fade: 'ds-reveal', 'slide-up': 'ds-reveal-up' }
const VISIBLE_CLASS: Record<RevealVariant, string> = { fade: 'ds-fade-in', 'slide-up': 'ds-slide-up' }

/**
 * 视口入场容器：子元素进入视口时播放 ds-fade-in / ds-slide-up 入场动画。
 * 未进入视口时保持隐藏态（opacity 0 / 上移 12px），与动画起始帧一致、无跳变。
 * 自动尊重 prefers-reduced-motion（直接渲染终态）。
 */
export function Reveal({
  as: Tag = 'div',
  variant = 'slide-up',
  delay = 0,
  duration = 280,
  once = true,
  rootMargin = '0px 0px -32px 0px',
  threshold,
  className,
  style,
  children,
}: RevealProps) {
  ensureStyles()
  const ref = useRef<HTMLElement | null>(null)
  const inView = useInView(ref, { once, rootMargin, threshold })
  const reduced = usePrefersReducedMotion()
  const shown = reduced || inView
  const animate = !reduced
  const cls = animate ? (shown ? VISIBLE_CLASS[variant] : HIDDEN_CLASS[variant]) : undefined
  const merged: CSSProperties | undefined =
    animate && shown ? { ...style, animationDelay: `${delay}ms`, animationDuration: `${duration}ms` } : style
  return (
    <Tag ref={ref} className={cx(cls, className)} style={merged}>
      {children}
    </Tag>
  )
}

/* ================= useCountUp：数字滚动 ================= */

export interface CountUpOptions {
  /** 动画时长 ms，默认 500 */
  duration?: number
  /** 小数位，默认 0 */
  decimals?: number
  /** 起始值，默认 0 */
  start?: number
  /** 开始前延迟 ms，默认 0 */
  delay?: number
  /** 是否启用（默认 true；与 useInView 组合实现「滚动到才计数」） */
  enabled?: boolean
}

/**
 * 数字滚动 hook：target 变化时从上一数值 easeOutCubic 滚动到新值。
 * 监控页指标卡用法：
 *   const inView = useInView(ref, { once: true })
 *   const total = useCountUp(data?.total ?? 0, { duration: 600, enabled: inView })
 * 自动尊重 prefers-reduced-motion（直接返回 target）。
 */
export function useCountUp(target: number, options: CountUpOptions = {}): number {
  const { duration = 500, decimals = 0, start = 0, delay = 0, enabled = true } = options
  const reduced = usePrefersReducedMotion()
  const [value, setValue] = useState<number>(() => (reduced ? target : start))
  const prevTarget = useRef<number>(start)
  const rafRef = useRef<number>(0)

  useEffect(() => {
    if (reduced) {
      prevTarget.current = target
      setValue(target)
      return
    }
    if (!enabled) return
    const from = prevTarget.current
    const delta = target - from
    if (delta === 0) {
      setValue(target)
      return
    }
    const round = (n: number) => Number(n.toFixed(decimals))
    const timeout = window.setTimeout(() => {
      const t0 = performance.now()
      const tick = (now: number) => {
        const p = Math.min(1, (now - t0) / duration)
        const eased = 1 - Math.pow(1 - p, 3) // easeOutCubic
        if (p < 1) {
          setValue(round(from + delta * eased))
          rafRef.current = requestAnimationFrame(tick)
        } else {
          prevTarget.current = target
          setValue(target)
        }
      }
      rafRef.current = requestAnimationFrame(tick)
    }, delay)
    return () => {
      window.clearTimeout(timeout)
      if (rafRef.current) cancelAnimationFrame(rafRef.current)
    }
  }, [target, duration, decimals, start, delay, enabled, reduced])

  return value
}

/* ================= Skeleton：骨架屏 ================= */

export interface SkeletonProps {
  /** 宽度，number 为 px，默认 '100%' */
  w?: number | string
  /** 高度，number 为 px，默认 16 */
  h?: number | string
  /** 圆角，number 为 px，默认 6 */
  r?: number | string
  className?: string
  style?: CSSProperties
}

/** 骨架屏占位块（shimmer 扫光，伪元素 transform 动画，GPU 加速）。 */
export function Skeleton({ w = '100%', h = 16, r = 6, className, style }: SkeletonProps) {
  ensureStyles()
  return (
    <div aria-hidden="true" className={cx('ds-skeleton', className)} style={{ width: w, height: h, borderRadius: r, ...style }} />
  )
}

/**
 * 骨架屏类名 hook：数据加载中给任意元素套 shimmer。
 *   const sk = useSkeleton(loading)   // 'ds-skeleton' 或 null
 *   <div className={sk ?? ''} style={{ width: 120, height: 14 }} />
 */
export function useSkeleton(active: boolean): string | null {
  ensureStyles()
  return active ? 'ds-skeleton' : null
}

/* ================= Stagger：列表级联入场 ================= */

export interface StaggerProps {
  /** 渲染的标签/组件，默认 div */
  as?: ElementType
  /** 相邻两项的入场间隔 ms，默认 60（第 n 项延迟 n*delay） */
  delay?: number
  /** 单项动画时长 ms，默认 280 */
  duration?: number
  /** 入场方式，默认 'slide-up' */
  variant?: RevealVariant
  /** 只入场一次（默认 true） */
  once?: boolean
  className?: string
  style?: CSSProperties
  children?: ReactNode
}

/**
 * 列表级联入场容器：每个直接子元素包一层 Reveal，依次延迟 delay ms 入场。
 * 子元素保持原有 key；false/null/undefined 子项会被跳过（不占位）。
 * 注意：子项必须是直接子元素（不要套 Fragment）。
 */
export function Stagger({
  as: Tag = 'div',
  delay = 60,
  duration = 280,
  variant = 'slide-up',
  once = true,
  className,
  style,
  children,
}: StaggerProps) {
  ensureStyles()
  const items = Children.toArray(children) // toArray 已剔除 null/undefined/boolean 子项
  return (
    <Tag className={className} style={style}>
      {items.map((child, i) => (
        <Reveal
          key={isValidElement(child) && child.key != null ? child.key : i}
          variant={variant}
          delay={i * delay}
          duration={duration}
          once={once}
        >
          {child}
        </Reveal>
      ))}
    </Tag>
  )
}

/* ================= StaggerRows：表格行级联入场 ================= */

export interface StaggerRowsProps {
  /** 相邻两行的入场间隔 ms，默认 40（第 n 行延迟 n*base；规范区间 30-60） */
  base?: number
  children?: ReactNode
}

/**
 * 表格行级联入场：`<tr>` 无法被 Stagger/Reveal 的 div 包装层包裹（tbody 内非法 HTML），
 * 本组件直接给每个子 `<tr>` 注入 ds-fade-in 类 + inline animationDelay / fill-mode。
 *
 * fill-mode backwards：延迟期间保持起始帧（透明），轮到该行才淡入；动画结束回到自然态，
 * 不残留层叠上下文（与 ds-fade-in 无 fill-mode 的约定一致，不困住 fixed 抽屉/遮罩）。
 *
 * 重放入场：数据版本变化（筛选/翻页/搜索）时给 <tbody> 加
 *   key={items.map((i) => i.id).join(',')}
 * 让整组行重挂载、级联重播（参照 FlowsPage <Stagger key=...> 写法）。
 *
 * prefers-reduced-motion：由本文件注入的 CSS media query 兜底（duration 压到 0.01ms）。
 */
export function StaggerRows({ base = 40, children }: StaggerRowsProps) {
  ensureStyles()
  const items = Children.toArray(children)
  return (
    <>
      {items.map((child, i) => {
        if (!isValidElement(child)) return child
        const el = child as ReactElement<{ className?: string; style?: CSSProperties }>
        return cloneElement(el, {
          className: cx(el.props.className, motionClasses.fadeIn),
          style: {
            ...(el.props.style ?? ({} as CSSProperties)),
            animationDelay: `${i * base}ms`,
            animationFillMode: 'backwards',
          },
        })
      })}
    </>
  )
}
