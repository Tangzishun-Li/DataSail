import { useCallback, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useNavigate } from 'react-router-dom'
import { notificationsApi } from '../api/client'
import {
  KIND_LABELS,
  NOTIFICATION_KINDS,
  NOTIFY_PREFS_CHANGED,
  fireBrowserNotification,
  fireDesktopNotification,
  getLastFiredNotificationId,
  getNotifyKindPrefs,
  getSoundEnabled,
  getSystemNotify,
  playNotificationSound,
  setLastFiredNotificationId,
  setSoundEnabled,
} from '../lib/notifyPrefs'
import type { KindPrefs, NotificationKind } from '../lib/notifyPrefs'
import { connectSse } from '../lib/sse'
import { fmtRelativeShort } from '../lib/time'
import { toast } from '../lib/toast'
import type { NotificationItem } from '../types'
import EmptyState from './EmptyState'
import { ConfirmDialog, Toggle } from './ui'

/** 类型元信息（标签/配色/图标）：label 与 lib/notifyPrefs 的 KIND_LABELS 同源 */
const NOTIFICATION_KIND_META: Record<
  NotificationItem['kind'],
  { label: string; color: string; bg: string; icon: ReactNode }
> = {
  schedule_failed: {
    label: KIND_LABELS.schedule_failed,
    color: '#fbbf24',
    bg: 'rgba(251,191,36,0.12)',
    icon: (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 3" />
      </svg>
    ),
  },
  // Run30-F：连续失败达阈值自动暂停（熔断）
  schedule_auto_paused: {
    label: KIND_LABELS.schedule_auto_paused,
    color: '#f87171',
    bg: 'rgba(248,113,113,0.12)',
    icon: (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <circle cx="12" cy="12" r="9" />
        <line x1="8" y1="9" x2="8" y2="15" />
        <line x1="12" y1="9" x2="12" y2="15" />
      </svg>
    ),
  },
  // Run39-B：Webhook 连续失败达阈值自动停用（熔断）
  webhook_auto_disabled: {
    label: KIND_LABELS.webhook_auto_disabled,
    color: '#f87171',
    bg: 'rgba(248,113,113,0.12)',
    icon: (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <path d="M12 2v6m0 4v10M4.9 5.6l4.2 4.2M14.9 14.2l4.2 4.2M2 12h6m8 0h6" />
      </svg>
    ),
  },
  key_expiring: {
    label: KIND_LABELS.key_expiring,
    color: '#f59e0b',
    bg: 'rgba(245,158,11,0.12)',
    icon: (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <path d="m21 2-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777Zm0 0L15.5 7.5m0 0 3 3L22 7l-3-3m-3.5 3.5L19 4" />
      </svg>
    ),
  },
  run_failed: {
    label: KIND_LABELS.run_failed,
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
  // Run46-E：测试用例回归失败（一键回归 / 单用例运行；玫红与 run_failed 区分）
  testcase_failed: {
    label: KIND_LABELS.testcase_failed,
    color: '#fb7185',
    bg: 'rgba(251,113,133,0.12)',
    icon: (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <path d="m3 17 2 2 4-4" />
        <path d="m3 7 2 2 4-4" />
        <path d="M13 6h8" />
        <path d="M13 12h8" />
        <path d="M13 18h8" />
      </svg>
    ),
  },
  // Run41-E：调度运行行数差异告警（数据对账；橙色与失败红区分）
  row_change: {
    label: KIND_LABELS.row_change,
    color: '#fb923c',
    bg: 'rgba(251,146,60,0.12)',
    icon: (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <rect x="4" y="12" width="4" height="8" rx="1" />
        <rect x="10" y="7" width="4" height="13" rx="1" />
        <rect x="16" y="3" width="4" height="17" rx="1" />
      </svg>
    ),
  },
  // Run36-A：管理员强制下线等系统级事件（信息蓝，与失败类红色区分）
  system: {
    label: KIND_LABELS.system,
    color: '#60a5fa',
    bg: 'rgba(96,165,250,0.12)',
    icon: (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <path d="M12 8v4l3 3" />
        <path d="M3.05 11a9 9 0 1 1 17.9 0" />
        <circle cx="12" cy="12" r="9" opacity="0.4" />
      </svg>
    ),
  },
  // Run44-B：调度「跳过下一次运行」被 cron 触发消费（信息蓝快进图标，与 system 区分）
  schedule_skipped: {
    label: KIND_LABELS.schedule_skipped,
    color: '#60a5fa',
    bg: 'rgba(96,165,250,0.12)',
    icon: (
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <path d="m4 5 8 7-8 7V5Z" />
        <path d="m13 5 8 7-8 7V5Z" />
      </svg>
    ),
  },
}

/**
 * F7 站内通知中心：顶栏铃铛 + 未读红点 + 右侧抽屉列表。
 *
 * - 未读数：进入页面拉取 + SSE 实时推送（notification.created → 红点/列表即时刷新；
 *   SSE 断开时降级 30s 轮询兜底）；
 * - 抽屉 360px 右侧滑出（沿用 RunDetailDrawer 玻璃样式），列表可滚动；
 * - 条目点击跳转：schedule_id → /schedules，flow_id → /monitor?flow_id=N，
 *   testcase_failed（Run46-E）→ /flows/:id（该流程编辑器），
 *   key_expiring（无关联资源）→ /apikeys；点击即标记已读；
 * - 条目内「已读」按钮 + 顶部「全部已读」；已读/未读样式区分（未读蓝底+红点）；
 * - 游标分页：首屏最新 50 条，底部「加载更早」按 before_id 追加下一页，
 *   has_more=false 时显示「已显示全部」；新通知 SSE 推送后重置回最新一页；
 * - Run21-C「全部 / 未读」筛选 tab：未读 tab 请求带 unread_only=1，切换即重置
 *   游标分页；未读 tab 下 SSE 新通知（未读）顶部即时插入，全部 tab 行为不变；
 * - Run24-B「全部 / 未读 / 定时任务失败 / 运行失败 / API Key 预警」五档：类型 tab
 *   请求带 kind 参数（KIND_META key 复用），切换同样重置分页；类型 tab 下 SSE
 *   新通知按 kind 匹配才顶部插入、不匹配不插入；各类型 tab 显示该类型未读角标
 *   （后端 unread-count?kind= 计数），类型筛选与未读语义可叠加（未读且该类型）。
 * - Run31-E 通知偏好：设置页按类型开关站内通知（localStorage），关闭的类型
 *   在列表/未读计数/类型 tab 中全部过滤不显示（后端不落库，通知写入链路零改动）；
 *   类型开关同时门控浏览器系统通知（System Notification：title=类型文案、
 *   body=内容摘要，点击聚焦窗口并打开通知中心），SSE 实时事件 + SSE 断开时
 *   30s 轮询兜底都会补发，已见游标（localStorage）去重避免重复弹。
 * - Run36-C 关键词搜索：搜索框输入 ≥1 字符防抖 300ms 走后端 keyword 参数
 *   （LIKE 子串匹配 title/body），搜索范围 = 当前 tab（与 unread/kind 叠加，
 *   支持「加载更早」翻页）；搜索激活时 SSE 新通知不改列表（未必命中关键词），
 *   清空搜索回完整列表；无命中显示「没有匹配的通知」空态。
 * - Run43-B 声音提示：抽屉底部「声音提示」开关（localStorage sound_enabled，
 *   默认开）。SSE/轮询拉到新到达通知时（已见游标去重后）若开关开启且类型未
 *   关闭 → Web Audio 播放短提示音（440Hz+660Hz 双音，无外部资源）；首登/重放
 *   历史事件不响（会话响铃下界），已读/批量已读/清理不触发。
 *
 * 注意：抽屉用 createPortal 挂到 document.body —— 铃铛在顶栏内，而顶栏
 * ds-glass 带 backdrop-filter，会成为 position:fixed 的包含块，直接把
 * 抽屉 overlay 压缩成顶栏高度；portal 到 body 才能全屏。
 */

export default function NotificationCenter() {
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [count, setCount] = useState(0)
  const [items, setItems] = useState<NotificationItem[]>([])
  const [loading, setLoading] = useState(false)
  const [hasMore, setHasMore] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  // Run24-B：筛选 tab —— 'all' 不过滤；'unread' 带 unread_only=1；类型 tab 带 kind
  type TabId = 'all' | 'unread' | NotificationItem['kind']
  const [tab, setTab] = useState<TabId>('all')
  // Run36-C：关键词搜索——searchInput 为输入框原始值，keyword 为已应用（防抖后）的关键词；
  // 搜索走后端 keyword 参数（保留 tab 语义：搜索范围 = 当前 tab，且支持「加载更早」翻页）。
  const [searchInput, setSearchInput] = useState('')
  const [keyword, setKeyword] = useState('')
  // 类型 tab 的未读角标：后端 unread-count?kind= 按类型计数（打开/SSE/已读时刷新）
  const [kindCounts, setKindCounts] = useState<Record<NotificationItem['kind'], number>>({
    schedule_failed: 0,
    schedule_auto_paused: 0,
    webhook_auto_disabled: 0,
    run_failed: 0,
    testcase_failed: 0,
    row_change: 0,
    schedule_skipped: 0,
    key_expiring: 0,
    system: 0,
  })

  // Run31-E：类型开关（localStorage；设置页写入后经 NOTIFY_PREFS_CHANGED / storage 事件同步）。
  const [kindPrefs, setKindPrefs] = useState<KindPrefs>(getNotifyKindPrefs)

  // Run43-B：声音提示开关（localStorage；默认开，与类型开关同区展示在抽屉底部）。
  const [soundOn, setSoundOn] = useState(getSoundEnabled)

  // Run33-C：新消息入场动画 + 未读强调。
  // - freshIds：应播放入场动画（滑入+淡入）的条目 id 集合 —— SSE prepend 或
  //   抽屉首次加载的「新条目」；class 常驻元素，key=id 重挂载即重播；
  // - flashIds：应短暂高亮（accent-soft 闪烁→淡回 1.2s）的条目 id 集合 ——
  //   仅 SSE 实时到达且未读的条目；onAnimationEnd 摘除（短暂存在后消退）；
  // - reduceMotion：prefers-reduced-motion 命中时直出终态，任何动画 class
  //   都不进 DOM（全局 CSS 仅把动画压到 0.01ms，class 仍会存在，故需 JS 门控）。
  const [freshIds, setFreshIds] = useState<Set<number>>(() => new Set())
  const [flashIds, setFlashIds] = useState<Set<number>>(() => new Set())
  const [reduceMotion, setReduceMotion] = useState(
    () => typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches,
  )
  const reduceMotionRef = useRef(reduceMotion)
  reduceMotionRef.current = reduceMotion
  useEffect(() => {
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)')
    const onChange = () => setReduceMotion(mq.matches)
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])

  // Run33-C：SSE 实时到达的条目 → 进 fresh（入场动画）与 flash（未读强调）集合。
  // 集合去重后仍重建 Set 触发重渲染；reduced-motion 下不标记（class 不进 DOM）。
  const markArrived = useCallback((n: NotificationItem) => {
    if (reduceMotionRef.current) return
    setFreshIds((prev) => (prev.has(n.id) ? prev : new Set(prev).add(n.id)))
    if (!n.read) setFlashIds((prev) => (prev.has(n.id) ? prev : new Set(prev).add(n.id)))
  }, [])

  // Run31-E：未读计数按「已启用类型」求和——一次并行拉取四种类型，
  // 同时驱动铃铛总数与类型 tab 角标；关闭的类型不计数、不展示。
  const refreshCounts = useCallback(async () => {
    try {
      const counts = await Promise.all(NOTIFICATION_KINDS.map((k) => notificationsApi.unreadCount(k)))
      const map: Record<NotificationKind, number> = {
        schedule_failed: 0,
        schedule_auto_paused: 0,
        webhook_auto_disabled: 0,
        run_failed: 0,
        testcase_failed: 0,
        row_change: 0,
        schedule_skipped: 0,
        key_expiring: 0,
        system: 0,
      }
      NOTIFICATION_KINDS.forEach((k, i) => {
        map[k] = counts[i].count
      })
      setKindCounts(map)
      const prefs = getNotifyKindPrefs()
      setCount(NOTIFICATION_KINDS.reduce((sum, k) => sum + (prefs[k] === false ? 0 : map[k]), 0))
    } catch {
      /* 401 已由 api() 统一处理（清 token 回登录页） */
    }
  }, [])

  // 同步后立即重算未读计数：设置页开关变化即时反映到铃铛角标/类型角标。
  useEffect(() => {
    const sync = () => {
      setKindPrefs(getNotifyKindPrefs())
      setSoundOn(getSoundEnabled())
      refreshCounts()
    }
    window.addEventListener(NOTIFY_PREFS_CHANGED, sync)
    window.addEventListener('storage', sync)
    return () => {
      window.removeEventListener(NOTIFY_PREFS_CHANGED, sync)
      window.removeEventListener('storage', sync)
    }
  }, [refreshCounts])

  // Run24-B：tab 顺序「全部 / 未读 / 定时任务失败 / 定时任务自动暂停 / 运行失败 / API Key 预警」；
  // Run31-E：关闭的类型 tab 隐藏（该类型站内通知已整体过滤，留空 tab 无意义）
  const TABS: { id: TabId; label: string }[] = [
    { id: 'all', label: '全部' },
    { id: 'unread', label: '未读' },
    ...NOTIFICATION_KINDS.filter((k) => kindPrefs[k] !== false).map((k) => ({
      id: k,
      label: NOTIFICATION_KIND_META[k].label,
    })),
  ]

  // I1 SSE：收到通知事件即时刷红点+列表；SSE 断开时降级 30s 轮询兜底（不双刷）
  const [sseLive, setSseLive] = useState(false)
  // 抽屉开合状态走 ref：SSE 回调里按需刷列表，避免在 setState updater 里做副作用
  const openRef = useRef(open)
  openRef.current = open
  // Run33-C：tab / kindPrefs 同样走 ref —— SSE 连接必须跨 tab 切换存活
  // （若依赖 tab 重建 EventSource，新连接不带 last_event_id，环形缓冲会整段
  // 重放，把发布时快照（read=false）的旧事件重新 prepend 进未读 tab）。
  const tabRef = useRef(tab)
  tabRef.current = tab
  const kindPrefsRef = useRef(kindPrefs)
  kindPrefsRef.current = kindPrefs
  // Run36-C：keyword 走 ref——SSE 回调/loadMore 需要读「当前生效」的关键词判断搜索态
  const keywordRef = useRef(keyword)
  keywordRef.current = keyword
  // Run43-B：响铃下界——本会话「首次加载时的最大通知 id」（SSE 连接前拉取）。
  // SSE 首连环形缓冲补发的历史事件 id 不高于该下界 → 不响铃（首登不响，
  // 避免页面加载即响）；此后到达的通知 id 恒大于下界，正常响铃。
  const ringFloorRef = useRef(0)

  // Run31-E：浏览器系统通知（SSE 实时事件与轮询兜底统一入口）。
  // 已见游标（localStorage 持久化）去重：重连补发 / 轮询重复看到同一批不重复弹；
  // 游标在每次收到事件时推进（即使未弹），重新开启开关后只弹新产生的通知。
  // 类型开关同时门控系统弹窗：关闭某类型 = 站内不显示、也不弹系统通知。
  // Run43-B：声音提示挂同一入口——SSE/轮询拉到的新到达通知都响铃；门控 =
  // sound_enabled 且类型未关闭且 id 高于会话响铃下界（首登重放不响）。
  const maybeFireSystemNotification = useCallback((n: NotificationItem) => {
    const id = Number(n.id)
    if (id <= getLastFiredNotificationId()) return
    setLastFiredNotificationId(id)
    const kindOn = getNotifyKindPrefs()[n.kind] !== false
    if (kindOn && id > ringFloorRef.current && getSoundEnabled()) {
      playNotificationSound()
    }
    if (!getSystemNotify() || !kindOn) return
    void fireBrowserNotification(n, () => {
      window.focus()
      window.dispatchEvent(new Event('datasail:open-notification-center'))
    })
    fireDesktopNotification(n)
  }, [])

  // 进入页面拉取一次；SSE 断开/重连中时每 30s 轮询兜底（连接正常时不启动）。
  // Run31-E：兜底轮询同时拉取最新一条未读补发系统通知（已见游标去重，不重复弹）。
  useEffect(() => {
    refreshCounts()
    if (sseLive) return
    const t = setInterval(() => {
      refreshCounts()
      notificationsApi
        .list({ limit: 1, unread_only: true })
        .then((r) => {
          const top = r.items[0]
          if (top) maybeFireSystemNotification(top)
        })
        .catch(() => {
          /* 忽略：下一次轮询纠正 */
        })
    }, 30000)
    return () => clearInterval(t)
  }, [sseLive, refreshCounts, maybeFireSystemNotification])

  // Esc 关闭抽屉（capture 阶段监听，与 RunDetailDrawer 同款防吞策略）。
  // Run36-C：焦点在搜索框时 Esc 只清空搜索词、不关闭抽屉（输入中误关抽屉会丢上下文）。
  useEffect(() => {
    if (!open) return
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      const t = e.target
      if (t instanceof HTMLElement && t.closest('[data-testid="notification-search"]')) return
      setOpen(false)
    }
    document.addEventListener('keydown', esc, true)
    return () => document.removeEventListener('keydown', esc, true)
  }, [open])

  // 首屏 / 刷新：回到最新一页（新通知 SSE 推送后同样重置分页状态）。
  // t 显式传参：切换 tab 后立刻调用时避免 setState 闭包读到旧 tab（默认取当前 tab）。
  // Run31-E：按类型开关前端过滤（关闭的类型不显示；后端不落库，行数据完整保留）。
  // Run33-C：markFresh=true（仅抽屉打开时）→ 本次加载的条目视为「新条目」，
  // 全部进 freshIds 播放入场动画；切换 tab 不传（旧条目不重播）。
  // tab/kindPrefs 经 ref 读取（deps 恒空 → 函数身份稳定 → SSE 连接不因
  // 身份变化重建，避免环形缓冲整段重放）。
  // Run36-C：kw 显式传参（防抖回调 setKeyword 后立即调用时，ref 尚未同步到新值），
  // 缺省取 keywordRef.current——切 tab / 打开抽屉时沿用当前搜索词（搜索范围 = 当前 tab）。
  const loadList = useCallback(
    async (t: TabId = tabRef.current, markFresh = false, kw: string = keywordRef.current) => {
      const prefs = kindPrefsRef.current
      setLoading(true)
      try {
        const r = await notificationsApi.list({
          limit: 50,
          unread_only: t === 'unread',
          kind: t === 'all' || t === 'unread' ? undefined : t,
          keyword: kw || undefined,
        })
        const list = r.items.filter((n) => prefs[n.kind] !== false)
        setItems(list)
        if (markFresh && !reduceMotionRef.current) {
          setFreshIds((prev) => {
            const s = new Set(prev)
            for (const n of list) s.add(n.id)
            return s
          })
        }
        setHasMore(r.has_more)
      } catch {
        /* 忽略：轮询会在下一次纠正 */
      } finally {
        setLoading(false)
      }
    },
    [],
  )

  // 加载更早：游标 = 当前最后一条 id；追加期间按钮 loading；追加后保持滚动位置
  // Run36-C：搜索激活时同样带 keyword（搜索 + 翻页可叠加）
  const loadMore = useCallback(async () => {
    const last = items[items.length - 1]
    if (!last || loadingMore) return
    const curTab = tabRef.current
    const prefs = kindPrefsRef.current
    setLoadingMore(true)
    try {
      const r = await notificationsApi.list({
        limit: 50,
        unread_only: curTab === 'unread',
        kind: curTab === 'all' || curTab === 'unread' ? undefined : curTab,
        keyword: keywordRef.current || undefined,
        before_id: last.id,
      })
      setItems((prev) => [...prev, ...r.items.filter((n) => prefs[n.kind] !== false)])
      setHasMore(r.has_more)
    } catch {
      /* 忽略：可再次点击重试 */
    } finally {
      setLoadingMore(false)
    }
  }, [items, loadingMore])

  // 切换筛选 tab（全部/未读/类型）：清空旧列表防闪现，从第一页重新加载（游标分页重置）
  const switchTab = (t: TabId) => {
    if (t === tab) return
    setTab(t)
    setItems([])
    setHasMore(false)
    loadList(t)
  }

  // Run36-C：关键词搜索防抖——输入 ≥1 字符（trim 后）300ms 才应用关键词并重拉列表；
  // 应用即重置游标分页回最新一页（与切 tab 同款：清列表 → 骨架 → 重拉）；
  // 与已生效 keyword 相同（清空到空串 / 输入未变化）跳过，避免无谓请求；
  // 搜索范围 = 当前 tab（loadList 内部仍按 tabRef 带 unread_only/kind）。
  useEffect(() => {
    const k = searchInput.trim()
    if (k === keywordRef.current) return
    const t = setTimeout(() => {
      setKeyword(k)
      setItems([])
      setHasMore(false)
      loadList(tabRef.current, false, k)
    }, 300)
    return () => clearTimeout(t)
  }, [searchInput, loadList])

  // I1 SSE：收到通知事件即时刷红点+列表（抽屉开着时）；卸载时断开连接。
  // Run31-E：新通知同时补发浏览器系统通知（类型开关门控），未读 tab 插入前过滤
  // 关闭的类型（全部 tab 走 loadList 已含过滤）。
  // Run33-C：SSE 实时到达 → markArrived 进 fresh/flash 集合，条目入场即带
  // 动画与未读高亮；「全部」tab 走 loadList 回最新一页（新条目在顶部）。
  // Run43-B：连接前先拉「当前最大通知 id」作响铃下界（首登不响：环形缓冲
  // 首连补发的历史事件 id 不高于下界；此后到达的新通知正常响铃）。
  // tab / kindPrefs / loadList 均经 ref/稳定身份读取：连接只在挂载时建立一次，
  // 切换 tab 不重建 EventSource（重建会丢 last_event_id → 环形缓冲整段重放，
  // 旧事件（read=false 快照）被重新 prepend 进未读 tab）。
  useEffect(() => {
    let disposed = false
    let disposeSse: (() => void) | null = null
    void (async () => {
      try {
        const r = await notificationsApi.list({ limit: 1 })
        if (disposed) return
        const top = r.items[0]
        if (top && Number(top.id) > ringFloorRef.current) {
          ringFloorRef.current = Number(top.id)
        }
      } catch {
        /* 下界拉取失败：不设限（仅首登去重失效，不阻断连接） */
      }
      if (disposed) return
      disposeSse = connectSse(
        (e) => {
          if (e.type !== 'notification.created') return
          const n = e.data as NotificationItem
          const curTab = tabRef.current
          maybeFireSystemNotification(n)
          refreshCounts()
          if (!openRef.current) return
          if (keywordRef.current) {
            // Run36-C：搜索激活时不改列表——新通知未必命中关键词（列表由后端
            // keyword 过滤，本地插入会破坏「结果集 = 服务端匹配」的一致性）；
            // 计数照常刷新，用户清空搜索/切换 tab 后自然回到完整列表。
            return
          }
          if (curTab === 'unread') {
            // 未读 tab：新通知未读 → 顶部即时插入（SSE payload 与列表行同构）；
            // 防御去重（重连补发场景），已读通知（创建即未读，理论不发生）不插入
            if (!n.read && kindPrefsRef.current[n.kind] !== false) {
              markArrived(n)
              setItems((prev) => (prev.some((x) => x.id === n.id) ? prev : [n, ...prev]))
            }
          } else if (curTab === 'all') {
            markArrived(n)
            loadList() // 全部 tab：行为不变，回到最新一页
          } else if (n.kind === curTab && !n.read) {
            // Run24-B 类型 tab：按 kind 匹配才顶部插入，不匹配不插入
            markArrived(n)
            setItems((prev) => (prev.some((x) => x.id === n.id) ? prev : [n, ...prev]))
          }
        },
        { onStatusChange: (s) => setSseLive(s === 'open') },
      )
    })()
    return () => {
      disposed = true
      disposeSse?.()
    }
  }, [refreshCounts, loadList, maybeFireSystemNotification, markArrived])

  const openDrawer = () => {
    setOpen(true)
    setItems([]) // 清空上次会话的旧列表：新请求返回前显示骨架，避免闪现旧数据
    loadList(tab, true) // Run33-C：首次加载的条目视为「新条目」，播放入场动画
    refreshCounts()
  }

  // Run28-A：工作台「待办与风险」未读通知卡片 → 全局事件打开抽屉
  // （跨组件松耦合：Dashboard 不持有本组件状态，只发事件，订阅即开）
  useEffect(() => {
    window.addEventListener('datasail:open-notification-center', openDrawer)
    return () => window.removeEventListener('datasail:open-notification-center', openDrawer)
  }, [openDrawer])

  const markRead = async (id: number) => {
    const target = items.find((n) => n.id === id)
    const wasUnread = !!target && !target.read
    // 乐观更新：红点与列表立即降，失败由下一次轮询纠正
    // Run33-C：已读即摘除入场/高亮 class（单条已读后高亮消退）
    setFreshIds((prev) => {
      if (!prev.has(id)) return prev
      const s = new Set(prev)
      s.delete(id)
      return s
    })
    setFlashIds((prev) => {
      if (!prev.has(id)) return prev
      const s = new Set(prev)
      s.delete(id)
      return s
    })
    if (tab === 'unread') {
      // 未读 tab：已读即从列表移除（与后端 unread_only 口径一致）
      setItems((prev) => prev.filter((n) => n.id !== id))
    } else {
      // 全部 / 类型 tab：条目保留，仅样式转已读
      setItems((prev) => prev.map((n) => (n.id === id ? { ...n, read: true } : n)))
    }
    if (wasUnread) {
      setCount((c) => Math.max(0, c - 1))
      if (target) {
        // Run24-B：该类型的未读角标同步减一
        setKindCounts((prev) => ({ ...prev, [target.kind]: Math.max(0, prev[target.kind] - 1) }))
      }
    }
    try {
      await notificationsApi.markRead(id)
    } catch {
      refreshCounts()
    }
  }

  const markAllRead = async () => {
    if (tab === 'unread') {
      setItems([]) // 未读 tab：全部已读后列表清空 → 空态「没有未读通知」
    } else {
      setItems((prev) => prev.map((n) => ({ ...n, read: true })))
    }
    // Run33-C：全部已读 → 高亮/入场 class 全量消退
    setFreshIds(new Set())
    setFlashIds(new Set())
    setCount(0)
    setKindCounts({ schedule_failed: 0, schedule_auto_paused: 0, webhook_auto_disabled: 0, run_failed: 0, row_change: 0, schedule_skipped: 0, key_expiring: 0, system: 0, testcase_failed: 0 }) // 后端 read-all 全局生效；Run46-E 补 testcase_failed 键（INTEG 修复）
    try {
      await notificationsApi.markAllRead()
    } catch {
      refreshCounts()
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
      refreshCounts()
    } catch (e: any) {
      toast.error(`清理失败：${e.message}`)
    } finally {
      setCleaning(false)
    }
  }

  // Run26-A 单条删除：hover × → 二次确认 → DELETE → 本地移除 + 未读数联动
  const [deleteTarget, setDeleteTarget] = useState<NotificationItem | null>(null)
  const [deleting, setDeleting] = useState(false)

  const doDelete = async () => {
    if (!deleteTarget) return
    setDeleting(true)
    try {
      await notificationsApi.deleteNotification(deleteTarget.id)
      const wasUnread = !deleteTarget.read
      // 本地移除该条；未读数与类型角标按 mark_read 同款口径联动（未读才减）
      setItems((prev) => prev.filter((n) => n.id !== deleteTarget.id))
      if (wasUnread) {
        setCount((c) => Math.max(0, c - 1))
        setKindCounts((prev) => ({ ...prev, [deleteTarget.kind]: Math.max(0, prev[deleteTarget.kind] - 1) }))
      }
      toast.success('通知已删除')
    } catch (e: any) {
      toast.error(`删除失败：${e.message}`)
      refreshCounts() // 失败后由下一次拉取纠正
    } finally {
      setDeleting(false)
    }
  }

  // Run43-B：声音提示开关——写入即派发 NOTIFY_PREFS_CHANGED（跨组件同步）
  const onToggleSound = (v: boolean) => {
    setSoundOn(v)
    setSoundEnabled(v)
    toast.success(v ? '声音提示已开启' : '声音提示已关闭')
  }

  /** 条目点击：标记已读 + 跳转目标资源（无关联资源 = 纯展示，仅关抽屉） */
  const jump = (n: NotificationItem) => {
    if (!n.read) markRead(n.id)
    setOpen(false)
    if (n.schedule_id != null) navigate('/schedules')
    // Run46-E：用例回归失败 → 跳该流程编辑器（通知带 flow_id 才有跳转目标，无则纯展示）
    else if (n.kind === 'testcase_failed' && n.flow_id != null) navigate(`/flows/${n.flow_id}`)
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
            className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-[var(--danger)] px-1 text-[10px] font-semibold leading-none text-white shadow-[0_0_6px_rgba(239,68,68,0.6)]"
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
            className="ds-drawer-in motion-reduce:animate-none flex h-full w-[360px] max-w-[94vw] flex-col border-l border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_97%,transparent)] shadow-[-24px_0_60px_rgba(0,0,0,.5)] backdrop-blur-xl max-md:border-l-0 max-md:w-full! max-md:max-w-none!"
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

            {/* 筛选：全部 / 未读 / 定时任务失败 / 运行失败 / API Key 预警（pill 切换，
                未读 tab 带总数徽标，类型 tab 带该类型未读角标；窄屏横向滚动） */}
            <div className="flex items-center gap-1 border-b border-[var(--border)] px-4 py-2 max-md:overflow-x-auto">
              {TABS.map((t) => (
                <button
                  key={t.id}
                  onClick={() => switchTab(t.id)}
                  className={`rounded-full px-2.5 py-[3px] text-[11px] whitespace-nowrap transition-colors ${
                    tab === t.id
                      ? 'bg-[var(--accent-soft)] font-medium text-[var(--accent)]'
                      : 'text-[var(--text-2)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)]'
                  }`}
                  data-testid={`notification-tab-${t.id}`}
                >
                  {t.label}
                  {t.id === 'unread' && count > 0 && (
                    <span
                      className="ml-1.5 rounded-full bg-[var(--danger)] px-1 py-px text-[9px] font-semibold leading-none text-white"
                      data-testid="notification-tab-unread-badge"
                    >
                      {count > 99 ? '99+' : count}
                    </span>
                  )}
                  {t.id !== 'all' && t.id !== 'unread' && kindCounts[t.id] > 0 && (
                    <span
                      className="ml-1.5 rounded-full bg-[var(--danger)] px-1 py-px text-[9px] font-semibold leading-none text-white"
                      data-testid={`notification-tab-${t.id}-badge`}
                    >
                      {kindCounts[t.id] > 99 ? '99+' : kindCounts[t.id]}
                    </span>
                  )}
                </button>
              ))}
            </div>

            {/* Run36-C：关键词搜索——≥1 字符防抖 300ms 走后端 keyword 参数；
                搜索范围 = 当前 tab（与全部/未读/类型筛选叠加）；输入框右侧清空按钮 */}
            <div className="relative border-b border-[var(--border)] px-4 py-2">
              <svg
                className="pointer-events-none absolute left-6 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
                width="12"
                height="12"
                viewBox="0 0 16 16"
                fill="none"
                aria-hidden
              >
                <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
                <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
              <input
                data-testid="notification-search"
                className="input w-full pl-7 pr-7 max-md:h-10 max-md:text-[16px]"
                placeholder="搜索通知（如：失败 / API Key）"
                aria-label="搜索通知"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') setSearchInput('')
                }}
              />
              {searchInput && (
                <button
                  type="button"
                  onClick={() => setSearchInput('')}
                  title="清空搜索"
                  aria-label="清空搜索"
                  data-testid="notification-search-clear"
                  className="absolute right-6 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                >
                  <svg width="9" height="9" viewBox="0 0 9 9" fill="none" aria-hidden>
                    <path d="M1 1L8 8M8 1L1 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                  </svg>
                </button>
              )}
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
                  title={
                    keyword
                      ? '没有匹配的通知'
                      : tab === 'unread'
                        ? '没有未读通知'
                        : tab === 'all'
                          ? '暂无通知'
                          : `暂无${NOTIFICATION_KIND_META[tab].label}通知`
                  }
                  description={
                    keyword
                      ? `没有找到包含「${keyword}」的通知，换个关键词试试。`
                      : tab === 'unread'
                        ? '所有通知都已阅读，可切到「全部」查看历史。'
                        : tab === 'all'
                          ? '定时任务失败、API Key 预警、开放端口运行失败都会在这里留痕。'
                          : `这里只会出现「${NOTIFICATION_KIND_META[tab].label}」类型的通知。`
                  }
                />
              ) : (
                items.map((n) => {
                  const meta = NOTIFICATION_KIND_META[n.kind] ?? NOTIFICATION_KIND_META.run_failed
                  const isFresh = freshIds.has(n.id)
                  const isFlash = flashIds.has(n.id)
                  return (
                    <div
                      key={n.id}
                      onClick={() => jump(n)}
                      onAnimationEnd={(e) => {
                        // Run33-C：flash 动画播完即摘除高亮 class（短暂存在后消退）；
                        // 入场动画 class 保留（key=id 重挂载时重播）
                        if (e.animationName === 'ds-notif-flash') {
                          setFlashIds((prev) => {
                            if (!prev.has(n.id)) return prev
                            const s = new Set(prev)
                            s.delete(n.id)
                            return s
                          })
                        }
                      }}
                      className={`group flex cursor-pointer gap-2.5 border-b border-[var(--border)] px-3.5 py-3 transition-colors hover:bg-[var(--bg-hover)] max-md:px-4 max-md:py-3.5 ${
                        n.read ? '' : 'bg-[color-mix(in_srgb,var(--accent-soft)_40%,transparent)]'
                      } ${isFresh ? 'ds-notif-in' : ''} ${isFlash ? 'ds-notif-flash' : ''}`}
                      data-testid="notification-item"
                      data-read={n.read}
                      data-fresh={isFresh ? '1' : '0'}
                      data-flash={isFlash ? '1' : '0'}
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
                            className={`min-w-0 flex-1 truncate text-[12.5px] font-medium ${
                              n.read ? 'text-[var(--text-2)]' : 'text-[var(--text)]'
                            }`}
                          >
                            {n.title}
                          </span>
                          {!n.read && (
                            <span
                              className="mt-1 h-2 w-2 shrink-0 rounded-full bg-[var(--danger)] shadow-[0_0_4px_rgba(239,68,68,0.7)]"
                              data-testid="notification-unread-dot"
                            />
                          )}
                          {/* Run26-A：hover 显示删除 ×（右侧；键盘聚焦同样可见）；点击先二次确认防误删 */}
                          <button
                            onClick={(e) => {
                              e.stopPropagation()
                              setDeleteTarget(n)
                            }}
                            disabled={deleting}
                            className="shrink-0 rounded-md p-1 text-[var(--text-3)] opacity-0 transition-opacity hover:bg-[var(--bg3)] hover:text-[var(--danger)] focus-visible:opacity-100 group-hover:opacity-100 disabled:cursor-not-allowed disabled:opacity-40 max-md:pointer-events-auto max-md:opacity-60 max-md:p-2"
                            aria-label="删除通知"
                            title="删除通知"
                            data-testid="notification-delete"
                          >
                            <svg width="11" height="11" viewBox="0 0 12 12" fill="none" aria-hidden>
                              <path d="M2 2L10 10M10 2L2 10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                            </svg>
                          </button>
                        </div>
                        {n.body && (
                          <div className="mt-0.5 line-clamp-2 text-[11px] leading-relaxed text-[var(--text-3)]">{n.body}</div>
                        )}
                        <div className="mt-1 flex items-center justify-between">
                          <span className="text-[10px] text-[var(--text-3)]">{fmtRelativeShort(n.created_at)}</span>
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
              {/* 分页：has_more 时显示「加载更早」，加载到底显示「已显示全部」 */}
              {items.length > 0 &&
                (hasMore ? (
                  <button
                    onClick={loadMore}
                    disabled={loadingMore}
                    className="m-3 w-[calc(100%-24px)] rounded-md border border-[var(--border)] bg-[var(--bg-hover)] py-1.5 text-[11px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)] disabled:cursor-wait disabled:opacity-60 max-md:mx-4 max-md:w-[calc(100%-32px)] max-md:py-2.5 max-md:text-[13px]"
                    data-testid="notification-load-more"
                  >
                    {loadingMore ? '加载中…' : '加载更早'}
                  </button>
                ) : (
                  <div
                    className="px-4 py-2.5 text-center text-[10px] text-[var(--text-3)]"
                    data-testid="notification-end"
                  >
                    已显示全部
                  </div>
                ))}
            </div>
            {/* Run43-B：声音提示开关——新通知到达响铃（本地偏好即时持久化，默认开） */}
            <div
              className="flex items-center justify-between border-t border-[var(--border)] px-4 py-2"
              title="新通知到达时播放提示音（本浏览器）"
              data-testid="run43b-sound-row"
            >
              <span className="text-[10px] text-[var(--text-3)]">声音提示</span>
              <Toggle
                checked={soundOn}
                onChange={onToggleSound}
                title="新通知到达时播放提示音（本浏览器）"
              />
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

      {/* Run26-A 单条删除二次确认（防误删）— 同样 portal 到 body */}
      {deleteTarget &&
        createPortal(
          <ConfirmDialog
            title="删除通知"
            danger
            confirmText="删除"
            message={`将删除「${deleteTarget.title}」，此操作不可恢复。`}
            onConfirm={doDelete}
            onClose={() => setDeleteTarget(null)}
          />,
          document.body,
        )}
    </>
  )
}
