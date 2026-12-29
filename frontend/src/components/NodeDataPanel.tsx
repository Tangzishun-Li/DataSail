import { useState } from 'react'
import type { Edge, Node } from '@xyflow/react'
import type { RFNodeData } from '../lib/dsl'
import { NODE_META, type DebugResult, type NodeOutputFrame } from '../types'
import { NodeIcon, nodeAccent } from './FlowNodeCard'
import GuideLink from './GuideLink'

export interface NodeReviewProps {
  result?: DebugResult | null
  resultChanged?: boolean
  onInspectNode?: (id: string) => void
  onRun?: () => void
  onFocusNode: (id: string) => void
  inferFields: (id: string) => string[]
}

function nameOf(node: Node) {
  const data = node.data as RFNodeData
  return data.label || NODE_META[data.nodeType]?.label || node.id
}

function RunBadge({ node, result }: { node: Node; result?: DebugResult | null }) {
  const frame = result?.node_outputs[node.id]
  const status = result?.node_status?.[node.id] || frame?.status
  if (status === 'error') return <span className="text-(--text-danger)">失败</span>
  if (status === 'skipped' || frame?.skipped) return <span>跳过</span>
  if (node.data.disabled) return <span>已禁用</span>
  const count = frame?.row_count ?? frame?.records?.length
  if (count == null) return null
  return <span className="shrink-0 tabular-nums">{frame?._truncated && '已返回 '}{count.toLocaleString()} 行</span>
}

function NodeLink({ node, result, onFocusNode, role }: {
  node: Node
  role?: string
  result?: DebugResult | null
  onFocusNode: (id: string) => void
}) {
  const type = (node.data as RFNodeData).nodeType
  return (
    <button type="button" onClick={() => onFocusNode(node.id)} title={`定位到${nameOf(node)} · ${node.id}`}
      className="group flex w-full items-center gap-2 rounded-lg p-2 text-left text-[13px] text-(--text-2) hover:bg-(--accent-soft)">
      <NodeIcon type={type} accent={nodeAccent(type)} />
      <span className="min-w-0 flex-1 truncate font-medium text-(--text) group-hover:text-(--text-info)">
        {role && `${role} · `}{nameOf(node)}
      </span>
      <RunBadge node={node} result={result} />
      <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden>
        <path d="M6 3l5 5-5 5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </button>
  )
}

