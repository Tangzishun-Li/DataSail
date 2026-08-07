import type { ReactElement } from 'react'
import { BrowserRouter, Navigate, NavLink, Route, Routes, useNavigate } from 'react-router-dom'
import LoginPage from './pages/LoginPage'
import FlowsPage from './pages/FlowsPage'
import FlowEditorPage from './pages/FlowEditorPage'
import DataSourcesPage from './pages/DataSourcesPage'
import ApiKeysPage from './pages/ApiKeysPage'
import { clearToken, getToken } from './api/client'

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

const NAV = [
  { to: '/flows', label: '流程' },
  { to: '/datasources', label: '数据源' },
  { to: '/apikeys', label: 'API Key' },
]

function Layout() {
  const navigate = useNavigate()
  const logout = () => {
    clearToken()
    navigate('/login')
  }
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
        {NAV.map((n) => (
          <NavLink key={n.to} to={n.to} className={linkCls}>
            {n.label}
          </NavLink>
        ))}
        <button onClick={logout} className="btn btn-ghost ml-auto px-3">
          退出登录
        </button>
      </header>
      <main className="min-h-0 flex-1 overflow-auto bg-[#151517]">
        <Routes>
          <Route path="/flows" element={<FlowsPage />} />
          <Route path="/flows/:id" element={<FlowEditorPage />} />
          <Route path="/datasources" element={<DataSourcesPage />} />
          <Route path="/apikeys" element={<ApiKeysPage />} />
        </Routes>
      </main>
    </div>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route
          path="/*"
          element={
            <RequireAuth>
              <Layout />
            </RequireAuth>
          }
        />
      </Routes>
    </BrowserRouter>
  )
}
