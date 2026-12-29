import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { aiApi, ApiError, apiKeyApi, flowApi, getCurrentOrgId, getToken, runsApi, statsApi, type RunDateRange } from '../api/client'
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
import { SOURCE_LABEL, SOURCE_BADGE, STATUS_LABEL } from '../lib/runLabels'
import { toast } from '../lib/toast'
import type { DurationBucket, FlowRun, RunDiff, RunDiffRow, StatsErrorItem, StatsNodeFailureItem, StatsOverview, StatsTrendItem } from '../types'

// 运行监控页：统计卡 + 图表（CSS 自绘，零新依赖）+ 运行历史表格，数据来自 /api/stats/overview 与 /api/runs
const C = {
  ok: '#22c55e',
  fail: '#ef4444',
  limit: '#f59e0b',
  cancel: '#8b5cf6',
  running: '#3b82f6',
  dur: '#3b82f6',
  barBg: '#232327',
}

/** 批量选择同时用于删除，重跑只处理其中失败、限流的记录。 */
const isRerunnable = (r: FlowRun) => r.status === 'error' || r.status === 'rate_limited'

/** Run57-E：失败原因列文案——仅 error/rate_limited 行取 error 首行（按换行截取，
 *  cell 用 truncate 视觉截断约 40 字符 + title 悬浮全文）；error 为空与非失败行一律灰「—」。 */
const errorFirstLine = (r: FlowRun) => (r.error || '').split(/\r?\n/)[0]

type RerunSelection = { batch: boolean; rows: FlowRun[]; skipped: FlowRun[] }
type RerunCheck = {
  targets: { run: FlowRun; version?: string | null }[]
  original?: string
  incomplete?: boolean
  legacy?: boolean
}
type RerunResult = { status: string; id?: number; version?: string; rowCount?: number; message?: string }

/** 只展示脱敏快照。保留原参数时不回传预览，修改时不能把打码值当真实参数发送。 */
function rerunParams(text: string, original?: string): { params?: Record<string, unknown>; error?: string } {
  if (!text.trim() || text === original) return {}
  try {
    const parsed = JSON.parse(text)
    if (typeof parsed !== 'object' || !parsed || Array.isArray(parsed)) return { error: '参数必须是 JSON 对象' }
    if (JSON.stringify(parsed, null, 2) === original) return {}
    if (JSON.stringify(parsed).includes('"******"') || parsed.__truncated__) {
      return { error: '新参数含脱敏占位符或截断标记，请补全参数或恢复原参数。' }
    }
    return { params: parsed }
  } catch {
    return { error: '参数 JSON 格式有误' }
  }
}

function checkedVersion(value: unknown) {
  if (value === null) return null
  if (typeof value !== 'string' || !value.trim()) throw new Error('未收到完整的重跑版本，请重新核对。')
  return value
}

async function checkReruns({ batch, rows }: RerunSelection): Promise<RerunCheck> {
  if (!batch) {
    const detail = await runsApi.get(rows[0].id)
    if (detail.id !== rows[0].id || detail.flow_id !== rows[0].flow_id || detail.version !== rows[0].version) {
      throw new Error('运行记录已变化，请刷新列表。')
    }
    if (detail.status === 'running') throw new Error('该记录仍在运行，暂时无法重跑。')
    const legacy = detail.rerun_version === undefined
    const version = legacy ? undefined : checkedVersion(detail.rerun_version)
    const masked = detail.request_params_masked
    const incomplete = !!masked?.__truncated__ || (!masked && !!detail.params_keys?.length)
    const original = incomplete ? '' : JSON.stringify(masked ?? {}, null, 2)
    return { targets: [{ run: rows[0], version }], original, incomplete, legacy }
  }
  const ids = rows.map(row => row.id)
  let checked: Awaited<ReturnType<typeof runsApi.rerunTargets>>
  try {
    checked = await runsApi.rerunTargets(ids)
  } catch (error) {
    if (error instanceof ApiError && error.kind === 'http' && [404, 405].includes(error.status)) {
      return { targets: rows.map(run => ({ run })), legacy: true }
    }
    throw error
  }
  if (!Array.isArray(checked)) throw new Error('无法核对重跑版本，请重新加载。')
  const versions = new Map(checked.map(row => [row.id, checkedVersion(row.rerun_version)] as const))
  const missing = ids.filter(id => !versions.has(id))
  if (missing.length) throw new Error(`运行 ${missing.map(id => '#' + id).join('、')} 不存在或无权访问，本批未执行。`)
  if (checked.length !== ids.length) throw new Error('版本清单与选择的运行不一致，本批未执行。')
  return { targets: rows.map(run => ({ run, version: versions.get(run.id) })) }
}

function RerunVersion({ run, version }: RerunCheck['targets'][number]) {
  const from = run.version === 'draft' ? '草稿' : run.version || '未记录版本'
  if (version === null) return <span className="badge badge-red">{from} · 无可用发布版</span>
  if (version === undefined) return <span className="badge badge-amber">原记录 · {from}</span>
  if (version === run.version) return <span className="badge badge-blue">原发布版 {version}</span>
  return (
    <span className="badge badge-amber">
      {run.version && run.version !== 'draft' ? `${from} 已不可用` : from} → 当前发布版 {version}
    </span>
  )
}

