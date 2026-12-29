import { useEffect, useRef } from 'react'
import { cellAddress, columnLetter } from '../../lib/cellAddress'
import type { BatchRequest, ImportColumn, IssueFilter, IssueGroup } from '../../lib/fileImport'
import { Choice, Icon } from './Parts'
import { fieldName, issueName, type BatchDraft } from './review'

type ScopeProps = {
  columns: ImportColumn[]
  groups: IssueGroup[]
  filter: IssueFilter
  singleColumn?: boolean
  onChange: (filter: IssueFilter) => void
}

export function IssueScope({ columns, groups, filter, singleColumn, onChange }: ScopeProps) {
  const fieldCounts = new Map<number, number>()
  const typeCounts = new Map<string, number>()
  const types: Record<string, string> = { all: '全部问题' }
  const fields: Record<string, string> = { '-1': '全部字段' }
  for (const group of groups) {
    fieldCounts.set(group.index, (fieldCounts.get(group.index) ?? 0) + group.count)
    if (filter.index !== undefined && group.index !== filter.index) continue
    typeCounts.set(group.code, (typeCounts.get(group.code) ?? 0) + group.count)
    types[group.code] = `${issueName(group.code, group.message)} · ${typeCounts.get(group.code)!.toLocaleString()}`
  }
  const indices = columns.map(c => c.index).filter(index => fieldCounts.has(index))
  for (const index of indices) {
    fields[index] = `${columnLetter(index)}  ${fieldName(columns, { index })} · ${fieldCounts.get(index)!.toLocaleString()}`
  }
  return (
    <>
      <div className="min-w-0 space-y-1.5">
        {singleColumn && <span className="font-medium">字段</span>}
        <Choice label="字段" options={singleColumn ? indices : [-1, ...indices]} value={filter.index ?? -1}
          optionLabels={fields} onChange={(index: number) => {
            const code = index === -1 || groups.some(g => g.index === index && g.code === filter.code) ? filter.code : undefined
            onChange({ index: index === -1 ? undefined : index, code, value: singleColumn ? filter.value : undefined })
          }} />
      </div>
      <div className="min-w-0 space-y-1.5">
        {singleColumn && <span className="font-medium">问题类型</span>}
        <Choice label="问题类型" options={Object.keys(types)} value={filter.code ?? 'all'} searchable={false}
          optionLabels={types} onChange={(code: string) => onChange({
            index: filter.index, code: code === 'all' ? undefined : code, value: singleColumn ? filter.value : undefined,
          })} />
      </div>
    </>
  )
}

export default function BatchEditor({ columns, groups, batch, onChange }: {
  columns: ImportColumn[]
  groups: IssueGroup[]
  batch: BatchDraft
  onChange: (request: BatchRequest) => void
}) {
  const { rule, preview, remaining } = batch
  const { index, replacement } = rule
  const numeric = columns.find(column => column.index === index)?.kind === 'number'
  const sample = useRef<HTMLDivElement>(null)
  useEffect(() => { sample.current?.scrollIntoView({ block: 'nearest' }) }, [preview])
  return (
    <section aria-label="批量修正" className="space-y-4">
      <h3 className="flex items-center gap-2 text-[15px] font-semibold">
        <Icon name="edit" size={18} />批量修正
      </h3>
      <div className="grid gap-3 rounded-xl border border-(--border) bg-(--bg2) p-4 sm:grid-cols-2">
        <IssueScope {...{ columns, groups }} filter={rule} singleColumn
          onChange={scope => onChange({ ...scope, index: scope.index ?? index, replacement })} />
        <div className="min-w-0 space-y-1.5">
          <label className="flex cursor-pointer items-center gap-2 font-medium">
            <input type="checkbox" className="accent-(--accent)" checked={rule.value !== undefined}
              onChange={event => onChange({ ...rule, value: event.target.checked ? '' : undefined })} />
            指定原值
          </label>
          <input className="input w-full" aria-label="指定原值" disabled={rule.value === undefined}
            placeholder={rule.value === undefined ? '不限原值' : '空白'} value={rule.value ?? ''}
            onChange={event => onChange({ ...rule, value: event.target.value })} />
        </div>
        <label className="min-w-0 space-y-1.5 font-medium">
          <span className="block">修正为</span>
          <input className="input w-full font-normal" value={replacement} maxLength={32767}
            aria-label="修正为" placeholder={numeric ? '输入数字' : '输入修正值'}
            onChange={event => onChange({ ...rule, replacement: event.target.value })} />
        </label>
      </div>
      {preview && (preview.count === 0
        ? <p role="status" className="rounded-xl bg-(--warn-soft) px-4 py-3 text-(--text-warn)">没有符合条件的问题</p>
        : <div ref={sample} className="overflow-hidden rounded-xl border border-(--border)">
          <div role="status" className="flex flex-wrap items-center justify-between gap-2 bg-(--accent-soft) px-4 py-3">
            <strong className="text-[15px] text-(--text-info)">将修正 {preview.count.toLocaleString()} 处</strong>
            <span>预览 {preview.sample.length} 处 · 剩余 {remaining?.toLocaleString()} 处问题</span>
          </div>
          <table aria-label="修正样本" className="w-full table-fixed text-left tabular-nums">
            <thead className="text-(--text-2)">
              <tr>
                <th className="w-[26%] px-3 py-2 font-medium">原表位置</th>
                <th className="px-3 py-2 font-medium">修正前</th>
                <th className="px-3 py-2 font-medium">修正后</th>
              </tr>
            </thead>
            <tbody>
              {preview.sample.map(cell => (
                <tr key={cell.row} className="border-t border-(--border-soft)">
                  <th scope="row" className="px-3 py-2 font-mono font-medium break-all">{cellAddress(cell)}</th>
                  <td className="px-3 py-2 break-all whitespace-pre-wrap">
                    <div className="max-h-24 overflow-auto">{cell.current || '空白'}</div>
                  </td>
                  <td className="bg-(--ok-soft) px-3 py-2 break-all whitespace-pre-wrap text-(--text-ok)">
                    <div className="max-h-24 overflow-auto">{preview.replacement}</div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>)}
    </section>
  )
}
