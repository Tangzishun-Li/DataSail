import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { apiKeyApi, dataSourceApi, flowApi, getApiBase, getCurrentOrgId, getMe, notificationsApi, runsApi, scheduleApi, statsApi, type ScheduleSummary } from '../api/client'
import EmptyState from '../components/EmptyState'
import FirstFlow from '../components/FirstFlow'
import ImportEntry from '../components/ImportEntry'
import { LoadError, SkeletonBlock } from '../components/Skeleton'
import { useIsMobile } from '../lib/mobile'
import { fmtRelative, fmtRelativeShort, fmtTime } from '../lib/time'
import { SOURCE_LABEL, STATUS_LABEL } from '../lib/runLabels'
import type { Flow, FlowRun, StatsOverview } from '../types'
import { FlowActions, FlowScopeSwitch, inFlowScope, type FlowScope } from './flow/FlowShortcuts'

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


function WorkspaceHeader() {
  const me = getMe()
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 1000)
    return () => clearInterval(timer)
  }, [])

  return (
    <header className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-0">
        <h1 className="text-lg font-bold text-(--text)">工作台</h1>
        <p className="mt-1 truncate text-xs text-(--text-2)">
          {greeting(now.getHours())}，{me?.nickname || me?.username || '朋友'}
          <span className="mx-2 text-(--text-3)">·</span>
          {now.toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'short' })}{' '}
          <span className="tabular-nums">{pad2(now.getHours())}:{pad2(now.getMinutes())}:{pad2(now.getSeconds())}</span>
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2 max-md:w-full">
        <Link to="/datasources" className="btn max-md:min-h-10 max-md:flex-1">数据源</Link>
        <Link to="/flows?new=1" className="btn max-md:min-h-10 max-md:flex-1" data-testid="btn-new-flow">新建流程</Link>
        <ImportEntry className="max-md:min-h-10 max-md:flex-auto" />
      </div>
    </header>
  )
}

function Metric({ label, value, sub, icon, to }: {
  label: string
  value: number | null
  sub: string
  icon: ReactNode
  to: string
}) {
  return (
    <Link to={to} className="min-w-0 rounded-lg p-3 hover:bg-(--bg3)" data-testid="stat-card">
      <span className="flex items-center gap-1.5 text-xs text-(--text-2)">{icon}{label}</span>
      <span className="mt-1 flex flex-wrap items-baseline gap-x-2">
        <span className="text-lg font-semibold tabular-nums">{value ?? '—'}</span>
        <span className="truncate text-[11px] text-(--text-3)">{value == null ? '暂不可用' : sub}</span>
      </span>
    </Link>
  )
}

