// 与后端 DSL 对齐的类型定义
export type NodeType =
  | 'start'
  | 'sql_source'
  | 'http_source'
  | 'csv_source'
  | 'excel_source'
  | 'join'
  | 'transform'
  | 'branch'
  | 'output'
  | 'union'
  | 'constant'
  | 'script'
  | 'note'
  | 'chart'

  | 'validate'

  | 'window'

  | 'subflow'

  | 'notify'

  | 'form_source'

export type NodeCategory = 'input' | 'process' | 'output'

export interface FlowNode {
  id: string
  type: NodeType
  label: string
  config: Record<string, any>
  /** 画布坐标（前端持久化；后端 DSL 校验忽略该字段） */
  position?: { x: number; y: number }
  /**
   * Run32-C：节点禁用开关（disabled=true 时引擎跳过执行、输出空帧并标记 skipped）。
   * 缺省 = 启用（旧 DSL 无该字段行为不变）；前端往返时禁用才落盘，启用即删除键。
   * 兼容 Run21-D 遗留 enabled 字段（enabled=false ≡ disabled=true）。
   */
  disabled?: boolean
  /** Run21-D 遗留字段（只读兼容：旧流程 enabled=false 视作禁用） */
  enabled?: boolean
}

export interface FlowEdge {
  id: string
  source: string
  target: string
  condition?: boolean
}

/** 画布节点分组（C5：框选成组）。仅前端可视组织；可选字段，老流程不写 groups 行为不变。 */
export interface FlowGroup {
  id: string
  label: string
  color: string
  node_ids: string[]
  /** 折叠成标题条（视图状态，随 DSL 持久化） */
  collapsed?: boolean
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
  /** 节点分组（C5）：分组 id 唯一，node_ids 必须引用流程内存在的节点 */
  groups?: FlowGroup[]
}

export interface StartParam {
  name: string
  type: 'string' | 'integer' | 'float' | 'boolean' | 'json'
  required: boolean
  default: any
  description: string
}

/** 流程（列表/详情，与后端 FlowOut 对齐） */
export interface Flow {
  id: number
  name: string
  description: string
  current_version: string
  archived: boolean
  /** F9：星标收藏（列表置顶） */
  starred: boolean
  /** Run27-E：开放端口下架开关（True = 已下架，触发返回 409；调度/Webhook 不受影响） */
  open_disabled?: boolean
  /** Run31-D：流程标签（字符串列表；列表 chips 展示 + 顶部标签筛选条聚合；旧后端缺失 = 无标签） */
  tags?: string[]
  /** H6：回收站——非空 = 已软删除（仅回收站视图返回），恢复后清空 */
  deleted_at: string | null
  owner_id: number | null
  /** AFFiNE-M1：创建时间戳（列表双时间展示） */
  created_at: string | null
  updated_at: string | null
  /** AFFiNE-M1：节点数（后端由 DSL 实时推导；旧后端可能缺失） */
  node_count?: number
  /** 草稿中有可通过导入向导换表的节点。 */
  can_reuse_file?: boolean
  /** N3：最近一次运行聚合（流程列表「最近运行」列；无运行 = null） */
  last_run_id?: number | null
  last_run_status?: string | null
  last_run_at?: string | null
}

/** Run38-D：导入预览（dry-run）响应——确认导入前展示最终名/节点数/警告/数据源重映射明细 */
export interface ImportWarning {
  node_id: string
  message: string
}

export interface DatasourceRemap {
  /** 原引用展示名（数据源「名」(#id) 或 数据源 #id） */
  from: string
  /** 保留目标名，或「（已跳过）」= 引用被重置为空，导入后需重新选择 */
  to: string
}

export interface ImportPreview {
  /** 最终名（含重名冲突后缀预测） */
  name: string
  description: string
  node_count: number
  tags: string[]
  warnings: ImportWarning[]
  datasource_remaps: DatasourceRemap[]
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
  tags?: string[]
  /** Run40-E 数据源级脱敏：敏感字段名（精确列名或 glob，如 phone*），输出层打码 */
  mask_fields?: string[]
  owner_id?: number | null
  /** H3 健康状态：最近一次测试连接结果（null = 从未测试；失败也记录） */
  last_tested_at?: string | null
  last_test_ok?: boolean | null
  /** Run25-D：创建时间（列表表头排序用；后端 DataSourceOut 自 Run25-D 起暴露） */
  created_at?: string | null
}

/** Run42-D 数据源测试历史行（GET /api/datasources/{id}/test-history；倒序，默认最近 20 次） */
export interface DataSourceTestLog {
  id: number
  datasource_id: number
  /** 测试发生时间（与数据源 last_tested_at 同刻） */
  tested_at?: string | null
  /** 测试结果：true=成功 / false=失败 */
  ok: boolean
  /** 失败错误摘要（成功为空串；后端截断到 500 字符） */
  detail?: string
  /** 调用来源 IP（X-Forwarded-For 优先） */
  ip?: string
  created_at?: string | null
}

// 表结构浏览器（GET /api/datasources/{id}/tables）
export interface TableColumn {
  name: string
  type: string
  nullable: boolean
  primary_key: boolean
  default: any
}

export interface TableSchema {
  name: string
  row_count: number | null
  columns: TableColumn[]
}

/** Run52-B 表数据预览（GET /api/datasources/{id}/tables/{table}/preview） */
export interface TablePreview {
  columns: { name: string; type: string }[]
  rows: any[][]
  total: number | null
}

/** Excel/CSV 文件资产（Run 13：excel_source 节点数据来源，GET/POST /api/files） */
export interface FileAsset {
  id: number
  filename: string
  content_type: string
  size: number
  sheet_names: string[]
  created_at: string | null
  /** Run50-B：重命名/替换时间（存量库 NULL = 从未替换过；替换上传后刷新） */
  updated_at?: string | null
  /** 可见草稿或任一保留的发布版本直接引用该文件的流程数，按流程去重。 */
  ref_count?: number
}

/** 一个流程占一项。published_version 仅在最新发布版命中时有值。 */
export interface FileFlowReference {
  id: number
  name: string
  draft: boolean
  can_reuse: boolean
  published_version: string | null
  /** 包含最新发布版在内的所有命中版本，按发布时间从新到旧排列。 */
  published_versions: string[]
}

