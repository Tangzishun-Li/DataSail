// Run65-P8-5：手势操作 hook（填写页滑动翻页）
// 纯 touch 事件驱动（touchstart/touchmove/touchend），桌面鼠标不受影响；
// 判定规则：水平位移 >60px 且 |水平| > |垂直|×1.5 才翻页；滑动中返回 {swiping, offsetX} 供 UI 跟随；位移回拉可取消。
// 不引入第三方手势库（轨道文本约束）。
import { useCallback, useRef, useState } from 'react'
import type { TouchEvent as ReactTouchEvent } from 'react'

/** 水平位移超过该值才可能触发翻页（px） */
export const SWIPE_THRESHOLD_PX = 60
/** 方向判定系数：|dx| 必须 > |dy| × 该系数，避免与页面纵向滚动冲突 */
export const SWIPE_AXIS_RATIO = 1.5

export type SwipeDirection = 'next' | 'prev' | null

/**
 * 纯函数：根据起止点判定滑动意图（供单测与 hook 共用）。
 * 返回 'next'（左滑，内容右移）/ 'prev'（右滑）/ null（不构成翻页）。
 * 注意：只判方向，不判断边界页——边界由调用方（hook 的 canGoNext/canGoPrev）决定。
 */
export function resolveSwipeTarget(
  startX: number,
  startY: number,
  endX: number,
  endY: number,
): SwipeDirection {
  const dx = endX - startX
  const dy = endY - startY
  if (Math.abs(dx) <= SWIPE_THRESHOLD_PX) return null
  if (Math.abs(dx) <= Math.abs(dy) * SWIPE_AXIS_RATIO) return null
  // 左滑（dx<0）→ 下一页；右滑（dx>0）→ 上一页
  return dx < 0 ? 'next' : 'prev'
}

/**
 * 纯函数：滑动跟随偏移量。向可翻页方向拖动时返回 -dx（内容跟手），
 * 反方向或已到边界页时钳制为 0（无动作方向的拖动不跟手）。
 */
export function followOffset(
  dx: number,
  canGoNext: boolean,
  canGoPrev: boolean,
): number {
  if (dx < 0 && canGoNext) return -dx
  if (dx > 0 && canGoPrev) return dx
  return 0
}

export interface SwipeNavigationOptions {
  /** 当前页码（0 起） */
  currentPage: number
  /** 总页数；<=1 时整个手势禁用（单页表单不启用） */
  totalPages: number
  /** 翻页回调：传目标页码 */
  onPageChange: (page: number) => void
}

export interface SwipeNavigationState {
  /** 是否正在跟手拖动中 */
  swiping: boolean
  /** 内容跟随偏移（px）：正值=预览上一页方向，负值=下一页方向；0=未跟随 */
  offsetX: number
}

interface SwipeHandlers {
  onTouchStart: (e: ReactTouchEvent) => void
  onTouchMove: (e: ReactTouchEvent) => void
  onTouchEnd: (e: ReactTouchEvent) => void
  onTouchCancel: (e: ReactTouchEvent) => void
}

/**
 * 滑动翻页 hook。把返回的 swipeHandlers 展开到表单内容容器上：
 *   <div {...swipeHandlers}>…</div>
 * 仅 touch 事件驱动——桌面鼠标拖拽不受影响；单页表单（totalPages<=1）完全禁用。
 */
export function useSwipeNavigation({
  currentPage,
  totalPages,
  onPageChange,
}: SwipeNavigationOptions): { swipeHandlers: SwipeHandlers; swipe: SwipeNavigationState } {
  const [swipe, setSwipe] = useState<SwipeNavigationState>({ swiping: false, offsetX: 0 })
  // 触摸起点存 ref：touchmove 高频触发，起点不能走 state
  const startRef = useRef<{ x: number; y: number } | null>(null)

  const onTouchStart = useCallback((e: ReactTouchEvent) => {
    if (totalPages <= 1) return
    if (e.touches.length !== 1) return
    startRef.current = { x: e.touches[0].clientX, y: e.touches[0].clientY }
    setSwipe({ swiping: false, offsetX: 0 })
  }, [totalPages])

  const onTouchMove = useCallback((e: ReactTouchEvent) => {
    const start = startRef.current
    if (!start || e.touches.length !== 1) return
    const dx = e.touches[0].clientX - start.x
    const dy = e.touches[0].clientY - start.y
    // 垂直分量占优 → 放弃跟踪，让位给页面纵向滚动
    if (Math.abs(dy) > Math.abs(dx)) {
      startRef.current = null
      setSwipe({ swiping: false, offsetX: 0 })
      return
    }
    setSwipe({
      swiping: true,
      offsetX: followOffset(dx, currentPage < totalPages - 1, currentPage > 0),
    })
  }, [currentPage, totalPages])

  const finish = useCallback((clientX: number, clientY: number) => {
    const start = startRef.current
    if (!start) return
    startRef.current = null
    const target = resolveSwipeTarget(start.x, start.y, clientX, clientY)
    if (target === 'next' && currentPage < totalPages - 1) {
      onPageChange(currentPage + 1)
    } else if (target === 'prev' && currentPage > 0) {
      onPageChange(currentPage - 1)
    }
    setSwipe({ swiping: false, offsetX: 0 })
  }, [currentPage, totalPages, onPageChange])

  const onTouchEnd = useCallback(
    (e: ReactTouchEvent) => finish(e.changedTouches[0].clientX, e.changedTouches[0].clientY),
    [finish],
  )
  const onTouchCancel = useCallback(() => {
    startRef.current = null
    setSwipe({ swiping: false, offsetX: 0 })
  }, [])

  const swipeHandlers: SwipeHandlers = { onTouchStart, onTouchMove, onTouchEnd, onTouchCancel }

  return { swipeHandlers, swipe }
}
