import { useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { adminApi, api, authApi, backupApi, getMustChangePassword, meApi, notificationsApi, notifyMeUpdated, setMe, setMustChangePassword, settingsApi } from '../api/client'
import type { AlertConfigState } from '../api/client'
import { ConfirmDialog, Modal, Segmented, Toggle } from '../components/ui'
import { SkeletonBlock } from '../components/Skeleton'
import { toast } from '../lib/toast'
import { fmtRelative, fmtTime } from '../lib/time'
import type { BackupCodesStatus, PasswordPolicy, RetentionCleanupResult, RetentionSettings, RowChangeThresholdSettings, SecuritySettings, SessionSettings, UserRateLimitSettings } from '../types'
import { passwordRuleText, validatePasswordPolicy } from '../lib/passwordPolicy'
import {
  NOTIFICATION_KINDS,
  getNotifyKindPrefs,
  getSystemNotify,
  kindLabel,
  requestSystemNotifyPermission,
  setNotifyKindPrefs,
  setSystemNotify,
  systemNotifyPermission,
} from '../lib/notifyPrefs'
import type { KindPrefs, NotificationKind, SystemNotifyPermission } from '../lib/notifyPrefs'
import AboutDialog from '../components/AboutDialog'
import {
  CANVAS_BG_OPTIONS,
  CANVAS_ZOOM_OPTIONS,
  PAGE_SIZE_OPTIONS,
  getCanvasBackground,
  getCanvasZoom,
  getControlsAutoCollapse,
  getMagneticGuide,
  getPageSize,
  setCanvasBackground,
  setCanvasZoom,
  setControlsAutoCollapse,
  setMagneticGuide,
  setPageSize,
} from '../lib/prefs'
import type { CanvasBackgroundPref, CanvasZoomPref, PageSizePref } from '../lib/prefs'
import { THEME_CHANGE_EVENT, THEME_OPTIONS, applyThemeAndNotify, getThemePref, setThemePref } from '../lib/theme'
import type { ThemePref } from '../lib/theme'
import type { BackupExportPayload, BackupImportPreview, FlowVersionKeepSettings, TotpSetup, UserSessionItem } from '../types'

/* 左分组导航（AFFiNE 借鉴 H5）：账号 / 外观 / 默认配置 / 通知 / 安全 / 数据备份 / 数据保留 / 告警推送；
   md 断点以下折叠为顶部横向 Segmented（复用 components/ui.tsx Segmented）。
   数据保留与告警推送为系统级配置，仅管理员展示（TABS 按 isAdmin 过滤渲染）。 */
type Tab = 'account' | 'appearance' | 'prefs' | 'notify' | 'security' | 'devices' | 'backup' | 'retention' | 'alerts' | 'about'

const TABS: { value: Tab; label: string; hint: string }[] = [
  { value: 'account', label: '账号', hint: '用户名、昵称与邮箱' },
  { value: 'appearance', label: '外观', hint: '亮 / 暗主题三档切换' },
  { value: 'prefs', label: '默认配置', hint: '列表分页与画布缩放' },
  { value: 'notify', label: '通知', hint: '站内通知类型与系统提醒' },
  { value: 'security', label: '安全', hint: '登录密码修改与会话时长' },
  { value: 'devices', label: '我的设备', hint: '在线设备与会话管理' },
  { value: 'backup', label: '数据备份', hint: '全量导出 / 恢复导入' },
  { value: 'retention', label: '数据保留', hint: '运行记录 / 通知 / 审计 / 投递记录 / 测试日志 / 登录会话保留天数与版本保留数' },
  { value: 'alerts', label: '告警推送', hint: '失败事件外部 Webhook 通道' },
  { value: 'about', label: '关于', hint: '版本信息与更新检查' },
]

/** Run31-E：通知类型说明（设置页展示）；Run36-A：system = 强制下线等系统事件；
 *  Run39-B：webhook_auto_disabled = Webhook 连续失败自动停用熔断；
 *  Run41-E：row_change = 调度运行行数差异告警（数据对账）；
 *  Run44-B：schedule_skipped = 调度跳过下一次运行（维护窗口/节假日）；
 *  Run46-E：testcase_failed = 测试用例回归失败（一键回归 / 单用例运行） */
const NOTIFY_KIND_DESC: Record<NotificationKind, string> = {
  schedule_failed: '定时任务执行失败且重试耗尽',
  schedule_auto_paused: '连续失败达阈值自动暂停（熔断）',
  webhook_auto_disabled: 'Webhook 连续失败达阈值自动停用（熔断）',
  run_failed: '开放端口调用运行失败',
  testcase_failed: '测试用例一键回归 / 单用例运行有失败用例',
  row_change: '调度运行行数与上次成功运行差异超阈值（数据对账）',
  schedule_skipped: '定时任务跳过下一次运行（维护窗口/节假日单次跳过）',
  key_expiring: 'API Key 即将过期或用量预警',
  system: '管理员强制下线等系统级事件',
}

/** Q1 告警推送：通道 key → 展示名（与后端 ALERT_CHANNELS 对齐） */
const ALERT_CHANNEL_LABELS: Record<keyof AlertConfigState, string> = {
  alert_webhook_url: '通用 Webhook',
  alert_wecom_webhook_url: '企业微信机器人',
  alert_dingtalk_webhook_url: '钉钉机器人',
  alert_feishu_webhook_url: '飞书机器人',
}

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

/** Run28-D：登录会话时长下拉选项（与后端白名单 [15,60,480,1440,10080] 对齐） */
const SESSION_TTL_OPTIONS: { value: number; label: string }[] = [
  { value: 15, label: '15 分钟' },
  { value: 60, label: '1 小时' },
  { value: 480, label: '8 小时' },
  { value: 1440, label: '24 小时' },
  { value: 10080, label: '7 天' },
]

/** Run29-A：登录失败锁定下拉选项（与后端白名单 [3,5,8,10] / [1,5,10,15,30,60] 对齐） */
const FAIL_LIMIT_OPTIONS: { value: number; label: string }[] = [
  { value: 3, label: '3 次' },
  { value: 5, label: '5 次' },
  { value: 8, label: '8 次' },
  { value: 10, label: '10 次' },
]

const LOCK_MINUTES_OPTIONS: { value: number; label: string }[] = [
  { value: 1, label: '1 分钟' },
  { value: 5, label: '5 分钟' },
  { value: 10, label: '10 分钟' },
  { value: 15, label: '15 分钟' },
  { value: 30, label: '30 分钟' },
  { value: 60, label: '60 分钟' },
]

/** Run28-D：分钟数 → 展示文案（toast 回显用；未知值兜底「N 分钟」） */
function sessionTtlLabel(minutes: number): string {
  return SESSION_TTL_OPTIONS.find((o) => o.value === minutes)?.label ?? `${minutes} 分钟`
}

/** Run52-E 通知免打扰：时段时间选项（30 分钟粒度，0-1439 全覆盖） */
const QUIET_TIME_OPTIONS: number[] = Array.from({ length: 48 }, (_, i) => i * 30)

/** Run52-E：分钟数 → HH:MM（本地时间展示，如 1320 → "22:00"） */
function fmtMin(min: number): string {
  return `${String(Math.floor(min / 60)).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`
}

/** 后端 422/409 的 detail 可能是逐条错误数组：统一转成可读的字符串列表 */
function fmtErr(err: any): string[] {
  const m = err?.message
  if (Array.isArray(m)) {
    return m.map((e: any) => {
      if (typeof e === 'string') return e
      const item = e?.item ? `${e.item}：` : ''
      return `${item}${e?.error || e?.message || '无效项'}`
    })
  }
  return [m || '操作失败']
}

export default function SettingsPage() {
  const navigate = useNavigate()
  // O4：登录页首登改密引导跳转 /settings?tab=security，这里读取 URL 参数落位 tab；
  // tab 切换同步回 URL（replace，不产生历史记录）
  const [searchParams, setSearchParams] = useSearchParams()
  const [tab, setTabState] = useState<Tab>(() =>
    searchParams.get('tab') === 'security' ? 'security' : 'account'
  )
  /** O4：强制改密标志（登录响应缓存于 localStorage）——置位时常驻横幅，改密成功后消失 */
  const [mustChange, setMustChange] = useState<boolean>(getMustChangePassword)

  const setTab = (t: Tab) => {
    setTabState(t)
    setSearchParams({ tab: t }, { replace: true })
  }

  /* ---------- 账号：个人资料 ---------- */
  const [loaded, setLoaded] = useState(false)
  const [username, setUsername] = useState('')
  const [nickname, setNickname] = useState('')
  const [email, setEmail] = useState('')
  const [saving, setSaving] = useState(false)
  /* Run22-B：数据保留为系统级策略，仅管理员展示该 tab */
  const [isAdmin, setIsAdmin] = useState(false)

  /** Run41-F 通知按流程订阅：通知区显示已订阅流程数（null = 未加载） */
  const [subCount, setSubCount] = useState<number | null>(null)
  useEffect(() => {
    let cancelled = false
    meApi
      .getNotifySubscriptions()
      .then((r) => {
        if (!cancelled) setSubCount(r.flow_ids.length)
      })
      .catch(() => {
        /* 非关键展示，加载失败静默（流程页可重试） */
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    authApi
      .me()
      .then((u) => {
        if (cancelled) return
        setUsername(u.username)
        setNickname(u.nickname ?? '')
        setEmail(u.email ?? '')
        setIsAdmin(u.is_admin)
        // Run45-D：强制 2FA 策略状态（普通用户设置页安全区提示条数据源）
        setRequire2faPolicy(u.require_2fa === true)
        // Run46-D：密码复杂度策略（改密表单动态提示数据源；普通用户无需管理员权限）
        setPasswordPolicy({
          password_min_length: u.password_min_length,
          password_require_complex: u.password_require_complex === true,
        })
        setLoaded(true)
      })
      .catch((err: any) => {
        if (!cancelled) toast.error(`加载资料失败：${err.message}`)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const saveProfile = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmedNick = nickname.trim()
    const trimmedEmail = email.trim()
    if (trimmedEmail && !EMAIL_RE.test(trimmedEmail)) {
      toast.error('邮箱格式不正确，请检查后重试')
      return
    }
    if (trimmedNick.length > 64) {
      toast.error('昵称最长 64 个字符')
      return
    }
    setSaving(true)
    try {
      const me = await meApi.update({ nickname: trimmedNick, email: trimmedEmail })
      setMe({ id: me.id, username: me.username, nickname: me.nickname, email: me.email, is_admin: me.is_admin, is_active: me.is_active })
      notifyMeUpdated() // 顶栏 UserChip 即时刷新
      setNickname(me.nickname ?? '')
      setEmail(me.email ?? '')
      toast.success('资料已保存')
    } catch (err: any) {
      toast.error(err.message || '保存失败')
    } finally {
      setSaving(false)
    }
  }

  /* ---------- 外观：亮/暗主题三档（localStorage，立即生效） ---------- */
  const [theme, setThemeState] = useState<ThemePref>(getThemePref)

  useEffect(() => {
    const sync = (event: Event) => setThemeState((event as CustomEvent<ThemePref>).detail ?? getThemePref())
    window.addEventListener(THEME_CHANGE_EVENT, sync)
    return () => window.removeEventListener(THEME_CHANGE_EVENT, sync)
  }, [])

  const onTheme = (v: ThemePref) => {
    setThemePref(v)
    setThemeState(v)
    applyThemeAndNotify(v)
    toast.success(`主题已切换为「${THEME_OPTIONS.find((o) => o.value === v)?.label ?? v}」`)
  }

  /* ---------- 安全：修改密码 ---------- */
  const [oldPwd, setOldPwd] = useState('')
  const [newPwd, setNewPwd] = useState('')
  const [confirmPwd, setConfirmPwd] = useState('')
  const [changing, setChanging] = useState(false)
  /** Run46-D：密码复杂度策略（/auth/me 回显；改密表单按当前生效策略动态提示/拦截） */
  const [passwordPolicy, setPasswordPolicy] = useState<PasswordPolicy>({
    password_min_length: 8,
    password_require_complex: false,
  })
  /** Run46-D：新密码即时校验（红字提示；满足策略才允许提交） */
  const newPwdError = newPwd ? validatePasswordPolicy(passwordPolicy, newPwd) : null
  const confirmError = confirmPwd && newPwd !== confirmPwd ? '两次输入的新密码不一致' : null

  const changePassword = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!oldPwd) {
      toast.error('请输入当前密码')
      return
    }
    const policyErr = validatePasswordPolicy(passwordPolicy, newPwd)
    if (policyErr) {
      toast.error(policyErr)
      return
    }
    if (newPwd !== confirmPwd) {
      toast.error('两次输入的新密码不一致')
      return
    }
    if (newPwd === oldPwd) {
      toast.error('新密码不能与当前密码相同')
      return
    }
    setChanging(true)
    try {
      await meApi.changePassword(oldPwd, newPwd)
      setOldPwd('')
      setNewPwd('')
      setConfirmPwd('')
      // O4：改密成功 → 清除本地强制改密缓存，常驻横幅即时消失（后端标志已同步清零）
      setMustChangePassword(false)
      setMustChange(false)
      toast.success('密码已修改，当前设备保持登录')
      if (mustChange) navigate('/dashboard', { replace: true })
    } catch (err: any) {
      toast.error(err.message || '修改失败')
    } finally {
      setChanging(false)
    }
  }

  /* ---------- 安全：两步验证 + 活跃设备（Run41-A） ---------- */
  const [totpEnabled, setTotpEnabled] = useState(false)
  const [securityLoaded, setSecurityLoaded] = useState(false)
  /** Run45-D：强制 2FA 策略状态（/auth/me 回显；True 且本人未绑定时展示系统要求提示条） */
  const [require2faPolicy, setRequire2faPolicy] = useState(false)
  const [totpSetup, setTotpSetup] = useState<TotpSetup | null>(null) // 待绑定的密钥（secret 仅此一次展示）
  const [bindCode, setBindCode] = useState('')
  const [binding, setBinding] = useState(false)
  const [unbindCode, setUnbindCode] = useState('')
  const [unbinding, setUnbinding] = useState(false)
  /* Run42-B：一次性恢复码（丢失验证器设备的自助兜底） */
  const [backupStatus, setBackupStatus] = useState<BackupCodesStatus | null>(null)
  const [newBackupCodes, setNewBackupCodes] = useState<string[] | null>(null) // 本次生成的明文码（仅此一次展示）
  const [backupConfirm, setBackupConfirm] = useState(false) // 二次确认弹窗（重生成作废旧码）
  const [generatingBackup, setGeneratingBackup] = useState(false)
  const [sessions, setSessions] = useState<UserSessionItem[] | null>(null)
  const [revokingId, setRevokingId] = useState<number | null>(null)

  /** 进入安全 tab 时加载：2FA 状态 + 恢复码状态 + 活跃设备列表 */
  useEffect(() => {
    if (tab !== 'security' || securityLoaded) return
    let cancelled = false
    Promise.all([authApi.me(), authApi.backupCodesStatus(), authApi.sessions()])
      .then(([me, backup, list]) => {
        if (cancelled) return
        setTotpEnabled(me.totp_enabled)
        setBackupStatus(backup)
        setSessions(list)
        setSecurityLoaded(true)
      })
      .catch((err: any) => {
        if (!cancelled) toast.error(`加载安全设置失败：${err.message}`)
      })
    return () => {
      cancelled = true
    }
  }, [tab, securityLoaded])

  /** 绑定第一步：生成密钥并展示 otpauth URI（secret 仅本次返回） */
  const onSetup2fa = async () => {
    try {
      const setup = await authApi.setup2fa()
      setTotpSetup(setup)
      setBindCode('')
      toast.success('已生成绑定密钥，请在验证器 App 中添加')
    } catch (err: any) {
      toast.error(err.message || '生成密钥失败')
    }
  }

  /** 绑定第二步：验证码确认后生效（此后登录需两步验证） */
  const onBind2fa = async () => {
    if (bindCode.length !== 6) {
      toast.error('请输入 6 位验证码')
      return
    }
    setBinding(true)
    try {
      await authApi.enable2fa(bindCode)
      setTotpEnabled(true)
      setTotpSetup(null)
      setBindCode('')
      toast.success('两步验证已开启，下次登录需输入动态验证码')
    } catch (err: any) {
      toast.error(err.message || '绑定失败')
    } finally {
      setBinding(false)
    }
  }

  /** 解绑：需验证当前验证码（防止会话静默关闭安全措施） */
  const onUnbind2fa = async () => {
    if (unbindCode.length !== 6) {
      toast.error('请输入 6 位验证码')
      return
    }
    setUnbinding(true)
    try {
      await authApi.disable2fa(unbindCode)
      setTotpEnabled(false)
      setUnbindCode('')
      setBackupStatus(null) // 解绑同时作废恢复码（后端已清空）
      toast.success('两步验证已关闭')
    } catch (err: any) {
      toast.error(err.message || '解绑失败')
    } finally {
      setUnbinding(false)
    }
  }

  /* ---------- 我的设备（orgspace P3-I）：GET/DELETE /api/me/devices ---------- */

  /** 设备行形状：与 backend/app/routers/devices.py _device_out 逐字段对齐 */
  interface MyDeviceItem {
    id: number
    ip: string
    user_agent: string
    device_type: string
    browser: string
    created_at: string | null
    last_seen_at: string | null
    current: boolean
  }
  const [devices, setDevices] = useState<MyDeviceItem[] | null>(null)
  const [offliningId, setOffliningId] = useState<number | null>(null)

  /** 进入我的设备 tab 时加载设备列表 */
  useEffect(() => {
    if (tab !== 'devices') return
    let cancelled = false
    api<{ devices: MyDeviceItem[] }>('/api/me/devices')
      .then((out) => {
        if (!cancelled) setDevices(out.devices)
      })
      .catch((err: any) => {
        if (!cancelled) toast.error(`加载设备列表失败：${err.message}`)
      })
    return () => {
      cancelled = true
    }
  }, [tab])

  /** 单独下线一台设备：删会话行即 token 立即失效；当前设备自下线后由全局 401 兜底跳登录 */
  const onDeviceOffline = async (d: MyDeviceItem) => {
    setOffliningId(d.id)
    try {
      await api<{ ok: boolean }>(`/api/me/devices/${d.id}`, { method: 'DELETE' })
      if (d.current) {
        toast.success('当前设备已下线，请重新登录')
        return // 401 兜底会跳回登录页
      }
      setDevices((prev) => (prev ? prev.filter((x) => x.id !== d.id) : prev))
      toast.success(`${d.device_type} · ${d.browser} 已下线`)
    } catch (err: any) {
      toast.error(err.message || '下线失败')
    } finally {
      setOffliningId(null)
    }
  }

  /** Run42-B：生成恢复码（二次确认后调用；重新生成会作废旧码） */
  const onGenerateBackup = async () => {
    setGeneratingBackup(true)
    try {
      const out = await authApi.generateBackupCodes()
      setNewBackupCodes(out.codes) // 明文仅此一次展示，关闭后不可再查
      setBackupStatus({ generated: true, count: out.codes.length })
      toast.success('已生成 8 个恢复码，请立即保存')
    } catch (err: any) {
      toast.error(err.message || '生成恢复码失败')
    } finally {
      setGeneratingBackup(false)
    }
  }

  /** Run42-B：用户点击「我已保存」关闭明文弹窗 → 刷新剩余数量 */
  const onBackupCodesSaved = async () => {
    setNewBackupCodes(null)
    try {
      setBackupStatus(await authApi.backupCodesStatus())
    } catch {
      // 静默：下次进入安全 tab 会重新加载
    }
  }

  /** 下线指定设备：删会话行即该设备 token 立即失效；当前设备下线后由全局 401 兜底跳登录 */
  const onRevokeSession = async (s: UserSessionItem) => {
    setRevokingId(s.id)
    try {
      await authApi.revokeSession(s.id)
      if (s.current) {
        toast.success('当前设备已下线，请重新登录')
        return // 401 兜底会跳回登录页
      }
      setSessions((prev) => (prev ? prev.filter((x) => x.id !== s.id) : prev))
      toast.success('该设备已下线')
    } catch (err: any) {
      toast.error(err.message || '下线失败')
    } finally {
      setRevokingId(null)
    }
  }

  const copyOtpauth = async () => {
    if (!totpSetup) return
    try {
      await navigator.clipboard.writeText(totpSetup.otpauth_url)
      toast.success('绑定链接已复制')
    } catch {
      toast.error('复制失败，请手动选择复制')
    }
  }

  /* ---------- 默认配置（localStorage，立即生效） ---------- */
  const [pageSize, setPageSizeState] = useState<PageSizePref>(getPageSize)
  const [canvasZoom, setCanvasZoomState] = useState<CanvasZoomPref>(getCanvasZoom)
  /* H4：画布背景三档 + 缩放控件自动收起 */
  const [canvasBg, setCanvasBgState] = useState<CanvasBackgroundPref>(getCanvasBackground)
  const [controlsAutoCollapse, setControlsAutoCollapseState] = useState(getControlsAutoCollapse)
  /* Run20-A：拖动对齐辅助线开关（localStorage 持久化，默认开） */
  const [magneticGuide, setMagneticGuideState] = useState(getMagneticGuide)

  const onPageSize = (v: PageSizePref) => {
    setPageSize(v)
    setPageSizeState(v)
    toast.success(`列表每页条数已设为 ${v}`)
  }

  const onCanvasZoom = (v: CanvasZoomPref) => {
    setCanvasZoom(v)
    setCanvasZoomState(v)
    const label = CANVAS_ZOOM_OPTIONS.find((o) => o.value === v)?.label ?? v
    toast.success(`画布默认缩放已设为「${label}」`)
  }

  const onCanvasBg = (v: CanvasBackgroundPref) => {
    setCanvasBackground(v)
    setCanvasBgState(v)
    const label = CANVAS_BG_OPTIONS.find((o) => o.value === v)?.label ?? v
    toast.success(`画布背景已设为「${label}」`)
  }

  const onControlsAutoCollapse = (v: boolean) => {
    setControlsAutoCollapse(v)
    setControlsAutoCollapseState(v)
    toast.success(v ? '缩放控件自动收起已开启' : '缩放控件自动收起已关闭')
  }

  const onMagneticGuide = (v: boolean) => {
    setMagneticGuide(v)
    setMagneticGuideState(v)
    toast.success(v ? '已开启拖动对齐辅助线' : '已关闭拖动对齐辅助线')
  }

  /* ---------- Tab6 数据保留（Run22-B：仅管理员；DB 持久化，重启生效） ---------- */
  const [retention, setRetention] = useState<RetentionSettings | null>(null)
  const [retentionLoaded, setRetentionLoaded] = useState(false)
  const [savingRetention, setSavingRetention] = useState(false)
  const [cleaning, setCleaning] = useState(false)
  const [cleanupConfirm, setCleanupConfirm] = useState(false)
  // Run47-D：流程版本保留数（与保留天数并列；默认 50，最小 10）
  const [flowVersionKeep, setFlowVersionKeep] = useState<FlowVersionKeepSettings['flow_version_keep_count']>(50)

  useEffect(() => {
    if (!isAdmin) return
    let cancelled = false
    Promise.all([settingsApi.getRetention(), settingsApi.getFlowVersionKeep()])
      .then(([r, k]) => {
        if (!cancelled) {
          setRetention(r)
          setFlowVersionKeep(k.flow_version_keep_count)
          setRetentionLoaded(true)
        }
      })
      .catch((err: any) => {
        if (!cancelled) toast.error(`加载数据保留策略失败：${err.message}`)
      })
    return () => {
      cancelled = true
    }
  }, [isAdmin])

  const setRetentionField = (key: keyof RetentionSettings, raw: string) => {
    setRetention((prev) => {
      if (!prev) return prev
      const n = Math.max(0, Math.floor(Number(raw) || 0))
      return { ...prev, [key]: n }
    })
  }

  const saveRetention = async () => {
    if (!retention) return
    setSavingRetention(true)
    try {
      const [updated, keep] = await Promise.all([
        settingsApi.updateRetention(retention),
        settingsApi.updateFlowVersionKeep(flowVersionKeep),
      ])
      setRetention(updated)
      setFlowVersionKeep(keep.flow_version_keep_count)
      toast.success('数据保留策略已保存')
    } catch (err: any) {
      toast.error(`保存失败：${err.message}`)
    } finally {
      setSavingRetention(false)
    }
  }

  const runCleanup = async () => {
    setCleanupConfirm(false)
    setCleaning(true)
    try {
      const r: RetentionCleanupResult = await settingsApi.cleanup()
      const parts: string[] = []
      if (r.runs.deleted > 0) parts.push(`运行记录 ${r.runs.deleted} 条`)
      if (r.notifications.deleted > 0) parts.push(`通知 ${r.notifications.deleted} 条`)
      if (r.audit.deleted > 0) parts.push(`审计日志 ${r.audit.deleted} 条`)
      // Run48-A：登录会话行清理结果并入提示
      if (r.sessions?.deleted > 0) parts.push(`过期会话 ${r.sessions.deleted} 条`)
      toast.success(parts.length ? `清理完成：${parts.join('、')}` : '没有需要清理的历史数据')
      // 清理可能改动了运行/通知/审计数据，刷新设置值（保留天数不变，但回显最新）
      setRetention(await settingsApi.getRetention())
    } catch (err: any) {
      toast.error(`清理失败：${err.message}`)
    } finally {
      setCleaning(false)
    }
  }

  /* ---------- Run28-D 登录会话时长（仅管理员；DB 持久化，新登录生效） ---------- */
  const [sessionTtl, setSessionTtl] = useState<SessionSettings['session_ttl_minutes'] | null>(null)
  const [savingSession, setSavingSession] = useState(false)

  useEffect(() => {
    if (!isAdmin) return
    let cancelled = false
    settingsApi
      .getSession()
      .then((r) => {
        if (!cancelled) setSessionTtl(r.session_ttl_minutes)
      })
      .catch((err: any) => {
        if (!cancelled) toast.error(`加载登录会话时长失败：${err.message}`)
      })
    return () => {
      cancelled = true
    }
  }, [isAdmin])

  const onSessionTtl = async (minutes: number) => {
    if (sessionTtl === minutes || savingSession) return
    setSavingSession(true)
    try {
      // 后端白名单校验：非法值回退当前生效值，回显后端实际值
      const r = await settingsApi.updateSession(minutes)
      setSessionTtl(r.session_ttl_minutes)
      toast.success(`登录会话时长已设为「${sessionTtlLabel(r.session_ttl_minutes)}」，新登录生效`)
    } catch (err: any) {
      toast.error(`保存失败：${err.message}`)
    } finally {
      setSavingSession(false)
    }
  }

  /* ---------- Run29-A 登录失败锁定（仅管理员；DB 持久化，保存即生效） ---------- */
  const [loginLock, setLoginLock] = useState<SecuritySettings | null>(null)
  const [savingLoginLock, setSavingLoginLock] = useState(false)

  useEffect(() => {
    if (!isAdmin) return
    let cancelled = false
    settingsApi
      .getSecurity()
      .then((r) => {
        if (!cancelled) setLoginLock(r)
      })
      .catch((err: any) => {
        if (!cancelled) toast.error(`加载登录失败锁定配置失败：${err.message}`)
      })
    return () => {
      cancelled = true
    }
  }, [isAdmin])

  const onLoginLockChange = async (values: Partial<SecuritySettings>) => {
    if (savingLoginLock) return
    setSavingLoginLock(true)
    try {
      // 后端白名单校验：非法值回退当前生效值，回显后端实际值（保存即生效）
      const r = await settingsApi.updateSecurity(values)
      setLoginLock(r)
      const limitLabel = FAIL_LIMIT_OPTIONS.find((o) => o.value === r.login_fail_limit)?.label ?? `${r.login_fail_limit} 次`
      const minutesLabel = LOCK_MINUTES_OPTIONS.find((o) => o.value === r.login_lock_minutes)?.label ?? `${r.login_lock_minutes} 分钟`
      toast.success(`登录失败锁定已更新：连续失败 ${limitLabel} 锁定 ${minutesLabel}，立即生效`)
    } catch (err: any) {
      toast.error(`保存失败：${err.message}`)
    } finally {
      setSavingLoginLock(false)
    }
  }

  /** Run45-D：强制全员 2FA 策略开关（仅管理员；DB 持久化，保存即生效，下一次登录校验即按新策略判定） */
  const onRequire2faToggle = async (v: boolean) => {
    if (savingLoginLock) return
    setSavingLoginLock(true)
    try {
      const r = await settingsApi.updateSecurity({ require_2fa: v })
      setLoginLock(r)
      setRequire2faPolicy(r.require_2fa === true)
      toast.success(
        v
          ? '已开启强制 2FA：未开启两步验证的用户登录时将先完成绑定'
          : '已关闭强制 2FA：未开启两步验证的用户可正常登录'
      )
    } catch (err: any) {
      toast.error(`保存失败：${err.message}`)
    } finally {
      setSavingLoginLock(false)
    }
  }

  /* ---------- Run46-D 密码复杂度策略（仅管理员；DB 持久化，保存即生效） ---------- */
  /** 最小长度输入框原始值（字符串态，保存时校验 6~64 整数） */
  const [policyMinLengthRaw, setPolicyMinLengthRaw] = useState('')
  const [savingPolicy, setSavingPolicy] = useState(false)

  /** 管理员当前生效策略（loginLock 由 GET /api/settings/security 回显，含密码策略键） */
  const policyMinLength = loginLock?.password_min_length ?? passwordPolicy.password_min_length
  const policyComplex = loginLock?.password_require_complex ?? passwordPolicy.password_require_complex

  const savePolicyMinLength = async () => {
    if (savingPolicy) return
    const n = Number(policyMinLengthRaw)
    // 前端先拦明显非法值（与后端 6~64 校验一致）；非法值不发起请求
    if (!Number.isInteger(n) || n < 6 || n > 64) {
      toast.error('请输入 6-64 的整数（密码最小长度）')
      return
    }
    setSavingPolicy(true)
    try {
      const r = await settingsApi.updateSecurity({ password_min_length: n })
      setLoginLock(r)
      setPolicyMinLengthRaw(String(r.password_min_length ?? n))
      toast.success(`密码最小长度已设为 ${r.password_min_length ?? n} 位，立即生效`)
    } catch (err: any) {
      toast.error(`保存失败：${err.message}`)
    } finally {
      setSavingPolicy(false)
    }
  }

  /** 复杂要求开关（True = 密码需至少包含大写/小写/数字/符号中的 3 类） */
  const onComplexToggle = async (v: boolean) => {
    if (savingPolicy) return
    setSavingPolicy(true)
    try {
      const r = await settingsApi.updateSecurity({ password_require_complex: v })
      setLoginLock(r)
      setPasswordPolicy((p) => ({ ...p, password_require_complex: v }))
      toast.success(
        v
          ? '已开启密码复杂度要求：新密码需包含大写/小写/数字/符号中的至少 3 类'
          : '已关闭密码复杂度要求：新密码仅需满足最小长度'
      )
    } catch (err: any) {
      toast.error(`保存失败：${err.message}`)
    } finally {
      setSavingPolicy(false)
    }
  }

  /* ---------- Run41-C 开放端口用户限流（仅管理员；DB 持久化，保存即生效） ---------- */
  const [userRateLimit, setUserRateLimit] = useState<UserRateLimitSettings['user_rate_limit_per_minute'] | null>(null)
  const [userRateLimitRaw, setUserRateLimitRaw] = useState('')
  const [savingUserRateLimit, setSavingUserRateLimit] = useState(false)

  useEffect(() => {
    if (!isAdmin) return
    let cancelled = false
    settingsApi
      .getUserRateLimit()
      .then((r) => {
        if (!cancelled) {
          setUserRateLimit(r.user_rate_limit_per_minute)
          setUserRateLimitRaw(String(r.user_rate_limit_per_minute))
        }
      })
      .catch((err: any) => {
        if (!cancelled) toast.error(`加载开放端口用户限流失败：${err.message}`)
      })
    return () => {
      cancelled = true
    }
  }, [isAdmin])

  const saveUserRateLimit = async () => {
    if (userRateLimit === null || savingUserRateLimit) return
    const n = Number(userRateLimitRaw)
    // 前端先拦明显非法值（与后端 [1,10000] 校验一致）；非法值不发起请求
    if (!Number.isInteger(n) || n < 1 || n > 10000) {
      toast.error('请输入 1-10000 的整数（次/分钟）')
      return
    }
    setSavingUserRateLimit(true)
    try {
      const r = await settingsApi.updateUserRateLimit(n)
      setUserRateLimit(r.user_rate_limit_per_minute)
      setUserRateLimitRaw(String(r.user_rate_limit_per_minute))
      toast.success(`开放端口用户限流已设为 ${r.user_rate_limit_per_minute} 次/分钟，立即生效`)
    } catch (err: any) {
      toast.error(`保存失败：${err.message}`)
    } finally {
      setSavingUserRateLimit(false)
    }
  }

  /* ---------- Tab5 数据备份/恢复（J1 全量导出导入） ---------- */
  const [exporting, setExporting] = useState(false)
  const importRef = useRef<HTMLInputElement>(null)
  const [importing, setImporting] = useState(false)
  const [pending, setPending] = useState<BackupExportPayload | null>(null)
  const [pendingFileName, setPendingFileName] = useState('')
  const [preview, setPreview] = useState<BackupImportPreview['preview'] | null>(null)
  const [importErrors, setImportErrors] = useState<string[]>([])
  const [mode, setMode] = useState<'error' | 'overwrite'>('error')

  const onExport = async () => {
    setExporting(true)
    try {
      const payload = await backupApi.export()
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `datasail-backup-${new Date().toISOString().slice(0, 10)}.json`
      a.click()
      URL.revokeObjectURL(url)
      toast.success(`已导出 ${payload.flows.length} 流程 / ${payload.datasources.length} 数据源 / ${payload.schedules.length} 定时任务`)
    } catch (err: any) {
      toast.error(`导出失败：${err.message}`)
    } finally {
      setExporting(false)
    }
  }

  const runDryRun = async (data: BackupExportPayload) => {
    setImportErrors([])
    setPreview(null)
    try {
      const r = await backupApi.preview(data)
      setPreview(r.preview)
    } catch (err: any) {
      setImportErrors(fmtErr(err))
    }
  }

  const onPickFile = async (file: File | undefined) => {
    if (!file) return
    try {
      const data = JSON.parse(await file.text()) as BackupExportPayload
      if (data.format !== 'datasail-backup') {
        setImportErrors(['不是 DataSail 备份文件（请选择设置页导出的 JSON 备份）'])
        setPending(null)
        setPreview(null)
        return
      }
      setPending(data)
      setPendingFileName(file.name)
      setMode('error')
      await runDryRun(data)
    } catch (err: any) {
      setPending(null)
      setPreview(null)
      setImportErrors([err instanceof SyntaxError ? '文件不是有效的 JSON，请检查备份文件' : (err.message || '读取文件失败')])
    } finally {
      if (importRef.current) importRef.current.value = ''
    }
  }

  const onConfirmImport = async () => {
    if (!pending) return
    const c = preview?.counts.conflict
    const conflictNames = [
      ...(c && c.flows ? [`${c.flows} 流程`] : []),
      ...(c && c.datasources ? [`${c.datasources} 数据源`] : []),
      ...(c && c.schedules ? [`${c.schedules} 定时任务`] : []),
    ].join('、')
    if (c && (c.flows + c.datasources + c.schedules) > 0 && mode === 'error') {
      toast.error(`存在 ${conflictNames} 名称冲突，请选择「覆盖」后重试，或先处理现有资源`)
      return
    }
    setImporting(true)
    try {
      const r = await backupApi.import(pending, mode)
      const created = `${r.created.flows} 流程 / ${r.created.datasources} 数据源 / ${r.created.schedules} 定时任务`
      const overwritten = r.overwritten.flows + r.overwritten.datasources + r.overwritten.schedules
      toast.success(
        `恢复完成：新建 ${created}${overwritten ? `，覆盖 ${overwritten} 项` : ''}${r.warnings.length ? `，${r.warnings.length} 条提示` : ''}`
      )
      setPending(null)
      setPendingFileName('')
      setPreview(null)
      setImportErrors([])
    } catch (err: any) {
      toast.error(`恢复失败：${fmtErr(err).join('；')}`)
    } finally {
      setImporting(false)
    }
  }

  const counts = preview?.counts
  const conflictTotal = counts ? counts.conflict.flows + counts.conflict.datasources + counts.conflict.schedules : 0
  const overwriteTotal = counts ? counts.overwrite.flows + counts.overwrite.datasources + counts.overwrite.schedules : 0
  const previewWarnings = preview?.warnings ?? []
  /* 数据保留为系统级策略：仅管理员可见该 tab（导航 + Segmented 同步过滤） */
  const visibleTabs = isAdmin ? TABS : TABS.filter((t) => t.value !== 'retention' && t.value !== 'alerts')


  /* ---------- Tab4 告警推送（仅管理员）：三个 Webhook 通道 URL ---------- */
  const [alertConfig, setAlertConfig] = useState<AlertConfigState | null>(null)
  const [alertForm, setAlertForm] = useState<Partial<Record<keyof AlertConfigState, string>>>({})
  const [alertSaving, setAlertSaving] = useState(false)
  const [alertClearing, setAlertClearing] = useState<keyof AlertConfigState | null>(null)

  useEffect(() => {
    if (!isAdmin) return
    let cancelled = false
    adminApi
      .alertConfig()
      .then((cfg) => {
        if (!cancelled) setAlertConfig(cfg)
      })
      .catch((err: any) => {
        if (!cancelled) toast.error(`加载告警推送配置失败：${err.message}`)
      })
    return () => {
      cancelled = true
    }
  }, [isAdmin])

  const saveAlertConfig = async (e: React.FormEvent) => {
    e.preventDefault()
    // 只提交填了内容的通道；留空 = 不修改（与后端 PATCH 语义一致）
    const body: Partial<Record<keyof AlertConfigState, string>> = {}
    for (const key of Object.keys(alertForm) as (keyof AlertConfigState)[]) {
      const v = alertForm[key]?.trim() ?? ''
      if (v) body[key] = v
    }
    if (Object.keys(body).length === 0) {
      toast.error('请至少填写一个通道的 Webhook URL')
      return
    }
    setAlertSaving(true)
    try {
      const cfg = await adminApi.patchAlertConfig(body)
      setAlertConfig(cfg)
      setAlertForm({})
      toast.success('告警推送配置已保存，即刻生效')
    } catch (err: any) {
      toast.error(err.message || '保存失败')
    } finally {
      setAlertSaving(false)
    }
  }

  const clearAlertChannel = async (key: keyof AlertConfigState) => {
    setAlertClearing(key)
    try {
      const cfg = await adminApi.patchAlertConfig({ [key]: '' })
      setAlertConfig(cfg)
      setAlertForm({})
      toast.success(`已清除「${ALERT_CHANNEL_LABELS[key]}」，恢复环境变量/默认关闭`)
    } catch (err: any) {
      toast.error(err.message || '清除失败')
    } finally {
      setAlertClearing(null)
    }
  }

  /* ---------- Run44-C 发送测试通知：配置后一键验证通道可达性 ---------- */
  const [testSending, setTestSending] = useState(false)
  const anyAlertConfigured =
    alertConfig != null &&
    (Object.keys(alertConfig) as (keyof AlertConfigState)[]).some((k) => alertConfig[k].configured)

  const sendTestNotification = async () => {
    setTestSending(true)
    try {
      const res = await notificationsApi.sendTest()
      if (res.note || res.channels.length === 0) {
        toast.info('未配置渠道，请先配置至少一个通道')
        return
      }
      const ok = res.channels.filter((c) => c.status === 'ok')
      const failed = res.channels.filter((c) => c.status === 'error')
      const skipped = res.channels.filter((c) => c.status === 'skipped')
      if (failed.length === 0) {
        toast.success(
          `测试通知发送成功（${ok.length} 个渠道${skipped.length ? `，${skipped.length} 个未配置跳过` : ''}）`
        )
      } else {
        const detail = failed.map((c) => `${c.name}：${c.error ?? '推送失败'}`).join('；')
        toast.error(`测试通知：成功 ${ok.length} / 失败 ${failed.length}（${detail}）`)
      }
    } catch (err: any) {
      toast.error(err.message || '发送测试通知失败')
    } finally {
      setTestSending(false)
    }
  }

  /* ---------- Run31-E 通知：站内类型开关 + 浏览器系统通知（localStorage 持久化） ---------- */
  const [notifyKinds, setNotifyKindsState] = useState<KindPrefs>(getNotifyKindPrefs)
  const [systemNotify, setSystemNotifyState] = useState<boolean>(getSystemNotify)
  const [sysPerm, setSysPerm] = useState<SystemNotifyPermission>('default')

  // 挂载时解析权限态（Permissions API 异步；'default' 占位期间开关可点，解析后按实际态禁用/提示）
  useEffect(() => {
    let cancelled = false
    systemNotifyPermission().then((p) => {
      if (!cancelled) setSysPerm(p)
    })
    return () => {
      cancelled = true
    }
  }, [])

  const onToggleNotifyKind = (k: NotificationKind) => {
    const next = { ...notifyKinds, [k]: !notifyKinds[k] }
    setNotifyKindsState(next)
    setNotifyKindPrefs(next) // 写入即派发 NOTIFY_PREFS_CHANGED，通知中心即时过滤
    toast.success(`站内「${kindLabel(k)}」通知已${next[k] ? '开启' : '关闭'}`)
  }

  const onToggleSystemNotify = async (v: boolean) => {
    if (!v) {
      setSystemNotifyState(false)
      setSystemNotify(false)
      toast.success('系统通知提醒已关闭')
      return
    }
    // 首次开启请求浏览器权限；已授权/已拒绝直接返回当前态（浏览器不允许二次弹请求）
    const perm = await requestSystemNotifyPermission()
    setSysPerm(perm)
    if (perm === 'granted') {
      setSystemNotifyState(true)
      setSystemNotify(true)
      toast.success('系统通知已开启，新通知将弹出系统提醒')
    } else {
      // 静默降级：开关回弹，提示不可用原因（见下方 hint 文案）
      setSystemNotifyState(false)
      setSystemNotify(false)
    }
  }

  const sysNotifyHint =
    sysPerm === 'unsupported'
      ? '当前浏览器不支持系统通知（Notification API 不可用）'
      : sysPerm === 'denied'
        ? '浏览器已拒绝通知权限，请在浏览器站点设置中允许通知后重试'
        : systemNotify
          ? '已授权：新通知到达时将弹出系统提醒，点击提醒可跳转通知中心'
          : '开启后将请求浏览器通知权限，新通知到达时弹出系统提醒（关闭后不再弹）'

  /* ---------- Run41-E 行数差异告警阈值（系统级，仅管理员；0 = 关闭差异告警） ---------- */
  const [rowChangeThreshold, setRowChangeThreshold] = useState<number | null>(null)
  const [savingRowChangeThreshold, setSavingRowChangeThreshold] = useState(false)

  // 进入通知 tab（且管理员）时加载当前阈值
  useEffect(() => {
    if (!isAdmin || tab !== 'notify') return
    let cancelled = false
    settingsApi
      .getRowChangeThreshold()
      .then((r: RowChangeThresholdSettings) => {
        if (!cancelled) setRowChangeThreshold(r.row_change_threshold_percent)
      })
      .catch((err: Error) => {
        if (!cancelled) toast.error(`加载行数差异告警阈值失败：${err.message}`)
      })
    return () => {
      cancelled = true
    }
  }, [isAdmin, tab])

  const saveRowChangeThreshold = async () => {
    if (rowChangeThreshold === null) return
    setSavingRowChangeThreshold(true)
    try {
      const r = await settingsApi.updateRowChangeThreshold(rowChangeThreshold)
      setRowChangeThreshold(r.row_change_threshold_percent)
      toast.success(`行数差异告警阈值已设为 ${r.row_change_threshold_percent}%`)
    } catch (e: any) {
      toast.error(`保存失败：${e.message}`)
    } finally {
      setSavingRowChangeThreshold(false)
    }
  }

  /* ---------- Run52-E 通知免打扰时段（用户级；开启后时段内静默成功类通知，失败必达） ---------- */
  const [quietEnabled, setQuietEnabled] = useState(false)
  const [quietStart, setQuietStart] = useState(22 * 60) // 默认 22:00
  const [quietEnd, setQuietEnd] = useState(7 * 60) // 默认 07:00（跨午夜示例）
  const [savingQuiet, setSavingQuiet] = useState(false)

  // 进入通知 tab 时加载当前偏好（两字段都有 = 开启）
  useEffect(() => {
    if (tab !== 'notify') return
    let cancelled = false
    meApi
      .getNotifyPreferences()
      .then((r) => {
        if (cancelled) return
        if (r.quiet_start_min != null && r.quiet_end_min != null) {
          setQuietEnabled(true)
          setQuietStart(r.quiet_start_min)
          setQuietEnd(r.quiet_end_min)
        } else {
          setQuietEnabled(false)
        }
      })
      .catch(() => {
        /* 非关键展示，加载失败保持默认（保存时会重新拉取校验） */
      })
    return () => {
      cancelled = true
    }
  }, [tab])

  const saveQuietPrefs = async () => {
    setSavingQuiet(true)
    try {
      const r = await meApi.setNotifyPreferences({
        quiet_start_min: quietEnabled ? quietStart : null,
        quiet_end_min: quietEnabled ? quietEnd : null,
      })
      if (r.quiet_start_min != null && r.quiet_end_min != null) {
        toast.success(`免打扰已开启：${fmtMin(r.quiet_start_min)} – ${fmtMin(r.quiet_end_min)}（期间成功类通知静默，失败仍送达）`)
      } else {
        toast.success('通知免打扰已关闭，所有通知照常送达')
      }
    } catch (e: any) {
      toast.error(`保存失败：${e.message}`)
    } finally {
      setSavingQuiet(false)
    }
  }

  return (
    <div className="mx-auto max-w-4xl p-6">
      <h1 className="text-lg font-bold text-[var(--text)]">设置</h1>
      <p className="mb-5 mt-0.5 text-xs text-[var(--text-3)]">
        管理个人资料、外观、通知和登录方式。
      </p>

      <div className="flex items-start gap-6">
        {/* 左 200px 竖向分组导航（md 及以上） */}
        <nav aria-label="设置分组" className="sticky top-6 hidden w-[200px] shrink-0 flex-col gap-1 md:flex">
          {visibleTabs.map((t) => (
            <button
              key={t.value}
              type="button"
              onClick={() => setTab(t.value)}
              aria-pressed={tab === t.value}
              data-testid={`settings-tab-${t.value}`}
              className={`group flex flex-col items-start gap-0.5 rounded-lg px-3 py-2 text-left transition-colors duration-150 ${
                tab === t.value
                  ? 'bg-(--accent-soft) text-(--text)'
                  : 'text-(--text-2) hover:bg-(--bg3) hover:text-(--text)'
              }`}
            >
              <span className="text-[13px] font-medium">{t.label}</span>
              <span className={`text-[11px] ${tab === t.value ? 'text-(--text-3)' : 'text-(--text-3)/70'}`}>
                {t.hint}
              </span>
            </button>
          ))}
        </nav>

        <div className="min-w-0 flex-1">
          {/* 顶部横向 Segmented（md 以下折叠态） */}
          <div className="mb-5 overflow-x-auto md:hidden">
            <Segmented<Tab> value={tab} onChange={setTab} options={visibleTabs.map((t) => ({ value: t.value, label: t.label }))} />
          </div>

          {tab === 'account' && (
            <form onSubmit={saveProfile} className="card grid gap-4 p-5">
              <div>
                <span className="label mb-1.5 block">用户名（不可修改）</span>
                <input className="input opacity-60" value={username} readOnly disabled placeholder="加载中…" />
              </div>
              <div>
                <span className="label mb-1.5 block">昵称</span>
                <input
                  className="input"
                  value={nickname}
                  onChange={(e) => setNickname(e.target.value)}
                  maxLength={64}
                  placeholder="显示在导航栏的名字，留空则显示用户名"
                  disabled={!loaded}
                />
              </div>
              <div>
                <span className="label mb-1.5 block">邮箱</span>
                <input
                  className="input"
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  maxLength={128}
                  placeholder="用于账号联系，全系统唯一"
                  disabled={!loaded}
                />
              </div>
              <div className="flex items-center gap-3">
                <button type="submit" className="btn btn-primary" disabled={saving || !loaded}>
                  {saving ? '保存中…' : '保存'}
                </button>
                <span className="text-xs text-[var(--text-3)]">保存后导航栏即时显示新昵称</span>
              </div>
            </form>
          )}

          {tab === 'appearance' && (
            <div className="card grid gap-3 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <div className="text-[13px] font-medium text-[var(--text)]">主题</div>
                  <div className="mt-0.5 text-xs text-[var(--text-3)]">
                    跟随系统会随操作系统实时切换；亮 / 暗为固定档。切换立即生效并自动记住。
                  </div>
                </div>
                <Segmented<ThemePref> value={theme} onChange={onTheme} options={THEME_OPTIONS} />
              </div>
            </div>
          )}

          {tab === 'prefs' && (
            <div className="grid gap-4">
              <div className="card grid gap-3 p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-[13px] font-medium text-[var(--text)]">列表每页条数</div>
                    <div className="mt-0.5 text-xs text-[var(--text-3)]">流程列表分页显示，超过设定条数时分页</div>
                  </div>
                  <Segmented<PageSizePref>
                    value={pageSize}
                    onChange={onPageSize}
                    options={PAGE_SIZE_OPTIONS.map((n) => ({ value: n, label: `${n} 条` }))}
                  />
                </div>
              </div>
              <div className="card grid gap-3 p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-[13px] font-medium text-[var(--text)]">画布默认缩放</div>
                    <div className="mt-0.5 text-xs text-[var(--text-3)]">
                      打开流程编辑器时的初始视图；「记忆视口」恢复每个流程上次的位置与缩放
                    </div>
                  </div>
                  <Segmented<CanvasZoomPref> value={canvasZoom} onChange={onCanvasZoom} options={CANVAS_ZOOM_OPTIONS} />
                </div>
                <div className="h-px bg-[var(--border)]" />
                {/* H4：缩放控件自动收起（AFFiNE 缩放条借鉴）——默认开，prefs 持久化 */}
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-[13px] font-medium text-[var(--text)]">缩放控件自动收起</div>
                    <div className="mt-0.5 text-xs text-[var(--text-3)]">
                      鼠标离开缩放控件 2 秒后收成百分比圆钮，悬停展开（180ms 动效）
                    </div>
                  </div>
                  <Toggle checked={controlsAutoCollapse} onChange={onControlsAutoCollapse} title="缩放控件自动收起" />
                </div>
              </div>
              <div className="card grid gap-3 p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-[13px] font-medium text-[var(--text)]">画布背景</div>
                    <div className="mt-0.5 text-xs text-[var(--text-3)]">
                      点阵（默认）· 网格（细线 + 圆点双层）· 无；切换后新打开的画布生效
                    </div>
                  </div>
                  <Segmented<CanvasBackgroundPref> value={canvasBg} onChange={onCanvasBg} options={CANVAS_BG_OPTIONS} />
                </div>
                <div className="h-px bg-[var(--border)]" />
                {/* Run20-A：拖动对齐辅助线（localStorage 持久化，默认开） */}
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-[13px] font-medium text-[var(--text)]">拖动对齐辅助线</div>
                    <div className="mt-0.5 text-xs text-[var(--text-3)]">
                      拖动节点时与其它节点的边缘/中心线自动对齐（≤6px 吸附并显示参考线，优先于 16px 网格）；切换后重开画布生效
                    </div>
                  </div>
                  <Toggle checked={magneticGuide} onChange={onMagneticGuide} title="拖动对齐辅助线" />
                </div>
              </div>
            </div>
          )}

          {tab === 'notify' && (
            <div className="grid gap-4">
              {/* Run31-E：站内通知类型开关（localStorage 持久化；关闭 = 前端过滤不显示） */}
              <div className="card grid gap-3 p-5" data-testid="run31e-notify-card">
                <div>
                  <div className="text-[13px] font-medium text-[var(--text)]">站内通知类型</div>
                  <div className="mt-0.5 text-xs text-[var(--text-3)]">
                    按类型开关铃铛角标与通知列表；关闭后该类型的新通知不再显示（历史数据保留），
                    同时也不再弹系统提醒。切换立即生效并自动记住（本浏览器）。
                  </div>
                </div>
                <div className="h-px bg-[var(--border)]" />
                {NOTIFICATION_KINDS.map((k) => (
                  <div
                    key={k}
                    className="flex flex-wrap items-center justify-between gap-3"
                    data-testid={`run31e-notify-kind-${k}`}
                  >
                    <div>
                      <div className="text-[13px] font-medium text-[var(--text)]">{kindLabel(k)}</div>
                      <div className="mt-0.5 text-xs text-[var(--text-3)]">{NOTIFY_KIND_DESC[k]}</div>
                    </div>
                    <Toggle
                      checked={notifyKinds[k] !== false}
                      onChange={() => onToggleNotifyKind(k)}
                      title={`站内「${kindLabel(k)}」通知`}
                    />
                  </div>
                ))}
              </div>
              {/* Run41-F：通知按流程订阅——只收选中流程的失败通知（空 = 全收） */}
              <div className="card grid gap-3 p-5" data-testid="run41f-notify-sub-card">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-[13px] font-medium text-[var(--text)]">流程通知订阅</div>
                    <div className="mt-0.5 text-xs text-[var(--text-3)]">
                      只接收勾选流程的失败通知（开放端口运行失败 / 定时任务失败）；不选任何流程 = 接收全部。
                      在「流程」页工具栏的「通知订阅」中管理。
                    </div>
                  </div>
                  <div
                    className="tnum rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-sm font-semibold text-[var(--text)]"
                    data-testid="notify-sub-count"
                  >
                    {subCount === null ? '—' : subCount === 0 ? '全部' : `${subCount} 个`}
                  </div>
                </div>
              </div>
              {/* Run31-E：浏览器系统通知（Notification API；权限被拒/不支持时静默降级） */}
              <div className="card grid gap-3 p-5" data-testid="run31e-notify-system-card">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-[13px] font-medium text-[var(--text)]">系统通知提醒</div>
                    <div
                      className="mt-0.5 text-xs text-[var(--text-3)]"
                      data-testid="run31e-notify-system-hint"
                    >
                      {sysNotifyHint}
                    </div>
                  </div>
                  <Toggle
                    checked={systemNotify}
                    onChange={onToggleSystemNotify}
                    disabled={sysPerm === 'denied' || sysPerm === 'unsupported'}
                    title="系统通知提醒"
                  />
                </div>
              </div>
              {/* Run52-E：通知免打扰时段（用户级；开启后时段内成功类通知静默，失败必达） */}
              <div className="card grid gap-3 p-5" data-testid="run52e-quiet-card">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-[13px] font-medium text-[var(--text)]">通知免打扰</div>
                    <div className="mt-0.5 text-xs text-[var(--text-3)]">
                      在设定时段内暂停成功类站内通知（如调度运行成功提示）；失败与系统类通知始终送达，
                      不会静默吞掉。起止按本地时间，支持跨午夜（如 22:00 – 07:00）。
                    </div>
                  </div>
                  <Toggle checked={quietEnabled} onChange={setQuietEnabled} title="通知免打扰" />
                </div>
                {quietEnabled ? (
                  <div className="flex flex-wrap items-center gap-3">
                    <select
                      className="input w-28"
                      value={quietStart}
                      onChange={(e) => setQuietStart(Number(e.target.value))}
                      disabled={savingQuiet}
                      data-testid="run52e-quiet-start"
                      aria-label="免打扰开始时间"
                    >
                      {QUIET_TIME_OPTIONS.map((m) => (
                        <option key={m} value={m}>
                          {fmtMin(m)}
                        </option>
                      ))}
                    </select>
                    <span className="text-xs text-[var(--text-3)]">至</span>
                    <select
                      className="input w-28"
                      value={quietEnd}
                      onChange={(e) => setQuietEnd(Number(e.target.value))}
                      disabled={savingQuiet}
                      data-testid="run52e-quiet-end"
                      aria-label="免打扰结束时间"
                    >
                      {QUIET_TIME_OPTIONS.map((m) => (
                        <option key={m} value={m}>
                          {fmtMin(m)}
                        </option>
                      ))}
                    </select>
                    <button className="btn btn-primary" onClick={saveQuietPrefs} disabled={savingQuiet}>
                      {savingQuiet ? '保存中…' : '保存'}
                    </button>
                    <span className="text-xs text-[var(--text-3)]">保存后立即生效</span>
                  </div>
                ) : (
                  <div className="flex flex-wrap items-center gap-3">
                    <button className="btn btn-primary" onClick={saveQuietPrefs} disabled={savingQuiet}>
                      {savingQuiet ? '保存中…' : '保存'}
                    </button>
                    <span className="text-xs text-[var(--text-3)]">已关闭：所有通知照常送达</span>
                  </div>
                )}
              </div>
              {/* Run41-E：行数差异告警阈值（系统级，仅管理员；0 = 关闭；保存即生效） */}
              {isAdmin && (
                <div className="card grid gap-3 p-5" data-testid="run41e-row-change-card">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="text-[13px] font-medium text-[var(--text)]">行数差异告警阈值</div>
                      <div className="mt-0.5 text-xs text-[var(--text-3)]">
                        调度运行的行数与同一流程上一次成功运行相比，相对差异超过该百分比时推送站内
                        「行数异常」通知（数据对账：ETL 后行数骤变提醒）。0 = 关闭差异告警。
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <input
                        className="input w-24"
                        type="number"
                        min={0}
                        step={1}
                        value={rowChangeThreshold ?? ''}
                        onChange={(e) => setRowChangeThreshold(Number(e.target.value))}
                        disabled={rowChangeThreshold === null || savingRowChangeThreshold}
                        data-testid="run41e-row-change-threshold"
                        aria-label="行数差异告警阈值（%）"
                      />
                      <span className="text-xs text-[var(--text-3)]">%</span>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-3">
                    <button
                      className="btn btn-primary"
                      onClick={saveRowChangeThreshold}
                      disabled={savingRowChangeThreshold || rowChangeThreshold === null}
                    >
                      {savingRowChangeThreshold ? '保存中…' : '保存'}
                    </button>
                    <span className="text-xs text-[var(--text-3)]">默认 50%；保存后下一次调度运行即按新阈值判定</span>
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === 'security' && (
            <>
              <div className="grid gap-4">
              <form onSubmit={changePassword} className="card grid gap-4 p-5" data-testid="run46d-change-password-form">
                {mustChange && (
                  <div role="alert" data-testid="banner-must-change-password" className="rounded-lg bg-(--accent-soft) p-3 text-sm text-(--text)">
                    首次登录请修改初始密码。保存后将进入工作台，可以直接试用 CSV 示例。
                  </div>
                )}
                <div>
                  <label htmlFor="current-password" className="label mb-1.5 block">当前密码</label>
                  <input
                    className="input"
                    type="password"
                    id="current-password"
                    value={oldPwd}
                    onChange={(e) => setOldPwd(e.target.value)}
                    placeholder="请输入当前密码"
                    autoComplete="current-password"
                  />
                </div>
                <div>
                  {/* Run46-D：规则提示随当前生效策略动态渲染（默认 8 位；复杂要求开启时叠加说明） */}
                  <label htmlFor="new-password" className="label mb-1.5 block">新密码（{passwordRuleText(passwordPolicy)}）</label>
                  <input
                    className="input"
                    type="password"
                    id="new-password"
                    value={newPwd}
                    onChange={(e) => setNewPwd(e.target.value)}
                    placeholder="设置新密码"
                    minLength={6}
                    autoComplete="new-password"
                    data-testid="run46d-new-password"
                  />
                  {newPwdError && (
                    <div className="mt-1 text-xs text-red-400" role="alert" data-testid="run46d-new-password-error">
                      {newPwdError}
                    </div>
                  )}
                </div>
                <div>
                  <label htmlFor="confirm-password" className="label mb-1.5 block">确认新密码</label>
                  <input
                    className="input"
                    type="password"
                    id="confirm-password"
                    value={confirmPwd}
                    onChange={(e) => setConfirmPwd(e.target.value)}
                    placeholder="再次输入新密码"
                    minLength={6}
                    autoComplete="new-password"
                  />
                  {confirmError && (
                    <div className="mt-1 text-xs text-red-400" role="alert">
                      {confirmError}
                    </div>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  {/* Run46-D：策略不满足 / 两次不一致时禁用提交（红字即时提示） */}
                  <button
                    type="submit"
                    className="btn btn-primary"
                    disabled={changing || !!newPwdError || !!confirmError}
                    data-testid="run46d-change-password-submit"
                  >
                    {changing ? '修改中…' : '修改密码'}
                  </button>
                  <span className="text-xs text-[var(--text-3)]">其他设备将退出登录</span>
                </div>
              </form>
              {/* Run28-D：登录会话时长（系统级安全策略，仅管理员；改动只影响之后签发的 token） */}
              {isAdmin && (
                <div className="card grid gap-3 p-5" data-testid="run28d-session-ttl-card">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="text-[13px] font-medium text-[var(--text)]">登录会话时长</div>
                      <div className="mt-0.5 text-xs text-[var(--text-3)]">
                        登录凭证（JWT）的有效时长，超时需重新登录。修改后新登录生效，现有会话不受影响
                        （按各自签发时长自然过期，不强制下线）
                      </div>
                    </div>
                    <select
                      className="input w-40"
                      value={sessionTtl ?? ''}
                      onChange={(e) => onSessionTtl(Number(e.target.value))}
                      disabled={sessionTtl === null || savingSession}
                      data-testid="run28d-session-ttl"
                    >
                      {SESSION_TTL_OPTIONS.map((o) => (
                        <option key={o.value} value={o.value}>
                          {o.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  {savingSession && <span className="text-xs text-[var(--text-3)]">保存中…</span>}
                </div>
              )}
              {/* Run29-A：登录失败锁定（系统级安全策略，仅管理员；保存即生效） */}
              {isAdmin && (
                <div className="card grid gap-3 p-5" data-testid="run29a-login-lock-card">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="text-[13px] font-medium text-[var(--text)]">登录失败锁定</div>
                      <div className="mt-0.5 text-xs text-[var(--text-3)]">
                        连续失败达到阈值后锁定该用户名，锁定期间即使密码正确也拒绝登录；
                        锁定期满自动解除（计数清零）。保存即生效，已处于锁定期的不受影响
                      </div>
                    </div>
                    <div className="flex items-center gap-3">
                      <label className="block">
                        <span className="label mb-1 block">失败阈值</span>
                        <select
                          className="input w-28"
                          value={loginLock?.login_fail_limit ?? ''}
                          onChange={(e) => onLoginLockChange({ login_fail_limit: Number(e.target.value) })}
                          disabled={loginLock === null || savingLoginLock}
                          data-testid="run29a-fail-limit"
                        >
                          {FAIL_LIMIT_OPTIONS.map((o) => (
                            <option key={o.value} value={o.value}>
                              {o.label}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="block">
                        <span className="label mb-1 block">锁定时长</span>
                        <select
                          className="input w-28"
                          value={loginLock?.login_lock_minutes ?? ''}
                          onChange={(e) => onLoginLockChange({ login_lock_minutes: Number(e.target.value) })}
                          disabled={loginLock === null || savingLoginLock}
                          data-testid="run29a-lock-minutes"
                        >
                          {LOCK_MINUTES_OPTIONS.map((o) => (
                            <option key={o.value} value={o.value}>
                              {o.label}
                            </option>
                          ))}
                        </select>
                      </label>
                    </div>
                  </div>
                  {savingLoginLock && <span className="text-xs text-[var(--text-3)]">保存中…</span>}
                </div>
              )}
              {/* Run41-C：开放端口用户限流（系统级安全策略，仅管理员；保存即生效） */}
              {isAdmin && (
                <div className="card grid gap-3 p-5" data-testid="run41c-user-rate-limit-card">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="text-[13px] font-medium text-[var(--text)]">开放端口用户限流</div>
                      <div className="mt-0.5 text-xs text-[var(--text-3)]">
                        登录态（JWT）调用开放端口的限流阈值（次/分钟，1-10000）。保存后立即生效，
                        无需重启；与 API Key 各自限流互不影响
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <input
                        className="input w-24"
                        type="number"
                        min={1}
                        max={10000}
                        step={1}
                        value={userRateLimitRaw}
                        onChange={(e) => setUserRateLimitRaw(e.target.value)}
                        disabled={userRateLimit === null || savingUserRateLimit}
                        data-testid="run41c-user-rate-limit"
                      />
                      <span className="text-xs text-[var(--text-3)]">次/分钟</span>
                      <button
                        className="btn btn-primary"
                        onClick={saveUserRateLimit}
                        disabled={userRateLimit === null || savingUserRateLimit}
                      >
                        {savingUserRateLimit ? '保存中…' : '保存'}
                      </button>
                    </div>
                  </div>
                  {savingUserRateLimit && <span className="text-xs text-[var(--text-3)]">保存中…</span>}
                </div>
              )}
              {/* Run45-D：强制全员 2FA 策略（系统级安全策略，仅管理员；保存即生效） */}
              {isAdmin && (
                <div className="card grid gap-3 p-5" data-testid="run45d-require-2fa-card">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="text-[13px] font-medium text-[var(--text)]">要求所有用户开启 2FA</div>
                      <div className="mt-0.5 text-xs text-[var(--text-3)]">
                        开启后未绑定两步验证的用户登录将被拦截，并在登录页引导完成绑定后才能继续使用；
                        已开启两步验证的用户不受影响。保存即生效，下一次登录校验即按新策略判定
                      </div>
                    </div>
                    <div data-testid="run45d-require-2fa-toggle">
                      <Toggle
                        checked={loginLock?.require_2fa === true}
                        onChange={onRequire2faToggle}
                        disabled={loginLock === null || savingLoginLock}
                        title="要求所有用户开启 2FA"
                      />
                    </div>
                  </div>
                  {savingLoginLock && <span className="text-xs text-[var(--text-3)]">保存中…</span>}
                </div>
              )}
              {/* Run46-D：密码复杂度策略（系统级安全策略，仅管理员；保存即生效，各密码入口统一按新策略校验） */}
              {isAdmin && (
                <div className="card grid gap-3 p-5" data-testid="run46d-password-policy-card">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="text-[13px] font-medium text-[var(--text)]">密码复杂度策略</div>
                      <div className="mt-0.5 text-xs text-[var(--text-3)]">
                        设置密码最小长度（6-64）与复杂要求：开启后新密码需包含大写字母、小写字母、
                        数字、符号中的至少 3 类。对新建用户 / 修改密码 / 管理员重置 / 批量导入统一生效
                        （批量导入由系统生成的一次性密码豁免复杂要求）。保存即生效
                      </div>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-4">
                    <div className="flex items-center gap-2">
                      <span className="text-xs text-[var(--text-2)]">最小长度</span>
                      <input
                        className="input w-20"
                        type="number"
                        min={6}
                        max={64}
                        step={1}
                        value={policyMinLengthRaw || String(policyMinLength)}
                        onChange={(e) => setPolicyMinLengthRaw(e.target.value)}
                        disabled={savingPolicy}
                        data-testid="run46d-password-min-length"
                      />
                      <span className="text-xs text-[var(--text-3)]">位</span>
                      <button
                        className="btn btn-primary"
                        onClick={savePolicyMinLength}
                        disabled={savingPolicy}
                        data-testid="run46d-password-min-length-save"
                      >
                        {savingPolicy ? '保存中…' : '保存'}
                      </button>
                    </div>
                    <div className="flex items-center gap-2" data-testid="run46d-require-complex-toggle">
                      <Toggle
                        checked={policyComplex === true}
                        onChange={onComplexToggle}
                        disabled={savingPolicy}
                        title="要求密码包含至少 3 类字符"
                      />
                      <span className="text-xs text-[var(--text-2)]">要求包含大写/小写/数字/符号中的至少 3 类</span>
                    </div>
                  </div>
                </div>
              )}
              {/* Run45-D：系统要求提示条（策略开启且本人未绑定；登录被拦截的用户会在登录页完成绑定） */}
              {require2faPolicy && securityLoaded && !totpEnabled && (
                <div
                  role="alert"
                  data-testid="run45d-2fa-required-banner"
                  className="flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-[12px] leading-relaxed text-amber-300"
                >
                  <svg className="mt-0.5 h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
                    <path d="M12 3 2.5 20h19L12 3z" />
                    <path d="M12 9.5v4.5M12 17.2v.2" />
                  </svg>
                  <span>
                    系统要求开启两步验证：请完成下方绑定后继续使用（未开启前登录会被策略拦截）
                  </span>
                </div>
              )}
              {/* Run41-A：两步验证（TOTP，兼容 Google Authenticator 等标准验证器） */}
              <div className="card grid gap-3 p-5" data-testid="run41a-2fa-card">
                <div>
                  <div className="text-[13px] font-medium text-[var(--text)]">两步验证（TOTP）</div>
                  <div className="mt-0.5 text-xs text-[var(--text-3)]">
                    开启后登录除密码外还需输入验证器 App 的 6 位动态验证码；绑定密钥由
                    Google Authenticator、Microsoft Authenticator 等标准 TOTP 验证器支持
                  </div>
                </div>

                {!securityLoaded ? (
                  <SkeletonBlock className="h-8 w-40" />
                ) : !totpEnabled ? (
                  totpSetup ? (
                    <div className="grid gap-3 rounded-lg border border-[var(--border)] bg-[var(--bg-inset)]/60 p-3">
                      <div className="text-xs text-[var(--text-2)]">
                        请在验证器 App 中添加以下密钥（或复制绑定链接手动添加）：
                      </div>
                      <div className="rounded border border-dashed border-[var(--border)] px-3 py-2 font-mono text-xs tracking-wider text-[var(--text)]">
                        {totpSetup.secret}
                      </div>
                      <div className="flex items-center gap-2">
                        <button type="button" className="btn" onClick={copyOtpauth}>
                          复制绑定链接
                        </button>
                        <span className="text-[11px] text-[var(--text-3)]">
                          添加后输入 App 当前显示的 6 位验证码完成绑定
                        </span>
                      </div>
                      <div className="flex items-center gap-3">
                        <input
                          className="input w-36 text-center font-mono text-base tracking-[0.4em]"
                          value={bindCode}
                          onChange={(e) => setBindCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                          placeholder="6 位验证码"
                          inputMode="numeric"
                          maxLength={6}
                          data-testid="run41a-2fa-bind-code"
                        />
                        <button
                          type="button"
                          className="btn btn-primary"
                          onClick={onBind2fa}
                          disabled={binding || bindCode.length !== 6}
                          data-testid="run41a-2fa-bind"
                        >
                          {binding ? '绑定中…' : '确认绑定'}
                        </button>
                        <button
                          type="button"
                          className="btn"
                          onClick={() => setTotpSetup(null)}
                          disabled={binding}
                        >
                          取消
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div>
                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={onSetup2fa}
                        data-testid="run41a-2fa-setup"
                      >
                        开启两步验证
                      </button>
                      <span className="ml-3 text-xs text-[var(--text-3)]">
                        需先输入验证码确认绑定后生效
                      </span>
                    </div>
                  )
                ) : (
                  <div className="flex flex-wrap items-center gap-3">
                    <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-500">
                      <svg className="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" aria-hidden>
                        <path d="m5 13 4.5 4.5L19 7" />
                      </svg>
                      已开启
                    </span>
                    <span className="text-xs text-[var(--text-3)]">登录时将要求输入动态验证码</span>
                    <div className="flex items-center gap-2">
                      <input
                        className="input w-36 text-center font-mono text-base tracking-[0.4em]"
                        value={unbindCode}
                        onChange={(e) => setUnbindCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                        placeholder="当前验证码"
                        inputMode="numeric"
                        maxLength={6}
                        data-testid="run41a-2fa-unbind-code"
                      />
                      <button
                        type="button"
                        className="btn"
                        onClick={onUnbind2fa}
                        disabled={unbinding || unbindCode.length !== 6}
                        data-testid="run41a-2fa-unbind"
                      >
                        {unbinding ? '解绑中…' : '关闭两步验证'}
                      </button>
                    </div>
                  </div>
                )}
                {/* Run42-B：一次性恢复码子区（仅 2FA 已开启时展示；丢失验证器设备的自助兜底） */}
                {totpEnabled && (
                  <div
                    className="grid gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg-inset)]/40 p-3"
                    data-testid="run42b-backup-zone"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <div className="text-[13px] font-medium text-[var(--text)]">恢复码</div>
                        <div className="mt-0.5 text-xs text-[var(--text-3)]">
                          丢失验证器设备时，可用一次性恢复码代替动态验证码登录（每码仅可用一次）
                        </div>
                      </div>
                      <button
                        type="button"
                        className="btn"
                        onClick={() => setBackupConfirm(true)}
                        disabled={generatingBackup}
                        data-testid="run42b-backup-generate"
                      >
                        {generatingBackup
                          ? '生成中…'
                          : backupStatus && backupStatus.count > 0
                            ? '重新生成'
                            : '生成恢复码'}
                      </button>
                    </div>
                    <div className="text-xs text-[var(--text-2)]" data-testid="run42b-backup-status">
                      {backupStatus === null ? (
                        '加载中…'
                      ) : backupStatus.count > 0 ? (
                        <>已生成 {backupStatus.count} 个恢复码（用一次少一个，请妥善保存）</>
                      ) : (
                        <>未生成恢复码（或已全部用尽），建议立即生成以防丢失验证器设备</>
                      )}
                    </div>
                  </div>
                )}
              </div>
              {/* Run41-A：我的活跃设备（登录会话列表 + 单设备下线） */}
              <div className="card grid gap-3 p-5" data-testid="run41a-sessions-card">
                <div>
                  <div className="text-[13px] font-medium text-[var(--text)]">活跃设备</div>
                  <div className="mt-0.5 text-xs text-[var(--text-3)]">
                    当前登录的会话列表；下线设备后其登录状态立即失效（需重新登录）。修改密码会让其他设备退出登录
                  </div>
                </div>
                {sessions === null ? (
                  <SkeletonBlock className="h-16 w-full" />
                ) : sessions.length === 0 ? (
                  <div className="text-xs text-[var(--text-3)]">暂无活跃会话</div>
                ) : (
                  <div className="grid gap-2">
                    {sessions.map((s) => (
                      <div
                        key={s.id}
                        className="flex items-center justify-between gap-3 rounded-lg border border-[var(--border)] bg-[var(--bg-inset)]/40 px-3 py-2"
                        data-testid={`run41a-session-${s.id}`}
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-2 text-xs text-[var(--text)]">
                            {s.current ? (
                              <span className="rounded-full bg-blue-500/15 px-2 py-0.5 text-[11px] font-medium text-blue-400">
                                当前设备
                              </span>
                            ) : (
                              <svg className="h-3.5 w-3.5 shrink-0 text-[var(--text-3)]" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden>
                                <rect x="2" y="4" width="20" height="13" rx="2" />
                                <path d="M8 21h8M12 17v4" />
                              </svg>
                            )}
                            <span className="truncate font-mono text-[11px] text-[var(--text-3)]">{s.ip || '未知 IP'}</span>
                            <span className="truncate text-[11px] text-[var(--text-3)]">
                              {s.user_agent ? s.user_agent.slice(0, 48) : '未知设备'}
                            </span>
                          </div>
                          <div className="mt-0.5 text-[11px] text-[var(--text-3)]">
                            登录于 {new Date(s.created_at).toLocaleString()}
                          </div>
                        </div>
                        {!s.current && (
                          <button
                            type="button"
                            className="btn shrink-0 px-3 py-1 text-xs"
                            onClick={() => onRevokeSession(s)}
                            disabled={revokingId === s.id}
                            data-testid={`run41a-session-revoke-${s.id}`}
                          >
                            {revokingId === s.id ? '下线中…' : '下线'}
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
            {/* Run42-B：恢复码二次确认（重新生成会作废旧码且无法找回） */}
            {backupConfirm && (
              <ConfirmDialog
                title="生成恢复码"
                danger
                confirmText="生成并作废旧码"
                message={
                  <>
                    重新生成会作废当前全部恢复码且<b className="text-[var(--text)]">无法找回</b>；新码
                    <b className="text-[var(--text)]">仅显示这一次</b>，关闭弹窗后不可再查。请立即保存到安全位置。
                  </>
                }
                onConfirm={onGenerateBackup}
                onClose={() => setBackupConfirm(false)}
              />
            )}
            {/* Run42-B：明文恢复码展示（仅此一次，关闭即不可再查） */}
            {newBackupCodes && (
              <Modal
                title="恢复码已生成 — 请立即保存"
                width={480}
                onClose={() => setNewBackupCodes(null)}
              >
                <div className="text-xs leading-relaxed text-[var(--text-2)]">
                  以下 {newBackupCodes.length} 个恢复码<b className="text-amber-500">仅显示这一次</b>，
                  关闭后无法再次查看。每个码只能使用一次，用于丢失验证器设备时代替动态验证码登录。
                  请抄写或截图保存到安全位置。
                </div>
                <div className="mt-3 grid grid-cols-2 gap-2" data-testid="run42b-backup-codes">
                  {newBackupCodes.map((c) => (
                    <div
                      key={c}
                      className="rounded border border-dashed border-[var(--border)] bg-[var(--bg-inset)]/60 px-3 py-2 text-center font-mono text-sm tracking-wider text-[var(--text)]"
                    >
                      {c}
                    </div>
                  ))}
                </div>
                <div className="mt-4 flex justify-end">
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={onBackupCodesSaved}
                    data-testid="run42b-backup-saved"
                  >
                    我已保存
                  </button>
                </div>
              </Modal>
            )}
            </>
          )}
        </div>
      {/* orgspace P3-I：我的设备（在线设备标签 + 单独下线） */}
      {tab === 'devices' && (
        <div className="grid gap-4">
          <div className="card grid gap-3 p-5" data-testid="p3i-devices-card">
            <div>
              <div className="text-[13px] font-medium text-[var(--text)]">我的设备</div>
              <div className="mt-0.5 text-xs text-[var(--text-3)]">
                当前登录的全部在线设备（按最近活跃排序）；下线某台设备后，该设备登录状态立即失效
              </div>
            </div>
            {devices === null ? (
              <SkeletonBlock className="h-16 w-full" />
            ) : devices.length === 0 ? (
              <div className="text-xs text-[var(--text-3)]">暂无在线设备</div>
            ) : (
              <div className="grid gap-2">
                {devices.map((d) => (
                  <div
                    key={d.id}
                    className="flex items-center justify-between gap-3 rounded-lg border border-[var(--border)] bg-[var(--bg-inset)]/40 px-3 py-2"
                    data-testid={`p3i-device-${d.id}`}
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        {d.current ? (
                          <span className="rounded-full bg-blue-500/15 px-2 py-0.5 text-[11px] font-medium text-blue-400">当前设备</span>
                        ) : null}
                        <span className="truncate text-[13px] font-medium text-[var(--text)]">{d.device_type}</span>
                        <span className="badge">{d.browser}</span>
                      </div>
                      <div className="mt-0.5 truncate text-[11px] text-[var(--text-3)]">
                        最近活跃 {fmtRelative(d.last_seen_at)} · 登录于 {fmtTime(d.created_at)}
                        {d.ip ? ` · ${d.ip}` : ''}
                      </div>
                    </div>
                    <button
                      type="button"
                      className="btn shrink-0 px-3 py-1 text-xs"
                      onClick={() => onDeviceOffline(d)}
                      disabled={offliningId === d.id}
                      data-testid={`p3i-device-offline-${d.id}`}
                    >
                      {offliningId === d.id ? '下线中…' : d.current ? '下线本机' : '下线'}
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
      {tab === 'backup' && (
        <div className="grid gap-4">
          {/* 导出 */}
          <div className="card grid gap-3 p-5">
            <div>
              <div className="text-[13px] font-medium text-[var(--text)]">导出备份</div>
              <div className="mt-0.5 text-xs text-[var(--text-3)]">
                导出全部可见流程（含版本历史）、数据源连接配置与定时任务为 JSON 文件。数据源密码仅含加密密文
                （同实例恢复即用），不导出明文；API Key 与用户密码一律不包含。
              </div>
            </div>
            <div className="flex items-center gap-3">
              <button className="btn btn-primary" onClick={onExport} disabled={exporting}>
                {exporting ? '导出中…' : '导出 JSON 备份'}
              </button>
              <span className="text-xs text-[var(--text-3)]">建议定期导出并妥善保管（如迁移、换机前）</span>
            </div>
          </div>

          {/* 导入 */}
          <div className="card grid gap-3 p-5">
            <div>
              <div className="text-[13px] font-medium text-[var(--text)]">恢复备份</div>
              <div className="mt-0.5 text-xs text-[var(--text-3)]">
                选择备份文件后先预览将导入的内容，确认后再恢复。名称冲突时可选择「报错」或「覆盖同名资源」；
                恢复只新增/覆盖，不删除现有数据。
              </div>
            </div>
            <input
              ref={importRef}
              type="file"
              accept=".json,application/json"
              className="hidden"
              onChange={(e) => onPickFile(e.target.files?.[0])}
            />
            <div className="flex items-center gap-3">
              <button className="btn" onClick={() => importRef.current?.click()} disabled={importing}>
                选择备份文件…
              </button>
              {pendingFileName && <span className="text-xs text-[var(--text-3)]">{pendingFileName}</span>}
            </div>

            {importErrors.length > 0 && (
              <div className="rounded border border-red-500/30 bg-red-500/5 p-3 text-xs text-red-500">
                <div className="mb-1 font-medium">备份校验未通过（未做任何改动）：</div>
                <ul className="list-disc space-y-0.5 pl-4">
                  {importErrors.map((e, i) => (
                    <li key={i}>{e}</li>
                  ))}
                </ul>
              </div>
            )}

            {preview && counts && (
              <div className="grid gap-3">
                <div className="rounded border border-[var(--border)] bg-[var(--bg2)]/60 p-3 text-xs text-[var(--text-2)]">
                  <div className="font-medium text-[var(--text)]">导入预览</div>
                  <div className="mt-1.5">
                    将新建 <b className="text-[var(--text)]">{counts.create.flows}</b> 流程 /{' '}
                    <b className="text-[var(--text)]">{counts.create.datasources}</b> 数据源 /{' '}
                    <b className="text-[var(--text)]">{counts.create.schedules}</b> 定时任务
                    {overwriteTotal > 0 && (
                      <>
                        {' '}；将覆盖 <b className="text-amber-500">{overwriteTotal}</b> 项同名资源
                      </>
                    )}
                    {conflictTotal > 0 && (
                      <div className="mt-1 text-amber-500">
                        存在 <b>{conflictTotal}</b> 项名称冲突（{counts.conflict.flows} 流程 / {counts.conflict.datasources}{' '}
                        数据源 / {counts.conflict.schedules} 定时任务），需选择冲突处理方式
                      </div>
                    )}
                  </div>
                  {previewWarnings.length > 0 && (
                    <ul className="mt-2 list-disc space-y-0.5 pl-4 text-[var(--text-3)]">
                      {previewWarnings.slice(0, 5).map((w, i) => (
                        <li key={i}>{w.message}</li>
                      ))}
                      {previewWarnings.length > 5 && <li>…共 {previewWarnings.length} 条提示</li>}
                    </ul>
                  )}
                </div>

                {conflictTotal > 0 && (
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs text-[var(--text-3)]">名称冲突处理：</span>
                    <Segmented<'error' | 'overwrite'>
                      value={mode}
                      onChange={setMode}
                      options={[
                        { value: 'error', label: '报错' },
                        { value: 'overwrite', label: '覆盖同名资源' },
                      ]}
                    />
                  </div>
                )}

                <div className="flex items-center gap-3">
                  <button className="btn btn-primary" onClick={onConfirmImport} disabled={importing}>
                    {importing ? '恢复中…' : '确认恢复'}
                  </button>
                  <span className="text-xs text-[var(--text-3)]">恢复不删除任何现有数据，覆盖仅更新同名资源</span>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {tab === 'retention' && (
        <div className="grid gap-4">
          <div className="card grid gap-4 p-5">
            <div>
              <div className="text-[13px] font-medium text-[var(--text)]">数据保留</div>
              <div className="mt-0.5 text-xs text-[var(--text-3)]">
                超过保留天数的历史数据由系统每日定时清理；0 = 不清理。保存后立即生效并持久化到服务端数据库
                （重启服务端不丢失）。运行记录只清理已结束的运行，在飞的运行不受影响。
              </div>
            </div>
            <div className="h-px bg-[var(--border)]" />
            {!retentionLoaded ? (
              <div className="space-y-3" data-testid="skeleton" role="status" aria-busy="true" aria-label="加载中">
                {Array.from({ length: 3 }).map((_, i) => (
                  <div key={i} className="flex flex-wrap items-center justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <SkeletonBlock className="h-3.5 w-40" />
                      <SkeletonBlock className="mt-1.5 h-3 w-64" />
                    </div>
                    <SkeletonBlock className="h-8 w-24 rounded-md" />
                  </div>
                ))}
              </div>
            ) : (
              retention && (
                <>
                  {(
                    [
                      ['runs_retention_days', '运行记录', '监控页运行历史（flow_runs）'],
                      ['notifications_retention_days', '通知', '站内通知（铃铛红点）'],
                      ['audit_retention_days', '审计日志', '审计日志（audit_logs）'],
                      ['webhook_deliveries_retention_days', 'Webhook 投递记录', 'Webhook 投递日志（webhook_deliveries）'],
                      ['sessions_retention_days', '会话', '登录会话行（user_sessions）；只删行龄超期且对应令牌已过 TTL 的残留，活跃会话不受影响'],
                      ['datasource_test_log_retention_days', '数据源测试日志', '数据源测试连接历史（datasource_test_log）'],
                    ] as [keyof RetentionSettings, string, string][]
                  ).map(([key, label, hint]) => (
                    <div key={key} className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <div className="text-[13px] font-medium text-[var(--text)]">{label}保留天数</div>
                        <div className="mt-0.5 text-xs text-[var(--text-3)]">{hint}</div>
                      </div>
                      <div className="flex items-center gap-2">
                        <input
                          className="input w-24"
                          type="number"
                          min={0}
                          step={1}
                          value={retention[key]}
                          onChange={(e) => setRetentionField(key, e.target.value)}
                          data-testid={`retention-${key}`}
                        />
                        <span className="text-xs text-[var(--text-3)]">天（0 = 不清理）</span>
                      </div>
                    </div>
                  ))}
                  <div className="h-px bg-[var(--border)]" />
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="text-[13px] font-medium text-[var(--text)]">流程版本保留数</div>
                      <div className="mt-0.5 text-xs text-[var(--text-3)]">
                        每流程最多保留的已发布版本行数（flow_versions）；超限在下次发布 / 回滚发布时自动删除最旧版本
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <input
                        className="input w-24"
                        type="number"
                        min={10}
                        step={1}
                        value={flowVersionKeep}
                        onChange={(e) =>
                          setFlowVersionKeep(Math.max(10, Math.floor(Number(e.target.value) || 0)))
                        }
                        data-testid="retention-flow-version-keep"
                      />
                      <span className="text-xs text-[var(--text-3)]">个（默认 50，最小 10）</span>
                    </div>
                  </div>
                  <div className="h-px bg-[var(--border)]" />
                  <div className="flex flex-wrap items-center gap-3">
                    <button className="btn btn-primary" onClick={saveRetention} disabled={savingRetention}>
                      {savingRetention ? '保存中…' : '保存'}
                    </button>
                    <button className="btn" onClick={() => setCleanupConfirm(true)} disabled={cleaning}>
                      {cleaning ? '清理中…' : '立即清理'}
                    </button>
                    <span className="text-xs text-[var(--text-3)]">
                      立即清理按当前保留天数删除超期历史数据（各表实际删除时写审计日志）
                    </span>
                  </div>
                </>
              )
            )}
          </div>
        </div>
      )}

      {cleanupConfirm && (
        <ConfirmDialog
          title="立即清理历史数据"
          message="将按当前保留天数立即删除超期的运行记录、通知、审计日志与过期登录会话（0 天对应的项跳过；在飞的运行不会被删除）。此操作不可撤销，确定继续？"
          confirmText="立即清理"
          danger
          onConfirm={runCleanup}
          onClose={() => setCleanupConfirm(false)}
        />
      )}

      {tab === 'alerts' && isAdmin && (
        <form onSubmit={saveAlertConfig} className="card grid gap-4 p-5">
          <div>
            <div className="text-[13px] font-medium text-[var(--text)]">外部告警通道</div>
            <div className="mt-0.5 text-xs leading-5 text-[var(--text-3)]">
              定时任务失败 / 开放端口运行失败 / API Key 即将过期时，除站内通知外同步推送到配置的群机器人或 Webhook
              （同一事件 1 小时 / 7 天仅推送一次，跟随站内去重窗口）。未配置任何通道 = 仅站内通知。各通道环境变量
              DATASAIL_ALERT_* 为部署期默认值，此处保存会覆盖环境变量且免重启生效；部署说明见 docs/build-docker.md。
            </div>
          </div>
          {(Object.keys(ALERT_CHANNEL_LABELS) as (keyof AlertConfigState)[]).map((key) => {
            const status = alertConfig?.[key]
            const masked = status?.configured ? status.masked : ''
            return (
              <div key={key} className="grid gap-1.5">
                <div className="flex items-center justify-between">
                  <span className="label">{ALERT_CHANNEL_LABELS[key]}</span>
                  <span className="text-xs text-[var(--text-3)]">
                    {status == null
                      ? '加载中…'
                      : status.configured
                        ? `已配置 · ${masked}`
                        : '未配置（默认关闭）'}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <input
                    className="input flex-1 font-mono text-xs"
                    value={alertForm[key] ?? ''}
                    onChange={(e) => setAlertForm((f) => ({ ...f, [key]: e.target.value }))}
                    maxLength={1024}
                    placeholder={status?.configured ? '留空保存 = 不修改；输入新 URL 覆盖' : 'https://…（留空保存 = 不修改）'}
                    disabled={status == null}
                  />
                  <button
                    type="button"
                    className="btn"
                    onClick={() => clearAlertChannel(key)}
                    disabled={alertClearing !== null || status == null || !status.configured}
                  >
                    {alertClearing === key ? '清除中…' : '清除'}
                  </button>
                </div>
              </div>
            )
          })}
          <div className="flex items-center gap-3">
            <button type="submit" className="btn btn-primary" disabled={alertSaving || alertConfig == null}>
              {alertSaving ? '保存中…' : '保存'}
            </button>
            <button
              type="button"
              className="btn"
              onClick={sendTestNotification}
              disabled={testSending || !anyAlertConfigured}
              title={!anyAlertConfigured ? '先配置至少一个渠道' : '按当前已配置通道各发一条测试通知，验证可达性'}
              data-testid="run44c-send-test-notify"
            >
              {testSending ? '发送中…' : '发送测试通知'}
            </button>
            <span className="text-xs text-[var(--text-3)]">
              保存后立即生效；回显 URL 已脱敏（企微 key / 钉钉 token 在 query 参数中，不落地页面与审计）
            </span>
          </div>
        </form>
      )}

      {tab === 'about' && (
        <div className="card p-5">
          <AboutDialog onClose={() => {}} embedded />
        </div>
      )}
      </div>
    </div>
  )
}
