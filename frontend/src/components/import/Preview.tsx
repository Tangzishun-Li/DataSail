import { useEffect, useMemo, useRef } from 'react'
import { cellAddress, columnLetter } from '../../lib/cellAddress'
import type { BatchRequest, ImportConfig, ImportIssue, IssueFilter, PreparedFile } from '../../lib/fileImport'
import { IssueScope } from './BatchEditor'
import FixHistory, { Pager } from './FixHistory'
import { cellKey, Icon, SheetPreview } from './Parts'
import { fieldName, firstPage, invalidKeys, issueName, issuePageSize, type IssuePage, type ReviewAction } from './review'

interface Props {
  config: ImportConfig
  result: PreparedFile
  edits: Record<string, string>
  originals: Record<string, string>
  page: IssuePage
  canRestore: boolean
  onEdit: (key: string, value?: string) => void
  onReset: () => void
  onReview: (action: ReviewAction) => void
  onBatch: (rule: BatchRequest) => void
  onDownload: () => void
}

export default function Preview({
  config, result, edits, originals, page, canRestore, onEdit, onReset, onReview, onBatch, onDownload,
}: Props) {
  const { columns, fixes } = config.import_spec
  const { issues, issue_count, issue_groups, headers, preview, inventory, focus } = result
  const { filter, offset } = page
  const filtered = filter.index !== undefined || !!filter.code || filter.value !== undefined
  const count = result.issue_filtered ?? issue_count
  const pending = Object.keys(edits).length
  const focusInput = useRef<HTMLInputElement>(null)
  useEffect(() => { focusInput.current?.focus({ preventScroll: true }) }, [])
  const { applied, invalid, highlights } = useMemo(() => {
    const invalid = invalidKeys(result)
    const applied = fixes.filter(fix => !invalid.has(cellKey(fix)))
    const mapped = new Map(columns.map((column, i) => [column.index, i]))
    const rows = new Set(preview.map(row => row.row))
    const highlights = applied.filter(fix => rows.has(fix.row))
      .map(fix => cellKey({ row: fix.row, index: mapped.get(fix.index)! }))
    return { applied, invalid, highlights }
  }, [columns, fixes, preview, result])

  function changePage(next: IssueFilter, start = 0) {
    onReview({ kind: 'page', page: { filter: next, offset: start } })
  }

  function openBatch() {
    const first = issues[0]
    if (!first || pending) return
    onBatch({ index: first.index, code: first.code, value: filter.value, replacement: '' })
  }

  function renderCell(issue: ImportIssue, selected = false) {
    const key = cellKey(issue)
    const source = headers[issue.index] || `${columnLetter(issue.index)} 列`
    const column = columns.find(item => item.index === issue.index)
    const corrected = issue.current !== undefined && issue.current !== issue.value
    const invalidFix = invalid.has(key)
    const hasEdit = edits[key] !== undefined
    const sourceValue = issue.value || '空白'
    const canFilter = !selected && !!issue_groups && filter.value === undefined
    return (
      <div key={key} className={`grid items-center gap-x-3 gap-y-2 px-4 py-3 md:grid-cols-[1.25fr_1fr_.7fr_1.3fr] ${
        selected ? 'rounded-xl border border-(--accent) bg-(--accent-soft)' : 'border-t border-(--border-soft) hover:bg-(--bg2)'
      }`}>
        <div className="flex min-w-0 items-center gap-2">
          <span className={`rounded-md px-2 py-1 font-mono font-medium ${selected ? 'bg-(--accent-active) text-white' : 'bg-(--bg3)'}`}>
            {cellAddress(issue)}
          </span>
          <span className="truncate font-medium" title={fieldName(columns, issue)}>{fieldName(columns, issue)}</span>
        </div>
        <div className="min-w-0">
          {canFilter ? (
            <button type="button" title={`按原值筛选 · ${sourceValue}`} className="flex max-w-full items-center gap-1 hover:text-(--text-info)"
              aria-label={`按 ${cellAddress(issue)} 的原值筛选`} onClick={() => changePage({ ...filter, index: issue.index, value: issue.value })}>
              <span className="text-(--text-2) md:hidden">原值</span>
              <span className="truncate whitespace-pre">{sourceValue}</span>
              <Icon name="filter" size={14} />
            </button>
          ) : <div title={sourceValue} className={selected ? 'max-h-24 overflow-auto break-all whitespace-pre-wrap' : 'truncate'}>
            <span className={`mr-2 text-(--text-2) ${selected ? '' : 'md:hidden'}`}>原值</span>{sourceValue}
          </div>}
          {corrected && <div title={issue.current} className="truncate">
            <span className="mr-2 text-(--text-2)">当前</span>{issue.current}
          </div>}
        </div>
        <div title={issue.message} className={issue.message ? 'text-(--text-warn)' : 'text-(--text-ok)'}>
          {issue.message ? issueName(issue.code, issue.message) : corrected ? '已修正' : `第 ${issue.row} 行`}
        </div>
        <div className="flex min-w-0 items-center gap-1">
          <input ref={selected ? focusInput : undefined} className="input min-w-0 flex-1" aria-label={`第 ${issue.row} 行 ${source}的修正值`}
            value={edits[key] ?? (invalidFix ? issue.current ?? '' : '')} maxLength={32767} placeholder={column?.kind === 'number' ? '输入数字' : '输入修正值'}
            onChange={event => onEdit(key, event.target.value || (invalidFix ? '' : undefined))} />
          {(hasEdit || invalidFix) && <button type="button" className="btn btn-ghost shrink-0 p-1.5"
            title={hasEdit ? '撤销输入' : '恢复原值'} aria-label={`恢复 ${cellAddress(issue)} 的原值`}
            onClick={() => hasEdit ? onEdit(key) : onReview({ kind: 'undo', key })}>
            <Icon name="undo" />
          </button>}
        </div>
      </div>
    )
  }

  const list = focus ? issues.filter(issue => cellKey(issue) !== cellKey(focus)) : issues
  const context = result.focus_context
  const sample = (
    <SheetPreview label="映射后的数据" headers={columns.map(c => c.target)} sources={columns.map(c => c.index)}
      rows={preview} highlights={highlights} />
  )
  return (
    <>
      {focus && !!context?.length && (
        <SheetPreview label={`原表第 ${focus.row} 行`} headers={context.map(c => headers[c.index])}
          sources={context.map(c => c.index)} focusIndex={context.findIndex(c => c.index === focus.index)}
          rows={[{ row: focus.row, values: context.map(c => c.value) }]} />
      )}
      {focus && renderCell(focus, true)}
      {!!pending && <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-(--accent-soft) px-3 py-2">
        <span role="status" className="font-medium text-(--text-info)">{pending} 处输入待应用</span>
        <button type="button" className="btn btn-ghost" onClick={onReset}>撤销输入</button>
      </div>}
      <FixHistory fixes={applied} result={result} originals={originals} canRestore={canRestore} pending={!!pending} onReview={onReview} />
      {issue_count ? (
        <section className="rounded-xl border border-(--border)">
          <div className="flex flex-wrap items-center gap-2 rounded-t-xl bg-(--warn-soft) px-4 py-3">
            <h3 className="mr-auto text-[15px] font-semibold text-(--text-warn)" role="status">
              {filtered ? `已筛选 ${count.toLocaleString()} / ${issue_count.toLocaleString()} 处问题` : `有 ${issue_count.toLocaleString()} 处数据需要修正`}
            </h3>
            {!!issue_groups && <>
              <button type="button" className="btn" onClick={onDownload} disabled={!count || !!pending}>
                <Icon name="download" size={15} />{filtered ? '下载筛选结果' : '下载问题清单'}
              </button>
              <button type="button" className="btn btn-primary" disabled={!issues.length || !!pending} onClick={openBatch}>
                <Icon name="edit" size={15} />批量修正
              </button>
            </>}
          </div>
          {!!issue_groups && <div className="grid items-end gap-2 px-4 py-3 sm:grid-cols-[1.35fr_1fr_auto]">
            <IssueScope columns={columns} groups={issue_groups} filter={filter} onChange={changePage} />
            <button type="button" className="btn" disabled={!filtered} onClick={() => changePage(firstPage.filter)}>重置筛选</button>
            {filter.value !== undefined && <button type="button" className="flex max-w-full items-center gap-2 justify-self-start rounded-lg bg-(--accent-soft) px-3 py-1.5 text-(--text-info) sm:col-span-3"
              onClick={() => changePage({ ...filter, value: undefined })}>
              <span className="truncate">原值 · {filter.value || '空白'}</span><Icon name="close" size={14} />
            </button>}
          </div>}
          {!!list.length && <div className="hidden gap-3 border-t border-(--border) bg-(--bg2) px-4 py-2 text-(--text-2) md:grid md:grid-cols-[1.25fr_1fr_.7fr_1.3fr]">
            <span>原表位置 · 字段</span><span>原值</span><span>问题</span><span>修正值</span>
          </div>}
          {list.map(issue => renderCell(issue))}
          {!count && <p role="status" className="p-4 text-(--text-2)">没有符合条件的问题</p>}
          {!!issue_groups && <Pager total={count} offset={offset} size={issuePageSize} onChange={start => changePage(filter, start)} />}
        </section>
      ) : focus ? (
        <details>
          <summary className="mb-2 cursor-pointer font-medium">映射后预览 · {result.total.toLocaleString()} 行</summary>
          {sample}
        </details>
      ) : inventory ? (
        <section className="space-y-3">
          <h3 role="status" className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[15px] font-semibold">
            <span className="inline-flex items-center gap-2">
              <Icon name="inventory" size={19} />
              {inventory.count ? `需补货 ${inventory.count.toLocaleString()} 行` : '全部达标，无需补货'}
            </span>
            {inventory.count > 0 && <span className="text-(--text-info)">补货量合计 {inventory.quantity}</span>}
            <span className="text-sm font-normal text-(--text-2)">补货线 {inventory.threshold}</span>
            {inventory.count > inventory.rows.length && <span className="text-sm font-normal text-(--text-2)">缺口最大的 {inventory.rows.length} 行</span>}
          </h3>
          {inventory.count > 0 && <SheetPreview label="补货清单" computed rows={inventory.rows}
            headers={[...columns.map(col => col.target), '补货线', '补货量']} />}
          <details open={!inventory.count}>
            <summary className="mb-2 cursor-pointer font-medium">映射后预览 · 全表 {result.total.toLocaleString()} 行</summary>
            {sample}
          </details>
        </section>
      ) : (
        <section>
          <h3 role="status" className="mb-3 flex flex-wrap items-center gap-2 text-[15px] font-semibold">
            <span className="rounded-full bg-(--ok-soft) p-1 text-(--text-ok)"><Icon name="check" /></span>
            已整理 {result.total.toLocaleString()} 行 · {columns.length} 列
          </h3>
          {sample}
        </section>
      )}
    </>
  )
}
