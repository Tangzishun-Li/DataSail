// DSL <-> React Flow 节点互转
import { MarkerType } from '@xyflow/react'
import type { Edge as RFEdge, Node as RFNode } from '@xyflow/react'
import type { FlowDSL, FlowEdge, FlowNode, NodeType } from '../types'
import { NODE_META } from '../types'

export interface RFNodeData {
  label: string
  nodeType: NodeType
  config: Record<string, any>
  [key: string]: any
}

let counter = 0
export function newId(prefix = 'n'): string {
  counter += 1
  return `${prefix}${Date.now().toString(36)}${counter}`
}

export function nodeDefaults(type: NodeType): Record<string, any> {
  switch (type) {
    case 'sql_source':
      return { datasource_id: null, sql: '', params: {} }
    case 'transform':
      return { operation: 'filter', rules: [] }
    case 'branch':
      return { condition: '' }
    case 'output':
      return { fields: [] }
  }
}

export function dslToRf(dsl: FlowDSL): { nodes: RFNode[]; edges: RFEdge[] } {
  const nodes: RFNode[] = dsl.nodes.map((n) => ({
    id: n.id,
    type: 'flowNode',
    position: { x: 80 + Math.random() * 40, y: 60 + Math.random() * 40 },
    data: { label: n.label || NODE_META[n.type].label, nodeType: n.type, config: n.config } as RFNodeData,
  }))
  const edges: RFEdge[] = dsl.edges.map((e) => ({
    id: e.id,
    source: e.source,
    target: e.target,
    label: e.condition === true ? '是' : e.condition === false ? '否' : undefined,
    markerEnd: { type: MarkerType.ArrowClosed },
    style: e.condition === false ? { stroke: '#ef4444' } : e.condition === true ? { stroke: '#10b981' } : {},
  }))
  return { nodes, edges }
}

export function rfToDsl(nodes: RFNode[], edges: RFEdge[]): FlowDSL {
  const flowNodes: FlowNode[] = nodes.map((n) => {
    const data = n.data as RFNodeData
    return {
      id: n.id,
      type: data.nodeType,
      label: data.label,
      config: data.config || {},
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
