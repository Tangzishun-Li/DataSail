// Run44-D 流程统计抽屉：每流程运行次数 / 成功率 / 平均耗时 + 最近 N 次状态点阵。
// 仅在打开抽屉时拉取一次 /api/flows/{id}/stats（列表页零逐行请求），
// 状态点阵风格对齐 MonitorPage DailyRunsChart 的色板语义（ok 绿 / error 红 / 限流黄 / 取消灰）。
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { flowApi } from '../api/client'
import { formatTime } from '../lib/format'
import { Skeleton } from '../lib/motion'
import type { FlowStats, FlowRunStatusItem } from '../types'

const STATUS_LABEL: Record<string, string> = {
  ok: '成功',
  error: '失败',
  rate_limited: '限流',
  cancelled: '已取消',
  running: '运行中',
}

const SOURCE_LABEL: Record<string, string> = {
  open: '开放端口',
  debug: '试运行',
  schedule: '定时任务',
  webhook: 'Webhook',
  share: '分享链接',
}

/** 状态点颜色（与 FlowsPage runDotClass / MonitorPage 色板一致） */
function dotColor(status: string): string {
  if (status === 'ok') return 'bg-[var(--ok)]'
  if (status === 'error') return 'bg-[var(--danger)]'
  if (status === 'rate_limited') return 'bg-[var(--warn)]'
  return 'bg-[var(--text-3)]' // cancelled / running / 未知
}

