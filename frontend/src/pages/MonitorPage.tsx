import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { aiApi, apiKeyApi, flowApi, runsApi, statsApi } from '../api/client'
import AiOptimizeDialog from '../components/AiOptimizeDialog'
import EmptyState from '../components/EmptyState'
import RunDetailDrawer from '../components/RunDetailDrawer'
import { LoadError, SkeletonBlock, TableSkeleton } from '../components/Skeleton'
import { SortHeader, type SortDir } from '../components/SortHeader'
import { ConfirmDialog, Modal, Segmented, Select, Toggle } from '../components/ui'
import { motionClasses, useCountUp, useInView } from '../lib/motion'
import { useIsMobile } from '../lib/mobile'
import { MobilePageHeader } from '../components/MobilePageHeader'
import { BatchActionBar } from '../components/BatchActionBar'
import { connectSse } from '../lib/sse'
import { fmtTime, parseServerTime } from '../lib/time'
import { toast } from '../lib/toast'
import type { DurationBucket, FlowRun, RunDiff, RunDiffRow, StatsErrorItem, StatsNodeFailureItem, StatsOverview, StatsTrendItem } from '../types'

// 运行监控页：统计卡 + 图表（CSS 自绘，零新依赖）+ 运行历史表格，数据来自 /api/stats/overview 与 /api/runs
const C = {
  ok: '#22c55e',
  fail: '#ef4444',
  limit: '#f59e0b',
  dur: '#3b82f6',
  barBg: '#232327',
}

const SOURCE_LABEL: Record<string, string> = {
  open: '开放端口',
  debug: '试运行',
  schedule: '定时任务',
  webhook: 'Webhook',
  rerun: '重新运行',
  // Run35-B：分享链接参数化运行（source=share，监控页可查/可取消）
  share: '分享运行',
}

const SOURCE_BADGE: Record<string, string> = {
  open: 'badge-blue',
  debug: '',
  schedule: 'badge-violet',
  webhook: 'badge-amber',
  rerun: 'badge-blue',
  share: 'badge-blue',
}

const STATUS_LABEL: Record<string, string> = {
  ok: '成功',
  error: '失败',
  rate_limited: '限流',
  running: '运行中',
  cancelled: '已取消',
}

/** Run21-E：可批量重跑行 = 失败态（error/rate_limited 与后端 run.failed 口径一致）；
 *  成功/运行中/已取消行 checkbox 禁用，批量重跑时自动跳过并在 toast 说明原因 */
const isRerunnable = (r: FlowRun) => r.status === 'error' || r.status === 'rate_limited'

/** Run57-E：失败原因列文案——仅 error/rate_limited 行取 error 首行（按换行截取，
 *  cell 用 truncate 视觉截断约 40 字符 + title 悬浮全文）；error 为空与非失败行一律灰「—」。 */
const errorFirstLine = (r: FlowRun) => (r.error || '').split(/\r?\n/)[0]

/* Run28-C：重跑参数 JSON 即时校验（复用 Run26-E SchedulesPage validateParamsJson 同款口径）：
 *  空串/{} 视为合法（等价无参数，走原快照）；必须是 JSON 对象（数组/标量报「必须是 JSON 对象」）。
 *  返回错误信息，null = 合法。 */
function validateRerunParamsJson(v: string): string | null {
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

/* ---------- Run21-E 批量重跑：行首选择框（遵循全站「无原生 checkbox」约定自绘，对齐 K3） ---------- */
function RunCheck({
  checked,
  partial,
  disabled,
  highlight,
  onChange,
  title,
  testId,
}: {
  checked: boolean
  /** 表头半选态（部分行已选时显示短横线） */
  partial?: boolean
  disabled?: boolean
  /** 可重跑行高亮提示（accent 描边，提示可批量重跑） */
  highlight?: boolean
  onChange: () => void
  title?: string
  testId?: string
}) {
  return (
    <span onClick={(e) => e.stopPropagation()}>
      <button
        type="button"
        role="checkbox"
        aria-checked={checked}
        aria-disabled={disabled || undefined}
        aria-label={title}
        title={title}
        disabled={disabled}
        data-testid={testId}
        onClick={onChange}
        className={`flex h-[16px] w-[16px] min-h-[22px] min-w-[22px] shrink-0 items-center justify-center rounded-[5px] border transition-all duration-150 ${
          disabled
            ? 'cursor-not-allowed border-[var(--border)] opacity-40'
            : checked
              ? 'border-[var(--accent)] bg-[var(--accent)] shadow-[0_0_8px_color-mix(in_srgb,var(--accent)_40%,transparent)]'
              : highlight
                ? 'border-[var(--accent)]/70 hover:border-[var(--accent)]'
                : 'border-[var(--border-strong)] bg-transparent hover:border-[var(--accent)]'
        }`}
      >
        {checked && (
          <svg width="10" height="10" viewBox="0 0 16 16" fill="none" stroke="white" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
            <path d="M3 8.5l3.2 3.2L13 4.5" />
          </svg>
        )}
        {partial && !checked && (
          <svg width="10" height="10" viewBox="0 0 16 16" fill="none" stroke="var(--accent)" strokeWidth="2.4" strokeLinecap="round">
            <path d="M4 8h8" />
          </svg>
        )}
      </button>
    </span>
  )
}

/* ---------- W5 CSV 导出：前端拼 CSV（UTF-8 带 BOM，Excel 打开中文不乱码） ---------- */
const EXPORT_MAX_ROWS = 10000 // 导出条数上限
const EXPORT_PAGE = 500 // 后端单页上限

const csvCell = (v: string | number) => `"${String(v).replace(/"/g, '""')}"`

const fmtCsvTime = (iso?: string | null) => {
  if (!iso) return ''
  const d = parseServerTime(iso)
  if (!d) return iso
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`
}

/** Run57-E：导出列同步携带 error 全文（多行含 \n 由 csvCell 引号包裹转义，Excel 单元格内换行合法）。 */
const buildCsv = (rows: FlowRun[]) => {
  const header = ['时间', '流程名', '版本', '状态', '失败原因', '行数', '耗时(ms)', '触发方式']
  const lines = [header.map(csvCell).join(',')]
  for (const r of rows) {
    lines.push(
      [
        csvCell(fmtCsvTime(r.created_at)),
        csvCell(r.flow_name || (r.flow_id ? `#${r.flow_id}` : '')),
        csvCell(r.version),
        csvCell(STATUS_LABEL[r.status] ?? r.status),
        csvCell(r.error),
        csvCell(r.row_count),
        csvCell(r.duration_ms),
        csvCell(SOURCE_LABEL[r.source] ?? r.source),
      ].join(',')
    )
  }
  return '\uFEFF' + lines.join('\r\n')
}

const pad2 = (n: number) => String(n).padStart(2, '0')

const fmtPct = (r: number) => `${(r * 100).toFixed(1)}%`
const fmtMs = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${ms} ms`)
const fmtDay = (iso: string) => iso.slice(5) // MM-DD

/* ---------- Run20-F 运行历史表头排序（纯前端，作用于 filteredRuns 全量后再分页；
 * 排序按钮组件 Run31-C 起抽为共用 components/SortHeader.tsx，MonitorPage 与 RunHistoryDrawer 共用） ---------- */
type SortKey = 'time' | 'flow' | 'duration' | 'rows'

/* ---------- 统计卡小图标（内联 SVG，零依赖） ---------- */
const IcActivity = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
    <path d="M1.5 8h2.8l1.7-4.2 3 8.4 1.7-4.2h3.8" />
  </svg>
)
const IcCheck = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
    <circle cx="8" cy="8" r="6.2" />
    <path d="M5.4 8.2l1.8 1.8 3.4-4" />
  </svg>
)
const IcClock = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
    <circle cx="8" cy="8" r="6.2" />
    <path d="M8 4.6V8l2.4 1.6" />
  </svg>
)
const IcAlert = () => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
    <path d="M8 2.2L1.6 13.4h12.8L8 2.2z" />
    <path d="M8 6.6v3.2M8 11.4v.2" />
  </svg>
)

/* ---------- 统计指标卡：圆角 14px + 渐变图标底 + useCountUp 数字滚动 + hover 上浮 ---------- */
function StatCard({
  label,
  target,
  decimals = 0,
  format,
  sub,
  icon,
  gradient,
  tone,
}: {
  label: string
  target: number
  decimals?: number
  format: (v: number) => string
  sub: string
  icon: ReactNode
  gradient: string
  tone?: 'green' | 'red' | 'amber' | 'blue'
}) {
  const ref = useRef<HTMLDivElement | null>(null)
  const inView = useInView(ref, { once: true, rootMargin: '0px 0px -16px 0px' })
  const v = useCountUp(target, { duration: 700, decimals, enabled: inView })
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
    <div ref={ref} className="card card-hover flex-1 rounded-[14px] p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="text-[11px] text-[var(--text-3)]">{label}</div>
          <div className={`tnum mt-1 text-[26px] font-bold leading-none tracking-tight ${color}`}>{format(v)}</div>
          <div className="mt-1.5 truncate text-[11px] text-[var(--text-3)]">{sub}</div>
        </div>
        <div className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] bg-gradient-to-br ${gradient}`}>{icon}</div>
      </div>
    </div>
  )
}

/* 按天堆叠柱状图：成功(绿)/失败(红)/限流(黄) */
function DailyRunsChart({ daily }: { daily: StatsOverview['daily'] }) {
  const max = Math.max(1, ...daily.map((d) => d.runs))
  const step = daily.length > 15 ? 2 : 1
  return (
    <div className="flex h-40 items-end gap-[3px]">
      {daily.map((d, i) => {
        const h = d.runs === 0 ? 0 : Math.max(4, Math.round((d.runs / max) * 100))
        const hOk = d.runs === 0 ? 0 : Math.round((d.success / d.runs) * h)
        const hFail = d.runs === 0 ? 0 : Math.round((d.failed / d.runs) * h)
        const hLimit = d.runs === 0 ? 0 : Math.round((d.rate_limited / d.runs) * h)
        return (
          <div key={d.date} className="flex min-w-0 flex-1 flex-col items-center justify-end" title={`${d.date}\n运行 ${d.runs} · 成功 ${d.success} · 失败 ${d.failed} · 限流 ${d.rate_limited}`}>
            <div className="flex w-full flex-col-reverse overflow-hidden rounded-[2px] bg-transparent" style={{ height: `${h}%` }}>
              {hLimit > 0 && <div style={{ height: `${hLimit}%`, background: C.limit }} />}
              {hFail > 0 && <div style={{ height: `${hFail}%`, background: C.fail }} />}
              {hOk > 0 && <div style={{ height: `${hOk}%`, background: C.ok }} />}
            </div>
            {i % step === 0 && <div className="mt-1 truncate text-[9px] text-[var(--text-3)]">{fmtDay(d.date)}</div>}
          </div>
        )
      })}
    </div>
  )
}

/* 按天平均耗时柱状图 */
function DailyDurationChart({ daily }: { daily: StatsOverview['daily'] }) {
  const max = Math.max(1, ...daily.map((d) => d.avg_duration_ms))
  const step = daily.length > 15 ? 2 : 1
  return (
    <div className="flex h-40 items-end gap-[3px]">
      {daily.map((d, i) => {
        const h = d.runs === 0 ? 0 : Math.max(4, Math.round((d.avg_duration_ms / max) * 100))
        return (
          <div key={d.date} className="flex min-w-0 flex-1 flex-col items-center justify-end" title={`${d.date}\n平均 ${fmtMs(d.avg_duration_ms)}（${d.runs} 次运行）`}>
            <div className="w-full rounded-[2px] bg-[var(--accent)]/80" style={{ height: `${h}%` }} />
            {i % step === 0 && <div className="mt-1 truncate text-[9px] text-[var(--text-3)]">{fmtDay(d.date)}</div>}
          </div>
        )
      })}
    </div>
  )
}

/* ---------- J4：运行趋势卡片 —— 近 7/30 天迷你柱状图（SVG 自绘，零第三方依赖） ---------- */

/* SVG 迷你柱状图：成功(绿)/失败(红)/限流(黄·余量) 堆叠，悬停 <title> 显示 日期/次数/成功率/平均耗时 */
function TrendBarChart({ items }: { items: StatsTrendItem[] }) {
  const total = items.reduce((s, d) => s + d.runs, 0)
  if (total === 0) {
    return (
      <div className="py-10 text-center text-[13px] text-[var(--text-3)]">
        该窗口内还没有运行记录。去「流程」页试运行，或发布后调用开放端口，趋势会实时出现在这里。
      </div>
    )
  }
  const W = 560
  const H = 148
  const padTop = 10
  const padBottom = 20
  const plotH = H - padTop - padBottom
  const max = Math.max(1, ...items.map((d) => d.runs))
  const slot = W / items.length
  const barW = Math.min(30, slot * 0.62)
  const labelStep = items.length > 14 ? 5 : 1
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className="h-40 w-full"
      role="img"
      aria-label="运行趋势柱状图"
      data-testid="trend-chart"
    >
      {/* 水平参考线 25/50/75% */}
      {[0.25, 0.5, 0.75].map((f) => (
        <line
          key={f}
          x1={0}
          x2={W}
          y1={padTop + plotH * f}
          y2={padTop + plotH * f}
          stroke="var(--border)"
          strokeWidth={1}
          strokeDasharray="2 3"
          opacity={0.45}
        />
      ))}
      {items.map((d, i) => {
        const x = i * slot + (slot - barW) / 2
        const h = d.runs === 0 ? 0 : Math.max(3, (d.runs / max) * plotH)
        const okH = d.runs === 0 ? 0 : (d.success / d.runs) * h
        const failH = d.runs === 0 ? 0 : (d.failed / d.runs) * h
        const limitH = d.runs === 0 ? 0 : h - okH - failH
        const rate = d.runs ? (d.success / d.runs) * 100 : 0
        const limitN = d.runs - d.success - d.failed
        return (
          <g key={d.date}>
            {/* 悬停详情：日期/次数/成功率/平均耗时 */}
            <title>{`${d.date}\n运行 ${d.runs} 次 · 成功 ${d.success} · 失败 ${d.failed}${limitN > 0 ? ` · 限流 ${limitN}` : ''}\n成功率 ${rate.toFixed(1)}% · 平均 ${fmtMs(d.avg_ms)}`}</title>
            {/* 空日占位轨道 */}
            {d.runs === 0 && <rect x={x} y={padTop} width={barW} height={plotH} rx={2} fill="var(--bg2)" opacity={0.55} />}
            {/* 堆叠：失败(底) → 限流(中) → 成功(顶)；段高 <1px 时舍弃（浮点余量，避免亚像素色条） */}
            {failH >= 1 && <rect x={x} y={padTop + plotH - failH} width={barW} height={failH} rx={1} fill={C.fail} />}
            {limitH >= 1 && <rect x={x} y={padTop + plotH - failH - limitH} width={barW} height={limitH} rx={1} fill={C.limit} />}
            {okH >= 1 && (
              <rect x={x} y={padTop + plotH - failH - limitH - okH} width={barW} height={okH} rx={2} fill={C.ok} />
            )}
            {i % labelStep === 0 && (
              <text x={x + barW / 2} y={H - 6} textAnchor="middle" fontSize={9} className="fill-[var(--text-3)]">
                {fmtDay(d.date)}
              </text>
            )}
          </g>
        )
      })}
    </svg>
  )
}

/* 运行趋势卡片：头部 SegmentedControl（近 7 天 / 近 30 天，与 F6 一致）+ 迷你柱状图 + 窗口合计 */
function TrendCard({
  days,
  onDaysChange,
  items,
}: {
  days: '7' | '30'
  onDaysChange: (d: '7' | '30') => void
  items: StatsTrendItem[]
}) {
  const totalRuns = items.reduce((s, d) => s + d.runs, 0)
  const ok = items.reduce((s, d) => s + d.success, 0)
  const hasLimit = items.some((d) => d.runs - d.success - d.failed > 0)
  // 加权平均（按日均耗时 × 当日次数），与总览 avg_duration_ms 口径一致
  const avgMs = totalRuns ? Math.round(items.reduce((s, d) => s + d.avg_ms * d.runs, 0) / totalRuns) : 0
  return (
    <div className="card mt-4 p-4" data-testid="trend-card">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="text-[13px] font-medium text-[var(--text)]">运行趋势</div>
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-3 text-[10px] text-[var(--text-3)]">
            <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.ok }} />成功</span>
            <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.fail }} />失败</span>
            {hasLimit && <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.limit }} />限流</span>}
          </div>
          <Segmented
            value={days}
            options={[
              { value: '7', label: '近 7 天' },
              { value: '30', label: '近 30 天' },
            ]}
            onChange={onDaysChange}
          />
        </div>
      </div>
      <TrendBarChart items={items} />
      {totalRuns > 0 && (
        <div className="mt-2 text-right text-[10px] text-[var(--text-3)]">
          窗口合计 <span className="tnum font-medium text-[var(--text-2)]">{totalRuns}</span> 次 · 成功率{' '}
          <span className="tnum font-medium text-[var(--text-2)]">{fmtPct(ok / totalRuns)}</span> · 平均耗时{' '}
          <span className="tnum font-medium text-[var(--text-2)]">{fmtMs(avgMs)}</span>
        </div>
      )}
    </div>
  )
}

