/* Run 13：运行详情（完整入参/出参/节点耗时瀑布）。
 * 从 FlowEditorPage 拆出（A6 结构优化）。 */
import { Modal } from '../../components/ui'
import type { FlowRun } from '../../types'

/* ============ Run 13：运行详情（完整入参/出参/节点耗时瀑布） ============ */

export function RunDetailDialog({
  run,
  loading,
  onClose,
  error,
  onRetry,
}: {
  run: FlowRun
  loading: boolean
  onClose: () => void
  error?: string
  onRetry?: () => void
}) {
  const output = run.output
  const records = Array.isArray(output) ? output : (output as any)?.records ?? []
  const durations = run.node_durations ?? {}
  const entries = Object.entries(durations).sort((a, b) => b[1] - a[1])
  const maxMs = Math.max(1, ...entries.map(([, ms]) => ms))
  const params = run.params ?? {}

  return (
    <Modal title={`运行详情 #${run.id}`} width={820} onClose={onClose}>
      {loading && <div className="py-6 text-center text-xs text-[#6f6f78]">加载中…</div>}
      {error && (
        <div className="mb-3 flex items-center justify-between gap-2 rounded-md border border-[#ef4444]/30 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fca5a5]">
          <span>加载失败：{error}</span>
          {onRetry && (
            <button onClick={onRetry} className="btn px-2 py-1 text-[11px]">
              重试
            </button>
          )}
        </div>
      )}
      {!loading && !error && (
        <div className="space-y-4">
          {/* 概览 */}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border border-[#333338] bg-[#232327] px-3 py-2 text-[11px] text-[#a1a1aa]">
            <span>
              状态：
              {run.status === 'ok' ? <span className="text-[#86efac]">成功</span> : run.status === 'error' ? <span className="text-[#fca5a5]">失败</span> : <span className="text-[#fcd34d]">限流</span>}
            </span>
            <span>来源：{run.source === 'debug' ? '试运行' : run.source === 'schedule' ? '定时任务' : run.source === 'webhook' ? 'Webhook' : '开放端口'}</span>
            <span>版本：{run.version || 'draft'}</span>
            <span>耗时：{run.duration_ms}ms</span>
            <span>输出行数：{run.row_count}</span>
            <span>时间：{run.created_at ? new Date(run.created_at).toLocaleString() : '—'}</span>
          </div>
          {run.error && (
            <div className="alert alert-error">
              错误：{run.error}
            </div>
          )}

          {/* 完整入参 */}
          <div>
            <div className="label mb-1.5">完整入参</div>
            {Object.keys(params).length === 0 ? (
              <div className="rounded-md border border-dashed border-[#333338] p-3 text-center text-[11px] text-[#6f6f78]">无参数</div>
            ) : (
              <div className="overflow-x-auto rounded-md border border-[#333338]">
                <table className="w-full text-left text-xs">
                  <tbody>
                    {Object.entries(params).map(([k, v]) => (
                      <tr key={k} className="border-b border-[#26262b] last:border-0">
                        <td className="w-40 px-3 py-1.5 font-mono text-[11px] text-[#93c5fd]">{k}</td>
                        <td className="px-3 py-1.5 font-mono text-[11px] text-[#d4d4d8]">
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
              <div className="rounded-md border border-dashed border-[#333338] p-3 text-center text-[11px] text-[#6f6f78]">无节点耗时数据（仅试运行/定时任务/Webhook 记录）</div>
            ) : (
              <div className="space-y-1 rounded-md border border-[#333338] bg-[#232327] p-3">
                {entries.map(([nid, ms]) => (
                  <div key={nid} className="flex items-center gap-2 text-[11px]">
                    <span className="w-10 shrink-0 font-mono text-[10px] text-[#6f6f78]">{ms}ms</span>
                    <div className="h-3.5 min-w-0 flex-1 overflow-hidden rounded bg-[#2b2b31]">
                      <div
                        className="h-full rounded bg-gradient-to-r from-[#3b82f6]/70 to-[#22c55e]/70"
                        style={{ width: `${Math.max(4, (ms / maxMs) * 100)}%` }}
                      />
                    </div>
                    <span className="w-32 shrink-0 truncate text-right text-[#a1a1aa]">{nid}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 出参（最终输出） */}
          <div>
            <div className="label mb-1.5">出参（最终输出 · {records.length} 条）</div>
            {records.length === 0 ? (
              <div className="rounded-md border border-dashed border-[#333338] p-3 text-center text-[11px] text-[#6f6f78]">无输出记录</div>
            ) : (
              <div className="max-h-64 overflow-auto rounded-md border border-[#333338]">
                <pre className="p-3 font-mono text-[10px] leading-relaxed text-[#a1a1aa]">
                  {JSON.stringify(records.slice(0, 50), null, 1)}
                </pre>
              </div>
            )}
          </div>
        </div>
      )}
    </Modal>
  )
}
