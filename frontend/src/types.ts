// 与后端 DSL 对齐的类型定义
export type NodeType =
  | 'start'
  | 'sql_source'
  | 'http_source'
  | 'csv_source'
  | 'join'
  | 'transform'
  | 'branch'
  | 'output'
  | 'union'
  | 'constant'
  | 'script'

export type NodeCategory = 'input' | 'process' | 'output'

export interface FlowNode {
  id: string
  type: NodeType
  label: string
  config: Record<string, any>
  /** 画布坐标（前端持久化；后端 DSL 校验忽略该字段） */
  position?: { x: number; y: number }
}

export interface FlowEdge {
  id: string
  source: string
  target: string
  condition?: boolean
}

export interface FlowDSL {
  nodes: FlowNode[]
  edges: FlowEdge[]
  /**
   * 字段字典：字段名 → 中文名/业务备注（用户录入的"备份表"）。
   * 随 DSL 一起存取（后端校验只读 nodes/edges，多余键原样持久化）；
   * 在试运行结果表头、画布属性面板、节点编辑处可见。
   */
  field_notes?: Record<string, string>
}

export interface StartParam {
  name: string
  type: 'string' | 'integer' | 'float' | 'boolean' | 'json'
  required: boolean
  default: any
  description: string
}

export interface DataSource {
  id: number
  name: string
  db_type: string
  host: string
  port: number
  database: string
  username: string
  options: Record<string, any>
  owner_id?: number | null
}

// 当前登录用户（/api/auth/me）
export interface User {
  id: number
  username: string
  is_admin: boolean
  is_active: boolean
  created_at: string | null
}

export interface ApiKeyItem {
  id: number
  name: string
  key_prefix: string
  flow_id: number | null
  expires_at: string | null
  rate_limit_per_minute: number
  enabled: boolean
  owner_id?: number | null
}

export interface DebugResult {
  output: { records: any[]; count: number } | null
  duration_ms: number
  node_outputs: Record<string, { schema: { name: string; type: string }[]; records: any[] }>
}

export interface FlowRun {
  id: number
  flow_id: number | null
  version: string
  source: 'open' | 'debug' | 'schedule'
  status: 'ok' | 'error' | 'rate_limited'
  duration_ms: number
  error: string
  row_count: number
  params_keys: string[]
  created_at: string | null
}

export interface ScheduleItem {
  id: number
  name: string
  flow_id: number
  flow_name: string
  version: string
  cron: string
  params: Record<string, any>
  enabled: boolean
  next_run_at: string | null
  created_at: string | null
  updated_at: string | null
  owner_id?: number | null
}

export interface ScheduleRun {
  id: number
  version: string
  status: 'ok' | 'error' | 'rate_limited'
  duration_ms: number
  error: string
  row_count: number
  params_keys: string[]
  created_at: string | null
}

// ---------- 审计日志（D4：管理员可查关键操作留痕） ----------
export interface AuditLogItem {
  id: number
  user_id: number | null
  username: string
  action: string
  resource_type: string
  resource_id: number | null
  detail: Record<string, any>
  ip: string
  created_at: string | null
}

/** 操作 → 中文标签（与后端 action 取值对齐） */
export const AUDIT_ACTION_LABEL: Record<string, string> = {
  login: '登录',
  login_failed: '登录失败',
  logout: '登出',
  create: '创建',
  update: '编辑',
  publish: '发布',
  delete: '删除',
  duplicate: '复制',
  import: '导入',
  share_create: '生成分享',
  share_revoke: '撤销分享',
  enable: '启用',
  disable: '禁用',
}

/** 资源类型 → 中文标签（与后端 resource_type 取值对齐） */
export const AUDIT_RESOURCE_LABEL: Record<string, string> = {
  auth: '认证',
  flow: '流程',
  flow_share: '分享链接',
  datasource: '数据源',
  api_key: 'API Key',
  user: '用户',
  schedule: '定时任务',
}

// ---------- 运行监控统计 ----------
export interface StatsDaily {
  date: string
  runs: number
  success: number
  failed: number
  rate_limited: number
  avg_duration_ms: number
}

export interface StatsTopFlow {
  flow_id: number
  flow_name: string
  runs: number
  failures: number
  success_rate: number
  avg_duration_ms: number
}

export interface StatsSource {
  source: 'open' | 'debug' | 'schedule'
  runs: number
}

export interface StatsOverview {
  days: number
  window_start: string
  window_end: string
  summary: {
    runs: number
    success: number
    failed: number
    rate_limited: number
    success_rate: number
    avg_duration_ms: number
  }
  daily: StatsDaily[]
  top_flows: StatsTopFlow[]
  sources: StatsSource[]
}

export interface NodeMeta {
  label: string
  color: string
  category: NodeCategory
  description: string
}

// 节点元数据：颜色 / 分组 / 说明（前后端节点类型必须一致）
export const NODE_META: Record<NodeType, NodeMeta> = {
  start: { label: '开始', color: '#10b981', category: 'input', description: '声明请求参数（名称/类型/必填/默认值）' },
  sql_source: { label: '数据查询', color: '#3b82f6', category: 'input', description: 'SQL 查询外部数据库（只读）' },
  http_source: { label: 'HTTP 请求', color: '#ec4899', category: 'input', description: '调用外部 REST API，JSON 响应转为数据帧' },
  csv_source: { label: 'CSV 数据', color: '#6366f1', category: 'input', description: '粘贴 CSV 文本即成为数据源（无需建库）' },
  constant: { label: '常量数据', color: '#0ea5e9', category: 'input', description: '手工录入一组数据，供连接/合并使用' },
  join: { label: '表连接', color: '#06b6d4', category: 'process', description: '按 key 合并两个上游结果（inner/left）' },
  union: { label: '集合运算', color: '#14b8a6', category: 'process', description: '多路输入合并/交集/差集' },
  transform: { label: '数据转换', color: '#22c55e', category: 'process', description: '过滤/映射/聚合/去重/计算/排序/分页' },
  script: { label: '脚本计算', color: '#84cc16', category: 'process', description: '逐条表达式顺序求值，后一条可用前一条结果（专业模式）' },
  branch: { label: '条件分支', color: '#f59e0b', category: 'process', description: 'if/else 路由（是/否出边）' },
  output: { label: '输出', color: '#a78bfa', category: 'output', description: 'JSON 响应（字段裁剪/重命名）' },
}

export const NODE_CATEGORY_LABEL: Record<NodeCategory, string> = {
  input: '输入',
  process: '处理',
  output: '输出',
}
