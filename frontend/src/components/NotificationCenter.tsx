import { useCallback, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useNavigate } from 'react-router-dom'
import { notificationsApi } from '../api/client'
import { connectSse } from '../lib/sse'
import { toast } from '../lib/toast'
import type { NotificationItem } from '../types'
import EmptyState from './EmptyState'
import { ConfirmDialog } from './ui'

/**
 * F7 站内通知中心：顶栏铃铛 + 未读红点 + 右侧抽屉列表。
 *
 * - 未读数：进入页面拉取 + SSE 实时推送（notification.created → 红点/列表即时刷新；
 *   SSE 断开时降级 30s 轮询兜底）；
 * - 抽屉 360px 右侧滑出（沿用 RunDetailDrawer 玻璃样式），列表可滚动；
 * - 条目点击跳转：schedule_id → /schedules，flow_id → /monitor?flow_id=N，
 *   key_expiring（无关联资源）→ /apikeys；点击即标记已读；
 * - 条目内「已读」按钮 + 顶部「全部已读」；已读/未读样式区分（未读蓝底+红点）。
 *
 * 注意：抽屉用 createPortal 挂到 document.body —— 铃铛在顶栏内，而顶栏
 * ds-glass 带 backdrop-filter，会成为 position:fixed 的包含块，直接把
 * 抽屉 overlay 压缩成顶栏高度；portal 到 body 才能全屏。
 */

/* 相对时间：刚刚 / N 分钟前 / N 小时前 / N 天前 / 月日 */
const fmtTime = (iso: string | null) => {
  if (!iso) return ''
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return ''
  const diff = Date.now() - t
  const min = Math.floor(diff / 60000)
  if (min < 1) return '刚刚'
  if (min < 60) return `${min} 分钟前`
  const h = Math.floor(min / 60)
  if (h < 24) return `${h} 小时前`
  const d = Math.floor(h / 24)
  if (d < 7) return `${d} 天前`
  return new Date(iso).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' })
}

const KIND_META: Record<
  NotificationItem['kind'],
  { label: string; color: string; bg: string; icon: ReactNode }
> = {
  schedule_failed: {
    label: '定时任务失败',
    color: '#fbbf24',
    bg: 'rgba(251,191,36,0.12)',
    icon: (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 3" />
      </svg>
    ),
  },
  key_expiring: {
    label: 'API Key 预警',
    color: '#f59e0b',
    bg: 'rgba(245,158,11,0.12)',
    icon: (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <path d="m21 2-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777Zm0 0L15.5 7.5m0 0 3 3L22 7l-3-3m-3.5 3.5L19 4" />
      </svg>
    ),
  },
  run_failed: {
    label: '运行失败',
    color: '#f87171',
    bg: 'rgba(248,113,113,0.12)',
    icon: (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <circle cx="12" cy="12" r="9" />
        <line x1="15" y1="9" x2="9" y2="15" />
        <line x1="9" y1="9" x2="15" y2="15" />
      </svg>
    ),
  },
}

