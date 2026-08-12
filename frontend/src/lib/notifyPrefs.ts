// 通知偏好（localStorage 持久化）：设置页读写，NotificationCenter 消费。
// Run31-E：
// - 站内通知按类型开关（关闭 = 前端过滤不显示，通知写入链路零改动）；
// - 浏览器系统通知提醒（Notification API，权限被拒/不支持时静默降级）；
// - 桌面 Tauri 通知可选触发（插件未配置时静默跳过，不做硬依赖）。
//
// 选型说明：偏好放 localStorage 而非后端 user settings——
// 1) 「关闭某类型 = 前端过滤不显示」的要求下偏好只影响前端展示，
//    后端通知写入链路（notify.py → notifications 表）零改动、零迁移；
// 2) 与既有纯前端偏好（theme.ts / prefs.ts）同一模式：免接口、改完即生效；
// 3) 类型开关同时控制站内展示与系统弹窗（关闭某类型 = 该类型站内不显示、
//    也不再弹系统通知），两处口径一致。
import type { NotificationItem } from '../types'

export type NotificationKind = NotificationItem['kind']

/** 现有 kind 集合（与后端 notify.py 写入的种类对齐，顺序即设置页 / 通知中心展示顺序；
 *  Run36-A：system = 管理员强制下线等系统事件；Run39-B：webhook_auto_disabled；
 *  Run41-E：row_change = 调度运行行数差异告警） */
export const NOTIFICATION_KINDS: NotificationKind[] = [
  'schedule_failed',
  'schedule_auto_paused',
  'webhook_auto_disabled',
  'run_failed',
  'row_change',
  'key_expiring',
  'system',
]

/** 类型文案（设置页行标题 / 浏览器系统通知标题，与通知中心徽标 label 同源） */
export const KIND_LABELS: Record<NotificationKind, string> = {
  schedule_failed: '定时任务失败',
  schedule_auto_paused: '定时任务自动暂停',
  webhook_auto_disabled: 'Webhook 自动停用',
  run_failed: '运行失败',
  row_change: '行数异常',
  key_expiring: 'API Key 预警',
  system: '系统通知',
}

/** 类型文案（浏览器系统通知标题用） */
export function kindLabel(kind: NotificationKind): string {
  return KIND_LABELS[kind] ?? kind
}

/* ---------------- 偏好读写（localStorage） ---------------- */

const KINDS_KEY = 'datasail:pref:notify_kinds'
const SYSTEM_KEY = 'datasail:pref:notify_system'
const LAST_FIRED_KEY = 'datasail:pref:notify_last_fired_id'

/** 偏好变化事件：设置页写入后派发，NotificationCenter 监听同步过滤/计数（同标签页） */
export const NOTIFY_PREFS_CHANGED = 'datasail:notify-prefs-changed'

export type KindPrefs = Record<NotificationKind, boolean>

export function defaultKindPrefs(): KindPrefs {
  return {
    schedule_failed: true,
    schedule_auto_paused: true,
    webhook_auto_disabled: true,
    run_failed: true,
    row_change: true,
    key_expiring: true,
    system: true,
  }
}

/** 各类型站内通知开关（默认全开；非法值/缺项回退默认） */
export function getNotifyKindPrefs(): KindPrefs {
  const prefs = defaultKindPrefs()
  try {
    const raw = localStorage.getItem(KINDS_KEY)
    if (raw) {
      const obj = JSON.parse(raw) as Partial<Record<NotificationKind, boolean>>
      for (const k of NOTIFICATION_KINDS) {
        if (typeof obj[k] === 'boolean') prefs[k] = obj[k]
      }
    }
  } catch {
    /* localStorage 不可用时保持默认 */
  }
  return prefs
}

export function setNotifyKindPrefs(prefs: KindPrefs) {
  try {
    localStorage.setItem(KINDS_KEY, JSON.stringify(prefs))
  } catch {
    /* ignore */
  }
  window.dispatchEvent(new Event(NOTIFY_PREFS_CHANGED))
}

/** 浏览器系统通知总开关（默认关） */
export function getSystemNotify(): boolean {
  try {
    return localStorage.getItem(SYSTEM_KEY) === '1'
  } catch {
    return false
  }
}

export function setSystemNotify(v: boolean) {
  try {
    localStorage.setItem(SYSTEM_KEY, v ? '1' : '0')
  } catch {
    /* ignore */
  }
  window.dispatchEvent(new Event(NOTIFY_PREFS_CHANGED))
}

