import type { FlowDSL, FlowNode } from '../types'
import { bindTemplateDatasource, getTemplate, SALES_CSV } from './templates'

export type ImportMode = 'sales' | 'custom'

/** index 是从 0 开始的原文件列号。-1 表示仍需用户选列。 */
export interface ImportColumn {
  index: number
  source: string
  target: string
  kind: 'auto' | 'text' | 'number'
}

/** row 是从 1 开始的原始行号，包含表头和空行。 */
export interface ImportFix {
  row: number
  index: number
  value: string
}

export interface ImportSpec {
  mode: ImportMode
  columns: ImportColumn[]
  fixes: ImportFix[]
  revision: string
}

export interface ImportConfig {
  file_id: number
  filename: string
  sheet: string
  sheet_names?: string[]
  has_header: true
  encoding: string
  import_spec: ImportSpec
}

export type LegacyImportConfig = Omit<ImportConfig, 'import_spec'> & { import_spec?: undefined }

/** 试运行记录的原表坐标，与导入修正共用 1 基行、0 基列。 */
export interface SourceCell {
  source_node_id: string
  file_id: number
  sheet: string
  revision: string
  field: string
  row: number
  index: number
}

export interface ImportIssue extends ImportFix {
  current: string
  code: string
  message: string
}

export type IssueFilter = { index?: number; code?: string; value?: string }
export type IssueGroup = Pick<ImportIssue, 'index' | 'code' | 'message'> & { count: number }
export type BatchRequest = IssueFilter & { index: number; replacement: string }
export type BatchResult = {
  count: number
  rows: number[]
  sample: (ImportFix & { current: string })[]
  replacement: string
}

export interface PrepareRequest {
  sheet: string
  encoding: string
  import_spec?: ImportSpec | null
  issue_filter?: IssueFilter
  issue_offset?: number
  issue_limit?: number
  focus?: Pick<SourceCell, 'row' | 'index' | 'revision'>
  batch?: BatchRequest
}

export interface PreparedFile {
  sheet: string
  revision: string
  header_row?: number | null
  headers: string[]
  total: number
  skipped: number
  sample: { row: number; values: string[] }[]
  preview: { row: number; values: (string | number | boolean | null)[] }[]
  issues: ImportIssue[]
  issue_count: number
  issue_groups?: IssueGroup[]
  issue_filtered?: number
  invalid_fixes?: Pick<ImportFix, 'row' | 'index'>[]
  focus?: ImportIssue | null
  focus_context?: { index: number; value: string }[]
  batch?: BatchResult | null
  warnings: string[]
}

const salesFields = SALES_CSV[0]

/** 仅文件库中的有表头文件可按列名换表。没有映射的旧节点在用户明确应用后才升级。 */
export function getReusableFileConfig(node: FlowNode): ImportConfig | LegacyImportConfig | null {
  if (node.type !== 'excel_source') return null
  const cfg = node.config
  if (!cfg || !Number.isSafeInteger(cfg.file_id) || cfg.file_id <= 0 || cfg.has_header === false) return null
  const base: LegacyImportConfig = {
    file_id: cfg.file_id,
    filename: cfg.filename || `文件 #${cfg.file_id}`,
    sheet: cfg.sheet || '',
    sheet_names: cfg.sheet_names,
    has_header: true,
    encoding: cfg.encoding || 'auto',
  }
  const spec = cfg.import_spec
  if (spec == null) return base
  // 已有映射若损坏，保留原编辑入口，不把它当作从未映射的文件。
  if (!['custom', 'sales'].includes(spec.mode) || !Array.isArray(spec.columns) || !spec.columns.length ||
      spec.columns.length > 512 || !Array.isArray(spec.fixes ?? [])) return null
  const columns: ImportColumn[] = []
  for (const col of spec.columns) {
    if (!Number.isSafeInteger(col?.index) || col.index < 0 || typeof col.source !== 'string' ||
        typeof col.target !== 'string' || !['auto', 'text', 'number'].includes(col.kind ?? 'auto')) return null
    columns.push({ ...col, kind: col.kind ?? 'auto' })
  }
  if (spec.mode === 'sales' && (columns.length !== salesFields.length ||
      !salesFields.every(field => columns.some(col => col.target === field)))) return null
  for (const fix of spec.fixes ?? []) {
    if (!Number.isSafeInteger(fix?.row) || fix.row < 1 || !Number.isSafeInteger(fix.index) ||
        fix.index < 0 || typeof fix.value !== 'string') return null
  }
  return { ...base, import_spec: { mode: spec.mode, columns, fixes: spec.fixes ?? [], revision: spec.revision ?? '' } }
}

const aliases: Record<(typeof salesFields)[number], string[]> = {
  商品: [
    '品名', '商品名称', '商品名', '产品名称', '产品名', '产品', '货品名称', '货品',
    '物品名称', '名称', 'productname', 'product', 'itemname', 'item', 'goodsname', 'goods',
  ],
  销量: [
    '件数', '数量', '销售量', '销售数量', '销售件数', '购买数量', '下单数量', '订单数量',
    'quantity', 'qty', 'units', 'unitssold', 'orderqty', 'salesqty', 'salesquantity', 'soldqty',
  ],
  单价: [
    '成交价', '成交单价', '销售单价', '商品单价', '销售价', '售价', '价格',
    'unitprice', 'price', 'saleprice', 'sellingprice', 'priceperunit',
  ],
}

