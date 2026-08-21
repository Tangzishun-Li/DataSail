// P8-3 新回复浏览器通知（务实版）：Notification API 页面级通知，零后端改动、零新依赖。
//
// 范围决策（卡 body「背景与范围决策」）：路线图原文 Web Push，但轨道文本规模红线
// 锁死新依赖 → 本卡只做页面存活期间（含后台 tab）的浏览器通知；关闭页面的系统级
// 真推送（pywebpush+VAPID+Service Worker push 事件）待用户批准后另开卡。
//
// 事件链路（全部复用既有设施）：
//   backend/app/events.py:200 publish_form_response → GET /api/events（SSE）
//   → frontend/src/lib/sse.ts connectSse（App.tsx Layout 全局订阅一次）
//   → 本模块 shouldNotifyFormResponse 门控 → showFormResponseNotification 弹窗。
// 与 NotificationCenter 的 notification.created 互不干扰：表单回复不写 notifications
// 表（后端零改动），本模块只消费 SSE 的 form_response.created 事件。
import type { SseEvent } from './sse'
import { systemNotifyPermission, type SystemNotifyPermission } from './notifyPrefs'

/** 权限态类型再导出（消费方只依赖本模块，不直接 import notifyPrefs） */
export type SystemNotifyPermissionLike = SystemNotifyPermission

/* ---------------- 用户偏好（localStorage，沿用 prefs.ts 模式） ---------------- */

const ENABLED_KEY = 'datasail:pref:form_response_notify'

/** 新回复浏览器通知开关（默认关：通知属打扰型能力，用户在表单页显式开启） */
export function getFormResponseNotifyEnabled(): boolean {
  try {
    return localStorage.getItem(ENABLED_KEY) === '1'
  } catch {
    return false
  }
}

export function setFormResponseNotifyEnabled(v: boolean) {
  try {
    localStorage.setItem(ENABLED_KEY, v ? '1' : '0')
  } catch {
    /* ignore */
  }
}

/* ---------------- 权限 ---------------- */

/** 通知权限态（透传 notifyPrefs 的双源判定：Permissions API 优先 + Notification.permission 兜底） */
export function formNotifyPermission(): Promise<SystemNotifyPermission> {
  return systemNotifyPermission()
}

/**
 * 用户点击「开启通知」时请求权限（绝不在页面加载/开关渲染时自动弹）。
 * 已授权/已拒绝直接返回当前态；不支持环境返回 'unsupported'。
 */
export async function requestFormNotifyPermission(): Promise<SystemNotifyPermission> {
  if (typeof Notification === 'undefined') return 'unsupported'
  try {
    if (Notification.permission === 'default') {
      await Notification.requestPermission()
    }
  } catch {
    return 'denied'
  }
  return formNotifyPermission()
}

/* ---------------- 事件门控（纯函数，单测覆盖） ---------------- */

export interface FormResponseEventData {
  form_id?: number
  response_id?: number
  answers?: Record<string, unknown>
}

export interface ShouldNotifyContext {
  /** 用户偏好开关（表单页「新回复通知」开关） */
  enabled: boolean
  /** 通知权限 granted 才弹 */
  permission: SystemNotifyPermission
  /** 页面是否隐藏（后台 tab = true） */
  hidden: boolean
  /** 当前路由是否在该表单的回复页（在 = 用户正盯着列表，不重复打扰） */
  onFormResponsesPage: boolean
  /** 事件所属表单 id（缺省视为非本表单） */
  eventFormId?: number
  /** 用户正在查看的表单 id（不在回复页时为 null） */
  viewingFormId: number | null
}

/**
 * 门控纯函数：是否应为这条 form_response.created 弹浏览器通知。
 *
 * 规则（卡 body）：
 * - 偏好开关关闭 → 不弹；
 * - 权限非 granted → 不弹（denied/unsupported/default 均静默降级）；
 * - 事件缺 form_id（脏数据）→ 不弹；
 * - 用户正盯着该表单回复页（页面可见 + 在该表单的回复页）→ 不弹
 *   （FormResponsesPage 自己有 toast，双重提醒反而打扰）；
 * - 其余情况（后台 tab、或前台但不在该表单回复页）→ 弹。
 */
export function shouldNotifyFormResponse(ctx: ShouldNotifyContext, event: FormResponseEventData): boolean {
  if (!ctx.enabled) return false
  if (ctx.permission !== 'granted') return false
  const formId = event.form_id
  if (typeof formId !== 'number') return false
  if (ctx.onFormResponsesPage && ctx.viewingFormId === formId && !ctx.hidden) return false
  return true
}

/** 从 SSE 事件安全提取表单回复数据（非本类型/解析失败 → null） */
export function parseFormResponseEvent(e: SseEvent): FormResponseEventData | null {
  if (e.type !== 'form_response.created') return null
  const d = e.data as FormResponseEventData | undefined
  if (!d || typeof d !== 'object') return null
  return d
}

