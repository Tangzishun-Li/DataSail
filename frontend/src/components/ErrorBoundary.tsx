import { Component } from 'react'
import type { ErrorInfo, ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import EmptyState from './EmptyState'

/**
 * 错误边界：捕获子树渲染/生命周期错误，避免组件崩溃导致整页白屏（React 默认行为）。
 *
 * - 兜底 UI 复用 EmptyState 风格：警示图标 + 「页面出现异常」+ 错误摘要
 *   （开发模式显示 message 便于定位，生产模式仅通用文案）+「刷新重试」+「返回流程列表」；
 * - 捕获后 console.error 留痕（含组件栈）；
 * - resetKey 变化时自动复位（传 location.pathname：导航离开崩溃页即恢复正常渲染）。
 *
 * 注意：事件处理器里的错误不会被边界捕获（React 语义），由调用方自行 try/catch。
 */
interface ErrorBoundaryProps {
  children: ReactNode
  /** 变化时自动复位错误状态（如 location.pathname），导航离开崩溃页后恢复渲染 */
  resetKey?: string
  /** 「返回」按钮目标路由，默认 /flows */
  backTo?: string
  /** 「返回」按钮文案，默认「返回流程列表」 */
  backLabel?: string
  /** 兜底卡片附加类名（如 h-full / min-h-full 撑满容器并垂直居中） */
  className?: string
}

interface ErrorBoundaryState {
  error: Error | null
  /** 最近一次生效的 resetKey，用于检测路由变化并复位 */
  lastResetKey?: string
}

function CrashIcon() {
  return (
    <svg width="40" height="40" viewBox="0 0 24 24" fill="none" className="text-[var(--warn)]" aria-hidden>
      <path d="M12 3.2 21.5 20H2.5L12 3.2Z" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
      <path d="M12 9.5v5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      <circle cx="12" cy="17" r="0.8" fill="currentColor" />
    </svg>
  )
}

/** 兜底操作按钮：需要 Router 上下文（useNavigate），类组件内用函数组件桥接 */
function FallbackActions({ backTo, backLabel }: { backTo: string; backLabel: string }) {
  const navigate = useNavigate()
  return (
    <>
      <button type="button" className="btn btn-primary" onClick={() => window.location.reload()}>
        刷新重试
      </button>
      <button type="button" className="btn" onClick={() => navigate(backTo)}>
        {backLabel}
      </button>
    </>
  )
}

export default class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null }

  static getDerivedStateFromError(error: Error): Partial<ErrorBoundaryState> {
    return { error }
  }

  /** resetKey 变化（路由切换）时自动复位，导航离开崩溃页即恢复正常渲染 */
  static getDerivedStateFromProps(props: ErrorBoundaryProps, state: ErrorBoundaryState): Partial<ErrorBoundaryState> | null {
    if (props.resetKey !== undefined && props.resetKey !== state.lastResetKey) {
      return { error: null, lastResetKey: props.resetKey }
    }
    return null
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // 留痕：崩溃信息 + 组件栈进 console，便于定位问题
    console.error('[ErrorBoundary] 组件渲染异常:', error, info.componentStack ?? '')
  }

  render() {
    const { children, backTo = '/flows', backLabel = '返回流程列表', className } = this.props
    if (!this.state.error) return children

    const err = this.state.error
    const detail =
      import.meta.env.DEV && err.message
        ? err.message
        : '页面渲染时出现异常。可先刷新重试；若问题持续，请返回流程列表后重新进入。'

    return (
      <EmptyState
        icon={<CrashIcon />}
        title="页面出现异常"
        description={detail}
        action={<FallbackActions backTo={backTo} backLabel={backLabel} />}
        className={className}
      />
    )
  }
}
