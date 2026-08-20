// Run65-P9-4: 审批状态徽章
import type { ApprovalDetailItem } from '../types'

const STATUS_CONFIG: Record<string, { label: string; color: string; bg: string }> = {
  pending: { label: '待审批', color: 'text-amber-600', bg: 'bg-amber-50 dark:bg-amber-900/20 dark:text-amber-400' },
  approved: { label: '已通过', color: 'text-emerald-600', bg: 'bg-emerald-50 dark:bg-emerald-900/20 dark:text-emerald-400' },
  rejected: { label: '已驳回', color: 'text-red-600', bg: 'bg-red-50 dark:bg-red-900/20 dark:text-red-400' },
  cancelled: { label: '已取消', color: 'text-gray-500', bg: 'bg-gray-100 dark:bg-gray-800 dark:text-gray-400' },
}

export default function ApprovalStatusBadge({
  status,
  detail,
}: {
  status: string
  detail?: ApprovalDetailItem | null
}) {
  const cfg = STATUS_CONFIG[status] || STATUS_CONFIG.pending

  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${cfg.bg} ${cfg.color}`}
      title={detail ? `审批链: ${detail.chain_name} | 当前步骤: ${detail.current_step}` : undefined}
    >
      {status === 'pending' && (
        <span className="inline-block h-1.5 w-1.5 rounded-full bg-amber-500 animate-pulse" />
      )}
      {status === 'approved' && (
        <svg className="h-3 w-3" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5">
          <path d="M2.5 6.5l2.5 2.5 4.5-5" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      )}
      {status === 'rejected' && (
        <svg className="h-3 w-3" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5">
          <path d="M3 3l6 6M9 3l-6 6" strokeLinecap="round" />
        </svg>
      )}
      {cfg.label}
      {detail && detail.status === 'pending' && (
        <span className="text-[10px] opacity-70">
          ({detail.current_step}/{detail.steps?.length || '?'}步)
        </span>
      )}
    </span>
  )
}
