import { useCallback, useEffect, useRef, useState } from 'react'
import { runsApi } from '../api/client'
import RunDetailDrawer from './RunDetailDrawer'
import { LoadError, TableSkeleton } from './Skeleton'
import { SortHeader, type SortDir } from './SortHeader'
import { fmtTime } from '../lib/time'
import type { FlowRun, ScheduleItem } from '../types'

/**
 * Run22-E 调度运行历史抽屉：某调度（source=schedule）全部运行记录下钻。
 *
 * - 打开即拉第一页（limit=20，默认 id desc）；底部「加载更早」按 offset 追加，
 *   加载到底显示「已显示全部」（交互仿 Run20-E 通知游标分页）；
 * - Run31-C：表头可点击排序（时间/状态/耗时/行数）——sort/order 走后端
 *   /api/runs 参数，排序变更重拉第一页；默认 id desc 不变；
 * - 表格列：时间 / 状态 / 耗时 / 行数 / 版本；
 * - 点击行 → 复用 RunDetailDrawer 查看单次运行详情（先用手头摘要撑头部，
 *   再拉完整快照，与 SchedulesPage「上次运行」徽标同一模式）；
 * - 详情内重跑/取消成功后回调刷新本列表（新运行出现在顶部）。
 */
const PAGE_SIZE = 20

/** Run31-C：可排序列（对应后端 sort 白名单；版本列不在白名单内不可排序） */
type HistorySortKey = 'id' | 'created_at' | 'status' | 'duration_ms' | 'row_count'

const STATUS_META: Record<string, { label: string; cls: string }> = {
  ok: { label: '成功', cls: 'badge-green' },
  error: { label: '失败', cls: 'badge-red' },
  rate_limited: { label: '限流', cls: 'badge-amber' },
  running: { label: '运行中', cls: 'badge-blue' },
  cancelled: { label: '已取消', cls: 'badge-violet' },
}

