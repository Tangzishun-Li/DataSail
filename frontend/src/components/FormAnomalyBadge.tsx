// Run65-P10-4: 异常回复检测徽章（行内 badge，hover/focus 展示 reasons tooltip）
import type { AnomalyItem } from '../api/client'

const METHOD_LABEL: Record<string, string> = {
  local: '规则',
  ai: 'AI',
}

export default function FormAnomalyBadge({ anomaly }: { anomaly: AnomalyItem }) {
  const tooltip = [
    ...anomaly.reasons,
    `检测方式：${anomaly.method.map((m) => METHOD_LABEL[m] || m).join(' + ')}`,
  ].join('\n')

  return (
    <span
      tabIndex={0}
      title={tooltip}
      className="inline-flex cursor-help items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-600 outline-none hover:bg-amber-100 focus-visible:ring-1 focus-visible:ring-amber-400 dark:bg-amber-900/20 dark:text-amber-400 dark:hover:bg-amber-900/30"
    >
      <svg className="h-3 w-3" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
        <path d="M6 1.5L11 10H1L6 1.5z" strokeLinejoin="round" />
        <path d="M6 4.8v2.2" strokeLinecap="round" />
        <circle cx="6" cy="8.7" r="0.55" fill="currentColor" stroke="none" />
      </svg>
      异常
    </span>
  )
}
