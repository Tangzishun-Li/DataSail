import { useMemo } from 'react'
import type { ImportColumn, ImportConfig, LegacyImportConfig, PreparedFile } from '../../lib/fileImport'
import { letter } from './Parts'

/** 原表不可用或已被覆盖时只能比较保存过的映射，不能推测原文件有多少列。 */
export interface OriginalTable {
  headers: string[]
  headerRow?: number | null
  sheet: string
  total: number
  revision: string
  columns: ImportColumn[]
}

interface Props {
  initial: ImportConfig | LegacyImportConfig
  original?: OriginalTable
  current: ImportConfig
  data: PreparedFile
  compact: boolean
}

const kinds = { auto: '自动', text: '文本', number: '数字' }

function counts(names: string[]) {
  const result = new Map<string, number>()
  for (const name of names) result.set(name, (result.get(name) ?? 0) + 1)
  return result
}

function describe(column: ImportColumn) {
  return `${letter(column.index)} · ${column.source || '无列名'}`
}

function compare(before: ImportColumn[], after: ImportColumn[], headers: string[], original?: OriginalTable) {
  const prior = new Map(before.map(col => [col.target, col]))
  const output = new Set(after.map(col => col.target))
  const oldNames = counts(original?.headers ?? before.map(col => col.source))
  const newNames = counts(headers)
  const kept: string[] = []
  const pending: string[] = []
  const adjusted: string[] = []
  const added: string[] = []
  const removed = before.filter(col => !output.has(col.target)).map(col => col.target)
  const typeChanges: string[] = []
  const selected = new Set(after.map(col => col.index))
  const incoming: string[] = []
  for (const column of after) {
    const { source, target, kind, index } = column
    const old = prior.get(target)
    if (index < 0) {
      const reason = !source ? '原列无名称' : !newNames.has(source) ? '缺失或改名'
        : newNames.get(source)! > 1 ? '新表重名' : (oldNames.get(source) ?? 0) > 1 ? '原表重名' : '请重新选择'
      pending.push(`${target || '未命名字段'}（${source ? `${source} · ` : ''}${reason}）`)
    } else if (!old) {
      added.push(`${describe(column)} → ${target || '未命名字段'}`)
    } else {
      const ambiguous = !source || (oldNames.get(source) ?? 0) > 1 || (newNames.get(source) ?? 0) > 1
      if (old.source !== source || (ambiguous && old.index !== index)) {
        adjusted.push(`${target}（${describe(old)} → ${describe(column)}）`)
      } else if (old.kind === kind) {
        const moved = old.index === index ? '' : `（${letter(old.index)} → ${letter(index)}）`
        kept.push(`${source === target ? target : `${source || letter(index)} → ${target}`}${moved}`)
      }
      if (kind !== old.kind) typeChanges.push(`${target}（${kinds[old.kind]} → ${kinds[kind]}）`)
    }
  }
  // 新增原表列和新增输出字段是两件事。没有原表快照时只列出尚未使用的列。
  const remaining = new Map(oldNames)
  headers.forEach((name, index) => {
    const available = remaining.get(name) ?? 0
    if (original && available > 0) {
      remaining.set(name, available - 1)
      return
    }
    if (original || !selected.has(index)) {
      incoming.push(`${letter(index)} · ${name || '无列名'}${original && selected.has(index) ? '（已选）' : ''}`)
    }
  })
  return { kept, pending, adjusted, added, removed, typeChanges, incoming }
}

function sourceInfo(sheet: string, encoding = 'auto', row?: number | null, total?: number) {
  const location = sheet ? `工作表「${sheet}」` : (encoding === 'auto' ? '自动识别编码' : encoding.toUpperCase())
  return [location, row && `表头第 ${row} 行`, total != null && `${total.toLocaleString()} 行`].filter(Boolean).join(' · ')
}

