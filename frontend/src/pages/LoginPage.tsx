import { useEffect, useId, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ApiError, authApi, setMe, setMustChangePassword, setToken } from '../api/client'
import SSOLoginButton from '../components/SSOLoginButton'
import type { TotpSetup } from '../types'

/* ================= 登录页专属动效（文件内注入一次，不改全局样式） =================
   ds-shake：登录失败错误提示抖动；ds-orb-a/b：背景光晕缓慢漂浮。
   prefers-reduced-motion 由 index.css 全局规则接管（动画瞬时完成/禁用）。 */
const LOGIN_CSS = `
@keyframes ds-shake {
  10%, 90% { transform: translateX(-1px); }
  20%, 80% { transform: translateX(2px); }
  30%, 50%, 70% { transform: translateX(-5px); }
  40%, 60% { transform: translateX(5px); }
}
.ds-shake { animation: ds-shake 0.45s cubic-bezier(0.36, 0.07, 0.19, 0.97) both; }
@keyframes ds-orb-a {
  0%, 100% { transform: translate(0, 0) scale(1); }
  50% { transform: translate(28px, -22px) scale(1.12); }
}
@keyframes ds-orb-b {
  0%, 100% { transform: translate(0, 0) scale(1.05); }
  50% { transform: translate(-34px, 18px) scale(0.95); }
}
.ds-orb-a { animation: ds-orb-a 14s ease-in-out infinite; }
.ds-orb-b { animation: ds-orb-b 18s ease-in-out infinite; }
`
let stylesInjected = false
function ensureLoginStyles(): void {
  if (stylesInjected || typeof document === 'undefined') return
  stylesInjected = true
  const style = document.createElement('style')
  style.id = 'ds-login-page'
  style.textContent = LOGIN_CSS
  document.head.appendChild(style)
}
ensureLoginStyles()

/* 品牌 Logo：渐变色块 + 双帆 + 波浪（与顶栏同款，尺寸放大） */
function Logo({ size = 46 }: { size?: number }) {
  const gid = useId()
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" fill="none" aria-hidden>
      <defs>
        <linearGradient id={gid} x1="4" y1="2" x2="44" y2="46" gradientUnits="userSpaceOnUse">
          <stop stopColor="#60a5fa" />
          <stop offset="0.45" stopColor="#3b82f6" />
          <stop offset="1" stopColor="#8b5cf6" />
        </linearGradient>
      </defs>
      <rect x="1" y="1" width="46" height="46" rx="13" fill={`url(#${gid})`} />
      <rect x="1" y="1" width="46" height="46" rx="13" stroke="rgba(255,255,255,0.22)" strokeWidth="1.5" />
      <path d="M14.5 36.5 23.5 11.5 32.5 36.5Z" fill="rgba(255,255,255,0.95)" stroke="rgba(255,255,255,0.95)" strokeWidth="1.5" strokeLinejoin="round" />
      <path d="M23.5 11.5 30.5 24.5 23.5 24.5Z" fill="rgba(255,255,255,0.45)" />
      <path d="M23.5 11.5v25" stroke="rgba(255,255,255,0.85)" strokeWidth="1.6" strokeLinecap="round" />
      <path d="M11 41.5c3.6-2.6 7.4-2.6 11 0s7.4 2.6 11 0" stroke="rgba(255,255,255,0.75)" strokeWidth="2" strokeLinecap="round" />
    </svg>
  )
}

/* 输入框前导小图标 */
const FieldIcon = ({ d }: { d: string }) => (
  <svg
    className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-(--text-3)"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.8"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden
  >
    <path d={d} />
  </svg>
)

const Spinner = () => (
  <svg className="ds-spin-slow h-4 w-4" viewBox="0 0 24 24" fill="none" aria-hidden>
    <circle cx="12" cy="12" r="9" stroke="rgba(255,255,255,0.3)" strokeWidth="2.5" />
    <path d="M21 12a9 9 0 0 0-9-9" stroke="#fff" strokeWidth="2.5" strokeLinecap="round" />
  </svg>
)

