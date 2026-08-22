import { useEffect, useState } from 'react'
import { useParams, Link } from 'react-router-dom'
import { formsApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import type { FormUsageResponse } from '../types'

// ---------------------------------------------------------------------------
// Pure-CSS vertical bar chart for 14-day trend (aligned with P2-5 no-chart-lib convention)
// ---------------------------------------------------------------------------

function DailyTrendChart({ trend }: { trend: Array<{ date: string; count: number }> }) {
  if (!trend.length) return <span className="text-[11px] text-[var(--text-3)]">暂无数据</span>
  const maxCount = Math.max(...trend.map((t) => t.count), 1)
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-end gap-1" style={{ height: 120 }}>
        {trend.map((t) => (
          <div key={t.date} className="flex flex-1 flex-col items-center gap-1">
            <span className="text-[9px] text-[var(--text-3)]">{t.count || ''}</span>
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
        {trend.map((t) => (
          <div key={t.date} className="flex-1 text-center text-[8px] text-[var(--text-3)] truncate" title={t.date}>
            {t.date.slice(5)}
          </div>
        ))}
      </div>
      <div className="text-[11px] text-[var(--text-3)]">
        合计 <span className="font-medium text-[var(--text-2)]">{trend.reduce((s, t) => s + t.count, 0)}</span> 条 · 14 天
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Stat card
// ---------------------------------------------------------------------------

function StatCard({ label, value, sub, accent }: { label: string; value: string | number; sub?: string; accent?: boolean }) {
  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
      <div className="text-[11px] text-[var(--text-3)]">{label}</div>
      <div className={`mt-1 text-[22px] font-semibold ${accent ? 'text-[var(--accent)]' : 'text-[var(--text)]'}`}>
        {value}
      </div>
      {sub && <div className="mt-0.5 text-[10px] text-[var(--text-3)]">{sub}</div>}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function FormUsagePage() {
  const { id } = useParams<{ id: string }>()
  const formId = Number(id)

  const [usage, setUsage] = useState<FormUsageResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError('')
    formsApi
      .getUsage(formId)
      .then((data) => {
        if (!cancelled) setUsage(data)
      })
      .catch((e: any) => {
        if (!cancelled) setError(e?.message || '加载失败')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => { cancelled = true }
  }, [formId])

  if (loading) {
    return (
      <div className="flex items-center justify-center py-20">
        <div className="h-8 w-8 animate-spin rounded-full border-2 border-[var(--border)] border-t-[var(--accent)]" />
      </div>
    )
  }

  if (error) {
    return <EmptyState title={error} />
  }

  if (!usage) {
    return <EmptyState title="暂无数据" />
  }

  const statusEntries = Object.entries(usage.by_status).filter(([, c]) => (c as number) > 0) as [string, number][]

  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-6 p-6">
      {/* Header */}
      <div className="flex items-center gap-3">
        <Link to={`/forms/${formId}/responses`} className="text-[12px] text-[var(--accent)] hover:underline">
          ← 返回回复列表
        </Link>
        <h1 className="text-[15px] font-semibold text-[var(--text)]">使用统计</h1>
      </div>

      {/* Stat cards: 使用量 / 完成率 / 平均耗时 / 状态分布 */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <StatCard label="使用量（回复总数）" value={usage.total_responses} />
        <StatCard
          label="完成率"
          value={usage.total_responses > 0 ? `${Math.round(usage.completion_rate * 100)}%` : '—'}
          sub={`${usage.completed_count} / ${usage.total_responses}`}
          accent
        />
        <StatCard
          label="平均耗时"
          value={usage.avg_duration_seconds != null ? `${usage.avg_duration_seconds}s` : '—'}
          sub={usage.avg_duration_seconds != null ? '相邻提交间隔中位数' : '样本不足'}
        />
        <StatCard label="状态种类" value={statusEntries.length} sub="按 status 分组" />
      </div>

      {/* 14-day trend */}
      <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
        <div className="mb-3 text-[13px] font-medium text-[var(--text)]">近 14 天回复趋势</div>
        <DailyTrendChart trend={usage.daily_trend} />
      </div>

      {/* by_status breakdown table */}
      <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
        <div className="mb-3 text-[13px] font-medium text-[var(--text)]">状态分布明细</div>
        {statusEntries.length === 0 ? (
          <EmptyState title="暂无状态数据" />
        ) : (
          <table className="w-full text-[12px]">
            <thead>
              <tr className="text-[var(--text-3)]">
                <th className="pb-2 text-left font-medium">状态</th>
                <th className="pb-2 text-right font-medium">数量</th>
                <th className="pb-2 text-right font-medium">占比</th>
              </tr>
            </thead>
            <tbody>
              {statusEntries.map(([status, count]: [string, number]) => (
                <tr key={status} className="border-t border-[var(--border)]/50">
                  <td className="py-2 text-[var(--text)]">{status}</td>
                  <td className="py-2 text-right text-[var(--text-2)]">{count}</td>
                  <td className="py-2 text-right text-[var(--text-3)]">
                    {usage.total_responses > 0 ? `${Math.round((count / usage.total_responses) * 100)}%` : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  )
}
