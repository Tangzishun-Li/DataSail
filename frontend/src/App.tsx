import { useEffect, useState } from 'react'
import type { ReactElement } from 'react'
import { HashRouter, Navigate, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import LoginPage from './pages/LoginPage'
import SharePage from './pages/SharePage'
import FlowsPage from './pages/FlowsPage'
import FlowEditorPage from './pages/FlowEditorPage'
import DataSourcesPage from './pages/DataSourcesPage'
import ApiKeysPage from './pages/ApiKeysPage'
import SchedulesPage from './pages/SchedulesPage'
import MonitorPage from './pages/MonitorPage'
import UsersPage from './pages/UsersPage'
import DocsPage from './pages/DocsPage'
import SettingsPage from './pages/SettingsPage'
import { ME_UPDATED_EVENT, authApi, clearMe, clearToken, getApiBase, getMe, getToken, setMe } from './api/client'
import { ToastHost } from './components/Toast'

function RequireAuth({ children }: { children: ReactElement }) {
  if (!getToken()) return <Navigate to="/login" replace />
  return children
}

function Logo() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path d="M3 17 L9 7 L14 13 L21 4" stroke="#3b82f6" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M3 21 L21 21" stroke="#3b82f6" strokeWidth="2" strokeLinecap="round" opacity="0.5" />
    </svg>
  )
}

/* 后端连接状态指示器（桌面端尤其有用：一眼看出后端是否在跑） */
function BackendStatus() {
  const [state, setState] = useState<'checking' | 'ok' | 'down'>('checking')

  useEffect(() => {
    let cancelled = false
    const check = async () => {
      try {
        const ctrl = new AbortController()
        const timer = setTimeout(() => ctrl.abort(), 3000)
        const res = await fetch(getApiBase() + '/api/health', { signal: ctrl.signal })
        clearTimeout(timer)
        if (!cancelled) setState(res.ok ? 'ok' : 'down')
      } catch {
        if (!cancelled) setState('down')
      }
    }
    check()
    const t = setInterval(check, 10000)
    return () => {
      cancelled = true
      clearInterval(t)
    }
  }, [])

  const cfg =
    state === 'ok'
      ? { dot: 'bg-[#22c55e]', text: '服务正常', cls: 'text-[#86efac]' }
      : state === 'down'
        ? { dot: 'bg-[#ef4444]', text: '后端未连接', cls: 'text-[#fca5a5]' }
        : { dot: 'bg-[#f59e0b]', text: '检测中…', cls: 'text-[#fcd34d]' }

  return (
    <div className="flex items-center gap-1.5 rounded-md border border-[#333338] bg-[#232327] px-2.5 py-1" title={`后端地址：${getApiBase() || '(同源)'}`}>
      <span className={`inline-block h-1.5 w-1.5 rounded-full ${cfg.dot}`} />
      <span className={`text-[10px] ${cfg.cls}`}>{cfg.text}</span>
    </div>
  )
}

const NAV = [
  { to: '/flows', label: '流程' },
  { to: '/datasources', label: '数据源' },
  { to: '/apikeys', label: 'API Key' },
  { to: '/schedules', label: '定时任务' },
  { to: '/monitor', label: '监控' },
  { to: '/docs', label: '文档' },
]

