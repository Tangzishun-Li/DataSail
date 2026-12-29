import type { FlowDSL, FlowNode } from '../types'
import { bindTemplateDatasource, getTemplate, SALES_CSV } from './templates'

export type ImportMode = 'sales' | 'inventory' | 'custom'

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
  inventory_threshold?: number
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
  inventory?: {
    threshold: number
    count: number
    quantity: string
    rows: PreparedFile['preview']
  } | null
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
export const inventoryOptions = ['门店', 'SKU'] as const
const inventoryFields = [...inventoryOptions, '商品', '当前库存'] as const
type FixedField = (typeof salesFields | typeof inventoryFields)[number]

function fieldKind(target: string): ImportColumn['kind'] {
  return target === '商品' || target === '门店' || target === 'SKU' ? 'text' : 'number'
}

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
  if (!['custom', 'sales', 'inventory'].includes(spec.mode) || !Array.isArray(spec.columns) || !spec.columns.length ||
      spec.columns.length > 512 || !Array.isArray(spec.fixes ?? [])) return null
  const columns: ImportColumn[] = []
  for (const col of spec.columns) {
    if (!Number.isSafeInteger(col?.index) || col.index < 0 || typeof col.source !== 'string' ||
        typeof col.target !== 'string' || !['auto', 'text', 'number'].includes(col.kind ?? 'auto')) return null
    columns.push({ ...col, kind: col.kind ?? 'auto' })
  }
  if (spec.mode === 'sales' && (columns.length !== salesFields.length ||
      !salesFields.every(field => columns.some(col => col.target === field)))) return null
  if (spec.mode === 'inventory') {
    const fields = new Set(columns.map(col => col.target))
    if (fields.size !== columns.length || !fields.has('商品') || !fields.has('当前库存') ||
        columns.some(col => !inventoryFields.some(field => field === col.target) || col.kind !== fieldKind(col.target))) return null
  }
  for (const fix of spec.fixes ?? []) {
    if (!Number.isSafeInteger(fix?.row) || fix.row < 1 || !Number.isSafeInteger(fix.index) ||
        fix.index < 0 || typeof fix.value !== 'string') return null
  }
  return { ...base, import_spec: { mode: spec.mode, columns, fixes: spec.fixes ?? [], revision: spec.revision ?? '' } }
}

const aliases: Record<FixedField, string[]> = {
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
  当前库存: [
    '现存量', '库存', '库存量', '可用库存', '库存数量', '库存数', '现有库存', '结存数量',
    'stock', 'onhand', 'stockonhand', 'qtyonhand', 'currentstock', 'stockqty', 'inventory', 'availableqty',
  ],
  门店: ['门店名称', '门店名', '店铺', '店铺名称', '仓库', '仓库名称', 'store', 'storename', 'warehouse'],
  SKU: ['货号', '商品编号', '商品编码', '产品编码', '物料编码', 'skucode', 'itemcode', 'productcode'],
}

// 仅匹配完整的列名，避免把「销售金额」当成单价，或把「商品编号」当成品名。
function fieldKey(name: string): string {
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
  const fields: readonly FixedField[] = mode === 'inventory' ? inventoryFields : salesFields
  const columns = remap(headers, fields.map<ImportColumn>(target => {
    const prior = previous?.find(column => column.target === target)
    return {
      index: prior?.index ?? -1,
      source: prior?.source ?? '',
      target,
      kind: fieldKind(target),
    }
  }), sameRevision, previousHeaders)
  const indices = uniqueIndices(headers.map(fieldKey))
  const used = new Set(columns.map(column => column.index))
  fields.forEach((target, i) => {
    if (columns[i].index !== -1) return
    // 已选过的列缺失或改名时须手动指定。同义词只用于尚未绑定的字段。
    if (previous?.some(column => column.target === target)) return
    for (const key of [fieldKey(target), ...aliases[target]]) {
      const index = indices.get(key) ?? -1
      if (index < 0 || used.has(index)) continue
      columns[i] = { ...columns[i], index, source: headers[index] }
      used.add(index)
      break
    }
  })
  // 初次导入只勾选可识别的附加字段。换表时保留上次的选择，缺列交给用户确认。
  if (mode === 'inventory') return columns.filter(column =>
    !inventoryOptions.some(field => field === column.target) ||
    (previous ? previous.some(prior => prior.target === column.target) : column.index >= 0)
  )
  return columns
}

export function suggestName(filename: string, mode: ImportMode): string {
  const stem = filename.replace(/^.*[\\/]/, '').replace(/\.(csv|xlsx|xlsm)$/i, '').trim()
  const suffix = { sales: '销售汇总', inventory: '库存预警', custom: '数据整理' }
  return limitedName(stem || '新文件', ` · ${suffix[mode]}`)
}

export const defaultInventoryThreshold = 20

export function validInventoryThreshold(value: number): boolean {
  return Number.isSafeInteger(value) && value > 0
}

/** 输入已映射成「商品」「当前库存」等字段。补货线只在计算节点保存，换表不会重置。 */
export function buildInventoryFlow(input: FlowNode, threshold = defaultInventoryThreshold): FlowDSL {
  if (!validInventoryThreshold(threshold)) throw new Error('补货线需要填写正整数。')
  const { x, y } = input.position ?? { x: 60, y: 120 }
  const nodes: FlowNode[] = [
    { ...input, position: { x, y } },
    {
      id: `${input.id}_need`, type: 'transform', label: '计算补货量', position: { x: x + 280, y },
      config: {
        operation: 'compute',
        expressions: [{ as: '补货线', expr: String(threshold) }, { as: '补货量', expr: 'max(补货线 - 当前库存, 0)' }],
      },
    },
    {
      id: `${input.id}_low`, type: 'transform', label: '筛选待补货商品', position: { x: x + 560, y },
      config: { operation: 'filter', rules: [{ field: '补货量', op: 'gt', value: 0 }] },
    },
    {
      id: `${input.id}_sort`, type: 'transform', label: '按补货量降序', position: { x: x + 840, y },
      config: { operation: 'sort', sort_by: [{ field: '补货量', order: 'desc' }] },
    },
    { id: `${input.id}_out`, type: 'output', label: '补货清单', config: { fields: [] }, position: { x: x + 1120, y } },
  ]
  return { nodes, edges: nodes.slice(1).map((node, i) => ({ id: `e${i + 1}`, source: nodes[i].id, target: node.id })) }
}

/** 仅保存文件引用及映射。销售流程沿用模板的计算、汇总和输出节点，不带示例订单。 */
export function buildImportFlow(config: ImportConfig, threshold = defaultInventoryThreshold): FlowDSL {
  const source = { type: 'excel_source' as const, label: '文件数据', config }
  if (config.import_spec.mode === 'inventory') return buildInventoryFlow({ id: 'n1', ...source, label: '库存表' }, threshold)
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
