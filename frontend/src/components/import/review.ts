import type {
  BatchRequest, BatchResult, ImportColumn, ImportFix, ImportIssue, IssueFilter, PreparedFile, SourceCell,
} from '../../lib/fileImport'
import { cellKey } from './Parts'

export const issuePageSize = 20
export type IssuePage = { filter: IssueFilter; offset: number }
export const firstPage: IssuePage = { filter: {}, offset: 0 }
export type BatchDraft = { rule: BatchRequest; preview?: BatchResult; remaining?: number; warnings?: string[] }
export type ReviewAction =
  | { kind: 'preview' | 'apply' | 'clear' | 'restore' }
  | { kind: 'page'; page: IssuePage }
  | { kind: 'undo'; key: string }
  | { kind: 'simulate' | 'confirm'; batch: BatchDraft }

export const sourceMismatch = '原表或字段已变更。请重新试运行，再从最新结果定位。'

export function cellMatches(data: PreparedFile, cell: SourceCell) {
  return !!cell.revision && data.revision === cell.revision && data.sheet === cell.sheet &&
    data.headers[cell.index] === cell.field && data.focus?.row === cell.row && data.focus.index === cell.index
}

export function originalValues(data: PreparedFile) {
  const cells = data.focus ? [...data.issues, data.focus] : data.issues
  return Object.fromEntries(cells.map(item => [cellKey(item), item.value]))
}

export function issueName(code: string, message: string) {
  switch (code) {
    case 'empty': return '为空'
    case 'number': return '非数字'
    case 'range': return '数值越界'
    default: return message
  }
}

export function invalidKeys(data: PreparedFile) {
  return new Set((data.invalid_fixes ?? data.issues).map(cellKey))
}

/** 翻页只改变查看范围。只有明确应用时才合并输入，不允许预览把整页以外的修正覆盖掉。 */
export function reviewChanges(
  action: ReviewAction, fixes: ImportFix[], edits: Record<string, string>,
  visibleColumns: Set<number>, beforeBatch?: ImportFix[],
): ImportFix[] {
  if (action.kind === 'restore') return beforeBatch ?? fixes
  if (action.kind === 'clear') return fixes.filter(item => !visibleColumns.has(item.index))
  if (action.kind === 'undo') return fixes.filter(item => cellKey(item) !== action.key)
  if (action.kind !== 'apply' && action.kind !== 'confirm') return fixes
  const changes = new Map(fixes.map(item => [cellKey(item), item]))
  if (action.kind === 'apply') {
    for (const [key, value] of Object.entries(edits)) {
      const [row, index] = key.split('-').map(Number)
      if (visibleColumns.has(index) && value.trim()) changes.set(key, { row, index, value })
    }
  } else if (action.kind === 'confirm' && action.batch.preview) {
    const { index } = action.batch.rule
    const { rows, replacement } = action.batch.preview
    for (const row of rows) changes.set(cellKey({ row, index }), { row, index, value: replacement })
  }
  return Array.from(changes.values())
}

export function fieldName(columns: ImportColumn[], cell: Pick<ImportIssue, 'index'>) {
  const column = columns.find(item => item.index === cell.index)
  if (!column) return ''
  const { source, target } = column
  return source && source !== target ? `${source} → ${target}` : target
}
