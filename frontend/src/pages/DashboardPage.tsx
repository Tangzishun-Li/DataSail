import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { apiKeyApi, dataSourceApi, flowApi, getApiBase, getCurrentOrgId, getMe, notificationsApi, runsApi, scheduleApi, statsApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import FirstFlow from '../components/FirstFlow'
import { LoadError, SkeletonBlock } from '../components/Skeleton'
import { useCountUp, useInView } from '../lib/motion'
import { useIsMobile } from '../lib/mobile'
import { fmtRelative, fmtRelativeShort, fmtTime, parseServerTime } from '../lib/time'
import type { FlowRun, ScheduleItem } from '../types'

/* ================= F8 工作台首页：登录默认落地页 =================
   数据全部来自现有接口（flows/datasources/apikeys 列表 length + runs 列表），
   不加后端：流程数 / 数据源数 / API Key 数 / 今日运行次数（days=1 窗口 total）。 */

const STATUS_LABEL: Record<string, string> = {
  ok: '成功',
  error: '失败',
  rate_limited: '限流',
  running: '运行中',
  cancelled: '已取消',
}
const SOURCE_LABEL: Record<string, string> = { open: '开放端口', debug: '试运行', schedule: '定时任务', webhook: 'Webhook' }

const pad2 = (n: number) => String(n).padStart(2, '0')

const fmtMs = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${ms} ms`)

function greeting(h: number): string {
  if (h < 6) return '夜深了'
  if (h < 12) return '早上好'
  if (h < 14) return '中午好'
  if (h < 18) return '下午好'
  return '晚上好'
}

/* ---------- 运行状态徽章：与运行历史同款（成功绿 / 失败红 / 限流黄 / 已取消紫 / 运行中蓝） ---------- */
function StatusBadge({ status }: { status: string }) {
  if (status === 'ok') return <span className="badge badge-green">成功</span>
  if (status === 'error') return <span className="badge badge-red">失败</span>
  if (status === 'rate_limited') return <span className="badge badge-amber">限流</span>
  if (status === 'cancelled') return <span className="badge badge-violet">已取消</span>
  if (status === 'running') return <span className="badge badge-blue">运行中</span>
  return <span className="badge">{status || '—'}</span>
}

/* ---------- 统计卡小图标（内联 SVG，与监控页同风格） ---------- */
const IcFlow = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <line x1="6" y1="3" x2="6" y2="15" />
    <circle cx="18" cy="6" r="3" />
    <circle cx="6" cy="18" r="3" />
    <path d="M18 9a9 9 0 0 1-9 9" />
  </svg>
)
const IcDatabase = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <ellipse cx="12" cy="5" rx="8" ry="3" />
    <path d="M4 5v14c0 1.66 3.58 3 8 3s8-1.34 8-3V5" />
    <path d="M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3" />
  </svg>
)
const IcKey = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <path d="m21 2-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777Zm0 0L15.5 7.5m0 0 3 3L22 7l-3-3m-3.5 3.5L19 4" />
  </svg>
)
const IcActivity = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <path d="M22 12h-4l-3 9L9 3l-3 9H2" />
  </svg>
)

/* ---------- 统计卡：渐变图标底 + 数字滚动（复用监控页同款视觉） ---------- */
function StatCard({
  label,
  target,
  sub,
  icon,
  gradient,
  tone,
}: {
  label: string
  target: number
  sub: string
  icon: ReactNode
  gradient: string
  tone?: 'green' | 'red' | 'amber' | 'blue'
}) {
  const ref = useRef<HTMLDivElement | null>(null)
  const inView = useInView(ref, { once: true, rootMargin: '0px 0px -16px 0px' })
  const v = useCountUp(target, { duration: 700, enabled: inView })
  const color =
    tone === 'green'
      ? 'text-[var(--text-ok)]'
      : tone === 'red'
        ? 'text-[var(--text-danger)]'
        : tone === 'amber'
          ? 'text-[var(--text-warn)]'
          : tone === 'blue'
            ? 'text-[var(--text-info)]'
            : 'text-[var(--text)]'
  return (
    <div ref={ref} className="card card-hover rounded-[14px] p-4" data-testid="stat-card">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="text-[11px] text-[var(--text-3)]">{label}</div>
          <div className={`tnum mt-1 text-[26px] font-bold leading-none tracking-tight ${color}`}>{v}</div>
          <div className="mt-1.5 truncate text-[11px] text-[var(--text-3)]">{sub}</div>
        </div>
        <div className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] bg-gradient-to-br ${gradient}`}>{icon}</div>
      </div>
    </div>
  )
}

/* 卡片标题行：标题 + 右侧「查看全部」链接 */
function CardHeader({ title, onMore }: { title: string; onMore: () => void }) {
  return (
    <div className="mb-2 flex items-center justify-between gap-2">
      <h2 className="text-[13px] font-semibold text-[var(--text)]">{title}</h2>
      <button onClick={onMore} className="text-[11px] text-[var(--text-3)] transition-colors hover:text-[var(--text)]">
        查看全部 →
      </button>
    </div>
  )
}

/* ================= Run19-E 定时任务区块：调度可见性（谁在跑 / 谁在反复失败，不必进 SchedulesPage） ================= */

/* 内联统计项：沿用统计卡色板，紧凑版 */
function SchedStat({
  testid,
  label,
  value,
  sub,
  tone,
}: {
  testid: string
  label: string
  value: number
  sub: string
  tone?: 'green' | 'red' | 'amber' | 'blue'
}) {
  const color =
    tone === 'green'
      ? 'text-[var(--text-ok)]'
      : tone === 'red'
        ? 'text-[var(--text-danger)]'
        : tone === 'amber'
          ? 'text-[var(--text-warn)]'
          : tone === 'blue'
            ? 'text-[var(--text-info)]'
            : 'text-[var(--text)]'
  return (
    <div className="rounded-[10px] border border-[var(--border)] bg-[var(--bg2)]/60 px-3 py-2" data-testid={testid}>
      <div className="text-[10px] text-[var(--text-3)]">{label}</div>
      <div className={`tnum text-[20px] font-bold leading-tight ${color}`}>{value}</div>
      <div className="truncate text-[10px] text-[var(--text-3)]">{sub}</div>
    </div>
  )
}

