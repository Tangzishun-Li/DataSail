import { SOURCE_LABEL } from '../lib/runLabels'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import EmptyState from './EmptyState'
import { LoadError, SkeletonBlock } from './Skeleton'
import ResultTable from './ResultTable'
import { aiApi, ApiError, downloadFileCompat, flowApi, runsApi } from '../api/client'
import { fmtTime } from '../lib/time'
import { cellAddress } from '../lib/cellAddress'

import { toast } from '../lib/toast'
import { copyText } from '../lib/clipboard'
import type { FlowDSL, FlowRun, NodeOutputFrame } from '../types'
import AiExplainDialog from './AiExplainDialog'
import AiOptimizeDialog from './AiOptimizeDialog'
import { ConfirmDialog, Menu, Modal } from './ui'

/**
 * S2 运行详情抽屉：单次调用「发了什么参数（脱敏）、返回什么、多久」。
 *
 * - 右侧滑出 + 遮罩点击/Esc 关闭；
 * - 请求参数只读 JSON（脱敏快照 request_params_masked，敏感键永远显示 ******）；
 * - 响应预览表格（前 10 行，沿用试运行结果面板的表格样式）；
 * - 耗时/状态徽标、错误红色块；
 * - 历史数据（has_detail=false，无快照字段）→ EmptyState「该版本未记录详情」。
 *
 * L2：running 行提供「取消运行」入口（确认弹窗 → POST cancel → onCancelled 刷新）；
 * L5：运行有参数快照时提供「重新运行」——确认弹窗预览参数（脱敏），
 *   调 POST /api/runs/{id}/rerun，优先使用原发布版本。确认时核对当次实际版本。
 */
