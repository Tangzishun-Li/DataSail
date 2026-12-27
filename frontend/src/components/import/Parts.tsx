import type { ComponentProps } from 'react'
import { Select } from '../ui'
import type { ImportFix, PreparedFile } from '../../lib/fileImport'

const paths = {
  upload: 'M12 16V3m-5 5 5-5 5 5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4',
  table: 'M4 3h16a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM3 9h18M3 15h18M10 9v12',
  sales: 'M4 20h16M6 16v-4m6 4V4m6 12V8',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  check: 'm4 12 5 5L20 6',
  close: 'M6 6l12 12M6 18 18 6',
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

export function letter(index: number) {
  let s = ''
  for (let i = index + 1; i; i = Math.floor((i - 1) / 26)) s = String.fromCharCode(65 + (i - 1) % 26) + s
  return s
}

export function cellKey({ row, index }: Pick<ImportFix, 'row' | 'index'>) {
  return `${row}-${index}`
}

export function SheetPreview({ headers, rows, sources, highlights = [], label }: {
  headers: string[]
  rows: PreparedFile['preview']
  sources?: number[]
  highlights?: string[]
  label: string
}) {
  const marked = new Set(highlights)
  return (
    <div className="overflow-auto rounded-xl border border-(--border)" tabIndex={0} role="region" aria-label={label}>
      <table className="w-full text-left text-[13px] whitespace-nowrap tabular-nums">
        <thead className="bg-(--bg2) text-(--text-2)">
          <tr>
            <th scope="col" className="w-16 px-3 py-2 text-right text-xs font-normal">原行号</th>
            {headers.map((name, i) => (
              <th key={i} scope="col" className="max-w-56 truncate px-4 py-2 font-medium" title={name}>
                <span className="mr-2 font-mono text-[11px] font-normal text-(--text-3)">{letter(sources?.[i] ?? i)}</span>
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
                <td key={i} title={String(values[i] ?? '')}
                  className={`max-w-56 truncate px-4 py-1.5 ${marked.has(cellKey({ row, index: i })) ? 'bg-(--ok-soft) font-medium text-(--text-ok)' : ''}`}>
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