/* 「上次运行」徽标：与 SchedulesPage 同款 STATUS 色板（成功绿/失败红/限流黄/进行中蓝/已取消灰；从未运行灰点 —） */
const SCHED_STATUS_META: Record<string, { label: string; cls: string }> = {
  ok: { label: '成功', cls: 'badge-green' },
  error: { label: '失败', cls: 'badge-red' },
  rate_limited: { label: '限流', cls: 'badge-amber' },
  running: { label: '进行中', cls: 'badge-blue' },
  cancelled: { label: '已取消', cls: '' },
}

/* ================= Run28-A 待办与风险区块：未读通知 / 到期 Key / 失败数据源 / 今日失败运行 ================= */

/* 风险项小卡片：图标 + 计数 + 说明，整卡可点直达对应管理页 */
function RiskCard({
  testid,
  label,
  count,
  sub,
  tone,
  icon,
  ariaLabel,
  onClick,
}: {
  testid: string
  label: string
  count: number
  sub: string
  tone: 'red' | 'amber' | 'blue'
  icon: ReactNode
  ariaLabel: string
  onClick: () => void
}) {
  const color =
    tone === 'red' ? 'text-[var(--text-danger)]' : tone === 'amber' ? 'text-[var(--text-warn)]' : 'text-[var(--text-info)]'
  const iconBg =
    tone === 'red'
      ? 'bg-[var(--danger)]/12 text-[var(--text-danger)]'
      : tone === 'amber'
        ? 'bg-[var(--warn)]/12 text-[var(--text-warn)]'
        : 'bg-[var(--info)]/12 text-[var(--text-info)]'
  return (
    <button
      onClick={onClick}
      aria-label={ariaLabel}
      data-testid={testid}
      className="flex items-center gap-3 rounded-[10px] border border-[var(--border)] bg-[var(--bg2)]/60 px-3 py-2.5 text-left transition-colors hover:border-(--border-strong) hover:bg-(--bg3)"
    >
      <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-[9px] ${iconBg}`}>{icon}</span>
      <span className="min-w-0 flex-1">
        <span className="block text-[10px] text-[var(--text-3)]">{label}</span>
        <span className={`tnum block text-[18px] font-bold leading-tight ${color}`}>{count}</span>
        <span className="block truncate text-[10px] text-[var(--text-3)]">{sub}</span>
      </span>
    </button>
  )
}

/* 风险项图标（内联 SVG，与统计卡同风格） */
const IcBell = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" />
    <path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
  </svg>
)
const IcAlert = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="M10.3 3.6 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.6a2 2 0 0 0-3.4 0Z" />
    <path d="M12 9v4M12 17h.01" />
  </svg>
)

function SchedLastStatus({ s }: { s: ScheduleItem }) {
  if (!s.last_status) {
    return (
      <span className="flex items-center gap-1.5 text-[12px] text-[var(--text-3)]" title="从未运行">
        <span className="inline-block h-1.5 w-1.5 rounded-full bg-[var(--text-3)]/50" />—
      </span>
    )
  }
  const meta = SCHED_STATUS_META[s.last_status] ?? { label: s.last_status, cls: '' }
  return (
    <span className={`badge shrink-0 whitespace-nowrap ${meta.cls}`} title={`上次运行：${meta.label}`}>
      {meta.label}
      <span className="tnum text-[10px] opacity-75">{fmtRelativeShort(s.last_run_at)}</span>
    </span>
  )
}

export default function DashboardPage() {
  const navigate = useNavigate()
  const me = getMe()
  /* M2：手机形态分叉（渲染层 only，数据加载/派生逻辑完全共享） */
  const isMobile = useIsMobile()
  const [flows, setFlows] = useState<any[]>([])
  const [dss, setDss] = useState<any[]>([])
  const [keys, setKeys] = useState<any[]>([])
  const [runs, setRuns] = useState<FlowRun[]>([])
  const [todayItems, setTodayItems] = useState<FlowRun[]>([])
  const [todayTotal, setTodayTotal] = useState(0)
  /* Run19-E：定时任务区块（调度可见性）——列表 + 今日触发次数（stats overview 的 source=schedule 桶） */
  const [schedules, setSchedules] = useState<ScheduleItem[]>([])
  const [scheduleToday, setScheduleToday] = useState(0)
  /* Run28-A：未读通知数（待办与风险区块；复用 notificationsApi.unreadCount） */
  const [unread, setUnread] = useState(0)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  /* 健康提示：后端连通性（与顶栏 BackendStatus 同一逻辑）+ 今日失败运行 */
  const [backend, setBackend] = useState<'checking' | 'ok' | 'down'>('checking')
  /* 欢迎区实时时钟 */
  const [now, setNow] = useState(() => new Date())

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError('')
    try {
      const [f, d, k, r, t, sched, ov, unc] = await Promise.all([
        flowApi.list(),
        dataSourceApi.list(),
        apiKeyApi.list(),
        runsApi.list({ limit: 8 }),
        runsApi.list({ days: 1, limit: 50 }),
        scheduleApi.list(),
        // 今日触发 = stats overview 的 source=schedule 桶（聚合精确值）；失败回退今日运行列表计数
        statsApi.overview(1).catch(() => null),
        // Run28-A：未读通知数（失败不阻断整页加载，静默保持 0）
        notificationsApi.unreadCount().catch(() => null),
      ])
      setFlows(f as any[])
      setDss(d as any[])
      setKeys(k as any[])
      setRuns((r?.items ?? []) as FlowRun[])
      setTodayItems((t?.items ?? []) as FlowRun[])
      setTodayTotal((t?.total ?? 0) as number)
      setSchedules((sched ?? []) as ScheduleItem[])
      setUnread((unc?.count ?? 0) as number)
      const schedBucket = (ov?.sources ?? []).find((x) => x.source === 'schedule')
      setScheduleToday(
        schedBucket ? (schedBucket.runs ?? 0) : ((t?.items ?? []) as FlowRun[]).filter((x) => x.source === 'schedule').length
      )
    } catch (err: any) {
      setLoadError(err.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  /* 后端健康检查：与顶栏 BackendStatus 同一逻辑（3s 超时 + 10s 轮询） */
  useEffect(() => {
    let cancelled = false
    const check = async () => {
      try {
        const ctrl = new AbortController()
        const timer = setTimeout(() => ctrl.abort(), 3000)
        const res = await fetch(getApiBase() + '/api/health', { signal: ctrl.signal })
        clearTimeout(timer)
        if (!cancelled) setBackend(res.ok ? 'ok' : 'down')
      } catch {
        if (!cancelled) setBackend('down')
      }
    }
    check()
    const t = setInterval(check, 10000)
    return () => {
      cancelled = true
      clearInterval(t)
    }
  }, [])

  /* 实时时钟（欢迎区） */
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 1000)
    return () => clearInterval(t)
  }, [])

  /* 最近流程：updated_at 倒序取 6（后端列表按 id 倒序，客户端按更新时间重排） */
  const recentFlows = useMemo(
    () =>
      [...flows]
        .sort((a, b) => ((b.updated_at ?? '') as string).localeCompare((a.updated_at ?? '') as string))
        .slice(0, 6),
    [flows]
  )

  const publishedCount = flows.filter((f) => f.current_version).length
  const todayFail = todayItems.filter((r) => r.status === 'error').length
  const todayOk = todayItems.filter((r) => r.status === 'ok').length
  const todayLimit = todayItems.filter((r) => r.status === 'rate_limited').length

  /* Run28-A 待办与风险计数：
     - 到期 Key：启用且 7 天内到期（与 ApiKeysPage expiryState 的 soon 口径一致，不含已过期/永久/已禁用）
     - 失败数据源：last_test_ok === false（null = 从未测试，不算风险）
     - 今日失败运行：复用 todayItems 的 error 计数 */
  const DAY_MS = 24 * 3600 * 1000
  const expiringKeys = keys.filter((k) => {
    if (!k.enabled || !k.expires_at) return false
    const ms = (parseServerTime(k.expires_at)?.getTime() ?? 0) - Date.now()
    return ms >= 0 && ms <= 7 * DAY_MS
  }).length
  const failedDss = dss.filter((d) => d.last_test_ok === false).length
  const riskTotal = unread + expiringKeys + failedDss + todayFail

  /* 定时任务统计：启用数 / 上次运行失败的调度数（谁在反复失败，运维视角） */
  const enabledSchedules = schedules.filter((s) => s.enabled).length
  const failedSchedules = schedules.filter((s) => s.last_status === 'error').length
  /* 最近 5 条：启用在前，按下一次运行时间近→远（无下次运行的排后），再按更新时间新→旧 */
  const recentSchedules = useMemo(() => {
    const t = (iso: string | null) => (iso ? new Date(iso).getTime() : Number.MAX_SAFE_INTEGER)
    return [...schedules]
      .sort((a, b) => {
        if (a.enabled !== b.enabled) return a.enabled ? -1 : 1
        const na = t(a.next_run_at)
        const nb = t(b.next_run_at)
        if (na !== nb) return na - nb
        return ((b.updated_at ?? '') as string).localeCompare((a.updated_at ?? '') as string)
      })
      .slice(0, 5)
  }, [schedules])

  // 只在空的个人空间提供示例。加载失败、组织空间和已有运行记录的工作台保留原有视图。
  if (!loading && !loadError && backend === 'ok' && getCurrentOrgId() === null &&
      !flows.length && !dss.length && !keys.length && !schedules.length && !runs.length && !riskTotal) {
    return <FirstFlow />
  }

  /* M2 手机形态：欢迎卡压缩 + 统计卡 2 列（已有）+ 风险/调度/最近运行/最近流程单列卡片化 */
  if (isMobile)
    return (
      <div className="pb-10" data-testid="dashboard-page">
        <div className="mx-auto max-w-3xl px-3 pt-3">
          {/* 欢迎区（压缩：问候+时钟一行，新建流程主钮全宽） */}
          <div className="card relative overflow-hidden rounded-[16px]! border-(--border-strong)/60! p-4">
            <div className="pointer-events-none absolute -right-16 -top-24 h-56 w-56 rounded-full bg-[var(--accent)]/15 blur-3xl" aria-hidden />
            <div className="pointer-events-none absolute -bottom-24 right-24 h-48 w-48 rounded-full bg-[#8b5cf6]/15 blur-3xl" aria-hidden />
            <div className="relative flex items-center justify-between gap-3">
              <div className="min-w-0">
                <div className="text-[16px] font-bold text-[var(--text)]">
                  {greeting(now.getHours())}，{me?.nickname || me?.username || '朋友'}
                </div>
                <div className="mt-1 flex items-center gap-2 text-[11px] text-[var(--text-3)]">
                  <span>
                    {now.toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'short' })}
                  </span>
                  <span className="tnum font-mono">
                    {pad2(now.getHours())}:{pad2(now.getMinutes())}:{pad2(now.getSeconds())}
                  </span>
                </div>
              </div>
              <button
                onClick={() => navigate('/flows?new=1')}
                className="btn btn-primary h-9 shrink-0 gap-1 rounded-full px-3.5 text-[13px]"
                data-testid="btn-new-flow"
                aria-label="新建流程"
              >
                <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden>
                  <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                </svg>
                新建
              </button>
            </div>
          </div>

          {/* 健康提示条 */}
          {(backend === 'down' || todayFail > 0) && (
            <div className="mt-3 space-y-2">
              {backend === 'down' && (
                <div className="flex items-center gap-2 rounded-xl border border-[var(--danger)]/30 bg-[var(--danger)]/10 px-3 py-2 text-[12px] text-[var(--text-danger)]" data-testid="banner-backend-down">
                  后端未连接 — 数据可能无法加载
                </div>
              )}
              {todayFail > 0 && (
                <div className="flex items-center gap-2 rounded-xl border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-3 py-2 text-[12px] text-[var(--text-warn)]" data-testid="banner-today-failed">
                  今日有 {todayFail} 次运行失败{todayLimit > 0 ? `、${todayLimit} 次限流` : ''} — 建议前往监控页查看
                </div>
              )}
            </div>
          )}

          {/* 统计卡：2 列（复用桌面 StatCard，网格本身已是 grid-cols-2） */}
          <div className="mt-3 grid grid-cols-2 gap-3" data-testid="stat-cards">
            {loading ? (
              Array.from({ length: 4 }).map((_, i) => (
                <div key={i} className="card rounded-[14px] p-4">
                  <SkeletonBlock className="h-3 w-12" />
                  <SkeletonBlock className="mt-2.5 h-7 w-16" />
                  <SkeletonBlock className="mt-2 h-3 w-20" />
                </div>
              ))
            ) : (
              <>
                <StatCard label="流程" target={flows.length} sub={`${publishedCount} 已发布`} icon={<IcFlow />} gradient="from-[#3b82f6] to-[#8b5cf6]" tone="blue" />
                <StatCard label="数据源" target={dss.length} sub="数据库 / 文件接入" icon={<IcDatabase />} gradient="from-[#22d3ee] to-[#3b82f6]" tone="blue" />
                <StatCard label="API Key" target={keys.length} sub="开放端口调用凭证" icon={<IcKey />} gradient="from-[#f59e0b] to-[#f43f5e]" tone="amber" />
                <StatCard label="今日运行" target={todayTotal} sub={`成功 ${todayOk} · 失败 ${todayFail}${todayLimit ? ` · 限流 ${todayLimit}` : ''}`} icon={<IcActivity />} gradient="from-[#22c55e] to-[#14b8a6]" tone="green" />
              </>
            )}
          </div>

          {/* Run28-A 待办与风险：单列卡（复用桌面 RiskCard） */}
          <section className="card mt-3 rounded-[14px]! p-3" data-testid="risk-block">
            <div className="mb-2 flex items-center justify-between gap-2">
              <h2 className="text-[13px] font-semibold text-[var(--text)]">待办与风险</h2>
              {!loading && riskTotal > 0 && (
                <span className="text-[11px] text-[var(--text-3)]" data-testid="run28a-risk-total">共 {riskTotal} 项</span>
              )}
            </div>
            {loading ? (
              <div className="space-y-2">
                {Array.from({ length: 2 }).map((_, i) => (
                  <div key={i} className="flex items-center gap-3 rounded-[10px] border border-[var(--border)] bg-[var(--bg2)]/60 px-3 py-2.5">
                    <SkeletonBlock className="h-8 w-8 shrink-0 rounded-[9px]" />
                    <div className="min-w-0 flex-1">
                      <SkeletonBlock className="h-2.5 w-14" />
                      <SkeletonBlock className="mt-1.5 h-5 w-8" />
                    </div>
                  </div>
                ))}
              </div>
            ) : riskTotal === 0 ? (
              <div className="flex items-center gap-2.5 rounded-[10px] border border-dashed border-[var(--border)] bg-[var(--bg2)]/40 px-3 py-2.5 text-[12px] text-[var(--text-3)]" data-testid="run28a-risk-ok">
                一切正常 — 没有待办的风险项
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-2" data-testid="risk-cards">
                {unread > 0 && (
                  <RiskCard testid="run28a-risk-unread" label="未读通知" count={unread} sub="打开通知中心" tone="blue" icon={<IcBell />} ariaLabel={`未读通知 ${unread} 条，打开通知中心`} onClick={() => window.dispatchEvent(new CustomEvent('datasail:open-notification-center'))} />
                )}
                {expiringKeys > 0 && (
                  <RiskCard testid="run28a-risk-key" label="7 天内到期 Key" count={expiringKeys} sub="前往 API Key 管理" tone="amber" icon={<IcKey />} ariaLabel={`${expiringKeys} 个 API Key 将在 7 天内到期，前往 API Key 管理`} onClick={() => navigate('/apikeys')} />
                )}
                {failedDss > 0 && (
                  <RiskCard testid="run28a-risk-datasource" label="连接失败数据源" count={failedDss} sub="前往数据源管理" tone="red" icon={<IcDatabase />} ariaLabel={`${failedDss} 个数据源连接失败，前往数据源管理`} onClick={() => navigate('/datasources')} />
                )}
                {todayFail > 0 && (
                  <RiskCard testid="run28a-risk-runs" label="今日失败运行" count={todayFail} sub="前往监控查看" tone="red" icon={<IcAlert />} ariaLabel={`今日有 ${todayFail} 次失败运行，前往监控查看`} onClick={() => navigate('/monitor?status=error')} />
                )}
              </div>
            )}
          </section>

          {/* 定时任务：统计横排 chips + 最近 3 条紧凑卡 */}
          <section className="card mt-3 rounded-[14px]! p-3" data-testid="sched-block">
            <CardHeader title="定时任务" onMore={() => navigate('/schedules')} />
            {loading ? (
              <div className="space-y-1.5">
                {Array.from({ length: 3 }).map((_, i) => (
                  <div key={i} className="flex items-center gap-3 px-1 py-2">
                    <SkeletonBlock className="h-5 w-12 shrink-0" />
                    <SkeletonBlock className="h-3 flex-1" />
                  </div>
                ))}
              </div>
            ) : schedules.length === 0 ? (
              <EmptyState
                bare
                compact
                title="还没有定时任务"
                description="发布流程后新建定时任务，按 cron 周期自动执行"
                action={
                  <button onClick={() => navigate('/schedules?new=1')} className="btn btn-primary px-4 text-[12px]">
                    新建定时任务
                  </button>
                }
              />
            ) : (
              <>
                <div className="flex flex-wrap gap-2" data-testid="sched-stats">
                  <span className="badge badge-green" data-testid="sched-stat-enabled">启用 {enabledSchedules}</span>
                  <span className="badge badge-blue" data-testid="sched-stat-today">今日触发 {scheduleToday}</span>
                  {failedSchedules > 0 && (
                    <span className="badge badge-red" data-testid="sched-stat-failed">最近失败 {failedSchedules}</span>
                  )}
                </div>
                <div className="mt-1.5 space-y-0.5">
                  {recentSchedules.slice(0, 3).map((sc) => (
                    <button
                      key={sc.id}
                      onClick={() => navigate('/schedules')}
                      className="flex w-full items-center gap-2.5 rounded-lg px-1.5 py-2 text-left transition-colors active:bg-(--bg3)"
                      data-testid="sched-row"
                    >
                      <span className={`badge shrink-0 ${sc.enabled ? 'badge-green' : ''}`}>{sc.enabled ? '启用' : '暂停'}</span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[12px] font-medium text-[var(--text)]">{sc.name}</span>
                        <span className="block truncate text-[10px] text-[var(--text-3)]">{sc.flow_name} · <span className="font-mono">{sc.cron}</span></span>
                      </span>
                      <SchedLastStatus s={sc} />
                    </button>
                  ))}
                </div>
              </>
            )}
          </section>

          {/* 最近运行：紧凑卡行（状态徽章+名称+来源+时间），点击跳监控 */}
          <section className="card mt-3 rounded-[14px]! p-3" data-testid="recent-runs">
            <CardHeader title="最近运行" onMore={() => navigate('/monitor')} />
            {loading ? (
              <div className="space-y-1.5">
                {Array.from({ length: 5 }).map((_, i) => (
                  <div key={i} className="flex items-center gap-3 px-1 py-2">
                    <SkeletonBlock className="h-5 w-14 shrink-0" />
                    <SkeletonBlock className="h-3 flex-1" />
                    <SkeletonBlock className="h-3 w-14" />
                  </div>
                ))}
              </div>
            ) : runs.length === 0 ? (
              <EmptyState
                bare
                compact
                title="还没有运行记录"
                description="流程试运行、定时任务或开放端口调用后，运行记录会出现在这里"
                action={
                  <button onClick={() => navigate('/monitor')} className="btn px-4 text-[12px]">
                    去监控看看
                  </button>
                }
              />
            ) : (
              <div className="space-y-0.5">
                {runs.map((r) => (
                  <button
                    key={r.id}
                    onClick={() => navigate('/monitor')}
                    className="flex w-full items-center gap-2.5 rounded-lg px-1.5 py-2 text-left transition-colors active:bg-(--bg3)"
                    title={`运行 #${r.id} · ${STATUS_LABEL[r.status] ?? r.status}`}
                  >
                    <StatusBadge status={r.status} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[12px] font-medium text-[var(--text)]">
                        {r.flow_name || (r.flow_id ? `流程 #${r.flow_id}` : '未知流程')}
                      </span>
                      <span className="block truncate text-[10px] text-[var(--text-3)]">
                        {SOURCE_LABEL[r.source] ?? r.source}
                        {r.row_count != null ? ` · ${r.row_count} 行` : ` · ${fmtMs(r.duration_ms)}`}
                      </span>
                    </span>
                    <span className="shrink-0 text-[10px] text-[var(--text-3)]">{fmtRelative(r.created_at)}</span>
                  </button>
                ))}
              </div>
            )}
          </section>

          {/* 最近流程：卡行（图标+名称+发布状态），点击进编辑器（手机=只读阅览） */}
          <section className="card mt-3 rounded-[14px]! p-3" data-testid="recent-flows">
            <CardHeader title="最近流程" onMore={() => navigate('/flows')} />
            {loading ? (
              <div className="space-y-1.5">
                {Array.from({ length: 4 }).map((_, i) => (
                  <div key={i} className="flex items-center gap-3 px-1 py-2">
                    <SkeletonBlock className="h-8 w-8 shrink-0 rounded-lg" />
                    <SkeletonBlock className="h-3 flex-1" />
                  </div>
                ))}
              </div>
            ) : recentFlows.length === 0 ? (
              <EmptyState
                bare
                compact
                title="还没有流程"
                description="点击上方「新建」开始编排你的第一条数据流"
                action={
                  <button onClick={() => navigate('/flows?new=1')} className="btn btn-primary px-4 text-[12px]">
                    新建流程
                  </button>
                }
              />
            ) : (
              <div className="space-y-0.5">
                {recentFlows.map((f) => (
                  <button
                    key={f.id}
                    onClick={() => navigate(`/flows/${f.id}`)}
                    className="flex w-full items-center gap-2.5 rounded-lg px-1.5 py-2 text-left transition-colors active:bg-(--bg3)"
                    title={`打开流程：${f.name}`}
                  >
                    <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[linear-gradient(135deg,var(--accent)_0%,#8b5cf6_100%)] shadow-[0_2px_8px_rgba(59,130,246,0.3)]">
                      <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden>
                        <circle cx="4" cy="4" r="1.8" stroke="white" strokeWidth="1.4" />
                        <rect x="9.4" y="2.6" width="4.6" height="3.4" rx="1.1" stroke="white" strokeWidth="1.3" />
                        <path d="M5.8 4h3.6M4 5.8v4.4a1.8 1.8 0 001.8 1.8h3.6" stroke="white" strokeWidth="1.3" strokeLinecap="round" />
                        <circle cx="9.4" cy="12" r="1.8" stroke="white" strokeWidth="1.4" />
                      </svg>
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[12px] font-medium text-[var(--text)]">{f.name}</span>
                      <span className="block text-[10px] text-[var(--text-3)]">更新于 {fmtRelative(f.updated_at)}</span>
                    </span>
                    {f.current_version ? (
                      <span className="badge badge-blue shrink-0">已发布</span>
                    ) : (
                      <span className="badge shrink-0">草稿</span>
                    )}
                  </button>
                ))}
              </div>
            )}
          </section>

          {!loading && loadError && <LoadError compact message={`部分数据加载失败：${loadError}`} onRetry={load} />}
        </div>
      </div>
    )

  return (
    <div className="mx-auto max-w-6xl p-6" data-testid="dashboard-page">
      {/* ============ 欢迎区：问候 + 当前时间 + 新建流程主按钮 ============ */}
      <div className="card relative overflow-hidden rounded-[16px]! border-(--border-strong)/60! p-6">
        <div className="pointer-events-none absolute -right-16 -top-24 h-56 w-56 rounded-full bg-[var(--accent)]/15 blur-3xl" aria-hidden />
        <div className="pointer-events-none absolute -bottom-24 right-24 h-48 w-48 rounded-full bg-[#8b5cf6]/15 blur-3xl" aria-hidden />
        <div className="relative flex flex-wrap items-center justify-between gap-4">
          <div>
            <div className="text-[16px] font-bold text-[var(--text)]">
              {greeting(now.getHours())}，{me?.nickname || me?.username || '朋友'}
            </div>
            <div className="mt-1.5 flex items-center gap-2 text-[12px] text-[var(--text-3)]">
              <span>
                {now.toLocaleDateString('zh-CN', { year: 'numeric', month: 'long', day: 'numeric', weekday: 'long' })}
              </span>
              <span className="tnum font-mono">
                {pad2(now.getHours())}:{pad2(now.getMinutes())}:{pad2(now.getSeconds())}
              </span>
            </div>
          </div>
          <button
            onClick={() => navigate('/flows?new=1')}
            className="btn btn-primary gap-1.5 px-4"
            data-testid="btn-new-flow"
          >
            <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden>
              <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
            </svg>
            新建流程
          </button>
        </div>
      </div>

      {/* ============ 健康提示条（弱提示，非弹窗）：后端未连接 / 今日有失败运行 ============ */}
      {(backend === 'down' || todayFail > 0) && (
        <div className="mt-3 space-y-2">
          {backend === 'down' && (
            <div className="flex items-center gap-2 rounded-xl border border-[var(--danger)]/30 bg-[var(--danger)]/10 px-4 py-2.5 text-[12px] text-[var(--text-danger)]" data-testid="banner-backend-down">
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none" className="shrink-0">
                <path d="M8 2.2L1.6 13.4h12.8L8 2.2zM8 6.6v3.2M8 11.4v.2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              后端未连接 — 数据可能无法加载，请确认服务已启动
            </div>
          )}
          {todayFail > 0 && (
            <div className="flex items-center gap-2 rounded-xl border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-4 py-2.5 text-[12px] text-[var(--text-warn)]" data-testid="banner-today-failed">
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none" className="shrink-0">
                <path d="M8 2.2L1.6 13.4h12.8L8 2.2zM8 6.6v3.2M8 11.4v.2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              今日有 {todayFail} 次运行失败{todayLimit > 0 ? `、${todayLimit} 次限流` : ''} — 建议前往监控页查看
            </div>
          )}
        </div>
      )}

      {/* ============ 统计卡：流程 / 数据源 / API Key / 今日运行 ============ */}
      <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4" data-testid="stat-cards">
        {loading ? (
          Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="card rounded-[14px] p-4">
              <SkeletonBlock className="h-3 w-12" />
              <SkeletonBlock className="mt-2.5 h-7 w-16" />
              <SkeletonBlock className="mt-2 h-3 w-20" />
            </div>
          ))
        ) : (
          <>
            <StatCard label="流程" target={flows.length} sub={`${publishedCount} 已发布`} icon={<IcFlow />} gradient="from-[#3b82f6] to-[#8b5cf6]" tone="blue" />
            <StatCard label="数据源" target={dss.length} sub="数据库 / 文件接入" icon={<IcDatabase />} gradient="from-[#22d3ee] to-[#3b82f6]" tone="blue" />
            <StatCard label="API Key" target={keys.length} sub="开放端口调用凭证" icon={<IcKey />} gradient="from-[#f59e0b] to-[#f43f5e]" tone="amber" />
            <StatCard label="今日运行" target={todayTotal} sub={`成功 ${todayOk} · 失败 ${todayFail}${todayLimit ? ` · 限流 ${todayLimit}` : ''}`} icon={<IcActivity />} gradient="from-[#22c55e] to-[#14b8a6]" tone="green" />
          </>
        )}
      </div>

      {/* ============ Run28-A 待办与风险：未读通知 / 到期 Key / 失败数据源 / 今日失败运行，一键直达 ============ */}
      <section className="card mt-4 rounded-[14px]! p-4" data-testid="risk-block">
        <div className="mb-2 flex items-center justify-between gap-2">
          <h2 className="text-[13px] font-semibold text-[var(--text)]">待办与风险</h2>
          {!loading && riskTotal > 0 && (
            <span className="text-[11px] text-[var(--text-3)]" data-testid="run28a-risk-total">
              共 {riskTotal} 项待处理
            </span>
          )}
        </div>
        {loading ? (
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {Array.from({ length: 4 }).map((_, i) => (
              <div key={i} className="flex items-center gap-3 rounded-[10px] border border-[var(--border)] bg-[var(--bg2)]/60 px-3 py-2.5">
                <SkeletonBlock className="h-8 w-8 shrink-0 rounded-[9px]" />
                <div className="min-w-0 flex-1">
                  <SkeletonBlock className="h-2.5 w-14" />
                  <SkeletonBlock className="mt-1.5 h-5 w-8" />
                  <SkeletonBlock className="mt-1 h-2.5 w-20" />
                </div>
              </div>
            ))}
          </div>
        ) : riskTotal === 0 ? (
          <div
            className="flex items-center gap-2.5 rounded-[10px] border border-dashed border-[var(--border)] bg-[var(--bg2)]/40 px-4 py-3 text-[12px] text-[var(--text-3)]"
            data-testid="run28a-risk-ok"
          >
            <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-[var(--ok)]/12 text-[var(--text-ok)]">
              <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden>
                <path d="M3 8.5 6.5 12 13 4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </span>
            一切正常 — 没有待办的风险项
          </div>
        ) : (
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4" data-testid="risk-cards">
            {unread > 0 && (
              <RiskCard
                testid="run28a-risk-unread"
                label="未读通知"
                count={unread}
                sub="打开通知中心"
                tone="blue"
                icon={<IcBell />}
                ariaLabel={`未读通知 ${unread} 条，打开通知中心`}
                onClick={() => window.dispatchEvent(new CustomEvent('datasail:open-notification-center'))}
              />
            )}
            {expiringKeys > 0 && (
              <RiskCard
                testid="run28a-risk-key"
                label="7 天内到期 Key"
                count={expiringKeys}
                sub="前往 API Key 管理"
                tone="amber"
                icon={<IcKey />}
                ariaLabel={`${expiringKeys} 个 API Key 将在 7 天内到期，前往 API Key 管理`}
                onClick={() => navigate('/apikeys')}
              />
            )}
            {failedDss > 0 && (
              <RiskCard
                testid="run28a-risk-datasource"
                label="连接失败数据源"
                count={failedDss}
                sub="前往数据源管理"
                tone="red"
                icon={<IcDatabase />}
                ariaLabel={`${failedDss} 个数据源连接失败，前往数据源管理`}
                onClick={() => navigate('/datasources')}
              />
            )}
            {todayFail > 0 && (
              <RiskCard
                testid="run28a-risk-runs"
                label="今日失败运行"
                count={todayFail}
                sub="前往监控查看"
                tone="red"
                icon={<IcAlert />}
                ariaLabel={`今日有 ${todayFail} 次失败运行，前往监控查看`}
                onClick={() => navigate('/monitor?status=error')}
              />
            )}
          </div>
        )}
      </section>

      {/* ============ 定时任务：统计行 + 最近 5 条（调度可见性：启用数/今日触发/谁在反复失败） ============ */}
      <section className="card mt-4 rounded-[14px]! p-4" data-testid="sched-block">
        <CardHeader title="定时任务" onMore={() => navigate('/schedules')} />
        {loading ? (
          <div className="space-y-1.5">
            {Array.from({ length: 3 }).map((_, i) => (
              <div key={i} className="flex items-center gap-3 px-2 py-2">
                <SkeletonBlock className="h-5 w-12 shrink-0" />
                <SkeletonBlock className="h-3 flex-1" />
                <SkeletonBlock className="h-3 w-24" />
              </div>
            ))}
          </div>
        ) : schedules.length === 0 ? (
          <EmptyState
            bare
            compact
            title="还没有定时任务"
            description="发布流程后新建定时任务，按 cron 周期自动执行并记录运行历史"
            action={
              <button onClick={() => navigate('/schedules?new=1')} className="btn btn-primary px-4 text-[12px]">
                新建定时任务
              </button>
            }
          />
        ) : (
          <>
            <div className="grid grid-cols-3 gap-3" data-testid="sched-stats">
              <SchedStat testid="sched-stat-enabled" label="启用" value={enabledSchedules} sub="个定时任务" tone="green" />
              <SchedStat testid="sched-stat-today" label="今日触发" value={scheduleToday} sub="次（定时来源）" tone="blue" />
              <SchedStat testid="sched-stat-failed" label="最近失败" value={failedSchedules} sub="个调度上次运行失败" tone="red" />
            </div>
            <div className="mt-2 space-y-0.5">
              {recentSchedules.map((s) => (
                <button
                  key={s.id}
                  onClick={() => navigate('/schedules')}
                  className="flex w-full items-center gap-3 rounded-lg px-2 py-2 text-left transition-colors hover:bg-(--bg3)"
                  title={`定时任务：${s.name}`}
                  data-testid="sched-row"
                >
                  <span className={`badge shrink-0 ${s.enabled ? 'badge-green' : ''}`}>{s.enabled ? '启用' : '暂停'}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[12px] font-medium text-[var(--text)]">{s.name}</span>
                    <span className="block truncate text-[10px] text-[var(--text-3)]">
                      {s.flow_name} · <span className="font-mono">{s.cron}</span>
                    </span>
                  </span>
                  <SchedLastStatus s={s} />
                  {s.next_run_at ? (
                    <span
                      className="badge badge-blue hidden shrink-0 items-center gap-1.5 whitespace-nowrap sm:flex"
                      title="下次运行"
                    >
                      <svg width="10" height="10" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
                        <circle cx="8" cy="8" r="6.2" />
                        <path d="M8 4.6V8l2.4 1.6" />
                      </svg>
                      {fmtTime(s.next_run_at)}
                    </span>
                  ) : (
                    <span className="hidden shrink-0 text-[12px] text-[var(--text-3)] sm:block">—</span>
                  )}
                </button>
              ))}
            </div>
          </>
        )}
      </section>

      {/* ============ 最近运行 + 最近流程 ============ */}
      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        {/* 最近运行：最新 8 条，状态着色，点击跳监控 */}
        <section className="card rounded-[14px]! p-4 lg:col-span-2" data-testid="recent-runs">
          <CardHeader title="最近运行" onMore={() => navigate('/monitor')} />
          {loading ? (
            <div className="space-y-1.5">
              {Array.from({ length: 5 }).map((_, i) => (
                <div key={i} className="flex items-center gap-3 px-2 py-2">
                  <SkeletonBlock className="h-5 w-14 shrink-0" />
                  <SkeletonBlock className="h-3 flex-1" />
                  <SkeletonBlock className="h-3 w-16" />
                </div>
              ))}
            </div>
          ) : runs.length === 0 ? (
            <EmptyState
              bare
              compact
              title="还没有运行记录"
              description="流程试运行、定时任务或开放端口调用后，运行记录会出现在这里"
              action={
                <button onClick={() => navigate('/monitor')} className="btn px-4 text-[12px]">
                  去监控看看
                </button>
              }
            />
          ) : (
            <div className="space-y-0.5">
              {runs.map((r) => (
                <button
                  key={r.id}
                  onClick={() => navigate('/monitor')}
                  className="flex w-full items-center gap-3 rounded-lg px-2 py-2 text-left transition-colors hover:bg-(--bg3)"
                  title={`运行 #${r.id} · ${STATUS_LABEL[r.status] ?? r.status}`}
                >
                  <StatusBadge status={r.status} />
                  <span className="min-w-0 flex-1 truncate text-[12px] font-medium text-[var(--text)]">
                    {r.flow_name || (r.flow_id ? `流程 #${r.flow_id}` : '未知流程')}
                  </span>
                  <span className="hidden shrink-0 text-[11px] text-[var(--text-3)] sm:block">
                    {SOURCE_LABEL[r.source] ?? r.source}
                  </span>
                  <span className="tnum hidden shrink-0 text-[11px] text-[var(--text-3)] md:block">
                    {r.row_count != null ? `${r.row_count} 行` : fmtMs(r.duration_ms)}
                  </span>
                  <span className="shrink-0 text-[11px] text-[var(--text-3)]">{fmtRelative(r.created_at)}</span>
                </button>
              ))}
            </div>
          )}
        </section>

        {/* 最近流程：最新 6 个（updated_at 排序），点击进编辑器 */}
        <section className="card rounded-[14px]! p-4" data-testid="recent-flows">
          <CardHeader title="最近流程" onMore={() => navigate('/flows')} />
          {loading ? (
            <div className="space-y-1.5">
              {Array.from({ length: 4 }).map((_, i) => (
                <div key={i} className="flex items-center gap-3 px-2 py-2">
                  <SkeletonBlock className="h-8 w-8 shrink-0 rounded-lg" />
                  <SkeletonBlock className="h-3 flex-1" />
                </div>
              ))}
            </div>
          ) : recentFlows.length === 0 ? (
            <EmptyState
              bare
              compact
              title="还没有流程"
              description="点击上方「新建流程」开始编排你的第一条数据流"
              action={
                <button onClick={() => navigate('/flows?new=1')} className="btn btn-primary px-4 text-[12px]">
                  新建流程
                </button>
              }
            />
          ) : (
            <div className="space-y-0.5">
              {recentFlows.map((f) => (
                <button
                  key={f.id}
                  onClick={() => navigate(`/flows/${f.id}`)}
                  className="flex w-full items-center gap-3 rounded-lg px-2 py-2 text-left transition-colors hover:bg-(--bg3)"
                  title={`编辑流程：${f.name}`}
                >
                  <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[linear-gradient(135deg,var(--accent)_0%,#8b5cf6_100%)] shadow-[0_2px_8px_rgba(59,130,246,0.3)]">
                    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden>
                      <circle cx="4" cy="4" r="1.8" stroke="white" strokeWidth="1.4" />
                      <rect x="9.4" y="2.6" width="4.6" height="3.4" rx="1.1" stroke="white" strokeWidth="1.3" />
                      <path d="M5.8 4h3.6M4 5.8v4.4a1.8 1.8 0 001.8 1.8h3.6" stroke="white" strokeWidth="1.3" strokeLinecap="round" />
                      <circle cx="9.4" cy="12" r="1.8" stroke="white" strokeWidth="1.4" />
                    </svg>
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[12px] font-medium text-[var(--text)]">{f.name}</span>
                    <span className="block text-[10px] text-[var(--text-3)]">更新于 {fmtRelative(f.updated_at)}</span>
                  </span>
                  {f.current_version ? (
                    <span className="badge badge-blue shrink-0">已发布</span>
                  ) : (
                    <span className="badge shrink-0">草稿</span>
                  )}
                </button>
              ))}
            </div>
          )}
        </section>
      </div>

      {/* 部分数据加载失败：弱提示 + 重试（数据区仍展示已成功的部分） */}
      {!loading && loadError && (
        <LoadError compact message={`部分数据加载失败：${loadError}`} onRetry={load} />
      )}
    </div>
  )
}
