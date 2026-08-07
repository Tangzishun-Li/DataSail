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

function Layout() {
  const navigate = useNavigate()
  const logout = () => {
    clearToken()
    navigate('/login')
  }
  const linkCls = ({ isActive }: { isActive: boolean }) =>
    `rounded-lg px-3 py-1.5 text-sm font-medium ${isActive ? 'bg-white/20 text-white' : 'text-blue-100 hover:bg-white/10'}`
  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center gap-2 bg-blue-700 px-4 py-2.5">
        <span className="mr-4 text-lg font-bold text-white">DataSail 数帆</span>
        <NavLink to="/flows" className={linkCls}>
          流程
        </NavLink>
        <NavLink to="/datasources" className={linkCls}>
          数据源
        </NavLink>
        <NavLink to="/apikeys" className={linkCls}>
          API Key
        </NavLink>
        <button onClick={logout} className="ml-auto rounded-lg px-3 py-1.5 text-sm text-blue-100 hover:bg-white/10">
          退出
        </button>
      </header>
      <main className="min-h-0 flex-1 overflow-auto bg-gray-50">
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
