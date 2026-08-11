import { useNavigate } from 'react-router-dom'
import EmptyState from './EmptyState'

/**
 * 404 兜底页：未知路径（手输错、旧书签、分享链接损坏）进入 Layout 后主区不再空白，
 * 给出「页面不存在」提示 + 返回工作台入口。
 *
 * - 复用 EmptyState 虚线卡片视觉（与 ErrorBoundary 兜底 UI 同系，参照 DashboardPage 空态）；
 * - 只替换主区内容，顶栏导航保持可用；
 * - 分享链接失效场景由 SharePage 自行处理 token 校验，本页不涉及。
 */

/** 404 图标：指南针（lucide 风格线条图标，随 currentColor 变色） */
function NotFoundIcon() {
  return (
    <svg width="40" height="40" viewBox="0 0 24 24" fill="none" className="text-[var(--text-3)]" aria-hidden>
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="1.6" />
      <path d="m15.5 8.5-2 5-5 2 2-5 5-2Z" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
    </svg>
  )
}

export default function NotFoundPage() {
  const navigate = useNavigate()
  return (
    <EmptyState
      className="min-h-full justify-center"
      icon={<NotFoundIcon />}
      title="404 · 页面不存在"
      description="地址可能有误，或分享链接已失效"
      action={
        <button
          type="button"
          className="btn btn-primary"
          data-testid="btn-back-dashboard"
          onClick={() => navigate('/dashboard')}
        >
          返回工作台
        </button>
      }
    />
  )
}
