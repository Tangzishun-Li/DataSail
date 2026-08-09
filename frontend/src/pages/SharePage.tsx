// 只读分享视图（C2）：任何人凭链接查看流程结构，不可编辑；
// 登录后可「复制为我的流程」（走导入接口，数据源引用需重新选择）。
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { flowApi, getApiBase, getToken } from '../api/client'
import type { FlowDSL, NodeType } from '../types'
import { NODE_META } from '../types'

interface ShareData {
  name: string
  description: string
  dsl: FlowDSL
  current_version: string
  warnings: { node_id: string; message: string }[]
  expires_at: string | null
  created_at: string | null
}

function Logo() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path d="M3 17 L9 7 L14 13 L21 4" stroke="#3b82f6" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M3 21 L21 21" stroke="#3b82f6" strokeWidth="2" strokeLinecap="round" opacity="0.5" />
    </svg>
  )
}

/** 节点摘要：分享视图卡片上的一行说明 */
function nodeSummary(node: { id: string; type: NodeType; label: string; config: Record<string, any> }): string {
  const c = node.config ?? {}
  switch (node.type) {
    case 'start':
      return `参数：${(c.params ?? []).map((p: any) => p.name).join('、') || '无'}`
    case 'sql_source':
      return String(c.sql ?? '').slice(0, 90) || 'SQL 查询'
    case 'join':
      return `左 ${c.left_node} ⨝ 右 ${c.right_node}  ON ${c.left_key} = ${c.right_key}`
    case 'transform':
      return `操作：${c.operation ?? ''}`
    case 'union':
      return `操作：${c.operation ?? 'union'}`
    case 'constant':
      return `${(c.rows ?? []).length} 行数据`
    case 'script':
      return `${(c.expressions ?? []).length} 条表达式`
    case 'branch':
      return String(c.condition ?? '') || '条件分支'
    case 'validate':
      return `${(c.rules ?? []).length} 条规则 · ${c.mode === 'rows' ? '异常行' : '校验报告'}`
    case 'output':
      return (c.fields ?? []).length ? `输出 ${(c.fields ?? []).length} 个字段` : '原样输出全部字段'
    default:
      return ''
  }
}

/** 按拓扑深度分列：同列节点并列，列间为数据流向 */
function useColumns(dsl: FlowDSL | null): { id: string; depth: number }[] {
  return useMemo(() => {
    if (!dsl) return []
    const nodes = dsl.nodes ?? []
    const nodeIds = new Set(nodes.map((n) => n.id))
    const depthOf: Record<string, number> = {}
    const edges = dsl.edges ?? []
    // 迭代求深度：depth = max(入边源节点深度) + 1
    let changed = true
    for (const n of nodes) depthOf[n.id] = 0
    while (changed) {
      changed = false
      for (const e of edges) {
        if (!nodeIds.has(e.source) || !nodeIds.has(e.target)) continue
        const d = depthOf[e.source] + 1
        if (d > depthOf[e.target]) {
          depthOf[e.target] = d
          changed = true
        }
      }
    }
    return nodes.map((n) => ({ id: n.id, depth: depthOf[n.id] ?? 0 }))
  }, [dsl])
}

