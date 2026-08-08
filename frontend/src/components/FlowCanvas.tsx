import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ReactFlow,
  Background,
  MiniMap,
  useEdgesState,
  useNodesState,
  useReactFlow,
  useViewport,
} from '@xyflow/react'
import type { Connection, Edge, Node } from '@xyflow/react'
import FlowNodeCard from './FlowNodeCard'
import NodePalette from './NodePalette'
import PropertyPanel from './PropertyPanel'
import { dslToRf, newId, rfToDsl } from '../lib/dsl'
import type { RFNodeData } from '../lib/dsl'
import { NODE_SIZE, applyLayout, layoutSubgraph, needsLayout } from '../lib/layout'
import type { FlowDSL, FlowGroup } from '../types'
import { NODE_META } from '../types'

const nodeTypes = { flowNode: FlowNodeCard }

// 画布吸附网格（ComfyUI 风格：16px 对齐）
const SNAP_GRID: [number, number] = [16, 16]

/** 撤销栈容量（超过则丢弃最旧状态） */
const HISTORY_LIMIT = 60

/* ---------- C5 分组常量 ---------- */
/** 分组矩形留白：顶部留给标题条 + 间距，其余三边 14px */
const GROUP_PAD = { top: 34, right: 14, bottom: 14, left: 14 }
/** 标题条高度（折叠后分组只剩标题条） */
const GROUP_HEADER_H = 24
/** 分组可选色板 */
const GROUP_COLORS = ['#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#ec4899', '#8b5cf6', '#14b8a6', '#f97316']

export type AlignKind = 'left' | 'right' | 'top' | 'bottom' | 'centerH' | 'centerV'

/** 分组包围盒（flow 坐标，含留白）；成员节点缺失时返回 null */
function groupRect(g: FlowGroup, nodes: Node[]): { x: number; y: number; w: number; h: number } | null {
  const members = nodes.filter((n) => g.node_ids.includes(n.id))
  if (!members.length) return null
  let minX = Infinity
  let minY = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  for (const n of members) {
    const s = NODE_SIZE[(n.data as RFNodeData)?.nodeType] ?? { w: 200, h: 96 }
    minX = Math.min(minX, n.position.x)
    minY = Math.min(minY, n.position.y)
    maxX = Math.max(maxX, n.position.x + s.w)
    maxY = Math.max(maxY, n.position.y + s.h)
  }
  return {
    x: minX - GROUP_PAD.left,
    y: minY - GROUP_PAD.top,
    w: maxX - minX + GROUP_PAD.left + GROUP_PAD.right,
    h: maxY - minY + GROUP_PAD.top + GROUP_PAD.bottom,
  }
}

/** 按分组折叠状态同步节点的 hidden 标志（折叠分组 → 成员节点与相连连线隐藏） */
function applyVisibility(gs: FlowGroup[], ns: Node[], es: Edge[]) {
  const collapsed = new Set(gs.filter((g) => g.collapsed).flatMap((g) => g.node_ids))
  if (!collapsed.size) {
    if (!ns.some((n) => n.hidden) && !es.some((e) => e.hidden)) return { nodes: ns, edges: es }
    return {
      nodes: ns.map((n) => (n.hidden ? { ...n, hidden: false } : n)),
      edges: es.map((e) => (e.hidden ? { ...e, hidden: false } : e)),
    }
  }
  return {
    nodes: ns.map((n) => (collapsed.has(n.id) ? { ...n, hidden: true } : n.hidden ? { ...n, hidden: false } : n)),
    edges: es.map((e) =>
      collapsed.has(e.source) || collapsed.has(e.target)
        ? { ...e, hidden: true }
        : e.hidden
          ? { ...e, hidden: false }
          : e
    ),
  }
}

interface Props {
  dsl: FlowDSL | null
  onChange: (dsl: FlowDSL) => void
  onValidationError?: (msg: string) => void
  /** 父组件每次应用自动布局时 +1（打开流程/JSON 应用），触发一次「按实际节点尺寸自愈」 */
  layoutEpoch?: number
  /** 字段字典：字段名 → 中文备注（问题9：画布属性面板可见） */
  fieldNotes?: Record<string, string>
  onOpenFieldNotes?: () => void
  /** 数据源列表：用于节点卡片显示数据源名称（不泄漏 #5 内部 ID） */
  datasources?: { id: number; name: string }[]
  /** 流程 id：用于视口记忆（localStorage 按流程恢复上次缩放位置） */
  flowId?: number
}

type Snapshot = { nodes: Node[]; edges: Edge[]; groups: FlowGroup[] }

/** 节点右键菜单 */
type CtxMenu = { x: number; y: number; nodeId: string } | null

const VIEWPORT_KEY = (flowId: number) => `datasail:viewport:${flowId}`

