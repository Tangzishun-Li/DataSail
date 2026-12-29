import { lazy, Suspense, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { ReactElement, ReactNode } from 'react'
import { HashRouter, Navigate, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router-dom'

import { ME_UPDATED_EVENT, authApi, clearMe, clearToken, clearCurrentOrgId, getMe, getToken, setMe } from './api/client'
import { ToastHost } from './components/Toast'
import ErrorBoundary from './components/ErrorBoundary'
import NotificationCenter from './components/NotificationCenter'
import BackendStatus from './components/BackendStatus'
/* orgspace P3-F：顶栏组织切换器（个人空间+我的组织+新建组织入口） */
import OrgSwitcher from './components/OrgSwitcher'
import NotFoundPage from './components/NotFoundPage'
import { applyThemeAndNotify, getThemePref, THEME_KEY } from './lib/theme'
import { connectSse } from './lib/sse'
import {
  getFormResponseNotifyEnabled,
  formNotifyPermission,
  parseFormResponseEvent,
  shouldNotifyFormResponse,
  showFormResponseNotification,
} from './lib/notify'
import CommandPalette from './components/CommandPalette'
import type { PaletteNavItem } from './components/CommandPalette'
import { nodeSearchActive, searchShortcut } from './lib/shortcuts'
import { CardListSkeleton, CanvasSkeleton, TableSkeleton } from './components/Skeleton'
import AboutDialog from './components/AboutDialog'
import GuideLink, { GuidePage, guideTopic } from './components/GuideLink'
import { useMediaQuery } from './lib/mobile'

/* R2 路由级懒加载：每页独立 chunk（vite 按 import() 自动分包），首屏只下载当前页所需代码。
   各页面组件均为 default export；懒加载组件必须包在 <Suspense> 内（见下方 LazyRoute），否则白屏。 */
const LoginPage = lazy(() => import('./pages/LoginPage'))
const SharePage = lazy(() => import('./pages/SharePage'))
/* orgspace P3-H：邀请落地页——公开路由（不要求登录），token 鉴权在后端 */
const InviteAcceptPage = lazy(() => import('./pages/InviteAcceptPage'))
const DashboardPage = lazy(() => import('./pages/DashboardPage'))
const FlowsPage = lazy(() => import('./pages/FlowsPage'))
const FlowEditorPage = lazy(() => import('./pages/flow/FlowEditorPage'))
const FilesPage = lazy(() => import('./pages/FilesPage'))
const DataSourcesPage = lazy(() => import('./pages/DataSourcesPage'))
const ApiKeysPage = lazy(() => import('./pages/ApiKeysPage'))
const SchedulesPage = lazy(() => import('./pages/SchedulesPage'))
const MonitorPage = lazy(() => import('./pages/MonitorPage'))
const OrgChangesPage = lazy(() => import('./pages/OrgChangesPage'))
const UsersPage = lazy(() => import('./pages/UsersPage'))
const AuditLogsPage = lazy(() => import('./pages/AuditLogsPage'))
const SSOConfigPage = lazy(() => import('./pages/SSOConfigPage'))
const DocsPage = lazy(() => import('./pages/DocsPage'))
const IronRulesPage = lazy(() => import('./pages/IronRules/IronRulesPage'))
const SettingsPage = lazy(() => import('./pages/SettingsPage'))
const FormFillPage = lazy(() => import('./pages/FormFillPage'))
const FormsPage = lazy(() => import('./pages/FormsPage'))
const FormResponsesPage = lazy(() => import('./pages/FormResponsesPage'))
const FormAnalyticsPage = lazy(() => import('./pages/FormAnalyticsPage'))
const FormUsagePage = lazy(() => import('./pages/FormUsagePage'))
const FormEditorPage = lazy(() => import('./pages/form/FormEditorPage'))
const FormArchivePage = lazy(() => import('./pages/FormArchivePage'))
const FormApiKeysPage = lazy(() => import('./pages/FormApiKeysPage'))
const FormWebhookConfigPage = lazy(() => import('./pages/FormWebhookConfigPage'))
const FormOpenApiPage = lazy(() => import('./pages/FormOpenApiPage'))
const FormAuditLogsPage = lazy(() => import('./pages/FormAuditLogsPage'))
const FormExternalMappingsPage = lazy(() => import('./pages/form/FormExternalMappingsPage'))
const FormQrCodePage = lazy(() => import('./pages/form/FormQrCodePage'))
const FormEmbedPreviewPage = lazy(() => import('./pages/form/FormEmbedPreviewPage'))
const FormApprovalConfigPage = lazy(() => import('./pages/FormApprovalConfigPage'))
const TemplateMarketPage = lazy(() => import('./pages/TemplateMarketPage'))
const ApprovalQueuePage = lazy(() => import('./pages/ApprovalQueuePage'))
const DepartmentStatsPage = lazy(() => import('./pages/DepartmentStatsPage'))
/* P3-G：组织管理两页（OrgsPage 卡片网格 / OrgDetailPage 成员+邀请+设置 Tab） */
const OrgsPage = lazy(() => import('./pages/OrgsPage'))
const OrgDetailPage = lazy(() => import('./pages/OrgDetailPage'))
/* X1：组织资源总览页（统计卡网格+分布条+最近改动流，一页看全组织） */
const OrgOverviewPage = lazy(() => import('./pages/OrgOverviewPage'))

function RequireAuth({ children }: { children: ReactElement }) {
  if (!getToken()) return <Navigate to="/login" replace />
  return children
}

/** R2 懒加载页面统一 Suspense 包裹：chunk 加载期显示既有骨架屏，避免白屏 */
function LazyRoute({ fallback, children }: { fallback: ReactNode; children: ReactElement }) {
  return <Suspense fallback={fallback}>{children}</Suspense>
}

/** 整页场景（登录/分享）的居中加载 spinner */
function CenteredSpinner() {
  return (
    <div
      className="flex h-full min-h-[240px] items-center justify-center"
      data-testid="skeleton"
      role="status"
      aria-busy="true"
      aria-label="加载中"
    >
      <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
    </div>
  )
}

/* ---------------- 品牌 Logo：渐变色块 + 双帆 + 波浪（唯一渐变 id，多实例安全） ---------------- */
function Logo({ size = 22 }: { size?: number }) {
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
      {/* 前帆 */}
      <path d="M14.5 36.5 23.5 11.5 32.5 36.5Z" fill="rgba(255,255,255,0.95)" stroke="rgba(255,255,255,0.95)" strokeWidth="1.5" strokeLinejoin="round" />
      {/* 后帆 */}
      <path d="M23.5 11.5 30.5 24.5 23.5 24.5Z" fill="rgba(255,255,255,0.45)" />
      {/* 桅杆 */}
      <path d="M23.5 11.5v25" stroke="rgba(255,255,255,0.85)" strokeWidth="1.6" strokeLinecap="round" />
      {/* 波浪 */}
      <path d="M11 41.5c3.6-2.6 7.4-2.6 11 0s7.4 2.6 11 0" stroke="rgba(255,255,255,0.75)" strokeWidth="2" strokeLinecap="round" />
    </svg>
  )
}

/* ---------------- 导航图标（lucide 风格线条图标，随 currentColor 变色） ---------------- */
type IconProps = { className?: string }

const IconBase = ({ className = 'h-[15px] w-[15px]', children }: IconProps & { children: ReactNode }) => (
  <svg
    className={className}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.8"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden
  >
    {children}
  </svg>
)

const IconFlow = (p: IconProps) => (
  <IconBase {...p}>
    <line x1="6" y1="3" x2="6" y2="15" />
    <circle cx="18" cy="6" r="3" />
    <circle cx="6" cy="18" r="3" />
    <path d="M18 9a9 9 0 0 1-9 9" />
  </IconBase>
)

const IconDatabase = (p: IconProps) => (
  <IconBase {...p}>
    <ellipse cx="12" cy="5" rx="8" ry="3" />
    <path d="M4 5v14c0 1.66 3.58 3 8 3s8-1.34 8-3V5" />
    <path d="M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3" />
  </IconBase>
)

const IconFile = (p: IconProps) => (
  <IconBase {...p}>
    <path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2Z" />
    <polyline points="14 2 14 8 20 8" />
    <line x1="8" y1="13" x2="16" y2="13" />
    <line x1="8" y1="17" x2="16" y2="17" />
  </IconBase>
)

const IconKey = (p: IconProps) => (
  <IconBase {...p}>
    <path d="m21 2-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777Zm0 0L15.5 7.5m0 0 3 3L22 7l-3-3m-3.5 3.5L19 4" />
  </IconBase>
)

const IconClock = (p: IconProps) => (
  <IconBase {...p}>
    <circle cx="12" cy="12" r="9" />
    <path d="M12 7v5l3 3" />
  </IconBase>
)

const IconActivity = (p: IconProps) => (
  <IconBase {...p}>
    <path d="M22 12h-4l-3 9L9 3l-3 9H2" />
  </IconBase>
)

const IconBook = (p: IconProps) => (
  <IconBase {...p}>
    <path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z" />
    <path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z" />
  </IconBase>
)

const IconUsers = (p: IconProps) => (
  <IconBase {...p}>
    <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
    <circle cx="9" cy="7" r="4" />
    <path d="M22 21v-2a4 4 0 0 0-3-3.87" />
    <path d="M16 3.13a4 4 0 0 1 0 7.75" />
  </IconBase>
)

const IconAudit = (p: IconProps) => (
  <IconBase {...p}>
    <path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2Z" />
    <polyline points="14 2 14 8 20 8" />
    <line x1="16" y1="13" x2="8" y2="13" />
    <line x1="16" y1="17" x2="8" y2="17" />
  </IconBase>
)

const IconGear = (p: IconProps) => (
  <IconBase {...p}>
    <circle cx="12" cy="12" r="3" />
    <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.01a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
  </IconBase>
)

const IconLogout = (p: IconProps) => (
  <IconBase {...p}>
    <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
    <polyline points="16 17 21 12 16 7" />
    <line x1="21" y1="12" x2="9" y2="12" />
  </IconBase>
)

/* 工作台（Dashboard）图标：四宫格布局面板 */
const IconHome = (p: IconProps) => (
  <IconBase {...p}>
    <rect x="3" y="3" width="7" height="9" rx="1" />
    <rect x="14" y="3" width="7" height="5" rx="1" />
    <rect x="14" y="12" width="7" height="9" rx="1" />
    <rect x="3" y="16" width="7" height="5" rx="1" />
  </IconBase>
)

const IconClipboard = (p: IconProps) => (
  <IconBase {...p}>
    <path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2" />
    <rect x="8" y="2" width="8" height="4" rx="1" ry="1" />
    <path d="M9 12h6" />
    <path d="M9 16h6" />
  </IconBase>
)

/* 铁律（Iron Rules）图标：盾牌 + 对勾 */
const IconShield = (p: IconProps) => (
  <IconBase {...p}>
    <path d="M12 3l7 3v5c0 4.5-3 8.5-7 10-4-1.5-7-5.5-7-10V6z" />
    <path d="M9.2 11.8l1.9 1.9 3.7-3.9" />
  </IconBase>
)

/* 组织（P3-G）图标：三层结构树（圆点 + 连线），与 lucide network 同族 */
const IconNetwork = (p: IconProps) => (
  <IconBase {...p}>
    <rect x="9" y="2" width="6" height="6" rx="1.2" />
    <rect x="2" y="16" width="6" height="6" rx="1.2" />
    <rect x="16" y="16" width="6" height="6" rx="1.2" />
    <line x1="12" y1="8" x2="12" y2="12" />
    <line x1="5" y1="16" x2="5" y2="12" />
    <line x1="19" y1="16" x2="19" y2="12" />
    <line x1="5" y1="12" x2="19" y2="12" />
  </IconBase>
)

/* orgspace P3-I：改动记录图标（时间线节点） */
const IconChanges = (p: IconProps) => (
  <IconBase {...p}>
    <path d="M12 8v4l2.5 2.5" />
    <circle cx="12" cy="12" r="9" />
  </IconBase>
)

/* X1：总览图标（四宫格 dashboard，lucide layout-grid 同族） */
const IconOverview = (p: IconProps) => (
  <IconBase {...p}>
    <rect x="3" y="3" width="7" height="7" rx="1.5" />
    <rect x="14" y="3" width="7" height="7" rx="1.5" />
    <rect x="3" y="14" width="7" height="7" rx="1.5" />
    <rect x="14" y="14" width="7" height="7" rx="1.5" />
  </IconBase>
)

// 阈值按品牌、空间和账户控件之外的剩余宽度计算，始终为「全部导航」留出空间。
const primaryNav = [
  { to: '/dashboard', label: '工作台', icon: <IconHome />, visibility: 'hidden @min-[190px]:flex' },
  { to: '/flows', label: '流程', icon: <IconFlow />, visibility: 'hidden @min-[270px]:flex' },
  { to: '/files', label: '文件资产', icon: <IconFile />, visibility: 'hidden @min-[370px]:flex' },
  { to: '/datasources', label: '数据源', icon: <IconDatabase />, visibility: 'hidden @min-[460px]:flex' },
  { to: '/apikeys', label: 'API Key', icon: <IconKey />, visibility: 'hidden @min-[565px]:flex' },
  { to: '/monitor', label: '监控', icon: <IconActivity />, visibility: 'hidden @min-[645px]:flex' },
]

const teamShortcuts = [
  { to: '/forms', label: '收集', icon: <IconClipboard />, visibility: 'hidden @min-[735px]:flex' },
  { to: '/schedules', label: '定时任务', icon: <IconClock />, visibility: 'hidden @min-[850px]:flex' },
]

type NavSection = {
  title: string
  items: PaletteNavItem[]
  collapsed?: boolean
  adminOnly?: boolean
}

// 折叠只影响展示。抽屉和命令面板共享同一份按角色筛选过的入口。
const navSections: NavSection[] = [
  { title: '流程与数据', items: primaryNav },
  {
    title: '协作与调度',
    items: [
      ...teamShortcuts,
      { to: '/orgs', label: '组织', icon: <IconNetwork /> },
      { to: '/org-overview', label: '总览', icon: <IconOverview /> },
    ],
  },
  {
    title: '资料与记录',
    collapsed: true,
    items: [
      { to: '/guide', label: '图文指南', icon: <IconBook /> },
      { to: '/docs', label: '技术参考', icon: <IconBook /> },
      { to: '/org-changes', label: '改动记录', icon: <IconChanges /> },
      { to: '/iron-docs', label: '铁律', icon: <IconShield /> },
    ],
  },
  {
    title: '系统管理',
    collapsed: true,
    adminOnly: true,
    items: [
      { to: '/users', label: '用户管理', icon: <IconUsers /> },
      { to: '/audit-logs', label: '审计日志', icon: <IconAudit /> },
      { to: '/sso-config', label: 'SSO 配置', icon: <IconKey /> },
    ],
  },
]

function DrawerSection({ section, onClose }: { section: NavSection; onClose: () => void }) {
  const { pathname } = useLocation()
  const links = (
    <div className="grid gap-1 min-[320px]:grid-cols-2">
      {section.items.map((item) => (
        <NavLink key={item.to} to={item.to} className={mobileDrawerLinkCls} onClick={onClose}>
          {item.icon}
          {item.label}
        </NavLink>
      ))}
    </div>
  )

  if (!section.collapsed) {
    return (
      <section aria-label={section.title} className="py-3">
        <h2 className="mb-1 px-2.5 text-[12px] font-medium text-(--text-3)">{section.title}</h2>
        {links}
      </section>
    )
  }

  return (
    <details className="group py-1" open={section.items.some((item) => item.to === pathname)}>
      <summary className="flex min-h-11 cursor-pointer items-center justify-between rounded-lg px-2.5 text-[13px] font-medium text-(--text-2) hover:bg-(--bg3) [&::-webkit-details-marker]:hidden">
        {section.title}
        <svg className="transition-transform group-open:rotate-180" width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden>
          <path d="m3 6 5 5 5-5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      </summary>
      {links}
    </details>
  )
}

function NavDrawer({
  open,
  onClose,
  sections,
  onSearch,
  onLogout,
}: {
  open: boolean
  onClose: () => void
  sections: NavSection[]
  onSearch: () => void
  onLogout: () => void
}) {
  const closeButton = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!open) return
    const trigger = document.activeElement
    closeButton.current?.focus()
    return () => {
      if (trigger instanceof HTMLElement) trigger.focus()
    }
  }, [open])
  return (
    <>
      {/* 遮罩：点按关闭 + 淡入淡出 */}
      <div
        className={`fixed inset-0 z-40 bg-black/45 transition-opacity duration-200 ${
          open ? 'opacity-100' : 'pointer-events-none opacity-0'
        }`}
        onClick={onClose}
        aria-hidden
      />
      {/* 左滑抽屉：全量 NAV + 管理员项 + 设置/登出；当前路由高亮 */}
      <nav
        className={`ds-mobile-drawer fixed inset-y-0 left-0 z-50 flex w-[320px] max-w-[90vw] flex-col border-r border-(--border) bg-(--bg1) transition-transform duration-200 ${
          open ? 'translate-x-0 shadow-xl' : '-translate-x-full'
        }`}
        id="ds-nav-drawer"
        aria-label="站内导航"
        aria-hidden={!open}
        inert={!open}
        onKeyDown={(event) => { if (event.key === 'Escape') onClose() }}
      >
        {/* 抽屉头：品牌 + 关闭钮 */}
        <div className="flex h-[52px] shrink-0 items-center gap-2.5 border-b border-(--border) px-4">
          <Logo size={22} />
          <span className="whitespace-nowrap text-[15px] font-bold tracking-wide text-(--text)">
            DataSail <span className="font-normal text-(--text-3)">数帆</span>
          </span>
          <button
            onClick={onClose}
            className="-mr-2 ml-auto flex h-10 w-10 items-center justify-center rounded-full text-(--text-3) transition-colors hover:bg-(--bg3) hover:text-(--text)"
            ref={closeButton}
            aria-label="关闭菜单"
          >
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3">
          <button
            type="button"
            onClick={onSearch}
            className="flex min-h-11 w-full items-center gap-2 rounded-lg border border-(--border-soft) bg-(--bg2) px-2.5 text-[13px] text-(--text-2) hover:border-(--border-strong)"
          >
            <IconBase>
              <circle cx="10.5" cy="10.5" r="6.5" />
              <path d="M16 16l5 5" />
            </IconBase>
            搜索流程、页面和操作
            <kbd aria-hidden className="ml-auto hidden text-[11px] lg:inline">{searchShortcut}</kbd>
          </button>
          <div className="divide-y divide-(--border-soft)">
            {sections.map((section) => <DrawerSection key={section.title} section={section} onClose={onClose} />)}
          </div>
        </div>

        {/* 底部：设置 / 登出 */}
        <div className="grid shrink-0 gap-1 border-t border-(--border) px-3 py-2 pb-[max(env(safe-area-inset-bottom),8px)] min-[320px]:grid-cols-2">
          <NavLink to="/settings" className={mobileDrawerLinkCls} onClick={onClose}>
            <IconGear />
            设置
          </NavLink>
          <button onClick={onLogout} className={mobileDrawerLinkCls({ isActive: false })} type="button">
            <IconLogout />
            退出登录
          </button>
        </div>
      </nav>
    </>
  )
}

