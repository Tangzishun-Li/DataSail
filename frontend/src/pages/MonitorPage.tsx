import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { runsApi, statsApi } from '../api/client'
import { toast } from '../lib/toast'
import EmptyState from '../components/EmptyState'
import { SkeletonBlock } from '../components/Skeleton'
import { Segmented } from '../components/ui'
import type { FlowRun, StatsOverview } from '../types'

// 运行监控页：全部图表用 CSS 自绘（零新依赖），数据来自 /api/stats/overview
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
}

const STATUS_LABEL: Record<string, string> = {
  ok: '成功',
  error: '失败',
  rate_limited: '限流',
}

/* ---------- W5 CSV 导出：前端拼 CSV（UTF-8 带 BOM，Excel 打开中文不乱码） ---------- */
const EXPORT_MAX_ROWS = 10000 // 导出条数上限
const EXPORT_PAGE = 500 // 后端单页上限

const csvCell = (v: string | number) => `"${String(v).replace(/"/g, '""')}"`

const fmtCsvTime = (iso?: string | null) => {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`
}

const buildCsv = (rows: FlowRun[]) => {
  const header = ['时间', '流程名', '版本', '状态', '行数', '耗时(ms)', '触发方式']
  const lines = [header.map(csvCell).join(',')]
  for (const r of rows) {
    lines.push(
      [
        csvCell(fmtCsvTime(r.created_at)),
        csvCell(r.flow_name || (r.flow_id ? `#${r.flow_id}` : '')),
        csvCell(r.version),
        csvCell(STATUS_LABEL[r.status] ?? r.status),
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

function StatCard({ label, value, sub, tone }: { label: string; value: string; sub: string; tone?: 'green' | 'red' | 'amber' | 'blue' }) {
  const color =
    tone === 'green' ? 'text-[#86efac]' : tone === 'red' ? 'text-[#fca5a5]' : tone === 'amber' ? 'text-[#fcd34d]' : 'text-[#e4e4e7]'
  return (
    <div className="card flex-1 p-4">
      <div className="text-[11px] text-[#6f6f78]">{label}</div>
      <div className={`mt-1 text-[26px] font-bold leading-none ${color}`}>{value}</div>
      <div className="mt-1.5 text-[11px] text-[#6f6f78]">{sub}</div>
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
            {i % step === 0 && <div className="mt-1 truncate text-[9px] text-[#6f6f78]">{fmtDay(d.date)}</div>}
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
            <div className="w-full rounded-[2px] bg-[#3b82f6]/80" style={{ height: `${h}%` }} />
            {i % step === 0 && <div className="mt-1 truncate text-[9px] text-[#6f6f78]">{fmtDay(d.date)}</div>}
          </div>
        )
      })}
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
    return <div className="py-10 text-center text-[13px] text-[#6f6f78]">窗口内还没有任何运行记录。去「流程」页试运行，或发布后调用开放端口吧。</div>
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
              highlighted ? 'bg-[#3b82f6]/10 ring-1 ring-[#3b82f6]/60' : ''
            }`}
          >
            <div className="w-44 shrink-0 truncate text-[12px] text-[#d4d4d8]" title={`${f.flow_name}（ID #${f.flow_id}）`}>
              {f.flow_name}
            </div>
            <div className="flex h-4 flex-1 overflow-hidden rounded-[3px] bg-[#232327]" title={`${f.flow_name}：${f.runs} 次（失败 ${f.failures}）`}>
              <div style={{ width: `${(ok / max) * 100}%`, background: C.ok }} />
              {f.failures > 0 && <div style={{ width: `${(f.failures / max) * 100}%`, background: C.fail }} />}
            </div>
            <div className="w-28 shrink-0 text-right text-[11px] text-[#a1a1aa]">
              <span className="font-medium text-[#e4e4e7]">{f.runs} 次</span> · 成功率 {fmtPct(f.success_rate)}
            </div>
            <div className="w-16 shrink-0 text-right font-mono text-[11px] text-[#6f6f78]">{fmtMs(f.avg_duration_ms)}</div>
          </div>
        )
      })}
    </div>
  )
}

