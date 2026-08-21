// Run65-P8-5：下拉刷新判定（纯函数，供 FormResponsesPage 与内联单测共用）
// 独立成 .ts 文件的原因：jiti 的 import 无法解析含 JSX 字面量的 .tsx（同 P7-3 抽 .shared.ts 的先例）

/** 下拉超过该距离（px）松手才触发刷新 */
export const PULL_REFRESH_THRESHOLD_PX = 70
/** 指示器最大跟手位移（px），超出后阻尼放缓 */
export const PULL_MAX_INDICATOR_PX = 90

/** 纯函数：下拉跟手位移（阻尼：前半程线性减半，超出后缓动） */
export function pullIndicatorOffset(dy: number): number {
  if (dy <= 0) return 0
  const linear = PULL_MAX_INDICATOR_PX * 2
  if (dy <= linear) return dy / 2
  return PULL_MAX_INDICATOR_PX + (dy - linear) * 0.35
}

/** 纯函数：是否达到触发刷新条件（列表置顶 + 距离达标） */
export function shouldTriggerRefresh(atTop: boolean, pullDistance: number): boolean {
  return atTop && pullDistance >= PULL_REFRESH_THRESHOLD_PX
}
