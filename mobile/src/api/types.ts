/**
 * DataSail 移动端 — 后端契约类型（A2）
 *
 * 蓝本：frontend/src/api/client.ts（桌面端事实契约）。
 * 逐字段核对来源（防瞎编，轨道文本 §4.2）：
 *   - LoginRequest            backend/app/schemas/__init__.py:14
 *   - TokenResponse           backend/app/schemas/__init__.py:19-24
 *     （login 成功响应实际形状见 backend/app/routers/auth.py:254-258）
 *   - UserOut                 backend/app/schemas/__init__.py:34-57
 *   - 登录 2FA 分支响应        backend/app/routers/auth.py:223-228（need_2fa/temp_token/username）
 *   - 登录锁定分支             backend/app/routers/auth.py:163-170（423 + retry_after_seconds）
 *   - 2FA 换发                 backend/app/routers/auth.py:243（POST /api/auth/2fa/verify，
 *                              成功响应与 login 同构 auth.py:315-319）
 * 其余域（flows/runs/forms/stats/notifications）由各域卡按 routers 源码补齐。
 */

/** 登录请求体。来源: backend/app/schemas/__init__.py:14 */
export interface LoginRequest {
  username: string;
  password: string;
}

/**
 * 登录成功响应。来源: backend/app/routers/auth.py:254-258 +
 * schemas/__init__.py:19-24（TokenResponse）。
 */
export interface TokenResponse {
  access_token: string;
  token_type: string;
  /** O4：强制改密标志，前端据此引导首登改密 */
  must_change_password: boolean;
}

/**
 * 密码正确但用户启用 TOTP 时的中间响应。
 * 来源: backend/app/routers/auth.py:223-228 —— 只发短时临时票据不发正式 token，
 * 客户端须再 POST /api/auth/2fa/verify（temp_token+code）换发正式 token。
 */
export interface TwoFARequiredResponse {
  need_2fa: true;
  temp_token: string;
  username: string;
}

/**
 * 登录接口联合响应：成功 / 需 2FA 二选一（锁定走 423 错误，见 ApiError.retryAfterSeconds）。
 * 形状对照 frontend/src/types.ts LoginResponse（桌面端同构联合）。
 */
export type LoginResponse = TokenResponse | TwoFARequiredResponse;

/**
 * 当前用户信息。来源: backend/app/schemas/__init__.py:34-57（UserOut 全字段）
 * + routers/auth.py:517 me() 运行时覆写 require_2fa/password_* 策略字段。
 */
export interface UserOut {
  id: number;
  username: string;
  nickname: string | null;
  email: string | null;
  is_admin: boolean;
  is_active: boolean;
  created_at: string | null;
  /** 最近一次登录成功时间（None=从未登录）。schemas/__init__.py:45 */
  last_login_at: string | null;
  /** 最后登录来源 IP。schemas/__init__.py:47 */
  last_login_ip: string | null;
  /** 两步验证是否已启用。schemas/__init__.py:49 */
  totp_enabled: boolean;
  /** Run45-D 强制 2FA 策略开关（me() 回显全局生效值）。 */
  require_2fa: boolean;
  /** Run46-D 密码复杂度策略当前生效值。 */
  password_min_length: number;
  password_require_complex: boolean;
}

/**
 * 2FA 换发请求/响应。来源: backend/app/routers/auth.py:243 verify_2fa()
 * （请求 schemas/__init__.py:60-64；成功响应 auth.py:315-319 与 login 同构）。
 */
export interface TwoFAVerifyRequest {
  temp_token: string;
  code: string;
}

/* ------------------------------------------------------------------ */
/* 流程域（C1 卡补，轨道文本 §4.2）                                      */
/* ------------------------------------------------------------------ */

/**
 * 流程列表/详情行。来源: backend/app/schemas/__init__.py:634-655（FlowOut 全字段）
 * + routers/flows.py:194-246 list_flows()（last_run_* 由 N3 聚合回填，无运行 = null）。
 */
export interface FlowSummary {
  id: number;
  name: string;
  description: string;
  current_version: string;
  archived: boolean;
  starred: boolean;
  /** 开放端口下架开关。schemas/__init__.py:642 */
  open_disabled: boolean;
  tags: string[];
  /** 软删除回收站时间戳（null = 正常）。schemas/__init__.py:646 */
  deleted_at: string | null;
  owner_id: number | null;
  created_at: string | null;
  updated_at: string | null;
  /** 节点数（Flow.node_count 属性推导，schemas/__init__.py:651）。 */
  node_count: number;
  last_run_id: number | null;
  last_run_status: string | null;
  last_run_at: string | null;
}

