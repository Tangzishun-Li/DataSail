import { useEffect, useState, useCallback, useRef } from 'react'
import { useParams, Link } from 'react-router-dom'
import { formsApi, departmentsApi } from '../api/client'
import { connectSse, type SseEvent } from '../lib/sse'
import EmptyState from '../components/EmptyState'
import { fmtTime } from '../lib/time'
import { toast } from '../lib/toast'
import type { FormListItem, FormResponseItem, FormFieldStats, DepartmentNode } from '../types'

const PAGE_SIZE = 20

// ---------------------------------------------------------------------------
// Pure-CSS chart components (no chart library)
// ---------------------------------------------------------------------------

/** Horizontal bar chart for select/radio/multiselect/checkbox */
function BarChart({ distribution }: { distribution: Record<string, number> }) {
  const entries = Object.entries(distribution).filter(([, c]) => c > 0).sort((a, b) => b[1] - a[1])
  if (!entries.length) return <span className="text-[11px] text-[var(--text-3)]">暂无数据</span>
  const maxCount = Math.max(...entries.map(([, c]) => c), 1)
  return (
    <div className="flex flex-col gap-1">
      {entries.map(([label, count]) => (
        <div key={label} className="flex items-center gap-2">
          <span className="w-28 shrink-0 truncate text-[11px] text-[var(--text-2)]" title={label}>{label}</span>
          <div className="relative h-4 flex-1 overflow-hidden rounded bg-[var(--bg2)]">
            <div
              className="absolute inset-y-0 left-0 rounded bg-[var(--accent)]/70 transition-[width]"
              style={{ width: `${(count / maxCount) * 100}%` }}
            />
          </div>
          <span className="w-8 shrink-0 text-right text-[11px] text-[var(--text-3)]">{count}</span>
        </div>
      ))}
    </div>
  )
}

/** Star distribution bar chart for rating (1-5) */
function RatingChart({ distribution, avg }: { distribution: Record<string, number>; avg: number }) {
  const entries = ['5', '4', '3', '2', '1']
  const total = entries.reduce((s, k) => s + (distribution[k] || 0), 0)
  if (!total) return <span className="text-[11px] text-[var(--text-3)]">暂无数据</span>
  const maxCount = Math.max(...entries.map((k) => distribution[k] || 0), 1)
  return (
    <div className="flex flex-col gap-1">
      {entries.map((star) => {
        const count = distribution[star] || 0
        return (
          <div key={star} className="flex items-center gap-2">
            <span className="w-12 shrink-0 text-right text-[11px] text-[var(--text-2)]">{star} ★</span>
            <div className="relative h-4 flex-1 overflow-hidden rounded bg-[var(--bg2)]">
              <div
                className="absolute inset-y-0 left-0 rounded transition-[width]"
                style={{
                  width: `${(count / maxCount) * 100}%`,
                  backgroundColor: `color-mix(in srgb, var(--accent) 70%, transparent)`,
                }}
              />
            </div>
            <span className="w-8 shrink-0 text-right text-[11px] text-[var(--text-3)]">{count}</span>
          </div>
        )
      })}
      <div className="mt-1 text-[11px] text-[var(--text-3)]">
        平均 <span className="font-medium text-[var(--text-2)]">{avg}</span> 分 · {total} 条
      </div>
    </div>
  )
}

/** Histogram for number fields */
function NumberChart({ stats }: { stats: Record<string, any> }) {
  const buckets: { range: string; count: number }[] = stats.distribution || []
  if (!buckets.length) return <span className="text-[11px] text-[var(--text-3)]">暂无数据</span>
  const maxCount = Math.max(...buckets.map((b) => b.count), 1)
  return (
    <div className="flex flex-col gap-1">
      <div className="mb-1 flex gap-3 text-[11px] text-[var(--text-3)]">
        <span>最小 <b className="text-[var(--text-2)]">{stats.min}</b></span>
        <span>最大 <b className="text-[var(--text-2)]">{stats.max}</b></span>
        <span>均值 <b className="text-[var(--text-2)]">{stats.avg}</b></span>
        <span>中位 <b className="text-[var(--text-2)]">{stats.median}</b></span>
      </div>
      {buckets.map((b) => (
        <div key={b.range} className="flex items-center gap-2">
          <span className="w-28 shrink-0 truncate text-[11px] text-[var(--text-2)]" title={b.range}>{b.range}</span>
          <div className="relative h-4 flex-1 overflow-hidden rounded bg-[var(--bg2)]">
            <div
              className="absolute inset-y-0 left-0 rounded bg-[var(--accent)]/70 transition-[width]"
              style={{ width: `${(b.count / maxCount) * 100}%` }}
            />
          </div>
          <span className="w-8 shrink-0 text-right text-[11px] text-[var(--text-3)]">{b.count}</span>
        </div>
      ))}
    </div>
  )
}

