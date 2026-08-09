import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { runsApi, statsApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import RunDetailDrawer from '../components/RunDetailDrawer'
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
}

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

  // S2：最近运行列表（全部来源，点行进详情抽屉）
  const [recent, setRecent] = useState<FlowRun[] | null>(null)
  const [recentError, setRecentError] = useState('')
  const [runDetail, setRunDetail] = useState<FlowRun | null>(null)
  const [runDetailLoading, setRunDetailLoading] = useState(false)
  const [runDetailError, setRunDetailError] = useState('')

  // 从 /monitor?flow_id=N 进入时聚焦该流程（来自定时任务「最近运行」弹窗的「查看运行趋势」）
  const focusFlowId = useMemo(() => {
    const v = searchParams.get('flow_id')
    const n = v ? Number(v) : NaN
    return Number.isFinite(n) && n > 0 ? n : undefined
  }, [searchParams])

  const load = useCallback(async () => {
    try {
      setError('')
      setRecentError('')
      const [d, runs] = await Promise.all([statsApi.overview(Number(days)), runsApi.list(undefined, 20)])
      setData(d)
      setRecent(runs.items ?? [])
    } catch (e: any) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }, [days])

  useEffect(() => {
    setLoading(true)
    load()
    const t = setInterval(load, 30000) // 监控页 30s 自动刷新
    return () => clearInterval(t)
  }, [load])

  /** S2：打开单次运行详情抽屉（先用列表摘要渲染，再拉完整快照） */
  const openRunDetail = useCallback(async (r: FlowRun) => {
    setRunDetailLoading(true)
    setRunDetailError('')
    setRunDetail(r)
    try {
      const full = await runsApi.get(r.id)
      setRunDetail(full)
    } catch (e: any) {
      setRunDetailError(e.message || '加载失败')
    } finally {
      setRunDetailLoading(false)
    }
  }, [])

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
          <Segmented
            value={days}
            options={[
              { value: '7', label: '近 7 天' },
              { value: '30', label: '近 30 天' },
            ]}
            onChange={setDays}
          />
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

          {/* S2：最近运行（全部来源，点击行查看单次详情抽屉） */}
          <div className="card mt-4 p-4" data-testid="recent-runs">
            <div className="mb-3 flex items-center justify-between">
              <div className="text-[13px] font-medium text-[#e4e4e7]">最近运行（全部来源）</div>
              <div className="text-[10px] text-[#6f6f78]">点击行查看脱敏参数 / 响应预览 / 耗时</div>
            </div>
            {recentError ? (
              <div className="rounded-md border border-[#ef4444]/40 p-3 text-[12px] text-[#fca5a5]">
                最近运行加载失败：{recentError}
              </div>
            ) : recent === null ? (
              <div className="space-y-2">
                {[0, 1, 2].map((i) => (
                  <SkeletonBlock key={i} className="h-8 w-full" />
                ))}
              </div>
            ) : recent.length === 0 ? (
              <div className="py-8 text-center text-[12px] text-[#6f6f78]">暂无运行记录</div>
            ) : (
              <div className="overflow-x-auto rounded-md border border-[#333338]">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-[#333338] bg-[#232327] text-[10px] uppercase tracking-wider text-[#6f6f78]">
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
                        className="cursor-pointer border-b border-[#26262b] transition-colors last:border-0 hover:bg-[#232327]"
                        onClick={() => openRunDetail(r)}
                        title="点击查看运行详情（脱敏参数/响应预览/耗时）"
                      >
                        <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-[#a1a1aa]">
                          {r.created_at ? new Date(r.created_at).toLocaleString() : '—'}
                        </td>
                        <td className="max-w-[180px] truncate px-3 py-2 text-[#d4d4d8]" title={r.flow_name ?? `#${r.flow_id}`}>
                          {r.flow_name ?? (r.flow_id ? `#${r.flow_id}` : '—')}
                        </td>
                        <td className="px-3 py-2">
                          <span className={`badge ${r.source === 'debug' ? '' : r.source === 'schedule' ? 'badge-violet' : r.source === 'webhook' ? 'badge-amber' : 'badge-blue'}`}>
                            {SOURCE_LABEL[r.source] ?? r.source}
                          </span>
                        </td>
                        <td className="px-3 py-2">
                          {r.status === 'ok' && <span className="text-[#86efac]">成功</span>}
                          {r.status === 'error' && <span className="text-[#fca5a5]">失败</span>}
                          {r.status === 'rate_limited' && <span className="text-[#fcd34d]">限流</span>}
                        </td>
                        <td className="px-3 py-2 font-mono text-[11px] text-[#a1a1aa]">{fmtMs(r.duration_ms)}</td>
                        <td className="px-3 py-2 font-mono text-[11px] text-[#a1a1aa]">{r.row_count}</td>
                        <td className="max-w-[140px] truncate px-3 py-2 font-mono text-[11px] text-[#a1a1aa]" title={r.params_keys.join(', ')}>
                          {r.params_keys.join(', ') || '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="mt-3 text-right text-[10px] text-[#6f6f78]">
            统计窗口：{data.window_start} ~ {data.window_end}
          </div>
        </>
      )}

      {/* S2：单次运行详情抽屉（右侧滑出，遮罩点击/Esc 关闭） */}
      {runDetail && (
        <RunDetailDrawer
          run={runDetail}
          loading={runDetailLoading}
          error={runDetailError}
          onRetry={() => runDetail && openRunDetail(runDetail)}
          onClose={() => setRunDetail(null)}
        />
      )}
    </div>
  )
}
