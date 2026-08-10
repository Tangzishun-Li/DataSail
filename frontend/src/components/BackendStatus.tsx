import { useEffect, useState, type CSSProperties } from 'react'
import { getApiBase } from '../api/client'

/* 后端连接状态指示器（桌面端尤其有用：一眼看出后端是否在跑） */
export default function BackendStatus() {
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
      ? { bg: '#22c55e', glow: 'rgba(34,197,94,0.4)', text: '服务正常', cls: 'text-[var(--text-ok)]' }
      : state === 'down'
        ? { bg: '#ef4444', glow: 'rgba(239,68,68,0.4)', text: '后端未连接', cls: 'text-[var(--text-danger)]' }
        : { bg: '#f59e0b', glow: 'rgba(245,158,11,0.4)', text: '检测中…', cls: 'text-[var(--text-warn)]' }

  return (
    <div
      className="flex items-center gap-2 rounded-full border border-(--border-soft) bg-(--bg2)/80 px-3 py-[5px]"
      title={`后端地址：${getApiBase() || '(同源)'}`}
    >
      {/* ds-pulse-dot 呼吸点：背景与光晕色随状态覆盖 */}
      <span
        className="ds-pulse-dot h-2 w-2 shrink-0"
        style={{ background: cfg.bg, '--accent-glow': cfg.glow } as CSSProperties}
      />
      <span className={`text-[11px] leading-none ${cfg.cls}`}>{cfg.text}</span>
    </div>
  )
}
