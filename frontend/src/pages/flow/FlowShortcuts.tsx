import { Link } from 'react-router-dom'
import type { Flow } from '../../types'

type FlowSummary = Pick<Flow, 'id' | 'name' | 'archived' | 'deleted_at' | 'can_reuse_file' | 'starred'>
export type FlowScope = 'all' | 'reusable' | 'starred'

// 列表响应已包含复用资格。旧服务没返回标记时仍可打开编辑器。
export function canReuseFile(flow: FlowSummary) {
  return !flow.archived && !flow.deleted_at && flow.can_reuse_file === true
}

export function inFlowScope(flow: FlowSummary, scope: FlowScope) {
  if (scope === 'reusable') return canReuseFile(flow)
  return scope !== 'starred' || flow.starred
}

export function FlowScopeSwitch({ flows, scope, onChange, firstLabel }: {
  flows: FlowSummary[]
  scope: FlowScope
  onChange: (scope: FlowScope) => void
  firstLabel: string
}) {
  const options = [
    ['all', firstLabel, undefined],
    ['reusable', '可换表', flows.filter(canReuseFile).length],
    ['starred', '已星标', flows.filter((f) => f.starred).length],
  ] as const
  return (
    <div role="group" aria-label="快速查找流程" className="flex flex-wrap items-center gap-x-4 gap-y-1">
      {options.map(([value, label, count]) => (
        <button
          key={value}
          type="button"
          aria-pressed={scope === value}
          onClick={() => onChange(value)}
          className={`flex min-h-9 items-center gap-1.5 border-b-2 text-[13px] transition-colors ${scope === value
            ? 'border-(--accent) font-semibold text-(--text)'
            : 'border-transparent text-(--text-2) hover:text-(--text)'}`}
        >
          {label}
          {count != null && <span className="text-[11px] text-(--text-3) tabular-nums">{count}</span>}
        </button>
      ))}
    </div>
  )
}

export function FlowActions({ flow, mobile = false }: { flow: FlowSummary; mobile?: boolean }) {
  const openLabel = mobile || flow.archived ? '查看流程' : '继续编辑'
  return (
    <div className="flex shrink-0 items-center gap-1.5 whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
      <Link
        to={`/flows/${flow.id}`}
        data-testid={`flow-open-${flow.id}`}
        aria-label={`${openLabel} · ${flow.name}`}
        className="btn px-2.5! py-1! text-xs! max-md:min-h-10"
      >
        {openLabel}
      </Link>
      {canReuseFile(flow) && (
        <Link
          to={`/flows/${flow.id}?reuse=file`}
          aria-label={`换表复用 · ${flow.name}`}
          title="选择新的 Excel 或 CSV，沿用现有处理步骤"
          className="btn border-transparent! bg-(--accent-soft)! px-2.5! py-1! text-xs! text-(--text-info)! hover:border-(--accent)! max-md:min-h-10"
        >
          换表复用
        </Link>
      )}
    </div>
  )
}
