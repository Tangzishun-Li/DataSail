/* 空画布模板（问题7：一键生成骨架）。
 * 从 FlowEditorPage 拆出（A6 结构优化）；区别于 lib/templates.ts 的模板库（FlowsPage 画廊）。 */
import type { FlowDSL } from '../../types'

/* ============ 空画布模板（问题7：一键生成骨架） ============ */
export const CANVAS_TEMPLATES: Record<string, FlowDSL> = {
  // 查询 → 过滤 → 输出 骨架（数据源待用户选择）
  'query-filter-output': {
    nodes: [
      { id: 'n1', type: 'start', label: '开始', config: { params: [] } },
      { id: 'n2', type: 'sql_source', label: '数据查询', config: { datasource_id: null, sql: 'SELECT * FROM your_table', params: {} } },
      { id: 'n3', type: 'transform', label: '数据转换', config: { operation: 'filter', rules: [{ expr: '' }] } },
      { id: 'n4', type: 'output', label: '输出', config: { fields: [] } },
    ],
    edges: [
      { id: 'e1', source: 'n1', target: 'n2' },
      { id: 'e2', source: 'n2', target: 'n3' },
      { id: 'e3', source: 'n3', target: 'n4' },
    ],
  },
  // 常量数据 → 输出（无数据源也能立即试跑）
  'constant-output': {
    nodes: [
      { id: 'n1', type: 'constant', label: '常量数据', config: { fields: ['name', 'amount'], rows: [{ name: '示例', amount: 100 }] } },
      { id: 'n2', type: 'output', label: '输出', config: { fields: [] } },
    ],
    edges: [{ id: 'e1', source: 'n1', target: 'n2' }],
  },
}