const fmtMs = (ms: number | null | undefined) => {
  if (ms == null) return '—'
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`
}

export default function RunHistoryDrawer({
  schedule,
  onClose,
}: {
  schedule: ScheduleItem
  onClose: () => void
}) {
  const [items, setItems] = useState<FlowRun[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [loadingMore, setLoadingMore] = useState(false)

  // Run31-C：表头排序（默认 id desc = 后端默认，无表头指示；换列默认降序，
  // 与「默认 id desc」一致——点「耗时」即最慢在前）
  const [sortKey, setSortKey] = useState<HistorySortKey>('id')
  const [sortDir, setSortDir] = useState<SortDir>('desc')
  const toggleSort = useCallback(
    (col: HistorySortKey) => {
      if (col === sortKey) {
        setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
      } else {
        setSortKey(col)
        setSortDir('desc')
      }
    },
    [sortKey],
  )

  // 详情：复用 RunDetailDrawer（先摘要撑头部再拉完整快照，与 SchedulesPage 同款）
  const [detail, setDetail] = useState<FlowRun | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')
  // 详情打开时 Esc 交给详情抽屉处理（先关详情，再按一次才关历史抽屉）
  const detailRef = useRef(detail)
  detailRef.current = detail
  // 详情请求序号守卫：用户在完整快照返回前关掉详情（Esc/遮罩）时，
  // 在途 setDetail(full) 不得把已关闭的抽屉重新打开（竞态）
  const detailReqRef = useRef(0)

  // Esc 关闭（capture 阶段，与 RunDetailDrawer 同款防吞策略）
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      if (detailRef.current) return // 详情抽屉自己处理 Esc
      onClose()
    }
    document.addEventListener('keydown', esc, true)
    return () => document.removeEventListener('keydown', esc, true)
  }, [onClose])

  const loadFirstPage = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const r = await runsApi.list({
        scheduleId: schedule.id,
        limit: PAGE_SIZE,
        offset: 0,
        sort: sortKey,
        order: sortDir,
      })
      setItems(r.items)
      setTotal(r.total)
    } catch (e: any) {
      setError(e.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [schedule.id, sortKey, sortDir])

  useEffect(() => {
    loadFirstPage()
  }, [loadFirstPage])

  // 加载更早：offset 翻页（hasMore = 已加载数 < total），交互仿 Run20-E 通知分页；
  // 排序变更时 useEffect 已重拉第一页，此处沿用当前 sort/order 续拉
  const loadMore = async () => {
    if (loadingMore || loading) return
    setLoadingMore(true)
    try {
      const r = await runsApi.list({
        scheduleId: schedule.id,
        limit: PAGE_SIZE,
        offset: items.length,
        sort: sortKey,
        order: sortDir,
      })
      setItems((prev) => [...prev, ...r.items])
      setTotal(r.total)
    } catch (e: any) {
      setError(e.message || '加载失败')
    } finally {
      setLoadingMore(false)
    }
  }
  const hasMore = items.length < total

  // 点击行：摘要撑头部 → 拉完整详情
  const closeDetail = () => {
    detailReqRef.current++
    setDetail(null)
  }

  const openDetail = async (row: FlowRun) => {
    setDetailError('')
    setDetail({
      id: row.id,
      flow_id: row.flow_id,
      flow_name: row.flow_name ?? schedule.flow_name,
      version: row.version,
      source: 'schedule',
      status: row.status,
      duration_ms: row.duration_ms,
      error: row.error,
      row_count: row.row_count,
      params_keys: row.params_keys ?? [],
      has_snapshot: row.has_snapshot,
      created_at: row.created_at,
    })
    setDetailLoading(true)
    const reqId = ++detailReqRef.current
    try {
      const full = await runsApi.get(row.id)
      if (detailReqRef.current === reqId) setDetail(full)
    } catch (e: any) {
      if (detailReqRef.current === reqId) setDetailError(e.message || '加载失败')
    } finally {
      if (detailReqRef.current === reqId) setDetailLoading(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-[100] flex justify-end bg-black/60 backdrop-blur-sm"
      onMouseDown={onClose}
      data-testid="run-history-drawer"
    >
      <div
        className="ds-drawer-in motion-reduce:animate-none flex h-full w-[720px] max-w-[94vw] flex-col border-l border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_97%,transparent)] shadow-[-24px_0_60px_rgba(0,0,0,.5)] backdrop-blur-xl"
        onMouseDown={(e) => e.stopPropagation()}
      >
        {/* 头部 */}
        <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-3">
          <div className="min-w-0">
            <div className="text-[14px] font-semibold text-[var(--text)]">运行历史 · {schedule.name}</div>
            <div className="mt-0.5 truncate text-[11px] text-[var(--text-3)]">
              {schedule.flow_name} <span className="font-mono">#{schedule.id}</span> · cron {schedule.cron}
              {total > 0 && <span className="tnum ml-2">共 {total} 次运行</span>}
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
            <TableSkeleton rows={6} cols={5} />
          ) : error ? (
            <LoadError compact message={`运行历史加载失败：${error}`} onRetry={loadFirstPage} />
          ) : items.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-2 py-16 text-[13px] text-[var(--text-3)]">
              <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" opacity="0.5">
                <circle cx="12" cy="12" r="9" />
                <path d="M12 7v5l3.5 2" />
              </svg>
              该任务还没有运行记录（含手动「立即运行」）
            </div>
          ) : (
            <div className="card overflow-hidden rounded-[12px]">
              <table className="tbl">
                <thead>
                  <tr>
                    {/* Run31-C：时间/状态/耗时/行数可点击排序（走后端 sort 参数），版本列不可排序 */}
                    <SortHeader col="created_at" label="时间" sortKey={sortKey} sortDir={sortDir} onToggle={toggleSort} />
                    <SortHeader col="status" label="状态" sortKey={sortKey} sortDir={sortDir} onToggle={toggleSort} />
                    <SortHeader col="duration_ms" label="耗时" sortKey={sortKey} sortDir={sortDir} onToggle={toggleSort} alignRight testId="run31c-sort-duration" />
                    <SortHeader col="row_count" label="行数" sortKey={sortKey} sortDir={sortDir} onToggle={toggleSort} alignRight />
                    <th>版本</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((r) => {
                    const meta = STATUS_META[r.status] ?? { label: r.status, cls: '' }
                    return (
                      <tr
                        key={r.id}
                        data-testid={`run-history-row-${r.id}`}
                        className="cursor-pointer transition-colors hover:bg-[var(--bg-hover)]"
                        onClick={() => openDetail(r)}
                        title={r.error ? `点击查看详情（${r.error.slice(0, 60)}）` : '点击查看运行详情'}
                      >
                        <td className="whitespace-nowrap text-[12px] text-[var(--text-2)]">
                          <span className="tnum">{fmtTime(r.created_at)}</span>
                          <span className="ml-1.5 font-mono text-[10px] text-[var(--text-3)]">#{r.id}</span>
                        </td>
                        <td>
                          <span className={`badge whitespace-nowrap ${meta.cls}`}>
                            {r.status === 'running' && (
                              <span className="inline-block h-2.5 w-2.5 animate-spin rounded-full border-[1.5px] border-[#3b82f6]/30 border-t-[#3b82f6]" />
                            )}
                            {meta.label}
                          </span>
                        </td>
                        <td className="tnum text-right text-[12px] text-[var(--text-2)]">{fmtMs(r.duration_ms)}</td>
                        <td className="tnum text-right text-[12px] text-[var(--text-2)]">{r.row_count ?? 0}</td>
                        <td>
                          <code className="code-chip">{r.version}</code>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
              {/* 分页：仿 Run20-E 通知游标——hasMore 时「加载更早」，到底显示「已显示全部」 */}
              {hasMore ? (
                <button
                  onClick={loadMore}
                  disabled={loadingMore}
                  className="w-full border-t border-[var(--border)] bg-[var(--bg-hover)] py-2 text-[11px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)] disabled:cursor-wait disabled:opacity-60"
                  data-testid="run-history-load-more"
                >
                  {loadingMore ? '加载中…' : `加载更早（还剩 ${total - items.length} 条）`}
                </button>
              ) : (
                <div
                  className="border-t border-[var(--border)] px-4 py-2 text-center text-[10px] text-[var(--text-3)]"
                  data-testid="run-history-end"
                >
                  已显示全部（{total} 条）
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* 单次运行详情（复用 RunDetailDrawer；后渲染故叠在历史抽屉之上） */}
      {detail && (
        <RunDetailDrawer
          run={detail}
          loading={detailLoading}
          error={detailError}
          onRetry={() => detail && openDetail(detail)}
          onClose={closeDetail}
          onCancelled={() => {
            closeDetail()
            loadFirstPage()
          }}
          onRerun={() => {
            closeDetail()
            loadFirstPage()
          }}
        />
      )}
    </div>
  )
}