/** 抽屉内链接样式：整行可点、高度 ≥44px、激活态 accent 底色 */
const mobileDrawerLinkCls = ({ isActive }: { isActive: boolean }) =>
  `flex min-h-[44px] items-center gap-2 rounded-lg px-2.5 py-2 text-[14px] font-medium transition-colors ${
    isActive ? 'bg-(--accent-soft) text-(--accent-hover)' : 'text-(--text-2) hover:bg-(--bg3) hover:text-(--text)'
  }`

/* 当前登录用户 + 角色徽标（登录态提示；资料更新后经 ME_UPDATED_EVENT 即时刷新） */
function UserChip() {
  const [me, setMeState] = useState(getMe())

  useEffect(() => {
    if (!getToken()) return
    const refresh = () => {
      authApi
        .me()
        .then((u) => {
          const info = { id: u.id, username: u.username, nickname: u.nickname, email: u.email, is_admin: u.is_admin, is_active: u.is_active }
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
  const initial = (me.username?.[0] ?? '?').toUpperCase()
  return (
    <div
      className="flex items-center gap-2 rounded-full border border-(--border-soft) bg-(--bg2)/80 py-[3px] pl-[3px] pr-3"
      title={`${me.username}${me.nickname ? `（昵称：${me.nickname}）` : ''} · ${
        me.is_admin ? '管理员：可管理全部资源与用户' : '普通用户：仅可见自己创建的资源'
      }`}
    >
      <span className="flex h-[22px] w-[22px] items-center justify-center rounded-full bg-gradient-to-br from-[#3b82f6] to-[#8b5cf6] text-[11px] font-semibold text-white shadow-[0_1px_4px_rgba(59,130,246,0.4)]">
        {initial}
      </span>
      <span className="max-w-[120px] truncate text-[11px] font-medium text-(--text)">{me.nickname || me.username}</span>
      <span
        className={`rounded-full px-1.5 py-px text-[10px] font-medium ${
          me.is_admin ? 'bg-(--ok-soft) text-[var(--text-ok)]' : 'bg-(--bg3) text-(--text-3)'
        }`}
      >
        {me.is_admin ? '管理员' : '普通用户'}
      </span>
    </div>
  )
}

function Layout() {
  const navigate = useNavigate()
  const location = useLocation()
  const me = getMe()
  /* P8-3 新回复浏览器通知：全局订阅 form_response.created（SSE 单连接）。
     location 走 ref：门控读取最新路由但不触发 SSE 重连（重连会丢 last_event_id）。
     开关/权限在事件到达时现读（用户中途开开关/授权立即生效，无需重建订阅）。 */
  const locationRef = useRef(location)
  useEffect(() => {
    locationRef.current = location
  }, [location])
  useEffect(() => {
    const dispose = connectSse((e) => {
      const data = parseFormResponseEvent(e)
      if (!data) return
      void (async () => {
        try {
          const ctx = {
            enabled: getFormResponseNotifyEnabled(),
            permission: await formNotifyPermission(),
            hidden: document.hidden,
            onFormResponsesPage: /^\/forms\/\d+\/responses/.test(locationRef.current.pathname),
            viewingFormId: Number(/^\/forms\/(\d+)\/responses/.exec(locationRef.current.pathname)?.[1]) || null,
          }
          if (!shouldNotifyFormResponse(ctx, data)) return
          await showFormResponseNotification(data.form_id!, data, {
            onActivate: (formId) => {
              window.location.hash = `#/forms/${formId}/responses`
            },
          })
        } catch {
          /* 通知链路任何异常静默降级（不影响 SSE 主通道与其他消费方） */
        }
      })()
    })
    return dispose
  }, [])

  /* H1：全局 ⌘K 命令面板开关（Layout 内注册 = 登录后任意页面可用；编辑器内同样生效） */
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [aboutOpen, setAboutOpen] = useState(false)
  const logout = () => {
    // 先向后端留登出审计痕迹（尽力而为，失败也照常清理本地登录态）
    authApi.logout().catch(() => {})
    clearToken()
    clearMe()
    // orgspace：组织上下文随登录态一起清（防串账号残留 X-Org-Id）
    clearCurrentOrgId()
    navigate('/login')
  }
  // 问题10：进入流程编辑器后隐藏全局 TAB（沉浸式编辑，避免误点跳转丢失编辑内容）
  const inEditor = /^\/flows\/\d+/.test(location.pathname)

  const isMobileNav = useMediaQuery('(max-width: 1023px)')
  const [drawerOpen, setDrawerOpen] = useState(false)
  /* 抽屉打开锁 body scroll；路由跳转自动收起 */
  useEffect(() => {
    if (!drawerOpen) return
    const prev = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = prev
    }
  }, [drawerOpen])
  useEffect(() => {
    setDrawerOpen(false)
  }, [location.pathname])


  /* H1：⌘/Ctrl+K 全局唤起命令面板（编辑器内 F2/Ctrl+F 节点搜索开启期间让位——与
     nodeSearchActive 让位约定一致，两键互斥不冲突；开启时再按 ⌘K 即关闭） */
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== 'k') return
      if (e.isComposing || e.repeat || nodeSearchActive.current) return
      e.preventDefault()
      setDrawerOpen(false)
      setPaletteOpen((v) => !v)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const sections = useMemo(
    () => navSections.filter((section) => !section.adminOnly || me?.is_admin),
    [me?.is_admin],
  )
  const paletteNavItems = useMemo<PaletteNavItem[]>(() => [
    ...sections.flatMap((section) => section.items),
    { to: '/settings', label: '设置', icon: <IconGear /> },
  ], [sections])
  const linkCls = ({ isActive }: { isActive: boolean }) =>
    `group relative shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-[6px] text-[13px] font-medium transition-[background-color,color] duration-150 ${
      isActive ? 'bg-(--accent-soft) text-(--text-info)' : 'text-(--text-2) hover:bg-(--bg3) hover:text-(--text)'
    }`

  const searchButton = (
    <button
      type="button"
      aria-label="搜索流程、页面和操作"
      title={`搜索流程、页面和操作（${searchShortcut}）`}
      aria-haspopup="dialog"
      aria-expanded={paletteOpen}
      onClick={() => setPaletteOpen(true)}
      className="inline-flex h-10 w-10 shrink-0 items-center justify-center gap-2 rounded-lg text-(--text-2) hover:bg-(--bg3) hover:text-(--text) lg:h-8 lg:w-8 min-[1460px]:w-auto min-[1460px]:border min-[1460px]:border-(--border) min-[1460px]:bg-(--bg0) min-[1460px]:px-2.5"
    >
      <IconBase className="h-4 w-4">
        <circle cx="10.5" cy="10.5" r="6.5" />
        <path d="m16 16 5 5" />
      </IconBase>
      <span className="hidden text-[13px] min-[1460px]:inline">搜索</span>
      <kbd aria-hidden className="hidden min-[1460px]:inline">{searchShortcut}</kbd>
    </button>
  )

  return (
    <div className="flex h-full flex-col">
      {/* 现代深色玻璃导航：毛玻璃 + 细边框，按 T1 令牌统一高度与间距 */}
      <header className="ds-glass relative z-20 flex h-[52px] shrink-0 items-center gap-1.5 border-b border-(--border) border-x-0 border-t-0 px-3 shadow-(--shadow-low) sm:px-4">
        {isMobileNav ? (
          /* 窄屏同样保留当前空间，编辑画布时不提供会刷新页面的空间切换。 */
          <>
            {!inEditor && (
              <button
                onClick={() => setDrawerOpen(true)}
                className="-ml-2 flex h-10 w-10 shrink-0 items-center justify-center rounded-lg text-(--text) transition-colors hover:bg-(--bg3)"
                aria-label="打开菜单"
                aria-expanded={drawerOpen}
                aria-controls="ds-nav-drawer"
              >
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden>
                  <line x1="4" y1="6" x2="20" y2="6" />
                  <line x1="4" y1="12" x2="20" y2="12" />
                  <line x1="4" y1="18" x2="20" y2="18" />
                </svg>
              </button>
            )}
            <div className={`flex min-w-0 flex-1 items-center gap-2 ${inEditor ? '' : '-ml-1'}`}>
              <Logo size={22} />
              <span className={`truncate text-[15px] font-bold tracking-wide text-(--text) ${inEditor ? '' : 'hidden min-[450px]:block'}`}>
                DataSail <span className="font-normal text-(--text-3)">数帆</span>
              </span>
            </div>
            <div className="ml-auto flex shrink-0 items-center gap-1">
              {searchButton}
              {!inEditor && <OrgSwitcher />}
              <NotificationCenter />
            </div>
          </>
        ) : (
          <>
        <div className="mr-3 flex shrink-0 items-center gap-2.5 xl:mr-5">
          <button
            disabled={inEditor}
            onClick={() => setDrawerOpen(true)}
            className="flex items-center gap-2.5 enabled:cursor-pointer"
            title={inEditor ? undefined : '展开导航侧栏'}
            aria-expanded={drawerOpen}
            aria-controls={inEditor ? undefined : 'ds-nav-drawer'}
          >
            <Logo size={22} />
            <span className="whitespace-nowrap text-[15px] font-bold tracking-wide text-(--text)">
              DataSail <span className="font-normal text-(--text-3)">数帆</span>
            </span>
          </button>
        </div>
        {!inEditor && (
          <nav aria-label="常用功能" className="ds-topnav @container flex h-full min-w-0 flex-1 items-center gap-1">
            {[...primaryNav, ...teamShortcuts].map((n) => (
              <NavLink key={n.to} to={n.to} className={(state) => `${linkCls(state)} ${n.visibility}`}>
                {n.icon}
                {n.label}
              </NavLink>
            ))}
            <button
              className="btn btn-ghost gap-1.5 text-[13px]"
              aria-expanded={drawerOpen}
              aria-controls="ds-nav-drawer"
              onClick={() => setDrawerOpen(true)}
            >
              全部导航
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden>
                <path d="m3 6 5 5 5-5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
            </button>
          </nav>
        )}
        <div className="ml-auto flex shrink-0 items-center gap-1 xl:gap-1.5">
          {!inEditor && location.pathname !== '/guide' && (
            <GuideLink topic={guideTopic(location.pathname)} className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-(--text-2) hover:bg-(--bg3) hover:text-(--text)">
              <IconBook />
            </GuideLink>
          )}
          {searchButton}
          {/* orgspace P3-F：组织切换器（个人空间/我的组织/新建；选中写 localStorage 并刷新数据） */}
          <OrgSwitcher />
          {/* F7 站内通知：铃铛 + 未读红点（编辑器内同样可见） */}
          <NotificationCenter />
          <NavLink to="/settings" className={(state) => `flex ${linkCls(state)}`} aria-label="设置" title="设置">
            <IconGear />
            <span className="hidden 2xl:inline">设置</span>
          </NavLink>
          <BackendStatus />
          <UserChip />
          <button onClick={logout} className="btn btn-ghost px-2.5" aria-label="退出登录" title="退出登录">
            <IconLogout />
          </button>
        </div>
          </>
        )}
      </header>
      {!inEditor && (
        <NavDrawer
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
          sections={sections}
          onSearch={() => {
            setDrawerOpen(false)
            setPaletteOpen(true)
          }}
          onLogout={logout}
        />
      )}
      {aboutOpen && <AboutDialog onClose={() => setAboutOpen(false)} />}
      {/* H1：全局 ⌘K 命令面板（登录态任意页面；编辑器内节点搜索开启期间不弹出） */}
      {paletteOpen && <CommandPalette navItems={paletteNavItems} onClose={() => setPaletteOpen(false)} />}
      <main className="min-h-0 flex-1 overflow-auto bg-(--bg0)">
        {/* 页面切换轻量 fade（T3 ds-fade-in，80ms；key=pathname 触发重播）+ W10 页内级错误边界：页面崩溃只替换内容区，顶栏导航保持可用（resetKey=pathname 导航即复位） */}
        <div key={location.pathname} className="ds-fade-in h-full" style={{ animationDuration: '80ms' }}>
          <ErrorBoundary resetKey={location.pathname} className="min-h-full justify-center">
            <Routes>
              <Route path="/" element={<Navigate to="/dashboard" replace />} />
              <Route path="/dashboard" element={<LazyRoute fallback={<CardListSkeleton />}><DashboardPage /></LazyRoute>} />
              <Route path="/flows" element={<LazyRoute fallback={<CardListSkeleton />}><FlowsPage /></LazyRoute>} />
              <Route
                path="/flows/:id"
                element={
                  /* 画布编辑器单独一层：编辑器崩溃不影响导航栏 */
                  <ErrorBoundary resetKey={location.pathname} className="min-h-full justify-center">
                    <LazyRoute fallback={<CanvasSkeleton />}><FlowEditorPage /></LazyRoute>
                  </ErrorBoundary>
                }
              />
            <Route path="/orgs" element={<LazyRoute fallback={<CardListSkeleton />}><OrgsPage /></LazyRoute>} />
            <Route path="/orgs/:id" element={<LazyRoute fallback={<TableSkeleton />}><OrgDetailPage /></LazyRoute>} />
            {/* X1：组织资源总览页（一页看全组织流程/数据源/表单/成员+最近改动流） */}
            <Route path="/org-overview" element={<LazyRoute fallback={<CardListSkeleton />}><OrgOverviewPage /></LazyRoute>} />
            <Route path="/datasources" element={<LazyRoute fallback={<CardListSkeleton />}><DataSourcesPage /></LazyRoute>} />
            <Route path="/files" element={<LazyRoute fallback={<CardListSkeleton />}><FilesPage /></LazyRoute>} />
            <Route path="/apikeys" element={<LazyRoute fallback={<TableSkeleton />}><ApiKeysPage /></LazyRoute>} />
            <Route path="/schedules" element={<LazyRoute fallback={<TableSkeleton />}><SchedulesPage /></LazyRoute>} />
            <Route path="/forms" element={<LazyRoute fallback={<TableSkeleton />}><FormsPage /></LazyRoute>} />
            <Route path="/forms/:id/edit" element={<LazyRoute fallback={<CanvasSkeleton />}><FormEditorPage /></LazyRoute>} />
            <Route path="/forms/:id/apikeys" element={<LazyRoute fallback={<TableSkeleton />}><FormApiKeysPage /></LazyRoute>} />
            <Route path="/forms/:id/webhooks" element={<LazyRoute fallback={<TableSkeleton />}><FormWebhookConfigPage /></LazyRoute>} />
            <Route path="/forms/:id/openapi" element={<LazyRoute fallback={<TableSkeleton />}><FormOpenApiPage /></LazyRoute>} />
            <Route path="/forms/:id/embed" element={<LazyRoute fallback={<CanvasSkeleton />}><FormEmbedPreviewPage /></LazyRoute>} />
            <Route path="/forms/:id/responses" element={<LazyRoute fallback={<TableSkeleton />}><FormResponsesPage /></LazyRoute>} />
            {/* P11-3: 表单使用统计 */}
            <Route path="/forms/:id/usage" element={<LazyRoute fallback={<TableSkeleton />}><FormUsagePage /></LazyRoute>} />
            <Route path="/forms/:id/archive" element={<LazyRoute fallback={<TableSkeleton />}><FormArchivePage /></LazyRoute>} />
            <Route path="/forms/:id/analytics" element={<LazyRoute fallback={<TableSkeleton />}><FormAnalyticsPage /></LazyRoute>} />
            <Route path="/forms/:id/audit-logs" element={<LazyRoute fallback={<TableSkeleton />}><FormAuditLogsPage /></LazyRoute>} />
            <Route path="/forms/external-mappings" element={<LazyRoute fallback={<TableSkeleton />}><FormExternalMappingsPage /></LazyRoute>} />
            <Route path="/forms/qrcode" element={<LazyRoute fallback={<CanvasSkeleton />}><FormQrCodePage /></LazyRoute>} />
            <Route path="/forms/:id/departments" element={<LazyRoute fallback={<TableSkeleton />}><DepartmentStatsPage /></LazyRoute>} />
            <Route path="/forms/:id/approval" element={<LazyRoute fallback={<CanvasSkeleton />}><FormApprovalConfigPage /></LazyRoute>} />
            <Route path="/templates-market" element={<LazyRoute fallback={<TableSkeleton />}><TemplateMarketPage /></LazyRoute>} />
            <Route path="/approvals" element={<LazyRoute fallback={<TableSkeleton />}><ApprovalQueuePage /></LazyRoute>} />
            <Route path="/monitor" element={<LazyRoute fallback={<CardListSkeleton />}><MonitorPage /></LazyRoute>} />
            {/* orgspace P3-I：组织改动记录时间线 */}
            <Route path="/org-changes" element={<LazyRoute fallback={<CardListSkeleton />}><OrgChangesPage /></LazyRoute>} />
            <Route path="/users" element={<LazyRoute fallback={<TableSkeleton />}><UsersPage /></LazyRoute>} />
            <Route path="/audit-logs" element={<LazyRoute fallback={<TableSkeleton />}><AuditLogsPage /></LazyRoute>} />
            <Route path="/sso-config" element={<LazyRoute fallback={<TableSkeleton />}><SSOConfigPage /></LazyRoute>} />
            <Route path="/settings" element={<LazyRoute fallback={<TableSkeleton />}><SettingsPage /></LazyRoute>} />
            <Route path="/guide" element={<GuidePage />} />
            <Route path="/docs" element={<LazyRoute fallback={<CardListSkeleton />}><DocsPage /></LazyRoute>} />
            <Route path="/iron-docs" element={<LazyRoute fallback={<CardListSkeleton />}><IronRulesPage /></LazyRoute>} />
            {/* 未知路径兜底：404 页（只匹配 Layout 内未命中路由，不影响现有路由） */}
            <Route path="*" element={<NotFoundPage />} />
            </Routes>
          </ErrorBoundary>
        </div>
      </main>
    </div>
  )
}

/** 路由树（在 HashRouter 内，可用 useLocation 驱动错误边界复位） */
function AppRoutes() {
  const location = useLocation()
  return (
    <>
      <ToastHost />
      {/* 页面级错误边界：任何页面崩溃都给出可恢复的兜底 UI，不再整页白屏 */}
      <ErrorBoundary resetKey={location.pathname} className="h-full justify-center">
        <Routes>
          <Route path="/login" element={<LazyRoute fallback={<CenteredSpinner />}><LoginPage /></LazyRoute>} />
          {/* 只读分享视图：公开路由（不要求登录），token 鉴权在后端 */}
          <Route path="/share/:token" element={<LazyRoute fallback={<CenteredSpinner />}><SharePage /></LazyRoute>} />
          {/* 表单填写页：公开路由（不要求登录），token 鉴权在后端 */}
          <Route path="/form/:token" element={<LazyRoute fallback={<CenteredSpinner />}><FormFillPage /></LazyRoute>} />
          {/* orgspace P3-H 邀请落地页：公开路由（不要求登录），未登录先跳登录携 return_to 回本页接受入组 */}
          <Route path="/invite/:token" element={<LazyRoute fallback={<CenteredSpinner />}><InviteAcceptPage /></LazyRoute>} />
          <Route
            path="/*"
            element={
              <RequireAuth>
                <Layout />
              </RequireAuth>
            }
          />
        </Routes>
      </ErrorBoundary>
    </>
  )
}

export default function App() {
  // 主题三档（H5）：启动应用时应用一次，并监听系统主题实时切换（跟随系统档）；
  // 跨标签页 storage 事件同步其它标签页的切换。持久化与写 DOM 都在 lib/theme。
  useEffect(() => {
    const apply = () => applyThemeAndNotify(getThemePref())
    const onStorage = (e: StorageEvent) => {
      if (e.key === null || e.key === THEME_KEY) apply()
    }
    apply()
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    mq.addEventListener('change', apply)
    window.addEventListener('storage', onStorage)
    return () => {
      mq.removeEventListener('change', apply)
      window.removeEventListener('storage', onStorage)
    }
  }, [])

  return (
    <HashRouter>
      <AppRoutes />
    </HashRouter>
  )
}
