// 全局轻提示（A4）：toast('ok', ...) / toast('err', ...) 任意位置可调，
// ToastHost（components/ui.tsx）挂载后自动接管渲染，4 秒自动消失。
// 独立成模块：避免 ui.tsx 导出非组件破坏 fast-refresh（react-refresh 规则）。
export type ToastKind = 'ok' | 'err'

type ToastPush = (kind: ToastKind, text: string) => void
let push: ToastPush | null = null

/** ToastHost 挂载时注册推送器，卸载时注销 */
export function setToastPush(fn: ToastPush | null) {
  push = fn
}

/** 全局轻提示：toast('ok', '已保存') / toast('err', '保存失败：…') */
export function toast(kind: ToastKind, text: string) {
  if (push) push(kind, text)
}
