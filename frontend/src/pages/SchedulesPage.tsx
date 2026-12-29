import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { flowApi, runsApi, scheduleApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import RunDetailDrawer from '../components/RunDetailDrawer'
import RunHistoryDrawer from '../components/RunHistoryDrawer'
import { LoadError, TableSkeleton } from '../components/Skeleton'
import { ConfirmDialog, Modal, Segmented, Select, Toggle } from '../components/ui'
import { toast } from '../lib/toast'
import { StaggerRows } from '../lib/motion'
import { cronHumanOrNull } from '../lib/cronHuman'
import { getSchedulesSort, getSchedulesView, setSchedulesSort, setSchedulesView } from '../lib/prefs'
import { useIsMobile } from '../lib/mobile'
import { MobilePageHeader } from '../components/MobilePageHeader'
import { BatchActionBar } from '../components/BatchActionBar'
import { ActionSheet, type Action } from '../components/ActionSheet'
import type { SchedulesSortKey, SchedulesSortPref } from '../lib/prefs'
import { fmtTime } from '../lib/time'
import type { FlowRun, ScheduleCalendar, ScheduleImportResult, ScheduleItem, ScheduleRun, ScheduleStats } from '../types'
/* 常用 cron 快捷预设 */
const CRON_PRESETS: { label: string; expr: string }[] = [
  { label: '每 5 分钟', expr: '*/5 * * * *' },
  { label: '每小时', expr: '0 * * * *' },
  { label: '每天 09:00', expr: '0 9 * * *' },
  { label: '每周一 09:00', expr: '0 9 * * 1' },
  { label: '每月 1 号 09:00', expr: '0 9 1 * *' },
]

/* Run40-C：常用时区预设（下拉建议；允许手动输入任意 IANA 名，服务端 zoneinfo 兜底校验） */
const TZ_PRESETS = [
  'Asia/Shanghai',
  'UTC',
  'Asia/Tokyo',
  'Asia/Hong_Kong',
  'Asia/Singapore',
  'Asia/Seoul',
  'Asia/Kolkata',
  'America/New_York',
  'America/Los_Angeles',
  'Europe/London',
  'Europe/Paris',
  'Europe/Berlin',
  'Australia/Sydney',
]

/* Run40-C：IANA 时区名即时校验（Intl 可识别即合法；服务端 zoneinfo 仍是保存时最终裁决） */
function validateTzName(tz: string): string | null {
  const t = tz.trim()
  if (!t) return '时区不能为空'
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: t })
    return null
  } catch {
    return `无效的 IANA 时区名「${t}」`
  }
}

/* Run20-D：cron 5 段即时粗校验（分 0-59 / 时 0-23 / 日 1-31 / 月 1-12 / 周 0-6）。
   每段允许 *、步长、a,b、a-b、a/b 组合；只做即时反馈，后端 croniter 仍是保存时的最终裁决。 */
const CRON_FIELDS: { name: string; lo: number; hi: number }[] = [
  { name: '分', lo: 0, hi: 59 },
  { name: '时', lo: 0, hi: 23 },
  { name: '日', lo: 1, hi: 31 },
  { name: '月', lo: 1, hi: 12 },
  { name: '周', lo: 0, hi: 6 },
]

function checkCronField(field: string, lo: number, hi: number): string | null {
  for (const item of field.split(',')) {
    if (item === '*') continue
    let m = /^\*\/(\d{1,2})$/.exec(item)
    if (m) {
      const step = Number(m[1])
      if (step < 1 || step > hi) return `步长 ${step} 超出范围 1-${hi}`
      continue
    }
    // a / a-b / a/b / a-b/b（b 缺省时取段上限，与 croniter 语义一致）
    m = /^(\d{1,2})(?:-(\d{1,2}))?(?:\/(\d{1,2}))?$/.exec(item)
    if (m) {
      const a = Number(m[1])
      const b = m[2] ? Number(m[2]) : a
      const step = m[3] ? Number(m[3]) : 1
      if (a < lo || a > hi || b < lo || b > hi || a > b) return `取值 ${a}-${b} 超出范围 ${lo}-${hi}`
      if (step < 1 || step > hi) return `步长 ${step} 超出范围 1-${hi}`
      continue
    }
    return `含非法字符「${item}」（仅支持 *、*/n、a,b、a-b、a/b）`
  }
  return null
}

function validateCron(expr: string): { ok: true } | { ok: false; msg: string } {
  const parts = expr.trim().split(/\s+/)
  if (parts.length !== 5) {
    return { ok: false, msg: `cron 表达式必须为 5 段（分 时 日 月 周），当前 ${parts.length} 段` }
  }
  for (let i = 0; i < 5; i++) {
    const err = checkCronField(parts[i], CRON_FIELDS[i].lo, CRON_FIELDS[i].hi)
    if (err) return { ok: false, msg: `第 ${i + 1} 段（${CRON_FIELDS[i].name}）${err}` }
  }
  return { ok: true }
}

/* Run26-E：参数 JSON 即时校验（输入即反馈，与 FlowEditorPage validateDebugJson 同款思路）。
   口径与保存时 parseParams 兜底一致：空串/{} 视为合法（等价无参数）；必须是 JSON 对象（数组/标量报「必须是 JSON 对象」）。
   返回错误信息，null = 合法。 */
function validateParamsJson(v: string): string | null {
  const t = v.trim()
  if (!t) return null
  try {
    const parsed = JSON.parse(t)
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return '必须是 JSON 对象'
    return null
  } catch (e: any) {
    return e?.message ?? 'JSON 语法错误'
  }
}

/* Run20-D：后端按指定时区返回触发时间（ISO 带偏移），格式化 MM-DD HH:MM（不受浏览器时区影响）。
   Run40-C：时区随表单 tz 走——默认 Asia/Shanghai 保持原口径，其他时区按各自墙钟显示。 */
function fmtTz(iso: string, tz: string): string {
  const d = new Date(iso)
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: tz,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(d)
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? ''
  return `${get('month')}-${get('day')} ${get('hour')}:${get('minute')}`
}

// 与服务端一致的占位符渲染（Asia/Shanghai 口径由后端保证，这里仅预览）
function renderParamsClient(params: Record<string, any>): Record<string, any> {
  const pad = (n: number) => String(n).padStart(2, '0')
  const now = new Date()
  const fmtDate = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  const mapping: Record<string, string> = {
    '{{today}}': fmtDate(now),
    '{{yesterday}}': fmtDate(yesterday),
    '{{now}}': `${fmtDate(now)}T${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`,
  }
  const walk = (v: any): any => {
    if (typeof v === 'string') {
      let out = v
      for (const [k, val] of Object.entries(mapping)) out = out.replaceAll(k, val)
      return out
    }
    if (Array.isArray(v)) return v.map(walk)
    if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([k, val]) => [k, walk(val)]))
    return v
  }
  return walk(params)
}

/* 后端落库时间为 naive UTC（SQLite 存 naive 视作 UTC）：无时区后缀时补 Z 按 UTC 解析，
   否则本地时区会整体偏移 8 小时（与 DataSourcesPage/ApiKeysPage 同一约定） */
const parseBackendTime = (iso: string | null): number | null => {
  if (!iso) return null
  const d = new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : iso + 'Z')
  return Number.isNaN(d.getTime()) ? null : d.getTime()
}

/* L3：相对时间（刚刚 / N 分钟前 / N 小时前 / N 天前，超过 7 天回退具体日期） */
const fmtRelative = (iso: string | null): string => {
  const t = parseBackendTime(iso)
  if (t === null) return '—'
  const min = Math.floor((Date.now() - t) / 60000)
  if (min < 1) return '刚刚'
  if (min < 60) return `${min} 分钟前`
  const h = Math.floor(min / 60)
  if (h < 24) return `${h} 小时前`
  const d = Math.floor(h / 24)
  if (d < 7) return `${d} 天前`
  return new Date(t).toLocaleDateString()
}

/* L3：完整时间（naive UTC 补 Z 后转本地，用于徽标 tooltip） */
const fmtTimeUtc = (iso: string | null): string => {
  const t = parseBackendTime(iso)
  return t === null ? '—' : new Date(t).toLocaleString()
}

/* L3：上次运行状态徽标 —— 成功绿 / 失败红 / 限流黄 / 进行中蓝（spinner）/ 已取消灰；从未运行灰点「—」。
   有 last_run_id 且非进行中时可点击，打开对应 run 的详情抽屉。 */
const LAST_STATUS_META: Record<string, { label: string; cls: string; spin?: boolean }> = {
  ok: { label: '成功', cls: 'badge-green' },
  error: { label: '失败', cls: 'badge-red' },
  rate_limited: { label: '限流', cls: 'badge-amber' },
  running: { label: '进行中', cls: 'badge-blue', spin: true },
  cancelled: { label: '已取消', cls: '' },
}

/* ---------- Run56-C：调度列表排序（纯前端内存态，作用于服务端搜索/筛选结果之后；三态循环 升序→降序→取消） ---------- */
/* 上次运行状态权重：失败/限流/进行中/已取消/成功（error 优先展示；从未运行 = 无状态，恒排最后） */
const LAST_STATUS_WEIGHT: Record<string, number> = {
  error: 0,
  rate_limited: 1,
  running: 2,
  cancelled: 3,
  ok: 4,
}
const LAST_STATUS_WEIGHT_FALLBACK = 3 // 未知状态按 cancelled 级

/** 排序列取值：名称按显示文本（zh-CN 字典序）、时间列按时间戳；空值（无下次运行/从未运行）恒排最后 */
const scheduleSortValue = (s: ScheduleItem, key: SchedulesSortKey): string | number | null => {
  switch (key) {
    case 'name':
      return s.name
    case 'next_run_at':
      return parseBackendTime(s.next_run_at)
    case 'last_run_at': {
      if (!s.last_status) return null
      const t = parseBackendTime(s.last_run_at)
      if (t === null) return null
      return (LAST_STATUS_WEIGHT[s.last_status] ?? LAST_STATUS_WEIGHT_FALLBACK) * 1e13 + t
    }
  }
}

/** 可排序表头：点击 升序→降序→取消 三态循环（null=未排序）；当前列 ▲/▼ 指示 + aria-label 供冒烟断言。
    Run56-C 对齐 UsersPage SortHeader / FlowsPage FlowSortBar 交互（与 Run22-D 同款实现）。 */
function SortHeader({
  col,
  label,
  sort,
  onToggle,
  testId,
}: {
  col: SchedulesSortKey
  label: string
  sort: SchedulesSortPref
  onToggle: (c: SchedulesSortKey) => void
  testId?: string
}) {
  const active = sort?.key === col
  const dir = active ? sort!.dir : null
  const sortLabel = active ? `，当前${dir === 'asc' ? '升序' : '降序'}` : ''
  const sortTitle = !active
    ? `按${label}排序`
    : dir === 'asc'
      ? `按${label}排序（当前升序，再次点击降序）`
      : `按${label}排序（当前降序，再次点击取消）`
  return (
    <th data-testid={testId}>
      <button
        type="button"
        onClick={() => onToggle(col)}
        aria-label={`按${label}排序${sortLabel}`}
        title={sortTitle}
        className={`flex w-full cursor-pointer select-none items-center gap-1 transition-colors ${
          active ? 'text-[var(--text-2)]' : 'hover:text-[var(--text-2)]'
        }`}
      >
        {label}
        {active && (
          <span
            aria-label={`排序指示：按${label}${dir === 'asc' ? '升序' : '降序'}`}
            className="text-[9px] leading-none text-[var(--accent)]"
          >
            {dir === 'asc' ? '▲' : '▼'}
          </span>
        )}
      </button>
    </th>
  )
}

function LastRunCell({ s, onOpen }: { s: ScheduleItem; onOpen: (runId: number) => void }) {
  if (!s.last_status) {
    return (
      <span className="flex items-center gap-1.5 text-[12px] text-[var(--text-3)]" title="从未运行">
        <span className="inline-block h-1.5 w-1.5 rounded-full bg-[var(--text-3)]/50" />—
      </span>
    )
  }
  const meta = LAST_STATUS_META[s.last_status] ?? { label: s.last_status, cls: '' }
  const body = (
    <>
      {meta.spin && (
        <span className="inline-block h-2.5 w-2.5 animate-spin rounded-full border-[1.5px] border-[#3b82f6]/30 border-t-[#3b82f6]" />
      )}
      {meta.label}
      <span className="tnum text-[10px] opacity-75">{fmtRelative(s.last_run_at)}</span>
      {s.last_duration_s != null && <span className="tnum text-[10px] opacity-60">{s.last_duration_s}s</span>}
    </>
  )
  if (s.last_run_id && s.last_status !== 'running') {
    return (
      <button
        onClick={() => onOpen(s.last_run_id!)}
        title={`${fmtTimeUtc(s.last_run_at)} · 耗时 ${s.last_duration_s ?? 0}s（点击查看运行详情）`}
        className={`badge cursor-pointer whitespace-nowrap transition-colors hover:brightness-125 ${meta.cls}`}
      >
        {body}
      </button>
    )
  }
  return (
    <span className={`badge whitespace-nowrap ${meta.cls}`} title="进行中">
      {body}
    </span>
  )
}

/* Run32-F：累计成功率微展示 —— 100% 绿 / 0% 红 / 中间态琥珀 / 无运行灰「—」。
   title 悬浮显示累计明细（运行/成功/失败次数）；与 Run30-F「自动暂停」徽标并存不冲突。 */
function SuccessRateBadge({ s }: { s: ScheduleItem }) {
  const runCount = s.run_count ?? 0
  const okCount = s.success_count ?? 0
  const testId = `schedule-success-rate-${s.id}`
  if (runCount === 0) {
    return (
      <span
        className="text-[11px] text-[var(--text-3)]"
        title="从未运行，暂无成功率统计"
        data-testid={testId}
      >
        —
      </span>
    )
  }
  const rate = Math.round((okCount / runCount) * 100)
  const cls = rate === 100 ? 'badge-green' : rate === 0 ? 'badge-red' : 'badge-amber'
  return (
    <span
      className={`badge whitespace-nowrap ${cls}`}
      title={`累计运行 ${runCount} 次 · 成功 ${okCount} 次 · 失败 ${runCount - okCount} 次（成功率 ${rate}%）`}
      data-testid={testId}
    >
      {rate}%（{okCount}/{runCount}）
    </span>
  )
}