/* ---------------- 权限 ---------------- */

export type SystemNotifyPermission = 'granted' | 'denied' | 'default' | 'unsupported'

/**
 * 解析浏览器通知权限态（Permissions API 优先，Notification.permission 兜底）。
 *
 * 说明：部分环境（如无头 Chromium / 自动化工具）下两者可能不同步——
 * Playwright grantPermissions 后 Permissions API 为 granted 而 Notification.permission
 * 仍读 denied；反之真实浏览器里站点未请求过时前者 prompt、后者 default。
 * 任一来源 granted 即视为可弹；任一来源 denied 即视为被拒（无头环境即使
 * prompt 也永远不会弹系统级请求，按 denied 处理，开关显示不可用原因）。
 */
export async function systemNotifyPermission(): Promise<SystemNotifyPermission> {
  if (typeof Notification === 'undefined') return 'unsupported'
  let apiState: PermissionState | null = null
  try {
    apiState = (await navigator.permissions.query({ name: 'notifications' })).state
  } catch {
    /* Permissions API 不可用（旧浏览器）时回退 Notification.permission */
  }
  const legacy = Notification.permission
  if (apiState === 'granted' || legacy === 'granted') return 'granted'
  if (apiState === 'denied' || legacy === 'denied') return 'denied'
  return 'default'
}

/**
 * 首次开启：'default' 态发起浏览器权限请求，返回请求后的权限态。
 * 已授权/已拒绝直接返回当前态（浏览器不允许再次弹请求）。
 */
export async function requestSystemNotifyPermission(): Promise<SystemNotifyPermission> {
  if (typeof Notification === 'undefined') return 'unsupported'
  const before = await systemNotifyPermission()
  if (before !== 'default') return before
  try {
    await Notification.requestPermission()
  } catch {
    return 'denied'
  }
  return systemNotifyPermission()
}

/* ---------------- 弹通知 ---------------- */

let lastFiredIdCache: number | null = null

/** 已弹系统通知的最大通知 id（localStorage 持久化：刷新/重开不重复弹历史通知） */
export function getLastFiredNotificationId(): number {
  if (lastFiredIdCache === null) {
    try {
      lastFiredIdCache = Number(localStorage.getItem(LAST_FIRED_KEY)) || 0
    } catch {
      lastFiredIdCache = 0
    }
  }
  return lastFiredIdCache
}

export function setLastFiredNotificationId(id: number) {
  lastFiredIdCache = id
  try {
    localStorage.setItem(LAST_FIRED_KEY, String(id))
  } catch {
    /* ignore */
  }
}

/** 浏览器系统通知：title=类型文案、body=内容摘要；点击聚焦窗口并跳转通知中心。
 *  权限判定走 systemNotifyPermission（Permissions API 优先，见上）。 */
export async function fireBrowserNotification(n: NotificationItem, onClick: () => void): Promise<boolean> {
  if (typeof Notification === 'undefined') return false
  if ((await systemNotifyPermission()) !== 'granted') return false
  try {
    const notif = new Notification(kindLabel(n.kind), {
      body: n.body || n.title,
      tag: `datasail:${n.id}`,
    })
    notif.onclick = () => {
      notif.close?.()
      onClick()
    }
    return true
  } catch {
    return false
  }
}

/**
 * 桌面 Tauri 通知（可选，不做硬依赖）：直调 notification 插件命令，Rust 侧已注册
 * tauri-plugin-notification 且 capabilities 授予 notification:default（Run34-A）。
 * Tauri v2 的 __TAURI__.notification 命名空间需前端引入 @tauri-apps/plugin-notification
 * 才存在；本仓库仅依赖 withGlobalTauri 注入的 core，故沿用 shell 同款模式
 * （AboutDialog.openDownload：core.invoke 直调 plugin:shell|open）直调
 * plugin:notification|notify；未配置 / 调用失败静默跳过。
 */
export function fireDesktopNotification(n: NotificationItem): boolean {
  try {
    const tauri = (
      window as unknown as {
        __TAURI__?: { core?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> } }
      }
    ).__TAURI__
    if (!tauri?.core?.invoke) return false
    void tauri.core
      .invoke('plugin:notification|notify', {
        options: { title: kindLabel(n.kind), body: n.body || n.title },
      })
      .catch(() => {
        /* 桌面端通知失败（权限未授予等）：静默降级 */
      })
    return true
  } catch {
    return false
  }
}