/** Word frequency tags for text fields */
function TextChart({ top }: { top: { value: string; count: number }[] }) {
  if (!top.length) return <span className="text-[11px] text-[var(--text-3)]">暂无数据</span>
  const maxCount = Math.max(...top.map((t) => t.count), 1)
  return (
    <div className="flex flex-wrap gap-2">
      {top.map((t) => {
        // Scale font-size from 11px (min) to 20px (max) based on frequency
        const ratio = t.count / maxCount
        const fontSize = 11 + ratio * 9
        const opacity = 0.5 + ratio * 0.5
        return (
          <span
            key={t.value}
            className="inline-block rounded bg-[var(--bg2)] px-2 py-0.5 text-[var(--text)]"
            style={{ fontSize: `${fontSize}px`, opacity }}
            title={`${t.value}: ${t.count} 次`}
          >
            {t.value}
          </span>
        )
      })}
    </div>
  )
}

/** Per-field stats card — renders the right chart by field type */
function FieldStatsCard({ field }: { field: FormFieldStats }) {
  const { type, stats, label } = field
  let chart: React.ReactNode = null

  if (type === 'select' || type === 'radio' || type === 'multiselect' || type === 'checkbox') {
    chart = <BarChart distribution={stats.distribution || {}} />
  } else if (type === 'rating') {
    chart = <RatingChart distribution={stats.distribution || {}} avg={stats.avg ?? 0} />
  } else if (type === 'number') {
    chart = <NumberChart stats={stats} />
  } else if (type === 'text' || type === 'textarea' || type === 'email' || type === 'phone' || type === 'url' || type === 'id_card' || type === 'date' || type === 'datetime') {
    chart = <TextChart top={stats.top || []} />
  } else {
    return null // Unknown type — skip
  }

  const answered = stats.answered ?? 0
  const total = stats.total ?? 0

  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
      <div className="mb-2 flex items-center justify-between">
        <h4 className="text-[12px] font-medium text-[var(--text)]">{label}</h4>
        <span className="text-[10px] text-[var(--text-3)]">{answered}/{total} 已填写</span>
      </div>
      {chart}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Collapsible stats panel
// ---------------------------------------------------------------------------

function ResponseStatsPanel({ formId }: { formId: number }) {
  const [statsData, setStatsData] = useState<FormFieldStats[]>([])
  const [loading, setLoading] = useState(false)
  const [expanded, setExpanded] = useState(false)

  const loadStats = useCallback(async () => {
    if (statsData.length > 0 || loading) return // Already loaded or loading
    setLoading(true)
    try {
      const res = await formsApi.getStats(formId)
      setStatsData(res.fields || [])
    } catch {
      // Silently fail — stats are optional
    } finally {
      setLoading(false)
    }
  }, [formId, statsData.length, loading])

  const toggle = () => {
    if (!expanded) loadStats()
    setExpanded((v) => !v)
  }

  // Filter out fields with no meaningful data (answered = 0)
  const visibleFields = statsData.filter((f) => (f.stats.answered ?? 0) > 0)

  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)]">
      <button
        onClick={toggle}
        className="flex w-full items-center justify-between px-4 py-3 text-left"
      >
        <div className="flex items-center gap-2">
          <span className="text-[13px] font-medium text-[var(--text)]">📊 统计图表</span>
          {!expanded && statsData.length > 0 && (
            <span className="text-[11px] text-[var(--text-3)]">{visibleFields.length} 个字段</span>
          )}
        </div>
        <span className="text-[11px] text-[var(--text-3)]">
          {expanded ? '收起 ▲' : '展开 ▼'}
        </span>
      </button>
      {expanded && (
        <div className="border-t border-[var(--border)] px-4 pb-4 pt-3">
          {loading && (
            <div className="flex items-center justify-center py-6">
              <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
            </div>
          )}
          {!loading && visibleFields.length === 0 && (
            <p className="py-4 text-center text-[12px] text-[var(--text-3)]">暂无可统计数据</p>
          )}
          {!loading && visibleFields.length > 0 && (
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
              {visibleFields.map((f) => (
                <FieldStatsCard key={f.id} field={f} />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Main page
// ---------------------------------------------------------------------------

export default function FormResponsesPage() {
  const { id } = useParams<{ id: string }>()
  const formId = Number(id)
  const [form, setForm] = useState<FormListItem | null>(null)
  const [responses, setResponses] = useState<FormResponseItem[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [expandedId, setExpandedId] = useState<number | null>(null)
  const [sseConnected, setSseConnected] = useState(false)
  const [departments, setDepartments] = useState<DepartmentNode[]>([])
  const [deptFilter, setDeptFilter] = useState<number | ''>('')
  const responsesRef = useRef(responses)
  responsesRef.current = responses

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const params: any = { page, page_size: PAGE_SIZE }
      if (deptFilter !== '') params.department_id = deptFilter
      const [formRes, respRes] = await Promise.all([
        formsApi.get(formId),
        formsApi.listResponses(formId, params),
      ])
      setForm(formRes)
      setResponses(respRes.items)
      setTotal(respRes.total)
    } catch (e: any) {
      setError(e?.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [formId, page, deptFilter])

  useEffect(() => { load() }, [load])

  // 加载部门树（用于筛选下拉）
  useEffect(() => {
    departmentsApi.list().then(setDepartments).catch(() => {})
  }, [])

  // SSE 实时推送：新回复到达时自动 prepend 到列表
  useEffect(() => {
    if (!formId) return
    const disconnect = connectSse((event: SseEvent) => {
      if (event.type !== 'form_response.created') return
      const d = event.data
      if (d.form_id !== formId) return

      // 构造新回复对象
      const newResp: FormResponseItem = {
        id: d.response_id,
        answers: d.answers || {},
        files: null,
        status: d.status || 'submitted',
        created_at: d.created_at || event.created_at,
      }

      // 仅在第 1 页时 prepend（其他页跳过，避免混乱）
      if (page === 1) {
        setResponses((prev) => {
          // 去重（防止 SSE 重连补发导致重复）
          if (prev.some((r) => r.id === newResp.id)) return prev
          return [newResp, ...prev].slice(0, PAGE_SIZE)
        })
      }
      setTotal((prev) => prev + 1)
      toast.success('收到新回复')
    }, {
      onStatusChange: (status) => setSseConnected(status === 'open'),
    })
    return disconnect
  }, [formId, page])

  const totalPages = Math.ceil(total / PAGE_SIZE)
  const fields = form?.definition?.fields || []

  if (loading && !form) {
    return (
      <div className="flex h-full items-center justify-center">
        <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
      </div>
    )
  }

  if (error) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 p-5">
        <p className="text-[13px] text-red-400">{error}</p>
        <Link to="/forms" className="text-[12px] text-[var(--accent)] hover:underline">← 返回列表</Link>
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col gap-4 p-5">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <Link to="/forms" className="text-[12px] text-[var(--accent)] hover:underline">← 返回列表</Link>
          <div>
            <h1 className="text-[15px] font-semibold text-[var(--text)]">
              {form?.title || form?.name || '表单回复'}
            </h1>
            <p className="mt-0.5 text-[12px] text-[var(--text-3)]">
              共 {total} 条回复
              {sseConnected && (
                <span className="ml-2 inline-block h-1.5 w-1.5 rounded-full bg-emerald-400" title="实时推送已连接" />
              )}
            </p>
          </div>
        </div>
        {form && (
          <a
            href={formsApi.exportCsvUrl(formId)}
            target="_blank"
            rel="noopener noreferrer"
            onClick={(e) => {
              // fetch with auth
              e.preventDefault()
              const url = formsApi.exportCsvUrl(formId)
              fetch(url, {
                headers: { Authorization: `Bearer ${localStorage.getItem('datasail_token') || ''}` },
              }).then((r) => {
                if (!r.ok) throw new Error('导出失败')
                return r.blob()
              }).then((blob) => {
                const a = document.createElement('a')
                a.href = URL.createObjectURL(blob)
                a.download = `${form?.name || 'form'}_responses.csv`
                a.click()
                URL.revokeObjectURL(a.href)
                toast.success('CSV 已导出')
              }).catch((e2: any) => toast.error(e2?.message || '导出失败'))
            }}
            className="btn btn-ghost text-[12px]"
          >
            导出 CSV
          </a>
        )}
      </div>

      {/* Stats panel (collapsible) */}
      {total > 0 && <ResponseStatsPanel formId={formId} />}

      {/* 部门筛选 + 部门统计入口 */}
      <div className="flex items-center gap-3">
        {departments.length > 0 && (
          <select
            value={deptFilter}
            onChange={(e) => {
              setDeptFilter(e.target.value === '' ? '' : Number(e.target.value))
              setPage(1)
            }}
            className="input h-8 w-48 text-[12px]"
          >
            <option value="">全部部门</option>
            {departments.map((d) => (
              <option key={d.id} value={d.id}>{d.path}</option>
            ))}
          </select>
        )}
        <Link
          to={`/forms/${formId}/departments`}
          className="btn btn-ghost text-[12px]"
        >
          📊 部门统计
        </Link>
      </div>

      {/* Response list */}
      {!loading && responses.length === 0 && (
        <EmptyState title="暂无回复" description="表单发布后，用户提交的回复将显示在这里" />
      )}

      {responses.length > 0 && (
        <div className="flex flex-col gap-2">
          {responses.map((r) => (
            <div
              key={r.id}
              className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] transition-colors hover:border-[var(--accent)]/30"
            >
              <button
                onClick={() => setExpandedId(expandedId === r.id ? null : r.id)}
                className="flex w-full items-center justify-between px-4 py-3 text-left"
              >
                <div className="flex items-center gap-3">
                  <span className="text-[12px] text-[var(--text-3)]">#{r.id}</span>
                  <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${
                    r.status === 'pending_approval'
                      ? 'bg-amber-50 text-amber-600 dark:bg-amber-900/20 dark:text-amber-400'
                      : r.status === 'rejected'
                      ? 'bg-red-50 text-red-600 dark:bg-red-900/20 dark:text-red-400'
                      : 'bg-[var(--bg2)] text-[var(--text-2)]'
                  }`}>
                    {r.status === 'pending_approval' && (
                      <span className="inline-block h-1.5 w-1.5 rounded-full bg-amber-500 animate-pulse" />
                    )}
                    {r.status || '—'}
                  </span>
                  {r.department_id && (
                    <span className="text-[11px] text-[var(--accent)]">
                      部门#{r.department_id}
                    </span>
                  )}
                </div>
                <span className="text-[11px] text-[var(--text-3)]">{fmtTime(r.created_at)}</span>
              </button>

              {expandedId === r.id && (
                <div className="border-t border-[var(--border)] px-4 py-3">
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {fields.map((f) => {
                      const val = r.answers?.[f.id]
                      return (
                        <div key={f.id} className="flex flex-col gap-0.5">
                          <span className="text-[11px] text-[var(--text-3)]">{f.label}</span>
                          <span className="text-[12px] text-[var(--text)]">
                            {val != null ? (typeof val === 'object' ? JSON.stringify(val) : String(val)) : '（未填写）'}
                          </span>
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Pagination */}
      {totalPages > 1 && (
        <div className="flex items-center justify-center gap-2 pt-2">
          <button
            disabled={page <= 1}
            onClick={() => setPage((p) => p - 1)}
            className="btn btn-ghost h-7 px-3 text-[12px] disabled:opacity-40"
          >
            上一页
          </button>
          <span className="text-[12px] text-[var(--text-3)]">
            {page} / {totalPages}
          </span>
          <button
            disabled={page >= totalPages}
            onClick={() => setPage((p) => p + 1)}
            className="btn btn-ghost h-7 px-3 text-[12px] disabled:opacity-40"
          >
            下一页
          </button>
        </div>
      )}
    </div>
  )
}
