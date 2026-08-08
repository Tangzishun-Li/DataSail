// 流程模板库：内置常用数据流模板，一键创建（Run 12）
import type { FlowDSL } from '../types'

export interface FlowTemplate {
  key: string
  name: string
  description: string
  tags: string[]
  dsl: FlowDSL
}

function pos(x: number, y: number) {
  return { x, y }
}

export const FLOW_TEMPLATES: FlowTemplate[] = [
  {
    key: 'sales-summary',
    name: '销售汇总',
    description: '从订单表按区域聚合销售额，输出汇总结果。替换数据源后即可用。',
    tags: ['聚合', '入门'],
    dsl: {
      nodes: [
        { id: 'n1', type: 'sql_source', label: '数据查询', config: { datasource_id: 1, sql: 'SELECT region, amount FROM orders', params: {} }, position: pos(60, 160) },
        { id: 'n2', type: 'transform', label: '数据转换', config: { operation: 'aggregate', group_by: ['region'], aggregations: [{ field: 'amount', func: 'sum', as: 'total' }, { field: 'region', func: 'count', as: 'orders' }] }, position: pos(340, 160) },
        { id: 'n3', type: 'output', label: '输出', config: { fields: [] }, position: pos(660, 160) },
      ],
      edges: [
        { id: 'e1', source: 'n1', target: 'n2' },
        { id: 'e2', source: 'n2', target: 'n3' },
      ],
    },
  },
  {
    key: 'join-orders-users',
    name: '双表连接（订单 × 用户）',
    description: '两张表按 user_id 内连接，把用户姓名拼到订单上。',
    tags: ['连接', '入门'],
    dsl: {
      nodes: [
        { id: 'n1', type: 'sql_source', label: '数据查询', config: { datasource_id: 1, sql: 'SELECT user_id, name FROM users', params: {} }, position: pos(60, 120) },
        { id: 'n2', type: 'sql_source', label: '数据查询', config: { datasource_id: 1, sql: 'SELECT user_id, amount, status FROM orders', params: {} }, position: pos(60, 320) },
        { id: 'n3', type: 'join', label: '表连接', config: { left_node: 'n1', right_node: 'n2', join_type: 'inner', left_key: 'user_id', right_key: 'user_id', right_prefix: '' }, position: pos(360, 220) },
        { id: 'n4', type: 'output', label: '输出', config: { fields: [] }, position: pos(680, 220) },
      ],
      edges: [
        { id: 'e1', source: 'n1', target: 'n3' },
        { id: 'e2', source: 'n2', target: 'n3' },
        { id: 'e3', source: 'n3', target: 'n4' },
      ],
    },
  },
  {
    key: 'api-demo',
    name: 'API 数据演示',
    description: '用「HTTP 请求」节点调用公开接口（httpbin.org），提取幻灯片列表并过滤。',
    tags: ['HTTP', '示例'],
    dsl: {
      nodes: [
        { id: 'n1', type: 'http_source', label: 'HTTP 请求', config: { method: 'GET', url: 'https://httpbin.org/json', headers: {}, body: '', params: {}, data_path: 'slideshow.slides', timeout: 10 }, position: pos(60, 160) },
        { id: 'n2', type: 'transform', label: '数据转换', config: { operation: 'filter', rules: [{ expr: "type == 'all'" }] }, position: pos(360, 160) },
        { id: 'n3', type: 'output', label: '输出', config: { fields: [] }, position: pos(680, 160) },
      ],
      edges: [
        { id: 'e1', source: 'n1', target: 'n2' },
        { id: 'e2', source: 'n2', target: 'n3' },
      ],
    },
  },
  {
    key: 'csv-quick-analysis',
    name: 'CSV 快速分析',
    description: '粘贴 CSV 即可分析：计算每件商品销售额并汇总，无需任何数据库。',
    tags: ['CSV', '示例'],
    dsl: {
      nodes: [
        {
          id: 'n1',
          type: 'csv_source',
          label: 'CSV 数据',
          config: {
            csv_text: '商品,销量,单价\n苹果,120,3.5\n香蕉,80,2\n苹果,60,3.5\n香蕉,150,2\n',
            delimiter: ',',
            has_header: true,
          },
          position: pos(60, 120),
        },
        { id: 'n2', type: 'transform', label: '数据转换', config: { operation: 'compute', expressions: [{ as: '销售额', expr: '销量 * 单价' }] }, position: pos(340, 120) },
        { id: 'n3', type: 'transform', label: '数据转换', config: { operation: 'aggregate', group_by: ['商品'], aggregations: [{ field: '销售额', func: 'sum', as: '总销售额' }] }, position: pos(340, 300) },
        { id: 'n4', type: 'output', label: '输出', config: { fields: [] }, position: pos(680, 200) },
      ],
      edges: [
        { id: 'e1', source: 'n1', target: 'n2' },
        { id: 'e2', source: 'n2', target: 'n3' },
        { id: 'e3', source: 'n3', target: 'n4' },
      ],
    },
  },
  {
    key: 'param-filter',
    name: '参数化筛选（带输入参数）',
    description: '演示「开始」节点声明参数：请求时传入 min_amount，SQL 与过滤条件联动。',
    tags: ['参数', 'SQL'],
    dsl: {
      nodes: [
        {
          id: 'n1',
          type: 'start',
          label: '开始',
          config: {
            params: [{ name: 'min_amount', type: 'float', required: false, default: 100, description: '最小订单金额' }],
          },
          position: pos(40, 200),
        },
        { id: 'n2', type: 'sql_source', label: '数据查询', config: { datasource_id: 1, sql: 'SELECT user_id, amount FROM orders WHERE amount > {{min_amount}}', params: { min_amount: 'input.min_amount' } }, position: pos(280, 200) },
        { id: 'n3', type: 'transform', label: '数据转换', config: { operation: 'aggregate', group_by: ['user_id'], aggregations: [{ field: 'amount', func: 'sum', as: 'total' }, { field: 'user_id', func: 'count', as: 'orders' }] }, position: pos(560, 200) },
        { id: 'n4', type: 'output', label: '输出', config: { fields: [] }, position: pos(860, 200) },
      ],
      edges: [
        { id: 'e1', source: 'n1', target: 'n2' },
        { id: 'e2', source: 'n2', target: 'n3' },
        { id: 'e3', source: 'n3', target: 'n4' },
      ],
    },
  },
]
