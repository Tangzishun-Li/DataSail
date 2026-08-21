/**
 * useSwipeNavigation.test.ts — P8-5 手势操作内联单元测试。
 *
 * 仓库无 vitest（轨道文本锁定技术栈），遵循 healthcheck.test.ts / FormEmbedPreviewPage.test.tsx
 * 的内联断言风格：纯函数逻辑（阈值判定/方向判定/边界钳制/下拉刷新判定）直接断言；
 * React hook 的事件接线由 tsc 类型检查 + 真机手势冒烟覆盖。
 *
 * 用法：cd frontend && npx jiti src/__tests__/useSwipeNavigation.test.ts
 */
import {
  SWIPE_THRESHOLD_PX,
  SWIPE_AXIS_RATIO,
  resolveSwipeTarget,
  followOffset,
} from '../lib/useSwipeNavigation'
import {
  PULL_REFRESH_THRESHOLD_PX,
  pullIndicatorOffset,
  shouldTriggerRefresh,
} from '../lib/pullToRefresh'

let passed = 0
let failed = 0

function assert(name: string, ok: boolean, detail = '') {
  if (ok) {
    passed++
    console.log(`  PASS ${name}`)
  } else {
    failed++
    console.log(`  FAIL ${name}${detail ? ' [' + detail + ']' : ''}`)
  }
}

// ---------- 阈值判定（resolveSwipeTarget） ----------

// 水平位移未超过 60px → 不翻页
assert('位移=60px 不触发（阈值边界取等不触发）', resolveSwipeTarget(200, 300, 140, 300) === null)
assert('位移=61px 触发 next', resolveSwipeTarget(200, 300, 139, 300) === 'next')
assert(`常量阈值为 60px`, SWIPE_THRESHOLD_PX === 60)

// ---------- 方向判定 ----------

// 左滑（dx<0）→ next；右滑（dx>0）→ prev
assert('左滑 → next', resolveSwipeTarget(200, 300, 100, 300) === 'next')
assert('右滑 → prev', resolveSwipeTarget(100, 300, 220, 300) === 'prev')

// 斜向：|dx| 必须 > |dy|×1.5，否则让位给纵向滚动
assert('斜向 dx=100/dy=80 不触发（1.25 < 1.5）', resolveSwipeTarget(200, 300, 100, 380) === null)
assert('斜向 dx=120/dy=70 触发 next（1.71 > 1.5）', resolveSwipeTarget(200, 300, 80, 370) === 'next')
assert('垂直滑动 dy=100 不触发', resolveSwipeTarget(200, 300, 200, 400) === null)
assert('垂直滑动 dy=-100（上滑）不触发', resolveSwipeTarget(200, 300, 200, 200) === null)
assert(`方向系数为 1.5`, SWIPE_AXIS_RATIO === 1.5)

// ---------- 跟随偏移（followOffset） ----------

assert('左滑跟手：offset 为正（内容右移预览下一页）', followOffset(-40, true, true) === 40)
assert('右滑跟手：offset 为正（内容右移预览上一页）', followOffset(30, true, true) === 30)
assert('首页左滑仍跟手（有下一页）', followOffset(-50, true, false) === 50)
assert('末页左滑不跟手（无下一页，钳制 0）', followOffset(-50, false, true) === 0)
assert('首页右滑不跟手（无上一页，钳制 0）', followOffset(50, true, false) === 0)
assert('dx=0 时 offset=0', followOffset(0, true, true) === 0)

// ---------- 边界页不动（hook 的翻页守卫与 followOffset 同一规则，这里验证组合语义） ----------

// 模拟 hook 内 finish 判定：target='prev' 且 currentPage=0 → 不调用 onPageChange
function simulateFinish(currentPage: number, totalPages: number, startX: number, endX: number): number | null {
  const target = resolveSwipeTarget(startX, 300, endX, 300)
  if (target === 'next' && currentPage < totalPages - 1) return currentPage + 1
  if (target === 'prev' && currentPage > 0) return currentPage - 1
  return null // 无动作
}
assert('首页右滑无动作', simulateFinish(0, 3, 100, 220) === null)
assert('末页左滑无动作', simulateFinish(2, 3, 200, 100) === null)
assert('中间页左滑 → 页码+1', simulateFinish(1, 3, 200, 100) === 2)
assert('中间页右滑 → 页码-1', simulateFinish(1, 3, 100, 220) === 0)
assert('单页表单（totalPages=1）左右滑均无动作',
  simulateFinish(0, 1, 200, 100) === null && simulateFinish(0, 1, 100, 220) === null)

// ---------- 下拉刷新（FormResponsesPage 导出的纯函数） ----------

assert(`下拉刷新阈值为 70px`, PULL_REFRESH_THRESHOLD_PX === 70)
assert('未达阈值不刷新', shouldTriggerRefresh(true, PULL_REFRESH_THRESHOLD_PX - 1) === false)
assert('达到阈值且置顶 → 刷新', shouldTriggerRefresh(true, PULL_REFRESH_THRESHOLD_PX) === true)
assert('未置顶即使距离达标也不刷新', shouldTriggerRefresh(false, 200) === false)
assert('上拉（dy<0）指示器位移为 0', pullIndicatorOffset(-10) === 0)
assert('下拉 40px → 指示器 20px（阻尼减半）', pullIndicatorOffset(40) === 20)
assert('下拉 180px → 指示器 90px（线性段终点）', pullIndicatorOffset(180) === 90)
assert('下拉 280px → 指示器 125px（缓动段 90+35）', pullIndicatorOffset(280) === 125)

// ---------- 结果 ----------

console.log(`\n${passed} passed, ${failed} failed`)
if (failed > 0) process.exit(1)
