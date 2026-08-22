import { useEffect, useState, useCallback } from 'react'
import { useParams, Link } from 'react-router-dom'
import { aiApi, formsApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import FormAiReportDialog from '../components/FormAiReportDialog'
import { toast } from '../lib/toast'
import type {
  FormListItem,
  AnalyticsTrendItem,
  AnalyticsFieldItem,
  AnalyticsTrendsResponse,
  AnalyticsFieldsResponse,
} from '../types'

// ---------------------------------------------------------------------------
// Pure-CSS chart components (no chart library)
// ---------------------------------------------------------------------------

/** Vertical bar chart for daily response trends */
function TrendChart({ trends, total }: { trends: AnalyticsTrendItem[]; total: number }) {
  if (!trends.length) return <span className="text-[11px] text-[var(--text-3)]">暂无数据</span>
  const maxCount = Math.max(...trends.map((t) => t.count), 1)
  // Show at most 15 bars (last N days)
  const display = trends.length > 15 ? trends.slice(-15) : trends
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-end gap-1" style={{ height: 120 }}>
        {display.map((t) => (
          <div key={t.date} className="flex flex-1 flex-col items-center gap-1">
            <span className="text-[9px] text-[var(--text-3)]">{t.count}</span>
            <div
              className="w-full rounded-t transition-[height]"
              style={{
                height: `${Math.max((t.count / maxCount) * 100, 2)}%`,
                backgroundColor: 'color-mix(in srgb, var(--accent) 75%, transparent)',
                minHeight: 2,
              }}
            />
          </div>
        ))}
      </div>
      <div className="flex gap-1 overflow-hidden">
        {display.map((t) => (
          <div key={t.date} className="flex-1 text-center text-[8px] text-[var(--text-3)] truncate" title={t.date}>
            {t.date.slice(5)}
          </div>
        ))}
      </div>
      <div className="text-[11px] text-[var(--text-3)]">
        合计 <span className="font-medium text-[var(--text-2)]">{total}</span> 条 · {display.length} 天
      </div>
    </div>
  )
}