// 仅匹配完整的列名，避免把「销售金额」当成单价，或把「商品编号」当成品名。
function salesKey(name: string): string {
  return name.normalize('NFKC').toLowerCase()
    .replace(/[\s_.-]/g, '')
    .replace(/\((?:元|元\/件|元\/个|件|个|箱|份|人民币|rmb|cny|¥)\)$/, '')
}

function limitedName(base: string, suffix = ''): string {
  return Array.from(base).slice(0, 128 - suffix.length).join('').trimEnd() + suffix
}

function defaultColumns(headers: string[]): ImportColumn[] {
  // 预留原表头，避免给重复的「名称」补后缀时占用原文件中的「名称_2」。
  const names = headers.map(name => limitedName(name.trim()))
  const reserved = new Set(names)
  const nextSuffix = new Map<string, number>()
  return headers.map<ImportColumn>((source, index) => {
    const base = names[index] || `列${index + 1}`
    let target = base
    let n = nextSuffix.get(base) ?? 2
    if (!names[index] || nextSuffix.has(base)) {
      while (reserved.has(target)) target = limitedName(base, `_${n++}`)
      reserved.add(target)
    }
    if (names[index]) nextSuffix.set(base, n)
    return { index, source, target, kind: 'auto' }
  })
}

function uniqueIndices(names: string[]): Map<string, number> {
  const indices = new Map<string, number>()
  names.forEach((name, index) => indices.set(name, indices.has(name) ? -1 : index))
  return indices
}

/** 原位置只在同一版本内可信。跨版本时仅按非空且唯一的原列名复用映射。 */
function remap(headers: string[], previous: ImportColumn[], sameRevision: boolean, previousHeaders?: string[]): ImportColumn[] {
  const indices = uniqueIndices(headers)
  const prior = uniqueIndices(previousHeaders ?? previous.map(column => column.source))
  const used = new Set<number>()
  const columns = previous.map(column => {
    const { index, source } = column
    if (!sameRevision || headers[index] !== source || used.has(index)) return { ...column, index: -1 }
    used.add(index)
    return { ...column }
  })
  for (const column of columns) {
    if (column.index !== -1 || !column.source || (!sameRevision && prior.get(column.source) === -1)) continue
    const index = indices.get(column.source) ?? -1
    if (index >= 0 && !used.has(index)) {
      column.index = index
      used.add(index)
    }
  }
  return columns
}

export function suggestColumns(headers: string[], mode: ImportMode, previous?: ImportColumn[], sameRevision = true, previousHeaders?: string[]): ImportColumn[] {
  if (mode === 'custom') return previous ? remap(headers, previous, sameRevision, previousHeaders) : defaultColumns(headers)

  // 先为手工选择保留列，再为尚未对应的目标字段查找同义词。
  const columns = remap(headers, salesFields.map<ImportColumn>(target => {
    const prior = previous?.find(column => column.target === target)
    return {
      index: prior?.index ?? -1,
      source: prior?.source ?? '',
      target,
      kind: target === '商品' ? 'text' : 'number',
    }
  }), sameRevision, previousHeaders)
  const indices = uniqueIndices(headers.map(salesKey))
  const used = new Set(columns.map(column => column.index))
  salesFields.forEach((target, i) => {
    if (columns[i].index !== -1) return
    // 已选过的列缺失或改名时须手动指定。同义词只用于尚未绑定的字段。
    if (previous?.some(column => column.target === target)) return
    for (const key of [target, ...aliases[target]]) {
      const index = indices.get(key) ?? -1
      if (index < 0 || used.has(index)) continue
      columns[i] = { ...columns[i], index, source: headers[index] }
      used.add(index)
      break
    }
  })
  return columns
}

export function suggestName(filename: string, mode: ImportMode): string {
  const stem = filename.replace(/^.*[\\/]/, '').replace(/\.(csv|xlsx|xlsm)$/i, '').trim()
  return limitedName(stem || '新文件', mode === 'sales' ? ' · 销售汇总' : ' · 数据整理')
}

/** 仅保存文件引用及映射。销售流程沿用模板的计算、汇总和输出节点，不带示例订单。 */
export function buildImportFlow(config: ImportConfig): FlowDSL {
  const source = { type: 'excel_source' as const, label: '文件数据', config }
  if (config.import_spec.mode === 'sales') {
    const template = getTemplate('csv-quick-analysis')
    if (!template) throw new Error('找不到销售汇总模板')
    const dsl = bindTemplateDatasource(template, null)
    const input = dsl.nodes.find(node => node.type === 'csv_source')
    if (!input) throw new Error('销售汇总模板缺少输入节点')
    Object.assign(input, source)
    return dsl
  }
  return {
    nodes: [
      { id: 'n1', ...source, position: { x: 60, y: 120 } },
      { id: 'n2', type: 'output', label: '输出结果', config: { fields: [] }, position: { x: 340, y: 120 } },
    ],
    edges: [{ id: 'e1', source: 'n1', target: 'n2' }],
  }
}
