// SSE 实时事件封装（I1）：EventSource + 指数退避重连（上限 30s）+ last-event-id 续传 + 卸载清理。
//
// 设计说明：
// - EventSource 无法自定义请求头，token 走查询参数（后端 /api/events 同时认
//   Authorization 头与 ?token=，EventSource 场景用后者）；
// - 重连由本模块手动调度：原生自动重连的间隔不可控（受服务端 retry 字段），
//   手动断开后按 1s→2s→4s→…→封顶 30s 指数退避重连；
// - 每次重连把最近收到的事件 seq 作为 last_event_id 查询参数带上，服务端
//   从环形缓冲按增量补发（断线期间的事件不丢）；
// - onStatusChange 通知连接状态：'open' 时消费方可暂停降级轮询，其余状态
//   恢复轮询兜底（「不双刷」约定由消费方实现）。
import { apiReady, getApiBase, getToken } from '../api/client'

export interface SseEvent<T = any> {
  seq: number
  type: string
  created_at: string
  data: T
}

export type SseStatus = 'connecting' | 'open' | 'closed'

export interface SseOptions {
  /** 状态变化回调：open 时暂停降级轮询，非 open 时恢复轮询兜底 */
  onStatusChange?: (status: SseStatus) => void
}

const BASE_RETRY_MS = 1000
const MAX_RETRY_MS = 30000

export function connectSse(
  onEvent: (e: SseEvent) => void,
  opts: SseOptions = {},
): () => void {
  let es: EventSource | null = null
  let disposed = false
  let retryMs = BASE_RETRY_MS
  let lastEventId = ''

  const emit = (status: SseStatus) => opts.onStatusChange?.(status)

  const open = async () => {
    if (disposed) return
    emit('connecting')
    const token = getToken()
    if (!token) {
      // 未登录（登录页/登出瞬间）：不建连，等下一次显式连接或卸载
      emit('closed')
      return
    }
    await apiReady // Tauri 桌面端需等 Rust 侧解析 API 地址
    if (disposed) return
    const params = new URLSearchParams({ token })
    if (lastEventId) params.set('last_event_id', lastEventId)
    const url = `${getApiBase() || ''}/api/events?${params.toString()}`
    es = new EventSource(url)
    es.onopen = () => {
      retryMs = BASE_RETRY_MS // 连接成功：退避归零
      emit('open')
    }
    es.onmessage = (msg) => {
      try {
        const e = JSON.parse(msg.data) as SseEvent
        lastEventId = String(e.seq)
        onEvent(e)
      } catch {
        /* 解析失败忽略（心跳注释不会走到 message 事件） */
      }
    }
    es.onerror = () => {
      es?.close()
      es = null
      if (disposed) return
      emit('closed')
      setTimeout(open, retryMs)
      retryMs = Math.min(retryMs * 2, MAX_RETRY_MS)
    }
  }

  open()

  // 组件卸载清理：断开连接并阻止后续重连
  return () => {
    disposed = true
    es?.close()
    es = null
    emit('closed')
  }
}
