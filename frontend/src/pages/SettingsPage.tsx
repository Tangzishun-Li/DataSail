import { useEffect, useState } from 'react'
import { adminApi, authApi, meApi, notifyMeUpdated, setMe, type AlertConfigState } from '../api/client'
import { Segmented } from '../components/ui'
import { toast } from '../lib/toast'
import {
  CANVAS_ZOOM_OPTIONS,
  PAGE_SIZE_OPTIONS,
  getCanvasZoom,
  getPageSize,
  setCanvasZoom,
  setPageSize,
} from '../lib/prefs'
import type { CanvasZoomPref, PageSizePref } from '../lib/prefs'

type Tab = 'profile' | 'security' | 'prefs' | 'alerts'

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

/** Q1 告警推送：通道 key → 展示名（与后端 ALERT_CHANNELS 对齐） */
const ALERT_CHANNEL_LABELS: Record<keyof AlertConfigState, string> = {
  alert_webhook_url: '通用 Webhook',
  alert_wecom_webhook_url: '企业微信机器人',
  alert_dingtalk_webhook_url: '钉钉机器人',
}

export default function SettingsPage() {
  const [tab, setTab] = useState<Tab>('profile')

  /* ---------- Tab1 个人资料 ---------- */
  const [loaded, setLoaded] = useState(false)
  const [username, setUsername] = useState('')
  const [nickname, setNickname] = useState('')
  const [email, setEmail] = useState('')
  const [saving, setSaving] = useState(false)
  // Q1：当前用户是否管理员（控制「告警推送」标签页可见性；告警是全局配置，仅管理员可看可改）
  const [isAdmin, setIsAdmin] = useState(false)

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
      setMe({ id: me.id, username: me.username, nickname: me.nickname, email: me.email, is_admin: me.is_admin })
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

  /* ---------- Tab2 安全：修改密码 ---------- */
  const [oldPwd, setOldPwd] = useState('')
  const [newPwd, setNewPwd] = useState('')
  const [confirmPwd, setConfirmPwd] = useState('')
  const [changing, setChanging] = useState(false)

  const changePassword = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!oldPwd) {
      toast.error('请输入当前密码')
      return
    }
    if (newPwd.length < 6) {
      toast.error('新密码至少 6 位')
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
      toast.success('密码已修改，请使用新密码登录')
    } catch (err: any) {
      toast.error(err.message || '修改失败')
    } finally {
      setChanging(false)
    }
  }

  /* ---------- Tab3 偏好（localStorage，立即生效） ---------- */
  const [pageSize, setPageSizeState] = useState<PageSizePref>(getPageSize)
  const [canvasZoom, setCanvasZoomState] = useState<CanvasZoomPref>(getCanvasZoom)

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

  return (
    <div className="mx-auto max-w-3xl p-6">
      <h1 className="text-lg font-bold text-[var(--text)]">设置</h1>
      <p className="mb-5 mt-0.5 text-xs text-[var(--text-3)]">
        管理个人资料、登录密码与界面偏好。修改密码后无需重新登录，现有会话保持有效。
      </p>

      <div className="mb-5">
        <Segmented<Tab>
          value={tab}
          onChange={setTab}
          options={[
            { value: 'profile', label: '个人资料' },
            { value: 'security', label: '安全' },
            { value: 'prefs', label: '偏好' },
            // Q1：告警推送是全局配置，仅管理员可见（普通用户设置页不显示该区块）
            ...(isAdmin ? [{ value: 'alerts', label: '告警推送' } as const] : []),
          ]}
        />
      </div>

      {tab === 'profile' && (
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

      {tab === 'security' && (
        <form onSubmit={changePassword} className="card grid gap-4 p-5">
          <div>
            <span className="label mb-1.5 block">当前密码</span>
            <input
              className="input"
              type="password"
              value={oldPwd}
              onChange={(e) => setOldPwd(e.target.value)}
              placeholder="请输入当前密码"
              autoComplete="current-password"
            />
          </div>
          <div>
            <span className="label mb-1.5 block">新密码（至少 6 位）</span>
            <input
              className="input"
              type="password"
              value={newPwd}
              onChange={(e) => setNewPwd(e.target.value)}
              placeholder="设置新密码"
              minLength={6}
              autoComplete="new-password"
            />
          </div>
          <div>
            <span className="label mb-1.5 block">确认新密码</span>
            <input
              className="input"
              type="password"
              value={confirmPwd}
              onChange={(e) => setConfirmPwd(e.target.value)}
              placeholder="再次输入新密码"
              minLength={6}
              autoComplete="new-password"
            />
          </div>
          <div className="flex items-center gap-3">
            <button type="submit" className="btn btn-primary" disabled={changing}>
              {changing ? '修改中…' : '修改密码'}
            </button>
            <span className="text-xs text-[var(--text-3)]">修改成功后当前登录不失效</span>
          </div>
        </form>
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
          </div>
        </div>
      )}

      {tab === 'alerts' && isAdmin && (
        <form onSubmit={saveAlertConfig} className="card grid gap-4 p-5">
          <div>
            <div className="text-[13px] font-medium text-[var(--text)]">外部告警通道</div>
            <div className="mt-0.5 text-xs leading-5 text-[var(--text-3)]">
              定时任务失败 / 开放端口运行失败 / API Key 即将过期时，除站内通知外同步推送到配置的群机器人或 Webhook
              （同一事件 1 小时 / 7 天仅推送一次，跟随站内去重窗口）。未配置任何通道 = 仅站内通知。三个环境变量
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
            <span className="text-xs text-[var(--text-3)]">
              保存后立即生效；回显 URL 已脱敏（企微 key / 钉钉 token 在 query 参数中，不落地页面与审计）
            </span>
          </div>
        </form>
      )}
    </div>
  )
}
