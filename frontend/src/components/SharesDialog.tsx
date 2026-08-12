// 分享管理弹窗（H5）：全部活跃分享一览 + 过期倒计时 + 一键撤销。
// 数据源：GET /api/shares（仅本人创建、后端自动过滤已过期/已归档），
// 撤销走 DELETE /api/shares/{flow_id}（与 ShareDialog 同一套撤销逻辑，幂等）。
// 安全约定同 ShareDialog：token 明文只在生成时返回一次，列表只展示前缀，
// 因此一览里无法复制完整链接（需要完整链接请进具体流程的分享管理重新生成）。
import { useCallback, useEffect, useState } from 'react'
import { flowApi } from '../api/client'
import { fmtTime } from '../lib/time'
import { ConfirmDialog, Modal } from './ui'

interface ShareOverviewItem {
  flow_id: number
  flow_name: string
  token_prefix: string
  expires_at: string | null
  created_at: string | null
  remaining_days: number
  /** Run29-D 访问统计：分享链接被成功查看的次数（0 = 尚未被访问） */
  view_count: number
  /** Run37-D 最后访问时间：NULL = 从未被成功查看（显示「—」） */
  last_viewed_at: string | null
  /** Run30-E 访问码保护：是否已设置访问码（不回传 hash/明文） */
  has_access_code: boolean
}

const LinkIcon = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden className={className}>
    <path
      d="M6.5 9.5 9.5 6.5M7 11.2 5.8 12.4a2.6 2.6 0 0 1-3.7-3.7L4.2 6.6a2.6 2.6 0 0 1 3.7 0M9 4.8 10.2 3.6a2.6 2.6 0 0 1 3.7 3.7L11.8 9.4a2.6 2.6 0 0 1-3.7 0"
      stroke="currentColor"
      strokeWidth="1.3"
      strokeLinecap="round"
    />
  </svg>
)

const ClockIcon = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden className={className}>
    <circle cx="8" cy="8" r="6.2" stroke="currentColor" strokeWidth="1.3" />
    <path d="M8 4.8V8l2.2 1.4" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
  </svg>
)

/** Run29-D 访问统计小图标（灰字小标签用） */
const EyeIcon = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden className={className}>
    <path d="M1.5 8s2.6-4.2 6.5-4.2S14.5 8 14.5 8 11.9 12.2 8 12.2 1.5 8 1.5 8Z" stroke="currentColor" strokeWidth="1.3" />
    <circle cx="8" cy="8" r="1.8" stroke="currentColor" strokeWidth="1.3" />
  </svg>
)

