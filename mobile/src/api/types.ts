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

// eslint-disable-next-line @typescript-eslint/no-namespace
export namespace FlowTypes {/* C1 卡补：FlowSummary/FlowDetail/RunRecord */}
