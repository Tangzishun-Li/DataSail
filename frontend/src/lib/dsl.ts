// DSL <-> React Flow 节点互转
import { MarkerType } from '@xyflow/react'
import type { Edge as RFEdge, Node as RFNode } from '@xyflow/react'
import type { FlowDSL, FlowEdge, FlowNode, NodeType } from '../types'
import { NODE_META } from '../types'

export interface RFNodeData {
  label: string
  nodeType: NodeType
  config: Record<string, any>
  /** P1-1：节点 id → 显示名（join 卡片解析左/右表用），dslToRf 时注入 */
  nodeNames?: Record<string, string>
  /** P1-1：数据源名称（sql_source 卡片用），dslToRf 时注入 */
  datasourceName?: string
  [key: string]: any
}

let counter = 0
export function newId(prefix = 'n'): string {
  counter += 1
  return `${prefix}${Date.now().toString(36)}${counter}`
}

export function nodeDefaults(type: NodeType): Record<string, any> {
  switch (type) {
    case 'start':
      return { params: [] }
    case 'sql_source':
      // P1-4：默认 SQL 用可保存可运行的占位（空 SQL 保存会被后端 422「SQL 不能为空」拒绝）
      // W1：默认护栏 timeout=30s / max_rows=5 万（0 = 不限）
      return { datasource_id: null, sql: 'SELECT 1', params: {}, timeout: 30, max_rows: 50000 }
    case 'http_source':
      return { method: 'GET', url: '', headers: {}, body: '', params: {}, data_path: '', timeout: 10 }
    case 'csv_source':
      return { csv_text: '', delimiter: ',', has_header: true }
    case 'excel_source':
      return { file_id: null, filename: '', sheet: '', has_header: true }
    case 'constant':
      return { fields: [], rows: [] }
    case 'join':
      return { left_node: '', right_node: '', join_type: 'inner', left_key: '', right_key: '', right_prefix: '' }
    case 'union':
      return { operation: 'union' }
    case 'transform':
      return { operation: 'filter', rules: [] }
    case 'script':
      return { expressions: [] }
    case 'branch':
      return { condition: '' }
    case 'chart':
      return { chart_type: 'bar', x_field: '', series: [], aggregate: 'sum' }

    case 'validate':
      return { mode: 'report', rules: [] }

    case 'window':
      return {
        function: 'row_number',
        partition_by: [],
        order_by: [{ field: '', direction: 'asc' }],
        alias: '',
        field: '',
        offset: 1,
        default: null,
      }
    case 'output':
      return { fields: [] }
    case 'note':
      return { text: '', color: 'yellow', font_size: 'md', width: 224 }
  }
}

export function dslToRf(dsl: FlowDSL, datasources?: { id: number; name: string }[]): { nodes: RFNode[]; edges: RFEdge[] } {
  // P1-1：节点 id → 显示名（上游引用在卡片/面板上以显示名呈现，不再泄漏内部 id）
  const nodeNames: Record<string, string> = {}
  for (const n of dsl.nodes) nodeNames[n.id] = n.label || NODE_META[n.type].label
  const dsNames: Record<number, string> = {}
  for (const ds of datasources ?? []) dsNames[ds.id] = ds.name

  const nodes: RFNode[] = dsl.nodes.map((n, i) => ({
    id: n.id,
    type: 'flowNode',
    position: n.position ?? { x: 120 + (i % 4) * 60, y: 80 + Math.floor(i / 4) * 60 },
    data: {
      label: n.label || NODE_META[n.type].label,
      nodeType: n.type,
      config: n.config,
      nodeNames,
      datasourceName: n.config?.datasource_id != null ? dsNames[n.config.datasource_id] : undefined,
    } as RFNodeData,
  }))
  const edges: RFEdge[] = dsl.edges.map((e) => ({
    id: e.id,
    source: e.source,
    target: e.target,
    ...conditionEdgeProps(e.condition),
    markerEnd: { type: MarkerType.ArrowClosed },
  }))
  return { nodes, edges }
}

// 条件分支出边（是/否）的画布呈现：小标签 是=绿 / 否=红（白字彩色圆角胶囊），连线同色。
// dslToRf 与 FlowCanvas 切换条件时共用，保证加载与编辑时样式一致。
export const CONDITION_COLORS = { yes: '#10b981', no: '#ef4444' } as const

export function conditionEdgeProps(condition: boolean | undefined) {
  if (condition === undefined) {
    return {
      label: undefined,
      style: {},
      labelStyle: undefined,
      labelBgStyle: undefined,
      labelBgPadding: undefined,
      labelBgBorderRadius: undefined,
    }
  }
  const color = condition ? CONDITION_COLORS.yes : CONDITION_COLORS.no
  return {
    label: condition ? '是' : '否',
    style: { stroke: color },
    labelStyle: { fill: '#ffffff', fontSize: 11, fontWeight: 600 },
    labelBgStyle: { fill: color },
    labelBgPadding: [4, 7] as [number, number],
    labelBgBorderRadius: 5,
  }
}

export function rfToDsl(nodes: RFNode[], edges: RFEdge[]): FlowDSL {
  const flowNodes: FlowNode[] = nodes.map((n) => {
    const data = n.data as RFNodeData
    return {
      id: n.id,
      type: data.nodeType,
      label: data.label,
      config: data.config || {},
      position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
    }
  })
  const flowEdges: FlowEdge[] = edges.map((e) => ({
    id: e.id,
    source: e.source,
    target: e.target,
    ...(e.label === '是' ? { condition: true } : e.label === '否' ? { condition: false } : {}),
  }))
  return { nodes: flowNodes, edges: flowEdges }
}