function RecentFlows({ flows, loading, error, retry, mobile }: {
  flows: Flow[]
  loading: boolean
  error: string
  retry: () => void
  mobile: boolean
}) {
  const [scope, setScope] = useState<FlowScope>('all')
  const recent = useMemo(() => flows.filter((flow) => inFlowScope(flow, scope))
    .sort((a, b) => (b.updated_at || '').localeCompare(a.updated_at || ''))
    .slice(0, 6), [flows, scope])

  return (
    <section className="card overflow-hidden rounded-xl! px-4 pb-1 max-md:px-3" data-testid="recent-flows">
      <div className="flex flex-wrap items-center justify-between gap-x-3 border-b border-(--border) pt-2">
        <h2 className="sr-only">最近流程</h2>
        {loading ? <SkeletonBlock className="my-2 h-5 w-44" /> : (
          <FlowScopeSwitch flows={flows} scope={scope} onChange={setScope} firstLabel="最近编辑" />
        )}
        <Link className="py-2 text-xs text-(--text-info) hover:underline" to={scope === 'all' ? '/flows' : `/flows?show=${scope}`}>
          查看全部 →
        </Link>
      </div>
      {loading ? (
        <div role="status" aria-label="正在加载最近流程" className="divide-y divide-(--border)">
          {[0, 1, 2].map((i) => (
            <div key={i} className="flex min-h-16 items-center gap-5">
              <SkeletonBlock className="h-4 w-1/3" />
              <SkeletonBlock className="ml-auto h-7 w-24" />
            </div>
          ))}
        </div>
      ) : error ? (
        <LoadError compact message={error} onRetry={retry} />
      ) : recent.length === 0 ? (
        <EmptyState
          compact bare
          title={scope === 'starred' ? '还没有星标流程' : scope === 'reusable' ? '还没有可换表的流程' : '还没有流程'}
          description={scope === 'starred' ? '在流程列表里点亮星标，把常用流程放到这里。' : '导入 Excel 或 CSV，保存处理步骤。下次只需换一张表。'}
          action={scope === 'starred' ? <Link className="btn" to="/flows">前往流程列表</Link> : <ImportEntry />}
        />
      ) : (
        <ul className="divide-y divide-(--border)">
          {recent.map((f) => (
            <li key={f.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2.5">
              <Link to={`/flows/${f.id}`} className="min-w-0 flex-1 basis-36 rounded-sm hover:text-(--text-info)" title={f.name}>
                <span className="flex items-center gap-1.5">
                  {f.starred && <span className="text-(--text-warn)" aria-label="已星标">★</span>}
                  <span className="truncate text-sm font-semibold">{f.name}</span>
                </span>
                <span className="mt-1 block truncate text-[11px] text-(--text-2)">
                  {f.current_version ? `已发布 ${f.current_version}` : '草稿'} · 更新于 {fmtRelative(f.updated_at)}
                </span>
              </Link>
              {f.last_run_at ? (
                <Link className="hidden items-center gap-2 text-xs text-(--text-2) hover:text-(--text) md:flex" to={`/monitor?flow_id=${f.id}`}>
                  上次运行 <StatusBadge status={f.last_run_status || ''} />
                </Link>
              ) : <span className="hidden text-xs text-(--text-3) md:inline">尚未运行</span>}
              <div className="ml-auto flex justify-end md:w-44">
                <FlowActions flow={f} mobile={mobile} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

/* 卡片标题行：标题 + 右侧「查看全部」链接 */
function CardHeader({ title, onMore }: { title: string; onMore: () => void }) {
  return (
    <div className="mb-2 flex items-center justify-between gap-2">
      <h2 className="text-[13px] font-semibold text-[var(--text)]">{title}</h2>
      <button onClick={onMore} className="text-xs text-(--text-info) transition-colors hover:text-[var(--text)]">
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
  value: number | string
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

function SchedLastStatus({ s }: { s: ScheduleSummary['items'][number] }) {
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
  const isMobile = useIsMobile()
  const [flows, setFlows] = useState<Flow[]>([])
  const [flowLoading, setFlowLoading] = useState(true)
  const [flowError, setFlowError] = useState('')
  const [dss, setDss] = useState({ total: 0, failed: 0 })
  const [keys, setKeys] = useState({ total: 0, expiring: 0 })
  const [runs, setRuns] = useState<FlowRun[]>([])
  const [schedules, setSchedules] = useState<ScheduleSummary>({ total: 0, enabled: 0, failed: 0, items: [] })
  const [overview, setOverview] = useState<StatsOverview | null>(null)
  const [unread, setUnread] = useState(0)
  const [loading, setLoading] = useState(true)
  const [missing, setMissing] = useState<string[]>([])
  const [backendDown, setBackendDown] = useState(false)

  // 流程先到就先显示，统计和定时任务的加载状态不影响编辑入口。
  const loadFlows = useCallback(async () => {
    setFlowLoading(true)
    setFlowError('')
    try {
      setFlows(await flowApi.list())
    } catch (err) {
      setFlowError(err instanceof Error ? err.message : '无法加载最近流程')
    } finally {
      setFlowLoading(false)
    }
  }, [])

  const load = useCallback(async () => {
    setLoading(true)
    const results = await Promise.allSettled([
      dataSourceApi.summary(),
      apiKeyApi.summary(),
      runsApi.list({ limit: 8 }),
      scheduleApi.summary(),
      statsApi.overview(1),
      notificationsApi.unreadCount(),
    ] as const)
    const [d, k, r, sched, ov, unc] = results
    setDss(d.status === 'fulfilled' ? d.value : { total: 0, failed: 0 })
    setKeys(k.status === 'fulfilled' ? k.value : { total: 0, expiring: 0 })
    setRuns(r.status === 'fulfilled' ? r.value.items : [])
    setSchedules(sched.status === 'fulfilled' ? sched.value : { total: 0, enabled: 0, failed: 0, items: [] })
    setOverview(ov.status === 'fulfilled' ? ov.value : null)
    setUnread(unc.status === 'fulfilled' ? unc.value.count : 0)
    const sections = ['数据源', 'API Key', '最近运行', '定时任务', '今日统计', '通知']
    setMissing(sections.filter((_, i) => results[i].status === 'rejected'))
    setLoading(false)
  }, [])

  useEffect(() => {
    loadFlows()
    load()
  }, [loadFlows, load])

  // 顶栏已定时查询服务状态。这里仅在请求失败时补充离线提示。
  const hasErrors = Boolean(flowError || missing.length)
  useEffect(() => {
    if (!hasErrors) {
      setBackendDown(false)
      return
    }
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), 3000)
    let active = true
    fetch(getApiBase() + '/api/health', { signal: ctrl.signal })
      .then((res) => { if (active) setBackendDown(!res.ok) })
      .catch(() => { if (active) setBackendDown(true) })
      .finally(() => clearTimeout(timer))
    return () => {
      active = false
      clearTimeout(timer)
      ctrl.abort()
    }
  }, [hasErrors])

  const publishedCount = flows.filter((f) => f.current_version).length
  const todayFail = (overview?.summary.failed ?? 0) - (overview?.summary.cancelled ?? 0)
  const todayOk = overview?.summary.success ?? 0
  const todayLimit = overview?.summary.rate_limited ?? 0
  const scheduleToday = overview?.sources.find((x) => x.source === 'schedule')?.runs ?? 0


  const { expiring: expiringKeys } = keys
  const { failed: failedDss } = dss
  const riskTotal = unread + expiringKeys + failedDss + todayFail
  const { enabled: enabledSchedules, failed: failedSchedules, items: recentSchedules } = schedules

  if (!flowLoading && !loading && !hasErrors && getCurrentOrgId() === null &&
      !flows.length && !dss.total && !keys.total && !schedules.total && !runs.length && !riskTotal) {
    return <FirstFlow />
  }

  return (
    <div className="mx-auto max-w-6xl p-6 max-md:p-3 max-md:pb-10" data-testid="dashboard-page">
      <WorkspaceHeader />
      {backendDown && (
        <div className="mb-3 rounded-lg border border-(--danger)/30 bg-(--danger)/10 px-3 py-2 text-xs text-(--text-danger)" data-testid="banner-backend-down">
          后端未连接，部分数据暂不可用。
        </div>
      )}
      <RecentFlows flows={flows} loading={flowLoading} error={flowError} retry={loadFlows} mobile={isMobile} />

      {missing.length > 0 && !loading && (
        <LoadError compact message={`${missing.join('、')}加载失败`} onRetry={load} />
      )}
      <nav className="card mt-4 grid grid-cols-2 gap-1 rounded-xl! p-1 lg:grid-cols-4" data-testid="stat-cards" aria-label="工作区概览">
        {loading ? (
          [0, 1, 2, 3].map((i) => <SkeletonBlock key={i} className="m-3 h-12" />)
        ) : (
          <>
            <Metric label="流程" value={flowError || flowLoading ? null : flows.length} sub={`${publishedCount} 已发布`} icon={<IcFlow />} to="/flows" />
            <Metric label="数据源" value={missing.includes('数据源') ? null : dss.total} sub="管理连接" icon={<IcDatabase />} to="/datasources" />
            <Metric label="API Key" value={missing.includes('API Key') ? null : keys.total} sub="管理调用凭证" icon={<IcKey />} to="/apikeys" />
            <Metric label="今日运行" value={overview?.summary.runs ?? null} sub={[
              `成功 ${todayOk}`, `失败 ${todayFail}`,
              todayLimit ? `限流 ${todayLimit}` : '',
              overview?.summary.cancelled ? `已取消 ${overview.summary.cancelled}` : '',
              overview?.summary.running ? `运行中 ${overview.summary.running}` : '',
            ].filter(Boolean).join(' · ')} icon={<IcActivity />} to="/monitor?days=1" />
          </>
        )}
      </nav>

      {riskTotal === 0 && !loading && !missing.length ? (
        <p className="mt-3 text-xs text-(--text-3)" data-testid="run28a-risk-ok">暂无待处理的通知或风险。</p>
      ) : riskTotal > 0 && !loading && (
        <section className="mt-4" data-testid="risk-block">
          <h2 className="mb-2 text-[13px] font-semibold">
            待办与风险 <span data-testid="run28a-risk-total" className="ml-1 text-xs font-normal text-(--text-3)">共 {riskTotal} 项</span>
          </h2>

          <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,205px),1fr))] gap-2" data-testid="risk-cards">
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
                onClick={() => navigate('/monitor?status=error&days=1')}
              />
            )}
          </div>

        </section>
      )}

      <div className="mt-4 grid gap-4 xl:grid-cols-2">

        <section className="card min-w-0 rounded-xl! p-4 max-md:p-3" data-testid="recent-runs">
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
          ) : missing.includes('最近运行') ? (
            <p className="py-6 text-center text-xs text-(--text-3)">暂时无法读取运行记录。</p>
          ) : runs.length === 0 ? (
            <EmptyState
              bare
              compact
              title="还没有运行记录"
              description="流程试运行、定时任务或开放端口调用后，运行记录会出现在这里"
              action={
                <button onClick={() => navigate('/monitor')} className="btn px-4 text-[12px]">
                  查看运行监控
                </button>
              }
            />
          ) : (
            <div className="space-y-0.5">
              {runs.map((r) => (
                <button
                  key={r.id}
                  onClick={() => navigate(`/monitor?run_id=${r.id}`)}
                  className="flex w-full items-center gap-2.5 rounded-lg px-1.5 py-2 text-left transition-colors hover:bg-(--bg3) active:bg-(--bg3)"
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

        <section className="card min-w-0 rounded-xl! p-4 max-md:p-3" data-testid="sched-block">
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
          ) : missing.includes('定时任务') ? (
            <p className="py-6 text-center text-xs text-(--text-3)">暂时无法读取定时任务。</p>
          ) : schedules.total === 0 ? (
            <EmptyState
              bare
              compact
              title="还没有定时任务"
              description="发布流程后，可按计划自动运行并保留每次记录。"
              action={
                <button onClick={() => navigate('/schedules?new=1')} className="btn btn-primary px-4 text-[12px]">
                  新建定时任务
                </button>
              }
            />
          ) : (
            <>
              <div className="grid grid-cols-3 gap-2" data-testid="sched-stats">
                <SchedStat testid="sched-stat-enabled" label="启用" value={enabledSchedules} sub="个定时任务" tone="green" />
                <SchedStat testid="sched-stat-today" label="今日触发" value={overview ? scheduleToday : '—'} sub="次（定时来源）" tone="blue" />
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
                        className="badge badge-blue hidden shrink-0 items-center gap-1.5 whitespace-nowrap sm:flex xl:hidden 2xl:flex"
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

      </div>
    </div>
  )
}
