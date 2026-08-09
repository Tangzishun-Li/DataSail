// 全局 Toast 轻量 API：向 window 派发 CustomEvent，由 <ToastHost />（App 根部已挂载）消费。
// 任意位置可用（包括非组件代码）：import { toast } from '../lib/toast'
export type ToastType = 'success' | 'error' | 'info'

export const TOAST_EVENT = 'datasail:toast'
export const TOAST_DEFAULT_DURATION = 3000

export interface ToastDetail {
  type: ToastType
  text: string
  duration?: number
}

function show(type: ToastType, text: string, duration?: number) {
  window.dispatchEvent(
    new CustomEvent<ToastDetail>(TOAST_EVENT, {
      detail: { type, text, duration: typeof duration === 'number' && duration > 0 ? duration : TOAST_DEFAULT_DURATION },
    })
  )
}

// 兼容审计批次（A4）的函数式调用：toast('ok'|'err', text)；新代码用 toast.success/error/info
export const toast = Object.assign(
  function toast(kind: 'ok' | 'err' | 'success' | 'error' | 'info', text: string, duration?: number) {
    show(kind === 'ok' ? 'success' : kind === 'err' ? 'error' : kind, text, duration)
  },
  {
    success: (text: string, duration?: number) => show('success', text, duration),
    error: (text: string, duration?: number) => show('error', text, duration),
    info: (text: string, duration?: number) => show('info', text, duration),
  }
)