const CheckIcon = () => (
  <svg className="ds-check h-4 w-4" viewBox="0 0 24 24" fill="none" aria-hidden>
    <path d="m5 13 4.5 4.5L19 7" stroke="#fff" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
)

export default function LoginPage() {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [info, setInfo] = useState('')
  const [phase, setPhase] = useState<'idle' | 'loading' | 'success' | '2fa' | 'bind2fa'>('idle')
  // Run41-A：密码正确但账号启用两步验证 → 进入 2FA 阶段（临时票据仅内存持有，刷新需重新登录）
  const [tempToken, setTempToken] = useState('')
  const [otpCode, setOtpCode] = useState('')
  // Run45-D：强制 2FA 策略拦截（403 2fa_required）→ 登录页内完成绑定
  const [bindTemp, setBindTemp] = useState('')
  const [bindSetup, setBindSetup] = useState<TotpSetup | null>(null)
  const [bindCode, setBindCode] = useState('')
  const [binding, setBinding] = useState(false)
  const [firstRun, setFirstRun] = useState(false)
  const navigate = useNavigate()
  // orgspace P3-H：邀请落地页等公开页跳登录携带 ?return_to=/invite/xxx——登录成功回跳原页。
  // 只放行站内以 / 开头的路径（防 open redirect），默认仍回工作台。
  const returnTo = (() => {
    const raw = new URLSearchParams(window.location.hash.split('?')[1] ?? '').get('return_to')
    return raw && raw.startsWith('/') && !raw.startsWith('//') ? raw : ''
  })()

  // 首次部署（系统尚无任何用户）时才提示默认账号；正常状态下不预填、不泄露凭据
  useEffect(() => {
    authApi
      .firstRun()
      .then((r) => setFirstRun(r.first_run))
      .catch(() => setFirstRun(false))
  }, [])

  /** 登录态落地：存 token → 缓存用户信息 → 强制改密引导跳设置页安全 tab */
  const finishLogin = (r: { access_token?: string; must_change_password?: boolean }) => {
    if (!r.access_token) return false
    setToken(r.access_token)
    authApi.me().then((me) => {
      setMe({ id: me.id, username: me.username, is_admin: me.is_admin, is_active: me.is_active })
    })
    // O4：登录响应带强制改密标志 → 本地缓存（设置页横幅刷新后仍显示），并跳转设置页安全 tab
    setMustChangePassword(!!r.must_change_password)
    setPhase('success')
    // 成功过渡：短暂展示成功态再进入工作台；首登默认密码 → 强制引导到设置页安全 tab。
    // orgspace P3-H：携 return_to 进入时回跳原页（强制改密优先级更高）。
    const fallback = returnTo && !r.must_change_password ? returnTo : r.must_change_password ? '/settings?tab=security' : '/dashboard'
    window.setTimeout(() => navigate(fallback), 450)
    return true
  }

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (phase !== 'idle') return
    setPhase('loading')
    setError('')
    setInfo('')
    try {
      const r = await authApi.login(username, password)
      if (r.need_2fa) {
        // Run41-A：进入两步验证阶段（不发正式 token，等待验证码换发）
        setTempToken(r.temp_token ?? '')
        setOtpCode('')
        setPhase('2fa')
        return
      }
      finishLogin(r)
    } catch (err: any) {
      // Run45-D：强制 2FA 策略拦截 → 进入登录页内绑定流程（403 detail=2fa_required）
      if (err instanceof ApiError && err.status === 403 && err.message === '2fa_required') {
        setBindTemp((err.body as { temp_token?: string } | undefined)?.temp_token ?? '')
        setBindSetup(null)
        setBindCode('')
        setPhase('bind2fa')
        setError('')
        return
      }
      setPhase('idle')
      setError(err.message || '登录失败')
    }
  }

  /** Run45-D：绑定第一步——生成密钥并展示 otpauth URI（绑定临时票据完成，无需正式登录） */
  const onStartBind = async () => {
    setBinding(true)
    setError('')
    try {
      const setup = await authApi.setup2fa(bindTemp)
      setBindSetup(setup)
    } catch (err: any) {
      setError(err.message || '生成绑定密钥失败，请重新登录后再试')
    } finally {
      setBinding(false)
    }
  }

  /** Run45-D：绑定第二步——验证码确认后生效，回到登录输入（此后需两步验证登录） */
  const onConfirmBind = async () => {
    if (bindCode.length !== 6) {
      setError('请输入 6 位验证码')
      return
    }
    setBinding(true)
    setError('')
    try {
      await authApi.enable2fa(bindCode, bindTemp)
      setPhase('idle')
      setInfo('两步验证已开启，请使用密码重新登录')
      setBindTemp('')
      setBindSetup(null)
      setBindCode('')
    } catch (err: any) {
      setError(err.message || '绑定失败')
    } finally {
      setBinding(false)
    }
  }

  const copyOtpauthUrl = async () => {
    if (!bindSetup) return
    try {
      await navigator.clipboard.writeText(bindSetup.otpauth_url)
      setInfo('绑定链接已复制')
    } catch {
      setError('复制失败，请手动选择复制')
    }
  }

  /** 2FA 验证码自动提交：满 6 位即发（无需按回车），错误时清空重输 */
  const submit2fa = async (code?: string) => {
    const value = code ?? otpCode
    if (phase !== '2fa' || value.length < 6) return
    setPhase('loading')
    setError('')
    try {
      const r = await authApi.verify2fa(tempToken, value)
      if (finishLogin(r)) setTempToken('')
    } catch (err: any) {
      setPhase('2fa')
      setOtpCode('')
      setError(err.message || '验证码错误')
    }
  }

  const backToPassword = () => {
    setPhase('idle')
    setError('')
    setInfo('')
    setOtpCode('')
    setTempToken('')
    setBindTemp('')
    setBindSetup(null)
    setBindCode('')
  }

  /** 表单提交统一入口：2FA 阶段走验证码换发，其余走密码登录（bind2fa 绑定阶段不触发表单提交） */
  const onFormSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (phase === '2fa') void submit2fa()
    else if (phase === 'idle') void submit(e)
  }

  return (
    <div className="relative flex h-full items-center justify-center overflow-hidden bg-(--bg0) px-4 py-10 max-md:py-6">
      {/* ---- 背景层（纯 CSS：渐变 + 网格 + 流动光晕，无外部图片） ---- */}
      {/* 品牌顶部光带 */}
      <div className="pointer-events-none absolute inset-x-0 top-0 h-[320px] bg-[radial-gradient(60%_100%_at_50%_0%,rgba(59,130,246,0.16),transparent_70%)]" />
      {/* 细网格（径向遮罩渐隐） */}
      <div className="pointer-events-none absolute inset-0 [background-image:linear-gradient(rgba(255,255,255,0.035)_1px,transparent_1px),linear-gradient(90deg,rgba(255,255,255,0.035)_1px,transparent_1px)] [background-size:44px_44px] [mask-image:radial-gradient(ellipse_60%_55%_at_50%_42%,black_20%,transparent_75%)]" />
      {/* 流动光晕 */}
      <div className="ds-orb-a pointer-events-none absolute left-[10%] top-[14%] h-[340px] w-[340px] rounded-full bg-[radial-gradient(circle,rgba(59,130,246,0.28),transparent_65%)] blur-2xl" />
      <div className="ds-orb-b pointer-events-none absolute bottom-[8%] right-[8%] h-[380px] w-[380px] rounded-full bg-[radial-gradient(circle,rgba(139,92,246,0.22),transparent_65%)] blur-2xl" />
      <div className="pointer-events-none absolute bottom-[24%] left-[7%] h-[200px] w-[200px] rounded-full bg-[radial-gradient(circle,rgba(34,211,238,0.14),transparent_65%)] blur-xl" />

      {/* ---- 玻璃登录卡片 ---- */}
      <div className="ds-scale-in ds-glass relative w-[400px] max-w-[92vw] rounded-[20px] p-8 shadow-(--shadow-high) max-md:max-w-[94vw] max-md:p-5">
        {/* 顶部高光线 */}
        <span className="pointer-events-none absolute inset-x-10 top-0 h-px bg-gradient-to-r from-transparent via-[#60a5fa]/60 to-transparent" />

        {/* 品牌区：Logo + 产品名 + slogan */}
        <div className="mb-7 flex flex-col items-center text-center">
          <Logo size={46} />
          <div className="mt-3.5 text-[22px] font-bold tracking-wide text-(--text)">
            DataSail <span className="font-normal text-(--text-3)">数帆</span>
          </div>
          <div className="mt-1.5 text-xs text-(--text-3)">面向数据库处理的低代码平台</div>
        </div>

        <form onSubmit={onFormSubmit} className="space-y-4">
          {phase !== '2fa' && phase !== 'bind2fa' ? (
            <>
              <label className="block">
                <span className="label mb-1.5">用户名</span>
                <div className="relative">
                  <FieldIcon d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm-6.5 9.5a7.5 7.5 0 0 1 13 0" />
                  <input
                    className="input h-10 rounded-lg pl-9 max-md:h-11 max-md:text-[16px]"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    autoFocus
                    autoComplete="username"
                  />
                </div>
              </label>
              <label className="block">
                <span className="label mb-1.5">密码</span>
                <div className="relative">
                  <FieldIcon d="M7 11V7a5 5 0 0 1 10 0v4M5 13a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-6Z" />
                  <input
                    type="password"
                    className="input h-10 rounded-lg pl-9 max-md:h-11 max-md:text-[16px]"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    autoComplete="current-password"
                  />
                </div>
              </label>
            </>
          ) : phase === '2fa' ? (
            <>
              {/* Run41-A：两步验证阶段——6 位动态验证码 / Run42-B：一次性恢复码（xxxx-xxxx，9 字符），自动提交 */}
              <div className="flex items-center justify-center gap-2 pt-1 text-xs text-(--text-3)">
                <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
                  <rect x="3" y="11" width="18" height="11" rx="2" />
                  <path d="M7 11V7a5 5 0 0 1 10 0v4" />
                </svg>
                <span>账号已开启两步验证，请输入 {username} 的 6 位动态验证码或一次性恢复码</span>
              </div>
              <label className="block">
                <span className="label mb-1.5">验证码 / 恢复码</span>
                <div className="relative">
                  <FieldIcon d="M9 11h6M9 15h4" />
                  <input
                    className="input h-10 rounded-lg pl-9 text-center text-lg tracking-[0.5em] max-md:h-11 max-md:text-[16px]"
                    value={otpCode}
                    onChange={(e) => {
                      // Run42-B：恢复码含字母与连字符（如 ABCD-EFGH），放行字母/数字/连字符；
                      // 6 位（TOTP）或 8 位字母数字（恢复码，含连字符 9 字符）时自动提交
                      const v = e.target.value.replace(/[^0-9a-zA-Z-]/g, '').slice(0, 9)
                      setOtpCode(v)
                      const alnum = v.replace(/[^0-9a-zA-Z]/g, '')
                      if (alnum.length === 6 || alnum.length === 8) void submit2fa(v)
                    }}
                    inputMode="text"
                    pattern="[0-9A-Za-z-]*"
                    autoComplete="one-time-code"
                    autoFocus
                    disabled={phase !== '2fa'}
                  />
                </div>
              </label>
              <div className="flex items-center justify-between">
                <button
                  type="button"
                  onClick={backToPassword}
                  disabled={phase !== '2fa'}
                  className="text-xs text-(--text-3) transition-colors hover:text-(--text)"
                >
                  ← 返回重新输入密码
                </button>
                <span className="text-[11px] text-(--text-3)">验证码 30 秒刷新一次</span>
              </div>
            </>
          ) : (
            <>
              {/* Run45-D：强制 2FA 策略拦截 → 登录页内完成绑定（绑定临时票据，无需正式登录） */}
              <div
                role="alert"
                data-testid="login-2fa-required-banner"
                className="flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2.5 text-xs leading-relaxed text-amber-300"
              >
                <svg className="mt-0.5 h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
                  <path d="M12 3 2.5 20h19L12 3z" />
                  <path d="M12 9.5v4.5M12 17.2v.2" />
                </svg>
                <span>
                  管理员要求开启两步验证，<b className="text-amber-200">请完成绑定后重新登录</b>
                  （密码已确认，仅需绑定验证器）。
                </span>
              </div>
              {!bindSetup ? (
                <button
                  type="button"
                  className="btn btn-primary h-10 w-full justify-center gap-2 text-[13px]"
                  onClick={onStartBind}
                  disabled={binding}
                  data-testid="login-2fa-bind-start"
                >
                  {binding ? '生成密钥中…' : '开始绑定两步验证'}
                </button>
              ) : (
                <div className="grid gap-3 rounded-lg border border-(--border) bg-(--bg-inset)/60 p-3" data-testid="login-2fa-bind-zone">
                  <div className="text-xs text-(--text-2)">
                    请在验证器 App 中添加以下密钥（或复制绑定链接手动添加）：
                  </div>
                  <div className="rounded border border-dashed border-(--border) px-3 py-2 font-mono text-xs tracking-wider text-(--text)">
                    {bindSetup.secret}
                  </div>
                  <button type="button" className="btn" onClick={copyOtpauthUrl}>
                    复制绑定链接
                  </button>
                  <div className="flex items-center gap-3">
                    <input
                      className="input h-10 w-full text-center font-mono text-base tracking-[0.4em] max-md:h-11 max-md:text-[16px]"
                      value={bindCode}
                      onChange={(e) => setBindCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                      placeholder="6 位验证码"
                      inputMode="numeric"
                      maxLength={6}
                      autoFocus
                      data-testid="login-2fa-bind-code"
                    />
                    <button
                      type="button"
                      className="btn btn-primary shrink-0"
                      onClick={onConfirmBind}
                      disabled={binding || bindCode.length !== 6}
                      data-testid="login-2fa-bind-confirm"
                    >
                      {binding ? '绑定中…' : '确认绑定'}
                    </button>
                  </div>
                </div>
              )}
              <div className="flex items-center justify-between">
                <button
                  type="button"
                  onClick={backToPassword}
                  disabled={binding}
                  className="text-xs text-(--text-3) transition-colors hover:text-(--text)"
                >
                  ← 返回重新输入密码
                </button>
                <span className="text-[11px] text-(--text-3)">绑定完成后将要求两步验证登录</span>
              </div>
            </>
          )}

          {/* 错误提示：key=error 保证每次新错误重播 shake */}
          {error && (
            <div key={error} role="alert" aria-live="polite" className="ds-shake alert alert-error">
              <svg className="mt-px h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
                <circle cx="12" cy="12" r="9" />
                <line x1="12" y1="8" x2="12" y2="12.5" />
                <line x1="12" y1="16" x2="12.01" y2="16" />
              </svg>
              <span>{error}</span>
            </div>
          )}
          {/* Run45-D：成功/提示信息（绑定成功、复制链接等） */}
          {info && (
            <div role="status" aria-live="polite" className="alert alert-success">
              <svg className="mt-px h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
                <path d="m5 13 4.5 4.5L19 7" />
              </svg>
              <span>{info}</span>
            </div>
          )}

          {phase !== 'bind2fa' && (
            <button
              type="submit"
              disabled={phase !== 'idle' && phase !== '2fa'}
              className="btn btn-primary mt-1 h-10 w-full justify-center gap-2 text-[13px] max-md:h-11 max-md:text-[15px]"
            >
              {phase === 'loading' && <Spinner />}
              {phase === 'loading' ? '登录中…' : phase === 'success' ? '登录成功' : phase === '2fa' ? '验证并登录' : '登录'}
              {phase === 'success' && <CheckIcon />}
            </button>
          )}

          {/* P9-3：企业 SSO 登录按钮 */}
          {phase !== '2fa' && phase !== 'bind2fa' && (
            <SSOLoginButton />
          )}

          {firstRun && phase !== '2fa' && phase !== 'bind2fa' && (
            <div className="rounded-lg border border-dashed border-(--border) bg-(--bg-inset)/60 px-3 py-2 text-center text-[11px] text-(--text-3)">
              <span className="text-(--text-2)">默认账号</span> admin / admin123
            </div>
          )}
        </form>
      </div>
    </div>
  )
}
