// 全局 Toast 宿主：右下角浮动提示（成功 / 失败 / 信息三态），3s 自动消失，可手动关闭。
// 毛玻璃深色风格与 ui.tsx 一致；fixed 定位不占文档流，不会引起页面布局跳动。
// 触发方式见 lib/toast.ts（toast.success / toast.error / toast.info）。
//
// 组件树根部挂载一次 <ToastHost />（App.tsx 已挂载），监听 'datasail:toast' 事件并渲染。
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { TOAST_DEFAULT_DURATION, TOAST_EVENT } from '../lib/toast'
import type { ToastDetail, ToastType } from '../lib/toast'

interface ToastMsg {
  id: number
  type: ToastType
  text: string
  duration: number
}

const MAX_VISIBLE = 5
let nextId = 1

/* ---------- 三态图标（15px stroke 风格，与全站图标一致） ---------- */
const ICONS: Record<ToastType, ReactNode> = {
  success: (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" className="shrink-0 text-[var(--text-ok)]">
      <circle cx="8" cy="8" r="6.5" stroke="currentColor" strokeWidth="1.4" />
      <path d="M5.2 8.2l1.9 1.9 3.7-3.9" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  error: (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" className="shrink-0 text-[var(--text-danger)]">
      <circle cx="8" cy="8" r="6.5" stroke="currentColor" strokeWidth="1.4" />
      <path d="M6 6l4 4M10 6l-4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  ),
  info: (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" className="shrink-0 text-[var(--accent-hover)]">
      <circle cx="8" cy="8" r="6.5" stroke="currentColor" strokeWidth="1.4" />
      <path d="M8 7.2v3.4M8 4.8v.1" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  ),
}

const BORDER: Record<ToastType, string> = {
  success: 'border-[var(--ok)]/40',
  error: 'border-[var(--danger)]/40',
  info: 'border-[var(--accent)]/40',
}

function ToastCard({ item, onDone }: { item: ToastMsg; onDone: () => void }) {
  useEffect(() => {
    const t = setTimeout(onDone, item.duration)
    return () => clearTimeout(t)
  }, [item.id, item.duration, onDone])

  return (
    <div
      role="status"
      className={`ds-toast-in pointer-events-auto flex w-full items-start gap-2.5 rounded-lg border ${BORDER[item.type]} bg-[var(--bg1)]/95 px-3.5 py-2.5 shadow-[0_16px_48px_rgba(0,0,0,.6),0_2px_8px_rgba(0,0,0,.4)] backdrop-blur-md`}
    >
      <span className="mt-0.5">{ICONS[item.type]}</span>
      <span className="min-w-0 flex-1 break-words text-[13px] leading-snug text-[var(--text)]">{item.text}</span>
      <button
        onClick={onDone}
        className="shrink-0 rounded p-0.5 text-[var(--text-3)] transition-colors hover:text-[var(--text)]"
        title="关闭"
        aria-label="关闭提示"
      >
        <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
          <path d="M2 2l6 6M8 2l-6 6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
      </button>
    </div>
  )
}

/** 全局 Toast 宿主：fixed 右下角、不占文档流；在 App 根部挂载一次。 */
export function ToastHost() {
  const [items, setItems] = useState<ToastMsg[]>([])

  useEffect(() => {
    const onToast = (e: Event) => {
      const d = (e as CustomEvent<ToastDetail>).detail
      if (!d || typeof d.text !== 'string') return
      const type: ToastType = d.type === 'error' || d.type === 'info' ? d.type : 'success'
      const duration = typeof d.duration === 'number' && d.duration > 0 ? d.duration : TOAST_DEFAULT_DURATION
      setItems((prev) => [...prev.slice(-(MAX_VISIBLE - 1)), { id: nextId++, type, text: d.text, duration }])
    }
    window.addEventListener(TOAST_EVENT, onToast)
    return () => window.removeEventListener(TOAST_EVENT, onToast)
  }, [])

  const dismiss = (id: number) => setItems((prev) => prev.filter((t) => t.id !== id))

  if (items.length === 0) return null
  return (
    <div className="pointer-events-none fixed bottom-4 right-4 z-[100] flex w-[320px] max-w-[calc(100vw-2rem)] flex-col gap-2">
      {items.map((t) => (
        <ToastCard key={t.id} item={t} onDone={() => dismiss(t.id)} />
      ))}
    </div>
  )
}