/* ---------- Run59-D：调度任务成功率统计（窗口内聚合，懒加载） ---------- */
const fmtMs = (ms: number | null | undefined): string => {
  if (ms == null || ms === 0) return '—'
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`
}

/** 窗口成功率 → 徽标色（100% 绿 / 0% 红 / 中间态琥珀；无运行灰） */
const statsRateCls = (st: ScheduleStats | null): string => {
  if (!st || st.total_runs === 0) return ''
  const rate = Math.round(st.success_rate * 100)
  return rate === 100 ? 'badge-green' : rate === 0 ? 'badge-red' : 'badge-amber'
}

/* Run59-D：列表行内「近 7 天」迷你统计徽标。
   数据懒加载：首次悬浮（mouseenter）或点击才请求 stats API（不随列表批量拉取）；
   已加载后缓存于组件实例，重复悬浮/点击不重复请求。展示窗口成功率 + 总次数，
   title 悬浮明细（成功/失败/限流/平均耗时/最近失败）；点击打开统计抽屉。 */
function ScheduleStatsMini({ s, onOpen }: { s: ScheduleItem; onOpen: (sid: number) => void }) {
  const [stats, setStats] = useState<ScheduleStats | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const reqRef = useRef(0)

  const load = async () => {
    if (stats || loading) return
    const reqId = ++reqRef.current
    setLoading(true)
    setError('')
    try {
      const d = await scheduleApi.stats(s.id, 7)
      if (reqRef.current === reqId) setStats(d)
    } catch (e: any) {
      if (reqRef.current === reqId) setError(e.message || '加载失败')
    } finally {
      if (reqRef.current === reqId) setLoading(false)
    }
  }

  const rate = stats && stats.total_runs > 0 ? Math.round(stats.success_rate * 100) : 0
  const title = stats
    ? `近 ${stats.days} 天：运行 ${stats.total_runs} 次 · 成功 ${stats.success} · 失败 ${stats.failed} · 限流 ${stats.rate_limited} · 平均耗时 ${fmtMs(stats.avg_duration_ms)}${
        stats.last_failure_at ? ` · 最近失败 ${fmtTimeUtc(stats.last_failure_at)}` : ''
      }`
    : '悬浮或点击查看近 7 天成功率统计（点击展开详情抽屉）'

  return (
    <button
      type="button"
      data-testid={`schedule-stats-${s.id}`}
      onMouseEnter={() => void load()}
      onClick={() => {
        void load()
        onOpen(s.id)
      }}
      title={title}
      className={`badge whitespace-nowrap transition-colors hover:brightness-125 ${statsRateCls(stats)}`}
    >
      {stats ? `${rate}%（${stats.total_runs} 次）` : loading ? '近7天 …' : error ? '统计加载失败' : '近7天 —'}
    </button>
  )
}

/* Run59-D：成功率统计抽屉（点击行内迷你徽标展开）。
   打开时懒加载 7 天 + 30 天两组窗口统计（Promise.all，仅此一次）；展示成功率
   大字 + 成功/失败/限流/平均耗时明细 + 最近失败时间；Esc/遮罩关闭。 */
function ScheduleStatsDrawer({ schedule, onClose }: { schedule: ScheduleItem; onClose: () => void }) {
  const [stats7, setStats7] = useState<ScheduleStats | null>(null)
  const [stats30, setStats30] = useState<ScheduleStats | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const reqRef = useRef(0)

  const load = async () => {
    const reqId = ++reqRef.current
    setLoading(true)
    setError('')
    try {
      const [d7, d30] = await Promise.all([scheduleApi.stats(schedule.id, 7), scheduleApi.stats(schedule.id, 30)])
      if (reqRef.current !== reqId) return
      setStats7(d7)
      setStats30(d30)
    } catch (e: any) {
      if (reqRef.current === reqId) setError(e.message || '加载失败')
    } finally {
      if (reqRef.current === reqId) setLoading(false)
    }
  }

  useEffect(() => {
    void load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [schedule.id])

  // Esc 关闭（capture 阶段，与 RunHistoryDrawer 同款防吞策略）
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      onClose()
    }
    document.addEventListener('keydown', esc, true)
    return () => document.removeEventListener('keydown', esc, true)
  }, [onClose])

  const lastFail = stats7?.last_failure_at ?? stats30?.last_failure_at

  return (
    <div
      className="fixed inset-0 z-[100] flex justify-end bg-black/60 backdrop-blur-sm"
      onMouseDown={onClose}
      data-testid="schedule-stats-drawer"
    >
      <div
        className="ds-drawer-in motion-reduce:animate-none flex h-full w-[560px] max-w-[94vw] flex-col border-l border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_97%,transparent)] shadow-[-24px_0_60px_rgba(0,0,0,.5)] backdrop-blur-xl"
        onMouseDown={(e) => e.stopPropagation()}
      >
        {/* 头部 */}
        <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-3">
          <div className="min-w-0">
            <div className="text-[14px] font-semibold text-[var(--text)]">成功率统计 · {schedule.name}</div>
            <div className="mt-0.5 truncate text-[11px] text-[var(--text-3)]">
              {schedule.flow_name} <span className="font-mono">#{schedule.id}</span> · cron {schedule.cron}
            </div>
          </div>
          <button
            onClick={onClose}
            className="rounded-md p-1 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)] active:scale-90"
            title="关闭（Esc）"
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
              <path d="M2 2L10 10M10 2L2 10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        {/* 内容 */}
        <div className="flex-1 overflow-y-auto px-4 py-4">
          {loading ? (
            <TableSkeleton rows={4} cols={3} />
          ) : error ? (
            <LoadError compact message={`统计加载失败：${error}`} onRetry={load} />
          ) : (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3">
                {[stats7, stats30].map((st, i) => {
                  const is7 = i === 0
                  const title = is7 ? '近 7 天' : '近 30 天'
                  const rate = st && st.total_runs > 0 ? Math.round(st.success_rate * 100) : 0
                  const rateCls = !st || st.total_runs === 0
                    ? 'text-[var(--text-3)]'
                    : rate === 100
                      ? 'text-[var(--text-ok)]'
                      : rate === 0
                        ? 'text-[var(--text-danger)]'
                        : 'text-[var(--text-warn)]'
                  return (
                    <div
                      key={is7 ? 'd7' : 'd30'}
                      data-testid={`schedule-stats-card-${is7 ? '7' : '30'}`}
                      className="rounded-xl border border-[var(--border)] bg-[var(--bg2)] p-4"
                    >
                      <div className="text-[12px] font-medium text-[var(--text-2)]">{title}</div>
                      <div className={`mt-2 text-[30px] font-bold leading-none tnum ${rateCls}`}>
                        {st ? `${rate}%` : '—'}
                      </div>
                      {st && (
                        <>
                          <div className="mt-2 text-[11px] text-[var(--text-3)]">
                            运行 <span className="tnum text-[var(--text-2)]">{st.total_runs}</span> 次 · 成功{' '}
                            <span className="tnum text-[var(--text-ok)]">{st.success}</span> · 失败{' '}
                            <span className="tnum text-[var(--text-danger)]">{st.failed}</span> · 限流{' '}
                            <span className="tnum text-[var(--text-warn)]">{st.rate_limited}</span>
                          </div>
                          <div className="mt-1 text-[11px] text-[var(--text-3)]">
                            平均耗时 <span className="tnum text-[var(--text-2)]">{fmtMs(st.avg_duration_ms)}</span>
                          </div>
                        </>
                      )}
                    </div>
                  )
                })}
              </div>
              {/* 最近失败 + 窗口说明 */}
              <div className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-3 text-[11px] text-[var(--text-2)]">
                <div data-testid="schedule-stats-last-failure" className="flex items-center gap-1.5">
                  <span className="text-[var(--text-3)]">最近失败</span>
                  <span className={`tnum ${lastFail ? 'text-[var(--text-danger)]' : ''}`}>
                    {lastFail ? fmtTimeUtc(lastFail) : '窗口内无失败'}
                  </span>
                </div>
                <div className="mt-1 text-[10px] text-[var(--text-3)]">
                  统计口径：该任务过去 7 / 30 天（上海自然日）触发产生的运行；成功 = status=ok，限流与进行中不计成败，平均耗时仅含已结束运行
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

/* Run43-E：调度日历常量——月历网格（周一~周日中文列头）+ 调度颜色点。
   颜色点按调度 id 取确定性色（同任务跨月同色，视觉可追溯）；徽标本体复用列表 badge 样式。 */
const CALENDAR_DOT_COLORS = ['#3b82f6', '#10b981', '#f59e0b', '#8b5cf6', '#ec4899', '#06b6d4', '#ef4444', '#84cc16']
const calendarDotColor = (id: number) => CALENDAR_DOT_COLORS[id % CALENDAR_DOT_COLORS.length]
const WEEKDAY_HEADERS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

/* 最近运行弹窗内单条记录：状态徽章（成功绿/失败红/限流黄/已取消紫/运行中蓝）+ 版本 + 时间 + 耗时/行数 */

/* N5：版本号 vN 转数字（v10 > v9 需数值比较，字符串比较会错） */
const versionNum = (v: string | undefined | null): number => {
  const n = parseInt(String(v ?? '').replace(/^v/i, ''), 10)
  return Number.isNaN(n) ? -1 : n
}

function RunLogRow({ r }: { r: ScheduleRun }) {
  const statusLabel =
    r.status === 'ok' ? '成功' : r.status === 'error' ? '失败' : r.status === 'rate_limited' ? '限流' : r.status === 'cancelled' ? '已取消' : r.status === 'running' ? '运行中' : r.status
  return (
    <div className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-3 transition-colors hover:border-[var(--border-strong)]">
      <div className="flex flex-wrap items-center gap-2">
        <span
          className={`badge ${
            r.status === 'ok' ? 'badge-green' : r.status === 'error' ? 'badge-red' : r.status === 'rate_limited' ? 'badge-amber' : r.status === 'cancelled' ? 'badge-violet' : r.status === 'running' ? 'badge-blue' : ''
          }`}
        >
          {statusLabel}
        </span>
        <span className="code-chip">{r.version}</span>
        <span className="text-[11px] text-[var(--text-2)]">{fmtTime(r.created_at)}</span>
        <span className="tnum ml-auto text-right text-[11px] text-[var(--text-2)]">
          {r.duration_ms} ms · {r.row_count} 行
          {r.params_keys.length > 0 && <> · 参数: {r.params_keys.join(', ')}</>}
        </span>
      </div>
      {r.error && <div className="mt-1.5 break-all font-mono text-[11px] text-[var(--text-danger)]">{r.error}</div>}
    </div>
  )
}

/* K3 多选：行首复选框（遵循全站「无原生 checkbox」约定，用设计令牌自绘） */
function RowCheck({ checked, onChange, title, testId }: { checked: boolean; onChange: () => void; title?: string; testId?: string }) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={checked}
      aria-label={title}
      title={title}
      data-testid={testId}
      onClick={(e) => {
        e.stopPropagation()
        onChange()
      }}
      className={`flex h-[16px] w-[16px] shrink-0 items-center justify-center rounded-[5px] border transition-all duration-150 ${
        checked
          ? 'border-[var(--accent)] bg-[var(--accent)] shadow-[0_0_8px_color-mix(in_srgb,var(--accent)_40%,transparent)]'
          : 'border-[var(--border-strong)] bg-transparent hover:border-[var(--accent)]'
      }`}
    >
      {checked && (
        <svg width="10" height="10" viewBox="0 0 16 16" fill="none" stroke="white" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3 8.5l3.2 3.2L13 4.5" />
        </svg>
      )}
    </button>
  )
}

/* Run26-C：cron 列 = 原文 code-chip + 灰色小字中文描述（title 悬浮原文；无法描述时仅剩 chip）。
   Run40-C：同格附时区标注（IANA 名徽标，title 说明 cron 按此时区解释） */
function CronCell({ cron, tz }: { cron: string; tz?: string }) {
  const desc = cronHumanOrNull(cron)
  const tzName = tz || 'Asia/Shanghai'
  return (
    <div className="flex items-baseline gap-1.5">
      <code className="code-chip text-[var(--text-info)]" title={cron}>
        {cron}
      </code>
      {desc && (
        <span data-testid="schedule-cron-human" title={cron} className="whitespace-nowrap text-[11px] text-[var(--text-3)]">
          {desc}
        </span>
      )}
      <span
        data-testid={`schedule-tz-${tzName}`}
        title={`cron 按 ${tzName} 时区解释`}
        className="badge whitespace-nowrap font-mono text-[10px]"
      >
        {tzName}
      </span>
    </div>
  )
}

/* ================= M2 手机形态：调度卡列表 + ActionSheet（数据/筛选/排序逻辑完全复用） ================= */

/* 状态徽标：启用绿 / 暂停灰 / 自动暂停红（Run30-F 连续失败达阈值）——与桌面状态列同色 token */
function SchedStateBadge({ s }: { s: ScheduleItem }) {
  const autoPaused = !s.enabled && (s.consecutive_failures ?? 0) > 0
  const cls = s.enabled ? 'badge-green' : autoPaused ? 'badge-red' : ''
  const label = s.enabled ? '启用' : autoPaused ? '自动暂停' : '暂停'
  return (
    <span
      className={`badge shrink-0 whitespace-nowrap ${cls}`}
      title={autoPaused ? `连续失败 ${s.consecutive_failures} 次（阈值 ${s.auto_pause_threshold ?? 5}）已自动暂停` : undefined}
    >
      {label}
    </span>
  )
}

/* 下次运行行：蓝色时间徽标 + ⏭ 已跳过标记（与桌面同款视觉，窄屏换行展示） */
function NextRunLine({ s }: { s: ScheduleItem }) {
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-1.5">
      <span className="text-[10px] text-[var(--text-3)]">下次</span>
      {s.next_run_at ? (
        <span className="badge badge-blue flex items-center gap-1.5 whitespace-nowrap">
          <svg width="10" height="10" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
            <circle cx="8" cy="8" r="6.2" />
            <path d="M8 4.6V8l2.4 1.6" />
          </svg>
          {fmtTime(s.next_run_at)}
          {s.skip_next_run && (
            <span data-testid={`schedule-skipped-${s.id}`} className="flex items-center gap-0.5 text-[var(--text-warn)]" title="已设置跳过下一次运行">
              <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                <path d="m4 5 8 7-8 7V5Z" />
                <path d="m13 5 8 7-8 7V5Z" />
              </svg>
              已跳过
            </span>
          )}
        </span>
      ) : (
        <span className="text-[12px] text-[var(--text-3)]">—</span>
      )}
    </div>
  )
}

/* 调度卡：名称+状态 / 流程·cron·中文描述 / 下次运行+上次运行徽标；点卡片出 ActionSheet */
function ScheduleCard({
  s,
  checked,
  selectMode,
  onCheck,
  onOpenActions,
}: {
  s: ScheduleItem
  checked: boolean
  selectMode: boolean
  onCheck: () => void
  onOpenActions: () => void
}) {
  const desc = cronHumanOrNull(s.cron)
  return (
    <div
      role="button"
      tabIndex={0}
      aria-label={`定时任务「${s.name}」，打开操作菜单`}
      onClick={onOpenActions}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') onOpenActions()
      }}
      data-testid="schedule-card"
      className={`card card-hover relative flex cursor-pointer flex-col gap-1.5 rounded-[14px] p-3 pl-[18px] active:scale-[0.99] ${
        checked ? 'ring-2 ring-(--accent)' : ''
      }`}
    >
      {/* 左侧状态色条（沿用现有 token 色，不发明新色） */}
      <span
        aria-hidden
        className={`absolute inset-y-2 left-0 w-[5px] rounded-full ${
          s.enabled ? 'bg-[var(--ok)]' : (s.consecutive_failures ?? 0) > 0 ? 'bg-[var(--danger)]' : 'bg-[var(--border-strong)]'
        }`}
      />
      <div className="flex items-center justify-between gap-2">
        <span className="flex min-w-0 items-center gap-2">
          {selectMode && (
            <span
              role="checkbox"
              aria-checked={checked}
              aria-label={checked ? `取消选择「${s.name}」` : `选择「${s.name}」`}
              onClick={(e) => {
                e.stopPropagation()
                onCheck()
              }}
              className={`flex h-[22px] w-[22px] shrink-0 cursor-pointer items-center justify-center rounded-[6px] border transition-all duration-150 ${
                checked
                  ? 'border-[var(--accent)] bg-[var(--accent)] shadow-[0_0_8px_color-mix(in_srgb,var(--accent)_40%,transparent)]'
                  : 'border-[var(--border-strong)] bg-[var(--bg-panel)]'
              }`}
              data-testid={`schedule-check-${s.id}`}
            >
              {checked && (
                <svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="white" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M3 8.5l3.2 3.2L13 4.5" />
                </svg>
              )}
            </span>
          )}
          <span className="min-w-0 truncate text-[14px] font-semibold text-[var(--text)]">{s.name}</span>
        </span>
        <SchedStateBadge s={s} />
      </div>
      <div className="min-w-0 truncate text-[11px] text-[var(--text-3)]">
        {s.flow_name}
        <span className="font-mono"> #{s.flow_id} · {s.version}</span>
      </div>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-[var(--text-2)]">
        <code className="code-chip font-mono text-[var(--text-info)]" title={`${s.cron} · 按 ${s.tz || 'Asia/Shanghai'} 解释`}>
          {s.cron}
        </code>
        {desc && <span className="truncate text-[var(--text-3)]">{desc}</span>}
      </div>
      <div className="mt-0.5 flex flex-wrap items-center justify-between gap-1.5 border-t border-[var(--border)] pt-1.5">
        <NextRunLine s={s} />
        <LastRunCell s={s} onOpen={() => {}} />
      </div>
    </div>
  )
}

/* 卡片操作菜单动作表（与桌面操作列一一对应；危险项标红） */
function scheduleCardActions(
  s: ScheduleItem,
  busy: { runningId: number | null; updatingId: number | null; skipBusyId: number | null },
  handlers: {
    runNow: () => void
    openRuns: () => void
    openHistory: () => void
    duplicate: () => void
    openEdit: () => void
    remove: () => void
    toggleSkipNext: () => void
    updateVersion: () => void
  }
): Action[] {
  const acts: Action[] = [
    { label: busy.runningId === s.id ? '立即运行中…' : '立即运行', onSelect: handlers.runNow },
    { label: '最近运行', onSelect: handlers.openRuns },
    { label: '历史', onSelect: handlers.openHistory },
  ]
  if (s.enabled) acts.push({ label: busy.skipBusyId === s.id ? '处理中…' : s.skip_next_run ? '取消跳过' : '跳过下次', onSelect: handlers.toggleSkipNext })
  if (s.flow_latest_version && versionNum(s.flow_latest_version) > versionNum(s.version))
    acts.push({ label: busy.updatingId === s.id ? '更新中…' : `更新版本 ${s.version} → ${s.flow_latest_version}`, onSelect: handlers.updateVersion })
  acts.push(
    { label: '复制调度', onSelect: handlers.duplicate },
    { label: '编辑', onSelect: handlers.openEdit },
    { label: '删除', danger: true, onSelect: handlers.remove },
  )
  return acts
}

export default function SchedulesPage() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  /* M2：手机形态分叉（渲染层 only，数据/筛选/分页逻辑完全共享） */
  const isMobile = useIsMobile()
  const [sheetFor, setSheetFor] = useState<ScheduleItem | null>(null)
  const [items, setItems] = useState<ScheduleItem[]>([])
  const [flows, setFlows] = useState<any[]>([])
  const [versions, setVersions] = useState<{ version: string }[]>([])
  const versionRequest = useRef(0)
  const [versionLoading, setVersionLoading] = useState(false)
  const [versionError, setVersionError] = useState('')
  const [saving, setSaving] = useState(false)
  /** D2：列表加载态 / 加载失败态 */
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  /* Run23-A：名称/流程名搜索 300ms 防抖 + 启用状态筛选——走服务端 keyword/enabled 参数，
     输入即时回显、过滤用防抖值（与 FlowsPage:107 同款防抖，搜索与筛选叠加生效） */
  const [query, setQuery] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')
  useEffect(() => {
    const t = setTimeout(() => setDebouncedQuery(query), 300)
    return () => clearTimeout(t)
  }, [query])
  type StatusFilter = 'all' | 'enabled' | 'disabled'
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const filtering = debouncedQuery.trim() !== '' || statusFilter !== 'all'
  /** 清除搜索和筛选（空态「清除」按钮用；防抖 300ms 后列表自动复原） */
  const clearFilter = () => {
    setQuery('')
    setStatusFilter('all')
  }

  /* Run43-E：视图切换（列表 / 日历），localStorage datasail:schedules_view 持久化（刷新保持，与 flows_view 同风格） */
  const [view, setView] = useState<'list' | 'calendar'>(getSchedulesView)
  const changeView = (v: 'list' | 'calendar') => {
    setView(v)
    setSchedulesView(v)
  }

  /* Run56-C：列表排序（纯前端内存态，作用于服务端搜索/筛选结果之后；与搜索 AND 叠加）。
     三态循环 升序→降序→取消（null=未排序恢复默认）；localStorage datasail:schedules_sort 持久化（刷新保持）。 */
  const [sort, setSort] = useState<SchedulesSortPref>(getSchedulesSort)
  const onSortToggle = (key: SchedulesSortKey) => {
    setSort((s) => {
      const next: SchedulesSortPref = !s || s.key !== key ? { key, dir: 'asc' } : s.dir === 'asc' ? { key, dir: 'desc' } : null
      setSchedulesSort(next)
      return next
    })
  }
  /** 排序派生行：副本排序不改原始 items（Array.sort 稳定 → 等值保持原顺序）；空值恒排最后 */
  const sortedItems = useMemo(() => {
    if (!sort) return items
    const { key, dir } = sort
    const sign = dir === 'asc' ? 1 : -1
    return [...items].sort((a, b) => {
      const va = scheduleSortValue(a, key)
      const vb = scheduleSortValue(b, key)
      const aEmpty = va === null || va === undefined
      const bEmpty = vb === null || vb === undefined
      if (aEmpty && bEmpty) return 0
      if (aEmpty) return 1
      if (bEmpty) return -1
      const cmp =
        typeof va === 'number' && typeof vb === 'number'
          ? va - vb
          : String(va).localeCompare(String(vb), 'zh-CN')
      return cmp * sign
    })
  }, [items, sort])


  // 表单（新建 / 编辑共用）
  const [editing, setEditing] = useState<ScheduleItem | null>(null)
  const [formOpen, setFormOpen] = useState(false)
  const [form, setForm] = useState({
    name: '',
    flow_id: '',
    version: '',
    cron: '0 9 * * *',
    // Run40-C：时区（IANA 名，默认 Asia/Shanghai；cron 按此时区解释）
    tz: 'Asia/Shanghai',
    params: '{}',
    enabled: true,
    // Run35-F：失败推送开关（默认开 = 沿用全局通道现状，可在创建时预设关闭）
    notify_on_failure: true,
    max_retries: 0,
    retry_delay_minutes: 5,
    // Run41-B：调度链——完成后触发下游流程（'' = 不触发）
    downstream_flow_id: '',
    // Run46-C：调度备注（可选；导出/导入随包往返）
    description: '',
  })

  // 弹窗
  const [deleting, setDeleting] = useState<ScheduleItem | null>(null)
  const [runLog, setRunLog] = useState<ScheduleItem | null>(null)
  const [runs, setRuns] = useState<ScheduleRun[]>([])
  const [runsLoading, setRunsLoading] = useState(false)
  const [runsError, setRunsError] = useState('')
  const [runningId, setRunningId] = useState<number | null>(null)
  // Run44-B：跳过下一次运行（行内按钮处理中状态；维护窗口/节假日单次跳过）
  const [skipBusyId, setSkipBusyId] = useState<number | null>(null)

  // K3：多选批量启停 / 删除
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [batchBusy, setBatchBusy] = useState(false)
  const [batchDeleteOpen, setBatchDeleteOpen] = useState(false)
  // Run22-A：批量「立即执行」进度（执行中 i/N，按钮文案用）
  const [batchRunProgress, setBatchRunProgress] = useState<{ done: number; total: number } | null>(null)

  /* Run46-C：调度配置导出 / 导入（跨实例迁移与备份）。
     导出 = fetch blob 下载（Content-Disposition 文件名 schedules_export.json）；
     导入 = 选 JSON 文件 → POST /api/schedules/import → 报告弹窗（成功/跳过/失败明细）。 */
  const [exporting, setExporting] = useState(false)
  const [importBusy, setImportBusy] = useState(false)
  const [importReport, setImportReport] = useState<ScheduleImportResult | null>(null)
  const importInputRef = useRef<HTMLInputElement>(null)

  const onExport = async () => {
    if (exporting) return
    setExporting(true)
    try {
      const res = await scheduleApi.exportJson()
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      // Content-Disposition 文件名（schedules_export.json）优先，缺失回落默认名
      const cd = res.headers.get('Content-Disposition') ?? ''
      const m = /filename="?([^";]+)"?/.exec(cd)
      a.download = m?.[1] ?? 'schedules_export.json'
      document.body.appendChild(a)
      a.click()
      a.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 2000)
      toast.success('调度配置已导出')
    } catch (err: any) {
      toast.error(`导出失败：${err.message}`)
    } finally {
      setExporting(false)
    }
  }

  const onImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = '' // 允许重复选择同一文件（change 事件靠 value 复位触发）
    if (!file || importBusy) return
    setImportBusy(true)
    try {
      const text = await file.text()
      let payload: any
      try {
        payload = JSON.parse(text)
      } catch (err: any) {
        toast.error(`导入文件不是有效的 JSON：${err.message}`)
        return
      }
      const result = await scheduleApi.importJson(payload)
      setImportReport(result)
      await load()
    } catch (err: any) {
      toast.error(`导入失败：${err.message}`)
    } finally {
      setImportBusy(false)
    }
  }

  // L3：点击「上次运行」徽标 → 运行详情抽屉（先用手头摘要撑头部，再拉完整快照）
  const [runDetail, setRunDetail] = useState<FlowRun | null>(null)
  const [runDetailItem, setRunDetailItem] = useState<ScheduleItem | null>(null)
  const [runDetailLoading, setRunDetailLoading] = useState(false)
  const [runDetailError, setRunDetailError] = useState('')
  // Run44-A：openRunDetail 请求序号防竞态（与上方 listReqRef 同款模式）——
  // 加载中 Esc/遮罩关闭或快速改开另一条运行后，旧响应落地时序号已变，
  // 检查不通过则丢弃，杜绝「关闭后响应落地重开抽屉 / 旧响应覆盖新内容」。
  const runDetailReqRef = useRef(0)

  // Run22-E：行内「历史」按钮 → 运行历史抽屉（全部运行记录下钻）
  const [historyFor, setHistoryFor] = useState<ScheduleItem | null>(null)
  // Run59-D：行内「近 7 天」成功率统计 → 统计抽屉（懒加载 7/30 天窗口聚合）
  const [statsFor, setStatsFor] = useState<ScheduleItem | null>(null)

  const openRunDetail = async (s: ScheduleItem, runId: number) => {
    const reqId = ++runDetailReqRef.current
    setRunDetailItem(s)
    setRunDetailError('')
    setRunDetail({
      id: runId,
      flow_id: s.flow_id,
      flow_name: s.flow_name,
      version: s.version,
      source: 'schedule',
      status: (s.last_status === 'ok' || s.last_status === 'error' || s.last_status === 'rate_limited'
        ? s.last_status
        : 'ok') as FlowRun['status'],
      duration_ms: Math.round((s.last_duration_s ?? 0) * 1000),
      error: '',
      row_count: 0,
      params_keys: [],
      has_snapshot: false,
      created_at: s.last_run_at,
    })
    setRunDetailLoading(true)
    try {
      const full = await runsApi.get(runId)
      if (runDetailReqRef.current !== reqId) return // 已关闭/已被新请求取代：丢弃过期响应
      setRunDetail(full)
    } catch (e: any) {
      if (runDetailReqRef.current !== reqId) return
      setRunDetailError(e.message || '加载失败')
    } finally {
      if (runDetailReqRef.current === reqId) setRunDetailLoading(false)
    }
  }

  const publishedFlows = useMemo(() => flows.filter((f) => f.current_version), [flows])

  /* Run41-B：调度链下游候选——排除自身与环目标（A→B→A）。
     环判定：沿「流程 → 其调度声明的 downstream」边做 DFS，从候选出发能回到
     本调度所在流程即成环；正在编辑的调度自身不参与（其旧下游将被新值替换）。
     仅按当前可见调度列表做最佳努力排除，保存时服务端 DFS 仍是最终裁决。 */
  const downstreamOptions = useMemo(() => {
    const ownFlow = Number(form.flow_id) || 0
    const adj = new Map<number, number[]>()
    for (const s of items) {
      if (editing && s.id === editing.id) continue
      if (!s.downstream_flow_id) continue
      const arr = adj.get(s.flow_id) ?? []
      arr.push(s.downstream_flow_id)
      adj.set(s.flow_id, arr)
    }
    const isCycleTarget = (candidate: number): boolean => {
      if (!ownFlow) return false
      const seen = new Set<number>()
      const stack = [candidate]
      while (stack.length) {
        const f = stack.pop()!
        if (f === ownFlow) return true
        if (seen.has(f)) continue
        seen.add(f)
        stack.push(...(adj.get(f) ?? []))
      }
      return false
    }
    return publishedFlows
      .filter((f) => f.id !== ownFlow && !isCycleTarget(f.id))
      .map((f) => ({ id: f.id, name: f.name }))
  }, [publishedFlows, items, form.flow_id, editing])

  /** Run23-A：请求序号防竞态——搜索/筛选快速连发时只采纳最后一次响应的结果 */
  const listReqRef = useRef(0)
  const load = async () => {
    const reqId = ++listReqRef.current
    setLoading(true)
    setError('')
    try {
      const kw = debouncedQuery.trim()
      const [s, f] = await Promise.all([
        scheduleApi.list({
          keyword: kw || undefined,
          enabled: statusFilter === 'all' ? undefined : statusFilter === 'enabled',
        }),
        flowApi.list(),
      ])
      if (listReqRef.current !== reqId) return
      setItems(s)
      setFlows(f)
      // 刷新后剔除已被删除的选中项（保持勾选状态不漂移）
      setSelected((prev) => {
        const alive = new Set(s.map((i) => i.id))
        const next = new Set([...prev].filter((id) => alive.has(id)))
        return next.size === prev.size ? prev : next
      })
    } catch (e: any) {
      if (listReqRef.current !== reqId) return
      setError(e.message)
    } finally {
      if (listReqRef.current === reqId) setLoading(false)
    }
    // Run43-E：日历视图下，增删改后的刷新同时重拉月度聚合（新运行/next_run 落点同步）
    if (view === 'calendar') void loadCalendar()
  }
  // 挂载 + 搜索/筛选变化（防抖后）重新拉取；增删改后的刷新仍直接调 load()
  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedQuery, statusFilter])

  /* ---------- Run43-E：调度日历（月历视图数据） ---------- */
  const [calMonth, setCalMonth] = useState<string>(() => {
    const n = new Date()
    return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, '0')}`
  })
  const [calData, setCalData] = useState<ScheduleCalendar | null>(null)
  const [calLoading, setCalLoading] = useState(false)
  const [calError, setCalError] = useState('')
  const calReqRef = useRef(0)
  const loadCalendar = async () => {
    const reqId = ++calReqRef.current
    setCalLoading(true)
    setCalError('')
    try {
      const d = await scheduleApi.calendar(calMonth)
      if (calReqRef.current === reqId) setCalData(d)
    } catch (e: any) {
      if (calReqRef.current === reqId) setCalError(e.message || '加载失败')
    } finally {
      if (calReqRef.current === reqId) setCalLoading(false)
    }
  }
  // 切到日历视图 / 跨月切换时重新拉取（请求序号防竞态，与列表 load 同款）
  useEffect(() => {
    if (view === 'calendar') void loadCalendar()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, calMonth])

  /* Run19-E：工作台空态「新建定时任务」→ /schedules?new=1 直达新建弹窗（处理完即清参数，避免刷新重复弹） */
  const handledNewRef = useRef(false)
  useEffect(() => {
    if (searchParams.get('new') === '1' && !handledNewRef.current) {
      handledNewRef.current = true
      openCreate()
      navigate('/schedules', { replace: true })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams, navigate])

  // 只从用户可见的任务中定位，地址中不携带参数、名称或运行数据。
  useEffect(() => {
    const id = searchParams.get('schedule_id')
    if (!id || loading || error) return
    const schedule = items.find(s => String(s.id) === id)
    if (schedule) setHistoryFor(schedule)
    else toast.info('当前列表中没有这项任务')
    const next = new URLSearchParams(searchParams)
    next.delete('schedule_id')
    navigate({ search: next.toString() }, { replace: true })
  }, [items, loading, error, navigate, searchParams])

  const loadVersions = async (flowId: string, original = '') => {
    const request = ++versionRequest.current
    setVersions([])
    setVersionError('')
    setVersionLoading(Boolean(flowId))
    if (!flowId) return
    try {
      const options = await flowApi.versionOptions(Number(flowId))
      if (request !== versionRequest.current) return
      const vs = options.versions
      setVersions(vs)
      // 编辑时始终保留原绑定。已清理的版本须显式重选，绝不静默换版。
      const version = original || options.current_version || vs[0]?.version || ''
      setForm(f => f.flow_id === flowId ? { ...f, version } : f)
      if (!vs.length) setVersionError('没有可用的发布版本')
    } catch (err: any) {
      if (request === versionRequest.current) setVersionError(err.message || '版本加载失败')
    } finally {
      if (request === versionRequest.current) setVersionLoading(false)
    }
  }

  const openCreate = () => {
    setEditing(null)
    setForm({ name: '', flow_id: '', version: '', cron: '0 9 * * *', tz: 'Asia/Shanghai', params: '{}', enabled: true, notify_on_failure: true, max_retries: 0, retry_delay_minutes: 5, downstream_flow_id: '', description: '' })
    void loadVersions('')
    setFormOpen(true)
  }

  const openEdit = (s: ScheduleItem) => {
    setEditing(s)
    setForm({
      name: s.name,
      flow_id: String(s.flow_id),
      version: s.version,
      cron: s.cron,
      tz: s.tz || 'Asia/Shanghai',
      params: JSON.stringify(s.params ?? {}, null, 2),
      enabled: s.enabled,
      notify_on_failure: s.notify_on_failure ?? true,
      max_retries: s.max_retries ?? 0,
      retry_delay_minutes: s.retry_delay_minutes ?? 5,
      downstream_flow_id: s.downstream_flow_id ? String(s.downstream_flow_id) : '',
      description: s.description ?? '',
    })
    void loadVersions(String(s.flow_id), s.version)
    setFormOpen(true)
  }

  const closeForm = () => {
    if (!saving) {
      versionRequest.current += 1
      setFormOpen(false)
    }
  }

  const parseParams = (): Record<string, any> | null => {
    try {
      const v = JSON.parse(form.params || '{}')
      if (typeof v !== 'object' || v === null || Array.isArray(v)) throw new Error('必须是 JSON 对象')
      return v
    } catch (e: any) {
      toast.error(`参数 JSON 无效：${e.message}`)
      return null
    }
  }

  const versionAvailable = versions.some(v => v.version === form.version)
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (saving || versionLoading || versionError) return
    const params = parseParams()
    if (!params) return
    if (!form.flow_id) {
      toast.error('请选择流程')
      return
    }
    if (!versionAvailable) {
      toast.error('请选择版本（流程需先发布）')
      return
    }
    if (cronInvalid) {
      toast.error(cronCheck.msg)
      return
    }
    if (tzInvalid) {
      toast.error(tzCheck!)
      return
    }
    setSaving(true)
    try {
      const body = {
        name: form.name,
        version: form.version,
        cron: form.cron,
        tz: form.tz.trim(),
        params,
        enabled: form.enabled,
        notify_on_failure: form.notify_on_failure,
        max_retries: Number(form.max_retries) || 0,
        retry_delay_minutes: Number(form.retry_delay_minutes) || 5,
        // Run41-B：调度链下游（'' = 不触发；服务端兜底环/自指校验）
        downstream_flow_id: form.downstream_flow_id ? Number(form.downstream_flow_id) : null,
        // Run46-C：调度备注（可选；显式传空串 = 清空）
        description: form.description.trim(),
      }
      if (editing) {
        await scheduleApi.patch(editing.id, body)
        toast.success(`已更新「${form.name}」`)
      } else {
        await scheduleApi.create({ ...body, flow_id: Number(form.flow_id) })
        toast.success(`已创建定时任务「${form.name}」`)
      }
      setFormOpen(false)
      await load()
    } catch (err: any) {
      toast.error(err.message)
    } finally {
      setSaving(false)
    }
  }

  const toggle = async (s: ScheduleItem) => {
    try {
      await scheduleApi.patch(s.id, { enabled: !s.enabled })
      toast.success(!s.enabled ? `已启用「${s.name}」` : `已暂停「${s.name}」`)
      await load()
    } catch (err: any) {
      toast.error(err.message)
    }
  }

  // N5：一键把调度绑定版本升级到流程最新已发布版本
  const [updatingId, setUpdatingId] = useState<number | null>(null)
  const updateVersion = async (s: ScheduleItem) => {
    if (!s.flow_latest_version || s.flow_latest_version === s.version) return
    setUpdatingId(s.id)
    try {
      await scheduleApi.patch(s.id, { version: s.flow_latest_version })
      toast.success(`「${s.name}」已更新到 ${s.flow_latest_version}`)
      await load()
    } catch (err: any) {
      toast.error(err.message)
    } finally {
      setUpdatingId(null)
    }
  }

  const runNow = async (s: ScheduleItem) => {
    setRunningId(s.id)
    try {
      const r = await scheduleApi.runNow(s.id)
      if (r.ok) toast.success(`「${s.name}」运行成功（${r.row_count} 行，${r.duration_ms} ms）`)
      else toast.error(`「${s.name}」运行失败：${r.error}`)
      await load()
    } catch (err: any) {
      toast.error(`运行失败：${err.message}`)
    } finally {
      setRunningId(null)
    }
  }

  // Run44-B：跳过下一次运行（幂等设置/取消；标记由下次 cron 触发消费并自动清除，
  // 手动「立即运行」不消费——语义恒指向下一次 cron 触发）
  const toggleSkipNext = async (s: ScheduleItem) => {
    setSkipBusyId(s.id)
    try {
      const next = !s.skip_next_run
      await scheduleApi.skipNext(s.id, next)
      toast.success(next ? `已设置「${s.name}」跳过下一次运行` : `已取消「${s.name}」跳过`)
      await load()
    } catch (err: any) {
      toast.error(err.message)
    } finally {
      setSkipBusyId(null)
    }
  }

  const remove = async (s: ScheduleItem) => {
    try {
      await scheduleApi.remove(s.id)
      setDeleting(null)
      toast.success(`已删除「${s.name}」`)
      await load()
    } catch (err: any) {
      toast.error(err.message)
    }
  }

  // K3：复制调度（副本默认停用，避免误触发）
  const duplicate = async (s: ScheduleItem) => {
    try {
      const copy = await scheduleApi.duplicate(s.id)
      toast.success(`已复制为「${copy.name}」（默认暂停，编辑调整后可启用）`)
      await load()
    } catch (err: any) {
      toast.error(err.message)
    }
  }

  // K3：多选
  const allSelected = items.length > 0 && selected.size === items.length
  const toggleAll = () => setSelected(allSelected ? new Set() : new Set(items.map((i) => i.id)))
  const toggleOne = (id: number) =>
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })

  // K3：批量启用/暂停（循环 PATCH enabled，与单行切换同一端点）
  const batchToggle = async (enable: boolean) => {
    setBatchBusy(true)
    let ok = 0
    const errors: string[] = []
    for (const id of selected) {
      try {
        await scheduleApi.patch(id, { enabled: enable })
        ok++
      } catch (err: any) {
        errors.push(err.message)
      }
    }
    setBatchBusy(false)
    setSelected(new Set())
    const verb = enable ? '启用' : '暂停'
    if (errors.length === 0) toast.success(`已批量${verb} ${ok} 个定时任务`)
    else toast.error(`批量${verb}完成：成功 ${ok} 个，失败 ${errors.length} 个（${errors[0]}）`)
    await load()
  }

  // K3：批量删除（确认弹窗后循环 DELETE）
  const batchRemove = async () => {
    setBatchBusy(true)
    let ok = 0
    const errors: string[] = []
    for (const id of selected) {
      try {
        await scheduleApi.remove(id)
        ok++
      } catch (err: any) {
        errors.push(err.message)
      }
    }
    setBatchBusy(false)
    setSelected(new Set())
    setBatchDeleteOpen(false)
    if (errors.length === 0) toast.success(`已批量删除 ${ok} 个定时任务`)
    else toast.error(`批量删除完成：成功 ${ok} 个，失败 ${errors.length} 个（${errors[0]}）`)
    await load()
  }

  // Run22-A：批量「立即执行」——对选中调度逐条串行调用 runNow（防并发打爆，与批量启停同款循环模式）；
  // 进度「执行中 i/N」；完成 toast 汇总「成功 N 个 / 失败 M 个」+ 首个失败原因；结束清空选中并刷新列表（last_run 更新）
  const batchRunNow = async () => {
    if (batchBusy) return
    setBatchBusy(true)
    let ok = 0
    const errors: string[] = []
    const ids = [...selected]
    for (let i = 0; i < ids.length; i++) {
      setBatchRunProgress({ done: i + 1, total: ids.length })
      try {
        const r = await scheduleApi.runNow(ids[i])
        if (r.ok) ok++
        else errors.push(`#${ids[i]} ${r.error || '执行失败'}`)
      } catch (err: any) {
        errors.push(`#${ids[i]} ${err.message || '网络错误'}`)
      }
    }
    setBatchBusy(false)
    setBatchRunProgress(null)
    setSelected(new Set())
    if (errors.length === 0) toast.success(`已批量执行 ${ok} 个定时任务`)
    else toast.error(`批量执行完成：成功 ${ok} 个，失败 ${errors.length} 个（${errors[0]}）`)
    await load()
  }

  const openRuns = async (s: ScheduleItem) => {
    setRunLog(s)
    setRuns([])
    setRunsError('')
    setRunsLoading(true)
    try {
      const r = await scheduleApi.runs(s.id)
      setRuns(r)
    } catch (err: any) {
      toast.error(err.message)
      setRunsError(err.message)
    } finally {
      setRunsLoading(false)
    }
  }

  const paramsPreview = useMemo(() => {
    try {
      return renderParamsClient(JSON.parse(form.params || '{}'))
    } catch {
      return null
    }
  }, [form.params])

  const previewText = useMemo(() => {
    if (paramsPreview === null) return ''
    const s = JSON.stringify(paramsPreview, null, 2)
    return s.length > 240 ? s.slice(0, 240) + '…' : s
  }, [paramsPreview])

  // Run20-D：cron 即时校验（非法标红 + 禁用保存；合法显示 ✓ + 下次运行预览）
  const cronCheck = useMemo(() => validateCron(form.cron), [form.cron])
  const cronInvalid = !cronCheck.ok
  // Run40-C：时区即时校验（Intl 可识别即合法；非法标红 + 禁用保存）
  const tzCheck = useMemo(() => validateTzName(form.tz), [form.tz])
  const tzInvalid = tzCheck !== null
  // Run26-C：cron 中文描述（仅合法且可描述时展示；非法/无法描述留空，不重复报错）
  const cronHuman = useMemo(() => (cronInvalid ? '' : (cronHumanOrNull(form.cron) ?? '')), [form.cron, cronInvalid])
  // Run26-E：参数 JSON 即时校验（非法标红 + 禁用保存；合法显示 ✓；编辑预填后随 form.params 自动重算）
  const paramsCheck = useMemo(() => validateParamsJson(form.params), [form.params])
  const paramsInvalid = paramsCheck !== null
  const [nextRuns, setNextRuns] = useState<string[] | null>(null)
  const cronTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const cronReqRef = useRef(0)

  // 防抖 400ms 拉取未来 3 次触发时间（按表单时区）；非法表达式/时区不发请求；弹窗关闭时清空
  useEffect(() => {
    if (cronTimerRef.current) clearTimeout(cronTimerRef.current)
    setNextRuns(null)
    if (!formOpen || cronInvalid || tzInvalid) return
    const reqId = ++cronReqRef.current
    cronTimerRef.current = setTimeout(async () => {
      try {
        const r = await scheduleApi.nextRuns(form.cron.trim(), form.tz.trim())
        if (cronReqRef.current === reqId) setNextRuns(r.next_runs)
      } catch {
        /* 预览失败静默（保存时后端仍会兜底校验） */
      }
    }, 400)
    return () => {
      if (cronTimerRef.current) clearTimeout(cronTimerRef.current)
    }
  }, [form.cron, form.tz, cronInvalid, tzInvalid, formOpen])

  /* ---------- Run43-E：月历网格计算与交互（周一~周日；今日高亮；跨月切换 + 回到本月） ---------- */
  const calCells = useMemo(() => {
    const [y, m] = calMonth.split('-').map(Number)
    const offset = (new Date(y, m - 1, 1).getDay() + 6) % 7 // 周一=0
    const daysInMonth = new Date(y, m, 0).getDate()
    const cells: (string | null)[] = []
    for (let i = 0; i < offset; i++) cells.push(null)
    for (let d = 1; d <= daysInMonth; d++) cells.push(`${calMonth}-${String(d).padStart(2, '0')}`)
    while (cells.length % 7 !== 0) cells.push(null)
    return cells
  }, [calMonth])
  const calToday = useMemo(() => {
    const n = new Date()
    return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, '0')}-${String(n.getDate()).padStart(2, '0')}`
  }, [])
  const calIsCurrentMonth = calMonth === calToday.slice(0, 7)
  const calMonthLabel = (() => {
    const [y, m] = calMonth.split('-').map(Number)
    return `${y}年${m}月`
  })()
  const calDayData = (date: string) => calData?.days.find((d) => d.date === date)
  // 徽标映射回列表行（取名称/颜色点/上次运行）；搜索/状态筛选下被过滤的调度不出现在徽标里
  const calDayBadges = (date: string) =>
    (calDayData(date)?.schedule_ids ?? [])
      .map((id) => items.find((i) => i.id === id))
      .filter((s): s is ScheduleItem => Boolean(s))
  const calDayNextRuns = (date: string) => (calData?.next_runs ?? []).filter((n) => n.date === date)
  // Run57-D：日格运行概览——失败数 = runs - success（success 为后端 status=ok 计数；
  // failed 含 error/rate_limited/cancelled/running 等非成功态，与列表状态筛选口径对齐，卡片展示不细分）
  const calDayRunInfo = (date: string) => {
    const d = calDayData(date)
    if (!d || d.runs <= 0) return null
    const failed = Math.max(0, d.runs - d.success)
    return { runs: d.runs, success: d.success, failed, allFailed: failed === d.runs }
  }
  // Run57-D：日格悬浮 title「N 次运行 · 成功 X · 失败 Y」（无运行日保持无 title）
  const calDayTitle = (date: string) => {
    const r = calDayRunInfo(date)
    return r ? `${r.runs} 次运行 · 成功 ${r.success} · 失败 ${r.failed}` : undefined
  }
  const calShiftMonth = (delta: number) =>
    setCalMonth((prev) => {
      const [y, m] = prev.split('-').map(Number)
      const d = new Date(y, m - 1 + delta, 1)
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
    })
  // Run43-E：点日历调度徽标 → 复用「上次运行」跳转逻辑（L3 last_run_id 打开运行详情抽屉）；
  // 无运行记录（last_run_id 缺失）时回落「最近运行」弹窗
  const openCalendarBadge = (s: ScheduleItem) => {
    if (s.last_run_id) openRunDetail(s, s.last_run_id)
    else openRuns(s)
  }

  const modal = editing === null ? '创建定时任务' : `编辑定时任务「${editing.name}」`

  /* M2：列表视图共享空态——搜索/筛选无结果 vs 全局空（手机卡列与桌面表格渲染同一份，避免双写漂移） */
  const listEmptyState = filtering ? (
    /* Run23-A：搜索/筛选无结果——提示匹配范围 + 一键清除（区别于「还没有定时任务」全局空态） */
    <EmptyState
      bare
      compact
      dataTestId="schedule-empty-filtered"
      title="没有匹配的定时任务"
      description={`${
        debouncedQuery.trim()
          ? `没有名称或关联流程匹配「${debouncedQuery.trim()}」的定时任务`
          : '当前状态下没有定时任务'
      }${
        statusFilter !== 'all'
          ? `（筛选：${statusFilter === 'enabled' ? '启用' : '暂停'}）`
          : ''
      }，换个关键词或筛选条件试试。`}
      action={
        <button onClick={clearFilter} className="btn btn-primary" data-testid="btn-clear-filter">
          清除搜索和筛选
        </button>
      }
    />
  ) : (
    <EmptyState
      bare
      compact
      dataTestId="schedule-empty"
      title="还没有定时任务"
      description="先发布一个流程，再新建定时任务，让它按 cron 周期自动跑起来并记录运行历史。"
      action={
        <button onClick={openCreate} className="btn btn-primary" data-testid="btn-create-schedule">
          新建定时任务
        </button>
      }
      secondaryAction={
        publishedFlows.length === 0 ? (
          <button onClick={() => navigate('/flows')} className="btn" data-testid="btn-go-publish">
            去发布流程
          </button>
        ) : undefined
      }
    />
  )


  /* M2：列表主体条件渲染链（共享空态 → 加载骨架 → 错误 → 手机卡列 / 日历 / 桌面表格）。
     手机与桌面两个页面外壳渲染同一份，数据/筛选/排序逻辑零复制。 */
  const schedulesListBody = (
    <>
        {/* M2：手机列表视图空态（搜索/筛选无结果 vs 全局空）——与桌面表格内空态共用同一份变量 */}
        {isMobile && view === 'list' && !loading && !(error && items.length === 0) && items.length === 0 && (
          <div className="-mt-2">{listEmptyState}</div>
        )}

        {loading && items.length === 0 ? (
          <TableSkeleton rows={7} cols={8} />
        ) : error && items.length === 0 ? (
          <LoadError message={`定时任务列表加载失败：${error}`} onRetry={load} />
        ) : isMobile && view === 'list' ? (
          /* ---------- M2 手机形态：调度卡列表（数据/排序/筛选与桌面完全共享；批量走浮底操作条） ---------- */
          <>
            {sortedItems.length > 0 && (
              <div className="mb-2.5 flex items-center justify-between gap-2" data-testid="mobile-list-meta">
                <span className="text-[11px] text-[var(--text-3)]">
                  共 {sortedItems.length} 个任务{sort?.key ? ' · 已排序' : ''}
                </span>
                <button
                  type="button"
                  data-testid="mobile-batch-toggle"
                  onClick={() => (selected.size > 0 ? setSelected(new Set()) : undefined)}
                  className={`flex h-9 items-center gap-1 rounded-full border px-3 text-[12px] transition-colors ${
                    selected.size > 0
                      ? 'border-[var(--accent)]/50 bg-[color-mix(in_srgb,var(--accent)_10%,transparent)] text-[var(--text-info)]'
                      : 'border-[var(--border)] bg-[var(--bg2)] text-[var(--text-2)]'
                  }`}
                  aria-label={selected.size > 0 ? '取消批量模式' : '进入批量选择'}
                  title={selected.size > 0 ? '取消批量选择' : '批量选择任务'}
                >
                  <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                    {selected.size > 0 ? (
                      <path d="M3 8.5l3.2 3.2L13 4.5" />
                    ) : (
                      <>
                        <rect x="2.5" y="4.5" width="7" height="9" rx="1.5" />
                        <path d="M6 4.5V3.6A1.6 1.6 0 0 1 7.6 2H12.4A1.6 1.6 0 0 1 14 3.6v7.3a1.6 1.6 0 0 1-1.6 1.6H11" />
                      </>
                    )}
                  </svg>
                  {selected.size > 0 ? '退出选择' : '选择'}
                </button>
              </div>
            )}
            <div className="grid grid-cols-1 gap-3 pb-24">
              {sortedItems.map((s) => (
                <ScheduleCard
                  key={s.id}
                  s={s}
                  checked={selected.has(s.id)}
                  selectMode={selected.size > 0}
                  onCheck={() => toggleOne(s.id)}
                  onOpenActions={() => setSheetFor(s)}
                />
              ))}
            </div>
            {/* 批量浮底条：勾选 ≥1 项时出现（动作与桌面批量工具栏一致） */}
            {selected.size > 0 && (
              <BatchActionBar count={selected.size} onClose={() => setSelected(new Set())}>
                <button
                  onClick={batchRunNow}
                  disabled={batchBusy}
                  className="btn btn-primary min-h-9 flex-1 px-2 py-1.5 text-[12px]"
                  data-testid="btn-batch-run-now"
                >
                  {batchBusy && batchRunProgress ? `${batchRunProgress.done}/${batchRunProgress.total}` : `执行 ${selected.size}`}
                </button>
                <button onClick={() => batchToggle(true)} disabled={batchBusy} className="btn btn-ok px-2.5 py-1.5 text-[12px]">
                  启用
                </button>
                <button onClick={() => batchToggle(false)} disabled={batchBusy} className="btn px-2.5 py-1.5 text-[12px]">
                  暂停
                </button>
                <button onClick={() => setBatchDeleteOpen(true)} disabled={batchBusy} className="btn btn-danger px-2.5 py-1.5 text-[12px]">
                  删除
                </button>
              </BatchActionBar>
            )}
            {/* 卡片操作菜单：与桌面操作列一一对应 */}
            <ActionSheet
              open={sheetFor !== null}
              onClose={() => setSheetFor(null)}
              title={sheetFor?.name}
              actions={
                sheetFor
                  ? scheduleCardActions(
                      sheetFor,
                      { runningId, updatingId, skipBusyId },
                      {
                        runNow: () => void runNow(sheetFor),
                        openRuns: () => void openRuns(sheetFor),
                        openHistory: () => setHistoryFor(sheetFor),
                        duplicate: () => void duplicate(sheetFor),
                        openEdit: () => openEdit(sheetFor),
                        remove: () => setDeleting(sheetFor),
                        toggleSkipNext: () => void toggleSkipNext(sheetFor),
                        updateVersion: () => void updateVersion(sheetFor),
                      }
                    )
                  : []
              }
            />
          </>
        ) : view === 'calendar' ? (
          /* ---------- Run43-E：日历视图（月历网格） ---------- */
          <>
            {calError && <LoadError compact message={`日历数据加载失败：${calError}`} onRetry={loadCalendar} />}
            {items.length === 0 ? (
              filtering ? (
                <EmptyState
                  bare
                  compact
                  dataTestId="schedule-empty-filtered"
                  title="没有匹配的定时任务"
                  description={`${
                    debouncedQuery.trim()
                      ? `没有名称或关联流程匹配「${debouncedQuery.trim()}」的定时任务`
                      : '当前状态下没有定时任务'
                  }${
                    statusFilter !== 'all'
                      ? `（筛选：${statusFilter === 'enabled' ? '启用' : '暂停'}）`
                      : ''
                  }，换个关键词或筛选条件试试。`}
                  action={
                    <button onClick={clearFilter} className="btn btn-primary" data-testid="btn-clear-filter">
                      清除搜索和筛选
                    </button>
                  }
                />
              ) : (
                <EmptyState
                  bare
                  compact
                  dataTestId="schedule-empty"
                  title="还没有定时任务"
                  description="先发布一个流程，再新建定时任务，让它按 cron 周期自动跑起来并记录运行历史。"
                  action={
                    <button onClick={openCreate} className="btn btn-primary" data-testid="btn-create-schedule">
                      新建定时任务
                    </button>
                  }
                  secondaryAction={
                    publishedFlows.length === 0 ? (
                      <button onClick={() => navigate('/flows')} className="btn" data-testid="btn-go-publish">
                        去发布流程
                      </button>
                    ) : undefined
                  }
                />
              )
            ) : (
              <div data-testid="schedule-calendar" className="card rounded-[14px] p-4">
                {/* 月历头部：跨月箭头 + 月份 + 回到本月（非本月时出现） */}
                <div className="mb-3 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    data-testid="calendar-prev"
                    onClick={() => calShiftMonth(-1)}
                    title="上一月"
                    aria-label="上一月"
                    className="btn btn-ghost px-2 py-1"
                  >
                    ‹
                  </button>
                  <button
                    type="button"
                    data-testid="calendar-next"
                    onClick={() => calShiftMonth(1)}
                    title="下一月"
                    aria-label="下一月"
                    className="btn btn-ghost px-2 py-1"
                  >
                    ›
                  </button>
                  <span data-testid="calendar-month" className="min-w-[104px] text-center text-[14px] font-semibold text-[var(--text)]">
                    {calMonthLabel}
                    {calIsCurrentMonth && <span className="ml-1 text-[10px] font-normal text-[var(--text-3)]">本月</span>}
                  </span>
                  {!calIsCurrentMonth && (
                    <button
                      type="button"
                      data-testid="calendar-today"
                      onClick={() => setCalMonth(calToday.slice(0, 7))}
                      className="btn px-2 py-1 text-[11px]"
                    >
                      回到本月
                    </button>
                  )}
                  {calLoading && <span className="text-[11px] text-[var(--text-3)]">加载中…</span>}
                </div>
                {/* 周列头（周一~周日，中文星期） */}
                <div className="grid grid-cols-7 gap-1">
                  {WEEKDAY_HEADERS.map((w) => (
                    <div key={w} className="pb-1 text-center text-[11px] font-medium text-[var(--text-3)]">
                      {w}
                    </div>
                  ))}
                </div>
                {/* 月历网格：每格 = 日号(+右上角失败红点) + 当日运行调度徽标 + 运行次数/成功率小字 + 下次运行落点 */}
                <div className="grid grid-cols-7 gap-1">
                  {calCells.map((date, idx) =>
                    date === null ? (
                      <div key={`pad-${idx}`} className="min-h-[92px] rounded-lg border border-transparent p-1.5" />
                    ) : (
                      <div
                        key={date}
                        data-testid={`calendar-day-${date}`}
                        data-allfailed={calDayRunInfo(date)?.allFailed ? 'true' : undefined}
                        title={calDayTitle(date)}
                        className={`relative min-h-[92px] rounded-lg border p-1.5 ${
                          calDayRunInfo(date)?.allFailed
                            ? 'border-[var(--danger)]/40 bg-[var(--danger)]/[0.08]'
                            : date === calToday
                              ? 'border-[var(--accent)] bg-[var(--accent)]/[0.05] ring-1 ring-[var(--accent)]/30'
                              : 'border-[var(--border)]'
                        }`}
                      >
                        <div
                          className={`text-[11px] tnum ${
                            date === calToday ? 'font-semibold text-[var(--accent)]' : 'text-[var(--text-2)]'
                          }`}
                        >
                          {Number(date.slice(8, 10))}
                        </div>
                        {(() => {
                          const day = calDayData(date)
                          const badges = calDayBadges(date)
                          const nexts = calDayNextRuns(date)
                          const failed = day ? Math.max(0, day.runs - day.success) : 0
                          return (
                            <>
                              {/* Run57-D：日格右上角失败红点（failed>0 显示失败数徽标；全失败日格浅红底见外层 cell 类） */}
                              {failed > 0 && (
                                <span
                                  data-testid={`calendar-day-failed-${date}`}
                                  title={`${failed} 次失败运行`}
                                  className="absolute right-1 top-1 z-10 flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-[var(--danger)] px-1 text-[10px] font-semibold leading-none text-white"
                                >
                                  {failed}
                                </span>
                              )}
                              {/* 当日有运行的调度徽标（名称截断 + 颜色点复用 badge 样式；点击打开运行详情） */}
                              {badges.length > 0 && (
                                <div className="mt-1 flex flex-col gap-0.5">
                                  {badges.slice(0, 3).map((s) => (
                                    <button
                                      key={s.id}
                                      type="button"
                                      data-testid={`calendar-badge-${s.id}`}
                                      onClick={() => openCalendarBadge(s)}
                                      title={`${s.name} · ${s.flow_name}（点击查看运行详情）`}
                                      className="badge flex items-center gap-1 overflow-hidden whitespace-nowrap text-[10px] transition-colors hover:brightness-125"
                                    >
                                      <span
                                        className="h-1.5 w-1.5 shrink-0 rounded-full"
                                        style={{ background: calendarDotColor(s.id) }}
                                      />
                                      <span className="truncate">{s.name}</span>
                                    </button>
                                  ))}
                                  {badges.length > 3 && (
                                    <div className="text-[10px] text-[var(--text-3)]">+{badges.length - 3} 个任务</div>
                                  )}
                                </div>
                              )}
                              {/* 当日运行次数 / 成功率小字（聚合数据来自 GET /api/schedules/calendar） */}
                              {day && day.runs > 0 && (
                                <div data-testid="calendar-day-stats" className="mt-1 text-[10px] tnum text-[var(--text-3)]">
                                  {day.runs} 次 · 成功率 {Math.round((day.success / day.runs) * 100)}%
                                </div>
                              )}
                              {/* 该月 next_run 落点（下次运行徽标） */}
                              {nexts.map((n) => (
                                <div
                                  key={n.schedule_id}
                                  data-testid={`calendar-next-${n.schedule_id}`}
                                  title={`下次运行：${n.name}（${n.flow_name || `#${n.schedule_id}`}）`}
                                  className="mt-0.5 flex items-center gap-1 overflow-hidden whitespace-nowrap text-[10px] text-[var(--text-info)]"
                                >
                                  <svg
                                    width="8"
                                    height="8"
                                    viewBox="0 0 16 16"
                                    fill="none"
                                    stroke="currentColor"
                                    strokeWidth="1.6"
                                    strokeLinecap="round"
                                    className="shrink-0"
                                  >
                                    <circle cx="8" cy="8" r="6.2" />
                                    <path d="M8 4.6V8l2.4 1.6" />
                                  </svg>
                                  <span className="truncate">{n.name}</span>
                                </div>
                              ))}
                            </>
                          )
                        })()}
                      </div>
                    ),
                  )}
                </div>
                {/* 空月提示：该月既无运行也无 next_run 落点 */}
                {!calLoading && calData && calData.days.length === 0 && calData.next_runs.length === 0 && (
                  <div data-testid="calendar-empty" className="mt-4 rounded-lg border border-dashed border-[var(--border)] py-8 text-center">
                    <div className="text-[13px] text-[var(--text-2)]">{calMonth} 没有运行记录，也没有调度计划落在本月</div>
                    <div className="mt-1 text-[11px] text-[var(--text-3)]">切换其他月份可查看历史运行分布</div>
                    {!calIsCurrentMonth && (
                      <button
                        type="button"
                        onClick={() => setCalMonth(calToday.slice(0, 7))}
                        className="btn btn-primary mt-3 px-3 py-1.5 text-[12px]"
                      >
                        回到本月
                      </button>
                    )}
                  </div>
                )}
              </div>
            )}
          </>
        ) : (
          <div className="card overflow-x-auto rounded-[14px]">
            {/* K3 批量工具栏：选中后出现（Run22-A 新增「立即执行」，空选择时不渲染即天然禁用）；M2 手机形态不渲染（走浮底操作条） */}
            {selected.size > 0 && !isMobile && (
              <div
                data-testid="batch-toolbar"
                className="flex flex-wrap items-center gap-2 border-b border-[var(--border)] px-4 py-2.5"
              >
                <span className="text-[12px] text-[var(--text-2)]">
                  已选 <span className="tnum font-medium text-[var(--text)]">{selected.size}</span> 项
                </span>
                <button
                  onClick={batchRunNow}
                  disabled={batchBusy}
                  className="btn btn-primary px-2 py-1 text-[11px]"
                  title="对选中的定时任务逐条串行立即执行一次（结果写入各自运行历史）"
                  data-testid="btn-batch-run-now"
                >
                  {batchBusy && batchRunProgress
                    ? `执行中 ${batchRunProgress.done}/${batchRunProgress.total}`
                    : `立即执行 ${selected.size} 个`}
                </button>
                <button onClick={() => batchToggle(true)} disabled={batchBusy} className="btn btn-ok px-2 py-1 text-[11px]">
                  批量启用
                </button>
                <button onClick={() => batchToggle(false)} disabled={batchBusy} className="btn px-2 py-1 text-[11px]">
                  批量暂停
                </button>
                <button onClick={() => setBatchDeleteOpen(true)} disabled={batchBusy} className="btn btn-danger px-2 py-1 text-[11px]">
                  批量删除
                </button>
                <button onClick={() => setSelected(new Set())} disabled={batchBusy} className="btn btn-ghost ml-auto px-2 py-1 text-[11px]">
                  取消选择
                </button>
              </div>
            )}
            <table className="tbl">
              <thead>
                <tr>
                  <th className="w-10">
                    <RowCheck checked={allSelected} onChange={toggleAll} title={allSelected ? '取消全选' : '全选'} testId="schedule-check-all" />
                  </th>
                  {/* Run56-C：名称/下次运行/上次运行 三列可排序（点击 升序→降序→取消 循环；localStorage 持久化） */}
                  <SortHeader col="name" label="名称" sort={sort} onToggle={onSortToggle} testId="schedule-sort-name" />
                  <th>流程 / 版本</th>
                  <th>cron</th>
                  <th>失败重试</th>
                  <SortHeader col="next_run_at" label="下次运行" sort={sort} onToggle={onSortToggle} testId="schedule-sort-next-run" />
                  <SortHeader col="last_run_at" label="上次运行" sort={sort} onToggle={onSortToggle} testId="schedule-sort-last-run" />
                  {/* Run59-D：近 7 天成功率统计（懒加载迷你徽标，悬浮明细 + 点击抽屉） */}
                  <th data-testid="schedule-stats-header">近 7 天</th>
                  <th>状态</th>
                  {/* Run35-F：失败推送开关状态展示（编辑弹窗可切换；默认推送） */}
                  <th>失败推送</th>
                  <th className="text-right">操作</th>
                </tr>
              </thead>
              <tbody key={sortedItems.map((s) => s.id).join(',')}>
                {/* Run33-F T3 行级联入场：key 随 id 集合变化，搜索/筛选后整组行重挂载重播 */}
                <StaggerRows base={40}>
                  {sortedItems.map((s) => (
                  <tr key={s.id} className="odd:bg-white/[0.02]">
                    <td>
                      <RowCheck
                        checked={selected.has(s.id)}
                        onChange={() => toggleOne(s.id)}
                        title={selected.has(s.id) ? `取消选择「${s.name}」` : `选择「${s.name}」`}
                        testId={`schedule-check-${s.id}`}
                      />
                    </td>
                    <td className="font-medium text-[var(--text)]">{s.name}</td>
                    <td>
                      <div className="flex items-center gap-1.5">
                        <span className="font-medium text-[var(--text)]">{s.flow_name}</span>
                        <span className="font-mono text-[11px] text-[var(--text-3)]">#{s.flow_id} · {s.version}</span>
                      </div>
                      {/* Run41-B：调度链下游箭头徽标（完成成功后自动触发该流程） */}
                      {s.downstream_flow_id && (
                        <div className="mt-1 flex items-center gap-1 text-[11px] text-[var(--text-2)]">
                          <span className="text-[var(--text-3)]">完成后触发</span>
                          <span
                            data-testid={`schedule-downstream-${s.id}`}
                            title={`运行成功后自动触发 #${s.downstream_flow_id} ${s.downstream_flow_name || ''}`}
                            className="badge whitespace-nowrap text-[10px]"
                          >
                            → {s.downstream_flow_name || `#${s.downstream_flow_id}`}
                          </span>
                        </div>
                      )}
                      {/* N5：流程已有更新的已发布版本 → 提示一键更新 */}
                      {s.flow_latest_version && versionNum(s.flow_latest_version) > versionNum(s.version) && (
                        <div className="mt-1 flex items-center gap-1.5">
                          <span className="badge badge-amber whitespace-nowrap">可更新 {s.version} → {s.flow_latest_version}</span>
                          <button
                            onClick={() => updateVersion(s)}
                            disabled={updatingId === s.id}
                            className="btn btn-primary px-2 py-0.5 text-[11px]"
                          >
                            {updatingId === s.id ? '更新中…' : '更新'}
                          </button>
                        </div>
                      )}
                    </td>
                    <td>
                      <CronCell cron={s.cron} tz={s.tz} />
                    </td>
                    <td>
                      {s.max_retries > 0 ? (
                        <span className="badge badge-amber">
                          最多 {s.max_retries} 次 · 间隔 {s.retry_delay_minutes} 分钟
                          {s.retries_used > 0 && <span className="text-[var(--text-danger)]">（已用 {s.retries_used}）</span>}
                        </span>
                      ) : (
                        <span className="text-[12px] text-[var(--text-3)]">不重试</span>
                      )}
                    </td>
                    <td>
                      {/* Run44-B：下次运行列——已设置跳过时 next_run 后跟 ⏭ 已跳过徽标
                          （触发消费后自动消失）；行内「跳过下次/取消跳过」按钮（仅启用时
                          有意义——停用任务不会触发，按钮隐藏） */}
                      <div className="flex flex-col items-start gap-1">
                        {s.next_run_at ? (
                          <span className="badge badge-blue flex items-center gap-1.5 whitespace-nowrap">
                            <svg width="10" height="10" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
                              <circle cx="8" cy="8" r="6.2" />
                              <path d="M8 4.6V8l2.4 1.6" />
                            </svg>
                            {fmtTime(s.next_run_at)}
                            {s.skip_next_run && (
                              <span
                                data-testid={`schedule-skipped-${s.id}`}
                                className="flex items-center gap-0.5 text-[var(--text-warn)]"
                                title="已设置跳过下一次运行：本次 cron 触发将被跳过（触发后自动恢复）"
                              >
                                <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                                  <path d="m4 5 8 7-8 7V5Z" />
                                  <path d="m13 5 8 7-8 7V5Z" />
                                </svg>
                                已跳过
                              </span>
                            )}
                          </span>
                        ) : (
                          <span className="text-[12px] text-[var(--text-3)]">—</span>
                        )}
                        {s.enabled && (
                          <button
                            type="button"
                            data-testid={`btn-skip-next-${s.id}`}
                            onClick={() => toggleSkipNext(s)}
                            disabled={skipBusyId === s.id}
                            title={s.skip_next_run ? '取消跳过下一次运行' : '跳过下一次 cron 触发（维护窗口/节假日用，触发后自动恢复）'}
                            className="btn btn-ghost px-1.5 py-0.5 text-[10px]"
                          >
                            {skipBusyId === s.id ? '处理中…' : s.skip_next_run ? '取消跳过' : '跳过下次'}
                          </button>
                        )}
                      </div>
                    </td>
                    <td>
                      <LastRunCell s={s} onOpen={(runId) => openRunDetail(s, runId)} />
                    </td>
                    <td>
                      {/* Run59-D：近 7 天成功率迷你统计（懒加载；悬浮/点击加载，点击展开抽屉） */}
                      <ScheduleStatsMini s={s} onOpen={(sid) => setStatsFor(items.find((i) => i.id === sid) ?? s)} />
                    </td>
                    <td>
                      {/* Run30-F：连续失败达阈值自动暂停 → 「自动暂停」徽标（tooltip 显示
                          失败次数与阈值）；Toggle 与徽标按钮仍照旧可手动恢复启用。
                          Run32-F：下方并排成功率徽标（累计运行/成功），与熔断徽标并存不冲突 */}
                      {(() => {
                        const autoPaused = !s.enabled && (s.consecutive_failures ?? 0) > 0
                        return (
                          <div className="flex flex-col items-start gap-1.5">
                            <div className="flex items-center gap-2">
                              <Toggle checked={s.enabled} onChange={() => toggle(s)} title={s.enabled ? '暂停任务' : '启用任务'} />
                              <button
                                onClick={() => toggle(s)}
                                data-testid={autoPaused ? 'schedule-auto-paused' : undefined}
                                title={
                                  autoPaused
                                    ? `连续失败 ${s.consecutive_failures} 次（阈值 ${s.auto_pause_threshold ?? 5}）已自动暂停，请修复数据源/流程后手动启用`
                                    : undefined
                                }
                                className={`badge cursor-pointer transition-colors ${s.enabled ? 'badge-green' : autoPaused ? 'badge-red' : ''}`}
                              >
                                {s.enabled ? '启用' : autoPaused ? '自动暂停' : '暂停'}
                              </button>
                            </div>
                            <SuccessRateBadge s={s} />
                          </div>
                        )
                      })()}
                    </td>
                    <td>
                      {/* Run35-F：失败外部推送状态徽标（false = 仅站内通知；tooltip 说明） */}
                      <span
                        data-testid={`schedule-notify-${s.id}`}
                        title={
                          s.notify_on_failure
                            ? '失败时推送到外部告警渠道（企业微信/钉钉/通用 Webhook），遵循全局配置'
                            : '失败时仅站内通知，不推外部告警渠道（编辑弹窗可重新开启）'
                        }
                        className={`badge whitespace-nowrap ${s.notify_on_failure ? 'badge-green' : ''}`}
                      >
                        {s.notify_on_failure ? '推送' : '不推送'}
                      </span>
                    </td>
                    <td className="text-right">
                      <div className="flex items-center justify-end gap-1.5">
                        <button
                          onClick={() => runNow(s)}
                          disabled={runningId === s.id}
                          className="btn btn-ok px-2 py-1 text-[11px]"
                          data-testid={`btn-run-now-${s.id}`}
                        >
                          {runningId === s.id ? '运行中…' : '立即运行'}
                        </button>
                        <button onClick={() => openRuns(s)} className="btn btn-ghost px-2 py-1 text-[11px]">
                          最近运行
                        </button>
                        {/* Run22-E：运行历史下钻（全部记录 + 分页 + 详情） */}
                        <button
                          onClick={() => setHistoryFor(s)}
                          className="btn btn-ghost px-2 py-1 text-[11px]"
                          title="查看该任务全部运行记录（分页加载，可点开单次详情）"
                        >
                          历史
                        </button>
                        <button onClick={() => duplicate(s)} className="btn btn-ghost px-2 py-1 text-[11px]" title="复制调度（副本默认停用）">
                          复制
                        </button>
                        <button onClick={() => openEdit(s)} className="btn btn-ghost px-2 py-1 text-[11px]">
                          编辑
                        </button>
                        <button onClick={() => setDeleting(s)} className="btn btn-danger px-2 py-1 text-[11px]">
                          删除
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
                </StaggerRows>
                {/* M2：空态上移共享（手机卡列/桌面表格共用一份），表格内不再重复渲染 */}
                {items.length === 0 && !isMobile && (
                  <tr>
                    <td colSpan={9}>{listEmptyState}</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
    </>
  )

  /* M2 手机形态：MobilePageHeader + 紧凑工具栏（新建主钮 / 视图与状态筛选沿用 Segmented、搜索全宽）。
     导入 input 必须常驻 DOM（桌面/手机共用 ref），手机上由 ActionSheet 触发 click。 */
  if (isMobile)
    return (
      <div className="pb-10" data-testid="schedules-page">
        <input
          ref={importInputRef}
          type="file"
          accept=".json,application/json"
          className="hidden"
          data-testid="schedules-import-input"
          onChange={onImportFile}
        />
        <MobilePageHeader
          title="定时任务"
          actions={
            <>
              <button
                type="button"
                onClick={onExport}
                disabled={exporting}
                className="flex h-9 items-center rounded-full px-3 text-[13px] text-[var(--text-2)] transition-colors active:bg-[var(--bg-hover)]"
              >
                {exporting ? '导出中…' : '导出'}
              </button>
              <button
                type="button"
                onClick={() => importInputRef.current?.click()}
                disabled={importBusy}
                className="flex h-9 items-center rounded-full px-2.5 text-[15px] text-[var(--text-2)] transition-colors active:bg-[var(--bg-hover)]"
                aria-label="导入定时任务 JSON"
                title="导入"
              >
                ↑
              </button>
              <button
                onClick={openCreate}
                className="btn btn-primary ml-1 flex h-9 min-h-9 items-center gap-1 rounded-full px-3.5 text-[13px]"
                aria-label="新建定时任务"
                data-testid="btn-create-schedule"
              >
                <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden>
                  <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                </svg>
                新建
              </button>
            </>
          }
        />
        <div className="mx-auto max-w-3xl px-3 pt-3">
          {/* Run43-E：视图切换 + Run23-A：状态筛选（与桌面同款 Segmented，逻辑共享） */}
          <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
            <Segmented<'list' | 'calendar'>
              value={view}
              onChange={changeView}
              testIdPrefix="schedule-view"
              options={[
                { value: 'list', label: '列表' },
                { value: 'calendar', label: '日历' },
              ]}
            />
            <Segmented<StatusFilter>
              value={statusFilter}
              onChange={setStatusFilter}
              testIdPrefix="schedule-status"
              options={[
                { value: 'all', label: '全部' },
                { value: 'enabled', label: '启用' },
                { value: 'disabled', label: '暂停' },
              ]}
            />
          </div>
          {/* Run23-A：名称/流程名搜索（300ms 防抖服务端过滤；输入 ≥16px 防 iOS 缩放） */}
          <div className="relative mb-3">
            <svg
              aria-hidden="true"
              className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
              width="13"
              height="13"
              viewBox="0 0 16 16"
              fill="none"
            >
              <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
              <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
            <input
              data-testid="schedule-search"
              className="input h-11 w-full pl-8 text-[16px]"
              placeholder="搜索任务名或流程名…"
              aria-label="搜索任务名或流程名"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') setQuery('')
              }}
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                title="清空搜索"
                aria-label="清空搜索"
                className="absolute right-1.5 top-1/2 flex h-9 w-9 -translate-y-1/2 items-center justify-center text-[var(--text-3)]"
              >
                <svg width="10" height="10" viewBox="0 0 9 9" fill="none">
                  <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </button>
            )}
          </div>

          {error && (
            <div className="card mb-3 border-[var(--danger)]/40 p-3 text-[13px] text-[var(--text-danger)]">
              {error}
              <button className="float-right text-[11px] text-[var(--text-danger)]/60 hover:text-[var(--text-danger)]" onClick={() => setError('')}>
                关闭
              </button>
            </div>
          )}

          {/* 列表主体：与桌面外壳共用同一份条件渲染 */}
          {schedulesListBody}
        </div>
      </div>
    )

  return (
    <div className="mx-auto max-w-6xl p-6">
      <div className="page-head">
        <div>
          <h1 className="text-lg font-bold text-[var(--text)]">定时任务</h1>
          <p className="mb-0 mt-0.5 text-xs text-[var(--text-3)]">
            按 cron 周期自动执行已发布的流程（cron 按各任务时区解释，默认 Asia/Shanghai），结果写入运行历史。
            Docker 部署下由 Celery beat 每 30 秒扫描触发；参数支持
            <code className="mx-1 rounded bg-[var(--bg2)] px-1 font-mono text-[var(--text-2)]">{'{{today}}'}</code>
            <code className="mx-1 rounded bg-[var(--bg2)] px-1 font-mono text-[var(--text-2)]">{'{{yesterday}}'}</code>
            <code className="mx-1 rounded bg-[var(--bg2)] px-1 font-mono text-[var(--text-2)]">{'{{now}}'}</code>
            占位符（每次运行前替换为当天日期等）。
          </p>
        </div>
        {/* Run46-C：工具栏「导出 / 导入」——导出直接下载 schedules_export.json；
            导入选 .json 文件，完成后弹窗展示导入报告（成功/跳过/失败明细） */}
        <div className="flex items-center gap-2">
          <input
            ref={importInputRef}
            type="file"
            accept=".json,application/json"
            className="hidden"
            data-testid="schedules-import-input"
            onChange={onImportFile}
          />
          <button onClick={onExport} disabled={exporting} className="btn" data-testid="btn-schedules-export">
            {exporting ? '导出中…' : '导出'}
          </button>
          <button
            onClick={() => importInputRef.current?.click()}
            disabled={importBusy}
            className="btn"
            data-testid="btn-schedules-import"
          >
            {importBusy ? '导入中…' : '导入'}
          </button>
          <button onClick={openCreate} className="btn btn-primary">
            + 新建定时任务
          </button>
        </div>
      </div>

      {/* Run43-E：视图切换（列表 / 日历，localStorage 持久化）；Run23-A：状态筛选（Segmented）+ 名称/流程名搜索
          （300ms 防抖，服务端过滤）——搜索与筛选叠加生效，列表与日历共用，与批量工具条共存 */}
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Segmented<'list' | 'calendar'>
          value={view}
          onChange={changeView}
          testIdPrefix="schedule-view"
          options={[
            { value: 'list', label: '列表' },
            { value: 'calendar', label: '日历' },
          ]}
        />
        <Segmented<StatusFilter>
          value={statusFilter}
          onChange={setStatusFilter}
          testIdPrefix="schedule-status"
          options={[
            { value: 'all', label: '全部' },
            { value: 'enabled', label: '启用' },
            { value: 'disabled', label: '暂停' },
          ]}
        />
        <div className="relative ml-auto">
          <svg
            aria-hidden="true"
            className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
            width="12"
            height="12"
            viewBox="0 0 16 16"
            fill="none"
          >
            <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
            <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
          <input
            data-testid="schedule-search"
            className={`input w-56 pl-7 ${query ? 'pr-7' : ''}`}
            placeholder="搜索任务名或流程名…"
            aria-label="搜索任务名或流程名"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') setQuery('')
            }}
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              title="清空搜索"
              aria-label="清空搜索"
              className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
            >
              <svg width="9" height="9" viewBox="0 0 9 9" fill="none">
                <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="card mb-4 border-[var(--danger)]/40 p-3 text-[13px] text-[var(--text-danger)]">
          {error}
          <button className="float-right text-[11px] text-[var(--text-danger)]/60 hover:text-[var(--text-danger)]" onClick={() => setError('')}>
            关闭
          </button>
        </div>
      )}

      {schedulesListBody}

      {/* 新建 / 编辑弹窗 */}
      {formOpen && (
        <Modal
          title={modal}
          width={560}
          onClose={closeForm}
          footer={
            <>
              <button onClick={closeForm} className="btn-dialog">
                取消
              </button>
              <button onClick={submit} disabled={saving || versionLoading || !versionAvailable || cronInvalid || paramsInvalid || tzInvalid} className="btn-dialog btn-dialog-primary">
                {saving ? '保存中…' : editing ? '保存修改' : '创建'}
              </button>
            </>
          }
        >
          <div className="grid gap-3.5">
            <div>
              <label className="label">任务名称</label>
              <input
                className="input"
                placeholder="如：每日订单汇总同步"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                autoFocus
                onKeyDown={(e) => {
                  // A4：弹窗内 Enter = 提交（与审计批次行为一致）
                  if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
                    e.preventDefault()
                    void submit(e)
                  }
                }}
                required
              />
            </div>
            {/* Run46-C：调度备注（可选；导出/导入随包往返，跨实例迁移保留说明文字） */}
            <div>
              <label className="label">备注（可选）</label>
              <input
                data-testid="schedule-description-input"
                className="input"
                placeholder="如：每日 9 点同步订单汇总（上游依赖 X）"
                maxLength={512}
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="label">关联流程</label>
                {editing ? (
                  <div className="input truncate" title={editing.flow_name}>{editing.flow_name || `流程 #${editing.flow_id}`}</div>
                ) : <Select
                  value={form.flow_id}
                  disabled={saving}
                  options={publishedFlows.map((f) => String(f.id))}
                  optionLabels={Object.fromEntries(publishedFlows.map((f) => [String(f.id), `#${f.id} ${f.name}`]))}
                  placeholder={publishedFlows.length === 0 ? '（没有已发布流程）' : '选择流程…'}
                  onChange={(v) => {
                    // Run41-B：换流程时清空下游选择（下游语义相对当前流程，防旧选择不再合法）
                    setForm({ ...form, flow_id: v, version: '', downstream_flow_id: '' })
                    void loadVersions(v)
                  }}
                />}
              </div>
              <div>
                <label className="label">版本</label>
                <Select
                  value={form.version}
                  options={versions.map((v) => v.version)}
                  placeholder={versionLoading ? '读取版本中…' : form.flow_id ? '选择版本…' : '先选流程'}
                  disabled={versionLoading || !versions.length || saving}
                  onChange={(v) => setForm({ ...form, version: v })}
                  mono
                />
                {versionError ? (
                  <div role="alert" className="mt-1 flex flex-wrap items-center gap-2 text-sm text-(--text-danger)">
                    {versionError}
                    <button className="btn" onClick={() => void loadVersions(form.flow_id, form.version)}>重试</button>
                  </div>
                ) : form.version && !versionLoading && !versionAvailable && (
                  <div role="alert" className="mt-1 text-sm text-(--text-warn)">{form.version} 已不可用，请重新选择版本</div>
                )}
              </div>
            </div>
            {/* Run41-B：调度链——完成后触发下游流程（数据链 A 产出 → B 消费）。
                排除自身与环目标（环判定按可见调度列表 DFS 最佳努力，服务端兜底）；
                选择流程变化时若旧下游不再合法则自动清空（防提交被服务端 400 拒绝） */}
            <div data-testid="form-downstream">
              <label className="label">完成后触发流程（调度链，可选）</label>
              <Select
                value={form.downstream_flow_id}
                options={downstreamOptions.map((f) => String(f.id))}
                optionLabels={Object.fromEntries(downstreamOptions.map((f) => [String(f.id), `#${f.id} ${f.name}`]))}
                placeholder="不触发下游"
                onChange={(v) => setForm({ ...form, downstream_flow_id: v })}
              />
              <div className="mt-1 text-[11px] text-[var(--text-3)]">
                本调度运行<strong className="text-[var(--text-2)]">成功</strong>后自动触发该流程一次（失败不触发），
                参数按同名透传、缺省用默认值；链深度上限 5，指向自身或成环会被拒绝
              </div>
            </div>
            <div>
              <label className="label">cron 表达式（5 段：分 时 日 月 周）</label>
              <div className="flex items-center gap-2">
                <input
                  data-testid="schedule-cron-input"
                  className={`input font-mono ${cronInvalid ? 'input-danger' : ''}`}
                  placeholder="0 9 * * *"
                  value={form.cron}
                  onChange={(e) => setForm({ ...form, cron: e.target.value })}
                  required
                />
              </div>
              {/* Run20-D：即时校验反馈 —— 非法标红 + 指出第几段；合法显示 ✓ + 下次运行预览 */}
              {cronInvalid ? (
                <div className="mt-1 text-[11px] text-[var(--text-danger)]">✕ {cronCheck.msg}</div>
              ) : (
                <div className="mt-1 flex flex-wrap items-center gap-x-1.5 text-[11px]">
                  <span className="text-[var(--text-ok)]">✓ 表达式有效</span>
                  {/* Run26-C：合法时紧随展示中文描述（非法/无法描述不渲染，不重复报错） */}
                  {cronHuman && (
                    <span data-testid="schedule-cron-desc" className="text-[var(--text-info)]">
                      · {cronHuman}
                    </span>
                  )}
                </div>
              )}
              {nextRuns && (
                <div className="mt-0.5 text-[11px] text-[var(--text-2)]">
                  下次运行：{nextRuns.map((iso) => fmtTz(iso, form.tz.trim() || 'Asia/Shanghai')).join(' / ')}
                  <span className="text-[var(--text-3)]">（{form.tz.trim() || 'Asia/Shanghai'}）</span>
                </div>
              )}
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {CRON_PRESETS.map((p) => (
                  <button
                    key={p.expr}
                    type="button"
                    onClick={() => setForm({ ...form, cron: p.expr })}
                    className={`rounded-md border px-2 py-0.5 text-[11px] transition-colors ${
                      form.cron === p.expr
                        ? 'border-[var(--accent)]/60 bg-[var(--accent)]/15 text-[var(--text-info)]'
                        : 'border-[var(--border)] text-[var(--text-3)] hover:border-[var(--border-strong)] hover:text-[var(--text-2)]'
                    }`}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
            </div>
            {/* Run40-C：时区选择——常用时区下拉建议（datalist）+ 允许手动输入任意 IANA 名；
                非法时区即时标红（Intl 校验），保存时服务端 zoneinfo 兜底 422 */}
            <div>
              <label className="label" htmlFor="schedule-tz-input">
                时区（cron 按此时区解释）
              </label>
              <input
                id="schedule-tz-input"
                data-testid="schedule-tz-input"
                className={`input font-mono ${tzInvalid ? 'input-danger' : ''}`}
                list="schedule-tz-options"
                placeholder="Asia/Shanghai"
                value={form.tz}
                onChange={(e) => setForm({ ...form, tz: e.target.value })}
                spellCheck={false}
              />
              <datalist id="schedule-tz-options">
                {TZ_PRESETS.map((t) => (
                  <option key={t} value={t} />
                ))}
              </datalist>
              {tzInvalid ? (
                <div data-testid="tz-error" className="mt-1 text-[11px] text-[var(--text-danger)]">
                  ✕ {tzCheck}
                </div>
              ) : (
                <div className="mt-1 text-[11px] text-[var(--text-2)]">
                  <span className="text-[var(--text-ok)]">✓ 时区有效</span>
                  <span className="ml-1.5">下次触发按此区墙钟计算，next_run 仍以 UTC 落库、前端本地化显示</span>
                </div>
              )}
            </div>
            <div>
              <label className="label">
                参数（JSON，支持占位符）
              </label>
              <textarea
                data-testid="params-input"
                className={`input h-24 w-full resize-y font-mono text-[12px] ${paramsInvalid ? 'input-danger' : ''}`}
                value={form.params}
                onChange={(e) => setForm({ ...form, params: e.target.value })}
                spellCheck={false}
              />
              {/* Run26-E：参数 JSON 即时校验 —— 非法红字报具体错误 / 合法绿 ✓（空串合法但不显示 ✓，同 FlowEditor B2） */}
              {paramsInvalid ? (
                <div data-testid="params-error" className="mt-1 text-[11px] text-[var(--text-danger)]">
                  ✕ 参数 JSON：{paramsCheck}
                </div>
              ) : form.params.trim() ? (
                <div data-testid="params-ok" className="mt-1 text-[11px] text-[var(--text-ok)]">
                  ✓ 参数合法
                </div>
              ) : null}
              {paramsPreview !== null && (
                <div className="mt-1 rounded-md border border-[var(--border)] bg-[var(--bg0)] p-2">
                  <div className="mb-0.5 text-[10px] text-[var(--text-3)]">渲染预览（实际以服务端任务时区时间为准）</div>
                  <pre className="whitespace-pre-wrap font-mono text-[11px] leading-relaxed text-[var(--text-ok)]">{previewText}</pre>
                </div>
              )}
            </div>
            <div className="flex items-center justify-between rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2.5">
              <span className="text-[13px] text-[var(--text)]">启用（保存后立即生效）</span>
              <Toggle checked={form.enabled} onChange={(v) => setForm({ ...form, enabled: v })} />
            </div>
            {/* Run35-F：失败推送开关 —— 关闭后该任务失败只写站内通知，不推企微/钉钉/通用 Webhook
                （应对每小时轮询等低价值任务失败刷群场景；默认开 = 沿用全局通道现状） */}
            <div
              data-testid="form-notify-on-failure"
              className="flex items-center justify-between rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2.5"
            >
              <div>
                <div className="text-[13px] text-[var(--text)]">失败推送</div>
                <div className="mt-0.5 text-[11px] text-[var(--text-3)]">
                  失败时推送到外部告警渠道（企业微信 / 钉钉 / 通用 Webhook）；关闭后仅站内通知
                </div>
              </div>
              <Toggle
                checked={form.notify_on_failure}
                onChange={(v) => setForm({ ...form, notify_on_failure: v })}
                title={form.notify_on_failure ? '关闭：失败不推外部渠道' : '开启：失败推送外部告警渠道'}
              />
            </div>
            {/* Run 13：失败重试 */}
            <div className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-3">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-[13px] text-[var(--text)]">失败重试</span>
                <span className="text-[11px] text-[var(--text-3)]">执行失败后延迟重试，避免偶发失败漏跑</span>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="label">最大重试次数（0 = 不重试）</label>
                  <input
                    className="input"
                    type="number"
                    min={0}
                    max={10}
                    value={form.max_retries}
                    onChange={(e) => setForm({ ...form, max_retries: Number(e.target.value) || 0 })}
                  />
                </div>
                <div>
                  <label className="label">重试间隔（分钟）</label>
                  <input
                    className="input"
                    type="number"
                    min={1}
                    max={1440}
                    value={form.retry_delay_minutes}
                    onChange={(e) => setForm({ ...form, retry_delay_minutes: Number(e.target.value) || 5 })}
                  />
                </div>
              </div>
            </div>
          </div>
        </Modal>
      )}

      {/* Run46-C：导入报告弹窗（成功/跳过/失败三档计数 + 逐条明细） */}
      {importReport && (
        <Modal
          title="调度导入报告"
          width={620}
          onClose={() => setImportReport(null)}
          footer={
            <button onClick={() => setImportReport(null)} className="btn-dialog btn-dialog-primary" data-testid="import-report-close">
              关闭
            </button>
          }
        >
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-[13px]">
              <span data-testid="import-report-imported" className="badge badge-green">
                成功 {importReport.imported}
              </span>
              <span data-testid="import-report-skipped" className="badge badge-amber">
                跳过 {importReport.skipped}
              </span>
              <span data-testid="import-report-failed" className="badge badge-red">
                失败 {importReport.failed}
              </span>
              <span className="text-[11px] text-[var(--text-3)]">同名同流程默认跳过；可在导入时覆盖更新</span>
            </div>
            {importReport.details.length > 0 ? (
              <div className="max-h-80 overflow-y-auto rounded-lg border border-[var(--border)]">
                <table className="w-full text-left text-[12px]">
                  <thead className="sticky top-0 bg-[var(--bg2)] text-[var(--text-3)]">
                    <tr>
                      <th className="px-3 py-2 font-medium">名称</th>
                      <th className="w-20 px-3 py-2 font-medium">结果</th>
                      <th className="px-3 py-2 font-medium">原因</th>
                    </tr>
                  </thead>
                  <tbody>
                    {importReport.details.map((d, i) => (
                      <tr key={i} className="border-t border-[var(--border)]">
                        <td className="max-w-[180px] truncate px-3 py-1.5" title={d.name}>
                          {d.name || '—'}
                        </td>
                        <td className="px-3 py-1.5">
                          <span
                            className={`badge ${
                              d.status === 'imported'
                                ? 'badge-green'
                                : d.status === 'skipped'
                                  ? 'badge-amber'
                                  : 'badge-red'
                            }`}
                          >
                            {d.status === 'imported' ? '成功' : d.status === 'skipped' ? '跳过' : '失败'}
                          </span>
                        </td>
                        <td className="break-all px-3 py-1.5 text-[var(--text-2)]">{d.reason || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="py-8 text-center text-[13px] text-[var(--text-3)]">文件里没有可导入的调度条目</div>
            )}
          </div>
        </Modal>
      )}

      {/* 删除确认 */}
      {deleting && (
        <ConfirmDialog
          title="删除定时任务"
          message={`删除「${deleting.name}」？该任务将不再周期执行（历史运行记录保留）。`}
          confirmText="删除"
          danger
          onConfirm={() => remove(deleting)}
          onClose={() => setDeleting(null)}
        />
      )}

      {/* K3：批量删除确认 */}
      {batchDeleteOpen && (
        <ConfirmDialog
          title="批量删除定时任务"
          message={`确定删除选中的 ${selected.size} 个定时任务？删除后均不再周期执行（各自的历史运行记录保留）。`}
          confirmText={`删除 ${selected.size} 个`}
          danger
          onConfirm={batchRemove}
          onClose={() => setBatchDeleteOpen(false)}
        />
      )}

      {/* 最近运行 */}
      {runLog && (
        <Modal
          title={`最近运行 · ${runLog.name}`}
          width={640}
          onClose={() => setRunLog(null)}
          footer={
            <button
              onClick={() => navigate(`/monitor?flow_id=${runLog.flow_id}`)}
              className="btn btn-primary px-3 py-1.5 text-[13px]"
            >
              查看运行趋势 →
            </button>
          }
        >
          <div className="space-y-2">
            {runsLoading ? (
              <TableSkeleton rows={4} cols={4} />
            ) : runsError ? (
              <LoadError compact message={`运行记录加载失败：${runsError}`} onRetry={() => openRuns(runLog)} />
            ) : runs.length === 0 ? (
              <div className="py-8 text-center text-[13px] text-[var(--text-3)]">还没有运行记录（含手动「立即运行」）</div>
            ) : (
              runs.map((r) => <RunLogRow key={r.id} r={r} />)
            )}
          </div>
        </Modal>
      )}

      {/* L3：点击「上次运行」徽标 → 运行详情抽屉 */}
      {runDetail && (
        <RunDetailDrawer
          run={runDetail}
          loading={runDetailLoading}
          error={runDetailError}
          onRetry={() => runDetailItem && runDetail.id && openRunDetail(runDetailItem, runDetail.id)}
          onClose={() => {
            // Run44-A：先使在途 openRunDetail 请求失效（Esc/遮罩关闭时响应可能尚未落地，
            // 序号不变则响应落地后 setRunDetail(full) 会把抽屉重新拉回来）
            runDetailReqRef.current++
            setRunDetail(null)
            setRunDetailItem(null)
          }}
        />
      )}

      {/* Run22-E：行内「历史」→ 运行历史抽屉（独立组件，与 Run22-A 批量工具条互不干扰） */}
      {historyFor && <RunHistoryDrawer schedule={historyFor} onClose={() => setHistoryFor(null)} />}

      {/* Run59-D：行内「近 7 天」成功率统计 → 统计抽屉（懒加载 7/30 天窗口聚合，Esc/遮罩关闭） */}
      {statsFor && <ScheduleStatsDrawer schedule={statsFor} onClose={() => setStatsFor(null)} />}
    </div>
  )
}