/* ---------------- 摘要与标题（纯函数，单测覆盖） ---------------- */

const SUMMARY_MAX_LEN = 60

/**
 * 回复摘要：按 definition.fields 顺序取前 2 个非空答案，超长截断。
 * answers 键 = field_id，值可为 string / number / boolean / string[] / 文件对象数组。
 */
export function summarizeAnswers(
  answers: Record<string, unknown> | undefined,
  fields: { id: number | string; label?: string }[],
): string {
  if (!answers || typeof answers !== 'object') return ''
  const parts: string[] = []
  for (const f of fields) {
    const v = answers[String(f.id)]
    if (v === undefined || v === null || v === '') continue
    if (Array.isArray(v)) {
      if (v.length === 0) continue
      parts.push(String(v[0]))
    } else if (typeof v === 'object') {
      // 文件等复杂值：只报数量，不展开对象（避免 [object Object]）
      const n = Array.isArray(v) ? 0 : Object.keys(v as object).length
      parts.push(`[${n} 项]`)
    } else {
      parts.push(String(v))
    }
    if (parts.length >= 2) break
  }
  // 字段顺序之外还有散值（如自定义嵌入提交）：兜底取第一个可读值
  if (parts.length === 0) {
    for (const v of Object.values(answers)) {
      if (v === undefined || v === null || v === '') continue
      if (typeof v === 'object') continue
      parts.push(String(v))
      break
    }
  }
  const joined = parts.join('；')
  return joined.length > SUMMARY_MAX_LEN ? joined.slice(0, SUMMARY_MAX_LEN) + '…' : joined
}

/** 通知标题（表单名优先，缺省回退通用文案） */
export function formNotifyTitle(formTitle: string | null | undefined): string {
  return formTitle ? `「${formTitle}」有新回复` : '表单收到新回复'
}

/* ---------------- 表单标题缓存（会话级，避免每条回复打一次接口） ---------------- */

const formTitleCache = new Map<number, { title: string; fields: { id: number | string; label?: string }[] }>()

async function fetchFormMeta(
  formId: number,
): Promise<{ title: string | null; fields: { id: number | string; label?: string }[] }> {
  if (formTitleCache.has(formId)) {
    const m = formTitleCache.get(formId)!
    return { title: m.title, fields: m.fields }
  }
  try {
    const { formsApi } = await import('../api/client')
    const form = await formsApi.get(formId)
    const fields = (form?.definition?.fields ?? []).map((f) => ({ id: f.id, label: f.label }))
    const meta = { title: form?.title ?? null, fields }
    formTitleCache.set(formId, meta)
    return meta
  } catch {
    /* 拉取失败（表单被删/网络断）：回退通用标题 + 空字段 */
  }
  return { title: null, fields: [] }
}

/** 测试注入口：预填标题缓存（避免单测依赖网络模块） */
export function __setFormTitleCacheForTest(formId: number, title: string) {
  formTitleCache.set(formId, { title, fields: [] })
}

/* ---------------- 弹窗 ---------------- */

export interface ShowNotifyOptions {
  /** 点击通知后导航（window.focus() + 跳转该表单回复页） */
  onActivate: (formId: number) => void
}

/**
 * 弹一条浏览器通知（调用前必须已过 shouldNotifyFormResponse 门控）。
 * 表单标题/字段定义经会话级缓存拉取（首条回复打一次接口，之后走缓存）。
 * Notification API 不可用 / 权限非 granted / 构造抛错 → 静默降级返回 false。
 */
export async function showFormResponseNotification(
  formId: number,
  eventData: FormResponseEventData,
  opts: ShowNotifyOptions,
): Promise<boolean> {
  if (typeof Notification === 'undefined') return false
  // 权限自检（纵深防御）：调用方应先过 shouldNotifyFormResponse 门控，
  // 这里再查一次与 fireBrowserNotification 同口径，权限被收回时静默不弹。
  if ((await formNotifyPermission()) !== 'granted') return false
  const meta = await fetchFormMeta(formId)
  const summary = summarizeAnswers(eventData.answers, meta.fields)
  try {
    const notif = new Notification(formNotifyTitle(meta.title), {
      body: summary || '点击查看回复详情',
      tag: `datasail:form-response:${formId}`,
    })
    notif.onclick = () => {
      notif.close()
      window.focus()
      opts.onActivate(formId)
    }
    return true
  } catch {
    return false
  }
}

/** 通知点击后的默认导航：跳转该表单回复页（hash 路由，与 App.tsx 一致） */
export function formResponsesRoute(formId: number): string {
  return `#/forms/${formId}/responses`
}