/** DSL 节点摘要所需字段。来源: frontend/src/types.ts:30-45 FlowNode + types.ts:893-915 NODE_META。 */
export interface FlowNodeRef {
  id: string;
  type: string;
  label: string;
}

/** 流程画布 DSL。来源: frontend/src/types.ts:64-66 FlowDSL（nodes/edges 为校验核心键）。 */
export interface FlowDSL {
  nodes: FlowNodeRef[];
  edges: {id?: string; source: string; target: string}[];
}

/**
 * 运行记录行（唯一权威定义）。来源: backend/app/routers/runs.py:99-114 `_row()`
 * 序列化字段全量（列表与详情共用该序列化）。
 * INTEG-M 合并说明：C1 与 B1 各自落了同形状定义（RunRecord/RunRow），
 * 此处合一为 RunRecord，B1 消费方（api/monitor.ts、monitor/dashboard 屏）走下方类型别名。
 * status ∈ ok/error/rate_limited/cancelled/running（runs.py:203,391-396 状态口径）。
 * source ∈ open/debug/schedule/webhook/rerun/share（stats.py:28 SOURCE_ORDER）。
 */
export interface RunRecord {
  id: number;
  flow_id: number | null;
  /** W5：列表 join Flow 取名（runs.py:233-234）；无流程（孤儿运行）为空串 */
  flow_name: string;
  version: string | null;
  api_key_id: number | null;
  source: string | null;
  status: string;
  duration_ms: number | null;
  error: string | null;
  row_count: number | null;
  params_keys: string[];
  has_snapshot: boolean;
  /** naive UTC ISO 串（无时区后缀），客户端用 parseServerTime 解析 */
  created_at: string | null;
}

/** B1 域消费别名（api/monitor.ts + monitor/dashboard 屏用名）。与 RunRecord 同一形状。 */
export type RunRow = RunRecord;

/** 运行历史列表分页响应。来源: backend/app/routers/runs.py:315-318 {"items","total"}。 */
export interface RunListResponse {
  items: RunRecord[];
  total: number;
}

/**
 * 触发运行响应。来源: backend/app/routers/flows.py:1038-1202 debug_run()
 * —— POST /api/flows/{id}/debug-run 为同步执行；200 体含 error 字段
 * （K2：执行失败不抛 400，error 非空即业务失败）；409 = 同流程并发互斥
 * （flows.py:1049-1055「该流程正在运行中」）。
 */
export interface DebugRunResponse {
  run_id: number;
  output: unknown;
  duration_ms: number | null;
  node_status: Record<string, string> | null;
  node_errors: Record<string, unknown> | null;
  error: string | null;
}

/* ================================================================== */
/* B1 域类型（工作台+监控）— 逐字段核对 backend 源码（轨道文本 §4.2）    */
/* ================================================================== */

/**
 * 监控总览 summary 块。
 * 来源: backend/app/routers/stats.py:164-171 —— runs/success/failed/rate_limited/
 * success_rate(0~1)/avg_duration_ms；空窗口 success_rate=0。
 */
export interface StatsSummary {
  runs: number;
  success: number;
  failed: number;
  rate_limited: number;
  success_rate: number;
  avg_duration_ms: number;
}

/**
 * 单日统计点（overview.daily）。
 * 来源: backend/app/routers/stats.py:132-141 —— date 为 Asia/Shanghai 自然日 ISO；
 * 无数据日期补零连续（stats.py:127-129）。
 */
export interface DailyStatPoint {
  date: string;
  runs: number;
  success: number;
  failed: number;
  rate_limited: number;
  avg_duration_ms: number;
}

/**
 * Top 流程聚合行。
 * 来源: backend/app/routers/stats.py:144-158 —— 按 (runs, failures) 降序截 Top 10；
 * flow_name 缺失回退 `#<flow_id>`（stats.py:125）。
 */
export interface TopFlowStat {
  flow_id: number;
  flow_name: string;
  runs: number;
  failures: number;
  /** 0~1，四位小数（stats.py:151） */
  success_rate: number;
  avg_duration_ms: number;
}

/**
 * 来源分布行（Run58-E 状态细分）。
 * 来源: backend/app/routers/stats.py:174-183 —— 固定顺序 SOURCE_ORDER
 * （open/debug/schedule/webhook/rerun/share，stats.py:28）；running 计入 runs
 * 不进成败桶（stats.py:87-94）。
 */