export interface FileUsageStep {
  flow_id: number
  name: string
  /** null 表示草稿。 */
  version: string | null
}

export interface FileImpact {
  /** 从直接引用文件的流程到调用它的上层流程，每条路径指向一个实际版本。 */
  parents: { path: FileUsageStep[]; available: boolean }[]
  endpoints: (FileUsageStep & {
    version: string
    state: 'active' | 'disabled' | 'archived' | 'deleted'
  })[]
  schedules: {
    id: number
    name: string
    flow_id: number
    flow_name: string
    version: string
    enabled: boolean
    via: 'direct' | 'downstream'
  }[]
  truncated: boolean
}

/** 只读替换预览。revision 仅供本轮确认时回传。 */
export interface FileReplacementPreview {
  revision: string
  current: FileAsset
  incoming: Pick<FileAsset, 'filename' | 'size' | 'content_type' | 'sheet_names'>
  added_sheets: string[]
  removed_sheets: string[]
  sheets: {
    name: string
    old_columns: string[]
    new_columns: string[]
    added_columns: string[]
    removed_columns: string[]
    warnings: string[]
  }[]
  flows: (FileFlowReference & { risks: string[] })[]
  impact?: FileImpact
  warnings: string[]
}

/** O5：文件被引用的流程列表（GET /api/files/{id}/refs 响应） */
export interface FileRefs {
  total: number
  flows: FileFlowReference[]
  current?: FileAsset
  impact?: FileImpact
  revision?: string
}

/** Run48-E：文件存储统计（GET /api/files/stats 响应，归属隔离：普通用户仅自己的文件） */
export interface FileStats {
  count: number
  total_bytes: number
  orphan_count: number
}

/** Run51-D：批量删除文件结果（POST /api/files/batch-delete 响应）——
 * skipped 为计数，details 逐条说明跳过原因（not_found / forbidden / referenced） */
export interface FileBatchDeleteResult {
  deleted: number
  skipped: number
  details: { id: number; filename: string | null; reason: string }[]
}

// 当前登录用户（/api/auth/me）
export interface User {
  id: number
  username: string
  nickname?: string | null
  email?: string | null
  is_admin: boolean
  is_active: boolean
  created_at: string | null
  /** W2 用户零登录追踪：最近一次登录成功时间（null = 从未登录，僵尸账号排查） */
  last_login_at?: string | null
  /** Run30-D 最后登录来源 IP（null = 从未登录；管理员识别异地/异常登录） */
  last_login_ip?: string | null
  /** Run41-A 两步验证：是否已启用（管理员列表据此显示 2FA 徽标与重置入口） */
  totp_enabled?: boolean
  /** Run45-D 强制 2FA 策略：全局开关状态（/auth/me 回显；设置页安全区提示条数据源） */
  require_2fa?: boolean
}

/** Run43-D 批量导入：成功行——明文密码仅创建响应返回一次，关闭弹窗后不可再见 */
export interface BatchImportCreatedUser {
  id: number
  username: string
  password: string
}

/** Run43-D 批量导入：失败行（row 为 1-based 行号，与前端预览行号一致） */
export interface BatchImportError {
  row: number
  reason: string
}

/** Run43-D 批量导入结果：逐行独立校验，单行失败不阻断整批 */
export interface BatchImportResult {
  created: BatchImportCreatedUser[]
  errors: BatchImportError[]
}

/** Run50-C 用户资产移交：可移交资产计数（GET /api/users/{id}/assets 预览与移交响应同口径） */
export interface UserAssetCounts {
  flows: number
  datasources: number
  keys: number
  files: number
  shares: number
  testcases: number
  schedules: number
  webhooks: number
}

/** Run50-C 用户资产移交结果 */
export interface UserTransferResult {
  ok: boolean
  from_user_id: number
  to_user_id: number
  counts: UserAssetCounts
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
  /** H2 使用审计：最近一次成功鉴权时间（null = 从未使用，僵尸 Key 排查） */
  last_used_at: string | null
  last_used_source?: string | null
  /** Run29-E：来源 IP 白名单（IPv4/CIDR 条目，如 ['10.0.0.0/8','192.168.1.5']；空数组 = 不限来源） */
  allow_ips: string[]
  /** Run35-D：多流程白名单（非空 = 只可调这 N 个流程；空 = 按 flow_id/全部兜底） */
  flow_ids: number[]
  created_at: string | null
}

/** Run24-C：某 Key 某自然日（Asia/Shanghai）调用次数（后端聚合返回） */
export interface ApiKeyUsageDaily {
  date: string
  total: number
}

/** Run24-C：某 Key 的调用量统计（GET /api/apikeys/usage 聚合返回） */
export interface ApiKeyUsageItem {
  api_key_id: number
  total: number
  success: number
  failed: number
  rate_limited: number
  first_used_at: string | null
  daily: ApiKeyUsageDaily[] // 近 7 天，旧→新
}

/** Run28-B：某 Key 单次调用记录（GET /api/apikeys/{key_id}/runs 明细行） */
export interface ApiKeyRunItem {
  run_id: number
  created_at: string | null
  flow_id: number | null
  flow_name: string
  version: string
  status: string // ok / error / rate_limited / running / cancelled
  duration_ms: number
  row_count: number
  error: string // 错误摘要全文（前端截断展示 + title 悬停）
}

/** Run28-B：某 Key 调用明细分页结果（items 新→旧） */
export interface ApiKeyRunList {
  items: ApiKeyRunItem[]
  total: number
}

/** input_row 从 1 开始计当前节点的输入记录，cells 指向参与运算的原表单元格。 */
export interface NodeIssue {
  message: string
  field?: string
  input_row?: number
  cells: import('./lib/fileImport').SourceCell[]
  truncated?: boolean
}

