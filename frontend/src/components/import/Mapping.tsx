import { useRef, useState } from 'react'
import type { ImportColumn, ImportMode, PreparedFile } from '../../lib/fileImport'
import { inventoryOptions, suggestColumns } from '../../lib/fileImport'
import { Choice, Icon, letter } from './Parts'

const kinds = { auto: '自动识别', text: '文本', number: '数字' }
const pageSize = 20
const maxColumns = 512

function firstProblem(columns: ImportColumn[]): { message: string; position?: number } | undefined {
  if (!columns.length) return { message: '请至少选择一列。' }
  if (columns.length > maxColumns) return { message: '每个流程最多选择 512 列。' }
  const used = new Set<string>()
  for (const [position, col] of columns.entries()) {
    const name = col.target.trim()
    if (col.index < 0) {
      const field = name || col.source || `第 ${position + 1} 个字段`
      return { position, message: `请为「${field}」手动选择原表列。缺列、空表头或重名列需要重新确认。` }
    }
    if (!name) return { position, message: `原表 ${letter(col.index)} 列需要一个字段名。` }
    if (Array.from(name).length > 128) return { position, message: `原表 ${letter(col.index)} 列的字段名不能超过 128 个字符。` }
    if (used.has(name)) return { position, message: `字段「${name}」重名了，请改用不同的名称。` }
    used.add(name)
  }
  return undefined
}

export function mappingIssue(columns: ImportColumn[]) {
  return firstProblem(columns)?.message ?? ''
}