export interface SourceStat {
  source: string;
  runs: number;
  ok: number;
  failed: number;
  rate_limited: number;
}

/**
 * GET /api/stats/overview 响应。
 * 来源: backend/app/routers/stats.py:41-184 stats_overview()；
 * days 白名单 {1,7,14,30,90}（stats.py:31 ALLOWED_DAYS，越界 422）。
 */
export interface StatsOverview {
  days: number;
  window_start: string;
  window_end: string;
  summary: StatsSummary;
  daily: DailyStatPoint[];
  top_flows: TopFlowStat[];
  sources: SourceStat[];
}

/**
 * 站内通知行。
 * 来源: backend/app/routers/notifications.py:64-74 `_row()` —— read 由
 * read_at 非空推导（notifications.py:72）。
 */
export interface NotificationRow {
  id: number;
  kind: string;
  title: string;
  body: string;
  flow_id: number | null;
  schedule_id: number | null;
  read: boolean;
  created_at: string | null;
}

/**
 * 通知列表响应（游标分页）。
 * 来源: backend/app/routers/notifications.py:116-118 —— has_more 取 limit+1 判截断。
 */
export interface NotificationListResponse {
  items: NotificationRow[];
  has_more: boolean;
}

/* ------------------------------------------------------------------ */
/* 表单公开填答域（D1 卡补，轨道文本 §4.2）                              */
/* 路由核对来源：backend/app/routers/form_public.py（prefix="/form"       */
/* form_public.py:30 —— 注意公开域不带 /api 前缀）。                     */
/* 字段形状蓝本：frontend/src/components/FormPreview.tsx FormField:22-36 */
/* + 后端 _validate_field_answer 消费的 config 键（form_public.py:205-426）*/
/* ------------------------------------------------------------------ */

/** 单个选项。来源: form_public.py:260 opt.get("value", opt.get("label")) */
export interface FormFieldOption {
  label?: string;
  value?: string;
}

/**
 * 单字段条件显隐规则。
 * 来源: form_public.py:428-477 _evaluate_conditions 的 cond 形状
 * （field_id/operator/value；operator ∈ eq|neq|contains|gt|lt）。
 */
export interface FieldCondition {
  field_id: string;
  operator: 'eq' | 'neq' | 'contains' | 'gt' | 'lt';
  value?: unknown;
}

/**
 * 表单字段（公开定义）。type 为开放字符串：已知题型见 formLogic.KNOWN_FIELD_TYPES，
 * 未知类型渲染降级为文本输入并标注「请在 Web 端填写」（路线图 D1 需求 2）。
 */
export interface PublicFormField {
  id: string;
  type: string;
  label: string;
  placeholder?: string;
  required?: boolean;
  /** 渲染顺序提示；移动端按数组原序渲染 */
  order?: number;
  config?: {
    options?: FormFieldOption[];
    min?: number;
    max?: number;
    max_length?: number;
    pattern?: string;
    min_select?: number;
    max_select?: number;
    min_check?: number;
    max_check?: number;
    levels?: string[];
    format?: string;
    schemes?: string[];
    country?: string;
    expression?: string;
    accept?: string;
    multiple?: boolean;
    min_files?: number;
    max_files?: number;
    min_date?: string;
    max_date?: string;
    [key: string]: unknown;
  };
  visible?: boolean;
  description?: string;
  conditions?: FieldCondition[];
  condition_logic?: 'and' | 'or';
}

/** GET /form/{token} 响应。来源: form_public.py:823-829 */
export interface PublicFormDefinition {
  title: string;
  description: string;
  fields: PublicFormField[];
  layout: {
    columns?: number;
    submit_text?: string;
    success_message?: string;
    success_redirect?: string;
    [key: string]: unknown;
  };
  /** P6-3 验证码开关。来源: form_public.py:828 */
  require_captcha?: boolean;
}

/** 提交请求体。来源: form_public.py:45-52 ResponseSubmit */
export interface ResponseSubmitRequest {
  answers: Record<string, unknown>;
  files?: Record<string, number[]>;
  captcha_id?: string;
  captcha_answer?: string;
  department_id?: number;
}

/** POST /form/{token}/responses 成功响应。来源: form_public.py:62-66 + :998 */
export interface ResponseCreated {
  id: number;
  created_at: string;
}

/** GET /form/{token}/captcha 响应。来源: form_public.py:1014-1015（SVG data URI） */
export interface FormCaptcha {
  captcha_id: string;
  image: string;
}