/** 单节点输出帧：schema + records；W1 起含截断标记（_truncated + warning 文案），W8 起含 mock 标记，E3 起含缓存命中标记 */
export interface NodeOutputFrame {
  schema: { name: string; type: string }[]
  records: any[]
  /** 服务端已在展示副本中打码的字段。旧版本的帧可能缺失此信息。 */
  _masked_columns?: string[]
  /** M4：该节点实际总行数（全量运行落库的是摘要，records 仅预览前 N 行） */
  row_count?: number
  /** M4：该节点执行状态（非试运行路径落库时携带，失败节点用红色标记；Run32-C 增 skipped） */
  status?: 'ok' | 'error' | 'skipped'
  /** M4：失败节点的错误信息（status=error 时展示） */
  error?: string
  issue?: NodeIssue
  /** Run32-C：该节点本次被禁用跳过执行（node_status=skipped，输出空帧） */
  skipped?: boolean
  /** W1：结果被 max_rows 截断时标记 + 提示文案 */
  _truncated?: boolean
  warning?: string
  /** W8：该节点本次是否使用示例数据 mock 模式 */
  mocked?: boolean
  /** E3：该节点本次是否命中结果缓存 */
  cached?: boolean
  /** Run60-F：HTTP 数据源响应元数据——出站请求状态码 */
  http_status?: number
  /** Run60-F：HTTP 数据源响应头（调试分页/限流关键头） */
  http_headers?: Record<string, string>
  /** Run60-F：HTTP 数据源请求耗时（毫秒） */
  http_elapsed_ms?: number
}

export interface DebugResult {
  /** 最终输出：普通输出节点为 {records,count}；图表节点为 {schema,records,chart} */
  output: {
    records: any[]
    count: number
    /** W1：结果被 max_rows 截断时标记 + 提示文案 */
    _truncated?: boolean
    warning?: string
    /** Run40-E：被脱敏的列名清单（输出层打码，前端列头 🔒 提示依据） */
    _masked_columns?: string[]
    chart?: {
      type: 'bar' | 'line' | 'pie'
      x: string
      x_values: (string | number)[]
      series: { field: string; label: string; values: (number | null)[] }[]
    }
  } | null
  duration_ms: number
  node_outputs: Record<string, NodeOutputFrame>
  /** Run 13：node_id -> ok/error/skipped（着色：绿/红/灰；Run32-C：skipped=禁用跳过） */
  node_status?: Record<string, 'ok' | 'error' | 'skipped'>
  status?: 'ok' | 'error' | 'cancelled'
  node_errors?: Record<string, string>
  /** Run 13：node_id -> 耗时 ms（运行详情瀑布） */
  node_durations?: Record<string, number>
  /** Run 13：多输出节点（node_id -> 最终输出） */
  outputs?: Record<string, { records: any[]; count: number } | any[] | null>
  /** K2：试运行执行失败时的错误原文（成功时为 undefined；前端据此 toast + 面板失败态） */
  error?: string | null
}

export interface FlowRun {
  id: number
  flow_id: number | null
  /** S2：列表行附带流程名（监控页最近运行展示；导出 CSV 用，流程已删时为 ""） */
  flow_name?: string
  /** 开放端口调用方 API Key id（试运行/定时/Webhook 为 null；列表行附带，详情页同形状） */
  api_key_id?: number | null
  version: string
  source: 'open' | 'debug' | 'schedule' | 'webhook' | 'rerun'
  /** L2：running=执行中（可取消）；cancelled=用户主动取消（终态） */
  status: 'ok' | 'error' | 'rate_limited' | 'running' | 'cancelled'
  duration_ms: number
  error: string
  row_count: number
  params_keys: string[]
  has_snapshot: boolean
  export_info?: { row_count: number; exported_rows: number; truncated: boolean }
  rerun_version?: string | null
  created_at: string | null
  /** Run 13 运行详情：完整入参 / 出参 / 节点耗时 */
  params?: Record<string, any> | null
  output?: any
  node_outputs?: Record<string, NodeOutputFrame> | null
  /** Run32-B：node_id -> 参数渲染后的最终 SQL（含参数真实值——敏感，仅 owner/管理员可见；老数据为 null） */
  node_sqls?: Record<string, string> | null
  node_durations?: Record<string, number> | null
  /** S2 运行详情快照：脱敏入参 / 输出预览；历史数据无快照 → null + has_detail=false */
  started_at?: string | null
  request_params_masked?: Record<string, any> | null
  output_preview?: any
  has_detail?: boolean
}

/** O2：Webhook 投递日志（GET /api/flows/{id}/webhook/deliveries，最近 20 条新→旧）。
 * 字段与后端 webhooks.py `_delivery_row` 对齐：每次投递尝试落一条，
 * status=success 表示该次尝试成功（response_snippet 为空）。 */
export interface WebhookDelivery {
  id: number
  webhook_id: number
  status: 'success' | 'failed'
  /** 第几次尝试（1 起；失败按 1s/5s/30s 退避重试，一次调用最多 4 条） */
  attempts: number
  latency_ms: number
  /** 该次尝试的 HTTP 状态（<400 视为成功）；成功尝试为 200 */
  response_status: number | null
  /** 失败原因片段（成功为空串） */
  response_snippet: string
  created_at: string | null
  /** Run36-B：该投递所属运行 id（手动重试复用其入参/版本；老记录为 null 不可重试） */
  run_id: number | null
  /** Run36-B：手动重试标记（非空 = 已被重试，前端隐藏「重试」按钮并显示「已重试」） */
  retried_at: string | null
}

/** O2：Webhook 投递日志（GET /api/flows/{id}/webhook/deliveries，分页新→旧，Run26-B 起）。 */
export interface DeliveryList {
  items: WebhookDelivery[]
  /** 该 webhook 的投递总条数（分页判断用） */
  total: number
  offset: number
  limit: number
}

/** Run37-C：投递详情（GET /api/flows/{id}/webhook/deliveries/{delivery_id}）——
 * 在列表字段基础上追加请求体快照与调用方 IP；列表端点保持轻量不含这两项，
 * 详情弹窗按需拉取。 */
export interface WebhookDeliveryDetail extends WebhookDelivery {
  /** 投递时快照的请求体（payload 原样 JSON 序列化，截断 ~2000 字符；老记录为 null） */
  request_body: string | null
  /** 调用方 IP（X-Forwarded-For 优先，直连地址兜底；老记录为 null） */
  ip: string | null
}

/** Run58-C：Webhook 投递按天趋势单日数据点（GET /api/flows/{id}/webhook/stats?days=）
 * 与后端 webhooks.py `webhook_delivery_stats` daily 对齐：上海自然日分桶
 * （与 stats.py _day_bucket 同口径），无投递日 attempts=0 补零保证连续。 */
export interface WebhookDailyItem {
  /** 上海自然日（YYYY-MM-DD） */
  date: string
  /** 当日投递尝试条数（含失败重试记录，与 total 口径一致） */
  attempts: number
  success: number
  failed: number
  /** 当日全部投递 latency 均值（ms，取整）；当日无投递为 0 */
  avg_latency_ms: number
}

