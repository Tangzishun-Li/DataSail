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
  /**
   * W4：节点锁定（防误拖/误删/误复制）。纯前端权限标志：
   * 往返经 node.config.locked 持久化（不新增 DSL 字段、不碰后端）；
   * 锁定/解锁不进入 undo 历史（undo/redo 恢复快照后按 lockedRef 重新施加）。
   */
  locked?: boolean
  /**
   * Run32-C：节点禁用（disabled=true 时引擎跳过执行、输出空帧并标记 skipped）。
   * 随 DSL 顶层 disabled 字段往返：禁用才落盘 true，启用删除键（同 locked 模式）。
   * 兼容 Run21-D 遗留 enabled（enabled=false 视作禁用）。
   */
  disabled?: boolean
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
      return { method: 'GET', url: '', headers: {}, body: '', params: {}, data_path: '', timeout: 10, ssl_verify: true }
    case 'csv_source':
      return { csv_text: '', delimiter: ',', has_header: true }
    case 'excel_source':
      return { file_id: null, filename: '', sheet: '', has_header: true }
    case 'constant':
      return { fields: [], rows: [] }
    case 'join':
      return { left_node: '', right_node: '', join_type: 'inner', left_key: '', right_key: '', right_prefix: '', max_rows: 10000 }
    case 'union':
      return { operation: 'union' }
    case 'transform':
      return { operation: 'filter', rules: [] }
    case 'script':
      return { code: '' }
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
      return { text: '', color: 'yellow', font_size: 'md', width: 224, icon: '' }
    case 'subflow':
      return { target_flow_id: null }
    case 'notify':
      return { channel: 'wecom', url: '', template: '', max_messages: 20 }
    case 'form_source':
      return { form_id: null, mode: 'all', limit: 10000, fields: [], include_metadata: true, filter: '' }
    default:
      return {}
  }
}

/* ---------- H2：节点类型就地转换（/ 斜杠菜单 + 右键「转换为…」） ---------- */

/**
 * 转换时可「同名同语义」迁移的字段兼容组：
 * - params / timeout：SQL 源 ↔ HTTP 源（请求参数映射 + 执行超时语义一致）
 * - has_header：CSV ↔ Excel 源（首行表头）
 * 注意：start.params 是参数定义列表（[{name,type,required,…}]），与 SQL/HTTP 的
 * name→表达式映射形状不同，不迁移（重置为新类型默认值）。join/transform/chart/
 * note 等其余类型配置字段互不兼容，全部重置为默认（不残留旧字段，不报错）。
 */
const CONFIG_KEEP_GROUPS: Record<string, NodeType[]> = {
  params: ['sql_source', 'http_source'],
  timeout: ['sql_source', 'http_source'],
  has_header: ['csv_source', 'excel_source'],
}

/** 类型转换后的配置：先取新类型默认值，再按兼容组搬移可保留字段（旧字段不残留）。 */
export function convertNodeConfig(
  fromType: NodeType,
  toType: NodeType,
  config: Record<string, any>
): Record<string, any> {
  const next = nodeDefaults(toType)
  if (!config || typeof config !== 'object') return next
  for (const [field, types] of Object.entries(CONFIG_KEEP_GROUPS)) {
    if (types.includes(fromType) && types.includes(toType) && config[field] !== undefined) {
      next[field] = config[field]
    }
  }
  return next
}

/** 类型转换后的显示名：未改名（label 仍是旧类型默认名）→ 跟随新类型默认名；用户自定义名保留。 */
export function convertNodeLabel(fromType: NodeType, toType: NodeType, label: string): string {
  if (label === NODE_META[fromType].label) return NODE_META[toType].label
  return label
}

export function dslToRf(
  dsl: FlowDSL,
  datasources?: { id: number; name: string }[],
  flows?: { id: number; name: string }[],
): { nodes: RFNode[]; edges: RFEdge[] } {
  // P1-1：节点 id → 显示名（上游引用在卡片/面板上以显示名呈现，不再泄漏内部 id）
  const nodeNames: Record<string, string> = {}
  for (const n of dsl.nodes) nodeNames[n.id] = n.label || NODE_META[n.type].label
  const dsNames: Record<number, string> = {}
  for (const ds of datasources ?? []) dsNames[ds.id] = ds.name
  // B5：流程 id → 名称（子流程节点卡片显示引用流程名，不泄漏 #id）
  const flowNames: Record<number, string> = {}
  for (const f of flows ?? []) flowNames[f.id] = f.name

  const nodes: RFNode[] = dsl.nodes.map((n, i) => {
    // W4：锁定状态从 config.locked 读入（持久化走 config，零后端改动）；
    // 未锁定节点保持 undefined（rfToDsl 往返不补写，画布重建对比才不失配）
    const locked = n.config?.locked === true ? true : undefined
    // Run32-C：禁用状态从 DSL 顶层 disabled 读入（兼容 Run21-D 遗留 enabled=false）；
    // 启用节点保持 undefined（往返不补写）
    const disabled = n.disabled === true || n.enabled === false ? true : undefined
    return {
      id: n.id,
      type: 'flowNode',
      position: n.position ?? { x: 120 + (i % 4) * 60, y: 80 + Math.floor(i / 4) * 60 },
      // W4：锁定节点 draggable=false（React Flow 原生属性，拖动/组拖动均跳过）；
      // nopan 类防画布右键平移误判：非 draggable 节点指针事件会冒泡到 pane，
      // XYPanZoom 会把右键当成「空白处右键平移」触发画布菜单，盖掉节点菜单
      draggable: !locked,
      className: locked ? 'nopan' : undefined,
      data: {
        label: n.label || NODE_META[n.type].label,
        nodeType: n.type,
        config: n.config,
        locked,
        disabled,
        nodeNames,
        datasourceName: n.config?.datasource_id != null ? dsNames[n.config.datasource_id] : undefined,
        flowName: n.config?.target_flow_id != null ? flowNames[n.config.target_flow_id] : undefined,
      } as RFNodeData,
    }
  })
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
    let config = data.config || {}
    // W4：锁定状态随 config 持久化——只在需要写回时写：
    // 锁定（true）必须落盘；解锁（false）需清掉此前持久化的 true；
    // 从未参与锁定的节点（data.locked 为 undefined / false 且 config 无 locked）不补写，
    // 保证 rfToDsl 往返与 dslToRf 输出一致（画布重建对比不失配、不产生噪音字段）。
    if (data.locked === true || (data.locked === false && config.locked === true)) {
      config = { ...config, locked: data.locked }
    }
    const dslNode: FlowNode = {
      id: n.id,
      type: data.nodeType,
      label: data.label,
      config,
      position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
    }
    // Run32-C：禁用状态随 DSL 顶层 disabled 持久化——只在需要写回时写：
    // 禁用（true）必须落盘；重新启用（false）清掉此前持久化的 true；
    // 从未参与禁用的节点（data.disabled 为 undefined）不补写（往返与 dslToRf 一致）。
    if (data.disabled !== undefined) {
      dslNode.disabled = data.disabled
    }
    return dslNode
  })
  const flowEdges: FlowEdge[] = edges.map((e) => ({
    id: e.id,
    source: e.source,
    target: e.target,
    ...(e.label === '是' ? { condition: true } : e.label === '否' ? { condition: false } : {}),
  }))
  return { nodes: flowNodes, edges: flowEdges }
}