export default function FlowCanvas({
  dsl,
  onChange,
  onValidationError,
  layoutEpoch = 0,
  fieldNotes,
  onOpenFieldNotes,
  datasources,
  flowId,
}: Props) {
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([])
  const [selected, setSelected] = useState<{ kind: 'node' | 'edge' | 'group'; id: string } | null>(null)
  const [paletteOpen, setPaletteOpen] = useState(true)
  const [panelOpen, setPanelOpen] = useState(true)
  const [minimapOn, setMinimapOn] = useState(true)
  const [ctxMenu, setCtxMenu] = useState<CtxMenu>(null)
  const { getZoom, setCenter, setViewport, zoomIn, zoomOut, fitView, flowToScreenPosition } = useReactFlow()
  const viewport = useViewport()

  // 最新 nodes/edges 的 ref：事件处理器（如快速连点节点库）总能拿到最新值
  const nodesRef = useRef(nodes)
  nodesRef.current = nodes
  const edgesRef = useRef(edges)
  edgesRef.current = edges
  const dslRef = useRef(dsl)
  dslRef.current = dsl

  /* ---------- C5 分组状态 ---------- */
  const [groups, setGroups] = useState<FlowGroup[]>([])
  const groupsRef = useRef<FlowGroup[]>([])
  groupsRef.current = groups
  /** 创建/编辑分组弹窗：null 关闭；create 用当前多选；edit 指定分组 */
  const [groupModal, setGroupModal] = useState<null | { mode: 'create' } | { mode: 'edit'; groupId: string }>(null)
  const [groupLabel, setGroupLabel] = useState('')
  const [groupColor, setGroupColor] = useState(GROUP_COLORS[0])

  // 拖拽守卫：拖拽中/刚拖完不自动整理，避免与用户手动摆放打架
  const draggingRef = useRef(false)
  const lastDragEndRef = useRef(0)
  /** C5 组拖动偏移同步：记录拖动开始时所有节点位置（flow 坐标） */
  const dragStartRef = useRef<Record<string, { x: number; y: number }> | null>(null)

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

  // 外部 DSL -> 画布（仅响应「外部」变更：若传入 DSL 与当前画布内容一致，说明是
  // 本组件 emit 经父组件回传的，跳过重建——否则每次编辑都重建节点对象，丢失
  // React Flow 的 selected 选中标志，Ctrl+C/V/D 与框选多选会失效）
  const syncDsRef = useRef<unknown>(null)
  useEffect(() => {
    if (!dsl) return
    const mine = rfToDsl(nodesRef.current, edgesRef.current)
    const same =
      JSON.stringify(dsl.nodes) === JSON.stringify(mine.nodes) &&
      JSON.stringify(dsl.edges) === JSON.stringify(mine.edges)
    const gSame = JSON.stringify(dsl.groups ?? []) === JSON.stringify(groupsRef.current)
    const dsChanged = syncDsRef.current !== datasources
    if (same && !dsChanged && gSame) return
    syncDsRef.current = datasources
    const { nodes: n, edges: e } = dslToRf(dsl, datasources)
    groupsRef.current = dsl.groups ?? []
    setNodes(n)
    setEdges(e)
    setGroups(dsl.groups ?? [])
  }, [dsl, setNodes, setEdges, datasources])

  /** C5：分组变化 → 更新状态 + 随 DSL 持久化（emit 的升级版，groups 显式传入） */
  const commit = useCallback(
    (ns: Node[], es: Edge[], gs: FlowGroup[]) => {
      groupsRef.current = gs
      setGroups(gs)
      onChange({ ...rfToDsl(ns, es), groups: gs })
    },
    [onChange]
  )

  const emit = useCallback(
    (ns: Node[], es: Edge[]) => {
      onChange({ ...rfToDsl(ns, es), groups: groupsRef.current })
    },
    [onChange]
  )

  /* ---------- 视口记忆：按流程存 localStorage，再次打开恢复上次缩放位置 ---------- */
  const viewportAppliedRef = useRef(false)
  useEffect(() => {
    if (!dsl || !flowId || viewportAppliedRef.current) return
    viewportAppliedRef.current = true
    const t = setTimeout(() => {
      try {
        const raw = localStorage.getItem(VIEWPORT_KEY(flowId))
        if (raw) {
          const v = JSON.parse(raw)
          if (typeof v.x === 'number' && typeof v.y === 'number' && typeof v.zoom === 'number') {
            setViewport({ x: v.x, y: v.y, zoom: v.zoom })
            return
          }
        }
      } catch {
        /* 损坏的缓存直接忽略 */
      }
      // 无记忆：定位「开始」节点（长流程打开不再蚂蚁字），没有开始节点才整体 fitView
      const start = nodesRef.current.find((n) => (n.data as RFNodeData)?.nodeType === 'start')
      if (start) {
        setCenter(start.position.x + 95, start.position.y + 40, { zoom: 1, duration: 250 })
      } else {
        fitView({ minZoom: 0.5, maxZoom: 1.25, duration: 250 })
      }
    }, 80)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [flowId, dsl])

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
    undoRef.current.push({ nodes: nodesRef.current, edges: edgesRef.current, groups: groupsRef.current })
    if (undoRef.current.length > HISTORY_LIMIT) undoRef.current.shift()
    redoRef.current = []
    setHistVersion((v) => v + 1)
  }, [])

  const undo = useCallback(() => {
    const prev = undoRef.current.pop()
    if (!prev) return
    redoRef.current.push({ nodes: nodesRef.current, edges: edgesRef.current, groups: groupsRef.current })
    groupsRef.current = prev.groups
    setGroups(prev.groups)
    setNodes(prev.nodes)
    setEdges(prev.edges)
    emit(prev.nodes, prev.edges)
    setHistVersion((v) => v + 1)
  }, [setNodes, setEdges, emit])

  const redo = useCallback(() => {
    const next = redoRef.current.pop()
    if (!next) return
    undoRef.current.push({ nodes: nodesRef.current, edges: edgesRef.current, groups: groupsRef.current })
    groupsRef.current = next.groups
    setGroups(next.groups)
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

  // 拖动开始：先把当前位置入撤销栈（Undo 可回到拖动前位置）；
  // 记录全量节点起始位置供分组偏移同步（onNodeDragStart 的 nodes 参数只含被拖/选中节点，不能用）
  const onNodeDragStart = useCallback(
    (_e: unknown, _node: Node) => {
      draggingRef.current = true
      dragStartRef.current = Object.fromEntries(
        nodesRef.current.map((n) => [n.id, { x: n.position.x, y: n.position.y }])
      )
      pushHistory()
    },
    [pushHistory]
  )

  // C5 组内整体平移：被拖节点属于某分组时，拖动期间把其余成员按同一偏移同步移动
  const onNodeDrag = useCallback(
    (_e: unknown, node: Node) => {
      const start = dragStartRef.current
      if (!start?.[node.id]) return
      const g = groupsRef.current.find((x) => x.node_ids.includes(node.id))
      if (!g) return // 不在分组内：React Flow 原生拖动
      const delta = { x: node.position.x - start[node.id].x, y: node.position.y - start[node.id].y }
      if (!delta.x && !delta.y) return
      const memberIds = new Set(g.node_ids)
      const snap = (v: number) => Math.round(v / 16) * 16
      setNodes((ns) =>
        ns.map((n) => {
          const p = memberIds.has(n.id) ? start[n.id] : undefined
          return p ? { ...n, position: { x: snap(p.x + delta.x), y: snap(p.y + delta.y) } } : n
        })
      )
    },
    [setNodes]
  )

  const onNodeDragStop = useCallback(
    (_e: unknown, node: Node) => {
      draggingRef.current = false
      lastDragEndRef.current = Date.now()
      const start = dragStartRef.current
      // 被拖节点本身：取 React Flow 最终位置（已吸附网格）
      let ns = nodesRef.current.map((n) => (n.id === node.id ? { ...n, position: node.position } : n))
      // 分组成员：按起始位置 + 最终偏移补齐（不依赖渲染时序）
      if (start?.[node.id]) {
        const g = groupsRef.current.find((x) => x.node_ids.includes(node.id))
        if (g) {
          const delta = { x: node.position.x - start[node.id].x, y: node.position.y - start[node.id].y }
          if (delta.x || delta.y) {
            const memberIds = new Set(g.node_ids)
            const snap = (v: number) => Math.round(v / 16) * 16
            ns = ns.map((n) => {
              const p = memberIds.has(n.id) ? start[n.id] : undefined
              return p ? { ...n, position: { x: snap(p.x + delta.x), y: snap(p.y + delta.y) } } : n
            })
          }
        }
      }
      dragStartRef.current = null
      commit(ns, edgesRef.current, groupsRef.current)
    },
    [commit]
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
    // 批量删除：框选/点击选中的节点与连线（node.selected / edge.selected），
    // 兼容面板单选的 selected 状态（点击时二者同步）
    const selNodeIds = new Set(nodes.filter((n) => n.selected).map((n) => n.id))
    const selEdgeIds = new Set(edges.filter((e) => e.selected).map((e) => e.id))
    if (selected?.kind === 'node') selNodeIds.add(selected.id)
    if (selected?.kind === 'edge') selEdgeIds.add(selected.id)
    if (selNodeIds.size === 0 && selEdgeIds.size === 0) return
    pushHistory()
    const next = nodes.filter((n) => !selNodeIds.has(n.id))
    const nextEdges = edges.filter(
      (e) => !selEdgeIds.has(e.id) && !selNodeIds.has(e.source) && !selNodeIds.has(e.target)
    )
    // C5：分组同步剪枝——被删节点移出分组，空分组自动移除
    const nextGroups = groupsRef.current
      .map((g) => ({ ...g, node_ids: g.node_ids.filter((id) => !selNodeIds.has(id)) }))
      .filter((g) => g.node_ids.length > 0)
    setNodes(next)
    setEdges(nextEdges)
    commit(next, nextEdges, nextGroups)
    setSelected(null)
  }, [selected, setNodes, setEdges, nodes, edges, pushHistory, commit])

  /* ---------- 复制 / 粘贴 / 快速复制（Ctrl/Cmd+C / V / D，框选多选后批量操作） ---------- */
  const clipboardRef = useRef<{ nodes: Node[]; edges: Edge[] } | null>(null)

  const copySelection = useCallback(() => {
    const ns = nodes.filter((n) => n.selected)
    const es = edges.filter((e) => e.selected)
    if (!ns.length && !es.length) return false
    clipboardRef.current = { nodes: ns, edges: es }
    const payload = JSON.stringify({
      app: 'datasail',
      version: 1,
      nodes: ns.map((n) => ({ ...n, selected: false })),
      edges: es.map((e) => ({ ...e, selected: false })),
    })
    try {
      navigator.clipboard?.writeText(payload).catch(() => {
        /* 剪贴板不可用（如部分 WebView）时仅保留内部缓冲 */
      })
    } catch {
      /* 同上 */
    }
    if (onValidationError) onValidationError(`已复制 ${ns.length} 个节点${es.length ? `、${es.length} 条连线` : ''}`)
    return true
  }, [nodes, edges, onValidationError])

  const pasteNodes = useCallback(
    (payload?: string) => {
      let parsed: { app?: string; nodes?: Node[]; edges?: Edge[] } | null = null
      if (payload) {
        try {
          parsed = JSON.parse(payload) as { app?: string; nodes?: Node[]; edges?: Edge[] }
          if (parsed.app !== 'datasail' || !Array.isArray(parsed.nodes)) parsed = null
        } catch {
          parsed = null
        }
      }
      if (!parsed && clipboardRef.current) parsed = { nodes: clipboardRef.current.nodes, edges: clipboardRef.current.edges }
      if (!parsed?.nodes?.length) {
        if (onValidationError) onValidationError('剪贴板中没有可粘贴的节点（先 Ctrl+C 复制）')
        return
      }
      pushHistory()
      const idMap = new Map<string, string>()
      const remap = (id: string) => {
        if (!idMap.has(id)) idMap.set(id, newId())
        return idMap.get(id)!
      }
      const newNodes: Node[] = parsed.nodes.map((n) => ({
        ...n,
        id: remap(n.id),
        position: { x: (n.position?.x ?? 0) + 32, y: (n.position?.y ?? 0) + 32 },
        selected: false,
      }))
      const newEdges: Edge[] = (parsed.edges ?? []).map((e) => ({
        ...e,
        id: newId('e'),
        source: remap(e.source),
        target: remap(e.target),
        selected: false,
      }))
      const next = [...nodes, ...newNodes]
      const nextEdges = [...edges, ...newEdges]
      setNodes(next)
      setEdges(nextEdges)
      emit(next, nextEdges)
      setSelected({ kind: 'node', id: newNodes[0].id })
      if (onValidationError) onValidationError(`已粘贴 ${newNodes.length} 个节点${newEdges.length ? `、${newEdges.length} 条连线` : ''}`)
    },
    [nodes, edges, setNodes, setEdges, emit, pushHistory, onValidationError]
  )

  const duplicateSelection = useCallback(() => {
    if (copySelection()) pasteNodes()
  }, [copySelection, pasteNodes])

  // 快捷键：Ctrl/Cmd+C 复制、Ctrl/Cmd+V 粘贴、Ctrl/Cmd+D 快速复制（输入框内不劫持）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      const tag = t?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || t?.isContentEditable) return
      const mod = e.metaKey || e.ctrlKey
      if (!mod) return
      const k = e.key.toLowerCase()
      if (k === 'c') {
        e.preventDefault()
        copySelection()
      } else if (k === 'v') {
        e.preventDefault()
        if (clipboardRef.current) pasteNodes()
        else {
          navigator.clipboard
            ?.readText()
            .then((t2) => pasteNodes(t2))
            .catch(() => pasteNodes())
        }
      } else if (k === 'd') {
        e.preventDefault()
        duplicateSelection()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [copySelection, pasteNodes, duplicateSelection])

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

  /* ---------- 节点右键菜单：复制 / 删除 / 断开全部连线 ---------- */
  const onNodeContextMenu = useCallback((e: React.MouseEvent, node: Node) => {
    e.preventDefault()
    e.stopPropagation()
    setSelected({ kind: 'node', id: node.id })
    setCtxMenu({ x: e.clientX, y: e.clientY, nodeId: node.id })
  }, [])

  const duplicateNode = useCallback(
    (nodeId: string) => {
      const src = nodesRef.current.find((n) => n.id === nodeId)
      if (!src) return
      pushHistory()
      const data = src.data as RFNodeData
      const copy: Node = {
        ...src,
        id: newId(),
        position: { x: src.position.x + 40, y: src.position.y + 40 },
        selected: false,
        data: { ...data, label: `${data.label} 副本` },
      }
      const next = [...nodesRef.current, copy]
      setNodes(next)
      emit(next, edgesRef.current)
      setSelected({ kind: 'node', id: copy.id })
      setCtxMenu(null)
    },
    [pushHistory, setNodes, emit]
  )

  const disconnectNode = useCallback(
    (nodeId: string) => {
      pushHistory()
      const next = edgesRef.current.filter((e) => e.source !== nodeId && e.target !== nodeId)
      setEdges(next)
      emit(nodesRef.current, next)
      setCtxMenu(null)
    },
    [pushHistory, setEdges, emit]
  )

  /* ================= C5 节点分组：创建 / 重命名 / 着色 / 删除 / 折叠 / 对齐 / 组内自动布局 ================= */

  const createGroup = useCallback(
    (label: string, color: string) => {
      const members = nodesRef.current.filter((n) => n.selected)
      if (!members.length) {
        if (onValidationError) onValidationError('请先框选/多选节点，再创建分组')
        return false
      }
      pushHistory()
      const g: FlowGroup = {
        id: newId('g'),
        label: label.trim() || '分组',
        color,
        node_ids: members.map((n) => n.id),
      }
      commit(nodesRef.current, edgesRef.current, [...groupsRef.current, g])
      if (onValidationError) onValidationError(`已创建分组「${g.label}」（${g.node_ids.length} 个节点）`)
      return true
    },
    [pushHistory, commit, onValidationError]
  )

  const updateGroup = useCallback(
    (gid: string, patch: Partial<Pick<FlowGroup, 'label' | 'color'>>) => {
      const g = groupsRef.current.find((x) => x.id === gid)
      if (!g) return
      pushHistory()
      const nextGroups = groupsRef.current.map((x) => (x.id === gid ? { ...x, ...patch } : x))
      commit(nodesRef.current, edgesRef.current, nextGroups)
    },
    [pushHistory, commit]
  )

  const deleteGroup = useCallback(
    (gid: string) => {
      pushHistory()
      const nextGroups = groupsRef.current.filter((x) => x.id !== gid)
      commit(nodesRef.current, edgesRef.current, nextGroups)
      setSelected((s) => (s?.kind === 'group' && s.id === gid ? null : s))
    },
    [pushHistory, commit]
  )

  const toggleCollapse = useCallback(
    (gid: string) => {
      const g = groupsRef.current.find((x) => x.id === gid)
      if (!g) return
      pushHistory()
      const nextGroups = groupsRef.current.map((x) => (x.id === gid ? { ...x, collapsed: !x.collapsed } : x))
      const { nodes: ns, edges: es } = applyVisibility(nextGroups, nodesRef.current, edgesRef.current)
      setNodes(ns)
      setEdges(es)
      commit(ns, es, nextGroups)
    },
    [pushHistory, commit, setNodes, setEdges]
  )

  /** 对齐：左/右/顶/底/水平居中/垂直居中（作用于多选节点；选中分组时作用于组内成员） */
  const alignSelection = useCallback(
    (align: AlignKind) => {
      let targets = nodesRef.current.filter((n) => n.selected)
      if (!targets.length && selected?.kind === 'group') {
        const g = groupsRef.current.find((x) => x.id === selected.id)
        if (g) targets = nodesRef.current.filter((n) => g.node_ids.includes(n.id))
      }
      if (targets.length < 2) {
        if (onValidationError) onValidationError('对齐需要至少选中 2 个节点（或先点击分组标题选中分组）')
        return
      }
      pushHistory()
      const sizeOf = (n: Node) => NODE_SIZE[(n.data as RFNodeData)?.nodeType] ?? { w: 200, h: 96 }
      const minX = Math.min(...targets.map((n) => n.position.x))
      const minY = Math.min(...targets.map((n) => n.position.y))
      const maxX = Math.max(...targets.map((n) => n.position.x + sizeOf(n).w))
      const maxY = Math.max(...targets.map((n) => n.position.y + sizeOf(n).h))
      const targetIds = new Set(targets.map((n) => n.id))
      const snap = (v: number) => Math.round(v / 16) * 16
      const next = nodesRef.current.map((n) => {
        if (!targetIds.has(n.id)) return n
        const size = sizeOf(n)
        let { x, y } = n.position
        switch (align) {
          case 'left':
            x = minX
            break
          case 'right':
            x = maxX - size.w
            break
          case 'top':
            y = minY
            break
          case 'bottom':
            y = maxY - size.h
            break
          case 'centerH':
            x = minX + (maxX - minX - size.w) / 2
            break
          case 'centerV':
            y = minY + (maxY - minY - size.h) / 2
            break
        }
        return { ...n, position: { x: snap(x), y: snap(y) } }
      })
      commit(next, edgesRef.current, groupsRef.current)
    },
    [pushHistory, commit, selected, onValidationError]
  )

  /** 组内自动布局：复用 lib/layout.ts 对子图重排（选中分组 → 组内成员；否则多选节点） */
  const layoutSelection = useCallback(() => {
    let memberIds: string[] = []
    if (selected?.kind === 'group') {
      memberIds = groupsRef.current.find((g) => g.id === selected.id)?.node_ids ?? []
    } else {
      memberIds = nodesRef.current.filter((n) => n.selected).map((n) => n.id)
    }
    if (memberIds.length < 2) {
      if (onValidationError) onValidationError('请先框选至少 2 个节点，或点击分组标题选中分组')
      return
    }
    pushHistory()
    const dsl = rfToDsl(nodesRef.current, edgesRef.current)
    const pos = layoutSubgraph(dsl, memberIds)
    const next = nodesRef.current.map((n) => (pos[n.id] ? { ...n, position: pos[n.id] } : n))
    commit(next, edgesRef.current, groupsRef.current)
    if (onValidationError) onValidationError(`已自动整理 ${memberIds.length} 个节点`)
  }, [pushHistory, commit, selected, onValidationError])

  /** 打开创建/编辑分组弹窗（有 g → 编辑；无 → 创建） */
  const openGroupModal = useCallback((g?: FlowGroup) => {
    setGroupLabel(g?.label ?? '')
    setGroupColor(g?.color ?? GROUP_COLORS[0])
    setGroupModal(g ? { mode: 'edit', groupId: g.id } : { mode: 'create' })
  }, [])

  /** 弹窗确认：创建 or 保存编辑 */
  const confirmGroupModal = useCallback(() => {
    if (!groupModal) return
    if (groupModal.mode === 'create') createGroup(groupLabel, groupColor)
    else updateGroup(groupModal.groupId, { label: groupLabel, color: groupColor })
    setGroupModal(null)
  }, [groupModal, groupLabel, groupColor, createGroup, updateGroup])

  // 关闭右键菜单：点击任意处 / 滚动画布
  useEffect(() => {
    const close = () => setCtxMenu(null)
    window.addEventListener('click', close)
    window.addEventListener('scroll', close, true)
    return () => {
      window.removeEventListener('click', close)
      window.removeEventListener('scroll', close, true)
    }
  }, [])

  /* ---------- 试运行中间输出联动：点击某项 → 高亮画布对应节点并居中 ---------- */
  useEffect(() => {
    const onFocusNode = (e: Event) => {
      const id = (e as CustomEvent).detail as string
      if (!id) return
      setSelected({ kind: 'node', id })
      // 同步 React Flow 选中态（节点卡片出现高亮边框，属性面板联动）
      setNodes((ns) => ns.map((n) => ({ ...n, selected: n.id === id })))
      const n = nodesRef.current.find((x) => x.id === id)
      if (n) setCenter(n.position.x + 95, n.position.y + 40, { zoom: Math.max(getZoom() || 1, 0.9), duration: 400 })
    }
    window.addEventListener('datasail:focus-node', onFocusNode)
    return () => window.removeEventListener('datasail:focus-node', onFocusNode)
  }, [setCenter, getZoom, setNodes])

  /* ---------- 视口记忆：停止拖动/缩放后保存位置（onMoveEnd 里读实时 viewport） ---------- */
  const saveViewport = useCallback(
    (vp: { x: number; y: number; zoom: number }) => {
      if (!flowId) return
      try {
        localStorage.setItem(VIEWPORT_KEY(flowId), JSON.stringify(vp))
      } catch {
        /* ignore */
      }
    },
    [flowId]
  )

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
    const onCopy = () => copySelection()
    const onPaste = () => pasteNodes()
    const onCreateGroup = () => {
      const members = nodesRef.current.filter((n) => n.selected)
      if (!members.length) {
        if (onValidationError) onValidationError('请先框选/多选节点，再创建分组')
        return
      }
      setGroupLabel('')
      setGroupColor(GROUP_COLORS[0])
      setGroupModal({ mode: 'create' })
    }
    const onAlign = (e: Event) => alignSelection((e as CustomEvent).detail as AlignKind)
    const onLayoutSelection = () => layoutSelection()
    const onTogglePalette = () => setPaletteOpen((v) => !v)
    const onTogglePanel = () => setPanelOpen((v) => !v)
    const onToggleMinimap = () => setMinimapOn((v) => !v)
    window.addEventListener('datasail:undo', onUndo)
    window.addEventListener('datasail:redo', onRedo)
    window.addEventListener('datasail:auto-layout', onAutoLayout)
    window.addEventListener('datasail:delete-selected', onDeleteSelected)
    window.addEventListener('datasail:copy', onCopy)
    window.addEventListener('datasail:paste', onPaste)
    window.addEventListener('datasail:create-group', onCreateGroup)
    window.addEventListener('datasail:align', onAlign)
    window.addEventListener('datasail:layout-selection', onLayoutSelection)
    window.addEventListener('datasail:toggle-palette', onTogglePalette)
    window.addEventListener('datasail:toggle-panel', onTogglePanel)
    window.addEventListener('datasail:toggle-minimap', onToggleMinimap)
    return () => {
      window.removeEventListener('datasail:undo', onUndo)
      window.removeEventListener('datasail:redo', onRedo)
      window.removeEventListener('datasail:auto-layout', onAutoLayout)
      window.removeEventListener('datasail:delete-selected', onDeleteSelected)
      window.removeEventListener('datasail:copy', onCopy)
      window.removeEventListener('datasail:paste', onPaste)
      window.removeEventListener('datasail:create-group', onCreateGroup)
      window.removeEventListener('datasail:align', onAlign)
      window.removeEventListener('datasail:layout-selection', onLayoutSelection)
      window.removeEventListener('datasail:toggle-palette', onTogglePalette)
      window.removeEventListener('datasail:toggle-panel', onTogglePanel)
      window.removeEventListener('datasail:toggle-minimap', onToggleMinimap)
    }
  }, [undo, redo, onChange, onValidationError, deleteSelected, copySelection, pasteNodes, alignSelection, layoutSelection])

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
      <div className="relative min-w-0 flex-1" onClick={onPaneClick}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onConnect={onConnect}
          isValidConnection={isValidConnection}
          onNodeClick={onNodeClick}
          onEdgeClick={onEdgeClick}
          onNodeContextMenu={onNodeContextMenu}
          onNodeDragStart={onNodeDragStart}
          onNodeDrag={onNodeDrag}
          onNodeDragStop={onNodeDragStop}
          onMoveEnd={(_e, vp) => saveViewport(vp)}
          nodeTypes={nodeTypes}
          snapToGrid
          snapGrid={SNAP_GRID}
          fitView
          fitViewOptions={{ minZoom: 0.5, maxZoom: 1.5, padding: 0.1 }}
          minZoom={0.1}
          maxZoom={2.5}
          /* 手势（问题2）：触控板双指滚动 = 平移（跟手）、捏合 = 缩放；鼠标点击拖动 = 平移、Ctrl+滚轮 = 缩放 */
          panOnScroll
          zoomOnPinch
          zoomOnScroll={false}
          /* 多选（Run 12）：左键拖动 = 框选多选，中键/右键拖动 = 平移 */
          selectionOnDrag
          panOnDrag={[1, 2]}
          proOptions={{ hideAttribution: true }}
        >
          <Background gap={16} size={1} color="#2a2a30" />
          {/* 问题10：自定义中文缩放控件（放大 / 缩小 / 适应画布），替代默认英文 Controls */}
          <CustomControls onZoomIn={() => zoomIn()} onZoomOut={() => zoomOut()} onFit={() => fitView({ minZoom: 0.5, maxZoom: 1.5, padding: 0.1 })} />
          {minimapOn && (
            <MiniMap
              pannable
              zoomable
              /* 问题3：点击缩略图 → 画布跳转到对应位置 */
              onClick={(_e, pos) => setCenter(pos.x, pos.y, { zoom: getZoom() || 1, duration: 300 })}
              className="!bg-[#1c1c1f]"
              /* 问题12：小地图节点按类型着色 */
              nodeColor={(n) => NODE_META[(n.data as RFNodeData)?.nodeType]?.color ?? '#3f3f46'}
              nodeStrokeColor="#00000055"
              maskColor="#3b82f622"
              nodeBorderRadius={3}
            />
          )}
        </ReactFlow>

        {/* C5 分组背景矩形（flow 坐标 → 屏幕坐标；z-3 位于节点层之下、画布之上） */}
        {groups.map((g) => {
          const rect = groupRect(g, nodes)
          if (!rect) return null
          const collapsed = !!g.collapsed
          const h = collapsed ? GROUP_HEADER_H : rect.h
          const c = flowToScreenPosition({ x: rect.x, y: rect.y })
          const zoom = viewport.zoom
          const isSel = selected?.kind === 'group' && selected.id === g.id
          return (
            <div
              key={g.id}
              className="absolute rounded-lg"
              style={{ left: c.x, top: c.y, width: rect.w * zoom, height: h * zoom, zIndex: 3, pointerEvents: 'none' }}
            >
              {/* 底色（成员节点可见时填充；折叠后仅标题条） */}
              {!collapsed && (
                <div
                  className="absolute inset-0 rounded-lg"
                  style={{
                    border: `1px solid ${g.color}${isSel ? '' : '66'}`,
                    background: `${g.color}14`,
                    boxShadow: isSel ? `0 0 0 2px ${g.color}33` : undefined,
                  }}
                />
              )}
              {/* 标题条：点击选中分组；折叠 / 重命名改色 / 删除 */}
              <div
                className="absolute left-0 top-0 flex h-6 cursor-pointer items-center gap-1 rounded-t-md px-1.5 text-[11px] font-medium text-white"
                style={{ background: g.color, pointerEvents: 'auto', zIndex: 5 }}
                title={`分组「${g.label}」· ${g.node_ids.length} 个节点 · 点击选中，拖动组内节点整体移动`}
                onClick={(e) => {
                  e.stopPropagation()
                  setSelected({ kind: 'group', id: g.id })
                }}
              >
                <button
                  className="flex h-4 w-4 shrink-0 items-center justify-center rounded hover:bg-white/20"
                  title={collapsed ? '展开分组' : '折叠分组（成员节点隐藏）'}
                  onClick={(e) => {
                    e.stopPropagation()
                    toggleCollapse(g.id)
                  }}
                >
                  <svg width="9" height="9" viewBox="0 0 8 8" fill="none">
                    <path d={collapsed ? 'M1 3l3 3 3-3' : 'M1 5l3-3 3 3'} stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </button>
                <span className="max-w-[150px] truncate">{g.label}</span>
                <span className="shrink-0 text-[9px] opacity-75">{g.node_ids.length}</span>
                <span className="ml-auto flex shrink-0 items-center gap-0.5">
                  <button
                    className="flex h-4 w-4 items-center justify-center rounded hover:bg-white/20"
                    title="重命名 / 改色"
                    onClick={(e) => {
                      e.stopPropagation()
                      openGroupModal(g)
                    }}
                  >
                    <svg width="9" height="9" viewBox="0 0 16 16" fill="none">
                      <path d="M11 2l3 3-8 8-4 1 1-4z" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </button>
                  <button
                    className="flex h-4 w-4 items-center justify-center rounded hover:bg-white/25 hover:text-[#fecaca]"
                    title="删除分组（节点保留）"
                    onClick={(e) => {
                      e.stopPropagation()
                      deleteGroup(g.id)
                    }}
                  >
                    <svg width="9" height="9" viewBox="0 0 16 16" fill="none">
                      <path d="M3 3l10 10M13 3L3 13" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                    </svg>
                  </button>
                </span>
              </div>
            </div>
          )
        })}

        {/* 节点右键菜单（复制 / 删除 / 断开连线） */}
        {ctxMenu && (
          <div
            className="fixed z-50 w-40 overflow-hidden rounded-lg border border-[#333338] bg-[#232327] py-1 shadow-xl"
            style={{ left: Math.min(ctxMenu.x, (window.innerWidth || 1200) - 170), top: Math.min(ctxMenu.y, (window.innerHeight || 800) - 130) }}
            onClick={(e) => e.stopPropagation()}
          >
            <button
              onClick={() => duplicateNode(ctxMenu.nodeId)}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-[#d4d4d8] hover:bg-[#2b2b30]"
            >
              <svg width="11" height="11" viewBox="0 0 16 16" fill="none">
                <path d="M5 5h9v9H5z M2 11V2h9" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
              复制节点
            </button>
            <button
              onClick={() => disconnectNode(ctxMenu.nodeId)}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-[#d4d4d8] hover:bg-[#2b2b30]"
            >
              <svg width="11" height="11" viewBox="0 0 16 16" fill="none">
                <path d="M8 1v6M8 8l4-4M8 8L4 4M8 8l4 4M8 8L4 12" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
              断开全部连线
            </button>
            <div className="my-1 border-t border-[#333338]" />
            <button
              onClick={() => {
                setSelected({ kind: 'node', id: ctxMenu.nodeId })
                deleteSelected()
              }}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-[#f87171] hover:bg-[#ef4444]/10"
            >
              <svg width="11" height="11" viewBox="0 0 16 16" fill="none">
                <path d="M2 4h12 M6 4V2h4v2 M4 4l1 10h6l1-10" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
              删除节点
            </button>
          </div>
        )}

        {/* 空画布引导（问题7：0 节点时中央提示 + 模板入口） */}
        {dsl && nodeCount === 0 && (
          <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
            <div className="pointer-events-auto mx-6 max-w-sm rounded-xl border border-[#333338] bg-[#1c1c1f]/95 p-6 text-center shadow-2xl backdrop-blur">
              <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-full border border-[#3b82f6]/30 bg-[#3b82f6]/10">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
                  <path d="M4 17 L10 7 L15 13 L20 5" stroke="#60a5fa" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </div>
              <div className="text-sm font-semibold text-[#e4e4e7]">从左侧节点库开始你的第一条数据流</div>
              <div className="mt-1.5 text-xs leading-relaxed text-[#6f6f78]">
                点击或拖入「数据查询」连接外部数据库；也可以先用「常量数据」快速试跑，不用建数据源。
              </div>
              <div className="mt-4 flex justify-center gap-2">
                <button
                  onClick={() => window.dispatchEvent(new CustomEvent('datasail:apply-template', { detail: 'query-filter-output' }))}
                  className="rounded-md bg-[#3b82f6] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#2563eb]"
                >
                  从模板创建：查询 → 过滤 → 输出
                </button>
                <button
                  onClick={() => window.dispatchEvent(new CustomEvent('datasail:apply-template', { detail: 'constant-output' }))}
                  className="rounded-md border border-[#333338] bg-[#232327] px-3 py-1.5 text-xs text-[#d4d4d8] hover:bg-[#2b2b30]"
                >
                  常量数据演示
                </button>
              </div>
            </div>
          </div>
        )}

        {/* 画布悬浮信息（只保留节点/连线计数与多选/复制提示） */}
        <div className="pointer-events-none absolute right-3 top-3 z-10 rounded-md border border-[#333338] bg-[#1c1c1f]/90 px-2.5 py-1.5 text-[10px] text-[#a1a1aa] shadow-lg backdrop-blur">
          {nodeCount} 节点 · {edgeCount} 连线 · 左键框选多选 · Ctrl+C/V/D 复制粘贴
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

      {/* C5 创建/编辑分组弹窗（命名 + 选色） */}
      {groupModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50" onClick={() => setGroupModal(null)}>
          <div className="w-80 rounded-xl border border-[#333338] bg-[#232327] p-4 shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="mb-3 text-sm font-semibold text-[#e4e4e7]">
              {groupModal.mode === 'create' ? '创建分组' : '编辑分组'}
            </div>
            <input
              autoFocus
              className="input w-full text-sm"
              placeholder="分组名称（如：数据准备）"
              value={groupLabel}
              onChange={(e) => setGroupLabel(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') confirmGroupModal()
                if (e.key === 'Escape') setGroupModal(null)
              }}
            />
            <div className="mt-3 flex items-center gap-1.5">
              {GROUP_COLORS.map((c) => (
                <button
                  key={c}
                  className={`h-6 w-6 rounded-md transition-transform ${groupColor === c ? 'scale-110 ring-2 ring-white/70' : 'hover:scale-105'}`}
                  style={{ background: c }}
                  title={c}
                  onClick={() => setGroupColor(c)}
                />
              ))}
            </div>
            {groupModal.mode === 'create' && (
              <div className="mt-2 text-[11px] leading-relaxed text-[#6f6f78]">
                将当前框选/多选的 {nodes.filter((n) => n.selected).length} 个节点放入该分组；组内拖动任意节点会整体移动。
              </div>
            )}
            <div className="mt-4 flex justify-end gap-2">
              <button className="btn px-3 py-1.5 text-xs" onClick={() => setGroupModal(null)}>
                取消
              </button>
              <button
                className="rounded-md bg-[#3b82f6] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#2563eb]"
                onClick={confirmGroupModal}
              >
                {groupModal.mode === 'create' ? '创建' : '保存'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

/* ============ 自定义中文缩放控件（替代默认英文 Controls） ============ */
function CustomControls({ onZoomIn, onZoomOut, onFit }: { onZoomIn: () => void; onZoomOut: () => void; onFit: () => void }) {
  const btn =
    'flex h-7 w-7 items-center justify-center text-[#a1a1aa] transition-colors hover:bg-[#2b2b30] hover:text-[#e4e4e7]'
  return (
    <div className="absolute bottom-3 left-3 z-10 flex flex-col overflow-hidden rounded-lg border border-[#333338] bg-[#1c1c1f]/90 shadow-lg backdrop-blur">
      <button className={btn} onClick={onZoomIn} title="放大（Ctrl+滚轮）">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
          <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      </button>
      <div className="h-px bg-[#333338]" />
      <button className={btn} onClick={onZoomOut} title="缩小（Ctrl+滚轮）">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
          <path d="M3 8h10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      </button>
      <div className="h-px bg-[#333338]" />
      <button className={btn} onClick={onFit} title="适应画布">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
          <path d="M2 6V2h4 M14 6V2h-4 M2 10v4h4 M14 10v4h-4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
      </button>
    </div>
  )
}