const fmtMs = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${ms} ms`)

function StatusBadge({ status }: { status: FlowRun['status'] }) {
  if (status === 'ok') return <span className="badge badge-green">成功</span>
  if (status === 'error') return <span className="badge badge-red">失败</span>
  if (status === 'rate_limited') return <span className="badge badge-amber">限流</span>
  // L2：已取消用紫色徽标（区别于失败红色）
  if (status === 'cancelled') return <span className="badge badge-violet">已取消</span>
  if (status === 'running')
    return (
      <span className="badge badge-blue flex items-center gap-1.5">
        <i className="ds-pulse-dot inline-block" style={{ background: '#3b82f6' }} />
        运行中
      </span>
    )
  return <span className="badge">{status}</span>
}

/** I4：解析导出响应头里的元信息（截断标记 / 行数），失败静默降级为 null */
function parseExportMeta(raw: string | null): { truncated?: boolean; row_count?: number; exported_rows?: number } | null {
  if (!raw) return null
  try {
    return JSON.parse(raw)
  } catch {
    return null
  }
}

/** 响应预览表格：记录型输出（{records, total}）渲染前 10 行；其它形状 JSON 展示 */
function PreviewBlock({ preview }: { preview: any }) {
  const records = Array.isArray(preview?.records) ? preview.records : null
  const cols = useMemo(() => {
    if (!records) return []
    const set = new Set<string>()
    for (const r of records) for (const k of Object.keys(r ?? {})) set.add(k)
    return [...set]
  }, [records])

  if (!records) {
    return (
      <div className="max-h-64 overflow-auto rounded-md border border-[var(--border)] bg-[var(--bg0)] p-3">
        <pre className="font-mono text-[10px] leading-relaxed text-[var(--text-2)]">
          {preview === null || preview === undefined ? '无输出' : JSON.stringify(preview, null, 1)}
        </pre>
      </div>
    )
  }
  if (records.length === 0) {
    return (
      <div className="rounded-md border border-dashed border-[var(--border)] p-4 text-center text-[11px] text-[var(--text-3)]">
        无输出记录
      </div>
    )
  }
  return (
    <ResultTable
      wrapperClassName="rounded-md border border-[var(--border)]"
      tableClassName="!text-xs"
      columns={cols.map((c) => ({ key: c, label: c, width: 140, mono: true }))}
      rows={records as Record<string, unknown>[]}
      resizable
      columnToggle
      storageKey="run-detail-preview"
      exportVisible
      maxHeight={320}
      emptyText="无输出记录"
      // Run40-E：脱敏列清单透传（output_preview 保留 _masked_columns）——列头 🔒 提示
      maskedColumns={Array.isArray(preview?._masked_columns) ? preview._masked_columns : undefined}
    />
  )
}

/**
 * M4 节点级结果区：全量运行（schedule/webhook/open）落库的是摘要——
 * 每节点 id/名称 + 行数/字段数 + 前 N 行预览 + 缓存/mock/截断徽标；
 * 失败节点红色标记 + 错误信息（排查「定时/Webhook 挂在哪」）。
 * 老数据 node_outputs 为 null 时优雅降级（提示而非报错）。
 */
function NodeResultsSection({ run, onClose }: { run: FlowRun; onClose?: () => void }) {
  const nodeOutputs = run?.node_outputs as (Record<string, NodeOutputFrame> & { __records_dropped__?: boolean }) | null | undefined
  // Run32-B：node_id -> 参数渲染后的最终 SQL（含参数真实值——敏感，仅 owner/管理员可见；
  // 老数据为 null；无记录节点不展示 SQL 块）
  const nodeSqls = run?.node_sqls ?? null
  // Run56-E：节点「定位」——跳回编辑器画布并居中高亮该节点。
  // 若当前已在编辑器内（pathname 匹配）则直接 dispatch 事件，不重载页面。
  const navigate = useNavigate()
  const location = useLocation()
  const canLocate = !!(run?.flow_id != null && run?.flow_name)
  const locateNode = (nid: string, withIssue = false) => {
    if (run?.flow_id == null) return
    onClose?.()
    // URL 里只传定位所需的编号。编辑器按当前用户权限重取快照并核对文件版本。
    if (withIssue && run.source === 'debug') {
      navigate(`/flows/${run.flow_id}?focus=${encodeURIComponent(nid)}&run_id=${run.id}`)
      return
    }
    if (location.pathname === `/flows/${run.flow_id}`) {
      // 已在编辑器内：直接 dispatch（不重载页面，画布居中高亮该节点）
      window.dispatchEvent(new CustomEvent('datasail:focus-node', { detail: { id: nid } }))
      return
    }
    navigate(`/flows/${run.flow_id}?focus=${encodeURIComponent(nid)}`)
  }
  /** 复制反馈：正在复制的节点 id（1.5s 后复位） */
  const [copiedNode, setCopiedNode] = useState<string | null>(null)
  const copySql = async (nid: string, sql: string) => {
    if (await copyText(sql)) {
      setCopiedNode(nid)
      setTimeout(() => setCopiedNode(null), 1500)
    } else {
      toast.error('复制失败：浏览器未授予剪贴板权限')
    }
  }
  /** Run34-E：节点错误全文复制反馈（独立于 SQL 复制的 copiedNode，互不干扰） */
  const [copiedErrorNode, setCopiedErrorNode] = useState<string | null>(null)
  const copyNodeError = async (nid: string, err: string) => {
    if (await copyText(err)) {
      setCopiedErrorNode(nid)
      setTimeout(() => setCopiedErrorNode(null), 1500)
    } else {
      toast.error('复制失败：浏览器未授予剪贴板权限')
    }
  }
  // 节点显示名来自流程 DSL（抽屉不在画布上下文，按需拉取一次）；流程已删/失败 → 降级为节点 id
  const [nodeLabels, setNodeLabels] = useState<Record<string, string> | null>(null)
  useEffect(() => {
    setNodeLabels(null)
    if (!run?.flow_id || !nodeOutputs) return
    flowApi
      .getDsl(run.flow_id)
      .then((dsl) => {
        const m: Record<string, string> = {}
        for (const n of dsl.nodes ?? []) m[n.id] = n.label || n.id
        setNodeLabels(m)
      })
      .catch(() => setNodeLabels(null))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run?.id])

  if (nodeOutputs == null) {
    return (
      <div data-testid="run-node-results">
        <div className="label mb-1.5">节点结果</div>
        <div
          className="rounded-md border border-dashed border-[var(--border)] p-3 text-center text-[11px] text-[var(--text-3)]"
          data-testid="run-node-results-missing"
        >
          该运行未保存节点结果
        </div>
      </div>
    )
  }
  const recordsDropped = !!nodeOutputs.__records_dropped__
  const entries = Object.entries(nodeOutputs).filter(([k]) => k !== '__records_dropped__') as [string, NodeOutputFrame][]
  return (
    <div data-testid="run-node-results">
      <div className="label mb-1.5">节点结果（{entries.length} 个节点）</div>
      {recordsDropped && (
        <div className="mb-2 rounded-md border border-dashed border-[#f59e0b]/40 bg-[#f59e0b]/5 px-3 py-2 text-[11px] text-[#fcd34d]">
          结果过大（节点输出序列化超过 64KB），仅保存各节点行数/字段摘要，未保存行数据。
        </div>
      )}
      {entries.length === 0 ? (
        <div
          className="rounded-md border border-dashed border-[var(--border)] p-3 text-center text-[11px] text-[var(--text-3)]"
          data-testid="run-node-results-empty"
        >
          该运行无节点级输出
        </div>
      ) : (
        <div className="space-y-2">
          {entries.map(([nid, df]) => {
            const failed = df.status === 'error'
            // Run32-C：禁用节点跳过执行（node_status=skipped 或 skipped 标记），空帧
            const skipped = df.status === 'skipped' || df.skipped === true
            const rowCount = df.row_count ?? df.records.length
            // Run32-B：该节点实际执行的最终 SQL（无记录节点为 undefined → 不展示）
            const nodeSql = nodeSqls?.[nid]
            // Run34-E：节点错误全文（const 提取保闭包内类型收窄；空错误不渲染错误块）
            const nodeError = df.error || df.issue?.message
            const cells = failed && run?.source === 'debug' ? df.issue?.cells ?? [] : []
            return (
              <details key={nid} className="group rounded-md border border-[var(--border)] bg-[var(--bg2)]" data-testid={`node-output-${nid}`}>
                <summary className="flex cursor-pointer flex-wrap items-center gap-2 px-3 py-2 text-sm text-(--text-2) transition-colors hover:bg-(--bg-hover) hover:text-(--text)">
                  <span
                    className={`inline-block h-2 w-2 shrink-0 rounded-full ${failed ? 'bg-[#ef4444]' : skipped ? 'bg-[#9ca3af]' : 'bg-[#22c55e]'}`}
                  />
                  <span className="min-w-0 truncate font-medium" title={nid}>{nodeLabels?.[nid] || nid}</span>
                  {failed && <span className="badge badge-red !px-1.5 !py-0.5 text-[10px]">失败</span>}
                  {skipped && (
                    <span
                      data-testid={`node-skipped-${nid}`}
                      className="shrink-0 rounded bg-[#71717a]/20 px-1.5 py-0.5 text-[10px] font-medium leading-none text-[var(--text-3)]"
                      title="该节点被禁用，本次运行跳过执行，输出空帧"
                    >
                      已跳过
                    </span>
                  )}
                  {df.cached && (
                    <span
                      className="shrink-0 rounded bg-[#16a34a]/20 px-1.5 py-0.5 text-[10px] font-medium leading-none text-[#86efac]"
                      title="本次运行命中结果缓存：相同参数组合在 TTL 内复用查询结果"
                    >
                      缓存命中
                    </span>
                  )}
                  {df.mocked && (
                    <span
                      className="shrink-0 rounded bg-[#0ea5e9]/20 px-1.5 py-0.5 text-[10px] font-medium leading-none text-[#7dd3fc]"
                      title="该节点本次运行使用示例数据（mock），未连接数据库"
                    >
                      示例数据
                    </span>
                  )}
                  <span className="ml-auto shrink-0 whitespace-nowrap text-[var(--text-3)]">
                    {rowCount} 行 · {df.schema?.length ?? 0} 字段
                  </span>
                  {canLocate && (
                    <button
                      data-testid={`node-locate-${nid}`}
                      onClick={(e) => {
                        e.preventDefault()
                        e.stopPropagation()
                        locateNode(nid, cells.length > 0)
                      }}
                      className="shrink-0 rounded-md border border-(--border) bg-(--bg3) px-2.5 py-1 text-sm text-(--text-info) transition-colors hover:bg-(--bg-hover)"
                      title="在画布中定位该节点"
                    >
                      {cells.length ? `定位 ${cellAddress(cells[0])}${cells.length > 1 ? '…' : ''}` : '定位'}
                    </button>
                  )}
                </summary>
                {df.warning && (
                  <div className="border-t border-[#f59e0b]/30 bg-[#f59e0b]/10 px-2 py-1 text-[10px] leading-relaxed text-[#fcd34d]">
                    ⚠ {df.warning}
                  </div>
                )}
                {failed && nodeError && (
                  <div className="border-t border-red-500/30 bg-red-500/10 px-3 py-2" data-testid={`node-error-${nid}`}>
                    <div className="flex items-start justify-between gap-2">
                      <span className="min-w-0 flex-1 break-words text-sm leading-relaxed text-(--text)">
                        {nodeError}
                      </span>
                      <button
                        data-testid={`node-error-copy-${nid}`}
                        onClick={() => copyNodeError(nid, nodeError)}
                        className="shrink-0 rounded px-2 py-1 text-sm text-(--text) hover:bg-red-500/15"
                        title="复制错误全文"
                      >
                        {copiedErrorNode === nid ? '已复制 ✓' : '复制'}
                      </button>
                    </div>
                    {cells.length > 0 && (
                      <ul aria-label="相关单元格" className="mt-2 flex flex-wrap gap-2 text-sm">
                        {cells.map((cell, i) => (
                          <li key={i} className="min-w-0 break-words rounded-md border border-(--border) bg-(--bg1) px-2 py-1">
                            {nodeLabels?.[cell.source_node_id] || cell.source_node_id}
                            {cell.sheet && ` · ${cell.sheet}`} · <strong>{cellAddress(cell)}</strong> · {cell.field}
                          </li>
                        ))}
                        {df.issue?.truncated && <li>仅显示部分来源</li>}
                      </ul>
                    )}
                  </div>
                )}
                {/* Run32-B：该节点实际执行的最终 SQL（参数渲染后，含真实值；代码块可复制） */}
                {/* Run60-F：HTTP 响应元数据——状态码/响应头/耗时（仅 HTTP 节点有值） */}
                {df.http_status != null && (
                  <div className="border-t border-[var(--border)] bg-[#0f172a] px-2 py-1.5" data-testid={`node-http-meta-${nid}`}>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px]">
                      <span className="font-mono font-medium">
                        <span className="text-[var(--text-3)]">HTTP </span>
                        <span
                          className={
                            df.http_status >= 200 && df.http_status < 300
                              ? 'text-[#22c55e]'
                              : df.http_status >= 400
                                ? 'text-[#ef4444]'
                                : 'text-[#f59e0b]'
                          }
                        >
                          {df.http_status}
                        </span>
                      </span>
                      {df.http_elapsed_ms != null && (
                        <span className="text-[var(--text-3)]">
                          {fmtMs(df.http_elapsed_ms)}
                        </span>
                      )}
                      {df.http_headers?.['x-ratelimit-remaining'] != null && (
                        <span className="text-[#f59e0b]" title="API 限流余量">
                          余量: {df.http_headers['x-ratelimit-remaining']}
                        </span>
                      )}
                      {df.http_headers?.['retry-after'] != null && (
                        <span className="text-[#ef4444]" title="限流重试等待秒数">
                          重试: {df.http_headers['retry-after']}s
                        </span>
                      )}
                      {df.http_headers?.['x-ratelimit-limit'] != null && (
                        <span className="text-[var(--text-3)]" title="API 限流总量">
                          限额: {df.http_headers['x-ratelimit-limit']}
                        </span>
                      )}
                    </div>
                    {/* 完整响应头折叠展示（调试分页游标/自定义头） */}
                    {df.http_headers && Object.keys(df.http_headers).length > 0 && (
                      <details className="mt-1">
                        <summary className="cursor-pointer text-[9px] text-[var(--text-3)] hover:text-[var(--text-2)]">
                          响应头（{Object.keys(df.http_headers).length} 个）
                        </summary>
                        <pre className="max-h-32 overflow-auto mt-1 rounded bg-[var(--bg0)] p-1.5 font-mono text-[9px] leading-relaxed text-[var(--text-3)]">
                          {Object.entries(df.http_headers)
                            .map(([k, v]) => `${k}: ${v}`)
                            .join('\n')}
                        </pre>
                      </details>
                    )}
                  </div>
                )}
                {nodeSql != null && (
                  <div className="border-t border-[var(--border)] bg-[#0b1220]">
                    <div className="flex items-center justify-between px-2 py-1">
                      <span className="text-[9px] uppercase tracking-wide text-[var(--text-3)]">实际执行 SQL</span>
                      <button
                        data-testid={`node-sql-copy-${nid}`}
                        onClick={() => copySql(nid, nodeSql)}
                        className="rounded px-1.5 py-0.5 text-[10px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                      >
                        {copiedNode === nid ? '已复制 ✓' : '复制'}
                      </button>
                    </div>
                    <pre
                      className="max-h-48 overflow-auto px-2 pb-2 font-mono text-[10px] leading-relaxed text-[#7dd3fc]"
                      data-testid={`node-sql-${nid}`}
                    >
                      {nodeSql}
                    </pre>
                  </div>
                )}
                {df.records.length > 0 && (
                  <pre className="max-h-48 overflow-auto border-t border-(--border) p-2 font-mono text-xs leading-relaxed text-(--text-2)">
                    {JSON.stringify(df.records.slice(0, 15), null, 1)}
                  </pre>
                )}
                {df.records.length > 15 && (
                  <div className="border-t border-[var(--border)] px-2 py-1 text-[9px] text-[var(--text-3)]">
                    …仅预览前 15 行（共 {rowCount} 行）
                  </div>
                )}
              </details>
            )
          })}
        </div>
      )}
    </div>
  )
}

export default function RunDetailDrawer({
  run,
  loading,
  error,
  onRetry,
  onClose,
  flowDsl,
  onCancelled,
  onRerun,
}: {
  run: FlowRun | null
  loading: boolean
  error: string
  onRetry: () => void
  onClose: () => void
  /** K2：当前画布 DSL（编辑器传实时状态）；缺省时点击「AI 分析」按 flow_id 拉取 */
  flowDsl?: FlowDSL | null
  /** L2：取消成功后回调（监控页刷新列表并关闭抽屉） */
  onCancelled?: () => void
  /** L5：重跑成功后通知列表刷新（监控页复用 loadRuns / SSE 机制） */
  onRerun?: () => void
}) {
  // N2：跳转所属流程编辑器（/flows/:id）。仅当运行仍关联存活流程时显示
  // （flow_id 非空且 flow_name 非空——流程已删/孤儿记录 flow_name 为 ""）。
  const navigate = useNavigate()
  const canOpenFlow = !!(run && run.flow_id != null && run.flow_name)
  const openFlow = () => {
    if (!run || run.flow_id == null) return
    onClose()
    navigate(`/flows/${run.flow_id}`)
  }

  // 下载或重跑的确认框优先消费 Esc，取消后仍留在本次运行。
  const drawerRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      if (e.isComposing || e.repeat || drawerRef.current?.querySelector('[aria-modal="true"]')) return
      if (e.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', esc, true)
    return () => document.removeEventListener('keydown', esc, true)
  }, [onClose])

  /* ---------- K2：失败行「AI 分析」入口（无 LLM Key 时隐藏，复用 ai_status 判断） ---------- */
  /** null=探测中/失败（照常显示，点击时报错）；false=未配置（隐藏） */
  const [aiEnabled, setAiEnabled] = useState<boolean | null>(null)
  /** 正在拉取 DSL（编辑器未传 flowDsl 时按 flow_id 取当前草稿） */
  const [explaining, setExplaining] = useState(false)
  const [explain, setExplain] = useState<{ error: string; dsl: FlowDSL | null } | null>(null)
  /** Run34-E：运行级错误全文复制反馈（1.5s 复位，与 AI 分析互不干扰） */
  const [errorCopied, setErrorCopied] = useState(false)
  /** Run40-B：AI 优化建议弹窗目标（flow_id + 可选版本过滤）；null = 未打开 */
  const [optimizeTarget, setOptimizeTarget] = useState<{ flow_id: number; version?: string } | null>(null)
  const copyRunError = async () => {
    if (!run?.error) return
    if (await copyText(run.error)) {
      setErrorCopied(true)
      setTimeout(() => setErrorCopied(false), 1500)
    } else {
      toast.error('复制失败：浏览器未授予剪贴板权限')
    }
  }

  useEffect(() => {
    let alive = true
    aiApi
      .status()
      .then((s) => alive && setAiEnabled(s.enabled))
      .catch(() => alive && setAiEnabled(null))
    return () => {
      alive = false
    }
  }, [])

  const openAiExplain = async () => {
    if (!run || !run.error || explaining) return
    // 编辑器场景直接用画布当前 DSL（含未保存修改）；监控页按 flow_id 拉取草稿
    if (flowDsl) {
      setExplain({ error: run.error, dsl: flowDsl })
      return
    }
    setExplaining(true)
    try {
      if (run.flow_id == null) throw new Error('该运行记录无关联流程')
      const dsl = await flowApi.getDsl(run.flow_id)
      setExplain({ error: run.error, dsl })
    } catch (e: any) {
      toast.error(`AI 分析失败：${e instanceof ApiError ? e.message : e.message || '无法获取流程 DSL'}`)
    } finally {
      setExplaining(false)
    }
  }

  const params = run?.request_params_masked
  const paramsTruncated = !!(params && (params as any).__truncated__)
  const paramsKeys = paramsTruncated ? (params as any).keys ?? [] : []
  /** Run55-D：请求参数 JSON 一键复制——脱敏快照原样导出；截断场景复制键名清单，避免误当完整参数 */
  const [paramsCopied, setParamsCopied] = useState(false)
  const copyParams = async () => {
    if (!params) return
    if (await copyText(JSON.stringify(params, null, 2))) {
      setParamsCopied(true)
      setTimeout(() => setParamsCopied(false), 1500)
      toast.success(
        paramsTruncated ? `结果过大，已复制键名列表（共 ${paramsKeys.length} 个）` : '已复制参数 JSON（脱敏）'
      )
    } else {
      toast.error('复制失败：浏览器未授予剪贴板权限')
    }
  }
  // 无参流程也能重跑，确认框只展示脱敏快照。
  const hasParamsSnapshot =
    !!run &&
    ((params && Object.keys(params).length > 0) ||
      (run.params && Object.keys(run.params).length > 0))
  const rerunPreview = params && Object.keys(params).length > 0
    ? params : Object.fromEntries(Object.keys(run?.params ?? {}).map(key => [key, '******']))
  const showRerun = !!run && run.status !== 'running' && (run.rerun_version !== undefined || hasParamsSnapshot)
  const preview = run?.output_preview
  const previewTotal = typeof preview?.total === 'number' ? preview.total : null
  const durations = run?.node_durations ?? {}
  const waterfall = Object.entries(durations).sort((a, b) => b[1] - a[1])
  const maxMs = Math.max(1, ...waterfall.map(([, ms]) => ms))
  const output = run?.output
  const hasFullOutput = output !== undefined && output !== null

  // 历史快照的导出范围与当前表格筛选、分页无关。
  const [exporting, setExporting] = useState<'csv' | 'json' | 'xlsx' | null>(null)
  const [partialExport, setPartialExport] = useState<{ id: number; fmt: 'csv' | 'json' | 'xlsx' } | null>(null)
  const exportInfo = run?.export_info
  const exportLabel: Record<'csv' | 'json' | 'xlsx', string> = { csv: 'CSV', xlsx: 'Excel', json: 'JSON' }
  const doExport = async (fmt: 'csv' | 'json' | 'xlsx', confirmed = false) => {
    if (!run || exporting) return
    if (exportInfo?.truncated && !confirmed) {
      setPartialExport({ id: run.id, fmt })
      return
    }
    setExporting(fmt)
    try {
      const res = await runsApi.exportRun(run.id, fmt)
      const meta = parseExportMeta(res.headers.get('X-DataSail-Export-Meta')) ?? exportInfo
      const blob = await res.blob()
      await downloadFileCompat(blob, `run_${run.id}${meta?.truncated ? '_preview' : ''}.${fmt}`)
      if (meta?.truncated) {
        toast.info(`结果过大（共 ${meta.row_count} 行），仅导出前 ${meta.exported_rows} 行预览`)
      } else {
        toast.success(meta?.exported_rows == null ? `已导出 ${exportLabel[fmt]}` : `已导出 ${meta.exported_rows} 行 ${exportLabel[fmt]}`)
      }
    } catch (e) {
      toast.error(`导出失败：${e instanceof ApiError ? e.message : '网络错误'}`)
    } finally {
      setExporting(null)
    }
  }

  // L2：取消运行（确认弹窗 → POST cancel → 回调刷新）
  const [confirmCancel, setConfirmCancel] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const doCancel = async () => {
    if (!run || cancelling) return
    setCancelling(true)
    try {
      await runsApi.cancel(run.id)
      toast.success(`已请求取消运行 #${run.id}`)
      setConfirmCancel(false)
      onCancelled?.()
    } catch (e: any) {
      toast.error(e.status === 409 ? '该运行已结束，无法取消' : `取消失败：${e.message}`)
      setConfirmCancel(false)
      onCancelled?.()
    } finally {
      setCancelling(false)
    }
  }

  // L5：一键重跑——确认弹窗预览参数（脱敏），成功后 toast 新运行 id + 通知列表刷新
  const [confirmRerun, setConfirmRerun] = useState<number | null>(null)
  const [rerunning, setRerunning] = useState(false)
  const doRerun = async () => {
    if (!run || rerunning || run.rerun_version === null || error || loading) return
    setRerunning(true)
    try {
      const nr = await runsApi.rerun(run.id, undefined, run.rerun_version || undefined)
      const caption = `运行 #${nr.id} · ${nr.version}`
      if (nr.status === 'error' || nr.status === 'rate_limited') toast.error(`${caption} 失败`)
      else if (nr.status === 'cancelled') toast.info(`${caption} 已取消`)
      else toast.success(`${caption} · ${nr.row_count} 行`)
      setConfirmRerun(null)
      onRerun?.()
    } catch (e) {
      toast.error(`重新运行失败：${e instanceof ApiError ? e.message : '网络错误'}`)
    } finally {
      setRerunning(false)
    }
  }

  /* ---------- Run58-B：成功运行一键沉淀回归用例「存为测试用例」 ----------
   * 仅 status=ok 显示（按钮本身按状态渲染）；点开名称弹窗（默认「从运行 #id 生成」
   * 可改）→ POST /api/runs/{id}/testcase（params/期望由后端从运行快照生成，
   * 前端只传名称）→ toast 新用例 id；同一运行重复生成幂等返回已有用例（created
   * =false）。成功后抽屉内显示绿色横幅，可一键跳转该流程的「测试用例」对话框
   * （/flows/:id?testcases=1，FlowEditorPage 收到参数自动打开；流程已删只 toast）。 */
  const [saveTcOpen, setSaveTcOpen] = useState(false)
  const [tcName, setTcName] = useState('')
  const [savingTc, setSavingTc] = useState(false)
  const [tcCreated, setTcCreated] = useState<{ id: number; created: boolean } | null>(null)
  // 切换运行（列表/历史选中另一行）时复位创建横幅与弹窗
  useEffect(() => {
    setTcCreated(null)
    setSaveTcOpen(false)
    setSavingTc(false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run?.id])
  const openSaveTc = () => {
    if (!run) return
    setTcName(`从运行 #${run.id} 生成`)
    setSaveTcOpen(true)
  }
  const doSaveTc = async () => {
    if (!run || savingTc) return
    setSavingTc(true)
    try {
      const r = await runsApi.createTestCaseFromRun(run.id, tcName.trim())
      setSaveTcOpen(false)
      setTcCreated({ id: r.id, created: r.created })
      toast.success(
        r.created ? `已存为测试用例 #${r.id}` : `该运行已存在测试用例 #${r.id}（未重复创建）`
      )
    } catch (e) {
      toast.error(`存为测试用例失败：${e instanceof ApiError ? e.message : '网络错误'}`)
    } finally {
      setSavingTc(false)
    }
  }
  const openTestcasesOfFlow = () => {
    if (!run || run.flow_id == null) return
    onClose()
    // 与 Run56-E「?focus= 定位节点」同款跨页跳转约定：编辑器页收到 ?testcases=1 自动打开用例对话框
    navigate(`/flows/${run.flow_id}?testcases=1`)
  }

  return (
    <div
      ref={drawerRef}
      className="fixed inset-0 z-[100] flex justify-end bg-black/60 backdrop-blur-sm"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}
      data-testid="run-detail-drawer"
    >
      <div
        className="ds-drawer-in motion-reduce:animate-none flex h-full w-[600px] max-w-full flex-col border-l border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_97%,transparent)] shadow-[-24px_0_60px_rgba(0,0,0,.5)] backdrop-blur-xl sm:max-w-[94vw]"
        onMouseDown={(e) => e.stopPropagation()}
      >
        {/* 头部 */}
        <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-3">
          <div>
            <div className="text-[14px] font-semibold text-[var(--text)]">运行详情 #{run?.id ?? '—'}</div>
            <div className="mt-0.5 text-[11px] text-[var(--text-3)]">
              {run?.flow_name ? `${run.flow_name} · ` : ''}
              {run ? SOURCE_LABEL[run.source] ?? run.source : ''}
              {run?.version ? ` · ${run.version}` : ''}
            </div>
          </div>
          <div className="flex items-center gap-2">
            {/* N2：跳转所属流程编辑器（flow 已删/孤儿记录不显示） */}
            {canOpenFlow && (
              <button
                data-testid="run-open-flow"
                onClick={openFlow}
                className="btn btn-ghost px-2.5 py-1 text-[11px]"
                title="打开该运行所属流程的编辑器"
              >
                打开流程
              </button>
            )}
            {/* Run58-B：成功运行一键沉淀为回归用例（仅 ok 状态显示；失败/运行中/
                限流/取消不可沉淀——后端 422，前端按状态隐藏入口） */}
            {run?.status === 'ok' && (
              <button
                data-testid="run-save-testcase"
                onClick={openSaveTc}
                disabled={savingTc}
                className="btn btn-ghost px-2.5 py-1 text-[11px]"
                title="把本次成功运行的参数与期望行数一键存为回归用例（同一运行重复点击幂等返回已有用例）"
              >
                {savingTc ? '保存中…' : '存为测试用例'}
              </button>
            )}
            {/* Run40-B：AI 优化建议（需关联流程；无 Key 隐藏，对齐 generate-flow 501 处理） */}
            {aiEnabled !== false && run?.flow_id != null && (
              <button
                data-testid="run-ai-optimize"
                onClick={() =>
                  run.flow_id != null &&
                  setOptimizeTarget({ flow_id: run.flow_id, version: run.version || undefined })
                }
                className="btn btn-ghost px-2.5 py-1 text-[11px]"
                title="AI 基于该流程最近运行历史给出调优建议（慢节点/可加缓存/索引建议）"
              >
                AI 优化建议
              </button>
            )}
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
        </div>

        {/* 内容 */}
        <div className="flex-1 space-y-4 overflow-y-auto px-4 py-4">
          {loading ? (
            <div className="space-y-3" data-testid="run-detail-skeleton">
              {[0, 1, 2, 3].map((i) => (
                <SkeletonBlock key={i} className="h-16 w-full" />
              ))}
            </div>
          ) : (
            <>
              {error && <LoadError compact message={`详情加载失败：${error}`} onRetry={onRetry} />}

              {run && (
                <>
                  {/* 概览徽标 */}
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-md border border-[var(--border)] bg-[var(--bg2)] px-3 py-2 text-[11px] text-[var(--text-2)]">
                    <span className="flex items-center gap-1.5">
                      <StatusBadge status={run.status} />
                    </span>
                    <span>
                      耗时：<span className="font-mono text-[var(--text)]">{fmtMs(run.duration_ms)}</span>
                    </span>
                    <span>
                      输出：<span className="font-mono text-[var(--text)]">{run.row_count}</span> 行
                    </span>
                    <span>
                      时间：
                      <span className="font-mono text-[var(--text)]">
                        {fmtTime(run.started_at || run.created_at)}
                      </span>
                    </span>
                    {/* L2：运行中的运行给取消入口 */}
                    {run.status === 'running' && (
                      <button
                        data-testid="drawer-btn-cancel"
                        onClick={() => setConfirmCancel(true)}
                        disabled={cancelling}
                        className="btn btn-ghost ml-auto px-2.5 py-1 text-[11px] text-[#f59e0b] hover:bg-[#f59e0b]/10"
                      >
                        {cancelling ? '取消中…' : '取消运行'}
                      </button>
                    )}
                  </div>

                  {/* Run58-B：生成成功横幅（toast 之外的可视回执；流程可打开时提供
                      「打开用例集」一键跳转 /flows/:id?testcases=1，流程已删仅保留横幅） */}
                  {tcCreated && run && (
                    <div
                      className="flex items-center justify-between gap-3 rounded-md border border-[#16a34a]/40 bg-[#16a34a]/10 px-3 py-2 text-xs text-[#86efac]"
                      data-testid="run-testcase-created"
                    >
                      <span data-testid="run-testcase-created-text">
                        {tcCreated.created ? '已创建测试用例' : '该运行已有测试用例'}{' '}
                        <span className="font-mono">#{tcCreated.id}</span>
                      </span>
                      {canOpenFlow && (
                        <button
                          data-testid="run-testcase-jump"
                          onClick={openTestcasesOfFlow}
                          className="shrink-0 rounded-md bg-[#16a34a]/20 px-2 py-1 text-[10px] font-medium text-[#86efac] transition-colors hover:bg-[#16a34a]/35"
                        >
                          打开用例集 ↗
                        </button>
                      )}
                    </div>
                  )}

                  {/* 按当前运行可用的版本和快照展示操作 */}
                  {!error && (showRerun || run.has_snapshot) && (
                    <div className="flex items-center justify-end gap-2">
                      {showRerun && (
                        <button
                          data-testid="run-rerun"
                          disabled={run.rerun_version === null || rerunning}
                          title={run.rerun_version === null ? '没有可用的发布版本' : undefined}
                          onClick={() => setConfirmRerun(run.id)}
                          className="btn btn-ghost px-2.5 py-1 text-[11px]"
                        >
                          {run.rerun_version === null ? '无可用发布版' : '↻ 重新运行'}
                        </button>
                      )}
                      {run.has_snapshot && (
                        <Menu
                          testId="run-export-btn"
                          label={exporting ? '导出中…' : exportInfo ? `导出${exportInfo.truncated ? '预览' : '结果'} · ${exportInfo.exported_rows.toLocaleString()} 行` : '导出结果'}
                          disabled={exporting !== null}
                          width={128}
                          items={[
                            { key: 'csv', label: '导出 CSV', testId: 'run-export-csv', onClick: () => doExport('csv') },
                            { key: 'xlsx', label: '导出 Excel', testId: 'run-export-xlsx', onClick: () => doExport('xlsx') },
                            { key: 'json', label: '导出 JSON', testId: 'run-export-json', onClick: () => doExport('json') },
                          ]}
                        />
                      )}
                    </div>
                  )}

                  {/* 错误信息（红色块）+ K2「AI 分析」入口（失败行一键归因；无 Key 隐藏） */}
                  {run.error && (
                    <div
                      className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--text-danger)]"
                      data-testid="run-detail-error"
                    >
                      <div className="flex items-start justify-between gap-3">
                        <span className="min-w-0 flex-1 break-words">错误：{run.error}</span>
                        <button
                          data-testid="run-error-copy"
                          onClick={copyRunError}
                          className="shrink-0 rounded-md bg-red-500/10 px-2 py-1 text-sm font-medium text-(--text-danger) hover:bg-red-500/20"
                          title="复制错误信息全文"
                        >
                          {errorCopied ? '已复制 ✓' : '复制错误'}
                        </button>
                        {aiEnabled !== false && (
                          <button
                            data-testid="run-error-ai-explain"
                            onClick={openAiExplain}
                            disabled={explaining}
                            className="shrink-0 rounded-md bg-red-500/10 px-2 py-1 text-sm font-medium text-(--text-danger) hover:bg-red-500/20 disabled:cursor-not-allowed disabled:opacity-60"
                            title="让 AI 结合流程 DSL 分析失败原因并给出修复建议"
                          >
                            {explaining ? '准备中…' : 'AI 分析'}
                          </button>
                        )}
                      </div>
                    </div>
                  )}

                  {run.has_detail === false ? (
                    <EmptyState
                      bare
                      compact
                      title="该版本未记录详情"
                      description="这条运行记录产生于详情快照功能上线之前，只保留了基础信息（状态/耗时/行数），没有请求参数与响应预览。之后的运行会自动记录。"
                    />
                  ) : (
                    <>
                      {/* 请求参数（只读 JSON，脱敏） */}
                      <div>
                        <div className="mb-1.5 flex items-center justify-between">
                          <span className="label !mb-0">请求参数</span>
                          {/* Run55-D：一键复制参数 JSON（脱敏快照；无参数快照时不渲染，对齐 hasParamsSnapshot） */}
                          {hasParamsSnapshot && (
                            <button
                              data-testid="run-params-copy"
                              onClick={copyParams}
                              className="rounded px-1.5 py-0.5 text-[10px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                              title="复制脱敏后的参数 JSON（敏感值已打码）"
                            >
                              {paramsCopied ? '已复制 ✓' : '复制 JSON'}
                            </button>
                          )}
                        </div>
                        {paramsTruncated ? (
                          <div className="space-y-1.5">
                            <div className="rounded-md border border-dashed border-[var(--warn)]/40 bg-[var(--warn)]/5 px-3 py-2 text-[11px] text-[var(--text-warn)]">
                              参数较大（序列化超过 64KB），仅记录参数名，不保存参数值：
                            </div>
                            <div className="flex flex-wrap gap-1.5">
                              {paramsKeys.map((k: string) => (
                                <span key={k} className="rounded bg-[var(--bg2)] px-2 py-1 font-mono text-[10px] text-[var(--text-info)]">
                                  {k}
                                </span>
                              ))}
                            </div>
                          </div>
                        ) : params && Object.keys(params).length > 0 ? (
                          <div className="max-h-64 overflow-auto rounded-md border border-[var(--border)] bg-[var(--bg0)] p-3">
                            <pre
                              className="font-mono text-[10px] leading-relaxed text-[var(--text)]"
                              data-testid="run-params-json"
                            >
                              {JSON.stringify(params, null, 2)}
                            </pre>
                          </div>
                        ) : (
                          <div className="rounded-md border border-dashed border-[var(--border)] p-3 text-center text-[11px] text-[var(--text-3)]">
                            无参数
                          </div>
                        )}
                      </div>

                      {/* 响应预览（前 10 行） */}
                      <div>
                        <div className="label mb-1.5">
                          响应预览
                          {previewTotal !== null && (
                            <span className="ml-1 font-normal text-[var(--text-3)]">
                              （共 {previewTotal} 行，预览前 {Array.isArray(preview?.records) ? preview.records.length : 0} 行）
                            </span>
                          )}
                        </div>
                        <PreviewBlock preview={preview} />
                      </div>

                      {/* 节点耗时瀑布（Run 13 兼容：试运行/定时任务有记录时展示） */}
                      {waterfall.length > 0 && (
                        <div>
                          <div className="label mb-1.5">节点耗时瀑布（共 {waterfall.length} 个节点）</div>
                          <div className="space-y-1 rounded-md border border-[var(--border)] bg-[var(--bg2)] p-3">
                            {waterfall.map(([nid, ms]) => (
                              <div key={nid} className="flex items-center gap-2 text-[11px]">
                                <span className="w-12 shrink-0 font-mono text-[10px] text-[var(--text-3)]">{ms}ms</span>
                                <div className="h-3.5 min-w-0 flex-1 overflow-hidden rounded bg-[var(--bg-input)]">
                                  <div
                                    className="h-full rounded bg-gradient-to-r from-[#3b82f6]/70 to-[#22c55e]/70"
                                    style={{ width: `${Math.max(4, (ms / maxMs) * 100)}%` }}
                                  />
                                </div>
                                <span className="w-32 shrink-0 truncate text-right text-[var(--text-2)]">{nid}</span>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}

                      {/* M4：节点级结果（全量运行摘要 / 试运行全量帧 / 老数据优雅降级） */}
                      <NodeResultsSection run={run} onClose={onClose} />

                      {/* 完整输出 JSON（Run 13 兼容：默认折叠） */}
                      {hasFullOutput && (
                        <details className="group rounded-md border border-[var(--border)] bg-[var(--bg2)]">
                          <summary className="cursor-pointer select-none px-3 py-2 text-[12px] text-[var(--text-2)] transition-colors hover:text-[var(--text)]">
                            完整输出 JSON
                          </summary>
                          <div className="max-h-72 overflow-auto border-t border-[var(--border)] p-3">
                            <pre className="font-mono text-[10px] leading-relaxed text-[var(--text-2)]">
                              {JSON.stringify(output, null, 1)}
                            </pre>
                          </div>
                        </details>
                      )}
                    </>
                  )}
                </>
              )}
            </>
          )}
        </div>
      </div>



      {/* K2：AI 运行错误分析弹窗（失败行入口） */}
      {explain && (
        <AiExplainDialog error={explain.error} flowDsl={explain.dsl} onClose={() => setExplain(null)} />
      )}

      {/* Run40-B：AI 优化建议弹窗（运行详情抽屉入口） */}
      {optimizeTarget && (
        <AiOptimizeDialog
          flowId={optimizeTarget.flow_id}
          version={optimizeTarget.version}
          flowName={run?.flow_name}
          onClose={() => setOptimizeTarget(null)}
        />
      )}

      {/* Run58-B：存为测试用例——名称编辑弹窗（默认名可改；参数取运行真实入参、
          期望=本次输出行数；保存中禁点防连击；空名禁确认） */}
      {saveTcOpen && run && (
        <Modal
          title={`存为测试用例（运行 #${run.id}）`}
          onClose={() => !savingTc && setSaveTcOpen(false)}
          width={440}
        >
          <div className="space-y-3">
            <div>
              <div className="label mb-1.5">用例名称</div>
              <input
                data-testid="run-testcase-name"
                value={tcName}
                onChange={(e) => setTcName(e.target.value)}
                autoFocus
                maxLength={128}
                placeholder="从运行生成…"
                className="w-full rounded-md border border-[var(--border)] bg-[var(--bg-input)] px-2.5 py-1.5 text-[12px] text-[var(--text)] outline-none transition-colors focus:border-[var(--accent)]"
              />
              {!tcName.trim() && (
                <div className="mt-1 text-[10px] text-[var(--text-danger)]" data-testid="run-testcase-name-error">
                  名称不能为空
                </div>
              )}
            </div>
            <div className="rounded-md border border-dashed border-[var(--border)] bg-[var(--bg0)] px-3 py-2 text-[11px] leading-relaxed text-[var(--text-2)]">
              将把本次成功的运行沉淀为回归用例：
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                <li>参数 = 该运行的真实入参快照</li>
                <li>期望 = 行数期望（本次输出 {run.row_count ?? 0} 行，回归只比行数不比内容）</li>
                <li>同一运行重复生成幂等返回已有用例，不会建重复行</li>
              </ul>
            </div>
          </div>
          <div className="mt-4 flex justify-end gap-2">
            <button
              className="btn btn-ghost px-3 py-1.5 text-[11px]"
              onClick={() => setSaveTcOpen(false)}
              disabled={savingTc}
            >
              取消
            </button>
            <button
              data-testid="run-testcase-confirm"
              className="btn btn-primary px-3 py-1.5 text-[11px]"
              onClick={doSaveTc}
              disabled={savingTc || !tcName.trim()}
            >
              {savingTc ? '保存中…' : '存为测试用例'}
            </button>
          </div>
        </Modal>
      )}

      {/* L2：取消运行确认弹窗 */}
      {confirmCancel && run && (
        <ConfirmDialog
          title="取消运行"
          danger
          confirmText="取消运行"
          message={
            <>
              确定取消运行 <span className="font-mono">#{run.id}</span>？
              引擎将在下一个检查点（节点开始前 / SQL 大批量读取中）中止执行，
              该运行将标记为「已取消」，不会产出结果。
            </>
          }
          onConfirm={doCancel}
          onClose={() => setConfirmCancel(false)}
        />
      )}

      {partialExport && run && partialExport.id === run.id && exportInfo?.truncated && (
        <ConfirmDialog
          title={`导出 ${exportLabel[partialExport.fmt]} 预览`}
          message={`本次输出共 ${exportInfo.row_count.toLocaleString()} 行，历史记录只保留前 ${exportInfo.exported_rows.toLocaleString()} 行。`}
          confirmText={`导出前 ${exportInfo.exported_rows.toLocaleString()} 行`}
          onConfirm={() => void doExport(partialExport.fmt, true)}
          onClose={() => setPartialExport(null)}
        />
      )}
      {/* L5：重新运行确认弹窗（流程名 + 参数预览 JSON，脱敏快照） */}
      {run && confirmRerun === run.id && (
        <ConfirmDialog
          title="重新运行"
          confirmText={rerunning ? '运行中…' : '重新运行'}
          message={
            <div className="space-y-2">
              <div>
                <b>{run.flow_name || `流程 #${run.flow_id ?? '—'}`} · {run.rerun_version || '可用发布版本'}</b>
                {run.rerun_version && run.rerun_version !== run.version && (
                  <div className="mt-2 text-(--text-warn)">{run.version === 'draft' ? '原记录来自草稿' : '原发布版本已不可用'}，将使用当前发布版。</div>
                )}
                <div className="mt-2">重新执行时，写入和通知可能再次发生。</div>
              </div>
              {hasParamsSnapshot && <pre className="max-h-48 overflow-auto rounded-md border border-(--border) bg-(--bg0) p-2 font-mono text-sm leading-relaxed text-(--text)">
                {JSON.stringify(rerunPreview, null, 2)}
              </pre>}
            </div>
          }
          onConfirm={doRerun}
          onClose={() => setConfirmRerun(null)}
        />
      )}
    </div>
  )
}