/** Run49-E：Webhook 投递统计（GET /api/flows/{id}/webhook/stats）——健康度总览。
 * 字段与后端 webhooks.py `webhook_delivery_stats` 对齐：成功率 0..1（4 位小数）、
 * 平均耗时取整 ms、最近 24h 小计、最近失败时间与熔断计数（Run39-B 口径透传）。
 * Run58-C 扩展：days/daily 按天趋势（近 days 天，含今天；days ∈ {7,30}）。 */
export interface WebhookStats {
  /** 全部投递尝试条数（含失败重试记录，与投递列表 total 口径一致） */
  total: number
  success: number
  failed: number
  /** 非 success/failed 行数（当前版本恒 0，预留语义） */
  pending: number
  /** 成功率 0..1（4 位小数）；无投递为 0 */
  success_rate: number
  /** 平均耗时（ms，全部投递均值取整）；无投递为 0 */
  avg_latency_ms: number
  /** 最近 24h 窗口小计（created_at ≥ now-24h） */
  last_24h: { total: number; success: number; failed: number }
  /** 最近一条失败投递时间（ISO）；无失败为 null */
  last_failure_at: string | null
  /** Run39-B：连续失败计数（达阈值自动停用熔断；>0 时前端提示「接近熔断阈值」） */
  consecutive_failures: number
  /** Run58-C：按天趋势窗口（7|30，仅这两个值；其余 422） */
  days: number
  /** Run58-C：近 days 天（含今天）逐日投递量/成功率数据点，日期升序、逐日补零连续 */
  daily: WebhookDailyItem[]
}

// ---------- 版本对比（C4：DSL diff） ----------
export interface DslDiffChange {
  field: string
  /** 字段在对应版本不存在时省略该键 */
  before?: any
  after?: any
}

export interface DslDiffNode {
  id: string
  type: string
  label: string
  config?: Record<string, any>
  changes?: DslDiffChange[]
  output_columns?: { before: string[] | null; after: string[] | null }
}

export interface DslDiffEdge {
  id: string
  /** added/removed 边带 source/target/condition；modified 边仅带 before/after（后端形状） */
  source?: string
  target?: string
  condition?: boolean
  before?: { source: string; target: string; condition?: boolean }
  after?: { source: string; target: string; condition?: boolean }
}

export interface DslDiffResult {
  from_version: string
  to_version: string
  summary: {
    nodes_added: number
    nodes_removed: number
    nodes_modified: number
    edges_added: number
    edges_removed: number
    edges_modified: number
  }
  nodes: { added: DslDiffNode[]; removed: DslDiffNode[]; modified: DslDiffNode[] }
  edges: { added: DslDiffEdge[]; removed: DslDiffEdge[]; modified: DslDiffEdge[] }
}

/** 两次运行结果对比（D2） */
export interface RunDiffRow {
  state: 'added' | 'removed' | 'modified' | 'unchanged'
  old: Record<string, any> | null
  new: Record<string, any> | null
}

export interface RunDiff {
  run_id: number
  against_id: number
  summary: {
    old_row_count: number
    new_row_count: number
    added: number | null
    removed: number | null
    modified: number | null
    unchanged: number | null
    columns: string[]
    key: string | null
    full: boolean
    col_changed: string[]
  }
  rows: RunDiffRow[]
  note: string | null
}

// ---------- F7 站内通知（失败/预警事件，顶栏铃铛） ----------
export interface NotificationItem {
  id: number
  // Run41-E：row_change = 调度运行行数差异告警（数据对账）
  // Run44-B：schedule_skipped = 调度「跳过下一次运行」被 cron 触发消费
  // Run46-E：testcase_failed = 测试用例回归失败（一键回归 / 单用例运行）
  kind: 'schedule_failed' | 'schedule_auto_paused' | 'webhook_auto_disabled' | 'key_expiring' | 'run_failed' | 'system' | 'row_change' | 'schedule_skipped' | 'testcase_failed'
  title: string
  body: string
  flow_id: number | null
  schedule_id: number | null
  read: boolean
  created_at: string | null
}

/** 通知列表分页响应：items 新 → 旧；has_more 是否还有更早记录（游标 before_id 翻页）。 */
export interface NotificationList {
  items: NotificationItem[]
  has_more: boolean
}

/** P2 清理通知结果：deleted 删除条数，remaining 清理后剩余条数 */
export interface NotificationCleanupResult {
  deleted: number
  remaining: number
}

export interface ScheduleItem {
  id: number
  name: string
  flow_id: number
  flow_name: string
  version: string
  /** N5：流程当前已发布版本（调度绑定落后时提示「可更新 vN → vM」） */
  flow_latest_version?: string
  cron: string
  /** Run40-C：调度时区（IANA 名，默认 Asia/Shanghai；cron 按此时区解释） */
  tz?: string
  params: Record<string, any>
  enabled: boolean
  /** Run35-F：失败外部通知开关（false = 该任务失败不推外部渠道，仅站内通知） */
  notify_on_failure: boolean
  max_retries: number
  retry_delay_minutes: number
  retries_used: number
  consecutive_failures: number
  /** Run30-F：当前生效的连续失败自动暂停阈值（默认 5；tooltip 展示用） */
  auto_pause_threshold?: number
  /** Run32-F：累计运行统计（该调度触发产生的运行数 / 成功数，成功 = status=ok；0 运行 → 双双 0） */
  run_count: number
  success_count: number
  /** Run44-B：跳过下一次运行（True = 下一次 cron 触发将被跳过，触发后自动清除） */
  skip_next_run: boolean
  next_run_at: string | null
  /** L3：上次运行反馈（数据治理闭环）。last_status 取值 None（从未运行）/ running / ok / error / rate_limited / cancelled */
  last_run_at: string | null
  last_status: 'ok' | 'error' | 'rate_limited' | 'running' | 'cancelled' | null
  last_duration_s: number | null
  last_run_id: number | null
  created_at: string | null
  updated_at: string | null
  owner_id?: number | null
  /** Run41-B：调度链——运行成功后自动触发下游流程（NULL = 不触发；downstream_flow_name 列表展示用） */
  downstream_flow_id?: number | null
  downstream_flow_name?: string
  /** Run46-C：调度备注（可选；导出/导入随包往返） */
  description?: string
}

