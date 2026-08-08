import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ReactFlow,
  Background,
  MiniMap,
  useEdgesState,
  useNodesState,
  useReactFlow,
} from '@xyflow/react'
import type { Connection, Edge, Node, Viewport } from '@xyflow/react'
import FlowNodeCard from './FlowNodeCard'
import NodePalette from './NodePalette'
import PropertyPanel from './PropertyPanel'
import { dslToRf, newId, rfToDsl } from '../lib/dsl'
import type { RFNodeData } from '../lib/dsl'
import { applyLayout, needsLayout } from '../lib/layout'
import { NODE_META } from '../types'
import type { FlowDSL } from '../types'

const nodeTypes = { flowNode: FlowNodeCard }

// 画布吸附网格（ComfyUI 风格：16px 对齐）
const SNAP_GRID: [number, number] = [16, 16]

/** 撤销栈容量（超过则丢弃最旧状态） */
const HISTORY_LIMIT = 60

interface Props {
  dsl: FlowDSL | null
  onChange: (dsl: FlowDSL) => void
  onValidationError?: (msg: string) => void
  /** 父组件每次应用自动布局时 +1（打开流程/JSON 应用），触发一次「按实际节点尺寸自愈」 */
  layoutEpoch?: number
  /** 字段字典：字段名 → 中文备注（问题9：画布属性面板可见） */
  fieldNotes?: Record<string, string>
  onOpenFieldNotes?: () => void
  /** P0-3：流程 id（视口记忆按 flowId 存 localStorage） */
  flowId?: number
  /** P0-3：父组件每次打开/加载流程时 +1，触发一次「视口策略」：记忆视口 > 1:1 居中开始节点 */
  focusEpoch?: number
  /** P1-1：数据源列表（卡片上显示数据源名称，替代「数据源 #5」） */
  datasources?: { id: number; name: string }[]
}

type Snapshot = { nodes: Node[]; edges: Edge[] }

/** 打开流程时的视口策略：记忆视口 > 「开始」节点 1:1 居中 > 适应画布（最小 0.5 倍防蚂蚁字） */
const OPEN_ZOOM = 1
const FIT_MIN_ZOOM = 0.5
const FIT_PADDING = 0.15
const viewportKey = (flowId: number) => `datasail:viewport:${flowId}`

