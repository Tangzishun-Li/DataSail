import { useEffect, useRef, type ComponentProps } from 'react'
import { Select } from '../ui'
import { columnLetter } from '../../lib/cellAddress'
import type { ImportFix, PreparedFile } from '../../lib/fileImport'

export { columnLetter as letter }

const paths = {
  upload: 'M12 16V3m-5 5 5-5 5 5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4',
  table: 'M4 3h16a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM3 9h18M3 15h18M10 9v12',
  sales: 'M4 20h16M6 16v-4m6 4V4m6 12V8',
  inventory: 'm12 2 9 5v10l-9 5-9-5V7l9-5ZM3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  check: 'm4 12 5 5L20 6',
  close: 'M6 6l12 12M6 18 18 6',
  download: 'M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4',
  edit: 'M4 5h7M4 11h5M4 17h3M11 20l1-4L20 8l3 3-8 8-4 1ZM18 10l3 3',
  undo: 'M4 10h10a6 6 0 1 1 0 12h-4M9 5l-5 5 5 5',
  filter: 'M3 5h18l-7 8v6l-4 2v-8L3 5Z',
}

export function Icon({ name, size = 16 }: { name: keyof typeof paths; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden className="shrink-0">
      <path d={paths[name]} />
    </svg>
  )
}

// Keep the shared Select's menu within reach when the field is near the bottom of the dialog.
export function Choice({ label, ...props }: ComponentProps<typeof Select> & { label: string }) {
  return (
    <div className="min-w-0" role="group" aria-label={label} onClick={(event) => {
      const group = event.currentTarget
      requestAnimationFrame(() => group.querySelector('.ds-pop')?.scrollIntoView({ block: 'nearest' }))
    }}>
      <Select {...props} />
    </div>
  )
}

export function cellKey({ row, index }: Pick<ImportFix, 'row' | 'index'>) {
  return `${row}-${index}`
}

export function SheetPreview({ headers, rows, sources, highlights = [], label, focusIndex, computed = false }: {
  headers: string[]
  rows: PreparedFile['preview']
  sources?: number[]
  highlights?: string[]
  focusIndex?: number
  computed?: boolean
  label: string
}) {
  const marked = new Set(highlights)
  const region = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const area = region.current
    const cell = area?.querySelector('[aria-current="true"]')
    if (focusIndex == null || !area || !cell) return
    const box = cell.getBoundingClientRect()
    area.scrollLeft += box.left - area.getBoundingClientRect().left - (area.clientWidth - box.width) / 2
  }, [focusIndex])
  return (
    <div ref={region} className="overflow-auto rounded-xl border border-(--border)" tabIndex={0} role="region" aria-label={label}>
      <table className="w-full text-left text-[13px] whitespace-nowrap tabular-nums">
        <thead className="bg-(--bg2) text-(--text-2)">
          <tr>
            <th scope="col" className="w-16 px-3 py-2 text-right text-xs font-normal">原行号</th>
            {headers.map((name, i) => (
              <th key={i} scope="col" className="max-w-56 truncate px-4 py-2 font-medium" title={name}>
                {!computed && <span className="mr-2 font-mono font-normal text-(--text-2)">{columnLetter(sources?.[i] ?? i)}</span>}
                {name || '无列名'}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map(({ row, values }) => (
            <tr key={row} className="border-t border-(--border-soft) hover:bg-(--bg2)">
              <th scope="row" className="border-r border-(--border-soft) px-3 py-1.5 text-right text-xs font-normal text-(--text-2)">{row}</th>
              {headers.map((_, i) => (
                <td key={i} title={String(values[i] ?? '')} aria-current={focusIndex === i || undefined}
                  className={`max-w-56 truncate px-4 py-1.5 ${computed && i === headers.length - 1 ? 'font-semibold text-(--text-info)' : focusIndex === i
                    ? 'bg-(--accent-soft) font-semibold text-(--text-info) ring-2 ring-inset ring-(--accent)'
                    : marked.has(cellKey({ row, index: i })) ? 'bg-(--ok-soft) font-medium text-(--text-ok)' : ''}`}>
                  {values[i] == null || values[i] === '' ? <span className="text-(--text-3)">—</span> : String(values[i])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