export default function SharePage() {
  const { token } = useParams<{ token: string }>()
  const navigate = useNavigate()
  const [data, setData] = useState<ShareData | null>(null)
  const [error, setError] = useState('')
  const [copying, setCopying] = useState(false)
  const [copiedMsg, setCopiedMsg] = useState('')

  const load = useCallback(async () => {
    if (!token) return
    try {
      const res = await fetch(`${getApiBase()}/share/${token}`)
      if (!res.ok) {
        let detail = res.statusText
        try {
          detail = (await res.json()).detail || detail
        } catch {
          /* ignore */
        }
        throw new Error(detail)
      }
      setData(await res.json())
      setError('')
    } catch (err: any) {
      setError(err.message || '链接无效')
      setData(null)
    }
  }, [token])

  useEffect(() => {
    load()
  }, [load])

  const columns = useColumns(data?.dsl ?? null)
  const depths = useMemo(() => [...new Set(columns.map((c) => c.depth))].sort((a, b) => a - b), [columns])
  const nodeMap = useMemo(() => {
    const m = new Map<string, FlowDSL['nodes'][number]>()
    for (const n of data?.dsl?.nodes ?? []) m.set(n.id, n)
    return m
  }, [data])

  const warningsByNode = useMemo(() => {
    const m = new Map<string, string[]>()
    for (const w of data?.warnings ?? []) {
      m.set(w.node_id, [...(m.get(w.node_id) ?? []), w.message])
    }
    return m
  }, [data])

  /** 复制为我的流程：把分享载荷作为流程包导入（需要登录） */
  const copyToMine = async () => {
    if (!data) return
    if (!getToken()) {
      navigate('/login')
      return
    }
    setCopying(true)
    try {
      const file = new File([JSON.stringify({ name: data.name, description: data.description, dsl: data.dsl })], 'shared.flow.json', {
        type: 'application/json',
      })
      const r = await flowApi.import(file)
      setCopiedMsg(`已复制为「${r.flow.name}」`)
      setTimeout(() => navigate(`/flows/${r.flow.id}`), 1200)
    } catch (err: any) {
      setError(`复制失败：${err.message}`)
    } finally {
      setCopying(false)
    }
  }

  const fmtExpiry = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : '—')

  return (
    <div className="flex h-full flex-col bg-[#151517]">
      {/* 顶栏 */}
      <header className="flex h-11 shrink-0 items-center gap-2 border-b border-[#333338] bg-[#1c1c1f] px-4">
        <div className="flex items-center gap-2">
          <Logo />
          <span className="text-[14px] font-bold tracking-wide text-[#e4e4e7]">
            DataSail <span className="font-normal text-[#6f6f78]">数帆</span>
          </span>
        </div>
        <span className="badge badge-blue ml-2">只读分享</span>
        <div className="ml-auto flex items-center gap-2">
          {data && <span className="text-[11px] text-[#6f6f78]">有效期至 {fmtExpiry(data.expires_at)}</span>}
          <button onClick={() => (getToken() ? navigate('/flows') : navigate('/login'))} className="btn btn-ghost px-3">
            {getToken() ? '进入控制台' : '登录'}
          </button>
        </div>
      </header>

      <main className="min-h-0 flex-1 overflow-auto">
        <div className="mx-auto max-w-4xl p-6">
          {error && (
            <div className="card flex flex-col items-center gap-2 border-dashed p-14 text-center">
              <div className="text-sm text-[#a1a1aa]">分享链接不可用</div>
              <div className="text-xs text-[#6f6f78]">{error}（可能已过期、被撤销或地址有误）</div>
            </div>
          )}

          {data && (
            <>
              {/* 标题区 */}
              <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <h1 className="truncate text-lg font-bold text-[#e4e4e7]">{data.name}</h1>
                  {data.description && <p className="mt-1 text-xs leading-relaxed text-[#6f6f78]">{data.description}</p>}
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {data.current_version && <span className="badge badge-green">{data.current_version}</span>}
                  <button onClick={copyToMine} disabled={copying} className="btn btn-primary">
                    {copying ? '复制中…' : getToken() ? '复制为我的流程' : '登录后复制为我的流程'}
                  </button>
                </div>
              </div>

              {copiedMsg && (
                <div className="mb-4 rounded-md border border-[#22c55e]/30 bg-[#22c55e]/10 px-3 py-2 text-xs text-[#86efac]">{copiedMsg}</div>
              )}

              {/* 只读提示 + 数据源提示 */}
              <div className="mb-4 rounded-md border border-[#3b82f6]/25 bg-[#3b82f6]/8 px-3 py-2 text-xs text-[#93c5fd]">
                这是只读视图：可查看流程结构并复制为自己的流程。涉及数据源的节点在复制后需重新选择数据源。
              </div>

              {/* 拓扑分列图 */}
              {data.dsl?.nodes?.length ? (
                <div className="overflow-x-auto rounded-lg border border-[#333338] bg-[#18181b] p-5">
                  <div className="flex w-max items-start gap-3">
                    {depths.map((d, ci) => (
                      <div key={ci} className="flex items-start gap-3">
                        {ci > 0 && (
                          <div className="mt-8 flex items-center text-[#4a4a52]">
                            <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
                              <path d="M2 8h10M9 4.5L12.5 8 9 11.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                            </svg>
                          </div>
                        )}
                        <div className="flex flex-col gap-3">
                          {columns
                            .filter((n) => n.depth === d)
                            .map((n) => {
                              const node = nodeMap.get(n.id)
                              if (!node) return null
                              const meta = NODE_META[node.type]
                              const warns = warningsByNode.get(n.id) ?? []
                              const outTargets = (data.dsl?.edges ?? []).filter((e) => e.source === n.id).map((e) => nodeMap.get(e.target)?.label ?? e.target)
                              return (
                                <div key={n.id} className="w-60 rounded-lg border border-[#333338] bg-[#232327] p-3">
                                  <div className="flex items-center gap-1.5">
                                    <span className="inline-block h-2 w-2 shrink-0 rounded-full" style={{ background: meta.color }} />
                                    <span className="truncate text-[13px] font-semibold text-[#e4e4e7]">{node.label || meta.label}</span>
                                    <span className="ml-auto shrink-0 rounded border border-[#333338] bg-[#1c1c1f] px-1 py-px text-[9px] text-[#6f6f78]">
                                      {meta.label}
                                    </span>
                                  </div>
                                  <div className="mt-1.5 line-clamp-3 text-[11px] leading-snug text-[#8a8a92]">{nodeSummary(node)}</div>
                                  {warns.map((w, i) => (
                                    <div key={i} className="mt-1.5 rounded border border-[#fcd34d]/25 bg-[#fcd34d]/8 px-1.5 py-0.5 text-[10px] text-[#fcd34d]">
                                      {w}
                                    </div>
                                  ))}
                                  {outTargets.length > 0 && (
                                    <div className="mt-2 border-t border-[#2a2a30] pt-1.5 text-[10px] text-[#6f6f78]">
                                      → {outTargets.join('、')}
                                    </div>
                                  )}
                                </div>
                              )
                            })}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="card flex flex-col items-center gap-2 border-dashed p-10 text-center">
                  <div className="text-xs text-[#6f6f78]">该流程画布为空</div>
                </div>
              )}

              {/* 字段字典 */}
              {data.dsl?.field_notes && Object.keys(data.dsl.field_notes).length > 0 && (
                <div className="card mt-4 p-4">
                  <div className="mb-2 text-[12px] font-semibold text-[#e4e4e7]">字段字典</div>
                  <div className="flex flex-wrap gap-1.5">
                    {Object.entries(data.dsl.field_notes).map(([k, v]) => (
                      <span key={k} className="rounded border border-[#333338] bg-[#232327] px-1.5 py-0.5 text-[11px] text-[#a1a1aa]">
                        <span className="font-mono text-[#93c5fd]">{k}</span> = {v}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </main>
    </div>
  )
}
