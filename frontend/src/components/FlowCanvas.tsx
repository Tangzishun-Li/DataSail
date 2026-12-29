import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties } from 'react'
import {
  ReactFlow,
  Background,
  BackgroundVariant,
  MiniMap,
  useEdgesState,
  useNodesState,
  useReactFlow,
  useStore,
  useViewport,
  ViewportPortal,
} from '@xyflow/react'
import type { Connection, Edge, Node, NodeProps, Viewport } from '@xyflow/react'
import FlowNodeCard, { nodeAccent } from './FlowNodeCard'
import ConvertNodeMenu from './ConvertNodeMenu'
import { FlowNodeActionsContext } from './flowNodeActions'
import type { FlowNodeActions } from './flowNodeActions'
import { CustomControls, HoverPreview, NodeSearchBar, ShortcutTable } from './FlowCanvasOverlays'
import { capsuleClass } from './EmptyState'
import NodePalette from './NodePalette'
import PropertyPanel from './PropertyPanel'
import { useMediaQuery } from '../lib/mobile'
import { resultFullscreenActive } from './ResultFullscreen'
import { conditionEdgeProps, convertNodeConfig, convertNodeLabel, dslToRf, newId, rfToDsl } from '../lib/dsl'
import { PALETTE_STEP_MIME, paletteNodeData } from '../lib/paletteSteps'
import type { RFNodeData } from '../lib/dsl'
import { NODE_SIZE, applyLayout, layoutSubgraph, needsLayout } from '../lib/layout'
import {
  getCanvasBackground,
  getCanvasZoom,
  getControlsAutoCollapse,
  getMagneticGuide,
  getMinimapPos as getMinimapPosPref,
  setMinimapPos as setMinimapPosPref,
} from '../lib/prefs'
import type { CanvasBackgroundPref } from '../lib/prefs'
import type { DebugResult, FlowDSL, FlowGroup } from '../types'
import { NODE_META, NOTE_COLORS } from '../types'
import type { NodeType } from '../types'
import { bumpNodeUsage } from '../lib/nodeUsage'
import { nodeSearchActive } from '../lib/shortcuts'

// M4：nodeTypes 在组件内 useMemo 构建（需向 FlowNodeCard 注入 onToggleCollapse 回调），
// 不再用模块级常量。

/* ---------- F2：节点搜索浮层开启标志 ----------
 * FlowEditorPage 的页面级快捷键（Ctrl+S 保存等）在搜索开启期间让位：
 * 搜索浮层内焦点在 INPUT 上时画布级快捷键本就让位（INPUT 守卫），
 * 但页面级 Ctrl+S 无目标守卫，需显式检查本标志。 */
export { nodeSearchActive }

/* ---------- Run33-D：画布左右面板开合动画 ----------
 * 三态机 open → closing → closed：
 *  - open：面板挂载，宽度 ds-side-open（240/300px），内容 ds-fade-in 淡入；
 *  - closing：点击折叠后面板保持挂载 SIDE_PANEL_DUR_MS，宽度过渡到 28px +
 *    内容 ds-fade-out 淡出，结束后切 closed 卸载面板、换 w-7 纵向页签；
 *  - closed：仅纵向页签（w-7=28px），点击展开回到 open。
 * prefers-reduced-motion：close() 直切 closed（跳过 closing，无动画 class）。
 * 时长与 index.css .ds-side 的 width transition 保持一致。 */
const SIDE_PANEL_DUR_MS = 180

type SidePhase = 'open' | 'closing' | 'closed'

function useSidePanel(initial: boolean) {
  const [phase, setPhase] = useState<SidePhase>(initial ? 'open' : 'closed')
  const phaseRef = useRef(phase)
  phaseRef.current = phase
  const timerRef = useRef<number | null>(null)
  useEffect(
    () => () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current)
    },
    [],
  )
  const open = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current)
      timerRef.current = null
    }
    setPhase('open')
  }, [])
  const close = useCallback(() => {
    if (phaseRef.current !== 'open') return
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      setPhase('closed')
      return
    }
    setPhase('closing')
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null
      setPhase('closed')
    }, SIDE_PANEL_DUR_MS)
  }, [])
  const toggle = useCallback(() => {
    if (phaseRef.current === 'open') close()
    else open()
  }, [close, open])
  return { phase, open, close, toggle, isOpen: phase === 'open' }
}

/* ---------- UI-T6：画布级样式（本组件自注入一次：框选虚线框 / 节点位移平滑过渡 / 缩放控件圆角 / 小地图圆角） ---------- */
let canvasStylesInjected = false
function ensureCanvasStyles() {
  if (canvasStylesInjected || typeof document === 'undefined') return
  canvasStylesInjected = true
  const style = document.createElement('style')
  style.id = 'ds-flow-canvas-styles'
  style.textContent = `
/* ---- UI-T6 框选：虚线框 + 淡蓝填充 ---- */
.ds-flow-canvas .react-flow__selection {
  border: 1px dashed rgba(59, 130, 246, 0.55);
  background: rgba(59, 130, 246, 0.06);
  border-radius: 10px;
}
/* ---- UI-T6 节点位移微过渡：拖动中不跟手（保持即时），自动整理/撤销/对齐等程序化位移平滑滑移 ---- */
.ds-flow-canvas .react-flow__node:not(.dragging):not(.selecting) {
  transition: transform 180ms cubic-bezier(0.2, 0.8, 0.2, 1);
}
.ds-flow-canvas .react-flow__node.dragging,
.ds-flow-canvas .react-flow__node.selecting {
  transition: none;
}
/* ---- H3：hover 快捷条浮在卡片外缘，hover 节点 z 抬高避免被相邻节点遮住 ---- */
.ds-flow-canvas .react-flow__node:hover {
  z-index: 15;
}
/* ---- UI-T6 缩放控件：容器圆角内边距 + 单个按钮圆角 + hover/按压动效 + 入场 ---- */
.ds-zoom-controls > div {
  padding: 3px;
  overflow: visible !important;
  animation: ds-pop 0.2s cubic-bezier(0.2, 0.8, 0.2, 1) both;
}
.ds-zoom-controls button {
  border-radius: 8px;
  margin: 1px 2px;
  transition: background 120ms cubic-bezier(0.2, 0.8, 0.2, 1),
    color 120ms cubic-bezier(0.2, 0.8, 0.2, 1),
    transform 120ms cubic-bezier(0.2, 0.8, 0.2, 1);
}
.ds-zoom-controls button:hover {
  background: var(--bg3) !important;
  color: var(--text) !important;
}
.ds-zoom-controls button:active {
  transform: scale(0.94);
}
.ds-zoom-controls > div > div:empty {
  display: none;
}
/* ---- UI-T6 小地图：圆角 + 主题边框/阴影（替代内联 !important 工具类） ---- */
.ds-flow-canvas .react-flow__minimap {
  border-radius: 14px;
  border-color: var(--border);
  background: var(--bg1);
  box-shadow: var(--shadow-md);
}
/* ---- Run20-A 拖动对齐辅助线：--accent 半透明细线，不拦截指针。
   ViewportPortal 渲染在视口变换层（.react-flow__viewport-portal）内：
   z-index 500 = 高于连线（0）低于节点（拖动中节点被选中提升到 1000） ---- */
.ds-flow-canvas .ds-guide-line {
  position: absolute;
  pointer-events: none;
  background: var(--accent);
  opacity: 0.6;
  z-index: 500;
}
/* ---- Run25-A 分支「是/否」标签全局开关：视图层隐藏（display:none 对 SVG <g> 生效），
   不触碰 edge.label / edge.data，condition 随 DSL 往返无损 ---- */
.ds-flow-canvas.ds-hide-branch-labels .react-flow__edge-textwrapper {
  display: none;
}
/* ---- Run33-A 小地图可拖拽重定位：容器内拖拽移动（边缘 clamp）+ 重置入口。
   拖拽中 .dragging 即时跟随指针（transition:none 不跟手）；非拖拽位移动画仅作程序化
   复位平滑（重置按钮滑回右下角）；prefers-reduced-motion 全部直跳终态。 ---- */
.ds-flow-canvas .ds-minimap-wrap {
  position: absolute;
  z-index: 5;
  width: 200px;
  height: 132px;
  touch-action: none;
  user-select: none;
  cursor: grab;
}
.ds-flow-canvas .ds-minimap-wrap.dragging {
  cursor: grabbing;
  transition: none;
}
.ds-flow-canvas .ds-minimap-wrap:not(.dragging) {
  transition: left 140ms cubic-bezier(0.2, 0.8, 0.2, 1), top 140ms cubic-bezier(0.2, 0.8, 0.2, 1);
}
/* 重置按钮：小地图右上角悬浮小圆钮（hover 小地图显现） */
.ds-flow-canvas .ds-minimap-reset {
  position: absolute;
  top: 4px;
  right: 4px;
  z-index: 6;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border-radius: 6px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(21, 21, 23, 0.72);
  color: var(--text-3);
  cursor: pointer;
  opacity: 0;
  transition: opacity 120ms ease, color 120ms ease, background 120ms ease;
}
.ds-flow-canvas .ds-minimap-wrap:hover .ds-minimap-reset,
.ds-flow-canvas .ds-minimap-reset:focus-visible {
  opacity: 1;
}
.ds-flow-canvas .ds-minimap-reset:hover {
  background: rgba(59, 130, 246, 0.35);
  color: #fff;
}
/* ---- Run33-B 连线重连：端点拖点 hover 显现（跟随边两端），拖动期间弱化其余连线聚焦操作 ---- */
.ds-flow-canvas .react-flow__edgeupdater {
  cursor: move;
}
.ds-flow-canvas .react-flow__edge:hover .react-flow__edgeupdater,
.ds-flow-canvas .react-flow__edgeupdater:hover {
  fill: var(--accent);
  fill-opacity: 0.35;
  stroke: var(--accent);
  stroke-width: 1.5;
}
.ds-flow-canvas.ds-reconnecting .react-flow__edge {
  opacity: 0.3;
}
.ds-flow-canvas.ds-reconnecting .react-flow__edge:hover {
  opacity: 1;
}
/* 拖动连线/重连期间悬停端口有效性着色（xyflow 原生 valid/invalid 类，未连接时无副作用） */
.ds-flow-canvas .react-flow__handle.valid {
  background: #10b981;
  border-color: #10b981;
  box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.35);
}
.ds-flow-canvas .react-flow__handle.invalid {
  background: #ef4444;
  border-color: #ef4444;
  box-shadow: 0 0 0 3px rgba(239, 68, 68, 0.35);
}
@media (prefers-reduced-motion: reduce) {
  .ds-flow-canvas .react-flow__node { transition: none !important; }
  .ds-zoom-controls button { transition: none; }
  .ds-zoom-controls > div { animation: none !important; }
  .ds-flow-canvas .ds-minimap-wrap { transition: none !important; }
}
`
  document.head.appendChild(style)
}
ensureCanvasStyles()

/* ---------- E1 数据校验：上游 schema 静态推断（试运行结果优先，推断兜底） ---------- */

/**
 * 递归推断节点输出的字段名。无法静态得知的（sql/http/excel 数据源）返回 null。
 * 供「数据校验」节点字段下拉使用；空 = 自由输入。
 */
function inferNodeFields(id: string, nodes: Node[], edges: Edge[], seen: Set<string>): string[] | null {
  if (seen.has(id)) return null
  seen.add(id)
  const node = nodes.find((n) => n.id === id)
  if (!node) return null
  const d = node.data as RFNodeData | undefined
  const cfg: Record<string, any> = d?.config ?? {}
  const upstream = (): string[] => {
    const ups = edges
      .filter((e) => e.target === id)
      .map((e) => inferNodeFields(e.source, nodes, edges, seen))
      .filter((x): x is string[] => x !== null)
    return [...new Set(ups.flat())]
  }
  switch (d?.nodeType) {
    case 'start':
      return (cfg.params ?? []).map((p: any) => p.name)
    case 'constant':
      return cfg.fields ?? []
    case 'excel_source':
      return Array.isArray(cfg.import_spec?.columns)
        ? cfg.import_spec.columns.map((col: any) => col?.target).filter((name: unknown) => typeof name === 'string' && name)
        : null
    case 'csv_source': {
      const first = (cfg.csv_text ?? '').split('\n').find((l: string) => l.trim())
      if (!first) return []
      return first
        .split(cfg.delimiter ?? ',')
        .map((h: string) => h.trim())
        .filter(Boolean)
    }
    case 'join': {
      const left = inferNodeFields(cfg.left_node, nodes, edges, new Set(seen))
      const right = inferNodeFields(cfg.right_node, nodes, edges, new Set(seen))
      const prefix = cfg.right_prefix ?? ''
      const rightFields = (right ?? [])
        .filter((f) => f !== cfg.right_key)
        .map((f) => (left?.includes(f) ? (prefix ? prefix + f : 'r_' + f) : prefix ? prefix + f : f))
      return [...new Set([...(left ?? []), ...rightFields])]
    }
    case 'union':
      return upstream()
    case 'transform': {
      const op = cfg.operation
      if (op === 'map') return cfg.fields?.length
        ? cfg.fields.map((f: any) => f.as || f.as_ || f.field).filter(Boolean)
        : upstream()
      if (op === 'aggregate')
        return [...(cfg.group_by ?? []), ...(cfg.aggregations ?? []).map((a: any) => a.as || `${a.func}_${a.field}`)]
      if (op === 'compute') return [...new Set([...upstream(), ...(cfg.expressions ?? []).map((e: any) => e.as || e.as_).filter(Boolean)])]
      return upstream() // filter / dedup / sort / limit 透传
    }
    case 'script':
      return [...upstream(), ...(cfg.expressions ?? []).map((e: any) => e.as).filter(Boolean)]
    case 'branch':
    case 'validate':
    case 'output':
      return upstream()
    default:
      return null // sql_source / http_source / note：无法静态得知
  }
}

// 画布吸附网格（ComfyUI 风格：16px 对齐）
const SNAP_GRID: [number, number] = [16, 16]

/* ---------- Run33-A：小地图可拖拽重定位 ----------
 * 小地图在画布容器（.react-flow）内拖拽移动，位置持久化（localStorage 走 prefs.ts）。
 * MINIMAP_W/H 与内联尺寸一致（拖拽 clamp 与持久化坐标的基准）；无记忆位置时
 * 回到默认右下角锚点 MINIMAP_DEFAULT（bottom:84/right:12，与改动前硬编码一致）。 */
const MINIMAP_W = 200
const MINIMAP_H = 132
const MINIMAP_DEFAULT = { bottom: 84, right: 12 } as const
/** 拖拽位移阈值（px）：超过视为拖拽重定位，未超过视为点击（画布跳转仍可用） */
const MINIMAP_DRAG_THRESHOLD = 4

/* ---------- Run20-A：拖动对齐辅助线（magnetic guideline） ----------
 * 拖动节点时把四边（左/右/顶/底）与水平/垂直中心线同其它「未选中且未锁定」节点的对应线做
 * ≤MAGNETIC_PX 阈值匹配：命中即显示贯穿画布的参考线（--accent 半透明细线，ViewportPortal
 * 渲染在视口变换层内，z-index 高于连线低于节点），并把拖动中的节点吸附到精确对齐
 * （参考线优先于 16px 网格，未命中回落到网格）。参考线是纯视觉辅助：不进 undo 历史、
 * 不改变 DSL 拓扑；开关在设置页「默认配置」持久化（localStorage，默认开）。 */
const MAGNETIC_PX = 6

/** 对齐参考线：axis='x' 为竖线（左/中/右边缘对齐），value 为画布坐标；'y' 为横线（顶/中/底） */
interface GuideLine {
  axis: 'x' | 'y'
  value: number
}

/** 节点实际宽高：优先 measured（渲染后实测值），否则 NODE_SIZE 类型估算兜底 */
function measuredSize(n: Node): { w: number; h: number } {
  const m = n.measured
  if (m?.width && m?.height) return { w: m.width, h: m.height }
  return NODE_SIZE[(n.data as RFNodeData)?.nodeType] ?? { w: 200, h: 96 }
}

/**
 * 对齐辅助线命中计算（纯函数）：以 base 位置摆放的拖动节点，与 refs 中每个节点的
 * 3 条对应线（左/中/右 或 顶/中/底）做 ≤MAGNETIC_PX 匹配。返回全部命中参考线
 * （去重）+ 两轴吸附偏移（取绝对值最小的命中）；无命中返回 null。
 */
function computeMagnetic(base: { x: number; y: number }, node: Node, refs: Node[]): { lines: GuideLine[]; dx: number; dy: number } | null {
  const s = measuredSize(node)
  const myX = [base.x, base.x + s.w / 2, base.x + s.w]
  const myY = [base.y, base.y + s.h / 2, base.y + s.h]
  const lines: GuideLine[] = []
  let dx = 0
  let dy = 0
  for (const r of refs) {
    const rs = measuredSize(r)
    const rx = [r.position.x, r.position.x + rs.w / 2, r.position.x + rs.w]
    const ry = [r.position.y, r.position.y + rs.h / 2, r.position.y + rs.h]
    for (let i = 0; i < 3; i++) {
      for (let j = 0; j < 3; j++) {
        const ddx = rx[j] - myX[i]
        if (Math.abs(ddx) <= MAGNETIC_PX) {
          if (!lines.some((l) => l.axis === 'x' && l.value === rx[j])) lines.push({ axis: 'x', value: rx[j] })
          if (dx === 0 || Math.abs(ddx) < Math.abs(dx)) dx = ddx
        }
        const ddy = ry[j] - myY[i]
        if (Math.abs(ddy) <= MAGNETIC_PX) {
          if (!lines.some((l) => l.axis === 'y' && l.value === ry[j])) lines.push({ axis: 'y', value: ry[j] })
          if (dy === 0 || Math.abs(ddy) < Math.abs(dy)) dy = ddy
        }
      }
    }
  }
  if (!lines.length) return null
  return { lines, dx, dy }
}

/** 撤销栈容量（超过则丢弃最旧状态） */
const HISTORY_LIMIT = 60

