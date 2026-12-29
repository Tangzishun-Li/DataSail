// 版本历史共用入口。恢复只写草稿，回滚则立即生成新发布版本。
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { flowApi, openApiUrl } from '../api/client'
import type { DslDiffEdge, DslDiffNode, DslDiffResult, FlowDSL, NodeType } from '../types'
import { NODE_META } from '../types'
import { fmtTime } from '../lib/time'
import { Modal, Segmented, Select } from './ui'

type VersionItem = { version: string; created_at: string | null; note?: string | null }

const C = {
  green: '#22c55e',
  red: '#ef4444',
  amber: '#f59e0b',
  gray: '#6f6f78',
}

function fmtVal(v: any): string {
  if (v === undefined) return '（无）'
  if (typeof v === 'string') return v.length > 80 ? v.slice(0, 80) + '…' : v
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

function nodeName(n: { id: string; type: string; label: string }): string {
  return n.label || NODE_META[n.type as NodeType]?.label || n.id
}

function DiffSection({ title, color, children }: { title: string; color: string; children: ReactNode }) {
  return (
    <div className="overflow-hidden rounded-md border border-[var(--border)]">
      <div className="border-b border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[11px] font-semibold" style={{ color }}>
        {title}
      </div>
      <div className="divide-y divide-[#26262b] bg-[var(--bg1)]/60">{children}</div>
    </div>
  )
}

function NodeRow({ node, kind }: { node: DslDiffNode; kind: 'added' | 'removed' | 'modified' }) {
  const color = C[kind === 'added' ? 'green' : kind === 'removed' ? 'red' : 'amber']
  const hasConfig = node.config && Object.keys(node.config).length > 0
  return (
    <div className="px-3 py-2">
      <div className="flex items-center gap-2">
        <span className="inline-block h-2 w-2 shrink-0 rounded-full" style={{ background: color }} />
        <span className="min-w-0 flex-1 truncate text-[12px] text-[var(--text)]">
          <span className="mr-1.5 font-mono text-[11px] text-[var(--text-3)]">{node.id}</span>
          {nodeName(node)}
        </span>
        <span className="badge shrink-0 !py-0.5 !text-[10px]">{node.type}</span>
      </div>
      {kind === 'modified' && node.changes && node.changes.length > 0 && (
        <div className="mt-1.5 space-y-1 pl-4">
          {node.changes.map((c, i) => (
            <div key={i} className="flex items-baseline gap-2 font-mono text-[10px] leading-snug">
              <span className="shrink-0 text-[var(--text-3)]">{c.field}</span>
              <span className="min-w-0 max-w-[220px] truncate text-[var(--text-danger)] line-through decoration-[#ef4444]/40" title={fmtVal(c.before)}>
                {fmtVal(c.before)}
              </span>
              <span className="shrink-0 text-[var(--text-3)]">→</span>
              <span className="min-w-0 max-w-[220px] truncate text-[var(--text-ok)]" title={fmtVal(c.after)}>
                {fmtVal(c.after)}
              </span>
            </div>
          ))}
        </div>
      )}
      {hasConfig && kind !== 'modified' && (
        <details className="mt-1 pl-4">
          <summary className="cursor-pointer text-[10px] text-[var(--text-3)] hover:text-[var(--text-2)]">配置</summary>
          <pre className="mt-1 max-h-36 overflow-auto rounded bg-[var(--bg0)] p-2 font-mono text-[10px] leading-relaxed text-[var(--text-2)]">
            {JSON.stringify(node.config, null, 1)}
          </pre>
        </details>
      )}
    </div>
  )
}

function EdgeRow({ edge, kind }: { edge: DslDiffEdge; kind: 'added' | 'removed' | 'modified' }) {
  const color = C[kind === 'added' ? 'green' : kind === 'removed' ? 'red' : 'amber']
  const cond = (e: { source?: string; target?: string; condition?: boolean }) =>
    e.condition !== undefined ? ` · ${e.condition ? 'true' : 'false'}` : ''
  return (
    <div className="flex items-center gap-2 px-3 py-2 text-[11px]">
      <span className="inline-block h-2 w-2 shrink-0 rounded-full" style={{ background: color }} />
      <span className="font-mono text-[10px] text-[var(--text-3)]">{edge.id}</span>
      {kind === 'modified' && edge.before && edge.after ? (
        <>
          <span className="truncate font-mono text-[var(--text-danger)] line-through decoration-[#ef4444]/40">
            {edge.before.source} → {edge.before.target}
            {cond(edge.before)}
          </span>
          <span className="shrink-0 text-[var(--text-3)]">→</span>
          <span className="truncate font-mono text-[var(--text-ok)]">
            {edge.after.source} → {edge.after.target}
            {cond(edge.after)}
          </span>
        </>
      ) : (
        <span className="truncate font-mono text-[var(--text)]">
          {edge.source} → {edge.target}
          {cond(edge)}
        </span>
      )}
    </div>
  )
}

function SummaryChip({ color, children }: { color: string; children: ReactNode }) {
  return (
    <span
      className="rounded-full border px-2 py-0.5 text-[11px] font-medium"
      style={{ color, borderColor: `${color}55`, background: `${color}14` }}
    >
      {children}
    </span>
  )
}

type Tab = 'diff' | 'preview'

export default function VersionHistoryModal({
  flowId,
  flowName,
  versions,
  currentVersion,
  openDisabled,
  draftWarning,
  writeBlocked,
  readOnly = false,
  onRestoreDraft,
  onClose,
  onRollback,
}: {
  flowId: number
  flowName: string
  versions: VersionItem[]
  currentVersion: string
  /** Run27-E：开放端口已下架时顶部提示（版本历史/回滚不受下架影响，仅对外端口停用） */
  openDisabled?: boolean
  draftWarning?: string
  writeBlocked?: string
  readOnly?: boolean
  onRestoreDraft: (version: string) => Promise<void>
  onClose: () => void
  onRollback: (version: string) => void
}) {
  const [tab, setTab] = useState<Tab>('diff')
  const [from, setFrom] = useState('current')
  const [to, setTo] = useState('')
  const [diff, setDiff] = useState<DslDiffResult | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState<string | null>(null)
  /** DSL 预览 tab：选中的版本 + 其只读 DSL */
  const [selectedVersion, setSelectedVersion] = useState('')
  const [previewDsl, setPreviewDsl] = useState<FlowDSL | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [previewError, setPreviewError] = useState('')
  const [restoreTarget, setRestoreTarget] = useState<VersionItem | null>(null)
  const [restoring, setRestoring] = useState(false)
  const [restoreError, setRestoreError] = useState('')
  const diffRequest = useRef(0)
  const previewRequest = useRef(0)

  // 服务端按字符串排序，v10 之后不能依靠数组末项判断当前发布版本。
  const ordered = useMemo(
    () => [...versions].sort((a, b) => b.version.localeCompare(a.version, 'en', { numeric: true })),
    [versions]
  )
  const latest = ordered.find((v) => v.version === currentVersion)?.version ?? ordered[0]?.version ?? ''
  const options = useMemo(() => ['current', ...ordered.map((v) => v.version)], [ordered])
  const optionLabels = useMemo(
    () => ({
      current: '已保存草稿',
      ...Object.fromEntries(
        versions.map((v) => [v.version, `${v.version} · ${fmtTime(v.created_at, '')}`])
      ),
    }),
    [versions]
  )

  const load = async (a: string, b: string) => {
    if (!a || !b) return
    const id = ++diffRequest.current
    setLoading(true)
    setError('')
    setDiff(null)
    try {
      const result = await flowApi.diffVersion(flowId, b, a)
      if (id === diffRequest.current) setDiff(result)
    } catch (err: any) {
      if (id === diffRequest.current) setError(err.message || '对比失败')
    } finally {
      if (id === diffRequest.current) setLoading(false)
    }
  }

  const loadPreview = async (v: string) => {
    const id = ++previewRequest.current
    setSelectedVersion(v)
    setPreviewDsl(null)
    setPreviewLoading(true)
    setPreviewError('')
    try {
      const result = await flowApi.versionDsl(flowId, v)
      if (id === previewRequest.current) setPreviewDsl(result)
    } catch (err: any) {
      if (id === previewRequest.current) setPreviewError(err.message || '加载失败')
    } finally {
      if (id === previewRequest.current) setPreviewLoading(false)
    }
  }

  // 列表入口先开弹窗再取版本，因此也要响应首批版本到达及回滚后的版本切换。
  useEffect(() => {
    if (!latest) return
    setFrom('current')
    setTo(latest)
    void load('current', latest)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [flowId, latest])

  /** 左列点击：diff tab 下与最新版对比；preview tab 下预览该版本 DSL */
  const selectVersion = (v: string, targetTab = tab) => {
    setTab(targetTab)
    if (targetTab === 'preview') {
      loadPreview(v)
      return
    }
    if (latest === v) {
      setFrom('current')
      setTo(v)
      load('current', v)
    } else {
      setFrom(v)
      setTo(latest)
      load(v, latest)
    }
  }

  const copyUrl = (v: string) => {
    navigator.clipboard?.writeText(openApiUrl(flowId, v))
    setCopied(v)
    setTimeout(() => setCopied((c) => (c === v ? null : c)), 1500)
  }

  const s = diff?.summary
  const totalChanges = s ? s.nodes_added + s.nodes_removed + s.nodes_modified + s.edges_added + s.edges_removed + s.edges_modified : 0
  const comparedVersion = to === 'current' || (to === latest && from !== 'current') ? from : to
  const highlightedVersion = tab === 'preview' ? selectedVersion : comparedVersion

  if (restoreTarget) {
    const target = restoreTarget
    const cancel = () => {
      if (!restoring) setRestoreTarget(null)
    }
    const compareDraft = () => {
      setRestoreTarget(null)
      setTab('diff')
      setFrom('current')
      setTo(target.version)
      void load('current', target.version)
    }
    const confirm = async () => {
      if (restoring || writeBlocked || readOnly) return
      setRestoring(true)
      setRestoreError('')
      try {
        await onRestoreDraft(target.version)
        onClose()
      } catch (err: any) {
        setRestoreError(err.message || '恢复失败，请稍后再试')
      } finally {
        setRestoring(false)
      }
    }
    return (
      <Modal
        title={`将 ${target.version} 恢复到草稿？`}
        width={460}
        onClose={cancel}
        footer={
          <>
            <button className="btn mr-auto" disabled={restoring} onClick={compareDraft}>先对比草稿</button>
            <button className="btn" disabled={restoring} onClick={cancel}>取消</button>
            <button className="btn btn-primary" disabled={restoring || readOnly || !!writeBlocked} onClick={confirm}>
              {restoring ? '正在恢复…' : '确认恢复到草稿'}
            </button>
          </>
        }
      >
        <div className="space-y-3 text-[13px] leading-relaxed text-[var(--text-2)]">
          <div className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2">
            <div className="break-words font-medium text-[var(--text)]">{flowName} · {target.version}</div>
            {target.note && <div className="mt-1 break-words text-xs">{target.note}</div>}
          </div>
          <p>
            这会覆盖并保存当前草稿的流程定义和字段备注。流程名称、描述和标签会保留。
            如需保留当前改动，请先保存草稿，再另存为副本。
          </p>
          {draftWarning && <p className="text-[var(--text-warn)]">{draftWarning}</p>}
          <p className="text-[var(--text-ok)]">不会发布新版本。已发布版本及其 API 地址保持不变。</p>
          <p className="text-xs text-[var(--text-warn)]">若其他流程将它作为子流程调用，下次运行会读取恢复后的草稿。</p>
          {writeBlocked && !restoring && <p role="status">{writeBlocked}</p>}
          {restoreError && <p role="alert" className="break-words text-[var(--text-danger)]">{restoreError}</p>}
        </div>
      </Modal>
    )
  }

  return (
    <Modal title={`版本历史（${versions.length}）`} width={1000} onClose={writeBlocked ? () => {} : onClose}>
      <div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-[var(--text-2)]">
        <span className="badge badge-blue">恢复到草稿</span>
        <span>仅替换草稿，保留已发布版本和调用地址</span>
        <span className="text-[var(--text-warn)]">回滚并发布会同时生成新的发布版本</span>
      </div>
      {(draftWarning || writeBlocked) && (
        <div role="status" className="mb-3 text-xs text-[var(--text-warn)]">{writeBlocked || draftWarning}</div>
      )}
      {/* Run27-E：开放端口已下架 → 版本历史提示（各历史版本 URL 同样停用，恢复后立即可用） */}
      {openDisabled && (
        <div className="mb-3 rounded-md border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-3 py-2 text-[11px] leading-relaxed text-[var(--text-warn)]">
          ⚠ 开放端口已下架：所有已发布版本（含下方各版本）的外部调用均返回 409。版本历史 / 回滚不受影响；恢复开放后原地址立即可用。
        </div>
      )}
      <div className="flex h-[62vh] min-h-[380px] gap-3">
        {/* 左列：版本列表 */}
        <div className="flex w-64 shrink-0 flex-col overflow-hidden rounded-md border border-[var(--border)]">
          <div className="border-b border-[var(--border)] bg-[var(--bg2)] px-3 py-2 text-[11px] font-semibold text-[var(--text-2)]">
            已发布版本
          </div>
          <div className="min-h-0 flex-1 divide-y divide-[#26262b] overflow-y-auto">
            {ordered.map((v) => (
              <div
                key={v.version}
                data-version={v.version}
                className={`cursor-pointer px-3 py-2 transition-colors ${
                  highlightedVersion === v.version
                    ? 'bg-[var(--accent)]/10' : 'hover:bg-[var(--bg2)]'
                }`}
                onClick={() => selectVersion(v.version)}
                title="点击查看该版本（对比或预览）"
              >
                <div className="flex items-center gap-1.5">
                  <span className="font-mono text-[12px] font-semibold text-[var(--text)]">{v.version}</span>
                  {v.version === currentVersion && <span className="badge badge-green !py-0 !text-[9px]">当前发布</span>}
                  {v.version === latest && v.version !== currentVersion && (
                    <span className="badge badge-blue !py-0 !text-[9px]">最新</span>
                  )}
                  <span className="ml-auto text-[10px] text-[var(--text-3)]">
                    {fmtTime(v.created_at, '')}

                  </span>
                </div>
                {/* Run42-C：发布版本备注——有说明显示说明（超长截断+悬浮全文），无说明显示「—」 */}
                {v.note ? (
                  <div className="mt-1 truncate text-[10px] text-[var(--text-2)]" title={v.note}>
                    {v.note}
                  </div>
                ) : (
                  <div className="mt-1 text-[10px] text-[var(--text-3)]">—</div>
                )}
                <div className="mt-1.5 flex items-center gap-1">
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      selectVersion(v.version, 'diff')
                    }}
                    className="rounded border border-[var(--accent)]/40 bg-[var(--accent)]/10 px-1.5 py-0.5 text-[10px] text-[var(--text-info)] transition-colors hover:bg-[var(--accent)]/20"
                    title={`对比 ${v.version} 与${latest === v.version ? '已保存草稿' : `最新版本 ${latest}`}`}
                  >
                    对比
                  </button>
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      selectVersion(v.version, 'preview')
                    }}
                    className="rounded border border-[var(--border)] bg-[var(--bg-input)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)] transition-colors hover:text-[var(--text)]"
                    title={`预览 ${v.version} 的完整 DSL（只读）`}
                  >
                    预览
                  </button>
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      copyUrl(v.version)
                    }}
                    className="ml-auto rounded border border-[var(--border)] bg-[var(--bg-input)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)] transition-colors hover:text-[var(--text)]"
                    title={`复制 ${v.version} 的开放端口调用地址`}
                  >
                    {copied === v.version ? '已复制 ✓' : '复制地址'}
                  </button>
                </div>
                <div className="mt-2 grid grid-cols-2 gap-2">
                  <button
                    disabled={readOnly || !!writeBlocked}
                    onClick={(e) => {
                      e.stopPropagation()
                      setRestoreError('')
                      setRestoreTarget(v)
                    }}
                    className="rounded-md border border-[var(--accent)]/40 bg-[var(--accent)]/10 py-1 text-[11px] font-medium text-[var(--text-info)] transition-colors hover:bg-[var(--accent)]/20 disabled:opacity-50"
                    title={`用 ${v.version} 覆盖当前草稿，不发布`}
                  >
                    恢复到草稿
                  </button>
                  <button
                    disabled={readOnly || !!writeBlocked}
                    onClick={(e) => {
                      e.stopPropagation()
                      onRollback(v.version)
                    }}
                    className="rounded-md border border-[var(--warn)]/40 bg-[var(--warn)]/10 py-1 text-[11px] text-[var(--text-warn)] transition-colors hover:bg-[var(--warn)]/20 disabled:opacity-50"
                    title={`用 ${v.version} 的流程定义替换当前草稿并立即发布为新版本`}
                  >
                    回滚并发布
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* 右列：Segmented 切换 对比 / 预览 */}
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <Segmented
            value={tab}
            onChange={(t) => {
              setTab(t)
              if (t === 'preview' && !selectedVersion) {
                if (latest) loadPreview(latest)
              }
            }}
            options={[
              { value: 'diff', label: '版本对比' },
              { value: 'preview', label: 'DSL 预览' },
            ]}
          />

          {tab === 'diff' ? (
            <>
              <div className="flex items-center gap-2">
                <div className="w-44 shrink-0">
                  <Select value={from} options={options} optionLabels={optionLabels} onChange={(v) => { setFrom(v); load(v, to) }} />
                </div>
                <button
                  onClick={() => { const t = to; setTo(from); setFrom(t); load(t, from) }}
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--border)] bg-[var(--bg-input)] text-[var(--text-2)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text)]"
                  title="交换对比方向"
                >
                  <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
                    <path d="M2 4h11 M10 1l3 3-3 3 M14 12H3 M6 9l-3 3 3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </button>
                <div className="w-44 shrink-0">
                  <Select value={to} options={options} optionLabels={optionLabels} onChange={(v) => { setTo(v); load(from, v) }} />
                </div>
                <span className="min-w-0 flex-1 truncate text-[11px] text-[var(--text-3)]">
                  新增<strong className="mx-0.5 text-[var(--text-ok)]">绿</strong>·删除<strong className="mx-0.5 text-[var(--text-danger)]">红</strong>·修改<strong className="mx-0.5 text-[var(--text-warn)]">黄</strong>（画布坐标与字段字典不计入）
                </span>
              </div>

              {loading && <div className="flex flex-1 items-center justify-center text-xs text-[var(--text-3)]">对比中…</div>}
              {error && (
                <div className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--text-danger)]">{error}</div>
              )}
              {!loading && !error && diff && (
                <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-0.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[11px] text-[var(--text-2)]">
                      <span className="font-mono text-[var(--text)]">{diff.from_version === 'current' ? '已保存草稿' : diff.from_version}</span>
                      {'  →  '}
                      <span className="font-mono text-[var(--text)]">{diff.to_version === 'current' ? '已保存草稿' : diff.to_version}</span>
                    </span>
                    {s && (
                      <span className="flex flex-wrap gap-1">
                        {s.nodes_added > 0 && <SummaryChip color={C.green}>+{s.nodes_added} 节点</SummaryChip>}
                        {s.nodes_removed > 0 && <SummaryChip color={C.red}>-{s.nodes_removed} 节点</SummaryChip>}
                        {s.nodes_modified > 0 && <SummaryChip color={C.amber}>{s.nodes_modified} 处节点修改</SummaryChip>}
                        {s.edges_added > 0 && <SummaryChip color={C.green}>+{s.edges_added} 边</SummaryChip>}
                        {s.edges_removed > 0 && <SummaryChip color={C.red}>-{s.edges_removed} 边</SummaryChip>}
                        {s.edges_modified > 0 && <SummaryChip color={C.amber}>{s.edges_modified} 处边修改</SummaryChip>}
                        {totalChanges === 0 && <SummaryChip color={C.gray}>节点和连线无差异</SummaryChip>}
                      </span>
                    )}
                  </div>

                  {totalChanges === 0 && (
                    <div className="rounded-md border border-dashed border-[var(--border)] p-6 text-center text-xs text-[var(--text-3)]">
                      两个版本之间没有流程差异。
                      <br />
                      <span className="text-[10px]">画布坐标调整与字段字典（字段备注）变化不计入对比</span>
                    </div>
                  )}

                  {s && s.nodes_added > 0 && (
                    <DiffSection title={`新增节点（${s.nodes_added}）`} color={C.green}>
                      {diff.nodes.added.map((n) => <NodeRow key={n.id} node={n} kind="added" />)}
                    </DiffSection>
                  )}
                  {s && s.nodes_removed > 0 && (
                    <DiffSection title={`删除节点（${s.nodes_removed}）`} color={C.red}>
                      {diff.nodes.removed.map((n) => <NodeRow key={n.id} node={n} kind="removed" />)}
                    </DiffSection>
                  )}
                  {s && s.nodes_modified > 0 && (
                    <DiffSection title={`修改节点（${s.nodes_modified}）`} color={C.amber}>
                      {diff.nodes.modified.map((n) => <NodeRow key={n.id} node={n} kind="modified" />)}
                    </DiffSection>
                  )}
                  {(s && (s.edges_added > 0 || s.edges_removed > 0 || s.edges_modified > 0)) && (
                    <DiffSection
                      title={`边变化（${(s.edges_added || 0) + (s.edges_removed || 0) + (s.edges_modified || 0)}）`}
                      color={C.gray}
                    >
                      {diff.edges.added.map((e) => <EdgeRow key={e.id} edge={e} kind="added" />)}
                      {diff.edges.removed.map((e) => <EdgeRow key={e.id} edge={e} kind="removed" />)}
                      {diff.edges.modified.map((e) => <EdgeRow key={e.id} edge={e} kind="modified" />)}
                    </DiffSection>
                  )}
                </div>
              )}
            </>
          ) : (
            /* ---------- DSL 预览 tab：任意版本只读 JSON + 节点/连线统计 ---------- */
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="mb-1.5 flex items-center gap-2 text-[11px] text-[var(--text-3)]">
                <span className="font-medium uppercase tracking-wider">DSL 预览（只读）</span>
                {selectedVersion && <span className="badge">{selectedVersion}</span>}
                {previewDsl && (
                  <span className="ml-auto">
                    {previewDsl.nodes?.length ?? 0} 节点 · {previewDsl.edges?.length ?? 0} 连线
                  </span>
                )}
              </div>
              {previewLoading && (
                <div className="rounded-md border border-[var(--border)] p-8 text-center text-xs text-[var(--text-3)]">加载中…</div>
              )}
              {!previewLoading && previewError && (
                <div className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--text-danger)]">
                  {previewError}
                </div>
              )}
              {!previewLoading && !previewError && previewDsl && (
                <pre className="min-h-0 flex-1 overflow-auto rounded-md border border-[var(--border)] bg-[var(--bg0)] p-3 font-mono text-[11px] leading-relaxed text-[var(--text-2)]">
                  {JSON.stringify(previewDsl, null, 2)}
                </pre>
              )}
              {!previewLoading && !previewError && !previewDsl && (
                <div className="rounded-md border border-dashed border-[var(--border)] p-8 text-center text-xs text-[var(--text-3)]">
                  点击左侧版本（或「预览」按钮）查看该版本的完整 DSL
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </Modal>
  )
}