/** Horizontal bar chart for select/radio/multiselect fields */
function SelectBarChart({ distribution }: { distribution: Record<string, number> }) {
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

/** Statistics card for number fields */
function NumberStatsCard({ stats }: { stats: { min: number; max: number; avg: number; median: number; count: number } }) {
  return (
    <div className="grid grid-cols-2 gap-2">
      {[
        { label: '最小值', value: stats.min },
        { label: '最大值', value: stats.max },
        { label: '平均值', value: stats.avg },
        { label: '中位数', value: stats.median },
      ].map((item) => (
        <div key={item.label} className="rounded-lg bg-[var(--bg2)] p-2 text-center">
          <div className="text-[10px] text-[var(--text-3)]">{item.label}</div>
          <div className="text-[14px] font-semibold text-[var(--text)]">{item.value}</div>
        </div>
      ))}
      <div className="col-span-2 text-center text-[10px] text-[var(--text-3)]">
        共 {stats.count} 条
      </div>
    </div>
  )
}

/** Word frequency cloud for text fields */
function TextTopList({ top }: { top: { value: string; count: number }[] }) {
  if (!top.length) return <span className="text-[11px] text-[var(--text-3)]">暂无数据</span>
  const maxCount = top[0]?.count || 1
  return (
    <div className="flex flex-wrap gap-1.5">
      {top.map((item) => {
        const size = 10 + Math.round((item.count / maxCount) * 8)
        const opacity = 0.4 + (item.count / maxCount) * 0.6
        return (
          <span
            key={item.value}
            className="inline-flex items-center gap-1 rounded-full px-2 py-0.5"
            style={{
              fontSize: size,
              backgroundColor: `color-mix(in srgb, var(--accent) ${Math.round(opacity * 30)}%, transparent)`,
              color: 'var(--text)',
            }}
          >
            {item.value}
            <span className="text-[9px] text-[var(--text-3)]">({item.count})</span>
          </span>
        )
      })}
    </div>
  )
}

/** Render a single field card based on type */
function FieldCard({ field }: { field: AnalyticsFieldItem }) {
  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
      <div className="mb-2 flex items-center gap-2">
        <span className="text-[13px] font-medium text-[var(--text)]">{field.label}</span>
        <span className="rounded-full bg-[var(--bg2)] px-1.5 py-0.5 text-[10px] text-[var(--text-3)]">
          {field.type}
        </span>
        {field.answered !== undefined && (
          <span className="ml-auto text-[10px] text-[var(--text-3)]">{field.answered} 条</span>
        )}
      </div>
      {(field.type === 'select' || field.type === 'radio' || field.type === 'multiselect') &&
        field.distribution && <SelectBarChart distribution={field.distribution} />}
      {(field.type === 'number' || field.type === 'rating' || field.type === 'money') &&
        field.stats && <NumberStatsCard stats={field.stats} />}
      {(field.type === 'text' || field.type === 'textarea' || field.type === 'email' || field.type === 'phone') &&
        field.top && <TextTopList top={field.top} />}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Range selector
// ---------------------------------------------------------------------------

const RANGE_OPTIONS = [
  { value: 7, label: '7 天' },
  { value: 14, label: '14 天' },
  { value: 30, label: '30 天' },
  { value: 90, label: '90 天' },
]

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function FormAnalyticsPage() {
  const { id } = useParams<{ id: string }>()
  const formId = Number(id)

  const [form, setForm] = useState<FormListItem | null>(null)
  const [trends, setTrends] = useState<AnalyticsTrendsResponse | null>(null)
  const [fields, setFields] = useState<AnalyticsFieldsResponse | null>(null)
  const [rangeDays, setRangeDays] = useState(30)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  // P10-5: AI 报告入口（无 Key 隐藏，复用 /api/ai/status 门控）
  const [aiEnabled, setAiEnabled] = useState(false)
  const [showAiReport, setShowAiReport] = useState(false)

  // P10-5: AI 可用性探测（无 Key 时隐藏「AI 报告」按钮）
  useEffect(() => {
    aiApi
      .status()
      .then((s) => setAiEnabled(s.enabled))
      .catch(() => setAiEnabled(false))
  }, [])

  const loadTrends = useCallback(async () => {
    try {
      const data = await formsApi.analyticsTrends(formId, { days: rangeDays })
      setTrends(data)
    } catch (e: any) {
      toast.error(e?.message || '加载趋势失败')
    }
  }, [formId, rangeDays])

  const loadFields = useCallback(async () => {
    try {
      const data = await formsApi.analyticsFields(formId)
      setFields(data)
    } catch (e: any) {
      toast.error(e?.message || '加载字段统计失败')
    }
  }, [formId])

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const formData = await formsApi.get(formId)
      setForm(formData)
      await Promise.all([loadTrends(), loadFields()])
    } catch (e: any) {
      setError(e?.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [formId, loadTrends, loadFields])

  useEffect(() => { load() }, [load])
  useEffect(() => { loadTrends() }, [loadTrends])

  const handleExport = async () => {
    try {
      const data = await formsApi.analyticsExport(formId, { days: rangeDays })
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `analytics_${form?.name || formId}_${new Date().toISOString().slice(0, 10)}.json`
      a.click()
      URL.revokeObjectURL(url)
      toast.success('分析报告已导出')
    } catch (e: any) {
      toast.error(e?.message || '导出失败')
    }
  }

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center">
        <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
      </div>
    )
  }

  if (error || !form) {
    return (
      <div className="flex h-full items-center justify-center">
        <EmptyState title="加载失败" description={error || '表单不存在'} />
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col gap-4 p-5">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <Link to="/forms" className="text-[12px] text-[var(--accent)] hover:underline">← 表单列表</Link>
          <div>
            <h1 className="text-[15px] font-semibold text-[var(--text)]">
              {form.title || form.name} — 分析
            </h1>
            <p className="mt-0.5 text-[12px] text-[var(--text-3)]">
              回复数据可视化分析
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {/* Range selector */}
          <div className="flex gap-1 rounded-lg bg-[var(--bg2)] p-0.5">
            {RANGE_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                onClick={() => setRangeDays(opt.value)}
                className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
                  rangeDays === opt.value
                    ? 'bg-[var(--accent)] text-white'
                    : 'text-[var(--text-2)] hover:text-[var(--text)]'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <button onClick={handleExport} className="btn btn-ghost text-[12px]">
            📥 导出报告
          </button>
          {/* P10-5: AI 报告入口（无 Key 隐藏） */}
          {aiEnabled && (
            <button onClick={() => setShowAiReport(true)} className="btn btn-primary text-[12px]" title="AI 基于回复统计自动生成总结报告">
              🤖 AI 报告
            </button>
          )}
        </div>
      </div>

      {/* P10-5: AI 总结报告全屏弹窗 */}
      {showAiReport && (
        <FormAiReportDialog
          formId={formId}
          formTitle={form.title || form.name}
          onClose={() => setShowAiReport(false)}
        />
      )}

      {/* Summary cards */}
      <div className="grid grid-cols-3 gap-3">
        <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4 text-center">
          <div className="text-[10px] text-[var(--text-3)]">总回复数</div>
          <div className="mt-1 text-[20px] font-bold text-[var(--text)]">{fields?.total_responses ?? 0}</div>
        </div>
        <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4 text-center">
          <div className="text-[10px] text-[var(--text-3)]">{rangeDays} 天内回复</div>
          <div className="mt-1 text-[20px] font-bold text-[var(--text)]">{trends?.total ?? 0}</div>
        </div>
        <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4 text-center">
          <div className="text-[10px] text-[var(--text-3)]">字段数</div>
          <div className="mt-1 text-[20px] font-bold text-[var(--text)]">{fields?.fields?.length ?? 0}</div>
        </div>
      </div>

      {/* Trend chart */}
      <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
        <h2 className="mb-3 text-[13px] font-medium text-[var(--text)]">📈 每日回复趋势</h2>
        {trends ? (
          <TrendChart trends={trends.trends} total={trends.total} />
        ) : (
          <span className="text-[11px] text-[var(--text-3)]">加载中...</span>
        )}
      </div>

      {/* Field distributions */}
      <div className="flex flex-col gap-3">
        <h2 className="text-[13px] font-medium text-[var(--text)]">📊 字段分布</h2>
        {fields && fields.fields.length > 0 ? (
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {fields.fields.map((f) => (
              <FieldCard key={f.id} field={f} />
            ))}
          </div>
        ) : (
          <EmptyState title="暂无字段数据" description="表单还没有回复数据" />
        )}
      </div>
    </div>
  )
}