export default function ReplacementSummary({ initial, original, current, data, compact }: Props) {
  const saved = initial.import_spec
  const before = saved?.columns ?? original?.columns
  const after = current.import_spec
  const sameSource = initial.file_id === current.file_id && (saved?.revision ?? original?.revision) === data.revision
  const changes = useMemo(() => compare(before ?? [], after.columns, data.headers, original), [before, after.columns, data.headers, original])
  const { kept, pending, adjusted, added, removed, typeChanges, incoming } = changes
  const oldFixes = saved?.fixes ?? []
  const retained = useMemo(() => {
    if (!sameSource || !oldFixes.length) return 0
    const applied = new Map(after.fixes.map(fix => [`${fix.row}:${fix.index}`, fix.value]))
    return oldFixes.filter(fix => applied.get(`${fix.row}:${fix.index}`) === fix.value).length
  }, [sameSource, after.fixes, oldFixes])
  const dropped = oldFixes.length - retained
  const affected = removed.concat(typeChanges)
  const groups: [string, string[], boolean][] = [
    ['待指定', pending, true],
    ['停止输出', removed, true],
    ['类型变化', typeChanges, true],
    ['改用新列', adjusted, false],
    [original ? '新表多出' : '未选原列', incoming, false],
    [before ? '新增输出' : '将要输出', added, false],
    ['沿用映射', kept, false],
  ]
  return (
    <section className="min-w-0 rounded-xl border border-(--border) bg-(--bg2) px-3 py-3 leading-5 md:px-4" aria-label="换表影响">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <h3 className="text-sm font-semibold">{sameSource ? '当前映射' : '换表影响'}</h3>
        {before && <span className="text-(--text-ok)">沿用 {kept.length} 个字段</span>}
        {!!pending.length && <strong className="text-(--text-warn)">{pending.length} 个字段待指定</strong>}
        {!!adjusted.length && <span className="text-(--text-info)">{adjusted.length} 个字段改用新列</span>}
        {!!incoming.length && original && <span className="text-(--text-2)">新表多出 {incoming.length} 列</span>}
        {!!retained && <span className="text-(--text-2)">沿用 {retained} 处修正</span>}
      </div>
      {!sameSource && !compact && (
        <div className="mt-2 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-(--text-2)">
          <span>上次</span>
          <div className="flex min-w-0 flex-wrap gap-x-2">
            <span className="min-w-0 truncate text-(--text)" title={initial.filename}>{initial.filename} · #{initial.file_id}</span>
            <span className="break-all">{sourceInfo(original?.sheet || initial.sheet, initial.encoding, original?.headerRow, original?.total)}</span>
          </div>
          <span>本次</span>
          <div className="flex min-w-0 flex-wrap gap-x-2">
            <span className="min-w-0 truncate text-(--text)" title={current.filename}>{current.filename} · #{current.file_id}</span>
            <span className="break-all">{sourceInfo(current.sheet, current.encoding, data.header_row, data.total)}</span>
          </div>
        </div>
      )}
      {!original && !compact && <p className="mt-1 text-(--text-warn)">{saved
        ? '无法读取上次版本，仅对比已保存的字段映射。'
        : '无法读取上次的表头，请对照后续步骤逐项确认字段。'}</p>}
      {!!dropped && <p className="mt-1 text-(--text-warn)">{sameSource
        ? `本次将移除或更新 ${dropped} 处原有修正。`
        : `文件、工作表或编码已变，原来的 ${dropped} 处修正不会套用到新表。`}</p>}
      {!!affected.length && <p className="mt-1 break-words text-(--text-warn)">输出字段或类型已变化。请核对后续步骤使用的 {affected.slice(0, 3).join('、')}{affected.length > 3 && `等 ${affected.length} 个字段`}。</p>}
      {!saved && <p className="mt-1 text-(--text-warn)">此节点将启用字段映射，请核对编号和数字格式。</p>}
      <details className="mt-2 border-t border-(--border) pt-1.5" open={!compact && !sameSource}>
        <summary className="cursor-pointer text-(--text-info)">查看字段对照</summary>
        <dl className="mt-1 max-h-36 space-y-1 overflow-y-auto pr-1">
          {groups.map(([label, values, warning]) => values.length > 0 && (
            <div key={label} className="grid grid-cols-[4.5em_minmax(0,1fr)] gap-2">
              <dt className={warning ? 'text-(--text-warn)' : 'text-(--text-2)'}>{label}</dt>
              <dd className="min-w-0 break-words">{values.join('、')}</dd>
            </div>
          ))}
        </dl>
      </details>
    </section>
  )
}