export default function Mapping({ data, mode, columns, onChange, threshold }: {
  data: PreparedFile
  mode: ImportMode
  columns: ImportColumn[]
  onChange: (columns: ImportColumn[]) => void
  threshold?: { value: string; invalid: boolean; onChange: (value: string) => void }
}) {
  const [offset, setOffset] = useState(0)
  const [swapNotice, setSwapNotice] = useState('')
  const omitted = useRef(new Map<string, ImportColumn>())
  const problemRow = useRef<HTMLDivElement>(null)
  const first = Math.min(offset, Math.max(0, Math.floor((columns.length - 1) / pageSize) * pageSize))
  const custom = mode === 'custom'
  const indices = data.headers.map((_, i) => i)
  const names = Object.fromEntries(data.headers.map((header, i) => [i, `${letter(i)} · ${header || '无列名'}`]))
  const used = new Set(columns.map(c => c.index))
  const remaining = indices.filter(i => !used.has(i))
  const issue = firstProblem(columns)
  const problemPosition = issue?.position

  function locate(position: number) {
    setOffset(Math.floor(position / pageSize) * pageSize)
    requestAnimationFrame(() => {
      const row = problemRow.current
      row?.scrollIntoView({ block: 'nearest' })
      row?.querySelector<HTMLElement>(columns[position].index < 0 ? 'button' : 'input')?.focus({ preventScroll: true })
    })
  }

  function update(position: number, patch: Partial<ImportColumn>) {
    setSwapNotice('')
    onChange(columns.map((item, i) => i === position ? { ...item, ...patch } : item))
  }

  function assign(position: number, index: number) {
    const previous = columns[position]
    const other = columns.find((item, i) => i !== position && item.index === index)
    setSwapNotice(other && previous.index >= 0
      ? `已交换两列。「${previous.target}」改用 ${letter(index)} 列，「${other.target}」改用 ${letter(previous.index)} 列。`
      : '')
    onChange(columns.map((item, i) => {
      if (i === position) return { ...item, index, source: data.headers[index] }
      if (item.index === index) return { ...item, index: previous.index, source: previous.index < 0 ? item.source : previous.source }
      return item
    }))
  }

  function add(indices: number[]) {
    setSwapNotice('')
    const defaults = suggestColumns(data.headers, 'custom')
    const extra = indices.slice(0, maxColumns - columns.length).map(i => defaults[i])
    setOffset(Math.floor(columns.length / pageSize) * pageSize)
    onChange([...columns, ...extra])
  }

  function toggleInventoryField(target: (typeof inventoryOptions)[number], enabled: boolean) {
    setSwapNotice('')
    if (!enabled) {
      const current = columns.find(col => col.target === target)
      if (current) omitted.current.set(target, current)
      return onChange(columns.filter(col => col.target !== target))
    }
    const suggested = omitted.current.get(target) ?? suggestColumns(data.headers, 'inventory').find(col => col.target === target)
    const field: ImportColumn = suggested && !used.has(suggested.index)
      ? suggested : { index: -1, source: '', target, kind: 'text' }
    const updated = [...columns]
    const position = target === 'SKU' && columns[0]?.target === '门店' ? 1 : 0
    updated.splice(position, 0, field)
    onChange(updated)
  }

  return (
    <section>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-[15px] font-semibold">{custom ? `保留 ${columns.length} 列` : mode === 'inventory' ? '库存预警' : '销售汇总'}</h3>
        {mode === 'inventory' && (
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
            {inventoryOptions.map(field => (
              <label key={field} className="flex cursor-pointer items-center gap-2">
                <input type="checkbox" className="size-4 accent-(--accent)" checked={columns.some(col => col.target === field)}
                  onChange={event => toggleInventoryField(field, event.target.checked)} />
                保留{field === 'SKU' ? ' SKU' : field}
              </label>
            ))}
            {threshold && <label className="flex items-center gap-2 font-medium whitespace-nowrap">
              补货线
              <input className={`input max-w-28 tabular-nums ${threshold.invalid ? 'input-danger' : ''}`} inputMode="numeric"
                value={threshold.value} aria-invalid={threshold.invalid}
                aria-describedby={threshold.invalid ? 'inventory-threshold-error' : undefined}
                onChange={event => threshold.onChange(event.target.value)} />
            </label>}
          </div>
        )}
        {custom ? (
          <div className="flex max-w-full flex-wrap items-center gap-2">
            {!!remaining.length && columns.length < maxColumns && (
              <>
                <div className="w-40">
                  <Choice label="添加原表列" placeholder="添加一列" value={-1} options={remaining} optionLabels={names} onChange={(index: number) => add([index])} />
                </div>
                <button className="btn" onClick={() => add(remaining)}>{columns.length + remaining.length > maxColumns ? '补至 512 列' : '全选'}</button>
              </>
            )}
            {!!columns.length && <button className="btn btn-ghost" onClick={() => { setOffset(0); setSwapNotice(''); onChange([]) }}>清空选择</button>}
          </div>
        ) : null}
      </div>
      {threshold?.invalid && <p id="inventory-threshold-error" role="alert" className="mb-3 text-(--text-danger)">
        {Number(threshold.value) > Number.MAX_SAFE_INTEGER ? '补货线数值过大，请核对数量。' : '补货线需要填写大于 0 的整数。'}
      </p>}
      {swapNotice && <p role="status" className="mb-2 break-words text-(--text-info)">{swapNotice}</p>}
      {issue && (
        <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg bg-(--warn-soft) px-3 py-2 text-(--text-warn)">
          <p role="alert" className="min-w-0 flex-1 break-words">{issue.message}</p>
          {problemPosition !== undefined && (
            <button type="button" className="btn shrink-0" onClick={() => locate(problemPosition)}>
              定位第 {problemPosition + 1} 个字段
            </button>
          )}
        </div>
      )}
      <div className="rounded-xl border border-(--border)">
        <div className={`hidden items-center gap-3 rounded-t-xl bg-(--bg2) px-4 py-2 text-(--text-2) md:grid ${custom ? 'grid-cols-[1.25fr_1fr_18px_1fr_124px_28px]' : 'grid-cols-[1.3fr_1fr_18px_1fr_112px]'}`}>
          <span>原表列</span><span>示例值</span><span /><span>流程字段</span><span>数据类型</span>
        </div>
        {columns.slice(first, first + pageSize).map((column, n) => {
          const pos = first + n
          const { index, source, target, kind } = column
          const examples = data.sample.map(r => r.values[index]).filter(Boolean).slice(0, 2).join(' · ')
          return (
            <div key={pos} ref={problemPosition === pos ? problemRow : undefined}
              className={`grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] items-center gap-2 border-t border-(--border-soft) p-3 first:border-0 md:gap-3 md:px-4 ${problemPosition === pos ? 'bg-(--warn-soft)' : ''} ${custom ? 'md:grid-cols-[1.25fr_1fr_18px_1fr_124px_28px]' : 'md:grid-cols-[1.3fr_1fr_18px_1fr_112px] md:py-4'}`}>
              <div className={`col-span-2 min-w-0 rounded-[10px] md:col-span-1 ${index < 0 ? 'ring-1 ring-(--warn)' : ''}`}>
                <Choice label={`${target}对应的原表列`} value={index} options={indices} optionLabels={names}
                  placeholder={source ? `未匹配 · ${source}` : '请选择原表列'} onChange={(i: number) => assign(pos, i)} />
              </div>
              <span className="max-w-24 truncate text-(--text-2) md:max-w-none" title={examples}>{examples || '—'}</span>
              <span className="hidden text-(--text-info) md:block"><Icon name="arrow" /></span>
              {custom ? (
                <>
                  <input className="input min-w-0" aria-label={`第 ${pos + 1} 个流程字段`} value={target}
                    placeholder="流程字段名" onChange={e => update(pos, { target: e.target.value })} />
                  <Choice label={`${target}的数据类型`} value={kind} options={Object.keys(kinds)} optionLabels={kinds}
                    onChange={(kind: ImportColumn['kind']) => update(pos, { kind })} />
                  <button className="btn btn-ghost p-1.5" aria-label={`移除${target}`} title="移除这列" onClick={() => { setSwapNotice(''); onChange(columns.filter((_, i) => i !== pos)) }}>
                    <Icon name="close" />
                  </button>
                </>
              ) : (
                <>
                  <span className="col-span-2 text-[14px] font-medium md:col-span-1"><span className="mr-2 text-xs text-(--text-2) md:hidden">对应到</span>{target}</span>
                  <span className={`w-fit rounded-md px-2 py-1 text-xs ${kind === 'text' ? 'bg-(--accent-soft) text-(--text-info)' : 'bg-(--ok-soft) text-(--text-ok)'}`}>{kinds[kind]}</span>
                </>
              )}
            </div>
          )
        })}
      </div>
      {columns.length > pageSize && (
        <div className="mt-3 flex items-center justify-end gap-2">
          <span className="text-xs text-(--text-2)">第 {first + 1}–{Math.min(first + pageSize, columns.length)} 列</span>
          <button className="btn" disabled={!first} onClick={() => setOffset(first - pageSize)}>上一页</button>
          <button className="btn" disabled={first + pageSize >= columns.length} onClick={() => setOffset(first + pageSize)}>下一页</button>
        </div>
      )}
      {data.headers.length > maxColumns && custom && (
        <p role="status" className="mt-3 text-(--text-warn)">原表共 {data.headers.length} 列，最多保留 {maxColumns} 列。</p>
      )}
    </section>
  )
}
