import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  addEdge,
  useEdgesState,
  useNodesState,
} from '@xyflow/react'
import type { Connection, Edge, Node } from '@xyflow/react'
import FlowNodeCard from './FlowNodeCard'
import NodePalette from './NodePalette'
import PropertyPanel from './PropertyPanel'
import { dslToRf, rfToDsl } from '../lib/dsl'
import type { RFNodeData } from '../lib/dsl'
import type { FlowDSL } from '../types'

const nodeTypes = { flowNode: FlowNodeCard }

interface Props {
  dsl: FlowDSL | null
  onChange: (dsl: FlowDSL) => void
  onValidationError?: (msg: string) => void
}

export default function FlowCanvas({ dsl, onChange, onValidationError }: Props) {
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([])
  const [selected, setSelected] = useState<{ kind: 'node' | 'edge'; id: string } | null>(null)

  // 外部 DSL -> 画布
  useEffect(() => {
    if (dsl) {
      const { nodes: n, edges: e } = dslToRf(dsl)
      setNodes(n)
      setEdges(e)
    }
  }, [dsl, setNodes, setEdges])

  const emit = useCallback(
    (ns: Node[], es: Edge[]) => {
      onChange(rfToDsl(ns, es))
    },
    [onChange]
  )

  const onConnect = useCallback(
    (conn: Connection) => {
      // 禁止分支节点被当作普通上游：连线时如果源是 branch，必须带条件
      const srcNode = nodes.find((n) => n.id === conn.source)
      const srcData = srcNode?.data as RFNodeData | undefined
      if (srcData?.nodeType === 'branch') {
        if (onValidationError) onValidationError('分支节点的连线请使用「是/否」出边，在面板中切换')
        return
      }
      const edge: Edge = { id: `e${Date.now().toString(36)}`, ...conn }
      setEdges((eds) => addEdge(edge, eds))
      emit(nodes, [...edges, edge])
    },
    [nodes, edges, setEdges, emit, onValidationError]
  )

  const onNodeClick = useCallback((e: React.MouseEvent, node: Node) => {
    // 阻止冒泡到画布 onClick（否则选中会被立即清除）
    e.stopPropagation()
    setSelected({ kind: 'node', id: node.id })
  }, [])

  const onEdgeClick = useCallback((e: React.MouseEvent, edge: Edge) => {
    e.stopPropagation()
    setSelected({ kind: 'edge', id: edge.id })
  }, [])

  const onPaneClick = useCallback(() => setSelected(null), [])

  const selectedNode = useMemo(
    () => (selected?.kind === 'node' ? nodes.find((n) => n.id === selected.id) : undefined),
    [selected, nodes]
  )
  const selectedEdge = useMemo(
    () => (selected?.kind === 'edge' ? edges.find((e) => e.id === selected.id) : undefined),
    [selected, edges]
  )

  // 面板修改 → 同步画布 + DSL
  const updateNode = useCallback(
    (id: string, patch: Partial<{ label: string; config: Record<string, any> }>) => {
      setNodes((ns) => {
        const next = ns.map((n) =>
          n.id === id
            ? { ...n, data: { ...(n.data as any), ...patch } }
            : n
        )
        emit(next, edges)
        return next
      })
    },
    [setNodes, emit, edges]
  )

  const updateEdgeCondition = useCallback(
    (id: string, condition: boolean | undefined) => {
      setEdges((es) => {
        const next = es.map((e) =>
          e.id === id
            ? {
                ...e,
                label: condition === true ? '是' : condition === false ? '否' : undefined,
                style: condition === false ? { stroke: '#ef4444' } : condition === true ? { stroke: '#10b981' } : {},
              }
            : e
        )
        emit(nodes, next)
        return next
      })
    },
    [setEdges, emit, nodes]
  )

  const deleteSelected = useCallback(() => {
    if (!selected) return
    if (selected.kind === 'node') {
      setNodes((ns) => {
        const next = ns.filter((n) => n.id !== selected.id)
        emit(next, edges.filter((e) => e.source !== selected.id && e.target !== selected.id))
        return next
      })
      setEdges((es) => es.filter((e) => e.source !== selected.id && e.target !== selected.id))
    } else {
      setEdges((es) => {
        const next = es.filter((e) => e.id !== selected.id)
        emit(nodes, next)
        return next
      })
    }
    setSelected(null)
  }, [selected, setNodes, setEdges, emit, nodes, edges])

  useEffect(() => {
    const handler = (e: Event) => {
      const node = (e as CustomEvent).detail as Node
      setNodes((ns) => {
        const next = [...ns, node]
        emit(next, edges)
        return next
      })
    }
    window.addEventListener('datasail:add-node', handler)
    return () => window.removeEventListener('datasail:add-node', handler)
  }, [setNodes, emit, edges])

  return (
    <div className="flex h-full">
      <NodePalette />
      <div className="relative flex-1" onClick={onPaneClick}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onConnect={onConnect}
          onNodeClick={onNodeClick}
          onEdgeClick={onEdgeClick}
          nodeTypes={nodeTypes}
          fitView
        >
          <Background />
          <Controls />
          <MiniMap />
        </ReactFlow>
        <div className="pointer-events-none absolute right-3 top-3 z-10 rounded-md border border-[#333338] bg-[#1c1c1f]/90 px-2.5 py-1.5 text-[10px] text-[#a1a1aa] shadow-lg backdrop-blur">
          点击节点/连线编辑属性 · Delete 删除 · 分支出边在连线属性里切「是/否」
        </div>
      </div>
      <PropertyPanel
        nodes={nodes}
        node={selectedNode}
        edge={selectedEdge}
        onUpdateNode={updateNode}
        onUpdateEdgeCondition={updateEdgeCondition}
        onDelete={deleteSelected}
      />
    </div>
  )
}