/* ---------- W4：节点锁定（防误拖/误删/误复制） ----------
 * 锁定是纯视图/权限标志：不改变拓扑、不进 undo 历史。
 * lockedRef（nodeId → boolean）是锁定状态的唯一事实源：
 * - dsl 载入/重建时从 node.config.locked 同步（持久化走 config，零后端改动）；
 * - 锁定/解锁只改 lockedRef + 节点 data/config，不 pushHistory；
 * - undo/redo 恢复拓扑快照后按 lockedRef 重新施加锁定标志——
 *   撤销历史里的旧快照不会把锁定状态一起回退（Ctrl+Z 不能解锁已锁定节点）。
 * applyLockState：map 无该节点记录时保持快照原样；locked=false 时清掉 config.locked
 * （解锁要清掉此前持久化的 true），并保证 data.locked 与 config 一致。
 */
function applyLockState(n: Node, locked: boolean | undefined): Node {
  if (locked === undefined) return n
  const d = n.data as RFNodeData
  const cfg = { ...(d.config || {}) }
  if (locked) cfg.locked = true
  else delete cfg.locked
  // nopan：防非 draggable 节点的右键被 pane 误判为空白右键平移（画布菜单盖节点菜单）
  return { ...n, draggable: !locked, className: locked ? 'nopan' : undefined, data: { ...d, locked, config: cfg } }
}

/* ---------- C5 分组常量 ---------- */
/** 分组矩形留白：顶部留给标题条 + 间距，其余三边 14px */
const GROUP_PAD = { top: 34, right: 14, bottom: 14, left: 14 }
/** 标题条高度（折叠后分组只剩标题条） */
const GROUP_HEADER_H = 24
/** 分组可选色板 */
const GROUP_COLORS = ['#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#ec4899', '#8b5cf6', '#14b8a6', '#f97316']

export type AlignKind = 'left' | 'right' | 'top' | 'bottom' | 'centerH' | 'centerV'
/** 等距分布：distH 水平 / distV 垂直（选区包围盒两端为边界，中间节点均分） */
export type DistributeKind = 'distH' | 'distV'

/* ---------- Run22-C：对齐 / 分布动作元数据（顶部浮动工具栏 + 右键子菜单共用） ---------- */
export const ALIGN_ACTIONS: { key: AlignKind; label: string; icon: string }[] = [
  { key: 'left', label: '左对齐', icon: 'M2 8h12 M5 4l-3 4 3 4 M14 4l-3 4 3 4' },
  { key: 'right', label: '右对齐', icon: 'M2 8h12 M5 4l-3 4 3 4 M14 4l-3 4 3 4' },
  { key: 'top', label: '顶对齐', icon: 'M8 2v12 M4 5l4-3 4 3 M4 14l4-3 4 3' },
  { key: 'bottom', label: '底对齐', icon: 'M8 2v12 M4 5l4-3 4 3 M4 14l4-3 4 3' },
  { key: 'centerH', label: '水平居中', icon: 'M2 8h12 M8 2l4 6-4 6' },
  { key: 'centerV', label: '垂直居中', icon: 'M8 2v12 M2 8l6 4 6-4' },
]
export const DISTRIBUTE_ACTIONS: { key: DistributeKind; label: string; icon: string }[] = [
  { key: 'distH', label: '水平等距分布', icon: 'M2 5h12 M2 11h12 M5 3L2 5l3 2 M11 9l3 2-3 2' },
  { key: 'distV', label: '垂直等距分布', icon: 'M5 2v12 M11 2v12 M3 5l2-3 2 3 M9 11l2 3 2-3' },
]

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
  /** B5：流程列表：子流程节点卡片显示引用流程名 + 属性面板下拉候选 */
  flows?: { id: number; name: string }[]
  /** 流程 id：用于视口记忆（localStorage 按流程恢复上次缩放位置） */
  flowId?: number
  /** Run 13：最近一次试运行结果（节点着色 + 悬浮数据预览 + 连线动画） */
  runResult?: DebugResult | null
  resultPanelVisible?: boolean
  /** 节点 id → 显示名（着色悬浮提示用） */
  nodeLabelById?: Record<string, string>
  /** P0-3：父组件每次打开/加载流程时 +1，触发一次「视口策略」：记忆视口 > 1:1 居中开始节点 */
  focusEpoch?: number
  /** 试运行各节点输出（B2：图表节点下方直接渲染图表） */
  debugOutputs?: Record<string, { schema: { name: string; type: string }[]; records: any[] }>
  /** K2：失败节点「AI 分析」回调（nodeId, runError）——由编辑器打开分析弹窗 */
  onExplainError?: (nodeId: string, error: string) => void
  resultChanged?: boolean
  onInspectNode?: (id: string) => void
  onRun?: () => void
  /** Run25-B：沉浸式全屏编辑——隐藏左侧节点库与右侧属性面板（仅画布最大化；开关状态保留，退出后原样恢复） */
  immersive?: boolean
  /** Run33-E：试运行执行中（true=显示运行遮罩/进度条；false=清空运行态动画回归结果着色） */
  runActive?: boolean
  /** Run33-E：执行中已产出状态的节点（SSE 事件驱动即时上色，着色规则与结果回填一致） */
  liveNodeStatus?: Record<string, 'ok' | 'error' | 'skipped'>
  /** Run33-E：当前正在执行的节点 id（呼吸高亮，柔和 1.6s 循环） */
  liveCurrentNode?: string | null
}

type Snapshot = { nodes: Node[]; edges: Edge[]; groups: FlowGroup[] }

/** 右键菜单：kind='node' 节点菜单（复制/断开/删除）；kind='canvas' 画布空白菜单（粘贴/自动整理/适应画布/缩放预设） */
type CtxMenu =
  | { x: number; y: number; kind: 'node'; nodeId: string }
  | { x: number; y: number; kind: 'canvas' }
  | null

/** 打开流程时的视口策略：记忆视口 > 「开始」节点 1:1 居中 > 适应画布（最小 0.5 倍防蚂蚁字） */
const OPEN_ZOOM = 1
const FIT_MIN_ZOOM = 0.5
const FIT_PADDING = 0.15

/* P0-3 视口记忆：带版本号 + 容量上限 + 严格校验（防脏数据把画布带到天边） */
const VIEWPORT_MEM_VERSION = 1
const VIEWPORT_MEM_LIMIT = 50
const viewportKey = (flowId: number) => `datasail:viewport:${flowId}`

/** 读取视口记忆：版本不符 / NaN / 缩放越界一律视为脏数据丢弃 */
function readViewportMemory(flowId: number): Viewport | null {
  try {
    const raw = localStorage.getItem(viewportKey(flowId))
    if (!raw) return null
    const vp = JSON.parse(raw) as Record<string, unknown>
    if (!vp || typeof vp !== 'object') return null
    // v 字段：当前版本 1；旧格式（无 v 字段但字段合法）向后兼容
    if (vp.v !== undefined && vp.v !== VIEWPORT_MEM_VERSION) return null
    const { x, y, zoom } = vp
    if (typeof x !== 'number' || typeof y !== 'number' || typeof zoom !== 'number') return null
    if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(zoom)) return null
    if (zoom < FIT_MIN_ZOOM || zoom > 2.5) return null
    return { x, y, zoom }
  } catch {
    return null
  }
}

/** 写入视口记忆：超容量上限时淘汰最旧的一条（按写入时间戳） */
function writeViewportMemory(flowId: number, vp: Viewport) {
  try {
    const key = viewportKey(flowId)
    const prefix = 'datasail:viewport:'
    // 容量上限：超过 LIMIT 条时，删掉时间戳最早的一条（无时间戳的旧数据视为最旧）
    const others: { key: string; ts: number }[] = []
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i)
      if (!k || !k.startsWith(prefix) || k === key) continue
      let ts = 0
      try {
        const v = JSON.parse(localStorage.getItem(k) ?? '{}') as Record<string, unknown>
        ts = typeof v.ts === 'number' ? v.ts : 0
      } catch {
        ts = 0
      }
      others.push({ key: k, ts })
    }
    if (others.length >= VIEWPORT_MEM_LIMIT) {
      others.sort((a, b) => a.ts - b.ts)
      localStorage.removeItem(others[0].key)
    }
    localStorage.setItem(
      key,
      JSON.stringify({ v: VIEWPORT_MEM_VERSION, ts: Date.now(), x: vp.x, y: vp.y, zoom: vp.zoom }),
    )
  } catch {
    /* localStorage 不可用时静默 */
  }
}

/* ---------- C6：剪贴板来源标记（localStorage）——复制时记录来源流程，粘贴时检测跨流程误操作 ---------- */
const CLIPBOARD_SRC_KEY = 'datasail:clipboard-src'

function markClipboardSource(flowId?: number) {
  if (typeof flowId !== 'number' || !Number.isFinite(flowId)) return
  try {
    localStorage.setItem(CLIPBOARD_SRC_KEY, JSON.stringify({ flowId, ts: Date.now() }))
  } catch {
    /* 隐私模式等场景忽略 */
  }
}

function readClipboardSource(): { flowId: number; ts: number } | null {
  try {
    const raw = localStorage.getItem(CLIPBOARD_SRC_KEY)
    if (!raw) return null
    const v = JSON.parse(raw)
    if (typeof v?.flowId === 'number' && Number.isFinite(v.flowId) && typeof v?.ts === 'number') return v
  } catch {
    /* 损坏的缓存直接忽略 */
  }
  return null
}

