/**
 * 表头排序按钮（Run20-F 起 MonitorPage 使用，Run31-C 抽为共用组件——
 * MonitorPage 运行表格与 RunHistoryDrawer 共用）。
 *
 * 交互：点击切换 asc/desc，同列再点反转，点其它列换列；当前排序列显示 ▲/▼
 * （aria-label 供冒烟断言，如「按耗时排序」「排序指示：按耗时降序」）。
 */
export type SortDir = 'asc' | 'desc'

export function SortHeader<C extends string>({
  col,
  label,
  sortKey,
  sortDir,
  onToggle,
  className,
  alignRight,
  testId,
}: {
  col: C
  label: string
  sortKey: C
  sortDir: SortDir
  onToggle: (c: C) => void
  className?: string
  /** 数值列与右对齐单元格对齐（.tbl th 的 text-align:left 优先级高于工具类，用 w-full+justify-end 实现） */
  alignRight?: boolean
  /** E2E 锚点（如 run31c-sort-duration） */
  testId?: string
}) {
  const active = sortKey === col
  const dirLabel = sortDir === 'asc' ? '升序' : '降序'
  return (
    <th className={className}>
      <button
        type="button"
        onClick={() => onToggle(col)}
        aria-label={`按${label}排序${active ? `，当前${dirLabel}` : ''}`}
        title={`按${label}排序${active ? `（当前${dirLabel}，再次点击反转）` : ''}`}
        data-testid={testId}
        className={`inline-flex cursor-pointer select-none items-center gap-1 font-medium uppercase tracking-wider transition-colors ${
          alignRight ? 'w-full justify-end' : ''
        } ${active ? 'text-[var(--text-2)]' : 'hover:text-[var(--text-2)]'}`}
      >
        {label}
        {active && (
          <span
            aria-label={`排序指示：按${label}${dirLabel}`}
            className="text-[9px] leading-none text-[var(--accent)]"
          >
            {sortDir === 'asc' ? '▲' : '▼'}
          </span>
        )}
      </button>
    </th>
  )
}