export function NodeDirectory({ nodes, result, onFocusNode }: Pick<NodeReviewProps, 'result' | 'onFocusNode'> & { nodes: Node[] }) {
  const [query, setQuery] = useState('')
  const keyword = query.trim().toLowerCase()
  const matches = keyword ? nodes.filter(n => {
    const data = n.data as RFNodeData
    return [n.id, data.label, NODE_META[data.nodeType]?.label].some(text => text?.toLowerCase().includes(keyword))
  }) : nodes
  return (
    <aside className="flex h-full w-[300px] shrink-0 flex-col border-l border-(--border) bg-(--bg-panel)">
      <div className="ds-panel-head flex items-center gap-2 px-4 py-3 text-[13px]">
        <h2 className="mr-auto font-semibold">流程节点 · {nodes.length}</h2>
        <GuideLink topic="editor" className="text-(--text-info)">图文指南</GuideLink>
      </div>
      {nodes.length > 0 && (
        <div className="px-3 pb-2">
          <input type="search" className="input w-full" placeholder="查找节点" aria-label="查找流程节点"
            value={query} onChange={e => setQuery(e.target.value)} />
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-auto px-2 pb-3">
        {matches.map(node => <NodeLink key={node.id} node={node} result={result} onFocusNode={onFocusNode} />)}
        {!matches.length && <p className="p-4 text-center text-[13px] text-(--text-2)">
          {nodes.length ? '未找到节点' : '画布暂无节点'}
        </p>}
      </div>
    </aside>
  )
}

// 属性面板只列字段元数据，行值统一在有脱敏保护的节点对照里展示。
function Fields({ frame, inferred }: { frame?: NodeOutputFrame; inferred: string[] }) {
  const schema = frame?.schema?.length ? frame.schema : null
  const columns = schema ?? inferred.map(name => ({ name, type: '' }))
  const [all, setAll] = useState(false)
  if (!columns.length) return <p className="px-3 py-2 text-(--text-2)">暂无字段</p>
  return (
    <div className="border-t border-(--border)">
      <h4 className="flex items-center justify-between gap-2 bg-(--bg2) px-3 py-1.5 font-medium text-(--text-2)">
        <span>{schema ? '字段' : '推断字段'} · {columns.length}</span>
        {schema && <span>类型</span>}
      </h4>
      <dl className="divide-y divide-(--border)">
        {(all ? columns : columns.slice(0, 20)).map(({ name, type }, i) => (
          <div key={i} className="flex justify-between gap-2 px-3 py-1.5">
            <dt className="min-w-0 break-all">{name}</dt>
            {type && <dd className="max-w-28 break-all font-mono text-(--text-2)">{type}</dd>}
          </div>
        ))}
      </dl>
      {columns.length > 20 && (
        <button type="button" className="w-full py-2 text-(--text-info)" aria-expanded={all} onClick={() => setAll(v => !v)}>
          {all ? '收起' : `全部 ${columns.length} 个字段`}
        </button>
      )}
    </div>
  )
}

export function NodeDataPanel({ node, nodes, edges, view, result, resultChanged, onInspectNode, onRun, onFocusNode, inferFields }:
  NodeReviewProps & { node: Node; nodes: Node[]; edges: Edge[]; view: 'input' | 'output' }) {
  const data = node.data as RFNodeData
  const byId = new Map(nodes.map(n => [n.id, n]))
  const input = view === 'input'
  const connected = edges.flatMap(edge => {
    if ((input ? edge.target : edge.source) !== node.id) return []
    const other = byId.get(input ? edge.source : edge.target)
    if (!other || other.data.nodeType === 'note') return []
    const role = input && data.nodeType === 'join'
      ? data.config.left_node === other.id ? '左表' : data.config.right_node === other.id ? '右表' : ''
      : typeof edge.label === 'string' ? edge.label : ''
    return [{ edge, other, role }]
  })
  const live = resultChanged ? null : result
  const failed = live?.node_status?.[node.id] === 'error' || live?.node_outputs[node.id]?.status === 'error'
  const fields = (item: Node) => {
    const frame = live?.node_outputs[item.id]
    // 输出节点的配置可能对外裁剪和重命名字段，帧本身则是裁剪之前的表。
    const projected = !input && data.nodeType === 'output' && Array.isArray(data.config.fields) && data.config.fields.length > 0
    const inferred = projected ? data.config.fields.map((f: any) => f.as || f.as_ || f.field)
      : frame?.schema?.length ? [] : inferFields(item.id)
    return <Fields frame={projected ? undefined : frame} inferred={inferred.filter((s: unknown) => typeof s === 'string' && s)} />
  }
  return (
    <div className="ds-fade-in min-h-0 flex-1 space-y-3 overflow-y-auto p-3 text-[13px]">
      {live && onInspectNode
        ? <button type="button" className="btn btn-primary w-full justify-center" onClick={() => onInspectNode(node.id)}>
            {failed ? '查看错误与输入' : '节点对照'}
          </button>
        : <button type="button" className="btn btn-primary w-full justify-center" onClick={onRun} disabled={!onRun}>
            {resultChanged ? '重新试运行' : '试运行'}
          </button>}
      {input && !connected.length && <p className="px-1 text-(--text-2)">无上游节点</p>}
      {!input && (
        <section className="overflow-hidden rounded-xl border border-(--border) bg-(--bg1)">
          <h3 className="flex items-center justify-between gap-2 px-3 py-2">
            {data.nodeType === 'branch' ? '分流前' : '当前输出'}
            <RunBadge node={node} result={live} />
          </h3>
          {fields(node)}
        </section>
      )}
      {!input && connected.length > 0 && <h3 className="font-medium">下游节点 · {connected.length}</h3>}
      {connected.map(({ edge, other, role }) => (
        <section key={edge.id} className="overflow-hidden rounded-xl border border-(--border) bg-(--bg1)">
          <NodeLink node={other} result={live} onFocusNode={onFocusNode} role={role} />
          {input && other.data.nodeType === 'branch' && <p className="px-3 pb-2 text-(--text-warn)">分流前的整表</p>}
          {input && fields(other)}
        </section>
      ))}
    </div>
  )
}
