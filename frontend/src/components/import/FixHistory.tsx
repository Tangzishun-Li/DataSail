import { useState } from 'react'
import { cellAddress } from '../../lib/cellAddress'
import type { ImportFix, PreparedFile } from '../../lib/fileImport'
import { cellKey, Icon } from './Parts'
import type { ReviewAction } from './review'

export function Pager({ total, offset, size, onChange }: {
  total: number
  offset: number
  size: number
  onChange: (offset: number) => void
}) {
  if (total <= size) return null
  return (
    <div className="flex flex-wrap items-center justify-end gap-2 border-t border-(--border) px-3 py-2">
      <span className="mr-auto tabular-nums text-(--text-2)">
        {offset + 1}–{Math.min(total, offset + size)} / {total.toLocaleString()}
      </span>
      <button type="button" className="btn" disabled={!offset} onClick={() => onChange(offset - size)}>上一页</button>
      <button type="button" className="btn" disabled={offset + size >= total} onClick={() => onChange(offset + size)}>下一页</button>
    </div>
  )
}

const size = 10

export default function FixHistory({ fixes, result, originals, canRestore, pending, onReview }: {
  fixes: ImportFix[]
  result: PreparedFile
  originals: Record<string, string>
  canRestore: boolean
  pending: boolean
  onReview: (action: ReviewAction) => void
}) {
  const [start, setStart] = useState(0)
  const [clearing, setClearing] = useState<ImportFix[]>()
  if (!fixes.length) return null
  const offset = Math.min(start, Math.floor((fixes.length - 1) / size) * size)
  return (
    <div className="rounded-xl border border-(--border)">
      <div className="flex flex-wrap items-center justify-end gap-2 bg-(--bg2) px-3 py-2">
        <span className="mr-auto flex items-center gap-1.5 font-medium text-(--text-ok)">
          <Icon name="check" />已修正 {fixes.length.toLocaleString()} 处
        </span>
        {canRestore && <button type="button" className="btn" disabled={pending} onClick={() => onReview({ kind: 'restore' })}>
          <Icon name="undo" size={14} />撤销批量
        </button>}
        {clearing === fixes && !pending ? <>
          <button type="button" className="btn" onClick={() => setClearing(undefined)}>取消</button>
          <button type="button" className="btn text-(--text-danger)" onClick={() => onReview({ kind: 'clear' })}>确认清除全部修正</button>
        </> : <button type="button" className="btn btn-ghost" disabled={pending} onClick={() => setClearing(fixes)}>清除修正</button>}
      </div>
      <details>
        <summary className="cursor-pointer px-3 py-2 font-medium">修正记录</summary>
        {fixes.slice(offset, offset + size).map(fix => {
          const key = cellKey(fix)
          const original = originals[key] ?? result.sample.find(r => r.row === fix.row)?.values[fix.index]
          return (
            <div key={key} className="flex flex-wrap items-center gap-3 border-t border-(--border-soft) px-3 py-2">
              <span className="max-w-[35%] truncate" title={result.headers[fix.index]}>
                <span className="mr-2 font-mono">{cellAddress(fix)}</span>{result.headers[fix.index]}
              </span>
              <span className="min-w-0 flex-1 truncate" title={fix.value}>
                {original != null && `${original || '空白'} → `}{fix.value}
              </span>
              <button type="button" className="btn btn-ghost" aria-label={`撤销 ${cellAddress(fix)} 的修正`}
                onClick={() => onReview({ kind: 'undo', key })}>撤销修正</button>
            </div>
          )
        })}
        <Pager total={fixes.length} offset={offset} size={size} onChange={setStart} />
      </details>
    </div>
  )
}