/* 来源分布：三格 + 比例条 */
function SourcesChart({ sources }: { sources: StatsOverview['sources'] }) {
  const total = sources.reduce((s, x) => s + x.runs, 0)
  if (total === 0) {
    return <div className="py-10 text-center text-[13px] text-[#6f6f78]">暂无运行记录</div>
  }
  return (
    <div>
      <div className="grid grid-cols-3 gap-3">
        {sources.map((s) => (
          <div key={s.source} className="rounded-lg border border-[#333338] bg-[#232327] p-3 text-center">
            <div className="text-[11px] text-[#6f6f78]">{SOURCE_LABEL[s.source] ?? s.source}</div>
            <div className="mt-1 text-[22px] font-bold text-[#e4e4e7]">{s.runs}</div>
            <div className="text-[10px] text-[#6f6f78]">{total ? fmtPct(s.runs / total) : '—'}</div>
          </div>
        ))}
      </div>
      <div className="mt-3 flex h-2.5 overflow-hidden rounded-[3px] bg-[#232327]">
        {sources.map((s) =>
          s.runs > 0 ? (
            <div
              key={s.source}
              style={{
                width: `${(s.runs / total) * 100}%`,
                background: s.source === 'open' ? '#3b82f6' : s.source === 'debug' ? '#22c55e' : '#a78bfa',
              }}
            />
          ) : null
        )}
      </div>
    </div>
  )
}