/** Run46-C：调度配置导出包单条（仅业务字段，跨实例迁移/备份用） */
export interface ScheduleExportItem {
  name: string
  flow_id: number
  cron: string
  timezone: string
  enabled: boolean
  params: Record<string, any>
  description: string
}

/** Run46-C：调度配置导入单条结果 */
export interface ScheduleImportDetail {
  name: string
  status: 'imported' | 'skipped' | 'failed'
  reason: string
}

/** Run46-C：调度配置导入响应（成功/跳过/失败三档计数 + 逐条明细） */
export interface ScheduleImportResult {
  imported: number
  skipped: number
  failed: number
  details: ScheduleImportDetail[]
}

export interface ScheduleRun {
  id: number
  version: string
  /** L2：running=执行中；cancelled=用户主动取消（终态） */
  status: 'ok' | 'error' | 'rate_limited' | 'running' | 'cancelled'
  duration_ms: number
  error: string
  row_count: number
  params_keys: string[]
  created_at: string | null
}

/** Run59-D：单调度窗口内成功率统计（GET /api/schedules/{id}/stats?days=7|30） */
export interface ScheduleStats {
  schedule_id: number
  /** 统计窗口天数（7 | 30） */
  days: number
  /** 窗口起点（上海自然日，YYYY-MM-DD） */
  window_start: string
  /** 窗口终点（上海自然日，YYYY-MM-DD） */
  window_end: string
  /** 窗口内运行总数（source=schedule 且 schedule_id 精确匹配；含 running） */
  total_runs: number
  /** 成功数（status=ok） */
  success: number
  /** 失败数（error/cancelled 等非成功终态） */
  failed: number
  /** 限流数（rate_limited，独立展示不计成败） */
  rate_limited: number
  /** 成功率 0~1（success/total_runs，无运行 0） */
  success_rate: number
  /** 平均耗时 ms（仅终态运行参与） */
  avg_duration_ms: number
  /** 窗口内最近一次失败时间（ISO；无失败 null） */
  last_failure_at: string | null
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

/** P6-5: 表单操作审计日志项 */
export interface FormAuditLogItem {
  id: number
  form_id: number | null
  user_id: number | null
  username: string
  action: string
  detail: Record<string, any>
  ip_address: string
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
  rotate: '轮换',
  open_execute: '开放端口调用',
  open_auth_fail: '开放端口鉴权失败',
  open_doc: '开放端口文档',
  audit_purge: '清理审计',
  file_cleanup: '清理无引用文件',
  // P6-5: 表单操作审计
  created: '创建表单',
  published: '发布表单',
  closed: '关闭表单',
  reopened: '重新打开',
  deleted: '删除表单',
  viewed_responses: '查看回复',
  exported: '导出数据',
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
  open: '开放端口',
  audit_log: '审计日志',
  file: '文件',
}

// ---------- 运行监控统计 ----------
export interface StatsDaily {
  date: string
  runs: number
  success: number
  cancelled?: number
  failed: number
  rate_limited: number
  avg_duration_ms: number
}

export interface StatsTopFlow {
  flow_id: number
  flow_name: string
  runs: number
  success?: number
  cancelled?: number
  rate_limited?: number
  failures: number
  success_rate: number
  avg_duration_ms: number
}

/** Run58-E：/api/stats/overview sources —— 每来源次数 + 状态细分（ok 绿/失败红/限流黄），
 * 向后兼容保留 runs 字段（旧消费方仍可读次数）。 */
export interface StatsSource {
  source: 'open' | 'debug' | 'schedule' | 'webhook' | 'rerun' | 'share'
  runs: number
  ok: number
  cancelled?: number
  running?: number
  failed: number
  rate_limited: number
}

export interface StatsOverview {
  days: number
  window_start: string
  window_end: string
  summary: {
    runs: number
    success: number
    failed: number
    cancelled?: number
    running?: number
    rate_limited: number
    success_rate: number
    avg_duration_ms: number
  }
  daily: StatsDaily[]
  top_flows: StatsTopFlow[]
  sources: StatsSource[]
}

// J4：运行趋势（/api/stats/trend）单日数据点
export interface StatsTrendItem {
  date: string
  runs: number
  success: number
  cancelled?: number
  failed: number
  avg_ms: number
}

// ---------- Run44-D：流程级运行统计（/api/flows/{id}/stats） ----------
export interface FlowRunStatusItem {
  id: number
  status: string // ok / error / rate_limited / cancelled / running
  duration_ms: number
  source: string // open / debug / schedule / webhook / share
  created_at: string | null
}

export interface FlowStats {
  flow_id: number
  total: number
  success: number
  failed: number
  rate_limited: number
  cancelled: number
  success_rate: number // 0~1，保留 4 位小数；无运行 = 0
  avg_duration_ms: number
  recent: FlowRunStatusItem[] // 最近 N 次状态序列（最新在前）
}

// Run29-B：失败原因聚合（/api/stats/errors）单条分组（error 文本 Top）
export interface StatsErrorItem {
  error: string
  count: number
  latest_at: string
  flow_ids: number[]
  flow_names: string[]
}

// Run57-B：节点失败分布（/api/stats/node-failures）单条聚合（失败节点 label Top）
export interface StatsNodeFailureItem {
  label: string
  type: string
  failures: number
  runs_containing: number
  /** 失败运行中该节点「背锅」比例（failures / runs_containing，0~1） */
  failure_rate: number
  /** 该节点失败涉及的流程数（同 label 跨流程合并计数） */
  flow_count: number
  /** Run58-D：该 label 失败的最多 3 条运行 id（created_at 倒序取最近）——「查看失败运行」钻取预置 node_label 过滤 */
  sample_run_ids: number[]
}

// Run59-E：运行耗时分布直方图（/api/stats/duration-distribution）单档（0-1s/1-5s/5-30s/30s-5m/5m-30m/30m+）
export interface DurationBucket {
  range: string
  count: number
  /** 占比 0~1（count / total） */
  pct: number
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
  excel_source: { label: 'Excel 数据', color: '#22d3ee', category: 'input', description: '上传 Excel/CSV 文件作为数据源（支持多 sheet）' },
  constant: { label: '常量数据', color: '#0ea5e9', category: 'input', description: '手工录入一组数据，供连接/合并使用' },
  join: { label: '表连接', color: '#06b6d4', category: 'process', description: '按 key 合并两个上游结果（inner/left）' },
  union: { label: '集合运算', color: '#14b8a6', category: 'process', description: '多路输入合并/交集/差集' },
  transform: { label: '数据转换', color: '#22c55e', category: 'process', description: '过滤/映射/聚合/去重/计算/排序/分页' },
  script: { label: '脚本', color: '#84cc16', category: 'process', description: '自定义 Python 代码处理上游数据（受限沙箱：白名单函数、2 秒超时、1 万行上限）' },
  branch: { label: '条件分支', color: '#f59e0b', category: 'process', description: 'if/else 路由（是/否出边）' },
  chart: { label: '图表', color: '#f472b6', category: 'output', description: '数据聚合后直接出图（柱状/折线/饼图）' },

