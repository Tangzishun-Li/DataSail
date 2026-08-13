// 分享管理弹窗（H5）：分享一览 + 过期倒计时 + 单条/批量撤销。
// 数据源：GET /api/shares（仅本人创建、已归档流程隐藏；Run54-E 起已过期分享以
// 「已过期」高亮展示，可勾选批量撤销或一键清理），单条撤销走 DELETE /api/shares/{flow_id}，
// 批量撤销走 POST /api/shares/batch-revoke（Run54-E）。
// 安全约定同 ShareDialog：token 明文只在生成时返回一次，列表只展示前缀，
// 因此一览里无法复制完整链接（需要完整链接请进具体流程的分享管理重新生成）。
import { useCallback, useEffect, useMemo, useState } from 'react'
import { flowApi } from '../api/client'
import { fmtTime } from '../lib/time'
import { toast } from '../lib/toast'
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
  /** Run52-C 密码保护：是否已设置访问密码（不回传 hash/明文） */
  has_password: boolean
}

/** Run51-B：分享列表排序键（到期时间 / 访问次数 / 创建时间，默认到期时间升序与后端一致） */
type ShareSortKey = 'expires_at' | 'view_count' | 'created_at'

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

/** Run54-E 多选勾选框：遵循全站「无原生 checkbox」约定自绘（对齐 MonitorPage RunCheck / K3） */
function SelCheck({
  checked,
  partial,
  onChange,
  title,
  testId,
}: {
  checked: boolean
  /** 表头半选态（部分行已选时显示短横线） */
  partial?: boolean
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
        aria-label={title}
        title={title}
        data-testid={testId}
        onClick={onChange}
        className={`flex h-[16px] w-[16px] shrink-0 items-center justify-center rounded-[5px] border transition-all duration-150 ${
          checked
            ? 'border-[var(--accent)] bg-[var(--accent)] shadow-[0_0_8px_color-mix(in_srgb,var(--accent)_40%,transparent)]'
            : 'border-[var(--border-strong)] bg-transparent hover:border-[var(--accent)]'
        }`}
      >
        {checked && (
          <svg width="9" height="9" viewBox="0 0 10 10" fill="none" aria-hidden>
            <path d="M1.5 5.5 4 8l4.5-6" stroke="white" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        )}
        {partial && !checked && (
          <svg width="8" height="8" viewBox="0 0 8 8" fill="none" aria-hidden>
            <path d="M1.5 4h5" stroke="var(--accent)" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
        )}
      </button>
    </span>
  )
}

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
  /** Run51-B：搜索框原始值 + 已生效关键词（≥1 字符防抖 300ms 后走后端 keyword 参数） */
  const [searchInput, setSearchInput] = useState('')
  const [keyword, setKeyword] = useState('')
  /** Run51-B：三键排序（到期/访问/创建），默认到期时间升序（与后端默认一致）；同键再点反转方向 */
  const [sortKey, setSortKey] = useState<ShareSortKey>('expires_at')
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc')
  /** Run54-E：多选（key=flow_id）——刷新/搜索/排序即清空选中（沿 MonitorPage 多选约定） */
  const [selected, setSelected] = useState<Set<number>>(new Set())
  /** Run54-E：批量撤销确认弹窗开关 + 请求中 */
  const [batchRevokeOpen, setBatchRevokeOpen] = useState(false)
  const [batchRevoking, setBatchRevoking] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      setItems(
        await flowApi.listShares({
          keyword: keyword || undefined,
          sort: sortKey,
          order: sortDir,
        })
      )
      // Run54-E：列表重载后清空选中（批量撤销执行完 / 搜索排序变更后不留过期勾选）
      setSelected(new Set())
    } catch (err: any) {
      setError(err.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [keyword, sortKey, sortDir])

  useEffect(() => {
    load()
  }, [load])

  // Run51-B：关键词搜索防抖——输入 ≥1 字符（trim 后）300ms 才应用关键词并重拉列表；
  // 与已生效 keyword 相同（清空到空串 / 输入未变化）跳过，避免无谓请求；
  // Esc / 清空按钮 → searchInput 置空 → 防抖后 keyword 空 → 恢复全量列表。
  useEffect(() => {
    const k = searchInput.trim()
    if (k === keyword) return
    const t = setTimeout(() => setKeyword(k), 300)
    return () => clearTimeout(t)
  }, [searchInput, keyword])

  /** Run51-B：三键排序——同键循环升/降，换键沿用当前方向（与后端默认 expires_at asc 对齐） */
  const toggleSort = useCallback((key: ShareSortKey) => {
    if (key === sortKey) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortKey(key)
      setSortDir('asc')
    }
  }, [sortKey])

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

  // ============ Run54-E：多选 + 批量撤销 ============
  const allSelected = items.length > 0 && selected.size === items.length
  const someSelected = selected.size > 0 && !allSelected
  const toggleSelectAll = () => setSelected(allSelected ? new Set() : new Set(items.map((it) => it.flow_id)))
  const toggleSelectOne = (flowId: number) =>
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(flowId)) next.delete(flowId)
      else next.add(flowId)
      return next
    })
  /** 选中的行（⊆ 当前列表；确认弹窗影响面明细用） */
  const selectedItems = useMemo(() => items.filter((it) => selected.has(it.flow_id)), [items, selected])
  /** 选中行中含「已过期」的条数（剩余天数 ≤0；与行内「已过期」高亮同一口径） */
  const expiredSelected = useMemo(
    () => selectedItems.filter((it) => it.remaining_days <= 0).length,
    [selectedItems]
  )

  /** Run54-E：批量撤销选中分享（二次确认 → POST batch-revoke → toast revoked/skipped，刷新清空选中） */
  const batchRevoke = async () => {
    if (selected.size === 0 || batchRevoking) return
    setBatchRevokeOpen(false)
    setBatchRevoking(true)
    setError('')
    try {
      const r = await flowApi.batchRevokeShares([...selected])
      const skippedText = r.skipped.length ? `，${r.skipped.length} 条跳过（无权限或不存在）` : ''
      toast.success(`已撤销 ${r.revoked} 条分享${skippedText}`)
      await load() // 刷新列表 + 清空选中
    } catch (err: any) {
      toast.error(`批量撤销失败：${err.message || '网络错误'}`)
      setError(err.message || '批量撤销失败')
    } finally {
      setBatchRevoking(false)
    }
  }

  /** Run37-D 清理过期分享：一键清理全部已过期分享（Run54-E 起列表高亮展示过期行，清理后随之消失；toast 反馈条数） */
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
              当前共有 <strong className="text-[var(--text)]">{items.length} 条分享</strong>
              （仅本人创建；已归档流程自动隐藏，Run54-E 起已过期分享以橙色高亮展示）。分享为只读，
              有效期生成时可选 <strong className="text-[var(--text)]"> 1～365 天或长期有效</strong>，
              撤销后链接立即失效。
            </span>
          </p>
          {/* Run37-D 批量清理过期分享：一键清理全部已过期分享（Run54-E 起列表高亮展示过期行，可勾选批量撤销或此处一次清空） */}
          <button
            onClick={() => setConfirmCleanup(true)}
            disabled={cleaning}
            data-testid="run37d-cleanup-btn"
            className="shrink-0 rounded-md border border-[var(--border)] bg-[var(--bg2)] px-2.5 py-1 text-[12px] text-[var(--text-2)] transition-colors hover:border-[var(--danger)]/40 hover:text-[var(--text-danger)] disabled:opacity-50"
          >
            {cleaning ? '清理中…' : '清理过期分享'}
          </button>
        </div>

        {/* Run51-B：关键词搜索（≥1 字符防抖 300ms 走后端 keyword）+ 三键排序条（到期/访问/创建循环升/降） */}
        <div className="flex items-center gap-3">
          <div className="relative flex-1">
            <svg
              className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
              width="12"
              height="12"
              viewBox="0 0 16 16"
              fill="none"
              aria-hidden
            >
              <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
              <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
            <input
              data-testid="run51b-share-search"
              className="input w-full py-1.5 pl-8 pr-8 text-[12px]"
              placeholder="按流程名搜索分享…"
              aria-label="搜索分享"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape' && searchInput) {
                  // Run51-B：搜索框有内容时 Esc 只清空搜索复原列表（stopPropagation 拦截
                  // Modal 的 document 级 Esc 关闭），搜索框为空时 Esc 仍按惯例关闭弹窗
                  e.stopPropagation()
                  setSearchInput('')
                }
              }}
            />
            {searchInput && (
              <button
                type="button"
                onClick={() => setSearchInput('')}
                title="清空搜索"
                aria-label="清空搜索"
                data-testid="run51b-share-search-clear"
                className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
              >
                <svg width="9" height="9" viewBox="0 0 9 9" fill="none" aria-hidden>
                  <path d="M1 1L8 8M8 1L1 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </button>
            )}
          </div>
          {/* 排序条：到期/访问/创建三键，同键循环升/降（复用 SortHeader 交互先例：aria 文案 + ▲/▼ 指示） */}
          <div className="flex shrink-0 items-center gap-1 text-[12px]" role="group" aria-label="排序">
            {(
              [
                { key: 'expires_at', label: '到期' },
                { key: 'view_count', label: '访问' },
                { key: 'created_at', label: '创建' },
              ] as const
            ).map(({ key, label }) => {
              const active = sortKey === key
              const dirLabel = sortDir === 'asc' ? '升序' : '降序'
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => toggleSort(key)}
                  aria-label={`按${label}排序${active ? `，当前${dirLabel}` : ''}`}
                  title={`按${label}排序${active ? `（当前${dirLabel}，再次点击反转）` : ''}`}
                  data-testid={`run51b-sort-${key}`}
                  className={`cursor-pointer select-none rounded-md px-2 py-1 transition-colors ${
                    active
                      ? 'bg-[var(--accent)]/10 font-medium text-[var(--accent)]'
                      : 'text-[var(--text-3)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-2)]'
                  }`}
                >
                  {label}
                  {active && (
                    <span
                      aria-label={`排序指示：按${label}${dirLabel}`}
                      className="ml-1 text-[9px] leading-none text-[var(--accent)]"
                    >
                      {sortDir === 'asc' ? '▲' : '▼'}
                    </span>
                  )}
                </button>
              )
            })}
          </div>
        </div>

        {/* Run54-E：多选工具条——全选（当前列表）+ 选中 ≥1 条后出现批量撤销/取消选择；过期与未过期行可混合多选 */}
        {items.length > 0 && (
          <div className="flex items-center gap-2">
            <SelCheck
              checked={allSelected}
              partial={someSelected}
              onChange={toggleSelectAll}
              title={allSelected ? '取消全选' : '全选当前列表'}
              testId="run54e-select-all"
            />
            <span className="text-[11px] text-[var(--text-3)]">全选</span>
            {selected.size > 0 && (
              <div
                data-testid="run54e-batch-toolbar"
                className="ml-1 flex items-center gap-2 rounded-md border border-[color-mix(in_srgb,var(--accent)_30%,transparent)] bg-[color-mix(in_srgb,var(--accent)_7%,var(--bg2))] px-2.5 py-1"
              >
                <span className="text-[11px] text-[var(--text-2)]">
                  已选 <b className="tnum font-medium text-[var(--accent)]">{selected.size}</b> 条
                  {expiredSelected > 0 && (
                    <span className="ml-1.5 text-[11px] text-[var(--text-warn)]">（含 {expiredSelected} 条已过期）</span>
                  )}
                </span>
                <button
                  onClick={() => setBatchRevokeOpen(true)}
                  disabled={batchRevoking}
                  data-testid="run54e-batch-revoke"
                  className="shrink-0 rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-2.5 py-0.5 text-[12px] text-[var(--text-danger)] transition-colors hover:bg-[var(--danger)]/20 disabled:opacity-50"
                >
                  {batchRevoking ? '撤销中…' : `撤销（${selected.size}）`}
                </button>
                <button
                  onClick={() => setSelected(new Set())}
                  disabled={batchRevoking}
                  className="shrink-0 rounded-md px-1.5 py-0.5 text-[11px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-2)]"
                >
                  取消选择
                </button>
              </div>
            )}
          </div>
        )}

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
            <span data-testid="run51b-share-empty">
              {keyword ? (
                <>
                  没有找到包含「<strong className="text-[var(--text)]">{keyword}</strong>」的分享，换个关键词试试。
                </>
              ) : (
                <>暂无分享。在流程列表点击「管理分享链接…」即可生成。</>
              )}
            </span>
          </div>
        ) : (
          <div className="overflow-hidden rounded-xl border border-[var(--border)]">
            {items.map((it, idx) => {
              const d = daysLabel(it)
              const isChecked = selected.has(it.flow_id)
              return (
                <div
                  key={it.flow_id}
                  data-testid={`run29d-share-row-${it.flow_id}`}
                  onClick={() => selected.size > 0 && toggleSelectOne(it.flow_id)}
                  className={`grid grid-cols-[auto_1fr_auto] items-center gap-3 px-3.5 py-3 text-xs ${
                    idx > 0 ? 'border-t border-[var(--border)]' : ''
                  } ${isChecked ? 'bg-[var(--accent)]/5' : ''} ${selected.size > 0 ? 'cursor-pointer' : ''}`}
                >
                  {/* Run54-E：行勾选框——过期高亮行与未过期行均可勾选混合批量撤销 */}
                  <SelCheck
                    checked={isChecked}
                    onChange={() => toggleSelectOne(it.flow_id)}
                    title={isChecked ? `取消选择「${it.flow_name}」` : `选择「${it.flow_name}」`}
                    testId={`run54e-check-${it.flow_id}`}
                  />
                  <div className="min-w-0 space-y-1.5">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-[13px] font-medium text-[var(--text)]">{it.flow_name}</span>
                      {d.urgent && (
                        <span
                          className="badge badge-amber shrink-0 rounded-md text-[10px]"
                          data-testid={d.text === '已过期' ? 'run54e-expired-badge' : undefined}
                        >
                          {d.text === '已过期' ? '已过期' : '即将过期'}
                        </span>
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
                      {/* Run52-C 密码保护：已设密码的分享显示徽标（仅布尔，不泄露密码） */}
                      {it.has_password && (
                        <span className="badge badge-blue shrink-0 rounded-md text-[10px]" data-testid="run52c-has-password-badge">
                          已设密码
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
                    onClick={(e) => {
                      e.stopPropagation() // Run54-E：批量选择模式下点击行会切换勾选，单条撤销按钮须隔离
                      setConfirmRevoke(it)
                    }}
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

      {/* 清理过期分享确认（Run37-D：一键清理全部已过期分享，列表中的「已过期」高亮行随之消失） */}
      {confirmCleanup && (
        <ConfirmDialog
          title="清理过期分享"
          message={
            <>
              将删除当前账号<strong className="text-[var(--text)]">全部已过期的分享记录</strong>
              （列表中以「已过期」高亮展示的行将被一并移除；长期有效与未过期的分享不受影响）。确定清理？
            </>
          }
          confirmText="清理"
          danger
          onConfirm={cleanupExpired}
          onClose={() => setConfirmCleanup(false)}
        />
      )}

      {/* Run54-E 批量撤销确认：列出影响面（选中 N 条含 X 条已过期 + 明细），确认后一次批量撤销 */}
      {batchRevokeOpen && (
        <ConfirmDialog
          title="批量撤销分享"
          message={
            <>
              将撤销选中的 <strong className="text-[var(--text)]">{selected.size} 条分享</strong>
              {expiredSelected > 0 && (
                <>
                  ，其中 <strong className="text-[var(--text-warn)]">{expiredSelected} 条已过期</strong>
                </>
              )}
              ，撤销后链接立即失效，已拿到链接的人将无法再查看。确定撤销？
              <ul className="mt-2 space-y-0.5 text-[12px] text-[var(--text-3)]">
                {selectedItems.slice(0, 8).map((it) => (
                  <li key={it.flow_id} className="truncate">
                    {it.flow_name}
                    {it.remaining_days <= 0 && <span className="text-[var(--text-warn)]">（已过期）</span>}
                  </li>
                ))}
                {selected.size > 8 && <li className="pt-0.5 text-[var(--text-3)]">…等共 {selected.size} 条</li>}
              </ul>
            </>
          }
          confirmText={`撤销 ${selected.size} 条`}
          danger
          onConfirm={batchRevoke}
          onClose={() => setBatchRevokeOpen(false)}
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