/** 耗时格式化：≥1s 显示秒，否则毫秒（同 MonitorPage fmtMs） */
function fmtMs(ms: number): string {
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${ms} ms`
}

function StatTile({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: string }) {
  return (
    <div className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-3">
      <div className="text-[11px] text-[var(--text-3)]">{label}</div>
      <div className={`tnum mt-1 text-[20px] font-bold leading-none tracking-tight ${tone ?? 'text-[var(--text)]'}`}>
        {value}
      </div>
      {sub && <div className="mt-1.5 truncate text-[10px] text-[var(--text-3)]">{sub}</div>}
    </div>
  )
}

export default function FlowStatsDrawer({
  flow,
  onClose,
}: {
  flow: { id: number; name: string }
  onClose: () => void
}) {
  const navigate = useNavigate()
  const [data, setData] = useState<FlowStats | null>(null)
  const [err, setErr] = useState('')

  useEffect(() => {
    let alive = true
    setData(null)
    setErr('')
    flowApi
      .stats(flow.id)
      .then((s) => {
        if (alive) setData(s)
      })
      .catch((e: any) => {
        if (alive) setErr(e.message ?? '加载失败')
      })
    return () => {
      alive = false
    }
  }, [flow.id])

  const stats = data
  // 点阵按时间序展示：后端返回最新在前，反转成 最旧→最新 从左到右
  const seq: FlowRunStatusItem[] = stats ? [...stats.recent].reverse() : []

  return (
    <div
      className="fixed inset-0 z-[100] bg-black/65 backdrop-blur-sm"
      onMouseDown={onClose}
      data-testid="flow-stats-drawer"
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`流程统计 ${flow.name}`}
        className="ds-modal-in absolute inset-y-0 right-0 flex w-full max-w-[460px] flex-col border-l border-[var(--border-strong)] bg-[var(--bg1)] shadow-[-24px_0_64px_rgba(0,0,0,.6)]"
        onMouseDown={(e) => e.stopPropagation()}
      >
        {/* 头部 */}
        <div className="flex items-center justify-between border-b border-[var(--border)] px-5 py-3.5">
          <div className="min-w-0">
            <div className="text-[14px] font-semibold text-[var(--text)]">流程统计</div>
            <div className="mt-0.5 truncate text-[11px] text-[var(--text-3)]" title={flow.name}>
              {flow.name}
            </div>
          </div>
          <button
            onClick={onClose}
            className="rounded-md p-1 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)] active:scale-90"
            title="关闭"
            aria-label="关闭流程统计"
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
              <path d="M2 2L10 10M10 2L2 10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        {/* 内容 */}
        <div className="flex-1 overflow-y-auto px-5 py-4">
          {err ? (
            <div className="rounded-lg border border-[var(--danger)]/30 bg-[var(--danger)]/10 px-3 py-2.5 text-[12px] text-[var(--text-danger)]">
              统计加载失败：{err}
            </div>
          ) : !stats ? (
            <div className="space-y-3" data-testid="flow-stats-loading">
              <div className="grid grid-cols-3 gap-2">
                <Skeleton h={58} r={8} />
                <Skeleton h={58} r={8} />
                <Skeleton h={58} r={8} />
              </div>
              <Skeleton h={40} r={8} />
              <Skeleton h={64} r={8} />
            </div>
          ) : stats.total === 0 ? (
            /* 空态：无运行返回全零结构 */
            <div className="py-12 text-center">
              <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-[var(--bg2)] text-[var(--text-3)]">
                <svg width="18" height="18" viewBox="0 0 16 16" fill="none">
                  <circle cx="4" cy="4" r="1.8" stroke="currentColor" strokeWidth="1.4" />
                  <rect x="9.4" y="2.6" width="4.6" height="3.4" rx="1.1" stroke="currentColor" strokeWidth="1.3" />
                  <path d="M5.8 4h3.6M4 5.8v4.4a1.8 1.8 0 001.8 1.8h3.6" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
                  <circle cx="9.4" cy="12" r="1.8" stroke="currentColor" strokeWidth="1.4" />
                </svg>
              </div>
              <div className="text-[13px] text-[var(--text-2)]">该流程还没有运行记录</div>
              <div className="mt-1 text-[11px] text-[var(--text-3)]">
                试运行、开放端口调用或定时任务触发后，统计会出现在这里
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              {/* 三个主指标 */}
              <div className="grid grid-cols-3 gap-2" data-testid="flow-stats-summary">
                <StatTile
                  label="运行次数"
                  value={String(stats.total)}
                  sub={`成功 ${stats.success} · 失败 ${stats.failed}`}
                />
                <StatTile
                  label="成功率"
                  value={`${(stats.success_rate * 100).toFixed(1)}%`}
                  sub="成功 ÷ 全部运行"
                  tone={stats.success_rate >= 0.8 ? 'text-[var(--text-ok)]' : stats.success_rate > 0 ? 'text-[var(--text-warn)]' : 'text-[var(--text-danger)]'}
                />
                <StatTile label="平均耗时" value={fmtMs(stats.avg_duration_ms)} sub="终态运行均值" />
              </div>

              {/* 状态分布 */}
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2.5 text-[11px] text-[var(--text-2)]" data-testid="flow-stats-breakdown">
                <span className="flex items-center gap-1.5">
                  <span aria-hidden="true" className="h-2 w-2 rounded-full bg-[var(--ok)]" />
                  成功 {stats.success}
                </span>
                <span className="flex items-center gap-1.5">
                  <span aria-hidden="true" className="h-2 w-2 rounded-full bg-[var(--danger)]" />
                  失败 {stats.failed}
                </span>
                <span className="flex items-center gap-1.5">
                  <span aria-hidden="true" className="h-2 w-2 rounded-full bg-[var(--warn)]" />
                  限流 {stats.rate_limited}
                </span>
                <span className="flex items-center gap-1.5">
                  <span aria-hidden="true" className="h-2 w-2 rounded-full bg-[var(--text-3)]" />
                  取消 {stats.cancelled}
                </span>
              </div>

              {/* 最近 N 次状态点阵（最旧→最新 从左到右，悬停看详情） */}
              <div>
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-[12px] font-medium text-[var(--text-2)]">最近 {stats.recent.length} 次状态</span>
                  <span className="text-[10px] text-[var(--text-3)]">最旧 → 最新</span>
                </div>
                {seq.length === 0 ? (
                  <div className="rounded-lg border border-dashed border-[var(--border)] px-3 py-4 text-center text-[11px] text-[var(--text-3)]">
                    暂无状态序列
                  </div>
                ) : (
                  <div className="flex flex-wrap items-center gap-1.5" data-testid="flow-stats-dots">
                    {seq.map((r) => (
                      <span
                        key={r.id}
                        aria-hidden="true"
                        title={`${STATUS_LABEL[r.status] ?? r.status} · ${formatTime(r.created_at)}\n耗时 ${fmtMs(r.duration_ms)} · ${SOURCE_LABEL[r.source] ?? r.source}`}
                        className={`h-2.5 w-2.5 shrink-0 rounded-full ${dotColor(r.status)}`}
                      />
                    ))}
                  </div>
                )}
              </div>

              {/* 查看全部运行历史 */}
              <button
                type="button"
                onClick={() => {
                  onClose()
                  navigate(`/monitor?flow_id=${flow.id}`)
                }}
                data-testid="flow-stats-goto-monitor"
                className="btn w-full text-[12px]"
              >
                查看全部运行历史 →
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