export default function FlowCanvas({
  dsl,
  onChange,
  onValidationError,
  layoutEpoch = 0,
  fieldNotes,
  onOpenFieldNotes,
  flowId,
  focusEpoch = 0,
  datasources = [],
}: Props) {
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([])
  const [selected, setSelected] = useState<{ kind: 'node' | 'edge'; id: string } | null>(null)
  const [paletteOpen, setPaletteOpen] = useState(true)
  const [panelOpen, setPanelOpen] = useState(true)
  const [minimapOn, setMinimapOn] = useState(true)
  const { getZoom, setCenter, setViewport, fitView, zoomIn, zoomOut } = useReactFlow()

  // 最新 nodes/edges 的 ref：事件处理器（如快速连点节点库）总能拿到最新值
  const nodesRef = useRef(nodes)
  nodesRef.current = nodes
  const edgesRef = useRef(edges)
  edgesRef.current = edges
  const dslRef = useRef(dsl)
  dslRef.current = dsl

  // 拖拽守卫：拖拽中/刚拖完不自动整理，避免与用户手动摆放打架
  const draggingRef = useRef(false)
  const lastDragEndRef = useRef(0)

  /* ---------- 自愈布局：估算尺寸与实际渲染有偏差时，按真实尺寸重排（仅自动布局后触发一次） ---------- */
  const [fixEpoch, setFixEpoch] = useState(0)
  useEffect(() => {
    if (!fixEpoch && !layoutEpoch) return
    const t = setTimeout(() => {
      if (draggingRef.current) return
      const d = dslRef.current
      if (!d?.nodes.length) return
      const els = document.querySelectorAll<HTMLElement>('.react-flow__node')
      const zoom = getZoom() || 1
      const sizes: Record<string, { w: number; h: number }> = {}
      for (const el of els) {
        const id = el.dataset.id
        if (!id) continue
        const r = el.getBoundingClientRect()
        if (r.width <= 0 || r.height <= 0) continue
        sizes[id] = { w: r.width / zoom, h: r.height / zoom }
      }
      if (Object.keys(sizes).length >= d.nodes.length && needsLayout(d, sizes)) {
        onChange(applyLayout(d, sizes))
        if (onValidationError) onValidationError('节点已按实际尺寸自动整理，互不重叠')
      }
    }, 350)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fixEpoch, layoutEpoch])

  // 外部 DSL -> 画布
  const datasourcesRef = useRef(datasources)
  datasourcesRef.current = datasources
  useEffect(() => {
    if (dsl) {
      const { nodes: n, edges: e } = dslToRf(dsl, datasourcesRef.current)
      setNodes(n)
      setEdges(e)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dsl, setNodes, setEdges, datasources])

  /* ---------- P0-3 视口策略：记忆视口 > 开始节点 1:1 居中 > fitView（最小 0.5 倍） ---------- */
  useEffect(() => {
    if (!dslRef.current?.nodes.length) return
    const t = setTimeout(() => {
      // 1) 视口记忆（localStorage 按 flowId 存 {x,y,zoom}，重开/刷新恢复）
      if (flowId) {
        try {
          const raw = localStorage.getItem(viewportKey(flowId))
          if (raw) {
            const vp = JSON.parse(raw) as Viewport
            if (typeof vp.x === 'number' && typeof vp.y === 'number' && typeof vp.zoom === 'number' && vp.zoom >= 0.2) {
              setViewport(vp, { duration: 0 })
              return
            }
          }
        } catch {
          /* 损坏的缓存直接忽略 */
        }
      }
      // 2) 「开始」节点 1:1 居中（长流程不再被 fit 成蚂蚁字）
      const start = dslRef.current?.nodes.find((n) => n.type === 'start')
      if (start?.position) {
        setCenter(start.position.x + 190 / 2, start.position.y + 76 / 2, { zoom: OPEN_ZOOM, duration: 0 })
      } else {
        // 3) 兜底：适应画布，但最小缩放 0.5（内容超宽时允许溢出，用户平移/缩放探索）
        fitView({ minZoom: FIT_MIN_ZOOM, padding: FIT_PADDING, duration: 0 })
      }
    }, 30)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusEpoch, flowId])

  // 平移/缩放结束 → 记忆视口（覆盖刷新/重开）
  const onMoveEnd = useCallback(
    (_e: unknown, viewport: Viewport) => {
      if (!flowId) return
      try {
        localStorage.setItem(viewportKey(flowId), JSON.stringify({ x: viewport.x, y: viewport.y, zoom: viewport.zoom }))
      } catch {
        /* localStorage 不可用时静默 */
      }
    },
    [flowId]
  )

  const emit = useCallback(
    (ns: Node[], es: Edge[]) => {
      onChange(rfToDsl(ns, es))
    },
    [onChange]
  )

  /* ---------- 撤销 / 重做（问题11：Ctrl+Z / Ctrl+Shift+Z / Ctrl+Y + 功能区按钮） ----------
   * 快照只存数组引用：所有修改都走不可变更新（spread 出新对象），旧快照不会被就地改动。
   * 在每次「结构性修改」前入栈：添加节点 / 连线 / 拖拽落点 / 删除 / 属性修改 / 连线条件。 */
  const undoRef = useRef<Snapshot[]>([])
  const redoRef = useRef<Snapshot[]>([])
  const [, setHistVersion] = useState(0)

  const notifyHistory = useCallback(() => {
    window.dispatchEvent(
      new CustomEvent('datasail:history', {
        detail: { canUndo: undoRef.current.length > 0, canRedo: redoRef.current.length > 0 },
      }),
    )
  }, [])

  const pushHistory = useCallback(() => {
    undoRef.current.push({ nodes: nodesRef.current, edges: edgesRef.current })
    if (undoRef.current.length > HISTORY_LIMIT) undoRef.current.shift()
    redoRef.current = []
    setHistVersion((v) => v + 1)
  }, [])

  const undo = useCallback(() => {
    const prev = undoRef.current.pop()
    if (!prev) return
    redoRef.current.push({ nodes: nodesRef.current, edges: edgesRef.current })
    setNodes(prev.nodes)
    setEdges(prev.edges)
    emit(prev.nodes, prev.edges)
    setHistVersion((v) => v + 1)
  }, [setNodes, setEdges, emit])

  const redo = useCallback(() => {
    const next = redoRef.current.pop()
    if (!next) return
    undoRef.current.push({ nodes: nodesRef.current, edges: edgesRef.current })
    setNodes(next.nodes)
    setEdges(next.edges)
    emit(next.nodes, next.edges)
    setHistVersion((v) => v + 1)
  }, [setNodes, setEdges, emit])

  // 快捷键：Ctrl/Cmd+Z 撤销、Ctrl/Cmd+Shift+Z 或 Ctrl/Cmd+Y 重做（输入框内不劫持）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      const tag = t?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || t?.isContentEditable) return
      const mod = e.metaKey || e.ctrlKey
      if (!mod) return
      const k = e.key.toLowerCase()
      if (k === 'z') {
        e.preventDefault()
        if (e.shiftKey) redo()
        else undo()
      } else if (k === 'y') {
        e.preventDefault()
        redo()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [undo, redo])

  /* ---------- 连线规则：改善拖动/连线体验 ---------- */

  const isValidConnection = useCallback(
    (conn: Connection | Edge) => {
      // 1) 禁止自环
      if (conn.source === conn.target) {
        if (onValidationError) onValidationError('不能连接节点自身')
        return false
      }
      // 2) 禁止重复连线（同源同目标）
      const dup = edges.some((e) => e.source === conn.source && e.target === conn.target)
      if (dup) {
        if (onValidationError) onValidationError('这两个节点之间已有连线')
        return false
      }
      // 3) 分支节点作为源时，必须走「是/否」出边（在连线属性里设置）
      const srcNode = nodes.find((n) => n.id === conn.source)
      const srcData = srcNode?.data as RFNodeData | undefined
      if (srcData?.nodeType === 'branch') {
        if (onValidationError) onValidationError('分支节点的连线请使用「是/否」出边，在面板中切换')
        return false
      }
      // 4) 分支节点作为目标：只能接收一条无条件入边
      const tgtNode = nodes.find((n) => n.id === conn.target)
      const tgtData = tgtNode?.data as RFNodeData | undefined
      if (tgtData?.nodeType === 'branch') {
        const hasIncoming = edges.some((e) => e.target === conn.target)
        if (hasIncoming) {
          if (onValidationError) onValidationError('条件分支节点只能有一条入边')
          return false
        }
      }
      // 5) 每个节点最多一条入边（数据流线性）；「集合运算」节点例外：允许多路输入合并
      const tgtNode2 = nodes.find((n) => n.id === conn.target)
      const tgtData2 = tgtNode2?.data as RFNodeData | undefined
      if (tgtData2?.nodeType !== 'union') {
        const hasIncoming = edges.some((e) => e.target === conn.target)
        if (hasIncoming) {
          if (onValidationError) onValidationError('每个节点只接受一条入边（集合运算节点除外）')
          return false
        }
      }
      return true
    },
    [edges, nodes, onValidationError]
  )

  const onConnect = useCallback(
    (conn: Connection) => {
      if (!isValidConnection(conn)) return
      pushHistory()
      const edge: Edge = { id: `e${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}`, ...conn }
      const next = [...edges, edge]
      setEdges(next)
      emit(nodes, next)
      setSelected({ kind: 'edge', id: edge.id })
    },
    [nodes, edges, setEdges, emit, isValidConnection, pushHistory]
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

  /* ---------- P0-3 双击交互：双击节点 → 1:1 聚焦；双击空白 → 适应画布 ---------- */
  const focusNode = useCallback(
    (node: Node) => {
      setSelected({ kind: 'node', id: node.id })
      // 同步 React Flow 内部选中态（selected class 驱动卡片描边高亮）
      setNodes((ns) => ns.map((n) => ({ ...n, selected: n.id === node.id })))
      const w = node.measured?.width ?? 190
      const h = node.measured?.height ?? 76
      setCenter(node.position.x + w / 2, node.position.y + h / 2, { zoom: OPEN_ZOOM, duration: 300 })
    },
    [setSelected, setNodes, setCenter]
  )

  const onNodeDoubleClick = useCallback(
    (e: React.MouseEvent, node: Node) => {
      e.stopPropagation()
      focusNode(node)
    },
    [focusNode]
  )

  const onPaneDoubleClick = useCallback(() => {
    fitView({ minZoom: FIT_MIN_ZOOM, padding: FIT_PADDING, duration: 300 })
  }, [fitView])

  // P1-2：试运行面板点击节点输出 → 画布选中并居中该节点（反向联动）
  useEffect(() => {
    const handler = (e: Event) => {
      const { id } = (e as CustomEvent).detail as { id: string }
      const node = nodesRef.current.find((n) => n.id === id)
      if (!node) return
      focusNode(node)
    }
    window.addEventListener('datasail:select-node', handler)
    return () => window.removeEventListener('datasail:select-node', handler)
  }, [focusNode])

  // 拖动开始：先把当前位置入撤销栈（Undo 可回到拖动前位置）
  const onNodeDragStart = useCallback(() => {
    draggingRef.current = true
    pushHistory()
  }, [pushHistory])

  const onNodeDragStop = useCallback(
    (_e: unknown, node: Node) => {
      draggingRef.current = false
      lastDragEndRef.current = Date.now()
      const next = nodes.map((n) => (n.id === node.id ? { ...n, position: node.position } : n))
      emit(next, edges)
    },
    [nodes, edges, emit]
  )

  const selectedNode = useMemo(
    () => (selected?.kind === 'node' ? nodes.find((n) => n.id === selected.id) : undefined),
    [selected, nodes]
  )
  const selectedEdge = useMemo(
    () => (selected?.kind === 'edge' ? edges.find((e) => e.id === selected.id) : undefined),
    [selected, edges]
  )

  // 面板修改 → 同步画布 + DSL（用闭包取最新值，避免在 setState updater 内触发父组件更新）
  const updateNode = useCallback(
    (id: string, patch: Partial<{ label: string; config: Record<string, any> }>) => {
      pushHistory()
      const next = nodes.map((n) => (n.id === id ? { ...n, data: { ...(n.data as any), ...patch } } : n))
      setNodes(next)
      emit(next, edges)
    },
    [setNodes, emit, nodes, edges, pushHistory]
  )

  const updateEdgeCondition = useCallback(
    (id: string, condition: boolean | undefined) => {
      pushHistory()
      const next = edges.map((e) =>
        e.id === id
          ? {
              ...e,
              label: condition === true ? '是' : condition === false ? '否' : undefined,
              style: condition === false ? { stroke: '#ef4444' } : condition === true ? { stroke: '#10b981' } : {},
            }
          : e
      )
      setEdges(next)
      emit(nodes, next)
    },
    [setEdges, emit, nodes, edges, pushHistory]
  )

  const deleteSelected = useCallback(() => {
    if (!selected) return
    pushHistory()
    if (selected.kind === 'node') {
      const next = nodes.filter((n) => n.id !== selected.id)
      const nextEdges = edges.filter((e) => e.source !== selected.id && e.target !== selected.id)
      setNodes(next)
      setEdges(nextEdges)
      emit(next, nextEdges)
    } else {
      const next = edges.filter((e) => e.id !== selected.id)
      setEdges(next)
      emit(nodes, next)
    }
    setSelected(null)
  }, [selected, setNodes, setEdges, emit, nodes, edges, pushHistory])

  // Delete / Backspace 删除选中对象（避免在输入框内误删）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
      if (e.key === 'Delete' || e.key === 'Backspace') {
        e.preventDefault()
        deleteSelected()
      }
      if (e.key === 'Escape') setSelected(null)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [deleteSelected])

  // 节点库点击/拖放添加节点（ref 保证连续点击不丢节点）
  useEffect(() => {
    const handler = (e: Event) => {
      const node = (e as CustomEvent).detail as Node
      pushHistory()
      const next = [...nodesRef.current, node]
      setNodes(next)
      emit(next, edgesRef.current)
      setSelected({ kind: 'node', id: node.id })
    }
    window.addEventListener('datasail:add-node', handler)
    return () => window.removeEventListener('datasail:add-node', handler)
  }, [setNodes, emit, pushHistory])

  /* ---------- 功能区（Office 风格）事件总线：撤销/重做/自动整理/删除/面板开关 ---------- */
  useEffect(() => {
    const onUndo = () => undo()
    const onRedo = () => redo()
    const onAutoLayout = () => {
      if (draggingRef.current) return
      onChange(applyLayout(dslRef.current ?? { nodes: [], edges: [] }))
      setFixEpoch((e) => e + 1)
      if (onValidationError) onValidationError('已按拓扑自动整理布局')
    }
    const onDeleteSelected = () => deleteSelected()
    const onTogglePalette = () => setPaletteOpen((v) => !v)
    const onTogglePanel = () => setPanelOpen((v) => !v)
    const onToggleMinimap = () => setMinimapOn((v) => !v)
    window.addEventListener('datasail:undo', onUndo)
    window.addEventListener('datasail:redo', onRedo)
    window.addEventListener('datasail:auto-layout', onAutoLayout)
    window.addEventListener('datasail:delete-selected', onDeleteSelected)
    window.addEventListener('datasail:toggle-palette', onTogglePalette)
    window.addEventListener('datasail:toggle-panel', onTogglePanel)
    window.addEventListener('datasail:toggle-minimap', onToggleMinimap)
    return () => {
      window.removeEventListener('datasail:undo', onUndo)
      window.removeEventListener('datasail:redo', onRedo)
      window.removeEventListener('datasail:auto-layout', onAutoLayout)
      window.removeEventListener('datasail:delete-selected', onDeleteSelected)
      window.removeEventListener('datasail:toggle-palette', onTogglePalette)
      window.removeEventListener('datasail:toggle-panel', onTogglePanel)
      window.removeEventListener('datasail:toggle-minimap', onToggleMinimap)
    }
  }, [undo, redo, onChange, onValidationError, deleteSelected])

  // 面板开关状态变化 → 通知功能区按钮显示开关状态
  useEffect(() => {
    window.dispatchEvent(
      new CustomEvent('datasail:ui-state', { detail: { paletteOpen, panelOpen, minimapOn } }),
    )
  }, [paletteOpen, panelOpen, minimapOn])

  // 撤销/重做可用性 → 通知功能区按钮禁用态
  useEffect(() => {
    notifyHistory()
  }, [notifyHistory])

  const nodeCount = nodes.length
  const edgeCount = edges.length

  /* ---------- P1-4 空画布引导：一键生成「查询 → 过滤 → 输出」骨架（C3 模板库入口的占位实现） ---------- */
  const buildTemplate = useCallback(() => {
    const mk = (type: keyof typeof NODE_META, x: number, config: Record<string, any>): Node => ({
      id: newId(),
      type: 'flowNode',
      position: { x, y: 176 },
      data: { label: NODE_META[type].label, nodeType: type, config } as RFNodeData,
    })
    const start = mk('start', 48, { params: [] })
    const sql = mk('sql_source', 320, { datasource_id: null, sql: 'SELECT * FROM orders LIMIT 100', params: {} })
    const filter = mk('transform', 600, { operation: 'filter', rules: [{ expr: 'amount > 0' }] })
    const output = mk('output', 880, { fields: [] })
    const stamp = Date.now().toString(36)
    const nodes: Node[] = [start, sql, filter, output]
    const edges: Edge[] = [
      { id: `e${stamp}a`, source: start.id, target: sql.id },
      { id: `e${stamp}b`, source: sql.id, target: filter.id },
      { id: `e${stamp}c`, source: filter.id, target: output.id },
    ]
    pushHistory()
    setNodes(nodes)
    setEdges(edges)
    emit(nodes, edges)
    setSelected({ kind: 'node', id: sql.id })
    window.dispatchEvent(
      new CustomEvent('datasail:toast', { detail: { ok: false, text: '模板已生成：请为「数据查询」节点选择数据源并填写 SQL，再点「试运行」' } })
    )
  }, [pushHistory, setNodes, setEdges, emit])

  return (
    <div className="flex h-full">
      {/* 左侧节点库（可折叠；自身滚动，不撑高页面） */}
      {paletteOpen ? (
        <div className="relative h-full">
          <NodePalette />
          <button
            onClick={() => setPaletteOpen(false)}
            className="absolute -right-[9px] top-2 z-20 flex h-5 w-[18px] items-center justify-center rounded-r border border-l-0 border-[#333338] bg-[#232327] text-[#6f6f78] hover:bg-[#2b2b30] hover:text-[#e4e4e7]"
            title="收起节点库"
          >
            <svg width="8" height="8" viewBox="0 0 8 8" fill="none">
              <path d="M5 1L2 4l3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </div>
      ) : (
        <button
          onClick={() => setPaletteOpen(true)}
          className="flex w-7 shrink-0 flex-col items-center gap-2 border-r border-[#333338] bg-[#1c1c1f] py-2 text-[#6f6f78] hover:text-[#e4e4e7]"
          title="展开节点库"
        >
          <svg width="10" height="10" viewBox="0 0 8 8" fill="none">
            <path d="M3 1l3 3-3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span className="text-[9px] [writing-mode:vertical-lr] tracking-widest">节点库</span>
        </button>
      )}

      {/* 画布 */}
      <div className="relative min-w-0 flex-1" onClick={onPaneClick} onDoubleClick={onPaneDoubleClick}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onConnect={onConnect}
          isValidConnection={isValidConnection}
          onNodeClick={onNodeClick}
          onEdgeClick={onEdgeClick}
          onNodeDoubleClick={onNodeDoubleClick}
          onNodeDragStart={onNodeDragStart}
          onNodeDragStop={onNodeDragStop}
          onMoveEnd={onMoveEnd}
          nodeTypes={nodeTypes}
          snapToGrid
          snapGrid={SNAP_GRID}
          minZoom={0.2}
          maxZoom={2.5}
          /* 手势（问题2）：触控板双指滚动 = 平移（跟手）、捏合 = 缩放；鼠标点击拖动 = 平移、Ctrl+滚轮 = 缩放 */
          panOnScroll
          zoomOnPinch
          zoomOnScroll={false}
          /* P2：隐藏 React Flow attribution 水印 */
          proOptions={{ hideAttribution: true }}
        >
          <Background gap={16} size={1} color="#2a2a30" />
          {minimapOn && (
            <MiniMap
              pannable
              zoomable
              /* 问题3：点击缩略图 → 画布跳转到对应位置 */
              onClick={(_e, pos) => setCenter(pos.x, pos.y, { zoom: getZoom() || 1, duration: 300 })}
              /* P2：小地图按节点类型着色 + 圆角遮罩 + 深色边框，与整体 UI 统一 */
              className="!rounded-lg !border !border-[#333338] !bg-[#1c1c1f]/95"
              style={{ bottom: 84, right: 12, height: 132 }}
              nodeColor={(n) => NODE_META[(n.data as RFNodeData)?.nodeType]?.color ?? '#3f3f46'}
              nodeStrokeWidth={0}
              nodeBorderRadius={4}
              maskColor="rgba(21, 21, 23, 0.72)"
            />
          )}
        </ReactFlow>

        {/* P2：中文深色缩放控件（替代默认英文 Controls） */}
        <div className="absolute bottom-3 right-3 z-10 flex flex-col overflow-hidden rounded-lg border border-[#333338] bg-[#1c1c1f]/90 shadow-lg backdrop-blur">
          <button
            onClick={() => zoomIn({ duration: 200 })}
            title="放大"
            className="flex h-8 w-8 items-center justify-center text-[#a1a1aa] transition-colors hover:bg-[#2b2b30] hover:text-[#e4e4e7]"
          >
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
              <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </button>
          <div className="h-px bg-[#333338]" />
          <button
            onClick={() => zoomOut({ duration: 200 })}
            title="缩小"
            className="flex h-8 w-8 items-center justify-center text-[#a1a1aa] transition-colors hover:bg-[#2b2b30] hover:text-[#e4e4e7]"
          >
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
              <path d="M3 8h10" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </button>
          <div className="h-px bg-[#333338]" />
          <button
            onClick={() => fitView({ minZoom: FIT_MIN_ZOOM, padding: FIT_PADDING, duration: 300 })}
            title="适应画布"
            className="flex h-8 w-8 items-center justify-center text-[#a1a1aa] transition-colors hover:bg-[#2b2b30] hover:text-[#e4e4e7]"
          >
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none">
              <path d="M6 2H2v4M10 2h4v4M6 14H2v-4M10 14h4v-4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </div>

        {/* P1-4：空画布引导浮层 */}
        {nodeCount === 0 && (
          <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
            <div className="pointer-events-auto flex max-w-sm flex-col items-center gap-3 rounded-xl border border-[#333338] bg-[#1c1c1f]/95 px-8 py-7 text-center shadow-2xl backdrop-blur">
              <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-[#3b82f6]/40 bg-[#3b82f6]/10">
                <svg width="18" height="18" viewBox="0 0 16 16" fill="none">
                  <circle cx="4" cy="4" r="2" stroke="#60a5fa" strokeWidth="1.4" />
                  <circle cx="12" cy="5" r="2" stroke="#60a5fa" strokeWidth="1.4" />
                  <circle cx="7" cy="11" r="2" stroke="#60a5fa" strokeWidth="1.4" />
                  <path d="M5.6 5.4 6.4 9.6M11 6.8 7.6 9.8" stroke="#60a5fa" strokeWidth="1.2" />
                </svg>
              </div>
              <div className="text-sm font-semibold text-[#e4e4e7]">从左侧节点库拖入「数据查询」开始你的第一条数据流</div>
              <div className="text-xs leading-relaxed text-[#6f6f78]">也可以点击节点库中的节点直接添加，画布会自动错位排列</div>
              <button onClick={buildTemplate} className="btn btn-primary justify-center px-4 text-[12px]">
                使用示例模板（查询 → 过滤 → 输出）
              </button>
              <div className="text-[10px] text-[#52525b]">模板生成后，为「数据查询」选择数据源并填写 SQL 即可试运行</div>
            </div>
          </div>
        )}

        {/* 画布悬浮信息（只保留节点/连线计数，去掉冗长操作提示） */}
        <div className="pointer-events-none absolute right-3 top-3 z-10 rounded-md border border-[#333338] bg-[#1c1c1f]/90 px-2.5 py-1.5 text-[10px] text-[#a1a1aa] shadow-lg backdrop-blur">
          {nodeCount} 节点 · {edgeCount} 连线
        </div>
      </div>

      {/* 右侧属性面板（可折叠，拉通到底） */}
      {panelOpen ? (
        <div className="relative h-full">
          <PropertyPanel
            nodes={nodes}
            node={selectedNode}
            edge={selectedEdge}
            onUpdateNode={updateNode}
            onUpdateEdgeCondition={updateEdgeCondition}
            onDelete={deleteSelected}
            fieldNotes={fieldNotes}
            onOpenFieldNotes={onOpenFieldNotes}
          />
          <button
            onClick={() => setPanelOpen(false)}
            className="absolute -left-[9px] top-2 z-20 flex h-5 w-[18px] items-center justify-center rounded-l border border-r-0 border-[#333338] bg-[#232327] text-[#6f6f78] hover:bg-[#2b2b30] hover:text-[#e4e4e7]"
            title="收起属性面板"
          >
            <svg width="8" height="8" viewBox="0 0 8 8" fill="none">
              <path d="M3 1l3 3-3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </div>
      ) : (
        <button
          onClick={() => setPanelOpen(true)}
          className="flex w-7 shrink-0 flex-col items-center gap-2 border-l border-[#333338] bg-[#1c1c1f] py-2 text-[#6f6f78] hover:text-[#e4e4e7]"
          title="展开属性面板"
        >
          <svg width="10" height="10" viewBox="0 0 8 8" fill="none">
            <path d="M5 1L2 4l3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span className="text-[9px] [writing-mode:vertical-lr] tracking-widest">属性</span>
        </button>
      )}
    </div>
  )
}