function RerunDialog({ selection, onClose, onFinish }: {
  selection: RerunSelection
  onClose: () => void
  onFinish: () => void
}) {
  const { batch, rows, skipped } = selection
  const [check, setCheck] = useState<RerunCheck | null>(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [results, setResults] = useState<RerunResult[]>([])
  const request = useRef<Promise<RerunCheck> | null>(null)
  const mounted = useRef(true)
  const submitting = useRef(false)
  const [sameScope] = useState(() => {
    const token = getToken()
    const org = getCurrentOrgId()
    return () => token === getToken() && org === getCurrentOrgId()
  })

  // 选择在打开时固定。SSE 刷新、切换布局、关闭后再打开都不会复用另一批的核对结果。
  useEffect(() => {
    mounted.current = true
    let active = true
    request.current ??= checkReruns(selection)
    void request.current.then(plan => {
      if (!active) return
      if (!sameScope()) throw new Error('当前账号或空间已变化，请重新打开。')
      setCheck(plan)
      setText(plan.original ?? '')
    }).catch((err: unknown) => {
      if (active) setError(err instanceof Error ? err.message : '暂时无法核对重跑版本')
    })
    return () => { active = false; mounted.current = false }
  }, [selection, attempt, sameScope])

  const input = useMemo(() => rerunParams(text, check?.original), [text, check])
  const unavailable = check?.targets.some(target => target.version === null)
  const done = !busy && results.length > 0
  const disabled = !check || unavailable || !!input.error || busy || done
  const close = () => { if (!submitting.current) onClose() }
  const submit = async () => {
    if (!check || disabled || submitting.current) return
    submitting.current = true
    setBusy(true)
    const outcomes: RerunResult[] = []
    for (const { run, version } of check.targets) {
      if (!mounted.current) return
      if (!sameScope()) {
        outcomes.push({ status: '未执行', message: '账号或空间已变化，已停止重跑。' })
        break
      }
      try {
        const result = await runsApi.rerun(run.id, input.params, version ?? undefined)
        if (!mounted.current) return
        if (!sameScope()) {
          outcomes.push({ status: '结果待核对', message: '账号或空间已变化，已停止后续重跑。' })
          break
        }
        if (!result.status || !Number.isSafeInteger(result.id)) {
          outcomes.push({ status: '结果待核对', message: '未收到完整的重跑结果，请先核对运行历史。' })
          break
        }
        outcomes.push({ status: result.status, id: result.id, version: result.version, rowCount: result.row_count })
      } catch (err) {
        if (!mounted.current) return
        if (!(err instanceof ApiError) || err.kind !== 'http' || err.status >= 500) {
          outcomes.push({ status: '结果待核对', message: '无法确认执行结果，请先核对运行历史，避免重复写入。' })
          break
        }
        outcomes.push({ status: '未执行', message: err.status === 412 ? '版本已变化，请重新核对。' : err.message })
        if ([401, 403, 412].includes(err.status)) break
      }
      setResults([...outcomes])
    }
    while (outcomes.length < rows.length) outcomes.push({ status: '未执行' })
    setResults(outcomes)
    submitting.current = false
    setBusy(false)
    onFinish()
  }
  const counts = new Map<string, number>()
  for (const item of results) counts.set(item.status, (counts.get(item.status) ?? 0) + 1)
  const label = batch ? `确认重跑 ${rows.length} 条` : input.params ? '重跑（新参数）' : '重跑（原参数）'
  return (
    <Modal
      title={batch ? '批量重跑' : `重跑 #${rows[0].id}`}
      width={600}
      onClose={close}
      footer={
        <>
          <button type="button" className="btn" onClick={close} disabled={busy} data-testid="run28c-cancel">{done ? '完成' : '取消'}</button>
          {!done && <button type="button" className="btn btn-primary" disabled={disabled} onClick={submit} data-testid="run28c-confirm">
            {busy ? `重跑中 ${results.length}/${rows.length}` : label}
          </button>}
        </>
      }
    >
      <div className="space-y-3 text-[13px] text-(--text-2) [overflow-wrap:anywhere]">
        {error ? <LoadError compact message={error} onRetry={() => {
          request.current = null
          setError('')
          setAttempt(n => n + 1)
        }} /> : !check ? (
          <div role="status" data-testid="run28c-params-loading">正在核对重跑版本…</div>
        ) : (
          <>
            {done ? (
              <p role="status" className="font-medium text-(--text)">
                {Array.from(counts, ([status, count]) => `${STATUS_LABEL[status] ?? status} ${count}`).join(' · ')}
              </p>
            ) : (
              <div className="space-y-1 rounded-lg bg-(--warn-soft) p-3 text-(--text-warn)">
                {unavailable ? <p role="alert">缺少可用发布版，无法执行{batch ? '本批' : ''}重跑。</p> : (
                  <>
                    {check.legacy && <p>旧服务无法核对重跑版本，草稿或缺失的版本可能改用当前发布版。</p>}
                    <p>重新执行可能再次写入数据或发送通知。</p>
                  </>
                )}
              </div>
            )}
            {batch && (
              <div className="flex flex-wrap justify-between gap-2">
                <span>原参数 · {rows.length} 条</span>
                {!!skipped.length && (
                  <details>
                    <summary className="cursor-pointer">跳过 {skipped.length} 条</summary>
                    {skipped.map(run => <div key={run.id}>#{run.id} · {STATUS_LABEL[run.status] ?? run.status}</div>)}
                  </details>
                )}
              </div>
            )}
            <ul className="divide-y divide-(--border) rounded-lg border border-(--border)">
              {check.targets.map((target, i) => {
                const { run } = target
                const result = results[i]
                return (
                  <li key={run.id} className="space-y-1 px-3 py-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium text-(--text)">{run.flow_name || `流程 #${run.flow_id ?? '—'}`} · #{run.id}</span>
                      <RerunVersion {...target} />
                    </div>
                    {result ? (
                      <div className="flex flex-wrap items-center gap-2">
                        {result.id != null && <span>新运行 #{result.id} · {result.version}</span>}
                        <StatusBadge status={result.status} />
                        {result.status === 'ok' && result.rowCount != null && <span>{result.rowCount} 行</span>}
                        {result.message && <span className="text-(--text-danger)">{result.message}</span>}
                      </div>
                    ) : busy && i === results.length && <p role="status">正在重跑…</p>}
                  </li>
                )
              })}
            </ul>
            {!batch && !done && !unavailable && (
              <div className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <label htmlFor="rerun-params" data-testid="run28c-params-ok">{input.params ? '新参数' : '原参数（脱敏）'}</label>
                  {text !== check.original && <button type="button" className="btn" disabled={busy} onClick={() => setText(check.original ?? '')}>恢复原参数</button>}
                </div>
                {check.incomplete && <p className="text-(--text-warn)">原参数预览不完整，填写新参数将替换全部原参数。</p>}
                <textarea
                  id="rerun-params"
                  data-testid="run28c-params-input"
                  className={`input h-40 w-full resize-y font-mono text-[13px] ${input.error ? 'input-danger' : ''}`}
                  value={text}
                  onChange={event => setText(event.target.value)}
                  aria-invalid={!!input.error}
                  disabled={busy}
                  spellCheck={false}
                  placeholder="{}"
                />
                {input.error && <p role="alert" data-testid="run28c-params-error" className="text-(--text-danger)">{input.error}</p>}
              </div>
            )}
          </>
        )}
      </div>
    </Modal>
  )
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

/* 排序和筛选在服务端完成，分页和导出复用同一组参数。 */
const SORT_COLUMNS = { time: 'created_at', flow: 'flow_name', duration: 'duration_ms', rows: 'row_count' } as const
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
          <div className="mt-1.5 text-[11px] text-[var(--text-3)]">{sub}</div>
        </div>
        <div className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] bg-gradient-to-br ${gradient}`}>{icon}</div>
      </div>
    </div>
  )
}

// failed 为兼容早期客户端包含取消，展示时统一拆开。
function statusParts(row: { runs: number; failed: number; success: number; cancelled?: number; running?: number }) {
  const cancel = row.cancelled ?? 0
  const running = row.running ?? 0
  return {
    ok: row.success,
    fail: row.failed - cancel,
    limit: row.runs - row.success - row.failed - running,
    cancel,
    running,
  }
}
type RunParts = ReturnType<typeof statusParts>
const partLabels = { ok: '成功', fail: '失败', limit: '限流', cancel: '已取消', running: '运行中' }
const partKeys = Object.keys(partLabels) as (keyof RunParts)[]

function statusText(parts: RunParts) {
  return partKeys.filter(key => key === 'ok' || key === 'fail' || parts[key] > 0)
    .map(key => `${partLabels[key]} ${parts[key]}`).join(' · ')
}

function StatusLegend({ cancelled, running, limited = true }: { cancelled?: number; running?: number; limited?: boolean }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-(--text-3)">
      {partKeys.filter(key => key === 'cancel' ? cancelled : key === 'running' ? running : key === 'limit' ? limited : true).map(key => (
        <span key={key} className="flex items-center gap-1">
          <i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C[key] }} />{partLabels[key]}
        </span>
      ))}
    </div>
  )
}

function StatusSegments({ parts }: { parts: RunParts }) {
  return <>{partKeys.map(key => parts[key] > 0 && (
    <div key={key} style={{ flex: parts[key], background: C[key] }} />
  ))}</>
}

function DailyRunsChart({ daily }: { daily: StatsOverview['daily'] }) {
  const max = Math.max(1, ...daily.map((d) => d.runs))
  const step = Math.ceil(daily.length / 9)
  return (
    <div className="flex h-40 items-end gap-[2px] pb-5">
      {daily.map((d, i) => {
        const h = d.runs === 0 ? 0 : Math.max(4, Math.round((d.runs / max) * 100))
        const parts = statusParts(d)
        return (
          <div key={d.date} className="relative flex h-full min-w-0 flex-1 flex-col items-center justify-end" title={`${d.date}\n运行 ${d.runs} · ${statusText(parts)}`}>
            <div className="flex w-full max-w-12 flex-col overflow-hidden rounded-[2px]" style={{ height: `${h}%` }}>
              <StatusSegments parts={parts} />
            </div>
            {i % step === 0 && <div className="absolute -bottom-4 whitespace-nowrap text-[9px] text-(--text-3)">{fmtDay(d.date)}</div>}
          </div>
        )
      })}
    </div>
  )
}

/* 按天平均耗时柱状图 */
function DailyDurationChart({ daily }: { daily: StatsOverview['daily'] }) {
  const max = Math.max(1, ...daily.map((d) => d.avg_duration_ms))
  const step = Math.ceil(daily.length / 9)
  return (
    <div className="flex h-40 items-end gap-[2px] pb-5">
      {daily.map((d, i) => {
        const h = d.runs === 0 ? 0 : Math.max(4, Math.round((d.avg_duration_ms / max) * 100))
        return (
          <div key={d.date} className="relative flex h-full min-w-0 flex-1 flex-col items-center justify-end" title={`${d.date}\n平均 ${fmtMs(d.avg_duration_ms)}（${d.runs} 次运行）`}>
            <div className="w-full max-w-12 rounded-[2px] bg-[var(--accent)]/80" style={{ height: `${h}%` }} />
            {i % step === 0 && <div className="absolute -bottom-4 whitespace-nowrap text-[9px] text-(--text-3)">{fmtDay(d.date)}</div>}
          </div>
        )
      })}
    </div>
  )
}

/* ---------- J4：运行趋势卡片 —— 按日迷你柱状图（SVG 自绘，零第三方依赖） ---------- */

/* SVG 迷你柱状图：成功(绿)/失败(红)/限流(黄·余量) 堆叠，悬停 <title> 显示 日期/次数/成功率/平均耗时 */
function TrendBarChart({ items }: { items: StatsTrendItem[] }) {
  const total = items.reduce((s, d) => s + d.runs, 0)
  if (total === 0) {
    return (
      <div className="py-10 text-center text-[13px] text-[var(--text-3)]">
        该窗口内还没有已结束的运行。任务结束后，趋势图会自动更新。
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
  const labelStep = Math.ceil(items.length / 12)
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
        const parts = statusParts(d)
        const rate = d.runs ? (d.success / d.runs) * 100 : 0
        let y = padTop + plotH - h
        return (
          <g key={d.date}>
            {/* 悬停详情：日期/次数/成功率/平均耗时 */}
            <title>{`${d.date}\n运行 ${d.runs} 次 · ${statusText(parts)}\n成功率 ${rate.toFixed(1)}% · 平均 ${fmtMs(d.avg_ms)}`}</title>
            {d.runs === 0 ? (
              <rect x={x} y={padTop} width={barW} height={plotH} rx={2} fill="var(--bg2)" opacity={0.55} />
            ) : partKeys.map(key => {
              const height = (parts[key] / d.runs) * h
              const top = y
              y += height
              return height > 0 && <rect key={key} x={x} y={top} width={barW} height={height} rx={1} fill={C[key]} />
            })}
            {i % labelStep === 0 && (
              <text x={Math.max(14, Math.min(W - 14, x + barW / 2))} y={H - 6} textAnchor="middle" fontSize={9} className="fill-[var(--text-3)]">
                {fmtDay(d.date)}
              </text>
            )}
          </g>
        )
      })}
    </svg>
  )
}

type ChartPeriod = 'window' | '7' | '30'

function PeriodPicker({ value, onChange, testIdPrefix }: {
  value: ChartPeriod
  onChange: (value: ChartPeriod) => void
  testIdPrefix?: string
}) {
  return (
    <Segmented
      value={value}
      options={[
        { value: 'window', label: '随总览' },
        { value: '7', label: '近 7 天' },
        { value: '30', label: '近 30 天' },
      ]}
      onChange={onChange}
      testIdPrefix={testIdPrefix}
    />
  )
}

const queryErrors = (days: number, range?: RunDateRange) => statsApi.errors(days, 10, range)

// 默认跟随总览。也可独立切换做对比，切换时丢弃上一时间段的响应。
function usePeriodChart<T>(
  query: (days: number, range?: RunDateRange) => Promise<T>,
  window: { days: number; dateRange?: RunDateRange },
  fromOverview = false,
) {
  const [period, setPeriod] = useState<ChartPeriod>('window')
  const [result, setResult] = useState<T | null>(null)
  const [failed, setFailed] = useState(false)
  const sequence = useRef(0)
  const days = period === 'window' ? window.days : Number(period)
  const range = period === 'window' ? window.dateRange : undefined
  const skip = fromOverview && period === 'window'
  const reload = useCallback(async () => {
    if (skip) return
    const request = ++sequence.current
    try {
      const next = await query(days, range)
      if (sequence.current !== request) return
      setFailed(false)
      setResult(next)
    } catch {
      if (sequence.current !== request) return
      setFailed(true)
      setResult(null)
    }
  }, [query, days, range, skip])
  useEffect(() => {
    setFailed(false)
    setResult(null)
    void reload()
    return () => { sequence.current++ }
  }, [reload])
  const problem = failed && !skip ? (
    <div className="py-6 text-center text-xs text-(--text-2)" role="alert">
      此图表加载失败 <button type="button" onClick={reload} className="ml-2 text-(--text-info) hover:underline">重试</button>
    </div>
  ) : null
  return { period, setPeriod, result, reload, problem }
}

function TrendCard({
  days,
  onDaysChange,
  problem,
  items: input,
}: {
  days: ChartPeriod
  onDaysChange: (d: ChartPeriod) => void
  problem: ReactNode
  items: StatsTrendItem[] | null
}) {
  const items = input ?? []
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
          <StatusLegend cancelled={items.find(d => d.cancelled)?.cancelled} limited={hasLimit} />
          <PeriodPicker value={days} onChange={onDaysChange} />
        </div>
      </div>
      {problem ?? (input === null ? <SkeletonBlock className="mt-4 h-36 w-full" /> : <TrendBarChart items={items} />)}
      {totalRuns > 0 && (
        <div className="mt-2 text-right text-[10px] text-[var(--text-3)]">
          已结束 <span className="tnum font-medium text-[var(--text-2)]">{totalRuns}</span> 次 · 成功率{' '}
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
  problem,
  items,
  activeError,
  onToggle,
}: {
  days: ChartPeriod
  onDaysChange: (d: ChartPeriod) => void
  problem: ReactNode
  items: StatsErrorItem[] | null
  /** 当前联动选中的完整错误文本（null = 未联动） */
  activeError: string | null
  onToggle: (e: StatsErrorItem) => void
}) {
  const max = Math.max(1, ...(items ?? []).map((e) => e.count))
  return (
    <div className="card mt-4 min-w-0 p-4" data-testid="run29b-error-top">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="text-[13px] font-medium text-[var(--text)]">常见失败原因</div>
        <PeriodPicker value={days} onChange={onDaysChange} testIdPrefix="run29b-days" />
      </div>
      {problem ?? (items === null ? (
        <div className="space-y-2">
          {[0, 1, 2].map((i) => (
            <SkeletonBlock key={i} className="h-8 w-full" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="py-8 text-center text-[12px] text-[var(--text-3)]" data-testid="run29b-empty">
          选定时间内没有失败运行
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
                <div className="min-w-0 flex-1 truncate text-xs text-(--text-info)" title={e.error}>
                  {e.error}
                </div>
                <div className="flex h-3.5 flex-1 overflow-hidden rounded-[3px] bg-[var(--bg2)]" title={`${e.error}：${e.count} 次`}>
                  <div style={{ width: `${(e.count / max) * 100}%`, background: C.fail }} />
                </div>
                <div className="w-14 shrink-0 text-right text-[11px] font-medium text-[var(--text)]">
                  <span className="tnum">{e.count} 次</span>
                </div>
                <div className="shrink-0 text-right font-mono text-[10px] text-(--text-3) max-md:hidden">{fmtTime(e.latest_at)}</div>
              </button>
            )
          })}
        </div>
      ))}
    </div>
  )
}

/* 通过节点名称定位失败运行。 */
function NodeFailuresCard({
  days,
  onDaysChange,
  problem,
  items,
  onViewRuns,
}: {
  days: ChartPeriod
  onDaysChange: (d: ChartPeriod) => void
  problem: ReactNode
  items: StatsNodeFailureItem[] | null
  onViewRuns: (label: string) => void
}) {
  const max = Math.max(1, ...(items ?? []).map((e) => e.failures))
  return (
    <div className="card mt-4 min-w-0 p-4" data-testid="run57b-node-failures">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="text-[13px] font-medium text-[var(--text)]">节点失败分布</div>
        <PeriodPicker value={days} onChange={onDaysChange} testIdPrefix="run57b-days" />
      </div>
      {problem ?? (items === null ? (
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
                className="flex items-center gap-2 rounded-md px-1.5 py-1.5 transition-colors hover:bg-[var(--bg-hover)]"
              >
                <div className="min-w-0 flex-1 truncate text-xs text-(--text)" title={e.label}>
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
                <button
                  type="button"
                  data-testid={`run58d-view-${i}`}
                  onClick={(ev) => {
                    ev.stopPropagation()
                    onViewRuns(e.label)
                  }}
                  className="shrink-0 rounded px-1.5 py-1 text-[11px] text-(--text-info) hover:bg-[var(--accent)]/10"
                  title={`查看节点「${e.label}」的失败运行（最近示例：#${(e.sample_run_ids ?? []).join(' #') || '—'}）`}
                >
                  查看失败运行
                </button>
              </div>
            )
          })}
        </div>
      ))}
    </div>
  )
}