export default function FlowCanvas({
  dsl,
  onChange,
  onValidationError,
  layoutEpoch = 0,
  fieldNotes,
  onOpenFieldNotes,
  datasources = [],
  flows = [],
  flowId,
  runResult,
  resultPanelVisible = !!runResult,
  debugOutputs,
  nodeLabelById,
  focusEpoch = 0,
  onExplainError,
  resultChanged = false,
  onInspectNode,
  onRun,
  immersive = false,
  runActive = false,
  liveNodeStatus,
  liveCurrentNode = null,
}: Props) {
  // K2：失败节点「AI 分析」回调（父组件 useCallback 稳定引用，注入节点 data 供卡片调用）
  const onExplainErrorProp = onExplainError ?? null
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([])
  // 名称只参与渲染。候选异步到达、切换目标或撤销时按当前 id 解析，保留选区和撤销栈。
  const flowNames = useMemo(() => new Map(flows.map(f => [f.id, f.name] as const)), [flows])
  const canvasNodes = useMemo(() => nodes.map(n => {
    const data = n.data as RFNodeData
    if (data.nodeType !== 'subflow') return n
    const flowName = flowNames.get(Number(data.config?.target_flow_id))
    return data.flowName === flowName ? n : { ...n, data: { ...data, flowName } }
  }), [nodes, flowNames])
  const [selected, setSelected] = useState<{ kind: 'node' | 'edge' | 'group'; id: string } | null>(null)
  /* Run33-D：左右面板开合三态机（open/closing/closed，含宽度过渡与内容渐隐；isOpen 供功能区开关态） */
  // 调试结果、节点属性和节点库不应同时挤占小屏画布。关闭结果后还原编辑时的开合状态。
  const showingResult = !!runResult && resultPanelVisible && !immersive
  const compact = useMediaQuery('(max-width: 1535px)')
  const editorPalette = useSidePanel(true)
  const resultPalette = useSidePanel(false)
  const palette = showingResult && compact ? resultPalette : editorPalette
  const editorPanel = useSidePanel(true)
  const resultPanel = useSidePanel(false)
  const panel = showingResult ? resultPanel : editorPanel
  const paletteOpen = palette.isOpen
  const panelOpen = panel.isOpen
  /* 稳定引用（useCallback 恒等），供事件监听 effect 的依赖数组使用 */
  const openPanel = panel.open
  const togglePalette = palette.toggle
  const togglePanel = panel.toggle
  const [minimapOn, setMinimapOn] = useState(true)
  /* Run33-A：小地图拖拽后的位置（画布容器内 left/top；null = 未拖拽过，用默认右下角锚点）。
   * 初始值读 localStorage（getMinimapPosPref），刷新/重开不丢；minimapOn 开关不影响记忆位置。 */
  const [minimapPos, setMinimapPos] = useState<{ left: number; top: number } | null>(() => getMinimapPosPref())
  const minimapWrapRef = useRef<HTMLDivElement>(null)
  const minimapDragRef = useRef<{
    pointerId: number
    startX: number
    startY: number
    origLeft: number
    origTop: number
    moved: boolean
  } | null>(null)
  /** 拖拽结束后紧随的 click 应被吞掉（防止误触发「点击小地图跳转画布」） */
  const minimapClickSuppressRef = useRef(false)
  /* 用户反馈：试运行结果画布叠加（节点着色/连线动画/悬浮预览/节点图表）可开关——关掉后画布回到纯编辑态，右侧结果面板不受影响 */
  const [runResultOn, setRunResultOn] = useState(true)
  /* Run25-A：分支「是/否」连线标签全局开关——只做视图层隐藏（CSS 类），不动 edge.label，
     保证 condition 数据随 DSL 往返无损（rfToDsl 仍从 e.label === '是'/'否' 还原） */
  const [branchLabelsOn, setBranchLabelsOn] = useState(true)
  const [ctxMenu, setCtxMenu] = useState<CtxMenu>(null)
  /* Run22-C：右键菜单「对齐 / 分布」飞出于菜单（选区多选 ≥2 时可用，作用于整个选区） */
  const [ctxAlignMenu, setCtxAlignMenu] = useState<{ x: number; y: number } | null>(null)
  /* H2：节点类型转换菜单（/ 斜杠菜单与右键「转换为…」共用；跟随节点/光标位置弹出） */
  const [convertMenu, setConvertMenu] = useState<null | { x: number; y: number; nodeId: string }>(null)
  /* Run 13：节点悬浮数据预览（hover 显示前 5 行） */
  const [hoverNode, setHoverNode] = useState<{ id: string; x: number; y: number } | null>(null)
  /* Run 13：画布节点搜索（Ctrl+F） */
  const [searchOpen, setSearchOpen] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const searchInputRef = useRef<HTMLInputElement>(null)
  /* F2：搜索开启 → 页面级快捷键让位（模块标志，FlowEditorPage 同步检查） */
  useEffect(() => {
    nodeSearchActive.current = searchOpen
    return () => {
      nodeSearchActive.current = false
    }
  }, [searchOpen])
  /* Run 13：快捷键面板（Ctrl+/） */
  const [shortcutsOpen, setShortcutsOpen] = useState(false)
  const { getViewport, getZoom, screenToFlowPosition, setCenter, setViewport, fitView, zoomIn, zoomOut, zoomTo, flowToScreenPosition } = useReactFlow()
  const viewport = useViewport()
  const resultCanvasWidth = useStore((state) => showingResult ? state.width : 0)

  // 等结果面板完成布局再适配。关闭面板时恢复之前的视口，用户主动平移或缩放则保留新视口。
  const beforeResult = useRef<Viewport | null>(null)
  const movedDuringResult = useRef(false)
  useEffect(() => {
    if (!showingResult) {
      if (beforeResult.current && !movedDuringResult.current) {
        void setViewport(beforeResult.current, { duration: 0 })
      }
      beforeResult.current = null
      movedDuringResult.current = false
      return
    }
    const zoom = getCanvasZoom()
    if (!resultCanvasWidth || (selected && panelOpen) || zoom === '50' || zoom === '100') return
    const frame = requestAnimationFrame(() => {
      if (movedDuringResult.current) return
      beforeResult.current ??= getViewport()
      void fitView({ minZoom: FIT_MIN_ZOOM, maxZoom: 1, padding: FIT_PADDING, duration: 0 })
    })
    return () => cancelAnimationFrame(frame)
  }, [showingResult, resultCanvasWidth, selected, panelOpen, fitView, setViewport, getViewport])

  /* C6：最近一次试运行结果缓存的节点 schema（node_id → 字段列表），供属性面板 transform 字段选择器使用 */
  const schemasByNode = useMemo(() => {
    if (resultChanged || !runResult?.node_outputs) return undefined
    const m: Record<string, { name: string; type: string }[]> = {}
    for (const [nid, out] of Object.entries(runResult.node_outputs)) m[nid] = out.schema ?? []
    return m
  }, [runResult, resultChanged])

  // 最新 nodes/edges 的 ref：事件处理器（如快速连点节点库）总能拿到最新值
  const nodesRef = useRef(nodes)
  nodesRef.current = nodes
  const edgesRef = useRef(edges)
  edgesRef.current = edges
  const dslRef = useRef(dsl)
  dslRef.current = dsl

  /* ---------- Run33-B：连线重连（拖连线端点改连其他节点） ----------
   * reconnectingEdgeRef：重连中的边（onReconnectStart 记入 / onReconnectEnd 清空）。
   * isValidConnection 在拖动期间实时校验每个悬停端口，需要知道「当前被重连的边」：
   * - 排除该边自身（拖回原端点不算重复连线 / 不算第二入边，否则悬停原端点就报错刷 toast）；
   * - 「是/否」条件分支出边重连目标端时放行分支源校验（条件随边保留，起点固定）。
   * reconnecting state：画布 .ds-reconnecting 类（弱化其他连线，聚焦被重连边）。 */
  const reconnectingEdgeRef = useRef<Edge | null>(null)
  const [reconnecting, setReconnecting] = useState(false)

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
  const dslLatestRef = useRef(dsl)
  dslLatestRef.current = dsl
  useEffect(() => {
    if (!dsl) return
    // 防竞态：effect 排队期间已有更新的 dsl 到达（如删除后立刻撤销），本次同步作废，
    // 否则会用旧 dsl 重建画布，把刚完成的撤销/重做覆盖掉
    if (dslLatestRef.current !== dsl) return
    const mine = rfToDsl(nodesRef.current, edgesRef.current)
    const same =
      JSON.stringify(dsl.nodes) === JSON.stringify(mine.nodes) &&
      JSON.stringify(dsl.edges) === JSON.stringify(mine.edges)
    const gSame = JSON.stringify(dsl.groups ?? []) === JSON.stringify(groupsRef.current)
    const dsChanged = syncDsRef.current !== datasources
    if (same && !dsChanged && gSame) return
    syncDsRef.current = datasources
    const { nodes: n, edges: e } = dslToRf(dsl, datasources, flows)
    groupsRef.current = dsl.groups ?? []
    // W4：锁定事实源随 DSL 重建（config.locked 只在有定义时记账，避免给未参与锁定的节点补 false）
    lockedRef.current = Object.fromEntries(
      dsl.nodes.filter((nd) => nd.config?.locked !== undefined).map((nd) => [nd.id, nd.config.locked === true])
    )
    setNodes(n)
    setEdges(e)
    setGroups(dsl.groups ?? [])
  }, [dsl, setNodes, setEdges, datasources, flows])

  /* ---------- P0-3 视口策略：设置页缩放档 > 记忆视口 > 开始节点 1:1 居中 > fitView（最小 0.5 倍） ---------- */
  useEffect(() => {
    if (!dslRef.current?.nodes.length) return
    const t = setTimeout(() => {
      const start = dslRef.current?.nodes.find((n) => n.type === 'start')
      const centerStart = (zoom: number) => {
        if (start?.position) {
          setCenter(start.position.x + 190 / 2, start.position.y + 76 / 2, { zoom, duration: 0 })
        } else {
          fitView({ minZoom: FIT_MIN_ZOOM, padding: FIT_PADDING, duration: 0 })
        }
      }
      // 0) S1 设置页「画布默认缩放档」优先：50% / 100% / 适应画布（其余情况走原策略）
      const pref = getCanvasZoom()
      if (pref === '50' || pref === '100') {
        centerStart(pref === '50' ? 0.5 : 1)
        return
      }
      if (pref === 'fit') {
        fitView({ minZoom: FIT_MIN_ZOOM, padding: FIT_PADDING, duration: 0 })
        return
      }
      // 1) 视口记忆（localStorage 按 flowId 存 {x,y,zoom}，重开/刷新恢复）
      if (flowId) {
        const vp = readViewportMemory(flowId)
        if (vp) {
          setViewport(vp, { duration: 0 })
          return
        }
      }
      // 2) 「开始」节点 1:1 居中（长流程不再被 fit 成蚂蚁字）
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

  /* P1-4：模板一键生成后视口 fitView（等节点渲染 + 尺寸测量完成再执行；重复事件去抖） */
  const fitTimerRef = useRef<number | null>(null)
  useEffect(() => {
    const onFitView = () => {
      if (fitTimerRef.current !== null) window.clearTimeout(fitTimerRef.current)
      fitTimerRef.current = window.setTimeout(() => {
        fitView({ minZoom: FIT_MIN_ZOOM, padding: FIT_PADDING, duration: 300 })
      }, 150)
    }
    window.addEventListener('datasail:fit-view', onFitView)
    return () => {
      window.removeEventListener('datasail:fit-view', onFitView)
      if (fitTimerRef.current !== null) window.clearTimeout(fitTimerRef.current)
    }
  }, [fitView])

  // 平移/缩放结束 → 记忆视口（覆盖刷新/重开）
  const onMoveEnd = useCallback(
    (_e: unknown, viewport: Viewport) => {
      if (!flowId) return
      writeViewportMemory(flowId, viewport)
    },
    [flowId]
  )

  // 试运行输出 → 注入节点 data.debug（图表节点下方渲染小图；不写回 DSL）。
  // runResultOn=false（用户关闭「试运行结果」叠加）时不注入，并清掉已注入的 debug。
  useEffect(() => {
    setNodes((prev) =>
      prev.map((n) => {
        const d = n.data as RFNodeData
        const out = runResultOn && !resultChanged ? debugOutputs?.[n.id] : undefined
        if (out && d.debug !== out) return { ...n, data: { ...d, debug: out } }
        if (!out && d.debug !== undefined) {
          const { debug: _drop, ...rest } = d
          return { ...n, data: rest as RFNodeData }
        }
        return n
      })
    )
  }, [debugOutputs, runResultOn, resultChanged, setNodes])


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

  /* ---------- Run 13：试运行结果着色 + 连线动画 ----------
   * node_status: ok → 绿边；error → 红边；skipped（Run32-C：禁用跳过）→ 灰；未执行 → 灰
   * （不覆盖 selected 高亮）。
   * 连边：全部执行成功时加流动动画（animated）；有失败节点时失败节点的下游边保持静态灰。
   * runResultOn=false（用户关闭「试运行结果」叠加）时等同于无结果：清掉着色与动画。
   */
  useEffect(() => {
    if (!runResult || !runResultOn || resultChanged) {
      // 关闭试运行结果：清掉着色与动画
      setNodes((ns) =>
        ns.map((n) => ({
          ...n,
          data: { ...(n.data as any), runStatus: undefined, runError: undefined, onExplainError: undefined },
        }))
      )
      setEdges((es) => es.map((e) => ({ ...e, animated: false })))
      return
    }
    const status = runResult.node_status ?? {}
    const errors = runResult.node_errors ?? {}
    setNodes((ns) =>
      ns.map((n) => {
        const d = n.data as RFNodeData
        const st = status[n.id]
        return {
          ...n,
          data: {
            ...d,
            runStatus: st === 'ok' ? 'ok' : st === 'error' ? 'error' : st === 'skipped' ? 'skipped' : undefined,
            runError: errors[n.id],
            // K2：失败节点「AI 分析」入口回调（FlowNodeCard 只在 error 态渲染按钮）
            onExplainError: onExplainErrorProp,
          },
        }
      })
    )
    setEdges((es) =>
      es.map((e) => {
        const srcOk = status[e.source] === 'ok'
        const tgtOk = status[e.target] === 'ok'
        return {
          ...e,
          // 源与目标都成功才流动（失败节点下游保持静止，直观显示断点）
          animated: srcOk && tgtOk,
        }
      })
    )
  }, [runResult, runResultOn, resultChanged, onExplainErrorProp, setNodes, setEdges])

  /* ---------- Run33-E：试运行执行中画布反馈 ----------
   * 1) 运行开始（false→true）：清掉旧结果着色与连线动画，让位给实时进度；
   * 2) 运行中：liveNodeStatus 以 liveStatus 注入节点（着色规则与 :731 结果回填一致：
   *    ok 绿边 / error 红边 / skipped 灰；runResultOn=false 时同样关闭——叠加开关语义一致）；
   *    liveCurrentNode 命中节点标记 liveRunning → FlowNodeCard 呼吸高亮（ds-node-running）。
   * 3) 运行结束（true→false）：只清 live 字段，不碰 runStatus——结果回填 effect（上方）在同一
   *    提交中先行应用 node_status 着色，本 effect 后执行也不会覆盖它（声明顺序保证）。
   */
  const runActiveRef = useRef(false)
  useEffect(() => {
    if (runActive && !runActiveRef.current) {
      // 新一轮运行开始：旧结果着色/连线动画让位（实时进度接管）
      setNodes((ns) =>
        ns.map((n) => {
          const d = n.data as any
          if (d.runStatus === undefined && d.runError === undefined) return n
          const { runStatus: _rs, runError: _re, onExplainError: _oe, ...rest } = d
          return { ...n, data: rest }
        })
      )
      setEdges((es) => es.map((e) => ({ ...e, animated: false })))
    }
    runActiveRef.current = runActive
    // 实时状态合并：runActive=false 时清空 live 字段（结果回填接管）；runResultOn=false 时同步关闭
    const liveOn = runActive && !!runResultOn
    setNodes((ns) =>
      ns.map((n) => {
        const d = n.data as any
        const liveSt = liveOn ? liveNodeStatus?.[n.id] : undefined
        const liveRun = liveOn ? liveCurrentNode === n.id : false
        if (d.liveStatus === liveSt && !!d.liveRunning === liveRun) return n
        return { ...n, data: { ...d, liveStatus: liveSt, liveRunning: liveRun || undefined } }
      })
    )
  }, [runActive, runResultOn, liveNodeStatus, liveCurrentNode, setNodes, setEdges])

  /* ---------- 撤销 / 重做（问题11：Ctrl+Z / Ctrl+Shift+Z / Ctrl+Y + 功能区按钮） ----------
   * 快照只存数组引用：所有修改都走不可变更新（spread 出新对象），旧快照不会被就地改动。
   * 在每次「结构性修改」前入栈：添加节点 / 连线 / 拖拽落点 / 删除 / 属性修改 / 连线条件。 */
  const undoRef = useRef<Snapshot[]>([])
  const redoRef = useRef<Snapshot[]>([])
  /* W4：锁定事实源（nodeId → locked）。与 undo 快照相互独立：
   * undo/redo 恢复拓扑后按本表重新施加锁定，旧快照不会回退锁定状态。 */
  const lockedRef = useRef<Record<string, boolean>>({})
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

  /* UI-T6：删除淡出过渡——先标记 leaving 播放 160ms 淡出动画，再真正移除；
   * 挂起期间撤销/重做会取消本次删除（快照还原已带回 leaving=false 的节点）。 */
  const pendingDeleteRef = useRef<number | null>(null)
  const cancelPendingDelete = useCallback(() => {
    if (pendingDeleteRef.current !== null) {
      window.clearTimeout(pendingDeleteRef.current)
      pendingDeleteRef.current = null
    }
  }, [])

  /** UI-T6：立即完成挂起的删除（不等待淡出）——再次删除时先收尾，避免 leaving 节点滞留成幽灵 */
  const flushPendingDelete = useCallback(() => {
    if (pendingDeleteRef.current === null) return
    window.clearTimeout(pendingDeleteRef.current)
    pendingDeleteRef.current = null
    const remaining = nodesRef.current.filter((n) => !(n.data as RFNodeData)?.leaving)
    // C5：分组同步剪枝——被删节点移出分组，空分组自动移除
    const nextGroups = groupsRef.current
      .map((g) => ({ ...g, node_ids: g.node_ids.filter((id) => remaining.some((n) => n.id === id)) }))
      .filter((g) => g.node_ids.length > 0)
    setNodes(remaining)
    commit(remaining, edgesRef.current, nextGroups)
  }, [setNodes, commit])

  const undo = useCallback(() => {
    cancelPendingDelete()
    const prev = undoRef.current.pop()
    if (!prev) return
    redoRef.current.push({ nodes: nodesRef.current, edges: edgesRef.current, groups: groupsRef.current })
    groupsRef.current = prev.groups
    setGroups(prev.groups)
    // W4：撤销不改变锁定状态——恢复快照后按锁定事实源重新施加
    setNodes(prev.nodes.map((n) => applyLockState(n, lockedRef.current[n.id])))
    setEdges(prev.edges)
    emit(prev.nodes.map((n) => applyLockState(n, lockedRef.current[n.id])), prev.edges)
    setHistVersion((v) => v + 1)
  }, [setNodes, setEdges, emit, cancelPendingDelete])

  const redo = useCallback(() => {
    cancelPendingDelete()
    const next = redoRef.current.pop()
    if (!next) return
    undoRef.current.push({ nodes: nodesRef.current, edges: edgesRef.current, groups: groupsRef.current })
    groupsRef.current = next.groups
    setGroups(next.groups)
    // W4：重做同样不改变锁定状态
    setNodes(next.nodes.map((n) => applyLockState(n, lockedRef.current[n.id])))
    setEdges(next.edges)
    emit(next.nodes.map((n) => applyLockState(n, lockedRef.current[n.id])), next.edges)
    setHistVersion((v) => v + 1)
  }, [setNodes, setEdges, emit, cancelPendingDelete])

  // 快捷键：Ctrl/Cmd+Z 撤销、Ctrl/Cmd+Shift+Z 或 Ctrl/Cmd+Y 重做（输入框内不劫持；F2：搜索开启期间让位；
  // Run27-D：结果全屏浮层开启期间同样让位）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (searchOpen || resultFullscreenActive.current) return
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
  }, [undo, redo, searchOpen])

  /* ---------- 连线规则：改善拖动/连线体验 ---------- */

  const isValidConnection = useCallback(
    (conn: Connection | Edge) => {
      /* Run33-B：重连中排除「被重连的边自身」——拖回原端点（无变化）不算重复连线/第二入边；
       * 「是/否」条件分支出边重连目标端时放行分支源校验（条件随边保留）。 */
      const reconnectingEdge = reconnectingEdgeRef.current
      const skipId = reconnectingEdge?.id ?? null
      const conditionedReconnect =
        reconnectingEdge !== null &&
        (reconnectingEdge.label === '是' || reconnectingEdge.label === '否') &&
        conn.source === reconnectingEdge.source
      // 1) 禁止自环
      if (conn.source === conn.target) {
        if (onValidationError) onValidationError('不能连接节点自身')
        return false
      }
      // 2) 禁止重复连线（同源同目标；重连中不计被重连的边自身）
      const dup = edges.some((e) => e.id !== skipId && e.source === conn.source && e.target === conn.target)
      if (dup) {
        if (onValidationError) onValidationError('这两个节点之间已有连线')
        return false
      }
      // 3) 分支节点作为源时，必须走「是/否」出边（在连线属性里设置）。
      //    重连既有「是/否」边到其原源节点（= 拖另一端改目标）时放行：条件随边保留。
      const srcNode = nodes.find((n) => n.id === conn.source)
      const srcData = srcNode?.data as RFNodeData | undefined
      if (srcData?.nodeType === 'branch' && !conditionedReconnect) {
        if (onValidationError) onValidationError('分支节点的连线请使用「是/否」出边，在面板中切换')
        return false
      }
      // 4) 分支节点作为目标：只能接收一条无条件入边
      const tgtNode = nodes.find((n) => n.id === conn.target)
      const tgtData = tgtNode?.data as RFNodeData | undefined
      if (tgtData?.nodeType === 'branch') {
        const hasIncoming = edges.some((e) => e.id !== skipId && e.target === conn.target)
        if (hasIncoming) {
          if (onValidationError) onValidationError('条件分支节点只能有一条入边')
          return false
        }
      }
      // 5) 每个节点最多一条入边（数据流线性）；「集合运算」节点例外：允许多路输入合并
      const tgtNode2 = nodes.find((n) => n.id === conn.target)
      const tgtData2 = tgtNode2?.data as RFNodeData | undefined
      if (tgtData2?.nodeType !== 'union') {
        const hasIncoming = edges.some((e) => e.id !== skipId && e.target === conn.target)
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

  /* ---------- Run33-B：连线重连（拖连线端点改连其他节点/端口） ----------
   * xyflow 在拖动期间用 isValidConnection 实时校验悬停端口（无效端口直接不可落点）；
   * 松手落在有效端口 → onReconnect(edge, connection)。校验沿用 onConnect 同款规则，
   * 另加两条重连专属规则：
   * - 「是/否」条件分支出边只允许改目标端（起点固定为分支节点，条件随边保留）；
   * - 禁用节点（Run32-C disabled）不可作为重连目标。
   * 落点无效 / 校验拒绝时 xyflow 或本处不写 edges，连线自动恢复原状（reject 并恢复）。 */
  const onReconnect = useCallback(
    (edge: Edge, conn: Connection) => {
      // 无变化（拖回原端点）：不产生历史、不触发保存，仅选中该连线作反馈
      if (
        conn.source === edge.source &&
        conn.target === edge.target &&
        (conn.sourceHandle ?? null) === (edge.sourceHandle ?? null) &&
        (conn.targetHandle ?? null) === (edge.targetHandle ?? null)
      ) {
        setSelected({ kind: 'edge', id: edge.id })
        return
      }
      // 条件分支出边（label 是/否）：起点固定为分支节点，只允许拖目标端
      if ((edge.label === '是' || edge.label === '否') && conn.source !== edge.source) {
        if (onValidationError) onValidationError('分支「是/否」连线的起点固定，请拖另一端改连目标')
        return
      }
      // 禁用节点不可作为重连目标（Run32-C disabled；只拦被改动的那一端）
      const changedNodeId = conn.source !== edge.source ? conn.source : conn.target
      const changedNode = nodes.find((n) => n.id === changedNodeId)
      if (changedNode && (changedNode.data as RFNodeData)?.disabled === true) {
        if (onValidationError) onValidationError('已禁用节点不能作为连线目标')
        return
      }
      // 其余沿用 onConnect 同款规则（重复连线/入边上限/分支源与目标等，失败 toast）
      if (!isValidConnection({ ...conn })) return
      pushHistory()
      const next = edges.map((e) =>
        e.id === edge.id
          ? {
              ...e,
              source: conn.source,
              target: conn.target,
              sourceHandle: conn.sourceHandle ?? undefined,
              targetHandle: conn.targetHandle ?? undefined,
            }
          : e
      )
      setEdges(next)
      emit(nodes, next)
      setSelected({ kind: 'edge', id: edge.id })
    },
    [nodes, edges, setEdges, emit, isValidConnection, pushHistory, onValidationError]
  )

  /* 重连开始/结束：记录被重连边（isValidConnection 放行「是/否」源端校验、排除自身），
   * 画布加 .ds-reconnecting 类弱化其他连线聚焦当前操作。 */
  const onReconnectStart = useCallback((_e: React.MouseEvent, edge: Edge) => {
    reconnectingEdgeRef.current = edge
    setReconnecting(true)
  }, [])

  const onReconnectEnd = useCallback(() => {
    reconnectingEdgeRef.current = null
    setReconnecting(false)
  }, [])

  const onNodeClick = useCallback((e: React.MouseEvent, node: Node) => {
    e.stopPropagation()
    setSelected({ kind: 'node', id: node.id })
    openPanel()
  }, [openPanel])

  const onEdgeClick = useCallback((e: React.MouseEvent, edge: Edge) => {
    e.stopPropagation()
    setSelected({ kind: 'edge', id: edge.id })
    openPanel()
  }, [openPanel])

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

  // P1-2：试运行面板点击节点输出 → 画布选中并居中该节点（反向联动），卡片描边闪烁一次作定位反馈
  useEffect(() => {
    const handler = (e: Event) => {
      const { id } = (e as CustomEvent).detail as { id: string }
      const node = nodesRef.current.find((n) => n.id === id)
      if (!node) return
      openPanel()
      focusNode(node)
      // 打点驱动动画重启：data.flash 换成新时间戳 → 卡片以 key 重挂载 → CSS 动画重新播放
      const flash = Date.now()
      setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, data: { ...n.data, flash } } : n)))
      window.setTimeout(() => {
        setNodes((ns) =>
          ns.map((n) =>
            n.id === id && (n.data as RFNodeData)?.flash === flash
              ? { ...n, data: { ...n.data, flash: undefined } }
              : n
          )
        )
      }, 1000)
    }
    window.addEventListener('datasail:select-node', handler)
    return () => window.removeEventListener('datasail:select-node', handler)
  }, [focusNode, openPanel, setNodes])

  // 拖动开始：先把当前位置入撤销栈（Undo 可回到拖动前位置）；
  // 记录全量节点起始位置供分组偏移同步（onNodeDragStart 的 nodes 参数只含被拖/选中节点，不能用）
  const onNodeDragStart = useCallback(
    (_e: unknown, _node: Node) => {
      draggingRef.current = true
      dragStartRef.current = Object.fromEntries(
        nodesRef.current.map((n) => [n.id, { x: n.position.x, y: n.position.y }])
      )
      setGuideLines([])
      pushHistory()
    },
    [pushHistory]
  )

  // C5 组内整体平移：被拖节点属于某分组时，拖动期间把其余成员按同一偏移同步移动。
  // Run20-A：组内/原生拖动统一在 16px 网格位置之上做对齐辅助线吸附（参考线优先于网格）。
  const onNodeDrag = useCallback(
    (_e: unknown, node: Node) => {
      const start = dragStartRef.current
      if (!start?.[node.id]) return
      const delta = { x: node.position.x - start[node.id].x, y: node.position.y - start[node.id].y }
      if (!delta.x && !delta.y) return
      const g = groupsRef.current.find((x) => x.node_ids.includes(node.id))
      const memberIds = g ? new Set(g.node_ids) : null
      // 本次拖动实际参与位移的节点：被选中节点 ∪ 被拖节点所在分组的全部成员（W4 锁定节点除外）
      const dragged = nodesRef.current.filter((n) => !lockedRef.current[n.id] && (n.selected || memberIds?.has(n.id)))
      const draggedIds = new Set(dragged.map((n) => n.id))
      // base：所有拖动节点按 16px 网格从起始位置同步位移（原生拖动节点 RF 已吸附，公式等价）
      const snap = (v: number) => Math.round(v / 16) * 16
      const baseOf = (n: Node) => {
        const p = start[n.id]
        return p ? { x: snap(p.x + delta.x), y: snap(p.y + delta.y) } : undefined
      }
      let off = { x: 0, y: 0 }
      let lines: GuideLine[] = []
      if (magneticGuide) {
        // 参考节点：未选中、未锁定、且不在本次拖动集合内（移动中的目标会抖，不能当基准）
        const refs = nodesRef.current.filter(
          (n) => n.id !== node.id && !draggedIds.has(n.id) && !lockedRef.current[n.id]
        )
        const hit = computeMagnetic(baseOf(node) ?? { x: node.position.x, y: node.position.y }, node, refs)
        if (hit) {
          off = { x: hit.dx, y: hit.dy }
          lines = hit.lines
        }
      }
      setGuideLines(lines)
      // 无命中且非分组：原生拖动由 React Flow 自己跟手，无需干预
      if (!off.x && !off.y && !g) return
      setNodes((ns) =>
        ns.map((n) => {
          // 只位移本次拖动集合内的节点（start 快照含全量节点，不能拿它当位移依据）
          if (!draggedIds.has(n.id)) return n
          const b = baseOf(n)
          if (!b) return n
          return { ...n, position: { x: b.x + off.x, y: b.y + off.y } }
        })
      )
    },
    [setNodes]
  )

  const onNodeDragStop = useCallback(
    (_e: unknown, node: Node) => {
      draggingRef.current = false
      lastDragEndRef.current = Date.now()
      setGuideLines([])
      const start = dragStartRef.current
      // 与 onNodeDrag 同源公式：起始位置 + 最终偏移 → 16px 网格 → 对齐辅助线吸附。
      // 被拖节点不直接取 RF 最终 position（避免原生网格与辅助线吸附互相覆盖），
      // 分组成员按起始位置 + 最终偏移补齐（不依赖渲染时序）。
      if (start?.[node.id]) {
        const delta = { x: node.position.x - start[node.id].x, y: node.position.y - start[node.id].y }
        if (delta.x || delta.y) {
          const g = groupsRef.current.find((x) => x.node_ids.includes(node.id))
          const memberIds = g ? new Set(g.node_ids) : null
          const draggedIds = new Set(
            nodesRef.current
              .filter((n) => !lockedRef.current[n.id] && (n.selected || memberIds?.has(n.id)))
              .map((n) => n.id)
          )
          const snap = (v: number) => Math.round(v / 16) * 16
          const baseOf = (n: Node) => {
            const p = start[n.id]
            return p ? { x: snap(p.x + delta.x), y: snap(p.y + delta.y) } : undefined
          }
          let off = { x: 0, y: 0 }
          if (magneticGuide) {
            const refs = nodesRef.current.filter(
              (n) => n.id !== node.id && !draggedIds.has(n.id) && !lockedRef.current[n.id]
            )
            const hit = computeMagnetic(baseOf(node) ?? { x: node.position.x, y: node.position.y }, node, refs)
            if (hit) off = { x: hit.dx, y: hit.dy }
          }
          const ns = nodesRef.current.map((n) => {
            if (!draggedIds.has(n.id)) return n
            const b = baseOf(n)
            return b ? { ...n, position: { x: b.x + off.x, y: b.y + off.y } } : n
          })
          commit(ns, edgesRef.current, groupsRef.current)
        } else {
          // 无位移：不做任何拓扑变更（避免把离网格的导入位置吸附掉）
          commit(nodesRef.current, edgesRef.current, groupsRef.current)
        }
      } else {
        commit(nodesRef.current, edgesRef.current, groupsRef.current)
      }
      dragStartRef.current = null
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

  /* E1：数据校验节点的上游字段（试运行 schema 优先，静态推断兜底） */
  const upstreamFields = useMemo(() => {
    if (!selectedNode) return []
    const upIds = edges.filter((e) => e.target === selectedNode.id).map((e) => e.source)
    const fields = new Set<string>()
    for (const id of upIds) {
      const df = !resultChanged ? runResult?.node_outputs?.[id] : undefined
      if (df?.schema?.length) {
        for (const c of df.schema) fields.add(c.name)
        continue
      }
      const inferred = inferNodeFields(id, nodes, edges, new Set())
      if (inferred) for (const f of inferred) fields.add(f)
    }
    return [...fields]
  }, [selectedNode, edges, nodes, runResult, resultChanged])

  /* Run40-A：选中节点最近一次试运行的失败信息（脚本节点编辑器红框 + 行号提示用） */
  const selectedNodeError = useMemo(() => {
    if (!selectedNode || !runResult || resultChanged) return undefined
    const frame = runResult.node_outputs?.[selectedNode.id]
    if (runResult.node_status?.[selectedNode.id] !== 'error' && frame?.status !== 'error') return undefined
    return runResult.node_errors?.[selectedNode.id] || frame?.error || frame?.issue?.message || '节点运行失败'
  }, [selectedNode, runResult, resultChanged])

  // 面板修改 → 同步画布 + DSL（用闭包取最新值，避免在 setState updater 内触发父组件更新）
  const updateNode = useCallback(
    (id: string, patch: Partial<{ label: string; config: Record<string, any>; disabled: boolean }>) => {
      pushHistory()
      const next = nodes.map((n) => (n.id === id ? { ...n, data: { ...(n.data as any), ...patch } } : n))
      setNodes(next)
      emit(next, edges)
    },
    [setNodes, emit, nodes, edges, pushHistory]
  )

  // M4：便签标题条常驻折叠按钮 → 翻转 config.collapsed（随 DSL 持久化）。
  // 用 refs 取最新状态，避免依赖 nodes/edges 闭包导致回调每次重建（nodeTypes 需稳定引用）
  const toggleNoteCollapse = useCallback(
    (noteId: string) => {
      const target = nodesRef.current.find((n) => n.id === noteId)
      if (!target) return
      const data = target.data as RFNodeData
      const next = nodesRef.current.map((n) =>
        n.id === noteId
          ? { ...n, data: { ...data, config: { ...(data.config || {}), collapsed: !data.config?.collapsed } } }
          : n
      )
      pushHistory()
      setNodes(next)
      emit(next, edgesRef.current)
    },
    [pushHistory, setNodes, emit]
  )

  const nodeTypes = useMemo(
    () => ({
      flowNode: (props: NodeProps) => (
        <FlowNodeCard id={props.id} data={props.data as RFNodeData} selected={props.selected} onToggleCollapse={toggleNoteCollapse} />
      ),
    }),
    [toggleNoteCollapse]
  )

  const updateEdgeCondition = useCallback(
    (id: string, condition: boolean | undefined) => {
      pushHistory()
      const next = edges.map((e) =>
        e.id === id
          ? {
              ...e,
              ...conditionEdgeProps(condition),
            }
          : e
      )
      setEdges(next)
      emit(nodes, next)
    },
    [setEdges, emit, nodes, edges, pushHistory]
  )

  const deleteSelected = useCallback((explicitNodeIds?: Set<string>) => {
    // 批量删除：框选/点击选中的节点与连线（node.selected / edge.selected），
    // 兼容面板单选的 selected 状态（点击时二者同步）。
    // H3：传 explicitNodeIds 时只删指定节点（hover 快捷条用，不受当前选区/闭包旧态影响）。
    setConvertMenu(null)
    let selNodeIds = explicitNodeIds
      ? new Set(explicitNodeIds)
      : new Set(nodes.filter((n) => n.selected).map((n) => n.id))
    const selEdgeIds = explicitNodeIds
      ? new Set<string>()
      : new Set(edges.filter((e) => e.selected).map((e) => e.id))
    if (!explicitNodeIds) {
      if (selected?.kind === 'node') selNodeIds.add(selected.id)
      if (selected?.kind === 'edge') selEdgeIds.add(selected.id)
    }
    if (selNodeIds.size === 0 && selEdgeIds.size === 0) return
    // W4：锁定节点不可删除——从待删集合剔除并 toast；连到锁定节点的边随节点保留
    const lockedSkipped = nodes.filter((n) => selNodeIds.has(n.id) && lockedRef.current[n.id])
    if (lockedSkipped.length) {
      const lockedIds = new Set(lockedSkipped.map((n) => n.id))
      selNodeIds = new Set([...selNodeIds].filter((id) => !lockedIds.has(id)))
      if (onValidationError) onValidationError(`${lockedSkipped.length} 个节点已锁定，已跳过`)
    }
    if (selNodeIds.size === 0 && selEdgeIds.size === 0) return
    // 上次删除仍在淡出挂起期：先立即完成（收尾移除 leaving 节点），再开始本次删除
    flushPendingDelete()
    pushHistory()
    setSelected(null)
    // 连线立即移除；节点标记 leaving → 160ms 淡出动画后真正移除（含分组剪枝）
    const nextEdges = edges.filter(
      (e) => !selEdgeIds.has(e.id) && !selNodeIds.has(e.source) && !selNodeIds.has(e.target)
    )
    setEdges(nextEdges)
    if (selNodeIds.size === 0) {
      // 纯连线删除：立即提交（分组不变）
      commit(nodes, nextEdges, groupsRef.current)
      return
    }
    setNodes((ns) =>
      ns.map((n) => (selNodeIds.has(n.id) ? { ...n, data: { ...(n.data as any), leaving: true } } : n))
    )
    pendingDeleteRef.current = window.setTimeout(() => {
      pendingDeleteRef.current = null
      const remaining = nodesRef.current.filter((n) => !(n.data as RFNodeData)?.leaving)
      // C5：分组同步剪枝——被删节点移出分组，空分组自动移除
      const nextGroups = groupsRef.current
        .map((g) => ({ ...g, node_ids: g.node_ids.filter((id) => remaining.some((n) => n.id === id)) }))
        .filter((g) => g.node_ids.length > 0)
      setNodes(remaining)
      commit(remaining, edgesRef.current, nextGroups)
    }, 160)
  }, [selected, setNodes, setEdges, nodes, edges, pushHistory, commit, flushPendingDelete, onValidationError])

  /* ---------- H2：节点类型就地转换——保留 id 与连线，仅换 nodeType + 迁移/重置 config ---------- */
  const convertNodeTo = useCallback(
    (nodeId: string, type: NodeType) => {
      const node = nodesRef.current.find((n) => n.id === nodeId)
      if (!node) return
      const d = node.data as RFNodeData
      if (d.nodeType === type) {
        setConvertMenu(null)
        return
      }
      const label = convertNodeLabel(d.nodeType, type, d.label)
      pushHistory()
      const nextNames = { ...(d.nodeNames ?? {}), [nodeId]: label }
      const nextData: RFNodeData = {
        ...d,
        nodeType: type,
        label,
        config: convertNodeConfig(d.nodeType, type, d.config),
        nodeNames: nextNames,
        // 注入型派生字段随类型变化失效：数据源名 / 试运行结果 / 图表小图一并清除
        datasourceName: undefined,
        debug: undefined,
        runStatus: undefined,
        runError: undefined,
      }
      // join 卡片显示名来自各节点 data.nodeNames：全画布同步刷新一次
      const next = nodesRef.current.map((n) => {
        if (n.id === nodeId) return { ...n, data: nextData }
        const nd = n.data as RFNodeData
        return nd.nodeNames ? { ...n, data: { ...nd, nodeNames: nextNames } } : n
      })
      setNodes(next)
      emit(next, edgesRef.current)
      setConvertMenu(null)
      if (onValidationError) onValidationError(`已转换为「${NODE_META[type].label}」`)
    },
    [setNodes, emit, pushHistory, onValidationError]
  )

  /* ---------- 复制 / 粘贴 / 快速复制（Ctrl/Cmd+C / V / D，框选多选后批量操作） ---------- */
  const clipboardRef = useRef<{ nodes: Node[]; edges: Edge[] } | null>(null)

  const copySelection = useCallback(
    (explicit?: { nodeIds: Set<string>; edgeIds?: Set<string> }) => {
      // H3：hover 快捷条「复制」传 explicit（指定节点 + 其关联连线），
      // 不依赖 node.selected（同步调用时闭包仍是旧态，且不动当前选区）。
      let ns = explicit ? nodes.filter((n) => explicit.nodeIds.has(n.id)) : nodes.filter((n) => n.selected)
      let es = explicit
        ? edges.filter((e) =>
            explicit.edgeIds
              ? explicit.edgeIds.has(e.id)
              : explicit.nodeIds.has(e.source) || explicit.nodeIds.has(e.target)
          )
        : edges.filter((e) => e.selected)
      // W4：锁定节点不可复制——剔除并 toast；其关联连线一并剔除（避免粘贴出指向锁定副本的悬空边）
      const lockedSkipped = ns.filter((n) => lockedRef.current[n.id])
      if (lockedSkipped.length) {
        const lockedIds = new Set(lockedSkipped.map((n) => n.id))
        ns = ns.filter((n) => !lockedIds.has(n.id))
        es = es.filter((e) => !lockedIds.has(e.source) && !lockedIds.has(e.target))
        if (onValidationError) onValidationError(`${lockedSkipped.length} 个节点已锁定，已跳过`)
      }
      if (!ns.length && !es.length) return false
      clipboardRef.current = { nodes: ns, edges: es }
      // C6：记录剪贴板来源流程（localStorage），供跨流程粘贴检测
      markClipboardSource(flowId)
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
    },
    [nodes, edges, flowId, onValidationError]
  )

  const pasteNodes = useCallback(
    (payload?: string, offset = 32) => {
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
      // C6：跨流程粘贴检测——剪贴板内容来自其他流程时阻止并提示（不再静默失败）
      const src = readClipboardSource()
      if (src && typeof flowId === 'number' && Number.isFinite(flowId) && src.flowId !== flowId) {
        if (onValidationError) onValidationError('剪贴板内容来自其他流程，可在原流程粘贴后另存/导出导入')
        return
      }
      pushHistory()
      const idMap = new Map<string, string>()
      const remap = (id: string) => {
        if (!idMap.has(id)) idMap.set(id, newId())
        return idMap.get(id)!
      }
      const newNodes: Node[] = parsed.nodes.map((n) => {
        // W4：粘贴出的副本永不继承锁定——复制路径已剔除锁定节点，此处兜底清掉
        // 外部剪贴板（跨流程/旧版本）可能残留的 data.locked / config.locked / nopan
        const d = { ...((n.data ?? {}) as RFNodeData) }
        const cfg = { ...(d.config ?? {}) }
        delete d.locked
        delete cfg.locked
        return {
          ...n,
          id: remap(n.id),
          position: { x: (n.position?.x ?? 0) + offset, y: (n.position?.y ?? 0) + offset },
          selected: false,
          draggable: true,
          className: undefined,
          data: { ...d, config: cfg },
        }
      })
      // 只物化两端都在副本内的连线（外部端点连线丢弃，避免粘贴出悬空边）
      const newEdges: Edge[] = (parsed.edges ?? [])
        .filter((e) => idMap.has(e.source) && idMap.has(e.target))
        .map((e) => ({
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
    [nodes, edges, setNodes, setEdges, emit, pushHistory, onValidationError, flowId]
  )

  const duplicateSelection = useCallback(() => {
    if (copySelection()) pasteNodes()
  }, [copySelection, pasteNodes])

  // 快捷键：Ctrl/Cmd+C 复制、Ctrl/Cmd+V 粘贴、Ctrl/Cmd+D 快速复制（输入框内不劫持；F2：搜索开启期间让位；
  // Run27-D：结果全屏浮层开启期间同样让位）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (searchOpen || resultFullscreenActive.current) return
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
  }, [copySelection, pasteNodes, duplicateSelection, searchOpen])

  // Delete / Backspace 删除选中对象（避免在输入框内误删；F2：搜索开启期间让位，防误删定位中的节点；
  // Run27-D：结果全屏浮层开启期间同样让位，防全屏浏览时误删画布节点）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // F2：搜索开启期间让位。Delete/Backspace 仍需 preventDefault——
      // 浏览器历史行为可能把 Backspace 当「后退」；且 React Flow 内置删除已通过
      // deleteKeyCode={null} 关闭（见 ReactFlow props），删除只走 deleteSelected 一条路径
      if (searchOpen || resultFullscreenActive.current) {
        if (e.key === 'Delete' || e.key === 'Backspace') e.preventDefault()
        return
      }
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
  }, [deleteSelected, searchOpen])

  /* ---------- Run 13：Ctrl+F 画布节点搜索 / Ctrl+/ 快捷键面板（F2：搜索开启期间 Ctrl+/ 让位；
     Run27-D：结果全屏浮层开启期间同样让位） ----------
     H4：? 键与 Ctrl+/ 同入口唤起「快捷键速查」；输入框内由上方守卫让位，与既有快捷键守卫一致 */
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (resultFullscreenActive.current) return
      const t = e.target as HTMLElement | null
      const tag = t?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || t?.isContentEditable) return
      const mod = e.metaKey || e.ctrlKey
      if (mod && e.key.toLowerCase() === 'f') {
        e.preventDefault()
        setSearchOpen((v) => {
          if (!v) setSearchQuery('')
          return !v
        })
      } else if (mod && e.key === '/' && !searchOpen) {
        e.preventDefault()
        setShortcutsOpen((v) => !v)
      } else if (!mod && !searchOpen && (e.key === '?' || (e.key === '/' && e.shiftKey))) {
        // H4：? 键唤起快捷键速查。key==='?' 为真实键盘（Shift+/ 组合出 ?）；
        // key==='/'&&shiftKey 兼容合成事件（Playwright/CDP 直接映射 Shift+Slash）与个别布局
        e.preventDefault()
        setShortcutsOpen((v) => !v)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [searchOpen])

  /* ---------- H2：选中节点按 / 弹出节点类型转换菜单（位置跟随节点；再按一次关闭；
     Run27-D：结果全屏浮层开启期间同样让位） ---------- */
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (resultFullscreenActive.current) return
      const t = e.target as HTMLElement | null
      const tag = t?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || t?.isContentEditable) return
      if (searchOpen || shortcutsOpen) return
      const mod = e.metaKey || e.ctrlKey
      // 与快捷键面板区分：Ctrl+/ 与 ?（Shift+/）走 shortcutsOpen；这里只接裸 /
      if (mod || e.key !== '/' || e.shiftKey) return
      if (!selected || selected.kind !== 'node') return
      const node = nodesRef.current.find((n) => n.id === selected.id)
      if (!node) return
      e.preventDefault()
      if (convertMenu) {
        setConvertMenu(null)
        return
      }
      // 菜单跟随节点位置：取节点元素屏幕矩形，弹在节点右侧
      const el = document.querySelector(`[data-id="${selected.id}"]`) as HTMLElement | null
      const rect = el?.getBoundingClientRect()
      setCtxMenu(null)
      setConvertMenu({
        nodeId: selected.id,
        x: rect ? rect.right + 8 : (window.innerWidth || 1440) / 2,
        y: rect ? rect.top : 96,
      })
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [selected, searchOpen, shortcutsOpen, convertMenu])

  // 搜索框打开时自动聚焦
  useEffect(() => {
    if (searchOpen) setTimeout(() => searchInputRef.current?.focus(), 60)
  }, [searchOpen])

  // 快捷键面板 / 搜索浮层：Esc 关闭（窗口级兜底，输入框内也生效）；关闭搜索时还原焦点
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      if (shortcutsOpen) setShortcutsOpen(false)
      if (searchOpen) {
        setSearchOpen(false)
        searchInputRef.current?.blur()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [shortcutsOpen, searchOpen])

  /* H4：功能区「快捷键 (?)」按钮入口（FlowEditorPage 标题栏按钮 → 同一面板） */
  useEffect(() => {
    const toggle = () => setShortcutsOpen((v) => !v)
    window.addEventListener('datasail:shortcuts-toggle', toggle)
    return () => window.removeEventListener('datasail:shortcuts-toggle', toggle)
  }, [])

  // 节点悬浮：记录位置（用于 hover 数据预览浮层）；离开画布清除
  // B（Run20）：离开节点不清除，而是 180ms 宽限——指针落到预览卡上时由 onEnter 取消，
  // 预览卡可交互（列宽拖拽/滚动）；否则指针一离开节点预览即消失，卡片永远点不到。
  const hoverCloseTimer = useRef<number | null>(null)
  const onNodeMouseEnter = useCallback((_e: React.MouseEvent, node: Node) => {
    if (hoverCloseTimer.current !== null) {
      window.clearTimeout(hoverCloseTimer.current)
      hoverCloseTimer.current = null
    }
    const el = document.querySelector(`[data-id="${node.id}"]`) as HTMLElement | null
    const rect = el?.getBoundingClientRect()
    setHoverNode({ id: node.id, x: rect ? rect.right + 8 : 0, y: rect ? rect.top : 0 })
  }, [])
  const onNodeMouseLeave = useCallback(() => {
    if (hoverCloseTimer.current !== null) window.clearTimeout(hoverCloseTimer.current)
    hoverCloseTimer.current = window.setTimeout(() => setHoverNode(null), 180)
  }, [])
  const cancelHoverClose = useCallback(() => {
    if (hoverCloseTimer.current !== null) {
      window.clearTimeout(hoverCloseTimer.current)
      hoverCloseTimer.current = null
    }
  }, [])

  /* ---------- 节点右键菜单：复制（含连线）/ 删除 / 断开全部连线 / 复制节点 ID / 锁定·解锁 ---------- */
  const onNodeContextMenu = useCallback(
    (e: React.MouseEvent, node: Node) => {
      e.preventDefault()
      e.stopPropagation()
      // 右键已选中的节点 → 保留现有（框选）多选，菜单操作作用于整个选区；
      // 右键未选中节点 → 选中该节点 + 其关联连线（「复制」含连线，视觉上明确复制范围）
      const alreadySelected = nodesRef.current.some((n) => n.selected && n.id === node.id)
      if (!alreadySelected) {
        setSelected({ kind: 'node', id: node.id })
        setNodes((ns) => ns.map((n) => ({ ...n, selected: n.id === node.id })))
        setEdges((es) => es.map((e) => ({ ...e, selected: e.source === node.id || e.target === node.id })))
      }
      setCtxMenu({ x: e.clientX, y: e.clientY, kind: 'node', nodeId: node.id })
      setConvertMenu(null)
      setCtxAlignMenu(null)
    },
    [setNodes, setEdges]
  )

  /* 多选 ≥2 个节点时 React Flow 在选区上方盖 nodesselection-rect（pointer-events: all），
   * 右键会落在 rect 而非节点上（onNodeContextMenu 不触发）——补 onSelectionContextMenu，
   * 让多选态右键同样弹出节点菜单（作用于整个选区；W4 锁定/解锁「混合→全部锁定」依赖此路径）。 */
  const onSelectionContextMenu = useCallback(
    (e: React.MouseEvent | MouseEvent, selectedNodes: Node[]) => {
      e.preventDefault()
      e.stopPropagation()
      if (!selectedNodes.length) return
      setCtxMenu({ x: e.clientX, y: e.clientY, kind: 'node', nodeId: selectedNodes[0].id })
      setConvertMenu(null)
      setCtxAlignMenu(null)
    },
    []
  )

  /* ---------- 画布空白右键菜单：粘贴 / 自动整理 / 适应画布 / 缩放预设（鼠标不离开画布） ---------- */
  const onPaneContextMenu = useCallback((e: React.MouseEvent | MouseEvent) => {
    e.preventDefault()
    setSelected(null)
    setCtxMenu({ x: e.clientX, y: e.clientY, kind: 'canvas' })
    setConvertMenu(null)
    setCtxAlignMenu(null)
  }, [])

  /* 右键菜单「复制」：与 Ctrl+C/V 同一剪贴板路径（复制选中节点+关联连线 → 粘贴 +40px 偏移） */
  const copyNodeFromMenu = useCallback(
    (nodeId: string) => {
      const src = nodesRef.current.find((n) => n.id === nodeId)
      if (!src) return
      if (copySelection()) pasteNodes(undefined, 40)
      setCtxMenu(null)
    },
    [copySelection, pasteNodes]
  )

  /* 右键菜单「复制节点 ID」：调试用，复制内部 ID 到剪贴板并 toast 提示 */
  const copyNodeId = useCallback(
    (nodeId: string) => {
      navigator.clipboard?.writeText(nodeId).catch(() => {
        /* 剪贴板不可用时静默（仅 toast 展示 ID） */
      })
      if (onValidationError) onValidationError(`已复制节点 ID：${nodeId}`)
      setCtxMenu(null)
    },
    [onValidationError]
  )

  const disconnectNode = useCallback(
    (nodeId: string) => {
      // W4：锁定节点不可断开连线——跳过并提示（防误断配置好连接的数据源/SQL 链路）
      if (lockedRef.current[nodeId]) {
        if (onValidationError) onValidationError('1 个节点已锁定，已跳过')
        setCtxMenu(null)
        return
      }
      pushHistory()
      const next = edgesRef.current.filter((e) => e.source !== nodeId && e.target !== nodeId)
      setEdges(next)
      emit(nodesRef.current, next)
      setCtxMenu(null)
    },
    [pushHistory, setEdges, emit, onValidationError]
  )

  /* ---------- W4：节点锁定 / 解锁（右键菜单项，作用于当前节点或整个选区） ----------
   * 全锁 → 解锁；全未锁 / 混合 → 全部锁定。
   * 纯视图权限标志：只改 lockedRef + 节点 data/config，不 pushHistory（不进 undo）。
   */
  const toggleLock = useCallback(
    (nodeIds: Set<string>) => {
      const ns = nodesRef.current
      const targets = ns.filter((n) => nodeIds.has(n.id))
      if (!targets.length) return
      const allLocked = targets.every((n) => lockedRef.current[n.id])
      const locked = !allLocked
      const nextLocked = { ...lockedRef.current }
      const next = ns.map((n) => {
        if (!nodeIds.has(n.id)) return n
        nextLocked[n.id] = locked
        const d = n.data as RFNodeData
        const cfg = { ...(d.config || {}) }
        if (locked) cfg.locked = true
        else delete cfg.locked
        return { ...n, draggable: !locked, className: locked ? 'nopan' : undefined, data: { ...d, locked, config: cfg } }
      })
      lockedRef.current = nextLocked
      setNodes(next)
      emit(next, edgesRef.current)
      setCtxMenu(null)
      setConvertMenu(null)
      if (onValidationError) onValidationError(locked ? `已锁定 ${targets.length} 个节点` : `已解锁 ${targets.length} 个节点`)
    },
    [setNodes, emit, onValidationError]
  )

  /* ---------- Run32-C：节点禁用 / 启用（右键菜单项，作用于当前节点或整个选区） ----------
   * 全禁 → 启用；全未禁 / 混合 → 全部禁用。语义：禁用 = 引擎跳过执行 + 输出空帧 +
   * 标记 skipped（不切断连线）。进 undo 历史；状态存 data.disabled，随 DSL 顶层 disabled 持久化。
   */
  const toggleNodeDisabled = useCallback(
    (nodeIds: Set<string>) => {
      const ns = nodesRef.current
      const targets = ns.filter((n) => nodeIds.has(n.id))
      if (!targets.length) return
      const allDisabled = targets.every((n) => (n.data as RFNodeData).disabled === true)
      const disabled = !allDisabled
      pushHistory()
      const next = ns.map((n) => {
        if (!nodeIds.has(n.id)) return n
        const d = n.data as RFNodeData
        return { ...n, data: { ...d, disabled } }
      })
      setNodes(next)
      emit(next, edgesRef.current)
      setCtxMenu(null)
      setConvertMenu(null)
      if (onValidationError) onValidationError(disabled ? `已禁用 ${targets.length} 个节点` : `已启用 ${targets.length} 个节点`)
    },
    [setNodes, emit, pushHistory, onValidationError]
  )

  /* ================= H3：节点就近操作（hover 快捷条 / 便签选中浮条） =================
   * 动作与右键菜单 / 快捷键同一路径（copySelection / deleteSelected / disconnectNode /
   * updateNode），经 Context 提供给 FlowNodeCard 渲染的浮条按钮。
   * 复制/删除走 copySelection/deleteSelected 的 explicit 参数路径：同步调用时
   * node.selected 闭包仍是旧态，且悬停节点未必在选区内——显式指定目标最可靠。 */

  /* hover 快捷条「复制」：复制该节点 + 其关联连线，粘贴到 +40px 偏移处 */
  const copyNodeFromToolbar = useCallback(
    (nodeId: string) => {
      if (!nodesRef.current.some((n) => n.id === nodeId)) return
      if (copySelection({ nodeIds: new Set([nodeId]) })) pasteNodes(undefined, 40)
    },
    [copySelection, pasteNodes]
  )

  /* hover 快捷条「删除」：只删该节点及其连线（不影响当前选区，避免悬停误删多选） */
  const deleteNodeFromToolbar = useCallback(
    (nodeId: string) => {
      deleteSelected(new Set([nodeId]))
    },
    [deleteSelected]
  )

  /* 便签「改色」：按 NOTE_COLORS 键序循环（未设置过颜色 → 黄） */
  const cycleNoteColor = useCallback(
    (nodeId: string) => {
      const node = nodesRef.current.find((n) => n.id === nodeId)
      if (!node) return
      const cfg = (node.data as RFNodeData)?.config ?? {}
      const keys = Object.keys(NOTE_COLORS)
      const cur = keys.indexOf(cfg.color)
      const next = keys[cur < 0 ? 0 : (cur + 1) % keys.length]
      updateNode(nodeId, { config: { ...cfg, color: next } })
    },
    [updateNode]
  )

  /* 便签「折叠/展开」：config.collapsed 标记（显示层状态，随 DSL 持久化）。
     与 M4 标题条常驻折叠按钮共用上方 toggleNoteCollapse（928 行，refs 最新态 + pushHistory）。 */

  const flowNodeActions: FlowNodeActions = useMemo(
    () => ({
      copyNode: copyNodeFromToolbar,
      disconnectNode,
      deleteNode: deleteNodeFromToolbar,
      cycleNoteColor,
      toggleNoteCollapse,
    }),
    [copyNodeFromToolbar, disconnectNode, deleteNodeFromToolbar, cycleNoteColor, toggleNoteCollapse]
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

  /** 解析对齐/分布的作用目标：多选节点优先，选中分组时用组内成员 */
  const resolveAlignTargets = useCallback(() => {
    let targets = nodesRef.current.filter((n) => n.selected)
    if (!targets.length && selected?.kind === 'group') {
      const g = groupsRef.current.find((x) => x.id === selected.id)
      if (g) targets = nodesRef.current.filter((n) => g.node_ids.includes(n.id))
    }
    return targets
  }, [selected])

  /** W4 / Run32-C：锁定与禁用节点不参与位移（movers 排除），但参与几何参考（bbox 含其边界） */
  const isMovable = useCallback((n: Node) => {
    if (lockedRef.current[n.id]) return false
    if ((n.data as RFNodeData).disabled === true) return false
    return true
  }, [])

  /** 对齐：左/右/顶/底/水平居中/垂直居中（作用于多选节点；选中分组时作用于组内成员）。
   * Run22-C：锁定/禁用节点不移动但参与包围盒参考；全部位移进 undo 历史，走 UI-T6 平滑过渡。 */
  const alignSelection = useCallback(
    (align: AlignKind) => {
      const targets = resolveAlignTargets()
      if (targets.length < 2) {
        if (onValidationError) onValidationError('对齐需要至少选中 2 个节点（或先点击分组标题选中分组）')
        return
      }
      const movers = targets.filter(isMovable)
      if (!movers.length) {
        if (onValidationError) onValidationError('所选节点均已锁定或禁用，无需对齐')
        return
      }
      pushHistory()
      const sizeOf = (n: Node) => NODE_SIZE[(n.data as RFNodeData)?.nodeType] ?? { w: 200, h: 96 }
      // 几何参考：全部选中节点（含锁定/禁用）的包围盒
      const minX = Math.min(...targets.map((n) => n.position.x))
      const minY = Math.min(...targets.map((n) => n.position.y))
      const maxX = Math.max(...targets.map((n) => n.position.x + sizeOf(n).w))
      const maxY = Math.max(...targets.map((n) => n.position.y + sizeOf(n).h))
      const moverIds = new Set(movers.map((n) => n.id))
      const snap = (v: number) => Math.round(v / 16) * 16
      const next = nodesRef.current.map((n) => {
        if (!moverIds.has(n.id)) return n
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
      setNodes(next)
      commit(next, edgesRef.current, groupsRef.current)
    },
    [pushHistory, commit, resolveAlignTargets, isMovable, setNodes, onValidationError]
  )

  /** 等距分布：水平（distH）/ 垂直（distV）。
   * 边界 = 选区包围盒两端（含锁定/禁用节点的几何参考）；中间可位移节点按等间距均分。
   * 锁定/禁用节点不参与位移；全部位移进 undo 历史，走 UI-T6 平滑过渡。 */
  const distributeSelection = useCallback(
    (kind: DistributeKind) => {
      const targets = resolveAlignTargets()
      if (targets.length < 2) {
        if (onValidationError) onValidationError('分布需要至少选中 2 个节点（或先点击分组标题选中分组）')
        return
      }
      const movers = targets.filter(isMovable).sort((a, b) => {
        const pa = kind === 'distH' ? a.position.x : a.position.y
        const pb = kind === 'distH' ? b.position.x : b.position.y
        return pa - pb
      })
      if (movers.length < 2) {
        if (onValidationError) onValidationError('分布需要至少 2 个可移动节点（锁定/禁用节点不参与位移）')
        return
      }
      pushHistory()
      const sizeOf = (n: Node) => NODE_SIZE[(n.data as RFNodeData)?.nodeType] ?? { w: 200, h: 96 }
      const horizontal = kind === 'distH'
      const spanOf = (n: Node) => (horizontal ? sizeOf(n).w : sizeOf(n).h)
      // 包围盒两端（含锁定/禁用节点）为分布边界
      const min = horizontal ? Math.min(...targets.map((n) => n.position.x)) : Math.min(...targets.map((n) => n.position.y))
      const max = horizontal
        ? Math.max(...targets.map((n) => n.position.x + sizeOf(n).w))
        : Math.max(...targets.map((n) => n.position.y + sizeOf(n).h))
      const totalSpan = max - min
      const sizes = movers.map(spanOf)
      const sumSize = sizes.reduce((a, b) => a + b, 0)
      // 等间距：首尾节点贴包围盒两端，中间节点均分剩余空隙
      const gap = Math.max(0, (totalSpan - sumSize) / (movers.length - 1))
      const moverIds = new Set(movers.map((n) => n.id))
      const positions = new Map<string, number>()
      let cursor = min
      movers.forEach((n, i) => {
        positions.set(n.id, cursor)
        cursor += sizes[i] + gap
      })
      const next = nodesRef.current.map((n) => {
        if (!moverIds.has(n.id)) return n
        const p = positions.get(n.id)!
        return horizontal ? { ...n, position: { x: p, y: n.position.y } } : { ...n, position: { x: n.position.x, y: p } }
      })
      setNodes(next)
      commit(next, edgesRef.current, groupsRef.current)
      if (onValidationError) onValidationError(horizontal ? `已水平等距分布 ${movers.length} 个节点` : `已垂直等距分布 ${movers.length} 个节点`)
    },
    [pushHistory, commit, resolveAlignTargets, isMovable, setNodes, onValidationError]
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

  // 关闭右键菜单 / 转换菜单：点击任意处 / 真实滚动 / Esc
  useEffect(() => {
    const close = (e?: Event) => {
      // 转换菜单内部的滚动（类型列表）不关闭菜单；点击菜单内部已由组件自身 stopPropagation
      if (e && (e.target as HTMLElement | null)?.closest?.('[data-testid="convert-menu"]')) return
      // H2：忽略「不可滚动容器」的滚动事件——overflow:hidden 的画布容器在程序化
      // scrollIntoView / 合成输入下也会派发 scroll 事件（scrollTop 恒为 0），
      // 真实用户只会滚动可滚动面板（属性面板/节点库/分组列表），这些仍会关闭菜单
      if (e?.type === 'scroll') {
        const el = e.target as HTMLElement | null
        if (el && el.nodeType === 1) {
          const cs = getComputedStyle(el)
          const canY = cs.overflowY === 'auto' || cs.overflowY === 'scroll' || cs.overflowY === 'overlay'
          const canX = cs.overflowX === 'auto' || cs.overflowX === 'scroll' || cs.overflowX === 'overlay'
          if (!canY && !canX) return
        }
      }
      setCtxMenu(null)
      setConvertMenu(null)
      setCtxAlignMenu(null)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setCtxMenu(null)
        setConvertMenu(null)
        setCtxAlignMenu(null)
      }
    }
    window.addEventListener('click', close)
    window.addEventListener('scroll', close, true)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('click', close)
      window.removeEventListener('scroll', close, true)
      window.removeEventListener('keydown', onKey)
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
      // B2：focus-node 定位时展开属性面板（试运行参数栏「去开始节点添加参数」入口）
      openPanel()
      const n = nodesRef.current.find((x) => x.id === id)
      if (n) setCenter(n.position.x + 95, n.position.y + 40, { zoom: Math.max(getZoom() || 1, 0.9), duration: 400 })
    }
    window.addEventListener('datasail:focus-node', onFocusNode)
    return () => window.removeEventListener('datasail:focus-node', onFocusNode)
  }, [setCenter, getZoom, setNodes, openPanel])

  /* ---------- C1：左下角缩放百分比显示（onMove 节流更新，避免高频 setState 重渲染） ---------- */
  const [zoomPct, setZoomPct] = useState(() => Math.round((getZoom() || 1) * 100))
  const zoomPctRef = useRef(zoomPct)
  /* H4：画布背景三档 / 缩放控件自动收起 —— 挂载时读取 prefs（与 S1 缩放档同模式） */
  const [canvasBg] = useState<CanvasBackgroundPref>(getCanvasBackground)
  const [controlsAutoCollapse] = useState(getControlsAutoCollapse)
  /* Run20-A：拖动对齐辅助线开关（设置页「默认配置」持久化，默认开；重开画布生效，与背景档同模式） */
  const [magneticGuide] = useState(getMagneticGuide)
  /* Run20-A：拖动中命中的对齐参考线（纯视觉辅助，不进 undo、不改拓扑；松手即清） */
  const [guideLines, setGuideLines] = useState<GuideLine[]>([])
  const lastZoomSyncRef = useRef(0)
  const syncZoomPct = useCallback((zoom: number) => {
    const pct = Math.round(zoom * 100)
    zoomPctRef.current = pct
    const now = Date.now()
    if (now - lastZoomSyncRef.current >= 100) {
      lastZoomSyncRef.current = now
      setZoomPct(pct)
    }
  }, [])
  /* C1：预设缩放（50% / 100%），立即更新显示 */
  const zoomToPreset = useCallback(
    (pct: number) => {
      zoomTo(pct / 100, { duration: 200 })
      zoomPctRef.current = Math.round(pct)
      setZoomPct(Math.round(pct))
    },
    [zoomTo]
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
      // Run53-E：节点库主动添加计数（点击 / 节点库内拖放 / 画布拖放三路都经此事件；
      // 复制粘贴走 pasteNodes 不经此事件，不计）——只计添加成功的节点类型
      const nt = (node.data as { nodeType?: NodeType } | undefined)?.nodeType
      if (nt) {
        bumpNodeUsage(nt)
        window.dispatchEvent(new CustomEvent('datasail:node-usage-changed'))
      }
    }
    window.addEventListener('datasail:add-node', handler)
    return () => window.removeEventListener('datasail:add-node', handler)
  }, [setNodes, emit, pushHistory])

  // 自动整理：功能区按钮 / 画布右键菜单 / 事件总线共用
  const runAutoLayout = useCallback(() => {
    if (draggingRef.current) return
    onChange(applyLayout(dslRef.current ?? { nodes: [], edges: [] }))
    setFixEpoch((e) => e + 1)
    if (onValidationError) onValidationError('已按拓扑自动整理布局')
  }, [onChange, onValidationError])

  /* ---------- 功能区（Office 风格）事件总线：撤销/重做/自动整理/删除/面板开关 ---------- */
  useEffect(() => {
    const onUndo = () => undo()
    const onRedo = () => redo()
    const onAutoLayout = () => runAutoLayout()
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
    const onDistribute = (e: Event) => distributeSelection((e as CustomEvent).detail as DistributeKind)
    const onLayoutSelection = () => layoutSelection()
    const onTogglePalette = () => togglePalette()
    const onTogglePanel = () => togglePanel()
    const onToggleMinimap = () => setMinimapOn((v) => !v)
    const onToggleRunResult = () => setRunResultOn((v) => !v)
    const onToggleBranchLabels = () => setBranchLabelsOn((v) => !v)
    window.addEventListener('datasail:undo', onUndo)
    window.addEventListener('datasail:redo', onRedo)
    window.addEventListener('datasail:auto-layout', onAutoLayout)
    window.addEventListener('datasail:delete-selected', onDeleteSelected)
    window.addEventListener('datasail:copy', onCopy)
    window.addEventListener('datasail:paste', onPaste)
    window.addEventListener('datasail:create-group', onCreateGroup)
    window.addEventListener('datasail:align', onAlign)
    window.addEventListener('datasail:distribute', onDistribute)
    window.addEventListener('datasail:layout-selection', onLayoutSelection)
    window.addEventListener('datasail:toggle-palette', onTogglePalette)
    window.addEventListener('datasail:toggle-panel', onTogglePanel)
    window.addEventListener('datasail:toggle-minimap', onToggleMinimap)
    window.addEventListener('datasail:toggle-run-result', onToggleRunResult)
    window.addEventListener('datasail:toggle-branch-labels', onToggleBranchLabels)
    return () => {
      window.removeEventListener('datasail:undo', onUndo)
      window.removeEventListener('datasail:redo', onRedo)
      window.removeEventListener('datasail:auto-layout', onAutoLayout)
      window.removeEventListener('datasail:delete-selected', onDeleteSelected)
      window.removeEventListener('datasail:copy', onCopy)
      window.removeEventListener('datasail:paste', onPaste)
      window.removeEventListener('datasail:create-group', onCreateGroup)
      window.removeEventListener('datasail:align', onAlign)
      window.removeEventListener('datasail:distribute', onDistribute)
      window.removeEventListener('datasail:layout-selection', onLayoutSelection)
      window.removeEventListener('datasail:toggle-palette', onTogglePalette)
      window.removeEventListener('datasail:toggle-panel', onTogglePanel)
      window.removeEventListener('datasail:toggle-minimap', onToggleMinimap)
      window.removeEventListener('datasail:toggle-run-result', onToggleRunResult)
      window.removeEventListener('datasail:toggle-branch-labels', onToggleBranchLabels)
    }
  }, [undo, redo, onChange, onValidationError, deleteSelected, copySelection, pasteNodes, alignSelection, distributeSelection, layoutSelection, runAutoLayout, togglePalette, togglePanel])

  // 面板开关状态变化 → 通知功能区按钮显示开关状态
  useEffect(() => {
    window.dispatchEvent(
      new CustomEvent('datasail:ui-state', {
        detail: { paletteOpen, panelOpen, minimapOn, runResultOn, branchLabelsOn },
      }),
    )
  }, [paletteOpen, panelOpen, minimapOn, runResultOn, branchLabelsOn])

  // 撤销/重做可用性 → 通知功能区按钮禁用态
  useEffect(() => {
    notifyHistory()
  }, [notifyHistory])

  const nodeCount = nodes.length
  const edgeCount = edges.length

  /* ---------- Run22-C：多选 ≥2 节点 → 选区上方浮动对齐/分布工具栏 ----------
   * 一键作用于整个选区；锁定/禁用节点不位移但参与几何参考。
   * 框选拖拽期间（selecting）与节点拖拽期间（draggingRef）隐藏，避免干扰交互。
   * selecting 用 state 而非 ref：ref 变更不触发重渲染，框选松手后工具栏不会出现。 */
  const [selecting, setSelecting] = useState(false)
  const multiSelNodes = useMemo(() => nodes.filter((n) => n.selected), [nodes])
  const multiSelToolbar = useMemo(() => {
    if (multiSelNodes.length < 2) return null
    const sizeOf = (n: Node) => NODE_SIZE[(n.data as RFNodeData)?.nodeType] ?? { w: 200, h: 96 }
    let minX = Infinity
    let minY = Infinity
    let maxX = -Infinity
    let maxY = -Infinity
    for (const n of multiSelNodes) {
      minX = Math.min(minX, n.position.x)
      minY = Math.min(minY, n.position.y)
      maxX = Math.max(maxX, n.position.x + sizeOf(n).w)
      maxY = Math.max(maxY, n.position.y + sizeOf(n).h)
    }
    // 选区包围盒顶部中心 → 屏幕坐标（依赖 viewport：平移/缩放后跟随选区重定位）
    const c = flowToScreenPosition({ x: (minX + maxX) / 2, y: minY })
    return { x: c.x, y: c.y }
  }, [multiSelNodes, flowToScreenPosition, viewport])

  /* ---------- F2：节点搜索匹配（按显示名 / 类型中英文 / 数据源名 / ID / 配置关键字） ---------- */
  const searchMatches = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return []
    return nodes.filter((n) => {
      const d = n.data as RFNodeData
      const meta = NODE_META[d.nodeType]
      // 数据源名：dslToRf 已注入显示名；数据源被删/未选择时兜底「数据源 #id」
      const ds =
        d.datasourceName || (d.config?.datasource_id != null ? `数据源 #${d.config.datasource_id}` : '')
      const hay = [
        d.label, // 节点显示名（含自定义改名）
        d.nodeType, // 类型英文 key：sql_source / transform / join / output / http_source …
        meta?.label, // 类型中文名
        meta?.description,
        ds, // 上游数据源显示名
        n.id,
        JSON.stringify(d.config ?? {}), // 配置关键字（字段名/聚合函数等，B7「算月销量的聚合节点」可搜到）
      ]
        .join(' ')
        .toLowerCase()
      return hay.includes(q)
    })
  }, [nodes, searchQuery])

  const focusNodeById = useCallback(
    (nid: string) => {
      const n = nodesRef.current.find((x) => x.id === nid)
      if (!n) return
      openPanel()
      setSelected({ kind: 'node', id: nid })
      setNodes((ns) => ns.map((x) => ({ ...x, selected: x.id === nid })))
      setCenter(n.position.x + 95, n.position.y + 40, { zoom: Math.max(getZoom() || 1, 1), duration: 300 })
      // P1-2 定位反馈：描边闪烁一次（与试运行面板反向联动同一机制，data.flash 打点驱动动画重启）
      const flash = Date.now()
      setNodes((ns) => ns.map((x) => (x.id === nid ? { ...x, data: { ...x.data, flash } } : x)))
      window.setTimeout(() => {
        setNodes((ns) =>
          ns.map((x) =>
            x.id === nid && (x.data as RFNodeData)?.flash === flash
              ? { ...x, data: { ...x.data, flash: undefined } }
              : x
          )
        )
      }, 1000)
    },
    [setCenter, getZoom, setNodes, openPanel]
  )

  /* H1：⌘K 命令面板动作——「定位节点」（复用 focusNodeById 选中+居中+闪烁）与「适应画布」 */
  useEffect(() => {
    const onFocusNode = (e: Event) => {
      const id = (e as CustomEvent<{ id?: string }>).detail?.id
      if (typeof id === 'string') focusNodeById(id)
    }
    const onFitView = () => fitView({ padding: 0.25, duration: 300 })
    window.addEventListener('datasail:focus-node', onFocusNode)
    window.addEventListener('datasail:fit-view', onFitView)
    return () => {
      window.removeEventListener('datasail:focus-node', onFocusNode)
      window.removeEventListener('datasail:fit-view', onFitView)
    }
  }, [focusNodeById, fitView])

  /* F2：↑/↓ 高亮选择、Enter/点击定位（搜索开启/换词时回到第一条） */
  const [searchIndex, setSearchIndex] = useState(0)
  useEffect(() => {
    setSearchIndex(0)
  }, [searchQuery, searchOpen])
  const searchListRef = useRef<HTMLDivElement>(null)
  // 高亮行滚入可视区（列表滚动时保持跟随）
  useEffect(() => {
    const el = searchListRef.current?.querySelector<HTMLElement>('[data-active="true"]')
    el?.scrollIntoView({ block: 'nearest' })
  }, [searchIndex, searchQuery, searchOpen])
  const moveSearchIndex = useCallback(
    (dir: 1 | -1) => {
      if (!searchMatches.length) return
      setSearchIndex((i) => (i + dir + searchMatches.length) % searchMatches.length)
    },
    [searchMatches.length]
  )
  const selectSearchItem = useCallback(
    (i: number) => {
      const m = searchMatches[i]
      if (!m) return
      setSearchIndex(i)
      focusNodeById(m.id)
    },
    [searchMatches, focusNodeById]
  )

  /* P1-4：空画布引导浮层（0 节点淡入；拖入/模板生成后淡出 260ms 再卸载） */
  const [guideVisible, setGuideVisible] = useState(false)
  useEffect(() => {
    if (nodeCount === 0) {
      setGuideVisible(true)
      return
    }
    const t = window.setTimeout(() => setGuideVisible(false), 260)
    return () => window.clearTimeout(t)
  }, [nodeCount])

  /* P1-4：节点库拖入画布（修复：此前仅节点库自身可接收 drop，拖到画布无效） */
  const onPaneDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault()
    e.dataTransfer.dropEffect = 'move'
  }, [])

  const onPaneDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault()
      const type = e.dataTransfer.getData('application/datasail-node') as NodeType
      if (!Object.hasOwn(NODE_META, type)) return
      // 与 NodePalette 拖放一致：节点中心对准落点 + 16px 网格对齐
      const p = screenToFlowPosition({ x: e.clientX, y: e.clientY })
      const size = NODE_SIZE[type] ?? { w: 190, h: 80 }
      const node = {
        id: newId(),
        type: 'flowNode' as const,
        position: {
          x: Math.round((p.x - size.w / 2) / 16) * 16,
          y: Math.round((p.y - size.h / 2) / 16) * 16,
        },
        data: paletteNodeData(type, e.dataTransfer.getData(PALETTE_STEP_MIME)),
      }
      window.dispatchEvent(new CustomEvent('datasail:add-node', { detail: node }))
    },
    [screenToFlowPosition]
  )

  /* ---------- Run33-A：小地图可拖拽重定位 ----------
   * 拖拽在画布容器（.react-flow，minimapWrapRef 的父元素）内移动小地图：
   * 边缘 clamp 不越界；pointerdown stopPropagation 兜底不触发画布平移/节点事件。
   * 拖拽期间 window 级 pointermove 跟随（指针移出小地图不中断），松手持久化到
   * localStorage（datasail:pref:minimap_pos）。位移 < 阈值视为点击，仍走 MiniMap
   * onClick 画布跳转；拖拽结束后吞掉紧随的 click。prefers-reduced-motion 由 CSS
   * 关闭全部过渡（拖拽本身即时跟随，reduced-motion 直跳终态）。 */
  const clampMinimapPos = useCallback((left: number, top: number): { left: number; top: number } => {
    const container = minimapWrapRef.current?.parentElement
    if (!container) return { left: Math.max(0, Math.round(left)), top: Math.max(0, Math.round(top)) }
    const crect = container.getBoundingClientRect()
    return {
      left: Math.min(Math.max(0, Math.round(left)), Math.max(0, Math.round(crect.width - MINIMAP_W))),
      top: Math.min(Math.max(0, Math.round(top)), Math.max(0, Math.round(crect.height - MINIMAP_H))),
    }
  }, [])

  const onMinimapWindowMove = useCallback(
    (e: PointerEvent) => {
      const drag = minimapDragRef.current
      if (!drag || e.pointerId !== drag.pointerId) return
      e.preventDefault()
      const dx = e.clientX - drag.startX
      const dy = e.clientY - drag.startY
      if (!drag.moved && Math.hypot(dx, dy) < MINIMAP_DRAG_THRESHOLD) return
      drag.moved = true
      setMinimapPos(clampMinimapPos(drag.origLeft + dx, drag.origTop + dy))
    },
    [clampMinimapPos]
  )

  const endMinimapDrag = useCallback(
    (e: PointerEvent) => {
      const drag = minimapDragRef.current
      if (!drag || e.pointerId !== drag.pointerId) return
      minimapDragRef.current = null
      window.removeEventListener('pointermove', onMinimapWindowMove)
      window.removeEventListener('pointerup', endMinimapDrag)
      window.removeEventListener('pointercancel', endMinimapDrag)
      minimapWrapRef.current?.classList.remove('dragging')
      if (drag.moved) {
        // 吞掉拖拽松手后紧随的 click（防止误触发「点击小地图跳转画布」）
        minimapClickSuppressRef.current = true
        // 以指针终态重算并持久化（与 move 同一 clamp 公式，避免 state 异步时序）
        const container = minimapWrapRef.current?.parentElement
        if (container) {
          const pos = clampMinimapPos(
            drag.origLeft + (e.clientX - drag.startX),
            drag.origTop + (e.clientY - drag.startY)
          )
          setMinimapPos(pos)
          setMinimapPosPref(pos)
        }
      }
    },
    [onMinimapWindowMove, clampMinimapPos]
  )

  // 组件卸载时清理拖拽监听（拖拽中途离开编辑器）
  useEffect(() => {
    return () => {
      window.removeEventListener('pointermove', onMinimapWindowMove)
      window.removeEventListener('pointerup', endMinimapDrag)
      window.removeEventListener('pointercancel', endMinimapDrag)
    }
  }, [onMinimapWindowMove, endMinimapDrag])

  const onMinimapPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return // 仅左键拖拽（中/右键留给画布平移等既有手势）
    // 防呆：小地图与画布 pane 同级本不会触发画布平移，stopPropagation 兜底结构变化
    e.stopPropagation()
    const el = minimapWrapRef.current
    const container = el?.parentElement
    if (!el || !container) return
    const wrap = el.getBoundingClientRect()
    const crect = container.getBoundingClientRect()
    minimapDragRef.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      origLeft: wrap.left - crect.left,
      origTop: wrap.top - crect.top,
      moved: false,
    }
    el.classList.add('dragging')
    window.addEventListener('pointermove', onMinimapWindowMove)
    window.addEventListener('pointerup', endMinimapDrag)
    window.addEventListener('pointercancel', endMinimapDrag)
  }

  /** 重置位置：回到默认右下角（bottom:84/right:12）并清除记忆；正常滑回、reduced-motion 直跳 */
  const resetMinimapPos = () => {
    minimapClickSuppressRef.current = false
    setMinimapPos(null)
    setMinimapPosPref(null)
  }

  const onMinimapClick = (_e: React.MouseEvent, pos: { x: number; y: number }) => {
    if (minimapClickSuppressRef.current) {
      minimapClickSuppressRef.current = false
      return
    }
    setCenter(pos.x, pos.y, { zoom: getZoom() || 1, duration: 300 })
  }

  return (
    <FlowNodeActionsContext.Provider value={flowNodeActions}>
      <div className="flex h-full">
        {/* 左侧节点库（可折叠；自身滚动，不撑高页面）——Run25-B：沉浸式全屏时整块隐藏（开关状态保留）
          Run33-D：开合动画——ds-side 宽度过渡 180ms + 内容 ds-fade-in/out；折叠后换 w-7 纵向页签 */}
      {!immersive && (
        <div className="relative flex h-full">
          <div
            data-testid="ds-side-left"
            className={`ds-side ds-side-left${palette.phase === 'open' ? ' ds-side-open' : palette.phase === 'closing' ? ' ds-side-closing' : ' ds-side-closed'}`}
          >
            {palette.phase === 'closed' ? (
              <button
                onClick={palette.open}
                className="ds-side-tab group flex h-full w-7 flex-col items-center gap-2 border-r border-[var(--border)] py-2 text-[var(--text-3)] transition-colors hover:bg-[var(--bg2)] hover:text-[var(--text)]"
                title="展开节点库"
                aria-label="展开节点库"
              >
                <svg width="10" height="10" viewBox="0 0 8 8" fill="none" className="transition-transform duration-150 group-hover:scale-110 group-active:scale-90">
                  <path d="M3 1l3 3-3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
                <span className="text-xs [writing-mode:vertical-lr] tracking-widest">节点库</span>
              </button>
            ) : (
              <div className={`h-full${palette.phase === 'open' ? ' ds-fade-in' : ' ds-fade-out'}`}>
                <NodePalette />
              </div>
            )}
          </div>
          {palette.phase === 'open' && (
            <button
              onClick={palette.close}
              className="group absolute -right-[9px] top-2 z-20 flex h-5 w-[18px] items-center justify-center rounded-r border border-l-0 border-[var(--border)] bg-[var(--bg2)] text-[var(--text-3)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)]"
              title="收起节点库"
              aria-label="收起节点库"
            >
              <svg width="8" height="8" viewBox="0 0 8 8" fill="none" className="transition-transform duration-150 group-hover:scale-110 group-active:scale-90">
                <path d="M5 1L2 4l3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          )}
        </div>
      )}

      {/* 画布 */}
      <div
        className={`ds-flow-canvas relative min-w-0 flex-1${branchLabelsOn ? '' : ' ds-hide-branch-labels'}${reconnecting ? ' ds-reconnecting' : ''}`}
        onDoubleClick={event => {
          if ((event.target as Element).classList.contains('react-flow__pane')) onPaneDoubleClick()
        }}
      >
        <ReactFlow
          onPaneClick={onPaneClick}
          nodes={canvasNodes}
          edges={edges}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onConnect={onConnect}
          isValidConnection={isValidConnection}
          /* Run33-B：连线重连——连线两端出现隐形拖点，拖到其他节点的同名/异名端口改连；
             onReconnectStart/End 提供视觉反馈（画布 .ds-reconnecting 类） */
          edgesReconnectable
          onReconnect={onReconnect}
          onReconnectStart={onReconnectStart}
          onReconnectEnd={onReconnectEnd}
          onNodeClick={onNodeClick}
          onEdgeClick={onEdgeClick}
          onNodeContextMenu={onNodeContextMenu}
          onSelectionContextMenu={onSelectionContextMenu}
          onPaneContextMenu={onPaneContextMenu}
          onNodeMouseEnter={onNodeMouseEnter}
          onNodeMouseLeave={onNodeMouseLeave}
          onNodeDoubleClick={onNodeDoubleClick}
          onNodeDragStart={onNodeDragStart}
          onNodeDrag={onNodeDrag}
          onNodeDragStop={onNodeDragStop}
          /* Run22-C：框选拖拽期间隐藏多选浮动工具栏（避免拖拽中被工具栏拦截） */
          onSelectionStart={() => {
            setSelecting(true)
          }}
          onSelectionEnd={() => {
            setSelecting(false)
          }}
          onMove={(_e, vp) => syncZoomPct(vp.zoom)}
          onMoveEnd={(_e, vp) => {
            if (showingResult && _e) movedDuringResult.current = true
            if (!showingResult || movedDuringResult.current) onMoveEnd(_e, vp)
            syncZoomPct(vp.zoom)
          }}
          /* P1-4：节点库拖拽入画布（此前 drop 只在节点库自身生效） */
          onDragOver={onPaneDragOver}
          onDrop={onPaneDrop}
          nodeTypes={nodeTypes}
          snapToGrid
          snapGrid={SNAP_GRID}
          minZoom={0.2}
          maxZoom={2.5}
          /* 手势（问题2）：触控板双指滚动 = 平移（跟手）、捏合 = 缩放；鼠标点击拖动 = 平移、Ctrl+滚轮 = 缩放 */
          panOnScroll
          zoomOnPinch
          zoomOnScroll={false}
          /* P0-3：双击交互完全由自定义逻辑接管（节点→1:1聚焦 / 空白→适应画布），禁用内置双击放大 */
          zoomOnDoubleClick={false}
          /* F2：内置键盘删除关闭（deleteKeyCode=Backspace 在 document 级监听，搜索开启时焦点在结果行按钮上会误删）。
             删除统一走 FlowCanvas 自定义 deleteSelected（含撤销栈 + 搜索开启期间让位守卫） */
          deleteKeyCode={null}
          /* 多选（Run 12）：左键拖动 = 框选多选，中键/右键拖动 = 平移 */
          selectionOnDrag
          panOnDrag={[1, 2]}
          /* H4：空格键临时平移（React Flow 原生 panActivationKeyCode；按住空格时左键拖动 = 平移，
             与 selectionOnDrag 框选不冲突——框架内部按激活键优先） */
          panActivationKeyCode="Space"
          proOptions={{ hideAttribution: true }}
        >
          {/* H4：画布背景三档（设置页 S1 + prefs 持久化）——
             点阵（默认，单层 16px 圆点）/ 网格（保留原有双层：64px 细线 + 16px 圆点）/ 无 */}
          {canvasBg === 'grid' ? (
            <>
              <Background id="ds-bg-lines" variant={BackgroundVariant.Lines} gap={64} lineWidth={1} color="var(--canvas-line)" />
              <Background id="ds-bg-dots" variant={BackgroundVariant.Dots} gap={16} size={1} color="var(--canvas-dot)" />
            </>
          ) : canvasBg === 'dots' ? (
            <Background id="ds-bg-dots" variant={BackgroundVariant.Dots} gap={16} size={1} color="var(--canvas-dot)" />
          ) : null}
          {/* 问题10：自定义中文缩放控件（放大 / 缩小 / 适应画布 + C1 缩放百分比显示与预设），替代默认英文 Controls */}
          <div className="ds-zoom-controls">
            <CustomControls
              zoomPct={zoomPct}
              onZoomIn={() => zoomIn()}
              onZoomOut={() => zoomOut()}
              onFit={() => fitView({ minZoom: 0.5, maxZoom: 1.5, padding: 0.1, duration: 300 })}
              onZoomTo={zoomToPreset}
              autoCollapse={controlsAutoCollapse}
            />
          </div>

          {/* Run20-A：拖动对齐辅助线（ViewportPortal 渲染进视口变换层——画布坐标直用；
              1/zoom 反缩放保证任何缩放级别下都是 1 物理像素细线） */}
          {guideLines.length > 0 && (
            <ViewportPortal>
              {guideLines.map((g) =>
                g.axis === 'x' ? (
                  <div
                    key={`guide-x-${g.value}`}
                    className="ds-guide-line"
                    style={{ left: g.value, top: 0, width: 1 / viewport.zoom, height: '100%' }}
                  />
                ) : (
                  <div
                    key={`guide-y-${g.value}`}
                    className="ds-guide-line"
                    style={{ top: g.value, left: 0, height: 1 / viewport.zoom, width: '100%' }}
                  />
                )
              )}
            </ViewportPortal>
          )}
          {minimapOn && (
            /* Run33-A：小地图可拖拽重定位——外层 ds-minimap-wrap 承载拖拽/重置（position 由
             * 记忆位置 left/top 或默认 bottom:84/right:12 决定）；内层 MiniMap 仅渲染内容
             * （position:static + margin:0 平铺进包裹层，尺寸固定 MINIMAP_W/H 供 clamp 计算）。
             * pannable 移除：拖拽手势改为移动小地图自身，防误触发画布平移；点击仍跳转画布。 */
            <div
              ref={minimapWrapRef}
              data-testid="ds-minimap-wrap"
              className="ds-minimap-wrap"
              style={minimapPos ? { left: minimapPos.left, top: minimapPos.top } : MINIMAP_DEFAULT}
              onPointerDown={onMinimapPointerDown}
            >
              <MiniMap
                position="top-left"
                pannable={false}
                zoomable
                /* 问题3：点击缩略图 → 画布跳转到对应位置（拖拽位移 < 阈值才视为点击） */
                onClick={onMinimapClick}
                /* UI-T6：按节点类型强调色着色（与卡片一致）+ 圆角遮罩 + 深色主题边框 */
                className="ds-minimap"
                style={{ position: 'static', margin: 0, width: MINIMAP_W, height: MINIMAP_H }}
                nodeColor={(n) => nodeAccent((n.data as RFNodeData)?.nodeType)}
                nodeStrokeColor="rgba(255,255,255,0.14)"
                nodeStrokeWidth={1}
                nodeBorderRadius={6}
                maskColor="rgba(21, 21, 23, 0.72)"
                maskStrokeColor="rgba(59, 130, 246, 0.35)"
              />
              {/* Run33-A：重置位置小入口（回到默认右下角 bottom:84/right:12，清除记忆；hover 小地图显现） */}
              <button
                data-testid="ds-minimap-reset"
                title="重置小地图位置"
                aria-label="重置小地图位置"
                className="ds-minimap-reset"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation()
                  resetMinimapPos()
                }}
              >
                <svg width="10" height="10" viewBox="0 0 16 16" fill="none">
                  <path
                    d="M2 8a6 6 0 0 1 10.2-4.2M14 8a6 6 0 0 1-10.2 4.2M12.2 1v3h-3M3.8 15v-3h3"
                    stroke="currentColor"
                    strokeWidth="1.6"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
              </button>
            </div>
          )}
        </ReactFlow>

        {nodeCount > 0 && (
          <div className="pointer-events-none absolute bottom-3 left-1/2 z-10 -translate-x-1/2">
            <div className="ds-canvas-hud" data-testid="ds-canvas-hud">
              <span>
                节点 <b>{nodeCount}</b>
              </span>
              <i />
              <span>
                连线 <b>{edgeCount}</b>
              </span>
              {multiSelNodes.length > 0 && (
                <>
                  <i />
                  <span>
                    选中 <b>{multiSelNodes.length}</b>
                  </span>
                </>
              )}
              <i />
              <span>
                <b>{Math.round(zoomPct)}%</b>
              </span>
            </div>
          </div>
        )}

        {/* Run22-C：多选 ≥2 节点 → 选区上方浮动对齐/分布工具栏（一键作用于整个选区）。
         * 渲染在画布容器内（flowToScreenPosition 屏幕坐标），zIndex 高于节点层；
         * 锁定/禁用节点不位移但参与几何参考，点击按钮不落画布（stopPropagation 防清选区）。 */}
        {multiSelToolbar && !draggingRef.current && !selecting && !ctxMenu && !convertMenu && (
          <div
            data-testid="ds-multiselect-toolbar"
            className="ds-pop absolute z-40 flex -translate-x-1/2 items-center gap-0.5 rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_94%,transparent)] px-1.5 py-1 shadow-[0_10px_32px_rgba(0,0,0,0.5),0_2px_8px_rgba(0,0,0,0.35),inset_0_1px_0_rgba(255,255,255,0.06)] backdrop-blur-xl"
            style={{ left: multiSelToolbar.x, top: multiSelToolbar.y - 10 }}
            onClick={(e) => e.stopPropagation()}
            onMouseDown={(e) => e.stopPropagation()}
            onContextMenu={(e) => e.stopPropagation()}
          >
            {ALIGN_ACTIONS.map((a) => (
              <button
                key={a.key}
                data-testid={`align-${a.key}`}
                title={a.label}
                aria-label={a.label}
                onClick={() => alignSelection(a.key)}
                className="flex h-7 w-7 items-center justify-center rounded-md text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_8%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_12%,transparent)]"
              >
                <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
                  <path d={a.icon} stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>
            ))}
            <div className="mx-0.5 h-4 w-px bg-[var(--border)]" />
            {DISTRIBUTE_ACTIONS.map((d) => (
              <button
                key={d.key}
                data-testid={`distribute-${d.key}`}
                title={d.label}
                aria-label={d.label}
                onClick={() => distributeSelection(d.key)}
                className="flex h-7 w-7 items-center justify-center rounded-md text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_8%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_12%,transparent)]"
              >
                <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
                  <path d={d.icon} stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>
            ))}
          </div>
        )}

        {/* 画布纯色（用户偏好：不要渐变色；原 vignette 已移除） */}

        {/* Run 13：节点悬浮数据预览（hover 显示前 5 行；关闭「试运行结果」叠加时不显示） */}
        {runResultOn && !resultChanged && hoverNode && runResult?.node_outputs?.[hoverNode.id] && (
          <HoverPreview
            data={runResult.node_outputs[hoverNode.id]}
            label={nodeLabelById?.[hoverNode.id] ?? hoverNode.id}
            x={hoverNode.x}
            y={hoverNode.y}
            onEnter={cancelHoverClose}
            onClose={() => setHoverNode(null)}
          />
        )}

        {/* F2：Ctrl+F 画布节点搜索（名称/类型/数据源过滤，↑↓选择 Enter 定位，Esc 关闭） */}
        {searchOpen && (
          <NodeSearchBar
            query={searchQuery}
            onQueryChange={setSearchQuery}
            matches={searchMatches}
            selectedIndex={searchIndex}
            inputRef={searchInputRef}
            listRef={searchListRef}
            onMove={moveSearchIndex}
            onSelect={selectSearchItem}
            onClose={() => {
              setSearchOpen(false)
              searchInputRef.current?.blur()
            }}
          />
        )}

        {/* Run 13：快捷键面板（Ctrl+/） */}
        {shortcutsOpen && (
          <div
            className="absolute inset-0 z-40 flex items-center justify-center bg-black/40"
            onClick={() => setShortcutsOpen(false)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                setShortcutsOpen(false)
                e.stopPropagation()
              }
            }}
          >
            <div
              className="w-[440px] overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--bg1)] shadow-2xl"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-2.5">
                <span className="text-[13px] font-semibold text-[var(--text)]">快捷键速查</span>
                <button onClick={() => setShortcutsOpen(false)} className="btn btn-ghost px-2 py-1 text-[11px]">
                  关闭
                </button>
              </div>
              <div className="max-h-[60vh] overflow-y-auto p-4">
                <ShortcutTable
                  groups={[
                    {
                      title: '画布',
                      items: [
                        ['Ctrl/⌘ + F', '搜索并定位节点'],
                        ['↑ / ↓ / Enter', '搜索结果中移动高亮 / 定位跳转'],
                        ['? / Ctrl/⌘ + /', '打开 / 关闭快捷键速查'],
                        ['Ctrl + 滚轮', '缩放画布'],
                        ['Space + 左键拖拽', '临时平移画布'],
                        ['双击空白', '适应画布'],
                        ['右键空白', '粘贴 / 自动整理 / 适应画布 / 缩放预设'],
                        ['Esc', '取消选中 / 关闭浮层'],
                      ],
                    },
                    {
                      title: '编辑',
                      items: [
                        ['Ctrl/⌘ + Z', '撤销'],
                        ['Ctrl/⌘ + Shift + Z / Y', '重做'],
                        ['Ctrl/⌘ + C / V', '复制 / 粘贴选中'],
                        ['Ctrl/⌘ + D', '快速复制（复制并粘贴）'],
                        ['Delete / Backspace', '删除选中'],
                        ['Ctrl/⌘ + S', '保存流程'],
                        ['Ctrl/⌘ + Shift + L', '自动整理布局'],
                      ],
                    },
                    {
                      title: '运行',
                      items: [
                        ['Ctrl/⌘ + Enter', '试运行'],
                        ['Ctrl/⌘ + Shift + S', '发布'],
                      ],
                    },
                    {
                      title: '节点操作',
                      items: [
                        ['单击节点', '选中并打开属性面板'],
                        ['左键拖拽', '框选多选'],
                        ['右键节点', '复制 / 删除 / 断开连线 / 转换为…'],
                        ['/（选中节点）', '就地转换为其他节点类型（可过滤）'],
                      ],
                    },
                  ]}
                />
              </div>
            </div>
          </div>
        )}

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
                    className="flex h-4 w-4 items-center justify-center rounded hover:bg-white/25 hover:text-[var(--text-danger)]"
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

        {/* 节点右键菜单（锁定/解锁 · 复制 / 删除 / 断开全部连线 / 复制节点 ID）——UI-T6：T2 Menu 风格（圆角 + 毛玻璃 + ds-pop 入场） */}
        {ctxMenu?.kind === 'node' &&
          (() => {
            // W4：菜单「锁定/解锁」作用于整个选区（右键已选中节点时保留多选）：
            // 全锁 → 解锁；全未锁 / 混合 → 全部锁定。
            const selNodes = nodes.filter((n) => n.selected)
            const hasCtx = selNodes.some((n) => n.id === ctxMenu.nodeId)
            const targets = hasCtx
              ? selNodes
              : [...selNodes, nodes.find((n) => n.id === ctxMenu.nodeId)].filter((n): n is Node => Boolean(n))
            const allLocked = targets.length > 0 && targets.every((n) => lockedRef.current[n.id])
            // Run32-C：菜单「禁用/启用」作用于整个选区（全禁 → 启用；其余 → 禁用）
            const allDisabled = targets.length > 0 && targets.every((n) => (n.data as RFNodeData).disabled === true)
            return (
          <div
            className="ds-pop fixed z-50 w-44 overflow-hidden rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_92%,transparent)] py-1 shadow-[0_16px_48px_rgba(0,0,0,0.6),0_2px_8px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,255,255,0.05)] backdrop-blur-xl"
            style={{ left: Math.min(ctxMenu.x, (window.innerWidth || 1200) - 190), top: Math.min(ctxMenu.y, (window.innerHeight || 800) - 290) }}
            onClick={(e) => e.stopPropagation()}
          >
            <button
              onClick={() => toggleLock(new Set(targets.map((n) => n.id)))}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <rect x="3" y="7" width="10" height="7" rx="1.5" stroke="currentColor" strokeWidth="1.4" />
                {allLocked ? (
                  <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                ) : (
                  <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                )}
              </svg>
              {allLocked ? '解锁' : '锁定'}
            </button>
            {/* Run32-C：禁用/启用（跳过执行 + 输出空帧 + skipped 标记；语义变更进 undo 历史） */}
            <button
              data-testid="menu-toggle-enabled"
              onClick={() => toggleNodeDisabled(new Set(targets.map((n) => n.id)))}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M8 1.5V8" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                <path d="M4.3 3.6a5.5 5.5 0 1 0 7.4 0" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                {!allDisabled && <path d="M2.5 8h11" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />}
              </svg>
              {allDisabled ? '启用' : '禁用'}
            </button>
            <div className="my-1 border-t border-[var(--border)]" />
            {/* Run22-C：对齐 / 等距分布（多选 ≥2 时作用于整个选区；锁定/禁用节点不位移但参与几何参考） */}
            <button
              data-testid="menu-toggle-align"
              onClick={() => {
                setCtxAlignMenu({ x: Math.min(ctxMenu.x + 176, (window.innerWidth || 1200) - 168), y: ctxMenu.y })
                setConvertMenu(null)
              }}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M2 8h12 M5 4l-3 4 3 4 M14 4l-3 4 3 4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              对齐 / 分布
            </button>
            <button
              onClick={() => copyNodeFromMenu(ctxMenu.nodeId)}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M5 5h9v9H5z M2 11V2h9" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
              复制
            </button>
            <button
              onClick={() => {
                setSelected({ kind: 'node', id: ctxMenu.nodeId })
                deleteSelected()
                setCtxMenu(null)
              }}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[color-mix(in_srgb,var(--danger)_65%,white)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,var(--danger)_12%,transparent)] active:bg-[color-mix(in_srgb,var(--danger)_18%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M2 4h12 M6 4V2h4v2 M4 4l1 10h6l1-10" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
              删除
            </button>
            <button
              onClick={() => disconnectNode(ctxMenu.nodeId)}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M8 1v6M8 8l4-4M8 8L4 4M8 8l4 4M8 8L4 12" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
              断开所有连线
            </button>
            <div className="my-1 border-t border-[var(--border)]" />
            {/* H2：节点类型就地转换（一级平铺菜单，不嵌套） */}
            <button
              onClick={() => {
                setConvertMenu({ x: ctxMenu.x, y: ctxMenu.y, nodeId: ctxMenu.nodeId })
                setCtxMenu(null)
              }}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M13.5 5a5.5 5.5 0 0 0-10-2M2.5 11a5.5 5.5 0 0 0 10 2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                <path d="M13.5 1.5V5h-3.5M2.5 14.5V11h3.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              转换为…
            </button>
            <div className="my-1 border-t border-[var(--border)]" />
            <button
              onClick={() => copyNodeId(ctxMenu.nodeId)}
              title="调试用：把节点内部 ID 复制到剪贴板"
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M3 3h6l4 4v6H3z M9 3v4h4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
              复制节点 ID
            </button>
          </div>
            )
          })()}

        {/* Run22-C：右键「对齐 / 分布」飞出于菜单（6 对齐 + 2 等距分布，作用于整个选区；
         * 锁定/禁用节点不位移但参与几何参考；点击动作后随主菜单一起关闭） */}
        {ctxAlignMenu && ctxMenu?.kind === 'node' && (
          <div
            data-testid="ds-align-flyout"
            className="ds-pop fixed z-50 w-40 overflow-hidden rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_92%,transparent)] py-1 shadow-[0_16px_48px_rgba(0,0,0,0.6),0_2px_8px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,255,255,0.05)] backdrop-blur-xl"
            style={{ left: ctxAlignMenu.x, top: Math.min(ctxAlignMenu.y, (window.innerHeight || 800) - 360) }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-3 pb-1 pt-1.5 text-[10px] font-medium text-[var(--text-3)]">对齐</div>
            {ALIGN_ACTIONS.map((a) => (
              <button
                key={a.key}
                data-testid={`menu-align-${a.key}`}
                onClick={() => {
                  alignSelection(a.key)
                  setCtxMenu(null)
                  setCtxAlignMenu(null)
                }}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
              >
                <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                  <path d={a.icon} stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
                {a.label}
              </button>
            ))}
            <div className="my-1 border-t border-[var(--border)]" />
            <div className="px-3 pb-1 pt-1.5 text-[10px] font-medium text-[var(--text-3)]">等距分布</div>
            {DISTRIBUTE_ACTIONS.map((d) => (
              <button
                key={d.key}
                data-testid={`menu-distribute-${d.key}`}
                onClick={() => {
                  distributeSelection(d.key)
                  setCtxMenu(null)
                  setCtxAlignMenu(null)
                }}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
              >
                <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                  <path d={d.icon} stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
                {d.label}
              </button>
            ))}
          </div>
        )}

        {/* H2：节点类型转换菜单（/ 斜杠菜单与右键「转换为…」共用；跟随节点/光标位置，T2 Menu 毛玻璃） */}
        {convertMenu &&
          (() => {
            const target = nodes.find((n) => n.id === convertMenu.nodeId)
            if (!target) return null
            return (
              <ConvertNodeMenu
                x={convertMenu.x}
                y={convertMenu.y}
                currentType={(target.data as RFNodeData).nodeType}
                onSelect={(type) => convertNodeTo(convertMenu.nodeId, type)}
                onClose={() => setConvertMenu(null)}
              />
            )
          })()}

        {/* 空画布引导（问题7：0 节点时中央提示 + 模板入口；P1-4：淡入淡出 + 纯色卡片 + 模板预览） */}
        {dsl && guideVisible && (
          <div
            className={`pointer-events-none absolute inset-0 z-10 flex items-center justify-center transition-opacity duration-300 ${
              nodeCount === 0 ? 'opacity-100' : 'pointer-events-none opacity-0'
            }`}
          >
            <div
              className={`pointer-events-auto relative mx-6 w-[360px] rounded-2xl border border-[var(--border-accent)] bg-[var(--bg1)] p-px shadow-[var(--shadow-high)] ${
                nodeCount === 0 ? 'ds-pop' : ''
              }`}
            >
              <div className="rounded-[15px] bg-[var(--bg1)]/95 p-6 text-center">
                <div className="ds-guide-glow mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-[var(--accent-soft)] ring-1 ring-[var(--border-accent)]">
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
                    <path d="M4 17 L10 7 L15 13 L20 5" stroke="var(--text-info)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </div>
                <h2 className="text-base font-semibold text-[var(--text)]">新建数据流程</h2>
                <div className="mt-4 space-y-2.5">
                  <button
                    onClick={() => window.dispatchEvent(new CustomEvent('datasail:apply-template', { detail: 'query-filter-output' }))}
                    className="w-full rounded-lg bg-[var(--accent)] px-3 py-2 text-[13px] font-semibold text-white shadow-[var(--shadow-glow)] transition-all hover:bg-[var(--accent-hover)] active:scale-[0.98]"
                  >
                    查询 → 过滤 → 输出
                  </button>
                  <button
                    onClick={() => window.dispatchEvent(new CustomEvent('datasail:apply-template', { detail: 'constant-output' }))}
                    className="w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg2)] px-3 py-2 text-[13px] font-medium text-[var(--text)] transition-all hover:border-[var(--border-strong)] hover:bg-[var(--bg3)] active:scale-[0.98]"
                  >
                    常量数据 → 输出
                  </button>
                </div>
                {/* M7：模板胶囊行（小入口，样式复用 EmptyState capsuleClass；事件由 FlowEditorPage 统一处理） */}
                <div className="mt-4 flex flex-wrap items-center justify-center gap-1.5 border-t border-[var(--border)] pt-3">
                  <button
                    type="button"
                    className={capsuleClass}
                    title="打开场景模板库，按分类挑选完整流程"
                    onClick={() => window.dispatchEvent(new Event('datasail:open-template-picker'))}
                  >
                    模板库
                  </button>
                  <button
                    type="button"
                    className={capsuleClass}
                    title="导入 .flow.json 流程包（含字段字典/备注）"
                    onClick={() => window.dispatchEvent(new Event('datasail:import-flow'))}
                  >
                    导入 .flow.json
                  </button>
                  <button
                    type="button"
                    className={capsuleClass}
                    title="查看 18 节点思维链基准示例（官方文档）"
                    onClick={() => window.dispatchEvent(new Event('datasail:open-examples'))}
                  >
                    查看示例
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* 画布空白右键菜单（粘贴 / 自动整理 / 适应画布 / 缩放预设）——UI-T6：T2 Menu 风格 */}
        {ctxMenu?.kind === 'canvas' && (
          <div
            className="ds-pop fixed z-50 w-44 overflow-hidden rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_92%,transparent)] py-1 shadow-[0_16px_48px_rgba(0,0,0,0.6),0_2px_8px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,255,255,0.05)] backdrop-blur-xl"
            style={{ left: Math.min(ctxMenu.x, (window.innerWidth || 1200) - 190), top: Math.min(ctxMenu.y, (window.innerHeight || 800) - 200) }}
            onClick={(e) => e.stopPropagation()}
          >
            <button
              onClick={() => {
                pasteNodes()
                setCtxMenu(null)
              }}
              disabled={!clipboardRef.current}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)] disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-[var(--text-2)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M4 2h6l2 2v8H4z M10 2v2h2 M7 6v5 M5 8.5h4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
              粘贴
              <span className="ml-auto text-[10px] text-[var(--text-3)]">Ctrl+V</span>
            </button>
            <button
              onClick={() => {
                runAutoLayout()
                setCtxMenu(null)
              }}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M2 2h5v5H2z M9 2h5v5H9z M2 9h5v5H2z M9 9h5v5H9z" stroke="currentColor" strokeWidth="1.4" />
              </svg>
              自动整理
            </button>
            <button
              onClick={() => {
                fitView({ minZoom: 0.5, maxZoom: 1.5, padding: 0.1, duration: 300 })
                setCtxMenu(null)
              }}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 opacity-70">
                <path d="M2 6V2h4 M14 6V2h-4 M2 10v4h4 M14 10v4h-4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
              适应画布
            </button>
            <div className="my-1 border-t border-[var(--border)]" />
            <div className="flex items-center px-2 py-1">
              <span className="px-1 text-[10px] text-[var(--text-3)]">缩放</span>
              <div className="ml-auto flex gap-1">
                <button
                  onClick={() => {
                    zoomTo(0.5, { duration: 200 })
                    setCtxMenu(null)
                  }}
                  className="rounded-md border border-[var(--border)] bg-[var(--bg3)] px-2 py-1 text-[11px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
                >
                  50%
                </button>
                <button
                  onClick={() => {
                    zoomTo(1, { duration: 200 })
                    setCtxMenu(null)
                  }}
                  className="rounded-md border border-[var(--border)] bg-[var(--bg3)] px-2 py-1 text-[11px] text-[var(--text-2)] transition-colors duration-100 hover:bg-[color-mix(in_srgb,white_5%,transparent)] hover:text-[var(--text)] active:bg-[color-mix(in_srgb,white_8%,transparent)]"
                >
                  100%
                </button>
              </div>
            </div>
          </div>
        )}

        {/* 画布数据概览 */}
        <div className="pointer-events-none absolute right-3 top-3 z-10 rounded-md border border-[var(--border)] bg-[var(--bg1)]/90 px-2.5 py-1.5 text-xs tabular-nums text-[var(--text-2)] shadow-lg backdrop-blur">
          {nodeCount} 节点 · {edgeCount} 连线
        </div>

        {/* Run33-E：运行中画布反馈——顶部进度条 + 全画布淡色遮罩（pointer-events-none 不拦截交互；
            动画走 CSS，prefers-reduced-motion 下自动禁用；运行结束随 runActive 一起卸载） */}
        {runActive && (
          <>
            <div
              data-testid="run-progress-bar"
              className="pointer-events-none absolute inset-x-0 top-0 z-30 h-[3px] overflow-hidden"
            >
              <div className="ds-run-progress-indicator h-full w-1/3" />
            </div>
            <div
              data-testid="run-overlay"
              className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center bg-black/20"
            >
              <div className="flex items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--bg1)]/90 px-4 py-1.5 text-xs text-[var(--text-2)] shadow-xl">
                <i
                  className="ds-pulse-dot inline-block"
                  style={{ background: '#3b82f6', '--accent-glow': 'rgba(59,130,246,0.5)' } as CSSProperties}
                />
                试运行中…
              </div>
            </div>
          </>
        )}
      </div>

      {/* 右侧属性面板（可折叠，拉通到底）——Run25-B：沉浸式全屏时整块隐藏（开关状态保留）
          Run33-D：开合动画同左节点库（ds-side 宽度过渡 180ms + 内容 ds-fade-in/out） */}
      {!immersive && (
        <div className="relative flex h-full">
          {panel.phase === 'open' && (
            <button
              onClick={panel.close}
              className="group absolute -left-[9px] top-2 z-20 flex h-5 w-[18px] items-center justify-center rounded-l border border-r-0 border-[var(--border)] bg-[var(--bg2)] text-[var(--text-3)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)]"
              title="收起属性面板"
              aria-label="收起属性面板"
            >
              <svg width="8" height="8" viewBox="0 0 8 8" fill="none" className="transition-transform duration-150 group-hover:scale-110 group-active:scale-90">
                <path d="M3 1l3 3-3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          )}
          <div
            data-testid="ds-side-right"
            className={`ds-side ds-side-right${panel.phase === 'open' ? ' ds-side-open' : panel.phase === 'closing' ? ' ds-side-closing' : ' ds-side-closed'}`}
          >
            {panel.phase === 'closed' ? (
              <button
                onClick={panel.open}
                className="ds-side-tab group flex h-full w-7 flex-col items-center gap-2 border-l border-[var(--border)] py-2 text-[var(--text-3)] transition-colors hover:bg-[var(--bg2)] hover:text-[var(--text)]"
                title="展开属性面板"
                aria-label="展开属性面板"
              >
                <svg width="10" height="10" viewBox="0 0 8 8" fill="none" className="transition-transform duration-150 group-hover:scale-110 group-active:scale-90">
                  <path d="M5 1L2 4l3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
                <span className="text-xs [writing-mode:vertical-lr] tracking-widest">属性</span>
              </button>
            ) : (
              <div className={`h-full${panel.phase === 'open' ? ' ds-fade-in' : ' ds-fade-out'}`}>
                <PropertyPanel
                  nodes={nodes}
                  edges={edges}
                  node={selectedNode}
                  edge={selectedEdge}
                  onUpdateNode={updateNode}
                  onUpdateEdgeCondition={updateEdgeCondition}
                  onDelete={deleteSelected}
                  fieldNotes={fieldNotes}
                  onOpenFieldNotes={onOpenFieldNotes}
                  upstreamFields={upstreamFields}
                  result={runResult}
                  resultChanged={resultChanged}
                  onInspectNode={onInspectNode}
                  onRun={onRun}
                  onFocusNode={focusNodeById}
                  inferFields={id => inferNodeFields(id, nodes, edges, new Set()) ?? []}
                  schemasByNode={schemasByNode}
                  flowId={flowId}
                  flows={flows}
                  nodeError={selectedNodeError}
                />
              </div>
            )}
          </div>
        </div>
      )}

      {/* C5 创建/编辑分组弹窗（命名 + 选色） */}
      {groupModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50" onClick={() => setGroupModal(null)}>
          <div className="w-80 rounded-xl border border-[var(--border)] bg-[var(--bg2)] p-4 shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="mb-3 text-sm font-semibold text-[var(--text)]">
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
              <div className="mt-2 text-[13px] text-(--text-2)">
                已选 {nodes.filter((n) => n.selected).length} 个节点
              </div>
            )}
            <div className="mt-4 flex justify-end gap-2">
              <button className="btn px-3 py-1.5 text-xs" onClick={() => setGroupModal(null)}>
                取消
              </button>
              <button
                className="rounded-md bg-[var(--accent)] px-3 py-1.5 text-xs font-medium text-white hover:bg-[var(--accent-active)]"
                onClick={confirmGroupModal}
              >
                {groupModal.mode === 'create' ? '创建' : '保存'}
              </button>
            </div>
          </div>
        </div>
      )}
      </div>
    </FlowNodeActionsContext.Provider>
  )
}