  validate: { label: '数据校验', color: '#f43f5e', category: 'process', description: '按规则校验数据质量（非空/类型/范围/枚举/正则）' },

  window: { label: '窗口函数', color: '#f97316', category: 'process', description: 'row_number/rank/lag 分区排序（over 语义）：分组 TopN、环比对比' },
  subflow: { label: '子流程', color: '#8b5cf6', category: 'process', description: '调用另一个流程并接收结果，可跟随草稿或固定已发布版本' },
  notify: { label: '消息推送', color: '#eab308', category: 'process', description: '按消息模板把上游数据逐条推送到企微/钉钉/通用 Webhook' },
  output: { label: '输出', color: '#a78bfa', category: 'output', description: 'JSON 响应（字段裁剪/重命名）' },
  note: { label: '便签', color: '#facc15', category: 'process', description: '画布注释（纯备注，不参与数据流执行）' },
  form_source: { label: '表单数据', color: '#a855f7', category: 'input', description: '读取表单回复数据，展平为 DataFrame（支持全量/最近/增量模式）' },
}

export const NODE_CATEGORY_LABEL: Record<NodeCategory, string> = {
  input: '输入',
  process: '处理',
  output: '输出',
}

/* ---------- 便签节点样式（C9）：预设底色 + 字号 ---------- */

export const NOTE_COLORS: Record<string, { name: string; bg: string; border: string; text: string }> = {
  yellow: { name: '黄', bg: '#fef9c3', border: '#eab308', text: '#713f12' },
  pink: { name: '粉', bg: '#fce7f3', border: '#ec4899', text: '#9d174d' },
  blue: { name: '蓝', bg: '#dbeafe', border: '#3b82f6', text: '#1e40af' },
  green: { name: '绿', bg: '#dcfce7', border: '#22c55e', text: '#166534' },
}

/** 字号档位：value -> Tailwind 文本类（卡片正文用） */
export const NOTE_FONT_SIZES: Record<string, { name: string; cls: string }> = {
  sm: { name: '小', cls: 'text-[11px]' },
  md: { name: '中', cls: 'text-xs' },
  lg: { name: '大', cls: 'text-sm' },
}

/* ---------- M4 便签增强（AFFiNE 借鉴）：宽度可配 + 折叠 + zoom 联动字号 ---------- */

/** 便签宽度默认值（px）：原固定 176 → 可配置，默认 224 */
export const NOTE_WIDTH_DEFAULT = 224
/** 便签宽度范围（px） */
export const NOTE_WIDTH_MIN = 160
export const NOTE_WIDTH_MAX = 480
/** zoom 阈值：低于 0.7 时便签内容字号升档（保证缩小时可读），≥ 0.7 恢复配置字号 */
export const NOTE_ZOOM_ESCALATE = 0.7
/** zoom 升档映射：配置字号 → 升一档（NOTE_FONT_SIZES 档位内，lg 封顶） */
export const NOTE_FONT_ESCALATE: Record<string, string> = { sm: 'md', md: 'lg', lg: 'lg' }

/** 宽度取值收敛到 [160, 480]，非法输入回落默认 224 */
export function clampNoteWidth(v: number): number {
  if (!Number.isFinite(v)) return NOTE_WIDTH_DEFAULT
  return Math.max(NOTE_WIDTH_MIN, Math.min(NOTE_WIDTH_MAX, Math.round(v)))
}

/* ---------- 便签图标预设（少用 emoji：默认只提供文本符号，跨平台渲染一致；自定义输入仍支持任意字符含 emoji） ---------- */

/** 便签节点配置（画布样式偏好；icon 随 DSL 持久化，后端原样透传） */
export interface NoteConfig {
  text: string
  color: string
  font_size: string
  /** M5：便签图标（任意单字符，通常为文本符号；空字符串 = 无图标，画布左上角不占位） */
  icon?: string
}

/** M5：便签「图标」字段预设（6 个文本符号，属性面板可选；支持自定义输入任意字符） */
export const NOTE_ICONS: { emoji: string; name: string }[] = [
  { emoji: '★', name: '星标' },
  { emoji: '⚠', name: '警告' },
  { emoji: '✓', name: '完成' },
  { emoji: '?', name: '疑问' },
  { emoji: '!', name: '提醒' },
  { emoji: '✎', name: '笔记' },
]

/* 注：节点库条目图标不再用 emoji —— NodePalette 渲染 FlowNodeCard 导出的同源 SVG
 * 线性图标（14px，随节点类型强调色），与画布节点卡片视觉一致。 */

/* ---------- J1 全量备份/恢复（设置页数据导出导入） ---------- */

/** 备份文件中的流程项（含版本历史 DSL，可完整恢复） */
export interface BackupFlowItem {
  id?: number
  name: string
  description: string
  dsl: FlowDSL
  current_version: string
  archived: boolean
  starred: boolean
  versions: { version: string; dsl: FlowDSL; created_at: string | null }[]
}

/** 备份文件中的数据源项（密码仅 Fernet 密文，无明文） */
export interface BackupDatasourceItem {
  id?: number
  name: string
  db_type: string
  host: string
  port: number
  database: string
  username: string
  options: Record<string, any>
  tags: string[]
  has_password: boolean
  password_encrypted: string | null
}

/** 备份文件中的定时任务项 */
export interface BackupScheduleItem {
  id?: number
  name: string
  flow_id: number
  flow_name?: string
  version: string
  cron: string
  params: Record<string, any>
  enabled: boolean
  /** Run35-F：失败外部通知开关（旧备份无此字段，导入默认 true） */
  notify_on_failure?: boolean
  max_retries: number
  retry_delay_minutes: number
  /** Run41-B：调度链下游（备份文件内的 old flow_id；旧备份无此字段，导入默认不触发） */
  downstream_flow_id?: number | null
}

/** POST /api/backup/export 响应 */
export interface BackupExportPayload {
  format: string
  schema_version: number
  exported_at: string
  exported_by: string
  flows: BackupFlowItem[]
  datasources: BackupDatasourceItem[]
  schedules: BackupScheduleItem[]
  settings: { key: string; value: string }[]
}

export type BackupAction = 'create' | 'overwrite' | 'conflict'

/** POST /api/backup/import（dry_run）响应：预览 */
export interface BackupImportPreview {
  dry_run: true
  preview: {
    flows: { name: string; action: BackupAction }[]
    datasources: { name: string; action: BackupAction }[]
    schedules: { name: string; action: BackupAction }[]
    counts: {
      create: { flows: number; datasources: number; schedules: number }
      overwrite: { flows: number; datasources: number; schedules: number }
      conflict: { flows: number; datasources: number; schedules: number }
    }
    settings: { key: string; action: string }[]
    warnings: { item: string; message: string }[]
  }
}

/** POST /api/backup/import（正式）响应：结果 */
export interface BackupImportResult {
  dry_run: false
  created: { flows: number; datasources: number; schedules: number }
  overwritten: { flows: number; datasources: number; schedules: number }
  settings: { key: string; applied: boolean; warning?: string }[]
  warnings: { item: string; message: string }[]
}

/** Run22-B：数据保留策略（GET/PUT /api/settings/retention）。0 = 不清理 */
export interface RetentionSettings {
  runs_retention_days: number
  notifications_retention_days: number
  audit_retention_days: number
  /** Run40-F：Webhook 投递记录保留天数（webhook_deliveries）。未设置回落 config 默认 30（0 = 不清理） */
  webhook_deliveries_retention_days: number
  /** Run48-A：登录会话行保留天数（user_sessions）。未设置默认 30（0 = 不清理） */
  sessions_retention_days: number
  /** Run48-B：数据源测试日志保留天数（datasource_test_log）。未设置回落 config 默认 90（0 = 不清理） */
  datasource_test_log_retention_days: number
}

/** POST /api/settings/retention/cleanup 响应：四类数据各自清理结果 */
export interface RetentionCleanupResult {
  runs: { deleted: number; retention_days: number; skipped?: boolean }
  notifications: { deleted: number; retention_days: number; skipped?: boolean }
  audit: { deleted: number; retention_days: number; skipped?: boolean }
  /** Run48-A：登录会话行清理结果（user_sessions） */
  sessions: { deleted: number; retention_days: number; skipped?: boolean }
}

/** Run41-E：调度运行行数差异告警阈值（GET/PUT /api/settings/row-change-threshold，仅管理员）。
 *  相对差异百分比阈值（默认 50）；0 = 关闭差异告警；负数后端 422 */
export interface RowChangeThresholdSettings {
  row_change_threshold_percent: number
}

/** Run47-D：流程版本保留数（GET/PUT /api/settings/flow-version-keep，仅管理员）。
 *  每流程最多保留的已发布版本行数（flow_versions）；默认 50，最小 10；超限在下次
 *  发布/回滚发布时同步删除最旧版本（版本表有界治理，存量超限流程懒性收敛） */
export interface FlowVersionKeepSettings {
  flow_version_keep_count: number
}

/** Run28-D：登录会话时长（GET/PUT /api/settings/session，仅管理员）。
 *  值域白名单 [15,60,480,1440,10080] = 15min/1h/8h/24h/7d；非法值后端回退不落库 */
export interface SessionSettings {
  session_ttl_minutes: number
}

/** Run29-A：登录失败锁定阈值（GET/PUT /api/settings/security，仅管理员）。
 *  值域白名单 login_fail_limit [3,5,8,10]（次）/ login_lock_minutes [1,5,10,15,30,60]（分钟）；
 *  非法值后端回退不落库。Run45-D：require_2fa = 强制全员 2FA 策略开关（布尔，默认 false）。
 *  Run46-D：password_min_length（默认 8，范围 6~64）/ password_require_complex（默认 false） */
export interface SecuritySettings {
  login_fail_limit: number
  login_lock_minutes: number
  require_2fa?: boolean
  password_min_length?: number
  password_require_complex?: boolean
}

/** Run46-D 密码复杂度策略：当前生效值（/auth/me 回显，普通用户改密页/建号表单数据源） */
export interface PasswordPolicy {
  password_min_length: number
  password_require_complex: boolean
}

/** Run41-A：登录响应（未启用 2FA = 直接发正式 token；已启用 = need_2fa + 临时票据） */
export interface LoginResponse {
  access_token?: string
  token_type?: string
  must_change_password?: boolean
  need_2fa?: boolean
  temp_token?: string
  username?: string
}

/** Run41-A：2FA 绑定第一步响应（secret 仅此一次返回） */
export interface TotpSetup {
  secret: string
  otpauth_url: string
}

/** Run41-A：我的活跃会话列表项（current = 当前设备，前端据此隐藏下线按钮） */
export interface UserSessionItem {
  id: number
  ip: string
  user_agent: string
  created_at: string
  last_seen_at: string
  current: boolean
}

/** Run42-B：恢复码生成响应——8 个明文码仅本响应返回一次（库中只存哈希） */
export interface BackupCodesOut {
  codes: string[]
}

/** Run42-B：恢复码状态——只给数量与是否生成过（明文不可再查） */
export interface BackupCodesStatus {
  generated: boolean
  count: number
}

/** Run41-C：开放端口用户维度限流阈值（GET/PUT /api/settings/user-rate-limit，仅管理员）。
 *  值域 [1,10000]（次/分钟，正整数）；非法值后端 422 拦截不落库 */
export interface UserRateLimitSettings {
  user_rate_limit_per_minute: number
}

// ---------- Run43-E：调度日历（月历展示运行分布与下次运行） ----------
export interface ScheduleCalendarDay {
  /** YYYY-MM-DD（后端按 created_at UTC 日期截断） */
  date: string
  /** 当日运行次数（source=schedule 且归属可见调度的运行） */
  runs: number
  /** 当日成功次数（status=ok；成功率 = success/runs） */
  success: number
  /** 当日有运行的调度 id 列表（前端映射回列表行取名称/上次运行） */
  schedule_ids: number[]
}

export interface ScheduleCalendarNextRun {
  schedule_id: number
  name: string
  flow_name: string
  /** 落点日期 YYYY-MM-DD（next_run_at 的 UTC 日期） */
  date: string
}

export interface ScheduleCalendar {
  month: string
  days: ScheduleCalendarDay[]
  next_runs: ScheduleCalendarNextRun[]
}

// Run65-P1-6 表单管理类型
export interface FormListItem {
  id: number
  name: string
  title: string
  description: string
  definition: { fields: { id: string; type: string; label: string; [k: string]: any }[]; layout: Record<string, any> }
  status: 'draft' | 'published' | 'closed'
  settings: Record<string, any>
  theme: string
  linked_flow_id: number | null
  created_at: string
  updated_at: string | null
  published_at: string | null
  closed_at: string | null
  response_count: number
  share_count: number
}

export interface FormTemplateItem {
  id: number
  name: string
  description: string
  category: string
  icon: string
  field_count: number
  is_system: boolean
  owner_id?: number | null
  created_at?: string | null
  /** P11-1 模板市场：是否已发布。undefined 表示旧版模板无此字段。 */
  is_public?: boolean
}

/** P5-4: 表单 Webhook 回调配置 */
export interface WebhookConfigItem {
  id: number
  form_id: number
  url: string
  method: string
  headers: Record<string, string>
  secret_configured: boolean
  secret_prefix: string | null
  enabled: boolean
  retry_count: number
  created_at: string | null
  updated_at: string | null
}

export interface FormShareItem {
  id: number
  token_prefix: string
  expires_at: string | null
  max_views: number
  view_count: number
  created_at: string
}

export interface FormResponseItem {
  id: number
  answers: Record<string, any>
  files: Record<string, any> | null
  status: string
  department_id?: number | null
  created_at: string
}

export interface FormFieldStats {
  id: string
  label: string
  type: string
  stats: Record<string, any>
}

export interface FormStatsResponse {
  total: number
  fields: FormFieldStats[]
}

/** P11-3: 表单使用统计响应 */
export interface FormUsageResponse {
  form_id: number
  total_responses: number
  completed_count: number
  completion_rate: number
  avg_duration_seconds: number | null
  daily_trend: Array<{ date: string; count: number }>
  by_status: Record<string, number>
}

export interface FormTemplateItem {
  id: number
  name: string
  description: string
  category: string
  icon: string
  field_count: number
  is_system: boolean
}

/* ── P11-1 Template Marketplace types ── */

export interface MarketplaceTemplateItem {
  id: number
  name: string
  description: string
  icon: string
  category: string
  field_count: number
  downloads: number
  publisher_name: string | null
  published_at: string | null
}

export interface MarketplaceListResponse {
  items: MarketplaceTemplateItem[]
}

export interface TemplateDetailResponse {
  id: number
  name: string
  description: string
  icon: string
  category: string
  field_count: number
  definition: { fields: any[]; layout: Record<string, any> }
  settings: Record<string, any>
  is_public: boolean
  downloads: number
  owner_id: number | null
  created_at: string | null
}

export interface PublishTemplateResponse {
  id: number
  is_public: boolean
  published_at: string | null
}

export interface InstallTemplateResponse {
  id: number
  name: string
  description: string
  category: string
  icon: string
  field_count: number
  is_system: boolean
  owner_id: number | null
  created_at: string | null
  downloads: number
}

/* ── P5-1 Analytics types ── */

export interface AnalyticsTrendItem {
  date: string
  count: number
}

export interface AnalyticsTrendsResponse {
  form_id: number
  total: number
  range_days: number
  trends: AnalyticsTrendItem[]
}

export interface AnalyticsFieldItem {
  id: string
  label: string
  type: string
  answered?: number
  distribution?: Record<string, number>
  stats?: { min: number; max: number; avg: number; median: number; count: number }
  top?: { value: string; count: number }[]
}

export interface AnalyticsFieldsResponse {
  form_id: number
  total_responses: number
  fields: AnalyticsFieldItem[]
}

export interface AnalyticsExportResponse {
  form_id: number
  form_name: string
  form_title: string
  generated_at: string
  range_days: number
  summary: { total_responses: number; total_trend_count: number }
  trends: AnalyticsTrendItem[]
  fields: AnalyticsFieldItem[]
}

/** P5-5：表单数据开放 API Key */
export interface FormApiKeyItem {
  id: number
  name: string
  key_prefix: string
  form_id: number
  expires_at: string | null
  enabled: boolean
  created_at: string
  last_used_at: string | null
}

/** P5-5：创建表单 API Key 返回（含明文 key，仅显示一次） */
export interface FormApiKeyCreated extends FormApiKeyItem {
  key: string
}

// Run65-P9-4 审批流类型
export interface ApprovalStepItem {
  id: number
  step_order: number
  approver_type: string
  approver_id: number | null
  require_comment: boolean
}

export interface ApprovalChainItem {
  id: number
  form_id: number
  name: string
  is_active: boolean
  created_at: string | null
  step_count: number
  steps: ApprovalStepItem[]
}

export interface ApprovalRecordItem {
  step_order: number
  approver_id: number
  action: string
  comment: string
  created_at: string | null
}

export interface ApprovalDetailItem {
  id: number
  response_id: number
  chain_name: string
  current_step: number
  status: string
  created_at: string | null
  updated_at: string | null
  steps: ApprovalStepItem[]
  records: ApprovalRecordItem[]
}

export interface PendingApprovalItem {
  id: number
  response_id: number
  chain_name: string
  current_step: number
  status: string
  created_at: string | null
  answers: Record<string, any>
  form_id: number
}

// Phase 9-5：部门/组织架构
export interface DepartmentNode {
  id: number
  name: string
  parent_id: number | null
  level: number
  path: string
  sso_external_id?: string | null
  children: DepartmentNode[]
}

export interface DepartmentStatsItem {
  department_id: number | null
  department_name: string
  response_count: number
}

// P11-4：表单回收站
export interface FormTrashItem {
  id: number
  name: string
  title: string
  status: string
  deleted_at: string | null
  purge_at: string | null
  response_count: number
  days_left: number
}
