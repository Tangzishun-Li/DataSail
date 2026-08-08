import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ReactFlow,
  Background,
  MiniMap,
  useEdgesState,
  useNodesState,
  useReactFlow,
} from '@xyflow/react'
import type { Connection, Edge, Node } from '@xyflow/react'
import FlowNodeCard from './FlowNodeCard'
import NodePalette from './NodePalette'
import PropertyPanel from './PropertyPanel'
import { dslToRf, newId, rfToDsl } from '../lib/dsl'
import type { RFNodeData } from '../lib/dsl'
import { applyLayout, needsLayout, NODE_SIZE } from '../lib/layout'
import type { FlowDSL } from '../types'
import { NODE_META } from '../types'
import { dataSourceApi } from '../api/client'

const nodeTypes = { flowNode: FlowNodeCard }

// 画布吸附网格（ComfyUI 风格：16px 对齐）
const SNAP_GRID: [number, number] = [16, 16]

/** 撤销栈容量（超过则丢弃最旧状态） */
const HISTORY_LIMIT = 60

/** 打开/自动整理后的最小 fit 缩放：内容再宽也不缩成蚂蚁字（用户可手动再缩小探索） */
const FIT_MIN_ZOOM = 0.5

interface Props {
  dsl: FlowDSL | null
  onChange: (dsl: FlowDSL) => void
  onValidationError?: (msg: string) => void
  /** 父组件每次应用自动布局时 +1（打开流程/JSON 应用），触发一次「按实际节点尺寸自愈」 */
  layoutEpoch?: number
  /** 父组件每次加载完成流程时 +1（切换流程/刷新），触发视口恢复或定位开始节点 */
  loadEpoch?: number
  /** 视口记忆的 localStorage 键（按 flowId 区分） */
  viewportKey?: string
  /** 字段字典：字段名 → 中文备注（问题9：画布属性面板可见） */
  fieldNotes?: Record<string, string>
  onOpenFieldNotes?: () => void
}

type Snapshot = { nodes: Node[]; edges: Edge[] }

/** 视口记忆（localStorage）：{x, y, zoom} */
function readSavedViewport(key?: string): { x: number; y: number; zoom: number } | null {
  if (!key) return null
  try {
    const raw = localStorage.getItem(`datasail:viewport:${key}`)
    if (!raw) return null
    const v = JSON.parse(raw)
    if (typeof v?.x === 'number' && typeof v?.y === 'number' && typeof v?.zoom === 'number') return v
    return null
  } catch {
    return null
  }
}

function writeSavedViewport(key: string | undefined, v: { x: number; y: number; zoom: number }) {
  if (!key) return
  try {
    localStorage.setItem(`datasail:viewport:${key}`, JSON.stringify(v))
  } catch {
    /* 隐私模式等场景忽略 */
  }
}

