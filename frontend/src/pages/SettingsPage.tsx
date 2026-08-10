import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { authApi, getMustChangePassword, meApi, notifyMeUpdated, setMe, setMustChangePassword } from '../api/client'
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

type Tab = 'profile' | 'security' | 'prefs'

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

export default function SettingsPage() {
  // O4：登录页首登改密引导跳转 /settings?tab=security，这里读取 URL 参数落位 tab；
  // tab 切换同步回 URL（replace，不产生历史记录）
  const [searchParams, setSearchParams] = useSearchParams()
  const [tab, setTabState] = useState<Tab>(() =>
    searchParams.get('tab') === 'security' ? 'security' : 'profile'
  )
  /** O4：强制改密标志（登录响应缓存于 localStorage）——置位时常驻横幅，改密成功后消失 */
  const [mustChange, setMustChange] = useState<boolean>(getMustChangePassword)

  const setTab = (t: Tab) => {
    setTabState(t)
    setSearchParams({ tab: t }, { replace: true })
  }

  /* ---------- Tab1 个人资料 ---------- */
  const [loaded, setLoaded] = useState(false)
  const [username, setUsername] = useState('')
  const [nickname, setNickname] = useState('')
  const [email, setEmail] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let cancelled = false
    authApi
      .me()
      .then((u) => {
        if (cancelled) return
        setUsername(u.username)
        setNickname(u.nickname ?? '')
        setEmail(u.email ?? '')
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
      // O4：改密成功 → 清除本地强制改密缓存，常驻横幅即时消失（后端标志已同步清零）
      setMustChangePassword(false)
      setMustChange(false)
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
          ]}
        />
      </div>

      {/* O4：强制改密常驻横幅（首登默认密码时显示，改密成功后消失） */}
      {mustChange && (
        <div
          role="alert"
          data-testid="banner-must-change-password"
          className="mb-5 flex items-center gap-2 rounded-xl border border-[#f59e0b]/30 bg-[#f59e0b]/10 px-4 py-2.5 text-[12px] text-[#fcd34d]"
        >
          <svg width="15" height="15" viewBox="0 0 16 16" fill="none" className="shrink-0" aria-hidden>
            <path d="M8 2.2 1.6 13.4h12.8L8 2.2zM8 6.6v3.2M8 11.4v.2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span>
            首次登录请修改默认密码，完成修改后本提示自动消失
          </span>
        </div>
      )}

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
    </div>
  )
}