/* ---------- Run29-B：失败原因 Top —— error 文本分组横向条形（count 宽度比例）+ 摘要 + N 次 + 最近时间 ---------- */
/* 点击行 → 关键词筛选框联动（Run28-E run28e-keyword 输入框状态），再点取消；空态「近 N 天无失败运行」。 */
function ErrorTopCard({
  days,
  onDaysChange,
  items,
  activeError,
  onToggle,
}: {
  days: '7' | '30'
  onDaysChange: (d: '7' | '30') => void
  items: StatsErrorItem[] | null
  /** 当前联动选中的完整错误文本（null = 未联动） */
  activeError: string | null
  onToggle: (e: StatsErrorItem) => void
}) {
  const max = Math.max(1, ...(items ?? []).map((e) => e.count))
  return (
    <div className="card mt-4 p-4" data-testid="run29b-error-top">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="text-[13px] font-medium text-[var(--text)]">失败原因 Top</div>
        <Segmented
          value={days}
          options={[
            { value: '7', label: '近 7 天' },
            { value: '30', label: '近 30 天' },
          ]}
          onChange={onDaysChange}
          testIdPrefix="run29b-days"
        />
      </div>
      {items === null ? (
        <div className="space-y-2">
          {[0, 1, 2].map((i) => (
            <SkeletonBlock key={i} className="h-8 w-full" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="py-8 text-center text-[12px] text-[var(--text-3)]" data-testid="run29b-empty">
          近 {days} 天无失败运行
        </div>
      ) : (
        <div className="space-y-1.5">
          {items.map((e, i) => {
            const active = activeError === e.error
            return (
              <button
                key={`${e.error}-${i}`}
                type="button"
                data-testid={`run29b-item-${i}`}
                aria-pressed={active}
                title={active ? '取消关键词筛选' : '点击将该错误设为关键词筛选'}
                onClick={() => onToggle(e)}
                className={`flex w-full items-center gap-3 rounded-md px-1.5 py-1.5 text-left transition-colors ${
                  active ? 'bg-[var(--accent)]/10 ring-1 ring-[#3b82f6]/60' : 'hover:bg-[var(--bg-hover)]'
                }`}
              >
                <div className="w-44 shrink-0 truncate text-[12px] text-[var(--text)] max-md:w-36 max-sm:w-28" title={e.error}>
                  {e.error}
                </div>
                <div className="flex h-3.5 flex-1 overflow-hidden rounded-[3px] bg-[var(--bg2)]" title={`${e.error}：${e.count} 次`}>
                  <div style={{ width: `${(e.count / max) * 100}%`, background: C.fail }} />
                </div>
                <div className="w-14 shrink-0 text-right text-[11px] font-medium text-[var(--text)]">
                  <span className="tnum">{e.count} 次</span>
                </div>
                <div className="w-28 shrink-0 text-right font-mono text-[10px] text-[var(--text-3)] max-md:hidden">{fmtTime(e.latest_at)}</div>
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

/* ---------- Run57-B：节点失败分布 —— node_outputs 跨运行聚合 Top10（失败节点 label） ---------- */
/* 横向条形（失败次数宽度比例）+ 失败次数 + 失败率徽章 + 涉及流程数；
 * 独立 7/30 天 Segmented（与趋势卡/失败原因卡同款每卡独立窗口，互不联动）；
 * 空态「窗口内无失败节点」。
 * Run58-D：每行 hover 出现「查看失败运行」按钮 → onViewRuns(label) 钻取该节点
 * 失败运行列表（预置 node_label 过滤）。整行不设点击（避免与失败率徽章 hover
 * 提示的既有交互冲突），按钮独立触发并对行事件 stopPropagation。 */
function NodeFailuresCard({
  days,
  onDaysChange,
  items,
  onViewRuns,
}: {
  days: '7' | '30'
  onDaysChange: (d: '7' | '30') => void
  items: StatsNodeFailureItem[] | null
  onViewRuns: (label: string) => void
}) {
  const max = Math.max(1, ...(items ?? []).map((e) => e.failures))
  return (
    <div className="card mt-4 p-4" data-testid="run57b-node-failures">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="text-[13px] font-medium text-[var(--text)]">节点失败分布</div>
        <Segmented
          value={days}
          options={[
            { value: '7', label: '近 7 天' },
            { value: '30', label: '近 30 天' },
          ]}
          onChange={onDaysChange}
          testIdPrefix="run57b-days"
        />
      </div>
      {items === null ? (
        <div className="space-y-2">
          {[0, 1, 2].map((i) => (
            <SkeletonBlock key={i} className="h-8 w-full" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="py-8 text-center text-[12px] text-[var(--text-3)]" data-testid="run57b-empty">
          窗口内无失败节点
        </div>
      ) : (
        <div className="space-y-1.5">
          {items.map((e, i) => {
            const rateBadge = e.failure_rate >= 0.5 ? 'badge badge-red' : 'badge'
            return (
              <div
                key={`${e.label}-${e.type}-${i}`}
                data-testid={`run57b-item-${i}`}
                title={`${e.label}${e.type ? `（${e.type}）` : ''}：失败 ${e.failures} 次 / 出现在 ${e.runs_containing} 次失败运行，涉及 ${e.flow_count} 个流程`}
                className="group flex items-center gap-3 rounded-md px-1.5 py-1.5 transition-colors hover:bg-[var(--bg-hover)]"
              >
                <div className="w-44 shrink-0 truncate text-[12px] text-[var(--text)] max-md:w-36 max-sm:w-28" title={e.label}>
                  {e.label}
                </div>
                <div className="flex h-3.5 flex-1 overflow-hidden rounded-[3px] bg-[var(--bg2)]" title={`${e.label}：失败 ${e.failures} 次`}>
                  <div style={{ width: `${(e.failures / max) * 100}%`, background: C.fail }} />
                </div>
                <div className="w-14 shrink-0 text-right text-[11px] font-medium text-[var(--text)]">
                  <span className="tnum">{e.failures} 次</span>
                </div>
                <div className={`${rateBadge} tnum shrink-0`} title={`失败率 ${fmtPct(e.failure_rate)}（${e.failures}/${e.runs_containing}）`}>
                  {fmtPct(e.failure_rate)}
                </div>
                <div className="w-12 shrink-0 text-right text-[11px] text-[var(--text-3)] max-sm:hidden" title="该节点失败涉及的流程数">
                  <span className="tnum">{e.flow_count}</span> 流程
                </div>
                {/* Run58-D：hover 出现「查看失败运行」——预置 node_label 过滤直达失败运行列表 */}
                <button
                  type="button"
                  data-testid={`run58d-view-${i}`}
                  onClick={(ev) => {
                    ev.stopPropagation()
                    onViewRuns(e.label)
                  }}
                  className="shrink-0 rounded px-2 py-0.5 text-[11px] text-[var(--accent)] opacity-100 transition-opacity hover:bg-[var(--accent)]/10 md:opacity-0 md:group-hover:opacity-100"
                  title={`查看节点「${e.label}」的失败运行（最近示例：#${(e.sample_run_ids ?? []).join(' #') || '—'}）`}
                >
                  查看失败运行
                </button>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

/* ---------- Run59-E：耗时分布 —— 6 档耗时区间横向柱状图（0-1s/1-5s/5-30s/30s-5m/5m-30m/30m+） ----------
 * 独立 7/30 天 Segmented（与趋势卡/失败原因卡/节点失败卡同款每卡独立窗口，互不联动）；
 * 每档一行：柱长=占比，柱内数字=次数+百分比；30s+（30s-5m/5m-30m/30m+）档标红
 * （性能警示色，与 C.fail 同色系——超过 30 秒即可能拖慢下游调用方）。
 * 空窗口（total=0）→ 空态文案「该窗口内无有效耗时记录」。 */
const DURATION_WARN_RANGES = new Set(['30s-5m', '5m-30m', '30m+'])

function DurationDistributionCard({
  days,
  onDaysChange,
  data,
}: {
  days: '7' | '30'
  onDaysChange: (d: '7' | '30') => void
  data: { total: number; buckets: DurationBucket[] } | null
}) {
  const max = Math.max(1, ...(data?.buckets ?? []).map((b) => b.count))
  return (
    <div className="card mt-4 p-4" data-testid="duration-dist-card">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="text-[13px] font-medium text-[var(--text)]">耗时分布</div>
        <Segmented
          value={days}
          options={[
            { value: '7', label: '近 7 天' },
            { value: '30', label: '近 30 天' },
          ]}
          onChange={onDaysChange}
          testIdPrefix="duration-dist-days"
        />
      </div>
      {data === null ? (
        <div className="space-y-2">
          {[0, 1, 2].map((i) => (
            <SkeletonBlock key={i} className="h-8 w-full" />
          ))}
        </div>
      ) : data.total === 0 ? (
        <div className="py-8 text-center text-[12px] text-[var(--text-3)]" data-testid="duration-dist-empty">
          该窗口内无有效耗时记录（全部运行无完整计时，或窗口内无运行）
        </div>
      ) : (
        <div className="space-y-1.5">
          {data.buckets.map((b, i) => {
            const warn = DURATION_WARN_RANGES.has(b.range)
            const barColor = warn ? C.fail : C.dur
            const barWidth = b.count === 0 ? 0 : Math.max(2, (b.count / max) * 100)
            return (
              <div
                key={b.range}
                data-testid={`duration-dist-bucket-${i}`}
                title={`${b.range}：${b.count} 次（${fmtPct(b.pct)}）${warn ? ' · 超过 30 秒，可能拖慢调用方' : ''}`}
                className="flex items-center gap-3 rounded-md px-1.5 py-1.5 transition-colors hover:bg-[var(--bg-hover)]"
              >
                <div className={`w-14 shrink-0 text-[12px] ${warn ? 'font-medium text-[var(--text-danger)]' : 'text-[var(--text)]'}`}>
                  {b.range}
                </div>
                <div className="flex h-4 flex-1 items-center overflow-hidden rounded-[3px] bg-[var(--bg2)]">
                  <div
                    data-testid={`duration-dist-bar-${i}`}
                    className="flex h-full items-center justify-end overflow-hidden rounded-[3px] pl-1 pr-1"
                    style={{
                      width: `${barWidth}%`,
                      background: barColor,
                      minWidth: b.count > 0 ? '52px' : undefined,
                    }}
                  >
                    {b.count > 0 && (
                      <span className="whitespace-nowrap text-[10px] font-medium text-white" data-testid={`duration-dist-value-${i}`}>
                        {b.count} 次 · {fmtPct(b.pct)}
                      </span>
                    )}
                  </div>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

/* Top 流程横向条形图：绿=成功次数，红=失败次数；highlightId 高亮指定流程（来自 /monitor?flow_id=N 跳转） */
function TopFlowsChart({ flows, highlightId }: { flows: StatsOverview['top_flows']; highlightId?: number }) {
  const max = Math.max(1, ...flows.map((f) => f.runs))
  const highlightRef = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (highlightId && highlightRef.current) {
      highlightRef.current.scrollIntoView({ behavior: 'smooth', block: 'center' })
    }
  }, [highlightId])
  if (flows.length === 0) {
    return <div className="py-10 text-center text-[13px] text-[var(--text-3)]">窗口内还没有任何运行记录。去「流程」页试运行，或发布后调用开放端口吧。</div>
  }
  return (
    <div className="space-y-3">
      {flows.map((f) => {
        const ok = f.runs - f.failures
        const highlighted = f.flow_id === highlightId
        return (
          <div
            key={f.flow_id}
            ref={highlighted ? highlightRef : undefined}
            className={`flex items-center gap-3 rounded-md px-1.5 py-1 transition-colors ${
              highlighted ? 'bg-[var(--accent)]/10 ring-1 ring-[#3b82f6]/60' : ''
            }`}
          >
            <div className="w-44 shrink-0 truncate text-[12px] text-[var(--text)] max-md:w-36 max-sm:w-28" title={`${f.flow_name}（ID #${f.flow_id}）`}>
              {f.flow_name}
            </div>
            <div className="flex h-4 flex-1 overflow-hidden rounded-[3px] bg-[var(--bg2)]" title={`${f.flow_name}：${f.runs} 次（失败 ${f.failures}）`}>
              <div style={{ width: `${(ok / max) * 100}%`, background: C.ok }} />
              {f.failures > 0 && <div style={{ width: `${(f.failures / max) * 100}%`, background: C.fail }} />}
            </div>
            <div className="w-28 shrink-0 text-right text-[11px] text-[var(--text-2)] max-md:hidden">
              <span className="font-medium text-[var(--text)]">{f.runs} 次</span> · 成功率 {fmtPct(f.success_rate)}
            </div>
            <div className="w-16 shrink-0 text-right font-mono text-[11px] text-[var(--text-3)] max-md:hidden">{fmtMs(f.avg_duration_ms)}</div>
            <div className="w-14 shrink-0 text-right text-[11px] text-[var(--text-2)] md:hidden">
              <span className="tnum font-medium text-[var(--text)]">{f.runs}</span> 次
            </div>
          </div>
        )
      })}
    </div>
  )
}

/* ---------- Run58-E：来源分布 —— 每来源横向条形（次数 + 占比 + 状态混色） ----------
 * 复用 /overview sources 数据（stats.py 已扩展 {runs, ok, failed, rate_limited}）：
 * sources 无独立端点，卡随 F6 统计窗口（windowDays，页面顶部 RangeSwitcher）联动，
 * 不新增请求（与趋势/失败原因 Top/节点失败各卡独立 7|30 Segmented 的差异在于——
 * 那些卡有独立端点可自管窗口，本卡数据已在 /overview 载荷内，注释留痕）。
 * 条长 = 该来源占窗口总次数比例；条内左→右 = 失败(红)→限流(黄)→成功(绿) 状态构成，
 * 与 DailyRunsChart 同色系（ok 绿/失败红/限流黄）；悬停 title 给次数 + 状态明细。 */
function SourcesChart({ sources }: { sources: StatsOverview['sources'] }) {
  const total = sources.reduce((s, x) => s + x.runs, 0)
  if (total === 0) {
    return (
      <div className="py-8 text-center text-[12px] text-[var(--text-3)]" data-testid="run58e-empty">
        窗口内无运行
      </div>
    )
  }
  return (
    <div className="space-y-1.5">
      {sources
        .filter((s) => s.runs > 0)
        .map((s) => {
          const pct = s.runs / total
          const okPct = (s.ok / s.runs) * 100
          const failPct = (s.failed / s.runs) * 100
          const limitPct = (s.rate_limited / s.runs) * 100
          const label = SOURCE_LABEL[s.source] ?? s.source
          return (
            <div
              key={s.source}
              data-testid={`run58e-source-${s.source}`}
              className="flex items-center gap-3 rounded-md px-1.5 py-1.5 transition-colors hover:bg-[var(--bg-hover)]"
            >
              <div className="w-20 shrink-0 truncate text-[12px] text-[var(--text)]" title={label}>
                {label}
              </div>
              <div
                className="flex h-3.5 flex-1 overflow-hidden rounded-[3px] bg-[var(--bg2)]"
                title={`${label}：${s.runs} 次 · 成功 ${s.ok} · 失败 ${s.failed} · 限流 ${s.rate_limited}`}
              >
                <div className="flex h-full min-w-[2px] overflow-hidden rounded-[3px]" style={{ width: `${pct * 100}%` }}>
                  {failPct > 0 && <div style={{ width: `${failPct}%`, background: C.fail }} />}
                  {limitPct > 0 && <div style={{ width: `${limitPct}%`, background: C.limit }} />}
                  {okPct > 0 && <div style={{ width: `${okPct}%`, background: C.ok }} />}
                </div>
              </div>
              <div className="w-24 shrink-0 text-right text-[11px] text-[var(--text-2)] max-md:w-16">
                <span className="tnum font-medium text-[var(--text)]">{s.runs} 次</span> <span className="max-md:hidden">· {fmtPct(pct)}</span>
              </div>
            </div>
          )
        })}
    </div>
  )
}

/* ---------- F6：统计窗口切换（近 7 天 / 近 30 天 / 自定义，与 stats/overview?days=N 白名单一致） ---------- */
const ALLOWED_DAYS = [1, 7, 14, 30, 90]

const toDateInput = (d: Date) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`

function RangeSwitcher({
  rangeMode,
  customStart,
  customEnd,
  onRangeChange,
  onStartChange,
  onEndChange,
  onApply,
}: {
  rangeMode: '7' | '30' | 'custom'
  customStart: string
  customEnd: string
  onRangeChange: (v: '7' | '30' | 'custom') => void
  onStartChange: (v: string) => void
  onEndChange: (v: string) => void
  onApply: () => void
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Segmented
        value={rangeMode}
        options={[
          { value: '7', label: '近 7 天' },
          { value: '30', label: '近 30 天' },
          { value: 'custom', label: '自定义' },
        ]}
        onChange={onRangeChange}
        testIdPrefix="f6-window"
      />
      {rangeMode === 'custom' && (
        <div className="flex flex-wrap items-center gap-1.5 rounded-[10px] border border-[var(--border)] bg-[var(--bg-panel)] p-1">
          <input
            type="date"
            className="input !w-[132px] !px-2 !py-0.5 !text-[11px]"
            value={customStart}
            max={customEnd || undefined}
            onChange={(e) => onStartChange(e.target.value)}
            title="开始日期（含）"
          />
          <span className="text-[11px] text-[var(--text-3)]">至</span>
          <input
            type="date"
            className="input !w-[132px] !px-2 !py-0.5 !text-[11px]"
            value={customEnd}
            min={customStart || undefined}
            onChange={(e) => onEndChange(e.target.value)}
            title="结束日期（含）"
          />
          <button type="button" onClick={onApply} className="btn btn-primary px-2.5 !py-1 !text-[11px]">
            应用
          </button>
        </div>
      )}
    </div>
  )
}

/* ---------- 运行状态徽章：成功绿 / 失败红 / 限流黄 / 已取消紫 / 运行中蓝 + 脉冲点 ---------- */
function StatusBadge({ status }: { status: string }) {
  if (status === 'ok') return <span className="badge badge-green">成功</span>
  if (status === 'error') return <span className="badge badge-red">失败</span>
  if (status === 'rate_limited') return <span className="badge badge-amber">限流</span>
  // L2：已取消（用户主动中止）用紫色徽标，与「失败」红色区分
  if (status === 'cancelled') return <span className="badge badge-violet">已取消</span>
  if (status === 'running')
    return (
      <span className="badge badge-blue flex items-center gap-1.5">
        <i className="ds-pulse-dot inline-block" style={{ background: '#3b82f6' }} />
        运行中
      </span>
    )
  return <span className="badge">{status}</span>
}

/* ---------- 运行详情弹窗（完整入参 / 出参 / 节点耗时瀑布） ---------- */
function RunDetailDialog({
  run,
  flowName,
  loading,
  error,
  onRetry,
  onClose,
  aiEnabled,
  onOptimize,
}: {
  run: FlowRun
  flowName?: string
  loading: boolean
  error: string
  onRetry: () => void
  onClose: () => void
  /** Run40-B：AI 可用性探测结果（false=未配置隐藏入口；null=探测中照常显示） */
  aiEnabled?: boolean | null
  /** Run40-B：点击「AI 优化建议」→ 父组件打开调优弹窗 */
  onOptimize?: (run: FlowRun) => void
}) {
  const params = run.params ?? {}
  const durations = run.node_durations ?? {}
  const entries = Object.entries(durations).sort((a, b) => b[1] - a[1])
  const maxMs = Math.max(1, ...entries.map(([, ms]) => ms))
  const output = run.output
  const records = Array.isArray(output) ? output : (output as any)?.records ?? []

  return (
    <Modal title={`运行详情 #${run.id}`} width={820} onClose={onClose}>
      {loading ? (
        <TableSkeleton rows={6} cols={4} />
      ) : (
        <div className="space-y-4">
          {error && <LoadError compact message={`详情加载失败：${error}`} onRetry={onRetry} />}
          {/* 概览 */}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border border-[var(--border)] bg-[var(--bg2)] px-3 py-2 text-[11px] text-[var(--text-2)]">
            <span className="flex items-center gap-1.5">
              状态：
              <StatusBadge status={run.status} />
            </span>
            {flowName && <span>流程：{flowName}</span>}
            <span>来源：{SOURCE_LABEL[run.source] ?? run.source}</span>
            <span>版本：{run.version || 'draft'}</span>
            <span>耗时：{fmtMs(run.duration_ms)}</span>
            <span>输出行数：{run.row_count}</span>
            <span>时间：{fmtTime(run.created_at)}</span>
            {/* Run40-B：AI 调优建议入口（需关联流程；无 Key 隐藏，对齐 generate-flow 501 处理） */}
            {aiEnabled !== false && run.flow_id != null && onOptimize && (
              <button
                data-testid={`run-ai-optimize-${run.id}`}
                onClick={() => onOptimize(run)}
                title="AI 基于该流程最近运行历史给出调优建议（慢节点/可加缓存/索引建议）"
                className="btn btn-ghost ml-auto px-2.5 py-1 text-[11px]"
              >
                AI 优化建议
              </button>
            )}
          </div>
          {run.error && (
            <div className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--text-danger)]">
              错误：{run.error}
            </div>
          )}

          {/* 完整入参 */}
          <div>
            <div className="label mb-1.5">完整入参</div>
            {Object.keys(params).length === 0 ? (
              <div className="rounded-md border border-dashed border-[var(--border)] p-3 text-center text-[11px] text-[var(--text-3)]">无参数</div>
            ) : (
              <div className="overflow-x-auto rounded-md border border-[var(--border)]">
                <table className="w-full text-left text-xs">
                  <tbody>
                    {Object.entries(params).map(([k, v]) => (
                      <tr key={k} className="border-b border-[var(--border)] last:border-0">
                        <td className="w-40 px-3 py-1.5 font-mono text-[11px] text-[var(--text-info)]">{k}</td>
                        <td className="px-3 py-1.5 font-mono text-[11px] text-[var(--text)]">
                          {typeof v === 'object' ? JSON.stringify(v) : String(v ?? '')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* 节点耗时瀑布 */}
          <div>
            <div className="label mb-1.5">节点耗时瀑布（共 {entries.length} 个节点）</div>
            {entries.length === 0 ? (
              <div className="rounded-md border border-dashed border-[var(--border)] p-3 text-center text-[11px] text-[var(--text-3)]">
                无节点耗时数据（仅试运行/定时任务/Webhook 记录）
              </div>
            ) : (
              <div className="space-y-1 rounded-md border border-[var(--border)] bg-[var(--bg2)] p-3">
                {entries.map(([nid, ms]) => (
                  <div key={nid} className="flex items-center gap-2 text-[11px]">
                    <span className="tnum w-12 shrink-0 font-mono text-[10px] text-[var(--text-3)]">{ms}ms</span>
                    <div className="h-3.5 min-w-0 flex-1 overflow-hidden rounded bg-[var(--bg-input)]">
                      <div
                        className="h-full rounded bg-gradient-to-r from-[#3b82f6]/70 to-[#22c55e]/70"
                        style={{ width: `${Math.max(4, (ms / maxMs) * 100)}%` }}
                      />
                    </div>
                    <span className="w-32 shrink-0 truncate text-right text-[var(--text-2)]">{nid}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 出参（最终输出） */}
          <div>
            <div className="label mb-1.5">出参（最终输出 · {records.length} 条）</div>
            {records.length === 0 ? (
              <div className="rounded-md border border-dashed border-[var(--border)] p-3 text-center text-[11px] text-[var(--text-3)]">无输出记录</div>
            ) : (
              <div className="max-h-64 overflow-auto rounded-md border border-[var(--border)]">
                <pre className="p-3 font-mono text-[10px] leading-relaxed text-[var(--text-2)]">{JSON.stringify(records.slice(0, 50), null, 1)}</pre>
              </div>
            )}
          </div>
        </div>
      )}
    </Modal>
  )
}

/* ---------- 两次运行结果对比弹窗（差异行红绿高亮） ---------- */
const fmtCell = (v: any): string => (v === null || v === undefined ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v))

const cellTitle = (row: RunDiffRow, col: string): string => {
  const oldV = fmtCell(row.old?.[col])
  const newV = fmtCell(row.new?.[col])
  return row.state === 'modified' ? `旧值 ${oldV} → 新值 ${newV}` : row.state === 'removed' ? `删除行：${oldV}` : `新增行：${newV}`
}

function DiffDialog({
  run,
  diff,
  loading,
  error,
  onlyChanged,
  onToggleOnlyChanged,
  onClose,
}: {
  run: FlowRun
  diff: RunDiff | null
  loading: boolean
  error: string
  onlyChanged: boolean
  onToggleOnlyChanged: (v: boolean) => void
  onClose: () => void
}) {
  return (
    <Modal title={`结果对比 · 运行 #${run.id} 与上一次`} width={960} onClose={onClose}>
      <div className="space-y-3">
        {error && <div className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--text-danger)]">{error}</div>}
        {loading && <div className="py-8 text-center text-xs text-[var(--text-3)]">对比中…</div>}
        {diff && (
          <>
            {/* 顶部汇总：+N / -N / 改 N */}
            <div className="flex flex-wrap items-center gap-2">
              {diff.summary.full ? (
                <>
                  <span className="rounded-md bg-[var(--ok)]/15 px-2.5 py-1 font-mono text-[13px] font-bold text-[var(--text-ok)]">+{diff.summary.added}</span>
                  <span className="rounded-md bg-[var(--danger)]/15 px-2.5 py-1 font-mono text-[13px] font-bold text-[var(--text-danger)]">-{diff.summary.removed}</span>
                  <span className="rounded-md bg-[var(--warn)]/15 px-2.5 py-1 font-mono text-[13px] font-bold text-[var(--text-warn)]">改 {diff.summary.modified}</span>
                  <span className="rounded-md bg-[var(--bg2)] px-2.5 py-1 font-mono text-[13px] text-[var(--text-2)]">{diff.summary.unchanged} 行未变</span>
                </>
              ) : (
                <span className="rounded-md bg-[var(--bg2)] px-2.5 py-1 font-mono text-[13px] text-[var(--text-2)]">
                  行数 {diff.summary.old_row_count} → {diff.summary.new_row_count}
                  {diff.summary.col_changed.length > 0 && <span className="ml-2 text-[var(--text-warn)]">列变化：{diff.summary.col_changed.join('、')}</span>}
                </span>
              )}
              <span className="text-[11px] text-[var(--text-3)]">
                运行 #{diff.against_id} → #{diff.run_id}（{diff.summary.old_row_count} 行 → {diff.summary.new_row_count} 行）
                {diff.summary.full && (
                  <span className="ml-1.5">· {diff.summary.key ? `按主键 ${diff.summary.key} 配对` : '按整行值配对（无唯一键）'}</span>
                )}
              </span>
            </div>
            {diff.note && <div className="rounded-md border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-3 py-2 text-xs text-[var(--text-warn)]">{diff.note}</div>}
            {/* 图例 + 显示选项 */}
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3 text-[10px] text-[var(--text-3)]">
                <span className="flex items-center gap-1"><i className="inline-block h-2.5 w-2.5 rounded-[2px] bg-[var(--ok)]/30" />新增</span>
                <span className="flex items-center gap-1"><i className="inline-block h-2.5 w-2.5 rounded-[2px] bg-[var(--danger)]/30" />删除</span>
                <span className="flex items-center gap-1"><i className="inline-block h-2.5 w-2.5 rounded-[2px] bg-[var(--warn)]/30" />修改（旧值 → 新值）</span>
              </div>
              <label className="flex cursor-pointer items-center gap-2 text-[11px] text-[var(--text-2)]">
                仅显示变化行
                <Toggle checked={onlyChanged} onChange={onToggleOnlyChanged} />
              </label>
            </div>
            {/* 差异表 */}
            {diff.rows.length === 0 && diff.summary.full && (
              <div className="rounded-md border border-dashed border-[var(--border)] p-6 text-center text-xs text-[var(--text-3)]">
                两次运行结果完全一致，没有差异行。
              </div>
            )}
            {diff.summary.columns.length === 0 && diff.summary.full && diff.rows.length === 0 && (
              <div className="rounded-md border border-dashed border-[var(--border)] p-6 text-center text-xs text-[var(--text-3)]">
                两次运行结果均为空（0 行），无差异。
              </div>
            )}
            {diff.summary.columns.length > 0 && (
              <div className="max-h-[46vh] overflow-auto rounded-md border border-[var(--border)]">
                <table className="w-full text-left text-xs">
                  <thead className="sticky top-0 z-10">
                    <tr className="border-b border-[var(--border)] bg-[var(--bg2)] text-[10px] uppercase tracking-wider text-[var(--text-3)]">
                      <th className="w-16 px-3 py-2 font-medium">变化</th>
                      {diff.summary.columns.map((c) => (
                        <th key={c} className="whitespace-nowrap px-3 py-2 font-mono font-medium">
                          {c}
                          {diff.summary.col_changed.includes(c) && <span className="ml-1 text-[var(--text-warn)]">*</span>}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {diff.rows
                      .filter((row) => !onlyChanged || row.state !== 'unchanged')
                      .map((row, i) => (
                        <tr
                          key={i}
                          className={`border-b border-[var(--border)] last:border-0 ${
                            row.state === 'added'
                              ? 'bg-[var(--ok)]/10'
                              : row.state === 'removed'
                                ? 'bg-[var(--danger)]/10'
                                : row.state === 'modified'
                                  ? 'bg-[var(--warn)]/10'
                                  : 'opacity-45'
                          }`}
                        >
                          <td className="px-3 py-1.5">
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                                row.state === 'added'
                                  ? 'bg-[var(--ok)]/20 text-[var(--text-ok)]'
                                  : row.state === 'removed'
                                    ? 'bg-[var(--danger)]/20 text-[var(--text-danger)]'
                                    : row.state === 'modified'
                                      ? 'bg-[var(--warn)]/20 text-[var(--text-warn)]'
                                      : 'bg-[var(--bg2)] text-[var(--text-3)]'
                              }`}
                            >
                              {row.state === 'added' ? '新增' : row.state === 'removed' ? '删除' : row.state === 'modified' ? '修改' : '未变'}
                            </span>
                          </td>
                          {diff.summary.columns.map((c) => (
                            <td key={c} className="max-w-[240px] truncate px-3 py-1.5 font-mono text-[11px]" title={cellTitle(row, c)}>
                              {row.state === 'modified' ? (
                                <>
                                  <span className="text-[var(--text-danger)] line-through">{fmtCell(row.old?.[c])}</span>
                                  <span className="mx-1 text-[var(--text-2)]">→</span>
                                  <span className="text-[var(--text-warn)]">{fmtCell(row.new?.[c])}</span>
                                </>
                              ) : (
                                fmtCell(row.state === 'removed' ? row.old?.[c] : row.new?.[c])
                              )}
                            </td>
                          ))}
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </div>
    </Modal>
  )
}

/* ---------- 分页（现代化：页码按钮 + 省略号） ---------- */
const PAGE_BTN =
  'rounded-md border border-[var(--border)] bg-[var(--bg2)] px-2.5 py-1 text-[11px] text-[var(--text-2)] transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg3)] hover:text-[var(--text)] disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:border-[var(--border)] disabled:hover:bg-[var(--bg2)] disabled:hover:text-[var(--text-2)]'

function Pager({ page, totalPages, onPage }: { page: number; totalPages: number; onPage: (p: number) => void }) {
  if (totalPages <= 1) return null
  const pages: (number | '…')[] = []
  if (totalPages <= 7) {
    for (let i = 1; i <= totalPages; i++) pages.push(i)
  } else {
    pages.push(1)
    if (page > 3) pages.push('…')
    for (let i = Math.max(2, page - 1); i <= Math.min(totalPages - 1, page + 1); i++) pages.push(i)
    if (page < totalPages - 2) pages.push('…')
    pages.push(totalPages)
  }
  return (
    <div className="flex items-center gap-1">
      <button className={PAGE_BTN} disabled={page <= 1} onClick={() => onPage(page - 1)}>
        ‹ 上一页
      </button>
      {pages.map((p, i) =>
        p === '…' ? (
          <span key={`e${i}`} className="px-1 text-[11px] text-[var(--text-3)]">
            …
          </span>
        ) : (
          <button
            key={p}
            onClick={() => onPage(p)}
            className={`${PAGE_BTN} ${p === page ? '!border-[var(--accent)] !bg-[var(--accent)] !text-white' : ''}`}
          >
            {p}
          </button>
        )
      )}
      <button className={PAGE_BTN} disabled={page >= totalPages} onClick={() => onPage(page + 1)}>
        下一页 ›
      </button>
    </div>
  )
}

/* ================= M2 手机形态：运行卡列表（状态徽章+流程名+来源+耗时+时间；点卡开详情抽屉） ================= */
function RunCard({ r, flowName, checked, onOpen, onCheck }: { r: FlowRun; flowName?: string; checked: boolean; onOpen: () => void; onCheck: () => void }) {
  const rerunnable = isRerunnable(r)
  return (
    <div
      role="button"
      tabIndex={0}
      aria-label={`运行 #${r.id} ${STATUS_LABEL[r.status] ?? r.status}，查看详情`}
      onClick={onOpen}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') onOpen()
      }}
      data-testid="run-card"
      className={`card card-hover relative flex cursor-pointer flex-col gap-1.5 rounded-[14px] p-3 pl-[18px] active:scale-[0.99] ${
        checked ? 'ring-2 ring-(--accent)' : ''
      }`}
    >
      {/* 左侧状态色条（沿用现有 token 色） */}
      <span
        aria-hidden
        className={`absolute inset-y-2 left-0 w-[5px] rounded-full ${
          r.status === 'ok'
            ? 'bg-[var(--ok)]'
            : r.status === 'error'
              ? 'bg-[var(--danger)]'
              : r.status === 'rate_limited'
                ? 'bg-[var(--warn)]'
                : r.status === 'running'
                  ? 'bg-[var(--info)]'
                  : 'bg-[var(--border-strong)]'
        }`}
      />
      <div className="flex items-center justify-between gap-2">
        <span className="flex min-w-0 items-center gap-2">
          {checked && (
            <span
              role="checkbox"
              aria-checked
              aria-label={`已选运行 #${r.id}`}
              onClick={(e) => {
                e.stopPropagation()
                onCheck()
              }}
              className="flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-[6px] border border-[var(--accent)] bg-[var(--accent)] shadow-[0_0_8px_color-mix(in_srgb,var(--accent)_40%,transparent)]"
              data-testid={`run-check-${r.id}`}
            >
              <svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="white" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                <path d="M3 8.5l3.2 3.2L13 4.5" />
              </svg>
            </span>
          )}
          <span className="min-w-0 truncate text-[14px] font-semibold text-[var(--text)]">
            {flowName ?? (r.flow_id ? `#${r.flow_id}` : '未知流程')}
          </span>
        </span>
        <StatusBadge status={r.status} />
      </div>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-[var(--text-3)]">
        <span className={`badge ${SOURCE_BADGE[r.source] ?? ''}`}>{SOURCE_LABEL[r.source] ?? r.source}</span>
        <span className="tnum">{fmtMs(r.duration_ms)}</span>
        <span className="tnum">{r.row_count != null ? `${r.row_count} 行` : ''}</span>
      </div>
      {rerunnable && r.error && (
        <div
          className="line-clamp-2 break-all font-mono text-[11px] text-[var(--text-danger)]"
          title={r.error}
          data-testid={`run57e-error-${r.id}`}
        >
          {errorFirstLine(r)}
        </div>
      )}
      <div className="mt-0.5 flex items-center justify-between gap-2 border-t border-[var(--border)] pt-1.5 text-[11px] text-[var(--text-3)]">
        <span className="tnum font-mono">{fmtTime(r.created_at)}</span>
        <span className="flex items-center gap-1 text-[var(--text-3)]">
          详情
          <svg width="10" height="10" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
            <path d="m6 3 5 5-5 5" />
          </svg>
        </span>
      </div>
    </div>
  )
}

export default function MonitorPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  /* M2：手机形态分叉（渲染层 only，数据/筛选/排序/分页逻辑完全共享） */
  const isMobile = useIsMobile()
  // F6：统计窗口 —— 预设 7/30 天，或自定义日期区间（应用后换算成 days 白名单值）
  const [rangeMode, setRangeMode] = useState<'7' | '30' | 'custom'>('7')
  const [windowDays, setWindowDays] = useState(7)
  const [customStart, setCustomStart] = useState('')
  const [customEnd, setCustomEnd] = useState('')
  const [data, setData] = useState<StatsOverview | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)

  // J4：运行趋势 —— 独立 7/30 天迷你窗口（与统计窗口解耦），ref 保证 loadTrend 稳定可被 SSE 刷新复用
  const [trendDays, setTrendDays] = useState<'7' | '30'>('7')
  const [trend, setTrend] = useState<StatsTrendItem[] | null>(null)
  const trendDaysRef = useRef<'7' | '30'>('7')
  useEffect(() => {
    trendDaysRef.current = trendDays
  }, [trendDays])
  const loadTrend = useCallback(async () => {
    try {
      const t = await statsApi.trend(Number(trendDaysRef.current))
      setTrend(t)
    } catch {
      // 趋势卡片拉取失败不影响主统计，保留上次数据
    }
  }, [])
  useEffect(() => {
    loadTrend()
  }, [loadTrend, trendDays])

  // Run29-B：失败原因 Top —— 独立 7/30 天窗口（与趋势卡同款），SSE 刷新复用 ref 保持 loadErrorTop 稳定
  const [errTopDays, setErrTopDays] = useState<'7' | '30'>('7')
  const [errTop, setErrTop] = useState<StatsErrorItem[] | null>(null)
  const errTopDaysRef = useRef<'7' | '30'>('7')
  useEffect(() => {
    errTopDaysRef.current = errTopDays
  }, [errTopDays])
  const loadErrorTop = useCallback(async () => {
    try {
      setErrTop(await statsApi.errors(Number(errTopDaysRef.current), 10))
    } catch {
      // 失败原因拉取失败不影响主统计，保留上次数据
    }
  }, [])
  useEffect(() => {
    loadErrorTop()
  }, [loadErrorTop, errTopDays])

  // Run57-B：节点失败分布 —— 独立 7/30 天窗口（与趋势卡/失败原因卡同款），SSE 刷新复用 ref 保持 loadNodeFailures 稳定
  const [nodeFailDays, setNodeFailDays] = useState<'7' | '30'>('7')
  const [nodeFailures, setNodeFailures] = useState<StatsNodeFailureItem[] | null>(null)
  const nodeFailDaysRef = useRef<'7' | '30'>('7')
  useEffect(() => {
    nodeFailDaysRef.current = nodeFailDays
  }, [nodeFailDays])
  const loadNodeFailures = useCallback(async () => {
    try {
      setNodeFailures(await statsApi.nodeFailures(Number(nodeFailDaysRef.current)))
    } catch {
      // 节点失败分布拉取失败不影响主统计，保留上次数据
    }
  }, [])
  useEffect(() => {
    loadNodeFailures()
  }, [loadNodeFailures, nodeFailDays])

  // Run59-E：耗时分布 —— 独立 7/30 天窗口（与趋势卡/失败原因卡/节点失败卡同款），
  // SSE 刷新复用 ref 保持 loadDurationDist 稳定
  const [durationDistDays, setDurationDistDays] = useState<'7' | '30'>('7')
  const [durationDist, setDurationDist] = useState<{ total: number; buckets: DurationBucket[] } | null>(null)
  const durationDistDaysRef = useRef<'7' | '30'>('7')
  useEffect(() => {
    durationDistDaysRef.current = durationDistDays
  }, [durationDistDays])
  const loadDurationDist = useCallback(async () => {
    try {
      setDurationDist(await statsApi.durationDistribution(Number(durationDistDaysRef.current)))
    } catch {
      // 耗时分布拉取失败不影响主统计，保留上次数据
    }
  }, [])
  useEffect(() => {
    loadDurationDist()
  }, [loadDurationDist, durationDistDays])

  // 运行历史表格
  const [runs, setRuns] = useState<FlowRun[] | null>(null)
  const [runsTotal, setRunsTotal] = useState(0)
  const [runsLoading, setRunsLoading] = useState(false)
  const [runsError, setRunsError] = useState('')
  // Run40-B：AI 可用性探测（false=未配置隐藏「AI 优化建议」入口，对齐 generate-flow 501 处理）
  const [aiEnabled, setAiEnabled] = useState<boolean | null>(null)
  useEffect(() => {
    let alive = true
    aiApi
      .status()
      .then((s) => alive && setAiEnabled(s.enabled))
      .catch(() => alive && setAiEnabled(null))
    return () => {
      alive = false
    }
  }, [])
  // Run40-B：AI 调优弹窗目标（flow_id + 可选版本过滤 + 流程名展示）
  const [optimizeTarget, setOptimizeTarget] = useState<{
    flow_id: number
    version?: string
    flow_name?: string
  } | null>(null)
  const [flows, setFlows] = useState<{ id: number; name: string }[]>([])
  // Run51-C：API Key 筛选——选项来自本人 Key 列表（name + id），空列表时隐藏控件
  const [keys, setKeys] = useState<{ id: number; name: string }[]>([])
  const [keyFilter, setKeyFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [sourceFilter, setSourceFilter] = useState('')
  const [flowFilter, setFlowFilter] = useState('')
  // Run58-D：节点钻取过滤——「节点失败分布」行「查看失败运行」→ 预置 node_label。
  // 本过滤作用在「列表数据源」层（loadRuns 传 node_label 给后端），不在 filteredRuns
  // 前端筛选项里——列表行不含 node_outputs 无法前端匹配，复用后端 list_runs?
  // node_label（status∈error/rate_limited 且该节点失败）。ref 双份保持 loadRuns
  // 稳定（SSE 刷新复用不重建），配合 changeNodeDrill 显式重拉。
  const [nodeDrill, setNodeDrillState] = useState('')
  const nodeDrillRef = useRef('')
  useEffect(() => {
    nodeDrillRef.current = nodeDrill
  }, [nodeDrill])
  /** 切入当节点：设 state+ref 并显式重拉列表（数据源层过滤）；URL ?node= 同步。 */
  const changeNodeDrill = (v: string) => {
    nodeDrillRef.current = v
    setNodeDrillState(v)
    loadRuns()
    if (v !== focusNode) {
      const sp = new URLSearchParams(searchParams)
      if (v) sp.set('node', v)
      else sp.delete('node')
      setSearchParams(sp, { replace: true })
    }
  }
  // Run28-E：关键词——error 文本 / 流程名模糊匹配（300ms 防抖、即时输入回显，
  // 过滤用防抖值；交互同 DataSourcesPage 名称搜索）
  const [keyword, setKeyword] = useState('')
  const [debouncedKeyword, setDebouncedKeyword] = useState('')
  useEffect(() => {
    const t = setTimeout(() => setDebouncedKeyword(keyword), 300)
    return () => clearTimeout(t)
  }, [keyword])

  // Run29-B：点击失败原因行 → 关键词框设为该错误摘要（前 40 字符）并滚动到列表区；再点取消。
  // 联动选中态以完整 error 文本为键；关键词被手动修改（与摘要不一致）即视为用户接管，取消高亮。
  const [activeErrFilter, setActiveErrFilter] = useState<string | null>(null)
  const toggleErrorFilter = useCallback(
    (e: StatsErrorItem) => {
      const kw = e.error.slice(0, 40)
      if (activeErrFilter === e.error) {
        setActiveErrFilter(null)
        setKeyword('')
      } else {
        setActiveErrFilter(e.error)
        setKeyword(kw)
        // 滚动到运行历史筛选区（关键词输入框处，等效用户手动输入）
        document.querySelector('[data-testid="run28e-keyword"]')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
      }
    },
    [activeErrFilter]
  )
  useEffect(() => {
    if (activeErrFilter && keyword !== activeErrFilter.slice(0, 40)) {
      setActiveErrFilter(null)
    }
  }, [keyword, activeErrFilter])
  const [page, setPage] = useState(1)
  // Run20-F：运行历史表头排序（默认时间倒序=现状；随组件挂载重置，不持久化）
  const [sortKey, setSortKey] = useState<SortKey>('time')
  const [sortDir, setSortDir] = useState<SortDir>('desc')
  const toggleSort = useCallback(
    (col: SortKey) => {
      if (col === sortKey) {
        setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
      } else {
        setSortKey(col)
        setSortDir(col === 'time' ? 'desc' : 'asc')
      }
    },
    [sortKey],
  )
  const PAGE_SIZE = 20

  // 运行详情 / 对比弹窗
  const [detail, setDetail] = useState<FlowRun | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')
  const [diffFor, setDiffFor] = useState<FlowRun | null>(null)
  const [diff, setDiff] = useState<RunDiff | null>(null)
  const [diffError, setDiffError] = useState('')
  const [diffLoading, setDiffLoading] = useState(false)
  const [diffOnlyChanged, setDiffOnlyChanged] = useState(true)

  // H1：单条删除 / 批量清理运行历史
  const [deletingRun, setDeletingRun] = useState<FlowRun | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [cleanupOpen, setCleanupOpen] = useState(false)
  const [cleanupKeep, setCleanupKeep] = useState('100')
  const [cleanupBefore, setCleanupBefore] = useState('')
  const [cleanupStep, setCleanupStep] = useState<'form' | 'confirm'>('form')
  const [cleaning, setCleaning] = useState(false)

  // L2：取消运行中的执行（确认弹窗 → POST cancel → SSE/轮询刷新）
  const [cancellingRun, setCancellingRun] = useState<FlowRun | null>(null)
  const [cancelling, setCancelling] = useState(false)

  // X1：运行行「重跑」（复用入参快照 + 当时版本 DSL）；Run28-C 起点击弹「重跑 #id」参数编辑弹窗
  const [rerunningId, setRerunningId] = useState<number | null>(null)
  // Run28-C：重跑参数编辑弹窗状态——目标行 / JSON 原文 / 该行原快照对象（判「未修改」用） / 详情加载中
  const [rerunTarget, setRerunTarget] = useState<FlowRun | null>(null)
  const [rerunParamsText, setRerunParamsText] = useState('')
  const [rerunOriginalParams, setRerunOriginalParams] = useState<Record<string, any> | null>(null)
  const [rerunParamsLoading, setRerunParamsLoading] = useState(false)

  // Run21-E：批量重跑失败运行（当前页多选；仅 error/rate_limited 可重跑，其余行 checkbox 禁用）
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const [batchRerunning, setBatchRerunning] = useState(false)
  const [batchRerunProgress, setBatchRerunProgress] = useState<{ done: number; total: number } | null>(null)

  // Run27-B：批量删除——确认弹窗列出影响面（选中行快照），执行后按 {deleted, skipped} 精确反馈
  const [batchDeleteTargets, setBatchDeleteTargets] = useState<FlowRun[] | null>(null)
  const [batchDeleting, setBatchDeleting] = useState(false)
  // Run27-B：条件清理（筛选后「清理筛选结果」）——仅 status 筛选生效时出现
  const [filterClearing, setFilterClearing] = useState(false)
  const [filterClearOpen, setFilterClearOpen] = useState(false)

  // S2：最近运行列表（全部来源，点行进详情抽屉）
  const [recent, setRecent] = useState<FlowRun[] | null>(null)
  const [recentError, setRecentError] = useState('')
  const [runDetail, setRunDetail] = useState<FlowRun | null>(null)
  const [runDetailLoading, setRunDetailLoading] = useState(false)
  const [runDetailError, setRunDetailError] = useState('')
  // Run44-A：openRunDetail 请求序号防竞态（与 SchedulesPage 同款模式）——
  // 加载中 Esc/遮罩关闭或快速改开另一条运行后，旧响应落地时序号已变则丢弃，
  // 杜绝「关闭后响应落地重开抽屉 / 旧响应覆盖新内容」。
  const runDetailReqRef = useRef(0)

  // 从 /monitor?flow_id=N 进入时聚焦该流程（来自定时任务「最近运行」弹窗的「查看运行趋势」）
  const focusFlowId = useMemo(() => {
    const v = searchParams.get('flow_id')
    const n = v ? Number(v) : NaN
    return Number.isFinite(n) && n > 0 ? n : undefined
  }, [searchParams])

  // M2：来源过滤参数（WebhookDialog「查看调用记录」携带 source=webhook，与 flow_id 组合直达）
  const focusSource = useMemo(() => {
    const v = searchParams.get('source')
    return v && ['open', 'debug', 'schedule', 'webhook'].includes(v) ? v : ''
  }, [searchParams])

  // Run28-A：状态过滤参数（工作台「今日失败运行」卡片携带 status=error 直达失败筛选）
  const focusStatus = useMemo(() => {
    const v = searchParams.get('status')
    return v && ['ok', 'error', 'rate_limited', 'running', 'cancelled'].includes(v) ? v : ''
  }, [searchParams])

  // Run58-D：节点钻取参数（「节点失败分布」行「查看失败运行」→ ?node=label 直达该节点
  // 失败运行，与 flowFilter/source/status 同款 URL 联动：URL 预置优先，手动清除后清 URL）。
  const focusNode = useMemo(() => {
    const v = searchParams.get('node')
    return v && v.length <= 128 ? v : ''
  }, [searchParams])

  // URL 参数预置筛选状态（URL 优先）；用户在 Select 手动调整后以手动值为准（见 changeFlowFilter/changeSourceFilter）
  useEffect(() => {
    if (focusFlowId) setFlowFilter(String(focusFlowId))
  }, [focusFlowId])
  useEffect(() => {
    if (focusSource) setSourceFilter(focusSource)
  }, [focusSource])
  useEffect(() => {
    if (focusStatus) setStatusFilter(focusStatus)
  }, [focusStatus])
  // Run58-D：?node= 预置节点过滤（本卡过滤在「列表数据源」层：changeNodeDrill 同步
  // ref + state + 显式重拉 + URL；URL 预置时 v===focusNode 跳过 URL 写入保留原地址）
  useEffect(() => {
    if (focusNode) changeNodeDrill(focusNode)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusNode])

  /** 手动改流程筛选：状态为准并清除 URL 里的 flow_id，避免 banner 与筛选不一致 */
  const changeFlowFilter = (v: string) => {
    setFlowFilter(v)
    if (v !== String(focusFlowId ?? '')) {
      const sp = new URLSearchParams(searchParams)
      sp.delete('flow_id')
      setSearchParams(sp, { replace: true })
    }
  }

  /** Run28-A：手动改状态筛选同样清除 URL 里的 status（与 flow_id/source 同口径） */
  const changeStatusFilter = (v: string) => {
    setStatusFilter(v)
    if (v !== focusStatus) {
      const sp = new URLSearchParams(searchParams)
      sp.delete('status')
      setSearchParams(sp, { replace: true })
    }
  }

  /** 手动改来源筛选：同上，清除 URL 里的 source */
  const changeSourceFilter = (v: string) => {
    setSourceFilter(v)
    if (v !== focusSource) {
      const sp = new URLSearchParams(searchParams)
      sp.delete('source')
      setSearchParams(sp, { replace: true })
    }
  }

  /** Run51-C：手动改 Key 筛选——纯本地状态（无 URL 参数），与 status/source/flow 叠加 AND */
  const changeKeyFilter = (v: string) => {
    setKeyFilter(v)
  }

  const loadRuns = useCallback(async () => {
    setRunsLoading(true)
    setRunsError('')
    try {
      // Run58-D：节点钻取激活时传 node_label（数据源层过滤——列表前端过滤无法匹配
      // node_outputs，故复用后端 list_runs node_label 参数；无 node 过滤时行为不变）
      const r = await runsApi.list({ limit: 500, nodeLabel: nodeDrillRef.current || undefined })
      setRuns(r.items)
      setRunsTotal(r.total ?? r.items.length)
    } catch (e: any) {
      setRunsError(e.message || '加载失败')
    } finally {
      setRunsLoading(false)
    }
  }, [])

  const load = useCallback(async () => {
    try {
      setError('')
      setRecentError('')
      const [d, runs] = await Promise.all([statsApi.overview(windowDays), runsApi.list({ limit: 20 })])
      setData(d)
      setRecent(runs.items ?? [])
    } catch (e: any) {
      // F6：非法 days 后端 422 → 明确提示（正常路径已被前端校验拦截，此为兜底）
      setError(e?.status === 422 ? '统计窗口参数不合法：仅支持 1 / 7 / 14 / 30 / 90 天，请调整日期范围。' : e.message)
    } finally {
      setLoading(false)
    }
  }, [windowDays])

  /** W5：导出当前筛选窗口（近 7/30 天或自定义）的运行记录为 CSV。循环拉全量，上限 10000 条。 */
  const [exporting, setExporting] = useState(false)
  const exportCsv = useCallback(async () => {
    if (exporting) return
    setExporting(true)
    try {
      const rows: FlowRun[] = []
      let offset = 0
      for (;;) {
        const page = await runsApi.list({ limit: EXPORT_PAGE, offset, days: windowDays })
        const items = (page.items ?? []) as FlowRun[]
        rows.push(...items)
        if (items.length < EXPORT_PAGE || rows.length >= EXPORT_MAX_ROWS) break
        offset += EXPORT_PAGE
      }
      if (rows.length === 0) {
        toast.info('无数据可导出')
        return
      }
      const truncated = rows.length > EXPORT_MAX_ROWS
      const csv = buildCsv(rows.slice(0, EXPORT_MAX_ROWS))
      const now = new Date()
      const filename = `runs_${now.getFullYear()}${pad2(now.getMonth() + 1)}${pad2(now.getDate())}_${pad2(now.getHours())}${pad2(now.getMinutes())}.csv`
      const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
      toast.success(`已导出 ${Math.min(rows.length, EXPORT_MAX_ROWS)} 条运行记录`)
      if (truncated) toast.info('仅导出前 10000 条')
    } catch (err: any) {
      toast.error(`导出失败：${err.message}`)
    } finally {
      setExporting(false)
    }
  }, [windowDays, exporting])

  /** F6：切换窗口 —— 预设直接改天数；自定义首次进入预填「近 7 天」日期便于微调。 */
  const handleRangeChange = useCallback(
    (v: '7' | '30' | 'custom') => {
      setRangeMode(v)
      if (v === '7') setWindowDays(7)
      else if (v === '30') setWindowDays(30)
      else if (!customStart || !customEnd) {
        const end = new Date()
        const start = new Date()
        start.setDate(start.getDate() - 6)
        setCustomStart(toDateInput(start))
        setCustomEnd(toDateInput(end))
      }
    },
    [customStart, customEnd]
  )

  /** F6：应用自定义日期区间 → 换算成 days 白名单值（1/7/14/30/90，上限 90 天）。 */
  const applyCustom = useCallback(() => {
    if (!customStart || !customEnd) {
      toast.error('请先选择开始和结束日期')
      return
    }
    const s = new Date(`${customStart}T00:00:00`)
    const e = new Date(`${customEnd}T00:00:00`)
    if (Number.isNaN(s.getTime()) || Number.isNaN(e.getTime())) {
      toast.error('日期格式无效')
      return
    }
    if (e < s) {
      toast.error('结束日期不能早于开始日期')
      return
    }
    const n = Math.round((e.getTime() - s.getTime()) / 86400000) + 1
    if (n > 90) {
      toast.error(`自定义范围最多 90 天（当前 ${n} 天），请缩短日期区间`)
      return
    }
    if (!ALLOWED_DAYS.includes(n)) {
      toast.error(`仅支持 ${ALLOWED_DAYS.join(' / ')} 天窗口（当前 ${n} 天），请调整日期`)
      return
    }
    setWindowDays(n)
    toast.success(`已应用自定义范围 ${customStart} ~ ${customEnd}（${n} 天）`)
  }, [customStart, customEnd])

  // I1 SSE：运行完成/失败事件即时触发刷新（免 30s 轮询）；SSE 断开时降级轮询兜底
  const [sseLive, setSseLive] = useState(false)
  const refresh = useCallback(() => {
    load()
    loadRuns()
    loadTrend()
    loadErrorTop()
    loadNodeFailures()
    loadDurationDist()
  }, [load, loadRuns, loadTrend, loadErrorTop, loadNodeFailures, loadDurationDist])

  useEffect(() => {
    setLoading(true)
    load()
    loadRuns()
    const dispose = connectSse(
      (e) => {
        // L2：run.started（开始执行）/ run.cancelled（被取消）同样即时刷新
        if (
          e.type === 'run.completed' ||
          e.type === 'run.failed' ||
          e.type === 'run.started' ||
          e.type === 'run.cancelled'
        )
          refresh()
      },
      { onStatusChange: (s) => setSseLive(s === 'open') },
    )
    return dispose
  }, [load, loadRuns, refresh])

  // 降级轮询：仅 SSE 断开/重连中时每 30s 兜底刷新（连接正常时不启动，避免双刷）
  useEffect(() => {
    if (sseLive) return
    const t = setInterval(refresh, 30000)
    return () => clearInterval(t)
  }, [sseLive, refresh])

  // 流程名映射（运行历史表格展示用）
  useEffect(() => {
    flowApi
      .list()
      .then((f: any[]) => setFlows(f.map((x) => ({ id: x.id, name: x.name }))))
      .catch(() => {})
  }, [])

  // Run51-C：Key 列表（运行历史按 Key 筛选下拉选项；空列表 = 无 Key，控件隐藏）
  useEffect(() => {
    apiKeyApi
      .list()
      .then((ks) => setKeys(ks.map((k) => ({ id: k.id, name: k.name }))))
      .catch(() => {})
  }, [])

  /** S2：打开单次运行详情抽屉（先用列表摘要渲染，再拉完整快照） */
  const openRunDetail = useCallback(async (r: FlowRun) => {
    const reqId = ++runDetailReqRef.current
    setRunDetailLoading(true)
    setRunDetailError('')
    setRunDetail(r)
    try {
      const full = await runsApi.get(r.id)
      if (runDetailReqRef.current !== reqId) return // 已关闭/已被新请求取代：丢弃过期响应
      setRunDetail(full)
    } catch (e: any) {
      if (runDetailReqRef.current !== reqId) return
      setRunDetailError(e.message || '加载失败')
    } finally {
      if (runDetailReqRef.current === reqId) setRunDetailLoading(false)
    }
  }, [])

  const s = useMemo(() => data?.summary, [data])
  const navigate = useNavigate()
  const focusedFlow = useMemo(
    () => (focusFlowId && data ? data.top_flows.find((f) => f.flow_id === focusFlowId) : undefined),
    [focusFlowId, data]
  )

  // 统计窗口起点（与 stats overview 的 window_start 对齐，运行历史按此过滤）
  // window_start 是后端按 Asia/Shanghai 自然日算出的 naive 日期，前端按「本地日期
  // 零点」解析即与用户日历一致（此处非服务端时刻串，不走 parseServerTime）。
  const windowStartMs = useMemo(() => {
    if (!data?.window_start) return 0
    const d = new Date(`${data.window_start}T00:00:00`)
    return Number.isFinite(d.getTime()) ? d.getTime() : 0
  }, [data])

  const filteredRuns = useMemo(() => {
    if (!runs) return []
    // Run28-E：关键词——error 文本或流程名，大小写不敏感（与后端 q 参数口径一致；防抖值生效）
    const kw = debouncedKeyword.trim().toLowerCase()
    return runs.filter((r) => {
      if (kw && !(r.error || '').toLowerCase().includes(kw) && !(r.flow_name || '').toLowerCase().includes(kw)) return false
      if (statusFilter && r.status !== statusFilter) return false
      if (sourceFilter && r.source !== sourceFilter) return false
      if (flowFilter && String(r.flow_id) !== flowFilter) return false
      // Run51-C：api_key_id 非空即 Key 鉴权的 open 运行——选中某 Key 后仅保留该 Key 触发的调用
      if (keyFilter && r.api_key_id !== Number(keyFilter)) return false
      // r.created_at 为服务端 naive UTC 时刻串，须按 UTC 解析后再与本地零点比较
      if (windowStartMs && r.created_at) {
        const t = parseServerTime(r.created_at)
        if (t && t.getTime() < windowStartMs) return false
      }
      return true
    })
  }, [runs, debouncedKeyword, statusFilter, sourceFilter, flowFilter, keyFilter, windowStartMs])

  // Run20-F：排序作用于筛选后的全量数据，再分页（时间按 created_at、流程按名称、耗时/行数按数值）
  const sortedRuns = useMemo(() => {
    const arr = [...filteredRuns]
    const dir = sortDir === 'asc' ? 1 : -1
    arr.sort((a, b) => {
      let cmp = 0
      switch (sortKey) {
        case 'time': {
          const ta = parseServerTime(a.created_at)?.getTime() ?? 0
          const tb = parseServerTime(b.created_at)?.getTime() ?? 0
          cmp = ta - tb
          break
        }
        case 'flow': {
          const na = a.flow_name ?? ''
          const nb = b.flow_name ?? ''
          cmp = na.localeCompare(nb, 'zh') || (a.flow_id ?? 0) - (b.flow_id ?? 0)
          break
        }
        case 'duration':
          // Run31-C：NULL 恒排最后（不受方向影响），与后端 sort=duration_ms 兜底口径一致
          {
            const da = a.duration_ms
            const db = b.duration_ms
            const na = da == null
            const nb = db == null
            if (na || nb) return na && nb ? 0 : na ? 1 : -1
            cmp = da - db
          }
          break
        case 'rows':
          {
            const ra = a.row_count
            const rb = b.row_count
            const na = ra == null
            const nb = rb == null
            if (na || nb) return na && nb ? 0 : na ? 1 : -1
            cmp = ra - rb
          }
          break
      }
      return cmp * dir
    })
    return arr
  }, [filteredRuns, sortKey, sortDir])

  const totalPages = Math.max(1, Math.ceil(sortedRuns.length / PAGE_SIZE))
  const safePage = Math.min(page, totalPages)
  const pageItems = useMemo(() => sortedRuns.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE), [sortedRuns, safePage])

  // Run21-E：当前页多选（不做跨页记忆——翻页/改筛选/改排序即清空选中）
  const pageAllSelected = pageItems.length > 0 && selectedIds.size === pageItems.length
  const pageSomeSelected = selectedIds.size > 0 && !pageAllSelected
  const toggleSelectAll = () => setSelectedIds(pageAllSelected ? new Set() : new Set(pageItems.map((r) => r.id)))
  const toggleSelectOne = (id: number) =>
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  // 批量重跑按钮计数：仅统计选中的可重跑行（不可重跑行会在执行时跳过并 toast 说明原因）
  const rerunnableSelected = useMemo(
    () => pageItems.filter((r) => selectedIds.has(r.id) && isRerunnable(r)).length,
    [pageItems, selectedIds]
  )

  useEffect(() => {
    setSelectedIds(new Set())
  }, [page, statusFilter, sourceFilter, flowFilter, keyFilter, debouncedKeyword, windowDays, sortKey, sortDir])

  useEffect(() => {
    setPage(1)
  }, [statusFilter, sourceFilter, flowFilter, keyFilter, debouncedKeyword, windowDays, sortKey, sortDir])

  const flowNameMap = useMemo(() => new Map(flows.map((f) => [f.id, f.name])), [flows])

  // Run27-B：批量删除确认弹窗的影响面构成（按状态计数），随选中行快照派生
  const deleteBreakdown = useMemo(() => {
    const m = new Map<string, number>()
    for (const r of batchDeleteTargets ?? []) m.set(r.status, (m.get(r.status) ?? 0) + 1)
    return [...m.entries()].map(([s, n]) => `${STATUS_LABEL[s] ?? s} ${n}`).join(' · ')
  }, [batchDeleteTargets])

  const openDetail = async (r: FlowRun) => {
    setDetail(r)
    setDetailLoading(true)
    setDetailError('')
    try {
      const full = await runsApi.get(r.id)
      setDetail(full)
    } catch (e: any) {
      setDetailError(e.message || '加载失败')
    } finally {
      setDetailLoading(false)
    }
  }

  const openDiff = async (run: FlowRun) => {
    const prev = runs?.find((r) => r.id < run.id && r.has_snapshot)
    setDiffFor(run)
    setDiff(null)
    setDiffError('')
    setDiffLoading(true)
    if (!prev) {
      setDiffError('没有更早的、带有结果快照的运行可对比')
      setDiffLoading(false)
      return
    }
    try {
      const d = await runsApi.diff(run.id, prev.id)
      setDiff(d)
    } catch (e: any) {
      setDiffError(e.message || '对比失败')
    } finally {
      setDiffLoading(false)
    }
  }

  /** L2：取消运行（确认弹窗 → POST /api/runs/{id}/cancel → 刷新列表与统计） */
  const doCancelRun = useCallback(async () => {
    if (!cancellingRun || cancelling) return
    setCancelling(true)
    try {
      const res = await runsApi.cancel(cancellingRun.id)
      if (res.status === 'cancelled') {
        toast.success(`运行 #${cancellingRun.id} 已取消`)
      } else {
        toast.success(`已请求取消运行 #${cancellingRun.id}，引擎将在下一个检查点中止`)
      }
      setCancellingRun(null)
      loadRuns()
      load()
    } catch (e: any) {
      toast.error(e.status === 409 ? '该运行已结束，无法取消' : `取消失败：${e.message}`)
      setCancellingRun(null)
      loadRuns()
      load()
    } finally {
      setCancelling(false)
    }
  }, [cancellingRun, cancelling, loadRuns, load])

  // Run28-C：重跑弹窗派生——JSON 即时校验错误 / 与原文是否一致（决定按钮文案与是否传 params）
  const rerunJsonError = useMemo(() => validateRerunParamsJson(rerunParamsText), [rerunParamsText])
  const rerunJsonInvalid = rerunJsonError !== null
  const rerunUnchanged = useMemo(() => {
    if (rerunParamsLoading) return true
    const t = rerunParamsText.trim()
    if (!t) return true
    if (rerunOriginalParams === null) return false
    try {
      return JSON.stringify(JSON.parse(t)) === JSON.stringify(rerunOriginalParams)
    } catch {
      return false
    }
  }, [rerunParamsText, rerunOriginalParams, rerunParamsLoading])

  /** Run28-C：行内「重跑」→ 弹参数编辑弹窗（拉取该行详情预填 JSON 快照；无快照则空对象） */
  const openRerunDialog = useCallback(
    async (r: FlowRun) => {
      if (rerunningId !== null) return
      setRerunTarget(r)
      setRerunParamsText('{}')
      setRerunOriginalParams(null)
      setRerunParamsLoading(true)
      try {
        const full = await runsApi.get(r.id)
        const p = full.params && typeof full.params === 'object' ? full.params : {}
        setRerunOriginalParams(p)
        setRerunParamsText(JSON.stringify(p, null, 2))
      } catch {
        // 详情拉取失败（如已被并发删除）：空对象兜底，仍允许按原快照重跑
        setRerunOriginalParams({})
        setRerunParamsText('{}')
      } finally {
        setRerunParamsLoading(false)
      }
    },
    [rerunningId]
  )

  /** X1 + Run28-C：重跑执行——JSON 空/未修改 → 不传 params 走原快照逻辑；修改且合法 → 覆盖快照执行 */
  const doRerunConfirm = useCallback(async () => {
    if (!rerunTarget || rerunningId !== null || rerunJsonInvalid) return
    const t = rerunParamsText.trim()
    let params: Record<string, unknown> | undefined
    if (t && !rerunUnchanged) params = JSON.parse(t) as Record<string, unknown>
    setRerunningId(rerunTarget.id)
    try {
      const nr = await runsApi.rerun(rerunTarget.id, params)
      if (nr.status === 'ok') {
        toast.success(`重跑成功：新运行 #${nr.id}（${nr.row_count} 行）`)
      } else {
        toast.success(`重跑完成：新运行 #${nr.id} 状态「${STATUS_LABEL[nr.status] ?? nr.status}」`)
      }
      setRerunTarget(null)
      loadRuns()
      load()
    } catch (e: any) {
      toast.error(`重跑失败：${e.message || '网络错误'}`)
      loadRuns()
      load()
    } finally {
      setRerunningId(null)
    }
  }, [rerunTarget, rerunningId, rerunJsonInvalid, rerunParamsText, rerunUnchanged, loadRuns, load])

  /** Run21-E：批量重跑——逐条串行调用 rerun（防并发打爆），仅对可重跑行生效：
   *  不可重跑行自动跳过并在 toast 说明原因；进度反馈「重跑中 i/N」；结束刷新列表。 */
  const doBatchRerun = useCallback(async () => {
    if (batchRerunning) return
    const targets = pageItems.filter((r) => selectedIds.has(r.id))
    const rerunnable = targets.filter(isRerunnable)
    const skipped = targets.filter((r) => !isRerunnable(r))
    if (rerunnable.length === 0) {
      toast.info('所选行均不可重跑，未执行')
      return
    }
    setBatchRerunning(true)
    let ok = 0
    const errors: string[] = []
    for (let i = 0; i < rerunnable.length; i++) {
      setBatchRerunProgress({ done: i + 1, total: rerunnable.length })
      try {
        await runsApi.rerun(rerunnable[i].id)
        ok++
      } catch (e: any) {
        errors.push(`#${rerunnable[i].id} ${e.message || '网络错误'}`)
      }
    }
    setBatchRerunning(false)
    setBatchRerunProgress(null)
    setSelectedIds(new Set())
    loadRuns()
    load()
    if (ok > 0) toast.success(`重跑 ${ok} 条成功`)
    if (errors.length > 0) toast.error(`重跑失败 ${errors.length} 条：${errors[0]}`)
    if (skipped.length > 0) {
      const reasons = skipped.map((r) => `#${r.id}（${STATUS_LABEL[r.status] ?? r.status}）`).join('、')
      toast.info(`跳过 ${skipped.length} 条不可重跑：${reasons}`)
    }
  }, [batchRerunning, pageItems, selectedIds, loadRuns, load])

  /** Run27-B：批量删除选中运行（确认弹窗 → POST /api/runs/batch-delete → 按 {deleted, skipped} 精确反馈）。
   *  后端逐条校验归属：越权/不存在自动跳过；结束后清空选中并刷新列表与统计。 */
  const doBatchDelete = useCallback(async () => {
    if (!batchDeleteTargets || batchDeleteTargets.length === 0 || batchDeleting) return
    setBatchDeleting(true)
    try {
      const r = await runsApi.batchDelete({ ids: batchDeleteTargets.map((x) => x.id) })
      const skippedText = r.skipped.length ? `，${r.skipped.length} 条跳过（无权限或不存在）` : ''
      toast.success(`已删除 ${r.deleted} 条运行记录${skippedText}`)
      setBatchDeleteTargets(null)
      setSelectedIds(new Set())
      loadRuns()
      load()
      loadTrend()
    } catch (e: any) {
      toast.error(`批量删除失败：${e.message || '网络错误'}`)
    } finally {
      setBatchDeleting(false)
    }
  }, [batchDeleteTargets, batchDeleting, loadRuns, load, loadTrend])

  /** Run27-B：条件清理——按当前状态筛选删除全部历史（全量，不受本页/窗口限制），确认后执行 */
  const doFilterClear = useCallback(async () => {
    if (!statusFilter || filterClearing) return
    setFilterClearing(true)
    try {
      const r = await runsApi.batchDelete({ filter: { status: statusFilter } })
      toast.success(r.deleted > 0 ? `已清理 ${r.deleted} 条「${STATUS_LABEL[statusFilter] ?? statusFilter}」运行记录` : '没有符合筛选条件的运行记录')
      setFilterClearOpen(false)
      setSelectedIds(new Set())
      loadRuns()
      load()
      loadTrend()
    } catch (e: any) {
      toast.error(`清理失败：${e.message || '网络错误'}`)
    } finally {
      setFilterClearing(false)
    }
  }, [statusFilter, filterClearing, loadRuns, load, loadTrend])

  /** H1：删除单条运行记录（确认弹窗 → 调接口 → 刷新列表与统计） */
  const doDeleteRun = useCallback(async () => {
    if (!deletingRun || deleting) return
    setDeleting(true)
    try {
      await runsApi.remove(deletingRun.id)
      toast.success(`已删除运行记录 #${deletingRun.id}`)
      setDeletingRun(null)
      loadRuns()
      load()
      loadTrend()
    } catch (e: any) {
      toast.error(e.status === 403 ? '无权删除该运行记录' : `删除失败：${e.message}`)
    } finally {
      setDeleting(false)
    }
  }, [deletingRun, loadRuns, load, loadTrend])

  /** H1：批量清理运行历史——保留最近 N 条（可选早于某日期），二次确认后执行并展示删除数量 */
  const doCleanup = useCallback(async () => {
    const keep = cleanupKeep.trim() === '' ? 100 : Number(cleanupKeep)
    if (!Number.isInteger(keep) || keep < 0 || keep > 100000) {
      toast.error('保留条数需为 0 ~ 100000 的整数')
      return
    }
    setCleaning(true)
    try {
      const body: { keepRecent: number; before?: string } = { keepRecent: keep }
      if (cleanupBefore) body.before = new Date(`${cleanupBefore}T00:00:00`).toISOString()
      const { deleted } = await runsApi.cleanup(body)
      toast.success(deleted > 0 ? `已清理 ${deleted} 条运行记录` : '没有需要清理的运行记录')
      setCleanupOpen(false)
      setCleanupStep('form')
      loadRuns()
      load()
      loadTrend()
    } catch (e: any) {
      toast.error(`清理失败：${e.message}`)
    } finally {
      setCleaning(false)
    }
  }, [cleanupKeep, cleanupBefore, loadRuns, load, loadTrend])

  // D4：监控页无数据 → 引导去试运行
  if (data && s && s.runs === 0) {
    return (
      <div className="mx-auto max-w-6xl p-6">
        <div className="page-head">
          <div>
            <h1 className="text-lg font-bold text-[var(--text)]">运行监控</h1>
            <p className="mb-0 mt-0.5 text-xs text-[var(--text-3)]">
              聚合运行历史（开放端口 / 试运行 / 定时任务），按 Asia/Shanghai 自然日统计；每 30 秒自动刷新。
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button onClick={exportCsv} className="btn btn-ghost px-3" disabled={exporting || loading}>
              {exporting ? '导出中…' : '导出 CSV'}
            </button>
            <RangeSwitcher
              rangeMode={rangeMode}
              customStart={customStart}
              customEnd={customEnd}
              onRangeChange={handleRangeChange}
              onStartChange={setCustomStart}
              onEndChange={setCustomEnd}
              onApply={applyCustom}
            />
          </div>
        </div>
        <div className="mt-4">
          <EmptyState
            title="还没有运行记录"
            description="去「流程」页点「试运行」跑一次，或发布流程后调用开放端口，统计图表会实时出现在这里。"
            action={
              <button onClick={() => navigate('/flows')} className="btn btn-primary">
                去试运行
              </button>
            }
          />
        </div>
      </div>
    )
  }

  /* M2：桌面/手机共享主体（统计卡+图表卡+最近运行+历史列表）——两个页面外壳渲染同一份 */
  const monitorSharedBody = (
    <>
      {focusFlowId && (
        <div className="card mb-3 mt-3 flex flex-wrap items-center gap-2 border-[var(--accent)]/40 p-3 text-[12px]">
          <span className="font-medium text-[var(--text-info)]">正在查看流程 #{focusFlowId} 的运行趋势</span>
          {focusedFlow && <span className="text-[var(--text-2)]">· {focusedFlow.flow_name}</span>}
          <button
            onClick={() => {
              setSearchParams({})
              setFlowFilter('')
              setSourceFilter('')
              setKeyFilter('')
            }}
            className="ml-auto rounded-md border border-[var(--border)] bg-[var(--bg2)] px-2.5 py-1 text-[11px] text-[var(--text)]"
          >
            清除聚焦
          </button>
        </div>
      )}

      {error && (
        <div className="card mb-3 border-[var(--danger)]/40 p-3 text-[13px] text-[var(--text-danger)]">
          {error}
          <button className="float-right text-[11px] text-[var(--text-danger)]/60" onClick={() => setError('')}>
            关闭
          </button>
          <button className="float-right mr-3 rounded border border-[var(--danger)]/40 px-1.5 py-0.5 text-[11px]" onClick={load}>
            重试
          </button>
        </div>
      )}

      {data && s && (
        <>
          {/* 总览卡片 */}
            <div className="mt-4 flex flex-wrap gap-3">
              <StatCard
                label="总运行次数"
                target={s.runs}
                format={(v) => String(Math.round(v))}
                sub={`成功 ${s.success} · 失败 ${s.failed}`}
                icon={<IcActivity />}
                gradient="from-[#3b82f6]/30 to-[#1d4ed8]/10 text-[var(--text-info)]"
              />
              <StatCard
                label="成功率"
                target={s.success_rate * 100}
                decimals={1}
                format={(v) => `${v.toFixed(1)}%`}
                sub="成功次数 / 总运行"
                icon={<IcCheck />}
                gradient="from-[#22c55e]/30 to-[#16a34a]/10 text-[var(--text-ok)]"
                tone={s.success_rate >= 0.95 ? 'green' : s.success_rate >= 0.8 ? 'amber' : 'red'}
              />
              <StatCard
                label="平均耗时"
                target={s.avg_duration_ms}
                format={(v) => fmtMs(Math.round(v))}
                sub="窗口内全部运行均值"
                icon={<IcClock />}
                gradient="from-[#8b5cf6]/30 to-[#6d28d9]/10 text-[var(--text-violet)]"
                tone="blue"
              />
              <StatCard
                label="限流次数"
                target={s.rate_limited}
                format={(v) => String(Math.round(v))}
                sub="超出 API Key 每分钟配额"
                icon={<IcAlert />}
                gradient="from-[#f59e0b]/30 to-[#d97706]/10 text-[var(--text-warn)]"
                tone={s.rate_limited > 0 ? 'amber' : undefined}
              />
            </div>

            {/* J4：运行趋势（近 7/30 天 SVG 迷你柱状图，独立窗口；删除/清理运行后随刷新同步减少） */}
            {trend === null ? (
              <div className="card mt-4 p-4">
                <SkeletonBlock className="h-3.5 w-24" />
                <SkeletonBlock className="mt-4 h-36 w-full" />
              </div>
            ) : (
              <TrendCard days={trendDays} onDaysChange={setTrendDays} items={trend} />
            )}

            {/* Run29-B：失败原因 Top（error 文本分组聚合；点击行联动关键词筛选，再点取消） */}
            <ErrorTopCard
              days={errTopDays}
              onDaysChange={setErrTopDays}
              items={errTop}
              activeError={activeErrFilter}
              onToggle={toggleErrorFilter}
            />

            {/* Run57-B：节点失败分布（node_outputs 跨运行聚合 Top10；独立 7/30 天窗口，与趋势卡同款不联动）
                Run58-D：行内「查看失败运行」→ 预置 node_label 过滤直达失败运行列表 + 滚动定位 */}
            <NodeFailuresCard
              days={nodeFailDays}
              onDaysChange={setNodeFailDays}
              items={nodeFailures}
              onViewRuns={(label) => {
                changeNodeDrill(label)
                // 滚动到运行历史筛选区（提示条处；等效用户手动筛选后聚焦列表）
                document
                  .querySelector('[data-testid="run58d-node-banner"]')
                  ?.scrollIntoView({ behavior: 'smooth', block: 'center' })
              }}
            />

            {/* Run59-E：耗时分布（6 档耗时区间横向柱状图；独立 7/30 天窗口，与其余卡不联动；
                30s+ 档标红警示，柱内数字=次数+百分比） */}
            <DurationDistributionCard
              days={durationDistDays}
              onDaysChange={setDurationDistDays}
              data={durationDist}
            />

            <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
              {/* 按天运行量 */}
              <div className="card p-4">
                <div className="mb-3 flex items-center justify-between">
                  <div className="text-[13px] font-medium text-[var(--text)]">按天运行量</div>
                  <div className="flex items-center gap-3 text-[10px] text-[var(--text-3)]">
                    <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.ok }} />成功</span>
                    <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.fail }} />失败</span>
                    <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.limit }} />限流</span>
                  </div>
                </div>
                <DailyRunsChart daily={data.daily} />
              </div>

              {/* 按天平均耗时 */}
              <div className="card p-4">
                <div className="mb-3 text-[13px] font-medium text-[var(--text)]">按天平均耗时</div>
                <DailyDurationChart daily={data.daily} />
              </div>

              {/* Top 流程 */}
              <div className="card p-4">
                <div className="mb-3 flex items-center justify-between">
                  <div className="text-[13px] font-medium text-[var(--text)]">Top 流程（调用量 / 失败数）</div>
                  <div className="flex items-center gap-3 text-[10px] text-[var(--text-3)]">
                    <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.ok }} />成功</span>
                    <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.fail }} />失败</span>
                  </div>
                </div>
                <TopFlowsChart flows={data.top_flows} highlightId={focusFlowId} />
              </div>

              {/* Run58-E：来源分布——每来源次数 + 占比 + 状态混色（ok 绿/失败红/限流黄），
                  随 F6 统计窗口联动（数据来自 /overview sources，无独立端点）。 */}
              <div className="card p-4" data-testid="run58e-source-card">
                <div className="mb-3 flex items-center justify-between">
                  <div className="text-[13px] font-medium text-[var(--text)]">来源分布</div>
                  <div className="flex items-center gap-3 text-[10px] text-[var(--text-3)]">
                    <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.ok }} />成功</span>
                    <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.fail }} />失败</span>
                    <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.limit }} />限流</span>
                  </div>
                </div>
                <SourcesChart sources={data.sources} />
              </div>
            </div>

            {/* S2：最近运行（全部来源，点击行查看单次详情抽屉） */}
            <div className="card mt-4 p-4" data-testid="recent-runs">
              <div className="mb-3 flex items-center justify-between">
                <div className="text-[13px] font-medium text-[var(--text)]">最近运行（全部来源）</div>
                <div className="text-[10px] text-[var(--text-3)]">点击行查看脱敏参数 / 响应预览 / 耗时</div>
              </div>
              {recentError ? (
                <div className="rounded-md border border-[var(--danger)]/40 p-3 text-[12px] text-[var(--text-danger)]">
                  最近运行加载失败：{recentError}
                </div>
              ) : recent === null ? (
                <div className="space-y-2">
                  {[0, 1, 2].map((i) => (
                    <SkeletonBlock key={i} className="h-8 w-full" />
                  ))}
                </div>
              ) : recent.length === 0 ? (
                <div className="py-8 text-center text-[12px] text-[var(--text-3)]">暂无运行记录</div>
              ) : (
                <div className="overflow-x-auto rounded-md border border-[var(--border)]">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-[var(--border)] bg-[var(--bg2)] text-[10px] uppercase tracking-wider text-[var(--text-3)]">
                        <th className="px-3 py-2 font-medium">时间</th>
                        <th className="px-3 py-2 font-medium">流程</th>
                        <th className="px-3 py-2 font-medium">来源</th>
                        <th className="px-3 py-2 font-medium">状态</th>
                        <th className="px-3 py-2 font-medium">耗时</th>
                        <th className="px-3 py-2 font-medium">行数</th>
                        <th className="px-3 py-2 font-medium">参数</th>
                      </tr>
                    </thead>
                    <tbody>
                      {recent.map((r) => (
                        <tr
                          key={r.id}
                          className="cursor-pointer border-b border-[var(--border)] transition-colors last:border-0 hover:bg-[var(--bg2)]"
                          onClick={() => openRunDetail(r)}
                          title="点击查看运行详情（脱敏参数/响应预览/耗时）"
                        >
                          <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-[var(--text-2)]">
                            {fmtTime(r.created_at)}

                          </td>
                          <td className="max-w-[180px] truncate px-3 py-2 text-[var(--text)]" title={r.flow_name ?? `#${r.flow_id}`}>
                            {r.flow_name ?? (r.flow_id ? `#${r.flow_id}` : '—')}
                          </td>
                          <td className="px-3 py-2">
                            <span className={`badge ${r.source === 'debug' ? '' : r.source === 'schedule' ? 'badge-violet' : r.source === 'webhook' ? 'badge-amber' : 'badge-blue'}`}>
                              {SOURCE_LABEL[r.source] ?? r.source}
                            </span>
                          </td>
                          <td className="px-3 py-2">
                            {r.status === 'ok' && <span className="text-[var(--text-ok)]">成功</span>}
                            {r.status === 'error' && <span className="text-[var(--text-danger)]">失败</span>}
                            {r.status === 'rate_limited' && <span className="text-[var(--text-warn)]">限流</span>}
                            {/* L2：运行中 / 已取消状态（区别于失败） */}
                            {r.status === 'running' && <span className="text-[var(--text-info)]">运行中</span>}
                            {r.status === 'cancelled' && <span className="text-[#c4b5fd]">已取消</span>}
                          </td>
                          <td className="px-3 py-2 font-mono text-[11px] text-[var(--text-2)]">{fmtMs(r.duration_ms)}</td>
                          <td className="px-3 py-2 font-mono text-[11px] text-[var(--text-2)]">{r.row_count}</td>
                          <td className="max-w-[140px] truncate px-3 py-2 font-mono text-[11px] text-[var(--text-2)]" title={r.params_keys.join(', ')}>
                            {r.params_keys.join(', ') || '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            <div className="mt-3 text-right text-[10px] text-[var(--text-3)]">
              统计窗口：{data.window_start} ~ {data.window_end}
            </div>
          </>
      )}
      {/* 运行历史：筛选（状态/流程/时间）+ 表格 + 分页（M2：手机/桌面共享） */}
      {/* overflow-clip 而非 hidden：既裁圆角又不建立滚动容器，批量工具条 sticky 才能吸顶于页面滚动容器 */}
      <div className={`card mt-4 overflow-clip rounded-[14px] ${motionClasses.slideUp}`}>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-3">
          <div>
            <div className="text-[13px] font-medium text-[var(--text)]">运行历史</div>
            <div className="mt-0.5 text-[11px] text-[var(--text-3)]">
              共 {runsTotal} 条{runsTotal > 500 && ' · 仅展示最近 500 条'}，与上方统计窗口（{windowDays} 天）对齐
            </div>
          </div>
          {/* Run58-D：节点钻取提示条——「查看失败运行」切入后显示当前 node_label 过滤 + 清除按钮
              （清除 = 清 nodeDrill + 清 URL ?node= + 重拉全量；与 flowFilter/status 联动同口径） */}
          {nodeDrill && (
            <div
              data-testid="run58d-node-banner"
              className="flex items-center gap-2 rounded-md border border-[color-mix(in_srgb,var(--accent)_35%,transparent)] bg-[color-mix(in_srgb,var(--accent)_8%,var(--bg2))] px-3 py-1.5 text-[12px] text-[var(--text)]"
            >
              <span className="truncate" title={nodeDrill}>
                仅显示节点「<span className="font-medium text-[var(--accent)]">{nodeDrill}</span>」的失败运行
              </span>
              <button
                type="button"
                onClick={() => changeNodeDrill('')}
                data-testid="run58d-node-clear"
                className="shrink-0 rounded px-2 py-0.5 text-[11px] !text-[var(--danger)] transition-colors hover:bg-[var(--danger-soft)]"
              >
                清除
              </button>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <div className="w-28">
              <Select
                value={statusFilter}
                options={['', 'ok', 'error', 'rate_limited', 'running', 'cancelled']}
                optionLabels={{ '': '全部状态', ok: '成功', error: '失败', rate_limited: '限流', running: '运行中', cancelled: '已取消' }}
                onChange={(v) => changeStatusFilter(String(v))}
              />
            </div>
            <div className="w-32">
              <Select
                value={sourceFilter}
                options={['', 'open', 'debug', 'schedule', 'webhook']}
                optionLabels={{ '': '全部来源', open: '开放端口', debug: '试运行', schedule: '定时任务', webhook: 'Webhook' }}
                onChange={(v) => changeSourceFilter(String(v))}
              />
            </div>
            {/* Run51-C：API Key 筛选——选项来自本人 Key 列表（name + id），含「全部」默认；
                选中后仅展示该 Key 触发的 open 运行（api_key_id 非空即 Key 鉴权调用），
                与 status/source/flow 叠加 AND；无 Key 时隐藏控件 */}
            {keys.length > 0 && (
              <div className="w-40" data-testid="run51c-key-filter">
                <Select
                  value={keyFilter}
                  options={['', ...keys.map((k) => String(k.id))]}
                  optionLabels={{ '': '全部 Key', ...Object.fromEntries(keys.map((k) => [String(k.id), k.name])) }}
                  onChange={(v) => changeKeyFilter(String(v))}
                />
              </div>
            )}
            <div className="w-44">
              <Select
                value={flowFilter}
                options={['', ...flows.map((f) => String(f.id))]}
                optionLabels={{ '': '全部流程', ...Object.fromEntries(flows.map((f) => [String(f.id), f.name])) }}
                onChange={(v) => changeFlowFilter(String(v))}
              />
            </div>
            {/* Run28-E：关键词——error 文本 / 流程名模糊匹配（300ms 防抖即时应用，清空按钮恢复全量） */}
            <div className="relative">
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
                data-testid="run28e-keyword"
                className={`input w-44 pl-7 ${keyword ? 'pr-7' : ''}`}
                placeholder="关键词（错误信息/流程名）…"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
              />
              {keyword && (
                <button
                  type="button"
                  onClick={() => setKeyword('')}
                  title="清空关键词"
                  aria-label="清空关键词"
                  data-testid="run28e-keyword-clear"
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                >
                  <svg width="9" height="9" viewBox="0 0 9 9" fill="none">
                    <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                  </svg>
                </button>
              )}
            </div>
            {/* Run27-B：条件清理入口——状态筛选生效时出现（status=error 等），删除全部符合该状态的记录 */}
            {statusFilter && (
              <button
                onClick={() => setFilterClearOpen(true)}
                disabled={filterClearing}
                className="btn px-2.5 py-1 text-[11px] !border-[var(--danger)]/50 !text-[var(--danger)] hover:!bg-[var(--danger-soft)]"
                title={`删除全部「${STATUS_LABEL[statusFilter] ?? statusFilter}」状态的运行记录（全量历史，不受当前窗口/分页限制，不可恢复）`}
                data-testid="btn-clear-filter"
              >
                清理筛选结果
              </button>
            )}
          </div>
        </div>

        {/* Run21-E：批量工具条——选中 ≥1 条时出现（吸顶）；M2 手机形态不渲染（走浮底 BatchActionBar） */}
        {selectedIds.size > 0 && !isMobile && (
          <div
            data-testid="batch-toolbar"
            className="sticky top-0 z-10 flex flex-wrap items-center gap-2 border-b border-[color-mix(in_srgb,var(--accent)_30%,transparent)] bg-[color-mix(in_srgb,var(--accent)_7%,var(--bg2))] px-4 py-2.5"
          >
            <span className="text-[12px] text-[var(--text-2)]">
              已选 <span className="tnum font-medium text-[var(--accent)]">{selectedIds.size}</span> 条
              {rerunnableSelected < selectedIds.size && (
                <span className="ml-1.5 text-[11px] text-[var(--text-3)]">（可重跑 {rerunnableSelected} 条，其余自动跳过）</span>
              )}
            </span>
            <button
              onClick={doBatchRerun}
              disabled={batchRerunning || rerunnableSelected === 0}
              className="btn btn-primary px-2.5 py-1 text-[11px]"
              title="逐条串行重跑选中的失败运行（复用各自入参快照 + 当时版本 DSL）；不可重跑行自动跳过"
              data-testid="btn-batch-rerun"
            >
              {batchRerunning && batchRerunProgress ? `重跑中 ${batchRerunProgress.done}/${batchRerunProgress.total}` : `重跑 ${rerunnableSelected} 条`}
            </button>
            {/* Run27-B：批量删除——确认弹窗列出影响面（状态构成 + 明细列表），防误删 */}
            <button
              onClick={() => setBatchDeleteTargets(pageItems.filter((r) => selectedIds.has(r.id)))}
              disabled={batchDeleting}
              className="btn px-2.5 py-1 text-[11px] !border-[var(--danger)]/50 !text-[var(--danger)] hover:!bg-[var(--danger-soft)]"
              title="删除选中的运行记录（不可恢复，含结果快照 / 节点输出）"
              data-testid="btn-batch-delete"
            >
              {batchDeleting ? '删除中…' : `删除 ${selectedIds.size} 条`}
            </button>
            <button
              onClick={() => setSelectedIds(new Set())}
              disabled={batchRerunning || batchDeleting}
              className="btn btn-ghost ml-auto px-2.5 py-1 text-[11px]"
            >
              取消选择
            </button>
          </div>
        )}

        {runsLoading && !runs ? (
          <TableSkeleton rows={6} cols={8} />
        ) : runsError ? (
          <div className="p-4">
            <LoadError compact message={`运行历史加载失败：${runsError}`} onRetry={loadRuns} />
          </div>
        ) : filteredRuns.length === 0 ? (
          <div className="p-4">
            <EmptyState
              bare
              compact
              title="没有符合条件的运行记录"
              description={
                runs?.length
                  ? '试试放宽筛选条件，或切换到「近 30 天」窗口。'
                  : '窗口内还没有运行记录。去「流程」页试运行，或发布后调用开放端口，记录会出现在这里。'
              }
              action={
                runs?.length ? (
                  <button
                    onClick={() => {
                      setFlowFilter('')
                      setRangeMode('7')
                    }}
                    className="btn"
                  >
                    清除筛选
                  </button>
                ) : (
                  <button onClick={() => navigate('/flows')} className="btn btn-primary">
                    去试运行
                  </button>
                )
              }
            />
          </div>
        ) : (
          <>
          <div className="px-3 pb-3 pt-1 md:hidden" data-testid="runs-mobile-list">
            {pageItems.map((r) => (
              <RunCard
                key={r.id}
                r={r}
                flowName={r.flow_name || (r.flow_id ? flowNameMap.get(r.flow_id) : undefined)}
                checked={selectedIds.has(r.id)}
                onOpen={() => (selectedIds.size > 0 ? toggleSelectOne(r.id) : openRunDetail(r))}
                onCheck={() => toggleSelectOne(r.id)}
              />
            ))}
            <div className="mt-3 flex items-center justify-between gap-2 px-1">
              <span className="text-[11px] text-[var(--text-3)]">
                共 {filteredRuns.length} 条 · 第 {safePage} / {totalPages} 页
              </span>
              <Pager page={safePage} totalPages={totalPages} onPage={setPage} />
            </div>
          </div>
          <div className="hidden md:block">
            <div className="overflow-x-auto">
              <table className="tbl">
                <thead>
                  <tr>
                    <th className="w-10 px-3 py-2">
                      <RunCheck
                        checked={pageAllSelected}
                        partial={pageSomeSelected}
                        onChange={toggleSelectAll}
                        title={pageAllSelected ? '取消全选' : '全选本页'}
                      />
                    </th>
                    <SortHeader col="time" label="时间" sortKey={sortKey} sortDir={sortDir} onToggle={toggleSort} />
                    <SortHeader col="flow" label="流程" sortKey={sortKey} sortDir={sortDir} onToggle={toggleSort} />
                    <th className="px-3 py-2 font-medium">来源</th>
                    <th className="px-3 py-2 font-medium">版本</th>
                    <th className="px-3 py-2 font-medium">状态</th>
                    <th className="min-w-[140px] px-3 py-2 font-medium">失败原因</th>
                    <SortHeader col="duration" label="耗时" sortKey={sortKey} sortDir={sortDir} onToggle={toggleSort} alignRight />
                    <SortHeader col="rows" label="行数" sortKey={sortKey} sortDir={sortDir} onToggle={toggleSort} alignRight />
                    <th className="px-3 py-2 font-medium">参数</th>
                    <th className="px-3 py-2 text-right font-medium">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {pageItems.map((r) => (
                    <tr
                      key={r.id}
                      className={`cursor-pointer odd:bg-white/[0.02] ${selectedIds.size > 0 ? 'hover:bg-[var(--bg2)]' : ''}`}
                      onClick={() => (selectedIds.size > 0 ? toggleSelectOne(r.id) : openDetail(r))}
                      title={selectedIds.size > 0 ? '批量选择模式：点击行切换勾选' : '点击查看运行详情（入参/出参/节点耗时瀑布）'}
                    >
                      <td className="px-3 py-2">
                        <RunCheck
                          checked={selectedIds.has(r.id)}
                          highlight={isRerunnable(r)}
                          onChange={() => toggleSelectOne(r.id)}
                          title={
                            selectedIds.has(r.id)
                              ? `取消选择运行 #${r.id}（${STATUS_LABEL[r.status] ?? r.status}）`
                              : `选择运行 #${r.id}（${STATUS_LABEL[r.status] ?? r.status}${isRerunnable(r) ? '，可批量重跑' : ''}）`
                          }
                          testId={`run-check-${r.id}`}
                        />
                      </td>
                      <td className="whitespace-nowrap font-mono text-[11px]">{fmtTime(r.created_at)}</td>
                      <td className="max-w-[180px]">
                        <span className="truncate font-medium text-[var(--text)]">{flowNameMap.get(r.flow_id ?? -1) ?? `#${r.flow_id}`}</span>
                        {r.flow_id != null && <span className="ml-1 font-mono text-[10px] text-[var(--text-3)]">#{r.flow_id}</span>}
                      </td>
                      <td>
                        <span className={`badge ${SOURCE_BADGE[r.source] ?? ''}`}>{SOURCE_LABEL[r.source] ?? r.source}</span>
                      </td>
                      <td className="font-mono text-[11px]">{r.version || '—'}</td>
                      <td>
                        <StatusBadge status={r.status} />
                      </td>
                      <td className="max-w-[220px] min-w-[140px]">
                        {isRerunnable(r) && r.error ? (
                          <span
                            className="block truncate font-mono text-[11px] text-[var(--text-danger)]"
                            title={r.error}
                            data-testid={`run57e-error-${r.id}`}
                          >
                            {errorFirstLine(r)}
                          </span>
                        ) : (
                          <span className="text-[var(--text-3)]">—</span>
                        )}
                      </td>
                      <td className="tnum text-right font-mono text-[11px]">{fmtMs(r.duration_ms)}</td>
                      <td className="tnum text-right font-mono text-[11px]">{r.row_count}</td>
                      <td className="max-w-[140px] truncate font-mono text-[11px] text-[var(--text-3)]" title={r.params_keys.join(', ')}>
                        {r.params_keys.join(', ') || '—'}
                      </td>
                      <td className="whitespace-nowrap text-right">
                        <div className="flex items-center justify-end gap-1.5">
                          <button
                            onClick={(e) => {
                              e.stopPropagation()
                              openRerunDialog(r)
                            }}
                            disabled={rerunningId !== null}
                            title="重跑该运行：可先编辑入参（复用该运行存储的入参快照与当时版本 DSL；失败行红色强调）"
                            className={`btn btn-ghost px-2 py-1 text-[11px] ${
                              r.status === 'error'
                                ? 'text-[var(--danger)] hover:bg-[var(--danger-soft)]'
                                : ''
                            }`}
                            data-testid={`run28c-rerun-btn-${r.id}`}
                          >
                            重跑
                          </button>
                          {r.status === 'running' && (
                            <button
                              onClick={(e) => {
                                e.stopPropagation()
                                setCancellingRun(r)
                              }}
                              title="请求取消该运行（引擎在下一个检查点中止，结果不落快照）"
                              className="btn btn-ghost px-2 py-1 text-[11px] text-[#f59e0b] hover:bg-[#f59e0b]/10"
                              data-testid={`btn-cancel-run-${r.id}`}
                            >
                              取消
                            </button>
                          )}
                          <button
                            onClick={(e) => {
                              e.stopPropagation()
                              openDetail(r)
                            }}
                            className="btn btn-ghost px-2 py-1 text-[11px]"
                          >
                            详情
                          </button>
                          {aiEnabled !== false && r.flow_id != null && (
                            <button
                              data-testid={`run-ai-optimize-${r.id}`}
                              onClick={(e) => {
                                e.stopPropagation()
                                setOptimizeTarget({
                                  flow_id: r.flow_id!,
                                  version: r.version || undefined,
                                  flow_name: flowNameMap.get(r.flow_id!) ?? `#${r.flow_id}`,
                                })
                              }}
                              title="AI 基于该流程最近运行历史给出调优建议（慢节点/可加缓存/索引建议）"
                              className="btn btn-ghost px-2 py-1 text-[11px]"
                            >
                              AI 优化
                            </button>
                          )}
                          <button
                            onClick={(e) => {
                              e.stopPropagation()
                              openDiff(r)
                            }}
                            disabled={!r.has_snapshot}
                            title={r.has_snapshot ? '与上一次带快照的运行对比' : '该运行无结果快照，无法对比'}
                            className="btn btn-ghost px-2 py-1 text-[11px]"
                          >
                            对比
                          </button>
                          <button
                            onClick={(e) => {
                              e.stopPropagation()
                              setDeletingRun(r)
                            }}
                            title="删除该运行记录（不可恢复）"
                            className="btn btn-ghost px-2 py-1 text-[11px] text-[var(--danger)] hover:bg-[var(--danger-soft)]"
                          >
                            删除
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border)] px-4 py-2.5">
                <span className="text-[11px] text-[var(--text-3)]">
                  共 {filteredRuns.length} 条 · 第 {safePage} / {totalPages} 页
                </span>
                <Pager page={safePage} totalPages={totalPages} onPage={setPage} />
              </div>
            </div>
          </div>
          </>
        )}
      </div>
    </>
  )

  /* M2 手机形态：MobilePageHeader（刷新/导出/清理进页头动作区）+ 紧凑筛选区。
     统计卡/图表卡/最近运行/历史列表由共享 JSX 承载（isMobile 分叉仅渲染层）。 */
  const mobileLayout = isMobile && (
      <div className="pb-10" data-testid="monitor-page">
        <MobilePageHeader
          title="运行监控"
          actions={
            <>
              <button
                onClick={refresh}
                disabled={loading}
                className="flex h-9 items-center rounded-full px-3 text-[13px] text-[var(--text-2)] transition-colors active:bg-[var(--bg-hover)]"
              >
                {loading ? '刷新中…' : '刷新'}
              </button>
              <button
                onClick={exportCsv}
                disabled={exporting || loading}
                className="flex h-9 items-center rounded-full px-2.5 text-[15px] text-[var(--text-2)] transition-colors active:bg-[var(--bg-hover)]"
                aria-label="导出 CSV"
                title="导出 CSV"
              >
                ↓
              </button>
              <button
                onClick={() => {
                  setCleanupStep('form')
                  setCleanupOpen(true)
                }}
                className="flex h-9 items-center rounded-full px-2.5 text-[15px] text-[var(--text-danger)] transition-colors active:bg-[var(--bg-hover)]"
                aria-label="清理历史"
                title="批量清理运行历史"
              >
                🗑
              </button>
            </>
          }
        />
        <div className="mx-auto max-w-3xl px-3 pt-3">
          <div className="mb-2.5">
            <RangeSwitcher
              rangeMode={rangeMode}
              customStart={customStart}
              customEnd={customEnd}
              onRangeChange={handleRangeChange}
              onStartChange={setCustomStart}
              onEndChange={setCustomEnd}
              onApply={applyCustom}
            />
          </div>
          {/* M2：历史筛选（状态/来源/流程/关键词）——与桌面筛选区同 state 同 handler */}
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <div className="w-[104px]">
              <Select
                value={statusFilter}
                options={['', 'ok', 'error', 'rate_limited', 'running', 'cancelled']}
                optionLabels={{ '': '全部状态', ok: '成功', error: '失败', rate_limited: '限流', running: '运行中', cancelled: '已取消' }}
                onChange={(v) => changeStatusFilter(String(v))}
              />
            </div>
            <div className="w-[112px]">
              <Select
                value={sourceFilter}
                options={['', 'open', 'debug', 'schedule', 'webhook']}
                optionLabels={{ '': '全部来源', open: '开放端口', debug: '试运行', schedule: '定时任务', webhook: 'Webhook' }}
                onChange={(v) => changeSourceFilter(String(v))}
              />
            </div>
            <div className="min-w-[120px] flex-1">
              <Select
                value={flowFilter}
                options={['', ...flows.map((f) => String(f.id))]}
                optionLabels={{ '': '全部流程', ...Object.fromEntries(flows.map((f) => [String(f.id), f.name])) }}
                onChange={(v) => changeFlowFilter(String(v))}
              />
            </div>
            {statusFilter && (
              <button
                onClick={() => setFilterClearOpen(true)}
                disabled={filterClearing}
                className="btn h-9 px-2.5 text-[11px] !border-[var(--danger)]/50 !text-[var(--danger)]"
                data-testid="btn-clear-filter"
              >
                清理筛选结果
              </button>
            )}
          </div>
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
              data-testid="run28e-keyword"
              className="input h-11 w-full pl-8 pr-9 text-[16px]"
              placeholder="关键词（错误信息/流程名）…"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
            />
            {keyword && (
              <button
                type="button"
                onClick={() => setKeyword('')}
                aria-label="清空关键词"
                data-testid="run28e-keyword-clear"
                className="absolute right-1 top-1/2 flex h-9 w-9 -translate-y-1/2 items-center justify-center text-[var(--text-3)]"
              >
                <svg width="10" height="10" viewBox="0 0 9 9" fill="none">
                  <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </button>
            )}
          </div>

          {monitorSharedBody}

          {/* Run21-E 手机批量条：勾选 ≥1 条时浮底（动作与桌面批量工具条一致） */}
          {selectedIds.size > 0 && (
            <BatchActionBar count={selectedIds.size} onClose={() => setSelectedIds(new Set())}>
              <button
                onClick={doBatchRerun}
                disabled={batchRerunning || rerunnableSelected === 0}
                className="btn btn-primary min-h-9 flex-1 px-2 py-1.5 text-[12px]"
                data-testid="btn-batch-rerun"
              >
                {batchRerunning && batchRerunProgress ? `${batchRerunProgress.done}/${batchRerunProgress.total}` : `重跑 ${rerunnableSelected}`}
              </button>
              <button
                onClick={() => setBatchDeleteTargets(pageItems.filter((r) => selectedIds.has(r.id)))}
                disabled={batchDeleting}
                className="btn btn-danger px-2.5 py-1.5 text-[12px]"
                data-testid="btn-batch-delete"
              >
                删除
              </button>
            </BatchActionBar>
          )}
        </div>
      </div>
  )

  // 表格和手机卡片触发同一组操作，弹窗不能只挂载在某一种布局内。
  const dialogs = (
    <>
        {/* 运行详情弹窗 */}
        {detail && (
          <RunDetailDialog
            run={detail}
            flowName={detail.flow_id != null ? flowNameMap.get(detail.flow_id) : undefined}
            loading={detailLoading}
            error={detailError}
            onRetry={() => openDetail(detail)}
            onClose={() => setDetail(null)}
            aiEnabled={aiEnabled}
            onOptimize={(r) =>
              r.flow_id != null &&
              setOptimizeTarget({
                flow_id: r.flow_id,
                version: r.version || undefined,
                flow_name: flowNameMap.get(r.flow_id) ?? `#${r.flow_id}`,
              })
            }
          />
        )}

        {/* Run40-B：AI 优化建议弹窗（监控页行内 / 详情弹窗共用入口） */}
        {optimizeTarget && (
          <AiOptimizeDialog
            flowId={optimizeTarget.flow_id}
            version={optimizeTarget.version}
            flowName={optimizeTarget.flow_name}
            onClose={() => setOptimizeTarget(null)}
          />
        )}

        {/* 运行结果对比弹窗 */}
        {diffFor && (
          <DiffDialog
            run={diffFor}
            diff={diff}
            loading={diffLoading}
            error={diffError}
            onlyChanged={diffOnlyChanged}
            onToggleOnlyChanged={setDiffOnlyChanged}
            onClose={() => setDiffFor(null)}
          />
        )}

        {/* S2：单次运行详情抽屉（右侧滑出，遮罩点击/Esc 关闭；L5 重跑成功后刷新列表） */}
        {runDetail && (
          <RunDetailDrawer
            run={runDetail}
            loading={runDetailLoading}
            error={runDetailError}
            onRetry={() => runDetail && openRunDetail(runDetail)}
            onClose={() => {
              // Run44-A：先使在途 openRunDetail 请求失效（Esc/遮罩关闭时响应可能尚未落地）
              runDetailReqRef.current++
              setRunDetail(null)
            }}
            onCancelled={() => {
              // L2：抽屉里取消成功后关闭抽屉并刷新（SSE/轮询双路径兜底）
              runDetailReqRef.current++
              setRunDetail(null)
              refresh()
            }}
            onRerun={refresh}
          />
        )}

        {/* Run28-C：行内重跑参数编辑弹窗——JSON 预填该行入参快照（无快照=空对象），
            实时校验（非法红框+禁用确认）；空/未修改 → 「重跑（原参数）」不传 params 走 X1 原逻辑；
            修改且合法 → 「重跑（新参数）」以新参数执行。 */}
        {rerunTarget && (
          <Modal
            title={`重跑 #${rerunTarget.id}`}
            width={480}
            onClose={() => {
              if (rerunningId === null) setRerunTarget(null)
            }}
          >
            <div className="space-y-3">
              <div className="text-[12px] leading-relaxed text-[var(--text-2)]">
                以该运行存储的入参快照与当时版本 DSL 重新执行，可先修改参数：
                留空或未修改将复用原快照；修改后将按新参数执行。
              </div>
              <div>
                <div className="label mb-1.5">参数（JSON）</div>
                {rerunParamsLoading ? (
                  <div
                    data-testid="run28c-params-loading"
                    className="h-40 w-full animate-pulse rounded-md border border-[var(--border)] bg-[var(--bg2)]"
                  />
                ) : (
                  <textarea
                    data-testid="run28c-params-input"
                    className={`input h-40 w-full resize-y font-mono text-[12px] ${rerunJsonInvalid ? 'input-danger' : ''}`}
                    value={rerunParamsText}
                    onChange={(e) => setRerunParamsText(e.target.value)}
                    spellCheck={false}
                    placeholder="{}"
                  />
                )}
                {rerunJsonInvalid ? (
                  <div data-testid="run28c-params-error" className="mt-1 text-[11px] text-[var(--text-danger)]">
                    ✕ 参数 JSON：{rerunJsonError}
                  </div>
                ) : (
                  <div
                    data-testid="run28c-params-ok"
                    className={`mt-1 text-[11px] ${rerunUnchanged ? 'text-[var(--text-3)]' : 'text-[var(--text-ok)]'}`}
                  >
                    {rerunUnchanged ? '将复用原入参快照' : '✓ 将以新参数执行'}
                  </div>
                )}
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <button
                className="btn btn-ghost px-3 py-1.5 text-[12px]"
                onClick={() => {
                  if (rerunningId === null) setRerunTarget(null)
                }}
                disabled={rerunningId !== null}
                data-testid="run28c-cancel"
              >
                取消
              </button>
              <button
                className="btn btn-primary px-3 py-1.5 text-[12px]"
                onClick={doRerunConfirm}
                disabled={rerunJsonInvalid || rerunParamsLoading || rerunningId !== null}
                data-testid="run28c-confirm"
              >
                {rerunningId === rerunTarget.id
                  ? '重跑中…'
                  : rerunUnchanged
                    ? '重跑（原参数）'
                    : '重跑（新参数）'}
              </button>
            </div>
          </Modal>
        )}

        {/* L2：取消运行确认弹窗（防误触；取消是协作式的，结果不落快照） */}
        {cancellingRun && (
          <ConfirmDialog
            title="取消运行"
            danger
            confirmText="取消运行"
            message={
              <>
                确定取消运行记录 <span className="font-mono">#{cancellingRun.id}</span>
                {cancellingRun.flow_name ? `（${cancellingRun.flow_name}）` : ''}？
                引擎将在下一个检查点（节点开始前 / SQL 大批量读取中）中止执行，
                该运行将标记为「已取消」，不会产出结果。
              </>
            }
            onConfirm={doCancelRun}
            onClose={() => setCancellingRun(null)}
          />
        )}

        {/* H1：删除单条运行确认弹窗（防误删） */}
        {deletingRun && (
          <ConfirmDialog
            title="删除运行记录"
            danger
            confirmText="删除"
            message={
              <>
                确定删除运行记录 <span className="font-mono">#{deletingRun.id}</span>
                {deletingRun.flow_name ? `（${deletingRun.flow_name}）` : ''}？此操作不可恢复，
                运行详情 / 结果快照 / 节点输出将一并删除。
              </>
            }
            onConfirm={doDeleteRun}
            onClose={() => setDeletingRun(null)}
          />
        )}

        {/* Run27-B：批量删除确认弹窗——列出影响面（状态构成 + 明细列表），防误删 */}
        {batchDeleteTargets && batchDeleteTargets.length > 0 && (
          <ConfirmDialog
            title="批量删除运行记录"
            danger
            confirmText={`删除 ${batchDeleteTargets.length} 条`}
            message={
              <>
                <div className="mb-2 text-[13px] leading-relaxed text-[var(--text-danger)]">
                  将删除选中的 <span className="font-mono">{batchDeleteTargets.length}</span> 条运行记录，
                  此操作不可恢复，运行详情 / 结果快照 / 节点输出将一并删除。
                </div>
                <div className="mb-2 text-[11px] text-[var(--text-3)]">
                  影响面：{deleteBreakdown}（无权限 / 不存在的记录会自动跳过）
                </div>
                <ul className="max-h-40 overflow-y-auto rounded-md border border-[var(--border)] bg-[var(--bg2)] px-2.5 py-1.5 text-[11px] leading-relaxed text-[var(--text-2)]">
                  {batchDeleteTargets.slice(0, 8).map((r) => (
                    <li key={r.id} className="flex items-center gap-2">
                      <span className="font-mono text-[var(--text-3)]">#{r.id}</span>
                      <span className="font-mono">{fmtTime(r.created_at)}</span>
                      <span className="truncate">{flowNameMap.get(r.flow_id ?? -1) ?? `#${r.flow_id}`}</span>
                      <span className="ml-auto shrink-0">{STATUS_LABEL[r.status] ?? r.status}</span>
                    </li>
                  ))}
                  {batchDeleteTargets.length > 8 && (
                    <li className="pt-1 text-[var(--text-3)]">…等共 {batchDeleteTargets.length} 条</li>
                  )}
                </ul>
              </>
            }
            onConfirm={doBatchDelete}
            onClose={() => setBatchDeleteTargets(null)}
          />
        )}

        {/* Run27-B：条件清理确认弹窗——按当前状态筛选删除全部历史 */}
        {filterClearOpen && statusFilter && (
          <ConfirmDialog
            title="清理筛选结果"
            danger
            confirmText="确认清理"
            message={
              <>
                将删除全部「<span className="font-medium">{STATUS_LABEL[statusFilter] ?? statusFilter}</span>」
                状态的运行记录（全量历史，不受当前窗口 / 分页限制），
                此操作不可恢复，运行详情 / 结果快照 / 节点输出将一并删除。
              </>
            }
            onConfirm={doFilterClear}
            onClose={() => setFilterClearOpen(false)}
          />
        )}

        {/* H1：批量清理运行历史弹窗（保留条数 + 可选早于日期 → 二次确认 → 显示删除数量） */}
        {cleanupOpen && (
          <Modal title="清理运行历史" width={440} onClose={() => setCleanupOpen(false)}>
            {cleanupStep === 'form' ? (
              <div className="space-y-4">
                <div>
                  <div className="label mb-1.5">保留最近（条）</div>
                  <input
                    type="number"
                    min={0}
                    max={100000}
                    className="input w-full"
                    value={cleanupKeep}
                    onChange={(e) => setCleanupKeep(e.target.value)}
                    placeholder="默认 100"
                    data-testid="cleanup-keep"
                  />
                  <div className="mt-1 text-[11px] leading-relaxed text-[var(--text-3)]">
                    仅保留最近 N 条运行记录，更早的将被永久删除（含结果快照 / 节点输出）。
                  </div>
                </div>
                <div>
                  <div className="label mb-1.5">早于（可选）</div>
                  <input
                    type="date"
                    className="input w-full"
                    value={cleanupBefore}
                    onChange={(e) => setCleanupBefore(e.target.value)}
                    title="只删除该日期之前的运行记录"
                    data-testid="cleanup-before"
                  />
                  <div className="mt-1 text-[11px] leading-relaxed text-[var(--text-3)]">不填则对全部历史生效。</div>
                </div>
                <div className="flex justify-end gap-2 pt-1">
                  <button className="btn btn-ghost" onClick={() => setCleanupOpen(false)}>
                    取消
                  </button>
                  <button className="btn btn-primary" onClick={() => setCleanupStep('confirm')} data-testid="cleanup-next">
                    下一步
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-4">
                <div className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger-soft)] px-3 py-2 text-[13px] leading-relaxed text-[var(--text-danger)]">
                  此操作不可恢复：将保留最近 <span className="font-mono">{cleanupKeep.trim() === '' ? 100 : cleanupKeep}</span> 条
                  {cleanupBefore ? `，并删除 ${cleanupBefore} 之前的记录` : '运行记录'}，
                  其余运行记录（含结果快照、节点输出等）将被永久删除。
                </div>
                <div className="flex justify-end gap-2">
                  <button className="btn btn-ghost" onClick={() => setCleanupStep('form')} disabled={cleaning}>
                    返回
                  </button>
                  <button
                    className="btn btn-primary !bg-[var(--danger)] hover:!bg-[color-mix(in_srgb,var(--danger)_85%,black)]"
                    onClick={doCleanup}
                    disabled={cleaning}
                    data-testid="cleanup-confirm"
                  >
                    {cleaning ? '清理中…' : '确认清理'}
                  </button>
                </div>
              </div>
            )}
          </Modal>
        )}
    </>
  )

  if (isMobile) return <>{mobileLayout}{dialogs}</>

  return (
      <div className="mx-auto max-w-6xl p-6" data-testid="monitor-page">
        <div className="page-head">
          <div>
            <h1 className="text-lg font-bold text-[var(--text)]">运行监控</h1>
            <p className="mb-0 mt-0.5 text-xs text-[var(--text-3)]">
              聚合运行历史（开放端口 / 试运行 / 定时任务），按 Asia/Shanghai 自然日统计；每 30 秒自动刷新。
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button onClick={refresh} className="btn btn-ghost px-3" disabled={loading}>
              {loading ? '刷新中…' : '刷新'}
            </button>
            <button onClick={exportCsv} className="btn btn-ghost px-3" disabled={exporting || loading}>
              {exporting ? '导出中…' : '导出 CSV'}
            </button>
            <button
              onClick={() => {
                setCleanupStep('form')
                setCleanupOpen(true)
              }}
              className="btn btn-ghost px-3 text-[var(--danger)]"
              title="批量清理运行历史（保留最近 N 条）"
              data-testid="btn-cleanup"
            >
              清理历史
            </button>
            <RangeSwitcher
              rangeMode={rangeMode}
              customStart={customStart}
              customEnd={customEnd}
              onRangeChange={handleRangeChange}
              onStartChange={setCustomStart}
              onEndChange={setCustomEnd}
              onApply={applyCustom}
            />
          </div>
        </div>

        {monitorSharedBody}
        {dialogs}
      </div>
  )
}