export default function MonitorPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [days, setDays] = useState<'7' | '30'>('7')
  const [data, setData] = useState<StatsOverview | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)

  // 从 /monitor?flow_id=N 进入时聚焦该流程（来自定时任务「最近运行」弹窗的「查看运行趋势」）
  const focusFlowId = useMemo(() => {
    const v = searchParams.get('flow_id')
    const n = v ? Number(v) : NaN
    return Number.isFinite(n) && n > 0 ? n : undefined
  }, [searchParams])

  const load = useCallback(async () => {
    try {
      setError('')
      const d = await statsApi.overview(Number(days))
      setData(d)
    } catch (e: any) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [days])

  /** W5：导出当前筛选窗口（近 7/30 天）的运行记录为 CSV。循环拉全量，上限 10000 条。 */
  const [exporting, setExporting] = useState(false)
  const exportCsv = useCallback(async () => {
    if (exporting) return
    setExporting(true)
    try {
      const rows: FlowRun[] = []
      let offset = 0
      for (;;) {
        const page = await runsApi.list({ limit: EXPORT_PAGE, offset, days: Number(days) })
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
  }, [days, exporting])

  useEffect(() => {
    setLoading(true)
    load()
    const t = setInterval(load, 30000) // 监控页 30s 自动刷新
    return () => clearInterval(t)
  }, [load])

  const s = useMemo(() => data?.summary, [data])
  const navigate = useNavigate()
  const focusedFlow = useMemo(
    () => (focusFlowId && data ? data.top_flows.find((f) => f.flow_id === focusFlowId) : undefined),
    [focusFlowId, data]
  )

  // D4：监控页无数据 → 引导去试运行
  if (data && s && s.runs === 0) {
    return (
      <div className="mx-auto max-w-6xl p-6">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-lg font-bold text-[#e4e4e7]">运行监控</h1>
            <p className="mb-0 mt-0.5 text-xs text-[#6f6f78]">
              聚合运行历史（开放端口 / 试运行 / 定时任务），按 Asia/Shanghai 自然日统计；每 30 秒自动刷新。
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button onClick={exportCsv} className="btn btn-ghost px-3" disabled={exporting || loading}>
              {exporting ? '导出中…' : '导出 CSV'}
            </button>
            <Segmented
              value={days}
              options={[
                { value: '7', label: '近 7 天' },
                { value: '30', label: '近 30 天' },
              ]}
              onChange={setDays}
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

  return (
    <div className="mx-auto max-w-6xl p-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold text-[#e4e4e7]">运行监控</h1>
          <p className="mb-0 mt-0.5 text-xs text-[#6f6f78]">
            聚合运行历史（开放端口 / 试运行 / 定时任务），按 Asia/Shanghai 自然日统计；每 30 秒自动刷新。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button onClick={load} className="btn btn-ghost px-3" disabled={loading}>
            {loading ? '刷新中…' : '刷新'}
          </button>
          <button onClick={exportCsv} className="btn btn-ghost px-3" disabled={exporting || loading}>
            {exporting ? '导出中…' : '导出 CSV'}
          </button>
          <Segmented
            value={days}
            options={[
              { value: '7', label: '近 7 天' },
              { value: '30', label: '近 30 天' },
            ]}
            onChange={setDays}
          />
        </div>
      </div>

      {/* 来自定时任务「最近运行」的一键跳转：聚焦该流程 */}
      {focusFlowId && (
        <div className="card mb-4 mt-4 flex flex-wrap items-center gap-2 border-[#3b82f6]/40 p-3 text-[13px]">
          <span className="font-medium text-[#93c5fd]">正在查看流程 #{focusFlowId} 的运行趋势</span>
          {focusedFlow && <span className="text-[#a1a1aa]">· {focusedFlow.flow_name}</span>}
          {!focusedFlow && data && (
            <span className="text-[#f59e0b]">· 该流程不在当前窗口 Top 10（运行量较少或暂无记录）</span>
          )}
          <button
            onClick={() => setSearchParams({})}
            className="ml-auto rounded-md border border-[#333338] bg-[#232327] px-2.5 py-1 text-[11px] text-[#d4d4d8] transition-colors hover:bg-[#2b2b30]"
          >
            清除聚焦
          </button>
        </div>
      )}

      {error && (
        <div className="card mb-4 mt-4 border-[#ef4444]/40 p-3 text-[13px] text-[#fca5a5]">
          {error}
          <button className="float-right text-[11px] text-[#fca5a5]/60 hover:text-[#fca5a5]" onClick={() => setError('')}>
            关闭
          </button>
          <button className="float-right mr-3 rounded border border-[#ef4444]/40 px-1.5 py-0.5 text-[11px] hover:bg-[#ef4444]/10" onClick={load}>
            重试
          </button>
        </div>
      )}

      {!data && !error && (
        <div className="mt-4 space-y-4" data-testid="skeleton" role="status" aria-busy="true" aria-label="加载中">
          {/* 总览卡片骨架 */}
          <div className="flex flex-wrap gap-3">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="card flex-1 p-4">
                <SkeletonBlock className="h-3 w-16" />
                <SkeletonBlock className="mt-2 h-7 w-20" />
                <SkeletonBlock className="mt-2 h-3 w-24" />
              </div>
            ))}
          </div>
          {/* 图表卡片骨架 */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="card p-4">
              <SkeletonBlock className="h-3.5 w-24" />
              <SkeletonBlock className="mt-4 h-36 w-full" />
            </div>
            <div className="card p-4">
              <SkeletonBlock className="h-3.5 w-28" />
              <SkeletonBlock className="mt-4 h-36 w-full" />
            </div>
            <div className="card p-4">
              <SkeletonBlock className="h-3.5 w-32" />
              <div className="mt-4 space-y-3">
                {[0, 1, 2].map((i) => (
                  <SkeletonBlock key={i} className="h-4 w-full" />
                ))}
              </div>
            </div>
            <div className="card p-4">
              <SkeletonBlock className="h-3.5 w-20" />
              <SkeletonBlock className="mt-4 h-20 w-full" />
            </div>
          </div>
        </div>
      )}

      {data && s && (
        <>
          {/* 总览卡片 */}
          <div className="mt-4 flex flex-wrap gap-3">
            <StatCard label="总运行次数" value={String(s.runs)} sub={`成功 ${s.success} · 失败 ${s.failed}`} />
            <StatCard label="成功率" value={fmtPct(s.success_rate)} sub="成功次数 / 总运行" tone={s.success_rate >= 0.95 ? 'green' : s.success_rate >= 0.8 ? 'amber' : 'red'} />
            <StatCard label="平均耗时" value={fmtMs(s.avg_duration_ms)} sub="窗口内全部运行均值" tone="blue" />
            <StatCard label="限流次数" value={String(s.rate_limited)} sub="超出 API Key 每分钟配额" tone={s.rate_limited > 0 ? 'amber' : undefined} />
          </div>

          <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
            {/* 按天运行量 */}
            <div className="card p-4">
              <div className="mb-3 flex items-center justify-between">
                <div className="text-[13px] font-medium text-[#e4e4e7]">按天运行量</div>
                <div className="flex items-center gap-3 text-[10px] text-[#6f6f78]">
                  <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.ok }} />成功</span>
                  <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.fail }} />失败</span>
                  <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.limit }} />限流</span>
                </div>
              </div>
              <DailyRunsChart daily={data.daily} />
            </div>

            {/* 按天平均耗时 */}
            <div className="card p-4">
              <div className="mb-3 text-[13px] font-medium text-[#e4e4e7]">按天平均耗时</div>
              <DailyDurationChart daily={data.daily} />
            </div>

            {/* Top 流程 */}
            <div className="card p-4">
              <div className="mb-3 flex items-center justify-between">
                <div className="text-[13px] font-medium text-[#e4e4e7]">Top 流程（调用量 / 失败数）</div>
                <div className="flex items-center gap-3 text-[10px] text-[#6f6f78]">
                  <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.ok }} />成功</span>
                  <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: C.fail }} />失败</span>
                </div>
              </div>
              <TopFlowsChart flows={data.top_flows} highlightId={focusFlowId} />
            </div>

            {/* 来源分布 */}
            <div className="card p-4">
              <div className="mb-3 text-[13px] font-medium text-[#e4e4e7]">来源分布</div>
              <SourcesChart sources={data.sources} />
            </div>
          </div>

          <div className="mt-3 text-right text-[10px] text-[#6f6f78]">
            统计窗口：{data.window_start} ~ {data.window_end}
          </div>
        </>
      )}
    </div>
  )
}