/* 当前登录用户 + 角色徽标（登录态提示；资料更新后经 ME_UPDATED_EVENT 即时刷新） */
function UserChip() {
  const [me, setMeState] = useState(getMe())

  useEffect(() => {
    if (!getToken()) return
    const refresh = () => {
      authApi
        .me()
        .then((u) => {
          const info = { id: u.id, username: u.username, nickname: u.nickname, email: u.email, is_admin: u.is_admin }
          setMe(info) // 同步缓存，刷新页面后仍是最新资料
          setMeState(info)
        })
        .catch(() => {
          /* 401 已在 api() 内统一处理（清 token 回登录页） */
        })
    }
    refresh()
    window.addEventListener(ME_UPDATED_EVENT, refresh)
    return () => window.removeEventListener(ME_UPDATED_EVENT, refresh)
  }, [])

  if (!me) return null
  return (
    <div
      className="flex items-center gap-1.5 rounded-md border border-[#333338] bg-[#232327] px-2.5 py-1"
      title={`${me.username}${me.nickname ? `（昵称：${me.nickname}）` : ''} · ${
        me.is_admin ? '管理员：可管理全部资源与用户' : '普通用户：仅可见自己创建的资源'
      }`}
    >
      <span className="inline-block h-1.5 w-1.5 rounded-full bg-[#3b82f6]" />
      <span className="text-[11px] font-medium text-[#e4e4e7]">{me.nickname || me.username}</span>
      <span className={`text-[10px] ${me.is_admin ? 'text-[#86efac]' : 'text-[#a1a1aa]'}`}>
        {me.is_admin ? '管理员' : '普通用户'}
      </span>
    </div>
  )
}

function Layout() {
  const navigate = useNavigate()
  const location = useLocation()
  const me = getMe()
  const logout = () => {
    clearToken()
    clearMe()
    navigate('/login')
  }
  // 问题10：进入流程编辑器后隐藏全局 TAB（沉浸式编辑，避免误点跳转丢失编辑内容）
  const inEditor = /^\/flows\/\d+/.test(location.pathname)
  const linkCls = ({ isActive }: { isActive: boolean }) =>
    `rounded-md px-3 py-1.5 text-[13px] font-medium transition-colors ${
      isActive ? 'bg-[#2b2b30] text-[#e4e4e7]' : 'text-[#a1a1aa] hover:bg-[#232327] hover:text-[#e4e4e7]'
    }`
  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center gap-1 border-b border-[#333338] bg-[#1c1c1f] px-4 py-2">
        <div className="mr-5 flex items-center gap-2">
          <Logo />
          <span className="text-[15px] font-bold tracking-wide text-[#e4e4e7]">
            DataSail <span className="font-normal text-[#6f6f78]">数帆</span>
          </span>
        </div>
        {!inEditor &&
          NAV.map((n) => (
            <NavLink key={n.to} to={n.to} className={linkCls}>
              {n.label}
            </NavLink>
          ))}
        {!inEditor && me?.is_admin && (
          <NavLink to="/users" className={linkCls}>
            用户管理
          </NavLink>
        )}
        <div className="ml-auto flex items-center gap-2">
          <NavLink to="/settings" className={`${linkCls} flex items-center gap-1.5`} title="设置">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" aria-hidden>
              <circle cx="12" cy="12" r="3" stroke="currentColor" strokeWidth="1.8" />
              <path
                d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.01a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            设置
          </NavLink>
          <BackendStatus />
          <UserChip />
          <button onClick={logout} className="btn btn-ghost px-3">
            退出登录
          </button>
        </div>
      </header>
      <main className="min-h-0 flex-1 overflow-auto bg-[#151517]">
        <Routes>
          <Route path="/" element={<Navigate to="/flows" replace />} />
          <Route path="/flows" element={<FlowsPage />} />
          <Route path="/flows/:id" element={<FlowEditorPage />} />
          <Route path="/datasources" element={<DataSourcesPage />} />
          <Route path="/apikeys" element={<ApiKeysPage />} />
          <Route path="/schedules" element={<SchedulesPage />} />
          <Route path="/monitor" element={<MonitorPage />} />
          <Route path="/users" element={<UsersPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/docs" element={<DocsPage />} />
        </Routes>
      </main>
    </div>
  )
}

export default function App() {
  return (
    <HashRouter>
      <ToastHost />
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        {/* 只读分享视图：公开路由（不要求登录），token 鉴权在后端 */}
        <Route path="/share/:token" element={<SharePage />} />
        <Route
          path="/*"
          element={
            <RequireAuth>
              <Layout />
            </RequireAuth>
          }
        />
      </Routes>
    </HashRouter>
  )
}
