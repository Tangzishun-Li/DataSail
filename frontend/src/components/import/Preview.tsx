import type { ImportConfig, PreparedFile } from '../../lib/fileImport'
import { cellKey, Icon, letter, SheetPreview } from './Parts'

export default function Preview({ config, result, edits, originals, onEdit, onUndo }: {
  config: ImportConfig
  result: PreparedFile
  edits: Record<string, string>
  originals: Record<string, string>
  onEdit: (key: string, value: string) => void
  onUndo: (key: string) => void
}) {
  const { mode, columns, fixes } = config.import_spec
  const { issues, issue_count, headers, preview } = result
  const mapped = new Map(columns.map((column, i) => [column.index, i]))
  const submitted = new Map(fixes.map(fix => [cellKey(fix), fix.value]))
  const invalid = new Set(issues.map(cellKey))
  const applied = fixes.filter(fix => !invalid.has(cellKey(fix)))
  return (
    <>
      {issue_count ? (
        <section className="overflow-hidden rounded-xl border border-(--border)">
          <div role="status" className="bg-(--warn-soft) px-4 py-3">
            <h3 className="text-[15px] font-semibold text-(--text-warn)">有 {issue_count} 处数据需要修正</h3>
            <p className="mt-1 text-xs leading-5 text-(--text-2)">
              位置对应原表。可以直接填入修正值，也可以返回调整字段映射。
              {issue_count > issues.length && `当前显示前 ${issues.length} 处，应用后继续处理剩余项。`}
            </p>
          </div>
          {issues.map(issue => {
            const key = cellKey(issue)
            const source = headers[issue.index] || `${letter(issue.index)} 列`
            const column = columns[mapped.get(issue.index)!]
            return (
              <div key={key} className="grid items-center gap-3 border-t border-(--border-soft) px-4 py-3 md:grid-cols-[1fr_1fr_1.1fr]">
                <div className="min-w-0">
                  <div className="flex items-center gap-2 font-medium">
                    <span className="rounded-md bg-(--bg2) px-2 py-1 font-mono text-xs">{letter(issue.index)}{issue.row}</span>
                    <span>第 {issue.row} 行</span>
                  </div>
                  <p className="mt-1 truncate text-xs text-(--text-2)">{source} → {column?.target}</p>
                </div>
                <div className="min-w-0">
                  <p className="break-words text-(--text-warn)">{issue.message}</p>
                  <p className="truncate text-xs text-(--text-2)" title={issue.value}>原值　{issue.value || '空白'}</p>
                </div>
                <div className="min-w-0">
                  <input className="input w-full" aria-label={`第 ${issue.row} 行 ${source}的修正值`}
                    value={edits[key] ?? submitted.get(key) ?? ''} maxLength={32767}
                    placeholder={column?.kind === 'number' ? '输入正确的数字' : '输入修正值'}
                    onChange={event => onEdit(key, event.target.value)} />
                  {edits[key] !== undefined && (
                    <div className="mt-1 flex items-center justify-between gap-2 text-xs text-(--text-2)">
                      尚未应用
                      <button type="button" className="text-(--text-info) hover:underline" onClick={() => onUndo(key)}
                        aria-label={`恢复 ${letter(issue.index)}${issue.row} 的原值`}>恢复原值</button>
                    </div>
                  )}
                </div>
              </div>
            )
          })}
        </section>
      ) : (
        <section>
          <div role="status" className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1">
            <h3 className="flex items-center gap-2 text-[15px] font-semibold">
              <span className="rounded-full bg-(--ok-soft) p-1 text-(--text-ok)"><Icon name="check" /></span>
              已整理 {result.total.toLocaleString()} 行 · {columns.length} 列
            </h3>
            <span className="text-xs text-(--text-2)">下方展示前 {preview.length} 行{mode === 'sales' && '，销售额将在画布中计算'}</span>
          </div>
          <SheetPreview label="映射后的数据" headers={columns.map(c => c.target)} sources={columns.map(c => c.index)} rows={preview}
            highlights={applied.map(fix => cellKey({ row: fix.row, index: mapped.get(fix.index)! }))} />
        </section>
      )}
      {!!applied.length && (
        <details className="rounded-xl bg-(--bg2) px-3 py-2">
          <summary className="cursor-pointer text-(--text-ok)">{issue_count > issues.length ? '已填写' : '已修正'} {applied.length} 个单元格，原文件保持不变</summary>
          {applied.map(fix => {
            const key = cellKey(fix)
            const original = originals[key] ?? result.sample.find(r => r.row === fix.row)?.values[fix.index]
            return (
              <div key={key} className="mt-2 flex flex-wrap items-center gap-2 border-t border-(--border) pt-2">
                <span className="text-(--text-2)">{letter(fix.index)}{fix.row} · {headers[fix.index]}</span>
                <span className="min-w-0 flex-1 break-words">{original != null && `${original || '空白'} → `}{fix.value}</span>
                <button className="btn btn-ghost" onClick={() => onUndo(key)}>撤销修正</button>
              </div>
            )
          })}
        </details>
      )}
    </>
  )
}