/* 耗时分布与总览同步，可独立与最近 7 / 30 天对比。 */
const DURATION_WARN_RANGES = new Set(['30s-5m', '5m-30m', '30m+'])

function DurationDistributionCard({
  days,
  onDaysChange,
  problem,
  data,
}: {
  days: ChartPeriod
  onDaysChange: (d: ChartPeriod) => void
  problem: ReactNode
  data: { total: number; buckets: DurationBucket[] } | null
}) {
  const max = Math.max(1, ...(data?.buckets ?? []).map((b) => b.count))
  return (
    <div className="card mt-4 p-4" data-testid="duration-dist-card">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="text-[13px] font-medium text-[var(--text)]">耗时分布</div>
        <PeriodPicker value={days} onChange={onDaysChange} testIdPrefix="duration-dist-days" />
      </div>
      {problem ?? (data === null ? (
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
      ))}
    </div>
  )
}

/* Top 流程横向条形图：绿=成功次数，红=失败次数；highlightId 高亮指定流程（来自 /monitor?flow_id=N 跳转） */
function TopFlowsChart({ flows, highlightId, onPick }: { flows: StatsOverview['top_flows']; highlightId?: number; onPick: (id: number) => void }) {
  const max = Math.max(1, ...flows.map((f) => f.runs))
  if (flows.length === 0) {
    return <div className="py-10 text-center text-[13px] text-[var(--text-3)]">窗口内还没有任何运行记录。去「流程」页试运行，或发布后调用开放端口吧。</div>
  }
  return (
    <div className="space-y-3">
      {flows.map((f) => {
        const parts = statusParts({ ...f, failed: f.failures, success: f.success ?? Math.round(f.success_rate * f.runs) })
        const highlighted = f.flow_id === highlightId
        return (
          <div
            key={f.flow_id}
            className={`flex items-center gap-3 rounded-md px-1.5 py-1 transition-colors ${
              highlighted ? 'bg-[var(--accent)]/10 ring-1 ring-[#3b82f6]/60' : ''
            }`}
          >
            <button type="button" onClick={() => onPick(f.flow_id)} className="w-44 shrink-0 truncate text-left text-xs text-(--text-info) hover:underline max-md:w-36 max-sm:w-28" title={`查看「${f.flow_name}」的运行历史`}>
              {f.flow_name}
            </button>
            <div className="flex h-4 flex-1 overflow-hidden rounded-[3px] bg-[var(--bg2)]" title={`${f.flow_name} · ${f.runs} 次 · ${statusText(parts)}`}>
              <div className="flex" style={{ width: `${(f.runs / max) * 100}%` }}><StatusSegments parts={parts} /></div>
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

/* 来源分布复用总览数据，颜色与趋势图一致。 */
function SourcesChart({ sources, onPick }: { sources: StatsOverview['sources']; onPick: (value: string) => void }) {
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
          const parts = statusParts({ ...s, success: s.ok, running: s.running ?? (s.runs - s.ok - s.failed - s.rate_limited) })
          const label = SOURCE_LABEL[s.source] ?? s.source
          return (
            <div
              key={s.source}
              data-testid={`run58e-source-${s.source}`}
              className="flex items-center gap-3 rounded-md px-1.5 py-1.5 transition-colors hover:bg-[var(--bg-hover)]"
            >
              <button type="button" className="w-20 shrink-0 truncate text-left text-xs text-(--text-info) hover:underline" title={`查看「${label}」的运行历史`} onClick={() => onPick(s.source)}>
                {label}
              </button>
              <div
                className="flex h-3.5 flex-1 overflow-hidden rounded-[3px] bg-[var(--bg2)]"
                title={`${label} · ${s.runs} 次 · ${statusText(parts)}`}
              >
                <div className="flex h-full min-w-[2px] overflow-hidden rounded-[3px]" style={{ width: `${pct * 100}%` }}>
                  <StatusSegments parts={parts} />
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

// 上海自然日，和服务端日期边界一致，避免客户端时区或夏令时影响选择范围。
function shanghaiDate(offsetDays = 0) {
  return new Date(Date.now() + (8 + offsetDays * 24) * 3600000).toISOString().slice(0, 10)
}

function RangeSwitcher({
  rangeMode,
  customStart,
  customEnd,
  onRangeChange,
  onStartChange,
  onEndChange,
  onApply,
}: {
  rangeMode: '1' | '7' | '30' | 'custom'
  customStart: string
  customEnd: string
  onRangeChange: (v: '1' | '7' | '30' | 'custom') => void
  onStartChange: (v: string) => void
  onEndChange: (v: string) => void
  onApply: () => void
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Segmented
        value={rangeMode}
        options={[
          { value: '1', label: '今天' },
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
            className="input !w-[138px] !px-2 !py-1 !text-[12px]"
            value={customStart}
            max={customEnd || undefined}
            onChange={(e) => onStartChange(e.target.value)}
            title="开始日期（含）" aria-label="开始日期"
          />
          <span className="text-[11px] text-[var(--text-3)]">至</span>
          <input
            type="date"
            className="input !w-[138px] !px-2 !py-1 !text-[12px]"
            value={customEnd}
            min={customStart || undefined}
            onChange={(e) => onEndChange(e.target.value)}
            title="结束日期（含）" aria-label="结束日期"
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
  // 自定义日期在点「应用」后生效。输入阶段不会改变已应用的查询。
  const initialDays = searchParams.get('days') === '1' ? '1' : searchParams.get('days') === '30' ? '30' : '7'
  const [initialWindow] = useState(() => {
    const startDate = searchParams.get('start_date') ?? ''
    const endDate = searchParams.get('end_date') ?? ''
    const valid = (date: string) => /^\d{4}-\d{2}-\d{2}$/.test(date) && Number.isFinite(Date.parse(date)) && new Date(date).toISOString().slice(0, 10) === date
    const days = (Date.parse(endDate) - Date.parse(startDate)) / 86400000 + 1
    return valid(startDate) && valid(endDate) && days >= 1 && days <= 90 ? { days, range: { startDate, endDate } } : undefined
  })
  const [rangeMode, setRangeMode] = useState<'1' | '7' | '30' | 'custom'>(initialWindow ? 'custom' : initialDays)
  const [windowDays, setWindowDays] = useState(initialWindow?.days ?? Number(initialDays))
  const [dateRange, setDateRange] = useState<RunDateRange | undefined>(initialWindow?.range)
  const windowParams = useMemo(() => ({ days: windowDays, dateRange }), [windowDays, dateRange])
  const windowLabel = dateRange ? `${dateRange.startDate} 至 ${dateRange.endDate}` : windowDays === 1 ? '今天' : `近 ${windowDays} 天`
  const [customStart, setCustomStart] = useState(initialWindow?.range.startDate ?? '')
  const [customEnd, setCustomEnd] = useState(initialWindow?.range.endDate ?? '')
  const [data, setData] = useState<StatsOverview | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)

  const { period: trendDays, setPeriod: setTrendDays, result: customTrend, reload: loadTrend, problem: trendError } = usePeriodChart(statsApi.trend, windowParams, true)
  const trend = useMemo(() => trendDays === 'window'
    ? data?.daily.map(d => ({ ...d, avg_ms: d.avg_duration_ms })) ?? null
    : customTrend, [data, trendDays, customTrend])
  const { period: errTopDays, setPeriod: setErrTopDays, result: errTop, reload: loadErrorTop, problem: errProblem } = usePeriodChart(queryErrors, windowParams)
  const { period: nodeFailDays, setPeriod: setNodeFailDays, result: nodeFailures, reload: loadNodeFailures, problem: nodeProblem } = usePeriodChart(statsApi.nodeFailures, windowParams)
  const { period: durationDistDays, setPeriod: setDurationDistDays, result: durationDist, reload: loadDurationDist, problem: durationProblem } = usePeriodChart(statsApi.durationDistribution, windowParams)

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
  const [statusFilter, setStatusFilter] = useState(() => ['ok', 'error', 'rate_limited', 'running', 'cancelled'].includes(searchParams.get('status') ?? '') ? searchParams.get('status')! : '')
  const [sourceFilter, setSourceFilter] = useState(() => Object.keys(SOURCE_LABEL).includes(searchParams.get('source') ?? '') ? searchParams.get('source')! : '')
  const [flowFilter, setFlowFilter] = useState(() => /^[1-9][0-9]*$/.test(searchParams.get('flow_id') ?? '') ? searchParams.get('flow_id')! : '')
  const [nodeDrill, setNodeDrillState] = useState(() => {
    const label = searchParams.get('node')
    return label && label.length <= 128 ? label : ''
  })
  const changeNodeDrill = (v: string) => {
    setNodeDrillState(v)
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
  useEffect(() => {
    if (activeErrFilter && keyword !== activeErrFilter.slice(0, 40)) {
      setActiveErrFilter(null)
    }
  }, [keyword, activeErrFilter])
  const [paging, setPaging] = useState({ key: '', page: 1 })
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

  const [rerunSelection, setRerunSelection] = useState<RerunSelection | null>(null)
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())

  // Run27-B：批量删除——确认弹窗列出影响面（选中行快照），执行后按 {deleted, skipped} 精确反馈
  const [batchDeleteTargets, setBatchDeleteTargets] = useState<FlowRun[] | null>(null)
  const [batchDeleting, setBatchDeleting] = useState(false)
  // Run27-B：条件清理（筛选后「按状态清理全部历史」）——仅 status 筛选生效时出现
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
    return v && Object.keys(SOURCE_LABEL).includes(v) ? v : ''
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
  useEffect(() => {
    if (focusNode) setNodeDrillState(focusNode)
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

  const hasFilters = !!(flowFilter || statusFilter || sourceFilter || keyFilter || debouncedKeyword.trim() || nodeDrill)
  const filters = useMemo(() => ({
    ...windowParams,
    flowId: Number(flowFilter) || undefined,
    apiKeyId: Number(keyFilter) || undefined,
    status: statusFilter || undefined,
    source: sourceFilter || undefined,
    q: debouncedKeyword.trim() || undefined,
    nodeLabel: nodeDrill || undefined,
    sort: SORT_COLUMNS[sortKey],
    order: sortDir,
  }), [windowParams, flowFilter, keyFilter, statusFilter, sourceFilter, debouncedKeyword, nodeDrill, sortKey, sortDir])
  const filterKey = JSON.stringify(filters)
  const page = paging.key === filterKey ? paging.page : 1
  const setPage = useCallback((n: number) => setPaging({ key: filterKey, page: n }), [filterKey])
  const resetFilters = () => {
    setFlowFilter('')
    setStatusFilter('')
    setSourceFilter('')
    setKeyFilter('')
    setKeyword('')
    setDebouncedKeyword('')
    setNodeDrillState('')
    setActiveErrFilter(null)
    const next = new URLSearchParams(searchParams)
    for (const key of ['flow_id', 'source', 'status', 'node']) next.delete(key)
    setSearchParams(next, { replace: true })
  }

  // 总览的最近 20 条与默认历史首页相同。只合并当前请求，不跨窗口或跨登录缓存记录。
  const firstPage = useMemo(() => {
    let pending: ReturnType<typeof runsApi.list> | undefined
    return () => {
      pending ??= runsApi.list({ ...windowParams, sort: 'created_at', order: 'desc', limit: PAGE_SIZE })
        .finally(() => { pending = undefined })
      return pending
    }
  }, [windowParams])
  const listRequest = useRef(0)
  const loadRuns = useCallback(async () => {
    const request = ++listRequest.current
    setRunsLoading(true)
    setRunsError('')
    try {
      const r = page === 1 && !hasFilters && sortKey === 'time' && sortDir === 'desc'
        ? await firstPage()
        : await runsApi.list({ ...filters, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE })
      if (request !== listRequest.current) return
      const last = Math.max(1, Math.ceil(r.total / PAGE_SIZE))
      if (page > last) {
        setPage(last)
        return
      }
      setRuns(r.items)
      setRunsTotal(r.total)
      setSelectedIds((ids) => ids.size
        ? new Set(r.items.filter((r) => ids.has(r.id)).map((r) => r.id))
        : ids)
    } catch (e: any) {
      if (request === listRequest.current) setRunsError(e.message || '运行历史加载失败')
    } finally {
      if (request === listRequest.current) setRunsLoading(false)
    }
  }, [filters, firstPage, hasFilters, page, setPage, sortDir, sortKey])

  const overviewRequest = useRef(0)
  const load = useCallback(async () => {
    const request = ++overviewRequest.current
    setError('')
    setRecentError('')
    // 其中一个接口失败时仍保留另一个可用区域。
    const [overview, history] = await Promise.allSettled([
      statsApi.overview(windowDays, dateRange), firstPage(),
    ])
    if (request !== overviewRequest.current) return
    if (overview.status === 'fulfilled') setData(overview.value)
    else setError(overview.reason?.message || '统计加载失败')
    if (history.status === 'fulfilled') setRecent(history.value.items)
    else setRecentError(history.reason?.message || '最近运行加载失败')
    setLoading(false)
  }, [windowDays, dateRange, firstPage])

  /** W5：导出当前筛选窗口（近 7/30 天或自定义）的运行记录为 CSV。循环拉全量，上限 10000 条。 */
  const [exporting, setExporting] = useState(false)
  const exportCsv = useCallback(async () => {
    if (exporting) return
    setExporting(true)
    try {
      const rows: FlowRun[] = []
      let total = 0
      let offset = 0
      for (;;) {
        const page = await runsApi.list({ ...filters, limit: EXPORT_PAGE, offset })
        total = page.total
        const items = (page.items ?? []) as FlowRun[]
        rows.push(...items)
        if (items.length < EXPORT_PAGE || rows.length >= Math.min(total, EXPORT_MAX_ROWS)) break
        offset += EXPORT_PAGE
      }
      if (rows.length === 0) {
        toast.info('无数据可导出')
        return
      }
      const truncated = total > EXPORT_MAX_ROWS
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
  }, [filters, exporting])

  const handleRangeChange = (v: '1' | '7' | '30' | 'custom') => {
    setRangeMode(v)
    if (v !== 'custom') {
      const next = new URLSearchParams(searchParams)
      next.set('days', v)
      next.delete('start_date')
      next.delete('end_date')
      setSearchParams(next, { replace: true })
      setWindowDays(Number(v))
      setDateRange(undefined)
    } else if (!customStart || !customEnd) {
      setCustomStart(shanghaiDate(1 - windowDays))
      setCustomEnd(shanghaiDate())
    }
  }

  const applyCustom = () => {
    const start = Date.parse(customStart)
    const end = Date.parse(customEnd)
    if (!customStart || !customEnd || !Number.isFinite(start) || !Number.isFinite(end)) {
      toast.error('请选择开始和结束日期')
      return
    }
    const n = (end - start) / 86400000 + 1
    if (n < 1 || n > 90) {
      toast.error(n < 1 ? '结束日期不能早于开始日期' : '每次最多可查看连续 90 天')
      return
    }
    const next = new URLSearchParams(searchParams)
    next.delete('days')
    next.set('start_date', customStart)
    next.set('end_date', customEnd)
    setSearchParams(next, { replace: true })
    setDateRange({ startDate: customStart, endDate: customEnd })
    setWindowDays(n)
  }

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
    setData(null)
    setRecent(null)
    void load()
    return () => { overviewRequest.current++ }
  }, [load])

  useEffect(() => {
    setRuns(null)
    setRunsTotal(0)
    setSelectedIds(new Set())
    void loadRuns()
    return () => { listRequest.current++ }
  }, [loadRuns])

  // 翻一页或输入关键词无需重建推送连接，也不影响其余图表。
  const refreshRef = useRef(refresh)
  useEffect(() => { refreshRef.current = refresh }, [refresh])
  useEffect(() => {
    let scheduled: number | undefined
    const dispose = connectSse(
      (e) => {
        if (!['run.started', 'run.completed', 'run.failed', 'run.cancelled'].includes(e.type)) return
        if (scheduled !== undefined) return
        scheduled = window.setTimeout(() => {
          scheduled = undefined
          refreshRef.current()
        }, 450)
      },
      { onStatusChange: (s) => setSseLive(s === 'open') },
    )
    return () => {
      window.clearTimeout(scheduled)
      dispose()
    }
  }, [])

  useEffect(() => {
    if (sseLive) return
    const t = window.setInterval(() => refreshRef.current(), 30000)
    return () => window.clearInterval(t)
  }, [sseLive])

  // 流程名映射（运行历史表格展示用）
  useEffect(() => {
    flowApi
      .choices()
      .then(setFlows)
      .catch(() => {})
  }, [])

  // Run51-C：Key 列表（运行历史按 Key 筛选下拉选项；空列表 = 无 Key，控件隐藏）
  useEffect(() => {
    apiKeyApi.choices()
      .then(setKeys)
      .catch(() => {})
  }, [])

  /** S2：打开单次运行详情抽屉（先用列表摘要渲染，再拉完整快照） */
  const openRunDetail = useCallback(async (r: FlowRun | number) => {
    const reqId = ++runDetailReqRef.current
    setRunDetailLoading(true)
    setRunDetailError('')
    setRunDetail(typeof r === 'number' ? null : r)
    try {
      const full = await runsApi.get(typeof r === 'number' ? r : r.id)
      if (runDetailReqRef.current !== reqId) return // 已关闭/已被新请求取代：丢弃过期响应
      setRunDetail(full)
    } catch (e: any) {
      if (runDetailReqRef.current !== reqId) return
      if (typeof r === 'number') toast.error(e.message || '无法打开该次运行')
      else setRunDetailError(e.message || '加载失败')
    } finally {
      if (runDetailReqRef.current === reqId) setRunDetailLoading(false)
    }
  }, [])

  // 工作台点开某一条运行时按编号直接读取，不能依赖当前日期或首屏列表是否包含该行。
  const handledRunLink = useRef('')
  useEffect(() => {
    const raw = searchParams.get('run_id')
    if (raw === null) {
      handledRunLink.current = ''
      return
    }
    if (handledRunLink.current === raw) return
    handledRunLink.current = raw
    const next = new URLSearchParams(searchParams)
    next.delete('run_id')
    setSearchParams(next, { replace: true })
    if (/^[1-9][0-9]*$/.test(raw) && Number.isSafeInteger(Number(raw))) void openRunDetail(Number(raw))
    else toast.error('运行编号无效，请从工作台重新打开')
  }, [searchParams, setSearchParams, openRunDetail])

  const s = useMemo(() => data?.summary, [data])
  const navigate = useNavigate()
  const focusedFlow = useMemo(
    () => (focusFlowId && data ? data.top_flows.find((f) => f.flow_id === focusFlowId) : undefined),
    [focusFlowId, data]
  )

  const totalPages = Math.max(1, Math.ceil(runsTotal / PAGE_SIZE))
  const safePage = Math.min(page, totalPages)
  const pageItems = useMemo(() => runs ?? [], [runs])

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
  const selectedRuns = useMemo(() => pageItems.filter(r => selectedIds.has(r.id)), [pageItems, selectedIds])
  const rerunnable = selectedRuns.filter(isRerunnable)
  const openBatchRerun = () => {
    if (!rerunnable.length || rerunSelection || batchDeleting) return
    setRerunSelection({ batch: true, rows: rerunnable, skipped: selectedRuns.filter(r => !isRerunnable(r)) })
  }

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
    setDiffFor(run)
    setDiff(null)
    setDiffError('')
    setDiffLoading(true)
    try {
      const d = await runsApi.diff(run.id)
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
      refresh()
    } catch (e: any) {
      toast.error(`批量删除失败：${e.message || '网络错误'}`)
    } finally {
      setBatchDeleting(false)
    }
  }, [batchDeleteTargets, batchDeleting, refresh])

  /** Run27-B：条件清理——按当前状态筛选删除全部历史（全量，不受本页/窗口限制），确认后执行 */
  const doFilterClear = useCallback(async () => {
    if (!statusFilter || filterClearing) return
    setFilterClearing(true)
    try {
      const r = await runsApi.batchDelete({ filter: { status: statusFilter } })
      toast.success(r.deleted > 0 ? `已清理 ${r.deleted} 条「${STATUS_LABEL[statusFilter] ?? statusFilter}」运行记录` : '没有符合筛选条件的运行记录')
      setFilterClearOpen(false)
      setSelectedIds(new Set())
      refresh()
    } catch (e: any) {
      toast.error(`清理失败：${e.message || '网络错误'}`)
    } finally {
      setFilterClearing(false)
    }
  }, [statusFilter, filterClearing, refresh])

  /** H1：删除单条运行记录（确认弹窗 → 调接口 → 刷新列表与统计） */
  const doDeleteRun = useCallback(async () => {
    if (!deletingRun || deleting) return
    setDeleting(true)
    try {
      await runsApi.remove(deletingRun.id)
      toast.success(`已删除运行记录 #${deletingRun.id}`)
      setDeletingRun(null)
      refresh()
    } catch (e: any) {
      toast.error(e.status === 403 ? '无权删除该运行记录' : `删除失败：${e.message}`)
    } finally {
      setDeleting(false)
    }
  }, [deletingRun, refresh])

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
      refresh()
    } catch (e: any) {
      toast.error(`清理失败：${e.message}`)
    } finally {
      setCleaning(false)
    }
  }, [cleanupKeep, cleanupBefore, refresh])

  const historyRef = useRef<HTMLDivElement>(null)
  const jumpToHistory = () => historyRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' })

  const initialDrill = useRef(['flow_id', 'source', 'node', 'status'].some((key) => searchParams.has(key)))
  // 图表展示整个可见范围。钻取时同步到该图实际日期，清除与这组运行无关的旧筛选。
  const showChartRuns = ({ flowId, source, node, error, period = 'window' }: {
    flowId?: number; source?: string; node?: string; error?: string; period?: ChartPeriod
  }) => {
    const next = new URLSearchParams(searchParams)
    for (const key of ['status', 'source', 'node', 'flow_id']) next.delete(key)
    if (period !== 'window') {
      next.set('days', period)
      next.delete('start_date')
      next.delete('end_date')
      setWindowDays(Number(period))
      setDateRange(undefined)
      setRangeMode(period)
    }
    if (flowId) next.set('flow_id', String(flowId))
    if (source) next.set('source', source)
    if (node) next.set('node', node)
    if (node || error) next.set('status', 'error')
    setFlowFilter(flowId ? String(flowId) : '')
    setSourceFilter(source ?? '')
    setStatusFilter(node || error ? 'error' : '')
    setNodeDrillState(node ?? '')
    setKeyFilter('')
    setKeyword(error?.slice(0, 40) ?? '')
    setDebouncedKeyword(error?.slice(0, 40) ?? '')
    setActiveErrFilter(error ?? null)
    setPaging({ key: '', page: 1 })
    setSearchParams(next, { replace: true })
    // 切换日期时上方的总览会重新加载，等它占位稳定后再滚动。
    if (period !== 'window' && (dateRange || Number(period) !== windowDays)) initialDrill.current = true
    else requestAnimationFrame(jumpToHistory)
  }

  useEffect(() => {
    if (!initialDrill.current || !hasFilters || loading || runsLoading || !historyRef.current) return
    if (data && (data.days !== windowDays || (dateRange && data.window_start !== dateRange.startDate))) return
    initialDrill.current = false
    historyRef.current.scrollIntoView({ block: 'start' })
  }, [loading, runsLoading, hasFilters, data, windowDays, dateRange])

  /* M2：桌面/手机共享主体（统计卡+图表卡+最近运行+历史列表）——两个页面外壳渲染同一份 */
  const monitorSharedBody = (
    <>
      {rangeMode === 'custom' && (
        <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-(--text-2)">
          <span>当前统计、运行历史及导出 · {windowLabel}（上海时间）</span>
          {(dateRange?.startDate !== customStart || dateRange?.endDate !== customEnd) && (
            <span className="text-(--text-warn)">新日期尚未应用</span>
          )}
        </div>
      )}
      {focusFlowId && (
        <div className="card mb-3 mt-3 flex flex-wrap items-center gap-2 border-[var(--accent)]/40 p-3 text-[12px]">
          <span className="font-medium text-[var(--text-info)]">运行历史已筛选流程 #{focusFlowId}，总览统计包含全部可见流程</span>
          {focusedFlow && <span className="text-[var(--text-2)]">· {focusedFlow.flow_name}</span>}
          <button
            onClick={() => changeFlowFilter('')}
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
                sub={[
                  s.rate_limited ? `限流 ${s.rate_limited}` : '',
                  `成功 ${s.success}`, `失败 ${s.failed - (s.cancelled ?? 0)}`,
                  s.cancelled ? `已取消 ${s.cancelled}` : '',
                  s.running ? `运行中 ${s.running}` : '',
                ].filter(Boolean).join(' · ')}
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
                sub="已结束运行的平均用时"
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

            <TrendCard days={trendDays} onDaysChange={setTrendDays} items={trend} problem={trendError} />

            <div className="grid grid-cols-1 gap-x-4 xl:grid-cols-2">
              <ErrorTopCard
                days={errTopDays}
                problem={errProblem}
                onDaysChange={setErrTopDays}
                items={errTop}
                activeError={activeErrFilter}
                onToggle={item => {
                  if (activeErrFilter === item.error) {
                    setKeyword('')
                    setDebouncedKeyword('')
                    setActiveErrFilter(null)
                  } else {
                    showChartRuns({ error: item.error, period: errTopDays })
                  }
                }}
              />
              <NodeFailuresCard
                days={nodeFailDays}
                problem={nodeProblem}
                onDaysChange={setNodeFailDays}
                items={nodeFailures}
                onViewRuns={node => showChartRuns({ node, period: nodeFailDays })}
              />
            </div>
            <DurationDistributionCard
              days={durationDistDays}
              problem={durationProblem}
              onDaysChange={setDurationDistDays}
              data={durationDist}
            />

            <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
              {/* 按天运行量 */}
              <div className="card p-4">
                <div className="mb-3 flex items-center justify-between">
                  <div className="text-[13px] font-medium text-[var(--text)]">按天运行量</div>
                  <StatusLegend cancelled={s.cancelled} />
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
                  <div className="text-[13px] font-medium text-[var(--text)]">运行最多的流程</div>
                  <StatusLegend cancelled={s.cancelled} />
                </div>
                <TopFlowsChart flows={data.top_flows} highlightId={Number(flowFilter)} onPick={id => showChartRuns({ flowId: id })} />
              </div>

              {/* Run58-E：来源分布——每来源次数 + 占比 + 状态混色（ok 绿/失败红/限流黄），
                  随 F6 统计窗口联动（数据来自 /overview sources，无独立端点）。 */}
              <div className="card p-4" data-testid="run58e-source-card">
                <div className="mb-3 flex items-center justify-between">
                  <div className="text-[13px] font-medium text-[var(--text)]">来源分布</div>
                  <StatusLegend cancelled={s.cancelled} running={s.running} />
                </div>
                <SourcesChart sources={data.sources} onPick={source => showChartRuns({ source })} />
              </div>
            </div>

            {/* S2：最近运行（全部来源，点击行查看单次详情抽屉） */}
            <div className="card mt-4 p-4" data-testid="recent-runs">
              <h2 className="mb-3 text-sm font-semibold text-(--text)">最近运行（全部来源）</h2>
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
              上海时间 · {data.window_start} 至 {data.window_end}
            </div>
          </>
      )}
      {/* 运行历史：筛选（状态/流程/时间）+ 表格 + 分页（M2：手机/桌面共享） */}
      {/* overflow-clip 而非 hidden：既裁圆角又不建立滚动容器，批量工具条 sticky 才能吸顶于页面滚动容器 */}
      <div className={`card mt-4 overflow-clip rounded-[14px] ${motionClasses.slideUp}`}>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-3">
          <div>
            <div ref={historyRef} className="flex scroll-mt-5 items-center gap-3 text-[14px] font-semibold text-(--text)">
              运行历史
              {hasFilters && (
                <button type="button" className="text-[12px] font-medium text-(--text-info) hover:underline" onClick={resetFilters}>清除筛选</button>
              )}
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--text-3)]">
              {runsLoading ? '正在获取记录…' : `共 ${runsTotal} 条`} · {windowLabel} · 上海时间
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
                options={['', ...Object.keys(SOURCE_LABEL)]}
                optionLabels={{ '': '全部来源', ...SOURCE_LABEL }}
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
                maxLength={128}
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
                按状态清理全部历史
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
            </span>
            <button
              onClick={openBatchRerun}
              disabled={!!rerunSelection || batchDeleting || !rerunnable.length}
              className="btn btn-primary px-2.5 py-1 text-[11px]"
              title="核对所选失败和限流记录的重跑版本"
              data-testid="btn-batch-rerun"
            >
              重跑 {rerunnable.length} 条
            </button>
            {/* Run27-B：批量删除——确认弹窗列出影响面（状态构成 + 明细列表），防误删 */}
            <button
              onClick={() => setBatchDeleteTargets(pageItems.filter((r) => selectedIds.has(r.id)))}
              disabled={batchDeleting || !!rerunSelection}
              className="btn px-2.5 py-1 text-[11px] !border-[var(--danger)]/50 !text-[var(--danger)] hover:!bg-[var(--danger-soft)]"
              title="删除选中的运行记录（不可恢复，含结果快照 / 节点输出）"
              data-testid="btn-batch-delete"
            >
              {batchDeleting ? '删除中…' : `删除 ${selectedIds.size} 条`}
            </button>
            <button
              onClick={() => setSelectedIds(new Set())}
              disabled={!!rerunSelection || batchDeleting}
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
        ) : pageItems.length === 0 ? (
          <div className="p-4">
            <EmptyState
              bare
              compact
              title="没有符合条件的运行记录"
              description={
                hasFilters
                  ? '可以清除筛选条件，或查看其他日期。'
                  : '窗口内还没有运行记录。去「流程」页试运行，或发布后调用开放端口，记录会出现在这里。'
              }
              action={
                hasFilters ? (
                  <button
                    onClick={resetFilters}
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
                共 {runsTotal} 条 · 第 {safePage} / {totalPages} 页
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
                              setRerunSelection({ batch: false, rows: [r], skipped: [] })
                            }}
                            disabled={!!rerunSelection || batchDeleting || r.status === 'running'}
                            title={r.status === 'running' ? '该记录仍在运行' : '核对版本和参数后重跑'}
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
                  共 {runsTotal} 条 · 第 {safePage} / {totalPages} 页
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
                disabled={exporting || loading || keyword !== debouncedKeyword}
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
                options={['', ...Object.keys(SOURCE_LABEL)]}
                optionLabels={{ '': '全部来源', ...SOURCE_LABEL }}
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
                按状态清理全部历史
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
              maxLength={128}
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
                onClick={openBatchRerun}
                disabled={!!rerunSelection || batchDeleting || !rerunnable.length}
                className="btn btn-primary min-h-9 flex-1 px-2 py-1.5 text-[12px]"
                data-testid="btn-batch-rerun"
              >
                重跑 {rerunnable.length}
              </button>
              <button
                onClick={() => setBatchDeleteTargets(pageItems.filter((r) => selectedIds.has(r.id)))}
                disabled={batchDeleting || !!rerunSelection}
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
        {runDetailLoading && !runDetail && (
          <Modal title="运行详情" onClose={() => { runDetailReqRef.current++; setRunDetailLoading(false) }}>
            <div className="py-4 text-sm text-(--text-2)" role="status">正在读取该次运行的详情…</div>
          </Modal>
        )}
        {runDetail && (
          <RunDetailDrawer
            run={runDetail}
            loading={runDetailLoading}
            error={runDetailError}
            onRetry={() => runDetail && openRunDetail(runDetail)}
            onClose={() => {
              // Run44-A：先使在途 openRunDetail 请求失效（Esc/遮罩关闭时响应可能尚未落地）
              runDetailReqRef.current++
              setRunDetailLoading(false)
              setRunDetail(null)
            }}
            onCancelled={() => {
              // L2：抽屉里取消成功后关闭抽屉并刷新（SSE/轮询双路径兜底）
              runDetailReqRef.current++
              setRunDetailLoading(false)
              setRunDetail(null)
              refresh()
            }}
            onRerun={refresh}
          />
        )}

        {rerunSelection && (
          <RerunDialog
            selection={rerunSelection}
            onClose={() => setRerunSelection(null)}
            onFinish={() => {
              if (rerunSelection.batch) setSelectedIds(new Set())
              refreshRef.current()
            }}
          />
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
            title="按状态清理全部历史"
            danger
            confirmText="确认清理"
            message={
              <>
                将删除全部「<span className="font-medium">{STATUS_LABEL[statusFilter] ?? statusFilter}</span>」
                状态的历史运行。<strong>日期、流程、来源、Key、节点和关键词都不会限制删除范围。</strong>
                运行详情、快照和节点输出也会永久删除。只清理部分记录时，请取消并勾选对应行。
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

  const desktopLayout = !isMobile && (
      <div className="mx-auto max-w-6xl p-6" data-testid="monitor-page">
        <div className="page-head">
          <div>
            <h1 className="text-lg font-bold text-[var(--text)]">运行监控</h1>
            <p className="mb-0 mt-0.5 text-xs text-[var(--text-3)]">
              {windowLabel} · 上海时间 · {sseLive ? '实时更新' : '每 30 秒刷新'}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className="btn" onClick={jumpToHistory}>查看运行历史</button>
            <button onClick={refresh} className="btn btn-ghost px-3" disabled={loading}>
              {loading ? '刷新中…' : '刷新'}
            </button>
            <button onClick={exportCsv} className="btn btn-ghost px-3" disabled={exporting || loading || keyword !== debouncedKeyword}>
              {exporting ? '导出中…' : hasFilters ? '导出筛选结果' : '导出 CSV'}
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
      </div>
  )

  // 弹窗与布局保持同级，切换屏幕宽度时保留核对结果和进行中的批量提交。
  return <>{isMobile ? mobileLayout : desktopLayout}{dialogs}</>
}
