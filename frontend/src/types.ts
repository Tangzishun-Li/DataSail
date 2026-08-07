// 与后端 DSL 对齐的类型定义
export type NodeType = 'sql_source' | 'transform' | 'branch' | 'output'

export interface FlowNode {
  id: string
  type: NodeType
  label: string
  config: Record<string, any>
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
}

export interface ApiKeyItem {
  id: number
  name: string
  key_prefix: string
  flow_id: number | null
  expires_at: string | null
  rate_limit_per_minute: number
  enabled: boolean
}

export interface DebugResult {
  output: { records: any[]; count: number } | null
  duration_ms: number
  node_outputs: Record<string, { schema: { name: string; type: string }[]; records: any[] }>
}

export const NODE_META: Record<NodeType, { label: string; color: string; description: string }> = {
  sql_source: { label: '数据源查询', color: '#3b82f6', description: 'SQL 查询外部数据库' },
  transform: { label: '数据转换', color: '#10b981', description: '过滤/映射/聚合/去重/计算' },
  branch: { label: '条件分支', color: '#f59e0b', description: 'if/else 路由' },
  output: { label: '输出', color: '#8b5cf6', description: 'JSON 响应（裁剪/重命名）' },
}