export default function SharesDialog({
  onClose,
  onChanged,
}: {
  onClose: () => void
  /** 撤销成功后回调（父组件可提示） */
  onChanged?: (msg: string) => void
}) {
  const [items, setItems] = useState<ShareOverviewItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState<number | null>(null)
  /** 撤销确认（记录目标 flow_id） */
  const [confirmRevoke, setConfirmRevoke] = useState<ShareOverviewItem | null>(null)
  /** Run37-D 清理过期分享：确认弹窗开关 + 清理请求中 */
  const [confirmCleanup, setConfirmCleanup] = useState(false)
  const [cleaning, setCleaning] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      setItems(await flowApi.listShares())
    } catch (err: any) {
      setError(err.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const revoke = async () => {
    if (!confirmRevoke) return
    const target = confirmRevoke
    setConfirmRevoke(null)
    setBusyId(target.flow_id)
    setError('')
    try {
      await flowApi.revokeShareByFlow(target.flow_id)
      setItems((prev) => prev.filter((it) => it.flow_id !== target.flow_id))
      onChanged?.(`已撤销「${target.flow_name}」的分享，链接立即失效`)
    } catch (err: any) {
      setError(err.message || '撤销失败')
    } finally {
      setBusyId(null)
    }
  }

  const fmt = (iso: string | null) => fmtTime(iso)
  /** Run37-D 清理过期分享：过期分享在列表本就隐藏，清理只释放 DB 残留记录（toast 反馈条数） */
  const cleanupExpired = async () => {
    setConfirmCleanup(false)
    setCleaning(true)
    setError('')
    try {
      const { deleted } = await flowApi.cleanupExpiredShares()
      onChanged?.(deleted > 0 ? `已清理 ${deleted} 个过期分享` : '没有过期的分享需要清理')
      await load()
    } catch (err: any) {
      setError(err.message || '清理失败')
    } finally {
      setCleaning(false)
    }
  }
  /** 剩余天数展示：-1=长期有效（不设过期）；≤0 已过期；≤2 天橙色高亮 + 「即将过期」徽标 */
  const daysLabel = (it: ShareOverviewItem) => {
    if (it.remaining_days === -1) return { text: '长期有效', urgent: false }
    if (it.remaining_days <= 0) return { text: '已过期', urgent: true }
    return { text: `剩余 ${it.remaining_days} 天`, urgent: it.remaining_days <= 2 }
  }

  return (
    <Modal
      title="分享管理 · 全部活跃分享"
      width={560}
      onClose={onClose}
      footer={
        <button onClick={onClose} className="btn-dialog">
          关闭
        </button>
      }
    >
      <div className="space-y-3 text-[13px] leading-relaxed text-[var(--text-2)]">
        <div className="flex items-start justify-between gap-3">
          <p className="flex items-start gap-1.5 text-xs">
            <LinkIcon className="mt-0.5 shrink-0 text-[var(--accent)]" />
            <span>
              当前共有 <strong className="text-[var(--text)]">{items.length} 个活跃分享</strong>
              （仅本人创建；已过期 / 已归档流程自动隐藏）。分享为只读，有效期生成时可选
              <strong className="text-[var(--text)]"> 1～365 天或长期有效</strong>，撤销后链接立即失效。
            </span>
          </p>
          {/* Run37-D 批量清理过期分享：过期分享在列表本就隐藏，此处清理 DB 残留记录 */}
          <button
            onClick={() => setConfirmCleanup(true)}
            disabled={cleaning}
            data-testid="run37d-cleanup-btn"
            className="shrink-0 rounded-md border border-[var(--border)] bg-[var(--bg2)] px-2.5 py-1 text-[12px] text-[var(--text-2)] transition-colors hover:border-[var(--danger)]/40 hover:text-[var(--text-danger)] disabled:opacity-50"
          >
            {cleaning ? '清理中…' : '清理过期分享'}
          </button>
        </div>

        {error && <div className="alert alert-error rounded-lg">{error}</div>}

        {loading ? (
          <div className="flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3.5 py-3 text-xs text-[var(--text-3)]">
            <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden className="ds-spin-slow">
              <circle cx="8" cy="8" r="6" stroke="currentColor" strokeWidth="1.6" opacity="0.25" />
              <path d="M14 8a6 6 0 0 0-6-6" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
            加载中…
          </div>
        ) : items.length === 0 ? (
          <div className="flex items-start gap-2 rounded-lg border border-dashed border-[var(--border)] bg-[var(--bg2)]/50 px-3.5 py-3 text-xs text-[var(--text-3)]">
            <LinkIcon className="mt-0.5 shrink-0 text-[var(--text-3)]" />
            <span>暂无活跃分享。在流程列表点击「管理分享链接…」即可生成。</span>
          </div>
        ) : (
          <div className="overflow-hidden rounded-xl border border-[var(--border)]">
            {items.map((it, idx) => {
              const d = daysLabel(it)
              return (
                <div
                  key={it.flow_id}
                  data-testid={`run29d-share-row-${it.flow_id}`}
                  className={`grid grid-cols-[1fr_auto] items-center gap-3 px-3.5 py-3 text-xs ${
                    idx > 0 ? 'border-t border-[var(--border)]' : ''
                  }`}
                >
                  <div className="min-w-0 space-y-1.5">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-[13px] font-medium text-[var(--text)]">{it.flow_name}</span>
                      {d.urgent && (
                        <span className="badge badge-amber shrink-0 rounded-md text-[10px]">即将过期</span>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-0.5 text-[11px] text-[var(--text-3)]">
                      <span className="flex items-center gap-1.5">
                        <ClockIcon
                          className={`shrink-0 ${d.urgent ? 'text-[var(--text-warn)]' : 'text-[var(--text-3)]'}`}
                        />
                        <b className={`font-medium ${d.urgent ? 'text-[var(--text-warn)]' : 'text-[var(--text-2)]'}`}>
                          {d.text}
                        </b>
                      </span>
                      <span className="font-mono">{it.token_prefix}…</span>
                      {/* Run30-E 访问码保护：已设码的分享显示徽标（仅布尔，不泄露码） */}
                      {it.has_access_code && (
                        <span className="badge badge-blue shrink-0 rounded-md text-[10px]" data-testid="run30e-has-code-badge">
                          已设访问码
                        </span>
                      )}
                      <span className="flex items-center gap-1">
                        <EyeIcon className="shrink-0" />
                        {/* Run29-D 访问统计：灰字小标签，未访问显示「未访问」 */}
                        <span data-testid="run29d-view-count">{it.view_count > 0 ? `访问 ${it.view_count} 次` : '未访问'}</span>
                      </span>
                      {/* Run37-D 最后访问时间：与 view_count 同一「成功查看」口径；无则「—」（fmtTime 默认占位） */}
                      <span data-testid="run37d-last-viewed">最后访问 {fmt(it.last_viewed_at)}</span>
                      <span>创建 {fmt(it.created_at)}</span>
                      {it.expires_at ? <span>到期 {fmt(it.expires_at)}</span> : <span>长期有效</span>}
                    </div>
                  </div>
                  <button
                    onClick={() => setConfirmRevoke(it)}
                    disabled={busyId !== null}
                    className="shrink-0 rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-2.5 py-1 text-[12px] text-[var(--text-danger)] transition-colors hover:bg-[var(--danger)]/20 disabled:opacity-50"
                  >
                    {busyId === it.flow_id ? '撤销中…' : '撤销'}
                  </button>
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* 清理过期分享确认（Run37-D：过期分享在列表本就隐藏，清理仅释放 DB 残留记录） */}
      {confirmCleanup && (
        <ConfirmDialog
          title="清理过期分享"
          message={
            <>
              将删除当前账号<strong className="text-[var(--text)]">全部已过期的分享记录</strong>
              （过期分享在列表中本就不显示，此处清理仅释放数据库残留；长期有效与未过期的分享不受影响）。确定清理？
            </>
          }
          confirmText="清理"
          danger
          onConfirm={cleanupExpired}
          onClose={() => setConfirmCleanup(false)}
        />
      )}

      {/* 撤销确认（旧链接立即失效） */}
      {confirmRevoke && (
        <ConfirmDialog
          title="撤销分享"
          message={
            <>
              撤销后「<strong className="text-[var(--text)]">{confirmRevoke.flow_name}</strong>
              」的分享链接立即失效，已拿到链接的人将无法再查看。确定撤销？
            </>
          }
          confirmText="撤销"
          danger
          onConfirm={revoke}
          onClose={() => setConfirmRevoke(null)}
        />
      )}
    </Modal>
  )
}