export default function FlowCanvas({
  dsl,
  onChange,
  onValidationError,
  layoutEpoch = 0,
  loadEpoch = 0,
  viewportKey,
  fieldNotes,
  onOpenFieldNotes,
}: Props) {
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([])
  const [selected, setSelected] = useState<{ kind: 'node' | 'edge'; id: string } | null>(null)
  const [paletteOpen, setPaletteOpen] = useState(true)
  const [panelOpen, setPanelOpen] = useState(true)
  const [minimapOn, setMinimapOn] = useState(true)
  const { getZoom, setCenter, setViewport, fitView, zoomIn, zoomOut } = useReactFlow()

  // 数据源名（卡片显示「电商演示库」而不是「数据源 #5」）
  const [dsNameById, setDsNameById] = useState<Record<number, string>>({})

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

  /* ---------- 数据源名称（P1.4：节点卡片显示数据源名） ---------- */
  useEffect(() => {
    dataSourceApi
      .list()
      .then((list: any[]) => {
        const m: Record<number, string> = {}
        for (const ds of list) if (ds?.id != null && ds?.name) m[ds.id] = ds.name
        setDsNameById(m)
      })
      .catch(() => setDsNameById({}))
  }, [])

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

  // 外部 DSL -> 画布（注入数据源名等显示信息）
  useEffect(() => {
    if (dsl) {
      const { nodes: n, edges: e } = dslToRf(dsl)
      const enriched = n.map((nd) => {
        const d = nd.data as RFNodeData
        if (d.nodeType === 'sql_source' && d.config?.datasource_id != null) {
          const name = dsNameById[d.config.datasource_id]
          if (name) return { ...nd, data: { ...d, datasourceName: name } }
        }
        return nd
      })
      setNodes(enriched)
      setEdges(e)
    }
  }, [dsl, setNodes, setEdges, dsNameById])

  /* ---------- 打开流程定位（P0.3）：
   * 有视口记忆 → 恢复；否则定位「开始」节点（1:1 居中）；否则 fitView（最小缩放 0.5，不缩成蚂蚁字）。
   * layoutEpoch 单独变化（自动整理/JSON 应用）→ 布局已变，直接适应画布。 */
  const lastLoadEpochRef = useRef(0)
  useEffect(() => {
    if (!dsl || !dsl.nodes.length) return
    const isLoad = loadEpoch !== lastLoadEpochRef.current
    if (isLoad) lastLoadEpochRef.current = loadEpoch
    const t = setTimeout(() => {
      if (isLoad) {
        const saved = readSavedViewport(viewportKey)
        if (saved) {
          setViewport(saved)
        } else {
          const start = dsl.nodes.find((n) => n.type === 'start')
          if (start?.position) {
            const size = NODE_SIZE.start ?? { w: 190, h: 76 }
            setCenter(start.position.x + size.w / 2, start.position.y + size.h / 2, { zoom: 1, duration: 200 })
          } else {
            fitView({ minZoom: FIT_MIN_ZOOM, padding: 0.2, duration: 200 })
          }
        }
      } else {
        fitView({ minZoom: FIT_MIN_ZOOM, padding: 0.2, duration: 200 })
      }
    }, 60)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadEpoch, layoutEpoch])

  // 视口记忆：平移/缩放后节流写入 localStorage（按 flowId 区分）
  const viewportTimerRef = useRef<number | undefined>(undefined)
  const onViewportChange = useCallback(
    (v: { x: number; y: number; zoom: number }) => {
      if (!viewportKey) return
      window.clearTimeout(viewportTimerRef.current)
      viewportTimerRef.current = window.setTimeout(() => writeSavedViewport(viewportKey, v), 400)
    },
    [viewportKey]
  )

  // 试运行面板点击节点 → 画布选中并居中（P1.5 高亮联动）
  useEffect(() => {
    const onFocus = (e: Event) => {
      const id = (e as CustomEvent).detail as string
      const node = nodesRef.current.find((n) => n.id === id)
      if (!node) return
      // 节点受控：selected 标记即 React Flow 的选中态（卡片描边 + .selected 类）
      setNodes(nodesRef.current.map((n) => ({ ...n, selected: n.id === id })))
      setSelected({ kind: 'node', id })
      const size = NODE_SIZE[(node.data as RFNodeData)?.nodeType] ?? { w: 190, h: 80 }
      setCenter(node.position.x + size.w / 2, node.position.y + size.h / 2, {
        zoom: Math.max(getZoom() || 1, 0.9),
        duration: 300,
      })
    }
    window.addEventListener('datasail:focus-node', onFocus)
    return () => window.removeEventListener('datasail:focus-node', onFocus)
  }, [setNodes, setCenter, getZoom])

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
      })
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

  // 双击节点：聚焦放大到 100%；双击空白：回到 fitView（P0.3 探索建议）
  const onNodeDoubleClick = useCallback(
    (e: React.MouseEvent, node: Node) => {
      e.stopPropagation() // 防止冒泡到画布容器的 dblclick（fitView）
      const size = NODE_SIZE[(node.data as RFNodeData)?.nodeType] ?? { w: 190, h: 80 }
      setSelected({ kind: 'node', id: node.id })
      setCenter(node.position.x + size.w / 2, node.position.y + size.h / 2, { zoom: 1, duration: 300 })
    },
    [setCenter]
  )

  const onPaneDoubleClick = useCallback(() => {
    fitView({ minZoom: FIT_MIN_ZOOM, padding: 0.2, duration: 300 })
  }, [fitView])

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
      new CustomEvent('datasail:ui-state', { detail: { paletteOpen, panelOpen, minimapOn } })
    )
  }, [paletteOpen, panelOpen, minimapOn])

  // 撤销/重做可用性 → 通知功能区按钮禁用态
  useEffect(() => {
    notifyHistory()
  }, [notifyHistory])

  const nodeCount = nodes.length
  const edgeCount = edges.length

  /* ---------- 空画布引导（P1.7）：一键生成「查询 → 过滤 → 输出」骨架 ---------- */
  const createSkeleton = useCallback(() => {
    const hasDs = Object.keys(dsNameById).length > 0
    const firstDsId = Number(Object.keys(dsNameById)[0])
    const n1 = newId()
    const n2 = newId()
    const n3 = newId()
    const mk = (id: string, nodeType: string, label: string, config: Record<string, any>, position: { x: number; y: number }): Node => ({
      id,
      type: 'flowNode',
      position,
      data: { id, label, nodeType, config } as RFNodeData,
    })
    const src = hasDs
      ? mk(n1, 'sql_source', '数据查询', { datasource_id: firstDsId, sql: "SELECT 1 AS id, '示例' AS name", params: {} }, { x: 48, y: 96 })
      : mk(n1, 'constant', '常量数据', { fields: ['id', 'name', 'amount'], rows: [{ id: 1, name: '示例', amount: 100 }] }, { x: 48, y: 96 })
    const fil = mk(n2, 'transform', '数据转换', { operation: 'filter', rules: [{ expr: 'id > 0' }] }, { x: 48 + 224 + 64, y: 96 })
    const out = mk(n3, 'output', '输出', { fields: [] }, { x: 48 + 224 + 64 + 216 + 64, y: 96 })
    const stamp = Date.now().toString(36)
    const es: Edge[] = [
      { id: `e${stamp}a`, source: n1, target: n2 },
      { id: `e${stamp}b`, source: n2, target: n3 },
    ]
    pushHistory()
    setNodes([src, fil, out])
    setEdges(es)
    emit([src, fil, out], es)
    setSelected({ kind: 'node', id: n3 })
  }, [dsNameById, pushHistory, setNodes, setEdges, emit])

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

      {/* 画布（双击空白 = 适应画布；节点双击会 stopPropagation 避免冲突） */}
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
          onViewportChange={onViewportChange}
          nodeTypes={nodeTypes}
          snapToGrid
          snapGrid={SNAP_GRID}
          minZoom={0.2}
          maxZoom={2.5}
          /* 手势（问题2）：触控板双指滚动 = 平移（跟手）、捏合 = 缩放；鼠标点击拖动 = 平移、Ctrl+滚轮 = 缩放 */
          panOnScroll
          zoomOnPinch
          zoomOnScroll={false}
          proOptions={{ hideAttribution: true }}
        >
          <Background gap={16} size={1} color="#2a2a30" />
          {/* 自定义缩放控件（P2.10）：深色圆角 + 中文 title，替代默认英文 Controls */}
          <div className="absolute bottom-4 left-4 z-10 flex flex-col overflow-hidden rounded-lg border border-[#333338] bg-[#1c1c1f]/90 shadow-lg backdrop-blur">
            <button
              onClick={() => zoomIn()}
              className="flex h-8 w-8 items-center justify-center border-b border-[#333338] text-[#a1a1aa] transition-colors last:border-0 hover:bg-[#2b2b30] hover:text-[#e4e4e7]"
              title="放大"
            >
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
                <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
            </button>
            <button
              onClick={() => zoomOut()}
              className="flex h-8 w-8 items-center justify-center border-b border-[#333338] text-[#a1a1aa] transition-colors last:border-0 hover:bg-[#2b2b30] hover:text-[#e4e4e7]"
              title="缩小"
            >
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
                <path d="M3 8h10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
            </button>
            <button
              onClick={() => fitView({ minZoom: FIT_MIN_ZOOM, padding: 0.2 })}
              className="flex h-8 w-8 items-center justify-center text-[#a1a1aa] transition-colors hover:bg-[#2b2b30] hover:text-[#e4e4e7]"
              title="适应画布"
            >
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
                <path d="M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          </div>
          {minimapOn && (
            <MiniMap
              pannable
              zoomable
              /* 问题3：点击缩略图 → 画布跳转到对应位置 */
              onClick={(_e, pos) => setCenter(pos.x, pos.y, { zoom: getZoom() || 1, duration: 300 })}
              /* P2.11：按节点类型着色 + 视口框高亮 */
              nodeColor={(n) => NODE_META[(n.data as RFNodeData)?.nodeType]?.color ?? '#4a4a52'}
              nodeStrokeColor="#3b82f6"
              nodeStrokeWidth={1}
              nodeBorderRadius={3}
              maskColor="rgba(21,21,23,0.72)"
              className="!bg-[#1c1c1f]"
            />
          )}
        </ReactFlow>

        {/* 画布悬浮信息（只保留节点/连线计数，去掉冗长操作提示） */}
        <div className="pointer-events-none absolute right-3 top-3 z-10 rounded-md border border-[#333338] bg-[#1c1c1f]/90 px-2.5 py-1.5 text-[10px] text-[#a1a1aa] shadow-lg backdrop-blur">
          {nodeCount} 节点 · {edgeCount} 连线
        </div>

        {/* 空画布引导（P1.7）：有流程但一个节点都没有时显示 */}
        {dsl && dsl.nodes.length === 0 && (
          <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center">
            <div className="pointer-events-auto w-[440px] rounded-xl border border-[#333338] bg-[#1c1c1f]/95 p-6 text-center shadow-2xl backdrop-blur">
              <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-[#3b82f6]/15 text-[#93c5fd]">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
                  <path d="M3 17 L9 7 L14 13 L21 4" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </div>
              <div className="text-sm font-semibold text-[#e4e4e7]">从零开始搭数据流</div>
              <div className="mt-1.5 text-xs leading-relaxed text-[#6f6f78]">
                从左侧节点库拖入「数据查询」开始你的第一条数据流；
                也可以一键生成示例骨架，跑通了再改成你自己的查询。
              </div>
              <button onClick={createSkeleton} className="btn btn-primary mt-4 px-4 py-2 text-xs">
                一键生成示例骨架（查询 → 过滤 → 输出）
              </button>
            </div>
          </div>
        )}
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