export default function NotificationCenter() {
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [count, setCount] = useState(0)
  const [items, setItems] = useState<NotificationItem[]>([])
  const [loading, setLoading] = useState(false)

  const refreshCount = useCallback(async () => {
    try {
      const r = await notificationsApi.unreadCount()
      setCount(r.count)
    } catch {
      /* 401 已由 api() 统一处理（清 token 回登录页） */
    }
  }, [])

  // I1 SSE：收到通知事件即时刷红点+列表；SSE 断开时降级 30s 轮询兜底（不双刷）
  const [sseLive, setSseLive] = useState(false)
  // 抽屉开合状态走 ref：SSE 回调里按需刷列表，避免在 setState updater 里做副作用
  const openRef = useRef(open)
  openRef.current = open

  // 进入页面拉取一次；SSE 断开/重连中时每 30s 轮询未读数兜底（连接正常时不启动）
  useEffect(() => {
    refreshCount()
    if (sseLive) return
    const t = setInterval(refreshCount, 30000)
    return () => clearInterval(t)
  }, [sseLive, refreshCount])

  // Esc 关闭抽屉（capture 阶段监听，与 RunDetailDrawer 同款防吞策略）
  useEffect(() => {
    if (!open) return
    const esc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('keydown', esc, true)
    return () => document.removeEventListener('keydown', esc, true)
  }, [open])

  const loadList = useCallback(async () => {
    setLoading(true)
    try {
      setItems(await notificationsApi.list({ limit: 50 }))
    } catch {
      /* 忽略：轮询会在下一次纠正 */
    } finally {
      setLoading(false)
    }
  }, [])

  // I1 SSE：收到通知事件即时刷红点+列表（抽屉开着时）；卸载时断开连接
  useEffect(() => {
    const dispose = connectSse(
      (e) => {
        if (e.type !== 'notification.created') return
        refreshCount()
        if (openRef.current) loadList()
      },
      { onStatusChange: (s) => setSseLive(s === 'open') },
    )
    return dispose
  }, [refreshCount, loadList])

  const openDrawer = () => {
    setOpen(true)
    setItems([]) // 清空上次会话的旧列表：新请求返回前显示骨架，避免闪现旧数据
    loadList()
    refreshCount()
  }

  const markRead = async (id: number) => {
    // 乐观更新：红点与列表立即降，失败由下一次轮询纠正
    setItems((prev) => prev.map((n) => (n.id === id ? { ...n, read: true } : n)))
    setCount((c) => Math.max(0, c - 1))
    try {
      await notificationsApi.markRead(id)
    } catch {
      refreshCount()
    }
  }

  const markAllRead = async () => {
    setItems((prev) => prev.map((n) => ({ ...n, read: true })))
    setCount(0)
    try {
      await notificationsApi.markAllRead()
    } catch {
      refreshCount()
    }
  }

  // P2 清理：清空已读（only_read=true）/ 清理 30 天前（keep_days=30）；未读永不删除
  const [cleanupMode, setCleanupMode] = useState<'read' | 'old' | null>(null)
  const [cleaning, setCleaning] = useState(false)

  const doCleanup = async () => {
    if (!cleanupMode) return
    setCleaning(true)
    try {
      const body =
        cleanupMode === 'read' ? { onlyRead: true } : { keepDays: 30, onlyRead: false }
      const res = await notificationsApi.cleanupNotifications(body)
      setCleanupMode(null)
      toast.success(
        res.deleted > 0
          ? `已清理 ${res.deleted} 条通知，剩余 ${res.remaining} 条`
          : '没有需要清理的通知',
      )
      loadList()
      refreshCount()
    } catch (e: any) {
      toast.error(`清理失败：${e.message}`)
    } finally {
      setCleaning(false)
    }
  }

  /** 条目点击：标记已读 + 跳转目标资源 */
  const jump = (n: NotificationItem) => {
    if (!n.read) markRead(n.id)
    setOpen(false)
    if (n.schedule_id != null) navigate('/schedules')
    else if (n.flow_id != null) navigate(`/monitor?flow_id=${n.flow_id}`)
    else if (n.kind === 'key_expiring') navigate('/apikeys')
  }

  const unreadCount = items.filter((n) => !n.read).length

  return (
    <>
      <button
        onClick={openDrawer}
        className="relative rounded-lg px-2.5 py-[6px] text-(--text-2) transition-colors hover:bg-(--bg3) hover:text-(--text)"
        title={count > 0 ? `未读通知 ${count} 条` : '通知中心'}
        data-testid="notification-bell"
      >
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
          <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" />
          <path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
        </svg>
        {count > 0 && (
          <span
            className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-[#ef4444] px-1 text-[10px] font-semibold leading-none text-white shadow-[0_0_6px_rgba(239,68,68,0.6)]"
            data-testid="notification-badge"
          >
            {count > 99 ? '99+' : count}
          </span>
        )}
      </button>

      {open &&
        createPortal(
          <div
            className="fixed inset-0 z-[100] flex justify-end bg-black/60 backdrop-blur-sm"
            onMouseDown={() => setOpen(false)}
            data-testid="notification-drawer"
          >
          <div
            className="ds-drawer-in motion-reduce:animate-none flex h-full w-[360px] max-w-[94vw] flex-col border-l border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_97%,transparent)] shadow-[-24px_0_60px_rgba(0,0,0,.5)] backdrop-blur-xl"
            onMouseDown={(e) => e.stopPropagation()}
          >
            {/* 头部：标题 + 全部已读 + 关闭 */}
            <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-3">
              <div className="text-[14px] font-semibold text-[var(--text)]">
                通知中心
                {count > 0 && <span className="ml-2 text-[11px] font-normal text-[var(--text-3)]">{count} 条未读</span>}
              </div>
              <div className="flex items-center gap-1">
                <button
                  onClick={markAllRead}
                  disabled={count === 0}
                  className="rounded-md px-2 py-1 text-[11px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)] disabled:cursor-not-allowed disabled:opacity-40"
                  title="全部标为已读"
                  data-testid="notification-read-all"
                >
                  全部已读
                </button>
                <button
                  onClick={() => setOpen(false)}
                  className="rounded-md p-1 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)] active:scale-90"
                  title="关闭（Esc）"
                >
                  <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
                    <path d="M2 2L10 10M10 2L2 10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                  </svg>
                </button>
              </div>
            </div>

            {/* 列表：可滚动 */}
            <div className="flex-1 overflow-y-auto">
              {loading && items.length === 0 ? (
                <div className="space-y-2 p-3">
                  {[0, 1, 2, 3].map((i) => (
                    <div key={i} className="h-14 animate-pulse rounded-lg bg-[var(--bg-hover)]" />
                  ))}
                </div>
              ) : items.length === 0 ? (
                <EmptyState
                  bare
                  compact
                  icon={
                    <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden className="text-[var(--text-3)]">
                      <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" />
                      <path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
                    </svg>
                  }
                  title="暂无通知"
                  description="定时任务失败、API Key 预警、开放端口运行失败都会在这里留痕。"
                />
              ) : (
                items.map((n) => {
                  const meta = KIND_META[n.kind] ?? KIND_META.run_failed
                  return (
                    <div
                      key={n.id}
                      onClick={() => jump(n)}
                      className={`group flex cursor-pointer gap-2.5 border-b border-[var(--border)] px-3.5 py-3 transition-colors hover:bg-[var(--bg-hover)] ${
                        n.read ? '' : 'bg-[color-mix(in_srgb,var(--accent-soft)_40%,transparent)]'
                      }`}
                      data-testid="notification-item"
                      data-read={n.read}
                    >
                      <span
                        className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg"
                        style={{ color: meta.color, background: meta.bg }}
                        title={meta.label}
                      >
                        {meta.icon}
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-start justify-between gap-2">
                          <span
                            className={`truncate text-[12.5px] font-medium ${
                              n.read ? 'text-[var(--text-2)]' : 'text-[var(--text)]'
                            }`}
                          >
                            {n.title}
                          </span>
                          {!n.read && (
                            <span
                              className="mt-1 h-2 w-2 shrink-0 rounded-full bg-[#ef4444] shadow-[0_0_4px_rgba(239,68,68,0.7)]"
                              data-testid="notification-unread-dot"
                            />
                          )}
                        </div>
                        {n.body && (
                          <div className="mt-0.5 line-clamp-2 text-[11px] leading-relaxed text-[var(--text-3)]">{n.body}</div>
                        )}
                        <div className="mt-1 flex items-center justify-between">
                          <span className="text-[10px] text-[var(--text-3)]">{fmtTime(n.created_at)}</span>
                          {!n.read && (
                            <button
                              onClick={(e) => {
                                e.stopPropagation()
                                markRead(n.id)
                              }}
                              className="rounded px-1.5 py-px text-[10px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)]"
                              data-testid="notification-mark-read"
                            >
                              标为已读
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  )
                })
              )}
            </div>
            {/* P2 清理区：清空已读 / 清理 30 天前（未读永不删除，仅本人通知） */}
            <div className="flex items-center justify-between border-t border-[var(--border)] px-4 py-2">
              <span className="text-[10px] text-[var(--text-3)]">清理</span>
              <div className="flex items-center gap-1">
                <button
                  onClick={() => setCleanupMode('read')}
                  disabled={cleaning || !items.some((n) => n.read)}
                  className="rounded-md px-2 py-1 text-[11px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)] disabled:cursor-not-allowed disabled:opacity-40"
                  title="删除全部已读通知（未读保留）"
                  data-testid="notification-cleanup-read"
                >
                  清空已读
                </button>
                <button
                  onClick={() => setCleanupMode('old')}
                  disabled={cleaning}
                  className="rounded-md px-2 py-1 text-[11px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)] disabled:cursor-not-allowed disabled:opacity-40"
                  title="删除 30 天前的已读通知（未读保留）"
                  data-testid="notification-cleanup-old"
                >
                  清理 30 天前
                </button>
              </div>
            </div>
            {unreadCount > 0 && (
              <div className="border-t border-[var(--border)] px-4 py-2 text-[10px] text-[var(--text-3)]">
                点击条目可跳转到对应资源（{unreadCount} 条未读）
              </div>
            )}
          </div>
        </div>,
          document.body,
        )}

      {/* P2 清理二次确认弹窗（防误删；未读不受影响）— portal 到 body：与抽屉同 z-100 时 DOM 靠后在上层，避免被抽屉遮罩拦截点击 */}
      {cleanupMode &&
        createPortal(
          <ConfirmDialog
            title={cleanupMode === 'read' ? '清空已读通知' : '清理 30 天前的已读通知'}
            danger
            confirmText="清理"
            message={
              cleanupMode === 'read'
                ? `将删除全部 ${items.filter((n) => n.read).length} 条已读通知，未读通知不受影响。此操作不可恢复。`
                : '将删除 30 天前的已读通知（保留最近 30 天的已读与全部未读）。此操作不可恢复。'
            }
            onConfirm={doCleanup}
            onClose={() => setCleanupMode(null)}
          />,
          document.body,
        )}
    </>
  )
}
