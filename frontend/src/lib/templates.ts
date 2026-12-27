// 流程模板库（C3）：内置场景模板，一键从模板新建完整流程。
// 模板 = 静态 DSL JSON；SQL 节点用 datasource_id: null 占位，
// 创建时由前端把用户选中的数据源替换进去（见 bindTemplateDatasource）。
import type { FlowDSL, FlowNode } from '../types'

export interface FlowTemplate {
  /** 唯一 key，同时作为空画布快捷模板的事件 detail */
  key: string
  name: string
  description: string
  /** 分类：销售分析 / 库存管理 / 用户分析 / 对账稽核 / 快速上手 */
  category: string
  /** 演示模板：无需数据源即可试运行 */
  demo: boolean
  /** 模板 SQL 依赖的表（用于提示用户数据源是否匹配，表/字段不一致时给出提示） */
  requires: string[]
  /** 字段字典/备注：字段名 → 中文名/业务说明（随 DSL 写入 flow.field_notes） */
  field_notes: Record<string, string>
  /** 兼容旧模板：分类标签（仅展示） */
  tags?: string[]
  dsl: FlowDSL
}

/* ---------- 构造辅助 ---------- */

function n(id: string, type: FlowNode['type'], label: string, config: Record<string, any>): FlowNode {
  return { id, type, label, config }
}

function pos(x: number, y: number) {
  return { x, y }
}

function e(id: string, source: string, target: string, condition?: boolean) {
  const edge: { id: string; source: string; target: string; condition?: boolean } = { id, source, target }
  if (condition !== undefined) edge.condition = condition
  return edge
}

/* ---------- 常用 SQL（来自 examples/inventory 与 examples/ecommerce 的真实流程） ---------- */

// 进销存库存汇总：两个明细表先各自聚合再关联，避免直接 JOIN 的笛卡尔放大
const INVENTORY_STOCK_SQL = `SELECT p.id, p.name, p.category, p.cost_price, p.sale_price,
    COALESCE(pi_sum.qty, 0) AS in_qty,
    COALESCE(so_sum.qty, 0) AS out_qty
FROM products p
LEFT JOIN (SELECT product_id, SUM(qty) AS qty FROM purchase_in GROUP BY product_id) pi_sum
    ON pi_sum.product_id = p.id
LEFT JOIN (SELECT product_id, SUM(qty) AS qty FROM sale_out GROUP BY product_id) so_sum
    ON so_sum.product_id = p.id`

// 进销存对账：入库/出库的数量与金额（同样先聚合再关联）
const INVENTORY_RECONCILE_SQL = `SELECT p.id, p.name, p.category, p.cost_price,
    COALESCE(pi_sum.qty, 0) AS in_qty,
    COALESCE(pi_sum.amount, 0) AS in_amount,
    COALESCE(so_sum.qty, 0) AS out_qty,
    COALESCE(so_sum.amount, 0) AS out_amount
FROM products p
LEFT JOIN (SELECT product_id, SUM(qty) AS qty, SUM(qty * unit_cost) AS amount FROM purchase_in GROUP BY product_id) pi_sum
    ON pi_sum.product_id = p.id
LEFT JOIN (SELECT product_id, SUM(qty) AS qty, SUM(qty * unit_price) AS amount FROM sale_out GROUP BY product_id) so_sum
    ON so_sum.product_id = p.id`

// The first-run preview and the executable template use the same rows.
export const SALES_CSV = [
  ['商品', '销量', '单价'],
  ['苹果', 120, 3.5],
  ['香蕉', 80, 2],
  ['苹果', 60, 3.5],
  ['香蕉', 150, 2],
] as const

/* ---------- 场景模板 ---------- */

export const FLOW_TEMPLATES: FlowTemplate[] = [
  {
    key: 'sales-daily',
    name: '销售日报',
    description: '按日汇总已支付订单的销售额与销量，生成每日销售日报（电商订单表）',
    category: '销售分析',
    demo: false,
    requires: ['orders'],
    field_notes: {
      order_date: '下单日期（YYYY-MM-DD）',
      order_cnt: '当日订单数',
      amount: '当日销售额',
      qty: '当日销量',
    },
    dsl: {
      nodes: [
        n('start', 'start', '开始', {
          params: [
            { name: 'month', type: 'string', required: true, default: '2026-01', description: '统计月份（YYYY-MM）' },
          ],
        }),
        n('sql', 'sql_source', '订单明细', {
          datasource_id: null,
          sql: `SELECT order_date, order_month, product_id, user_id, qty, amount, status
FROM orders
WHERE order_month = '{{month}}'`,
          params: { month: 'input.month' },
        }),
        n('filter', 'transform', '过滤已支付', { operation: 'filter', rules: [{ expr: "status == 'PAID'" }] }),
        n('agg', 'transform', '按日聚合', {
          operation: 'aggregate',
          group_by: ['order_date'],
          aggregations: [
            { field: 'id', func: 'count', as: 'order_cnt' },
            { field: 'amount', func: 'sum', as: 'amount' },
            { field: 'qty', func: 'sum', as: 'qty' },
          ],
        }),
        n('sort', 'transform', '按日期排序', { operation: 'sort', sort_by: [{ field: 'order_date', order: 'asc' }] }),
        n('out', 'output', '输出', {
          fields: [
            { field: 'order_date', as: 'date' },
            { field: 'order_cnt', as: 'order_cnt' },
            { field: 'amount', as: 'amount' },
            { field: 'qty', as: 'qty' },
          ],
        }),
      ],
      edges: [e('e1', 'start', 'sql'), e('e2', 'sql', 'filter'), e('e3', 'filter', 'agg'), e('e4', 'agg', 'sort'), e('e5', 'sort', 'out')],
    },
  },
  {
    key: 'sales-monthly',
    name: '销售汇总',
    description: '按月汇总销售额，支持月份过滤与分页（进销存出库单）',
    category: '销售分析',
    demo: false,
    requires: ['sale_out', 'products'],
    field_notes: {
      month: '销售月份（YYYY-MM）',
      product_name: '商品名称',
      qty: '销量',
      amount: '销售额',
    },
    dsl: {
      nodes: [
        n('start', 'start', '开始', {
          params: [
            { name: 'month', type: 'string', required: false, default: '', description: 'YYYY-MM 过滤，留空查全部' },
            { name: 'page_size', type: 'integer', required: false, default: 10, description: '每页条数' },
            { name: 'offset', type: 'integer', required: false, default: 0, description: '跳过条数' },
          ],
        }),
        n('sql', 'sql_source', '销售按月分组', {
          datasource_id: null,
          sql: `SELECT strftime('%Y-%m', so.created_at) AS month,
        p.name AS product_name,
        SUM(so.qty) AS qty,
        SUM(so.qty * so.unit_price) AS amount
    FROM sale_out so
    JOIN products p ON p.id = so.product_id
    WHERE ({{month}} = '' OR strftime('%Y-%m', so.created_at) = {{month}})
    GROUP BY month, p.name
    ORDER BY month DESC
    LIMIT {{page_size}} OFFSET {{offset}}`,
          params: { month: 'input.month', page_size: 'input.page_size', offset: 'input.offset' },
        }),
        n('sort', 'transform', '按销售额排序', { operation: 'sort', sort_by: [{ field: 'amount', order: 'desc' }] }),
        n('out', 'output', '输出', {
          fields: [
            { field: 'month', as: 'month' },
            { field: 'product_name', as: 'product' },
            { field: 'qty', as: 'qty' },
            { field: 'amount', as: 'amount' },
          ],
        }),
      ],
      edges: [e('e1', 'start', 'sql'), e('e2', 'sql', 'sort'), e('e3', 'sort', 'out')],
    },
  },
  {
    key: 'stock-query',
    name: '库存查询',
    description: '按分类查询当前库存与库存金额（进销存：入库-出库）',
    category: '库存管理',
    demo: false,
    requires: ['products', 'purchase_in', 'sale_out'],
    field_notes: {
      stock: '当前库存（累计入库-累计出库）',
      stock_value: '库存金额（库存×进价）',
      in_qty: '累计入库数量',
      out_qty: '累计出库数量',
      category: '商品分类',
    },
    dsl: {
      nodes: [
        n('start', 'start', '开始', {
          params: [
            { name: 'category_filter', type: 'string', required: false, default: '', description: '按分类过滤（如：饮料/零食），留空查全部' },
          ],
        }),
        n('sql', 'sql_source', '库存汇总查询', { datasource_id: null, sql: INVENTORY_STOCK_SQL, params: {} }),
        n('calc', 'transform', '计算库存', {
          operation: 'compute',
          expressions: [
            { as: 'stock', expr: 'in_qty - out_qty' },
            { as: 'stock_value', expr: 'stock * cost_price' },
          ],
        }),
        n('filter', 'transform', '分类过滤', {
          operation: 'filter',
          rules: [{ expr: 'stock > 0' }, { expr: "category_filter == '' or category == category_filter" }],
        }),
        n('out', 'output', '输出', {
          fields: [
            { field: 'id', as: 'productId' },
            { field: 'name', as: 'name' },
            { field: 'category', as: 'category' },
            { field: 'stock', as: 'stock' },
            { field: 'cost_price', as: 'costPrice' },
            { field: 'sale_price', as: 'salePrice' },
            { field: 'stock_value', as: 'stockValue' },
          ],
        }),
      ],
      edges: [e('e1', 'start', 'sql'), e('e2', 'sql', 'calc'), e('e3', 'calc', 'filter'), e('e4', 'filter', 'out')],
    },
  },
  {
    key: 'stock-alert',
    name: '库存预警',
    description: '库存低于阈值自动标记「预警/正常」，条件分支双路径合并输出（进销存）',
    category: '库存管理',
    demo: false,
    requires: ['products', 'purchase_in', 'sale_out'],
    field_notes: {
      stock: '当前库存（累计入库-累计出库）',
      level: '预警标记（预警/正常）',
      note: '提示文案',
    },
    dsl: {
      nodes: [
        n('start', 'start', '开始', {
          params: [
            { name: 'threshold', type: 'integer', required: false, default: 20, description: '库存低于该值触发预警' },
          ],
        }),
        n('sql', 'sql_source', '库存汇总查询', { datasource_id: null, sql: INVENTORY_STOCK_SQL, params: {} }),
        n('calc', 'transform', '计算库存', {
          operation: 'compute',
          expressions: [{ as: 'stock', expr: 'in_qty - out_qty' }],
        }),
        n('warn', 'branch', '库存是否低于阈值', { condition: 'stock < threshold' }),
        n('mark_warn', 'transform', '标记预警', {
          operation: 'compute',
          expressions: [
            { as: 'level', expr: "'预警'" },
            { as: 'note', expr: "'库存低于阈值，请补货'" },
          ],
        }),
        n('mark_ok', 'transform', '标记正常', {
          operation: 'compute',
          expressions: [
            { as: 'level', expr: "'正常'" },
            { as: 'note', expr: "'库存充足'" },
          ],
        }),
        n('out', 'output', '输出', {
          fields: [
            { field: 'id', as: 'productId' },
            { field: 'name', as: 'name' },
            { field: 'category', as: 'category' },
            { field: 'stock', as: 'stock' },
            { field: 'level', as: 'level' },
            { field: 'note', as: 'note' },
          ],
        }),
      ],
      edges: [
        e('e1', 'start', 'sql'),
        e('e2', 'sql', 'calc'),
        e('e3', 'calc', 'warn'),
        e('e4', 'warn', 'mark_warn', true),
        e('e5', 'warn', 'mark_ok', false),
        e('e6', 'mark_warn', 'out'),
        e('e7', 'mark_ok', 'out'),
      ],
    },
  },
  {
    key: 'user-retention',
    name: '用户留存',
    description: '对比两个月份的下单用户，输出「留存 / 新客 / 未活跃」分层（电商用户×订单）',
    category: '用户分析',
    demo: false,
    requires: ['users', 'orders'],
    field_notes: {
      m1_orders: 'm1 月下单数',
      m2_orders: 'm2 月下单数',
      segment: '用户分层：留存（两月都下单）/ 新客（仅 m2 首购）/ 未活跃',
    },
    dsl: {
      nodes: [
        n('start', 'start', '开始', {
          params: [
            { name: 'm1', type: 'string', required: true, default: '2026-01', description: '对比月份 1（YYYY-MM）' },
            { name: 'm2', type: 'string', required: true, default: '2026-02', description: '对比月份 2（YYYY-MM）' },
          ],
        }),
        n('sql', 'sql_source', '用户×订单按月统计', {
          datasource_id: null,
          sql: `SELECT u.id, u.name, u.city, u.vip,
        COUNT(DISTINCT CASE WHEN o.order_month = '{{m1}}' THEN o.id END) AS m1_orders,
        COUNT(DISTINCT CASE WHEN o.order_month = '{{m2}}' THEN o.id END) AS m2_orders
    FROM users u
    LEFT JOIN orders o ON o.user_id = u.id
    GROUP BY u.id`,
          params: { m1: 'input.m1', m2: 'input.m2' },
        }),
        n('seg', 'script', '用户分层', {
          expressions: [
            { as: 'retained', expr: 'm1_orders > 0 and m2_orders > 0' },
            { as: 'is_new', expr: 'm1_orders == 0 and m2_orders > 0' },
            { as: 'segment', expr: "'留存' if retained else ('新客' if is_new else '未活跃')" },
          ],
        }),
        n('filter', 'transform', '本期活跃用户', { operation: 'filter', rules: [{ expr: 'm2_orders > 0' }] }),
        n('out', 'output', '输出', {
          fields: [
            { field: 'id', as: 'id' },
            { field: 'name', as: 'name' },
            { field: 'segment', as: 'segment' },
            { field: 'm1_orders', as: 'm1Orders' },
            { field: 'm2_orders', as: 'm2Orders' },
          ],
        }),
      ],
      edges: [e('e1', 'start', 'sql'), e('e2', 'sql', 'seg'), e('e3', 'seg', 'filter'), e('e4', 'filter', 'out')],
    },
  },
  {
    key: 'topn-analysis',
    name: 'TopN 分析',
    description: '商品销售额 TopN：聚合 → 排序 → 截取前 N 条（电商订单）',
    category: '销售分析',
    demo: false,
    requires: ['orders', 'products'],
    field_notes: {
      product_name: '商品名称',
      qty: '销量',
      amount: '销售额',
      order_cnt: '订单数',
    },
    dsl: {
      nodes: [
        n('start', 'start', '开始', {
          params: [
            { name: 'top_n', type: 'integer', required: false, default: 10, description: '返回条数' },
            { name: 'month', type: 'string', required: false, default: '', description: '月份过滤（YYYY-MM），留空查全部' },
          ],
        }),
        n('sql', 'sql_source', '商品销售聚合', {
          datasource_id: null,
          sql: `SELECT p.name AS product_name, p.category,
        SUM(o.qty) AS qty,
        SUM(o.amount) AS amount,
        COUNT(*) AS order_cnt
    FROM orders o
    JOIN products p ON p.id = o.product_id
    WHERE o.status = 'PAID' AND ({{month}} = '' OR o.order_month = {{month}})
    GROUP BY p.name, p.category`,
          params: { month: 'input.month' },
        }),
        n('sort', 'transform', '按销售额排序', { operation: 'sort', sort_by: [{ field: 'amount', order: 'desc' }] }),
        n('limit', 'transform', 'TopN 截取', { operation: 'limit', limit: 'input.top_n', offset: 0 }),
        n('out', 'output', '输出', {
          fields: [
            { field: 'product_name', as: 'product' },
            { field: 'category', as: 'category' },
            { field: 'qty', as: 'qty' },
            { field: 'amount', as: 'amount' },
            { field: 'order_cnt', as: 'order_cnt' },
          ],
        }),
      ],
      edges: [e('e1', 'start', 'sql'), e('e2', 'sql', 'sort'), e('e3', 'sort', 'limit'), e('e4', 'limit', 'out')],
    },
  },
  {
    key: 'reconcile',
    name: '数据对账',
    description: '进销存对账：按商品核对入库/出库数量与金额，标记账面库存异常',
    category: '对账稽核',
    demo: false,
    requires: ['products', 'purchase_in', 'sale_out'],
    field_notes: {
      in_qty: '累计入库数量',
      in_amount: '累计入库金额',
      out_qty: '累计出库数量',
      out_amount: '累计出库金额',
      stock: '账面库存（入库-出库）',
      amount_diff: '金额差异（入库金额-出库金额）',
      status: '对账状态：异常（账面库存为负）/ 正常',
    },
    dsl: {
      nodes: [
        n('start', 'start', '开始', {
          params: [
            { name: 'only_abnormal', type: 'boolean', required: false, default: false, description: 'true 时仅输出对账异常（账面库存为负）的商品' },
          ],
        }),
        n('sql', 'sql_source', '进销存对账查询', { datasource_id: null, sql: INVENTORY_RECONCILE_SQL, params: {} }),
        n('calc', 'transform', '计算差异', {
          operation: 'compute',
          expressions: [
            { as: 'stock', expr: 'in_qty - out_qty' },
            { as: 'amount_diff', expr: 'in_amount - out_amount' },
            { as: 'status', expr: "'异常' if stock < 0 else '正常'" },
          ],
        }),
        n('filter', 'transform', '异常过滤', {
          operation: 'filter',
          rules: [{ expr: "status == '异常' or only_abnormal == False" }],
        }),
        n('out', 'output', '输出', {
          fields: [
            { field: 'id', as: 'productId' },
            { field: 'name', as: 'name' },
            { field: 'in_qty', as: 'in_qty' },
            { field: 'out_qty', as: 'out_qty' },
            { field: 'stock', as: 'stock' },
            { field: 'in_amount', as: 'in_amount' },
            { field: 'out_amount', as: 'out_amount' },
            { field: 'amount_diff', as: 'diff' },
            { field: 'status', as: 'status' },
          ],
        }),
      ],
      edges: [e('e1', 'start', 'sql'), e('e2', 'sql', 'calc'), e('e3', 'calc', 'filter'), e('e4', 'filter', 'out')],
    },
  },
  {
    key: 'order-margin',
    name: '订单毛利',
    description: '订单×商品成本计算毛利与毛利率，按商品汇总排序（电商）',
    category: '销售分析',
    demo: false,
    requires: ['orders', 'products'],
    field_notes: {
      name: '商品名称',
      sales: '销售额',
      qty: '销量',
      margin: '毛利（销售额-成本）',
      margin_rate: '毛利率（%）',
    },
    dsl: {
      nodes: [
        n('start', 'start', '开始', {
          params: [
            { name: 'month', type: 'string', required: true, default: '2026-01', description: '统计月份（YYYY-MM）' },
          ],
        }),
        n('sql', 'sql_source', '订单明细', {
          datasource_id: null,
          sql: `SELECT id, product_id, user_id, qty, amount, status, order_month
FROM orders
WHERE status = 'PAID' AND order_month = '{{month}}'`,
          params: { month: 'input.month' },
        }),
        n('sql_p', 'sql_source', '商品目录', {
          datasource_id: null,
          sql: 'SELECT id, name, category, cost_price FROM products',
          params: {},
        }),
        n('map_p', 'transform', '类目映射', {
          operation: 'map',
          fields: [
            { field: 'id', as: 'pid' },
            { field: 'name', as: 'name' },
            { field: 'category', as: 'category' },
            { field: 'cost_price', as: 'cost_price' },
          ],
        }),
        n('join', 'join', '订单×商品', {
          left_node: 'sql',
          right_node: 'map_p',
          join_type: 'inner',
          left_key: 'product_id',
          right_key: 'pid',
          right_prefix: '',
        }),
        n('calc', 'script', '毛利计算', {
          expressions: [
            { as: 'cost', expr: 'cost_price * qty' },
            { as: 'margin', expr: 'amount - cost' },
            { as: 'margin_rate', expr: 'round(margin / amount * 100, 1)' },
          ],
        }),
        n('agg', 'transform', '按商品汇总', {
          operation: 'aggregate',
          group_by: ['name', 'category'],
          aggregations: [
            { field: 'amount', func: 'sum', as: 'sales' },
            { field: 'qty', func: 'sum', as: 'qty' },
            { field: 'margin', func: 'sum', as: 'margin' },
          ],
        }),
        n('sort', 'transform', '按毛利排序', { operation: 'sort', sort_by: [{ field: 'margin', order: 'desc' }] }),
        n('out', 'output', '输出', {
          fields: [
            { field: 'name', as: 'product' },
            { field: 'category', as: 'category' },
            { field: 'sales', as: 'sales' },
            { field: 'qty', as: 'qty' },
            { field: 'margin', as: 'margin' },
            { field: 'margin_rate', as: 'margin_rate' },
          ],
        }),
      ],
      edges: [
        e('e1', 'start', 'sql'),
        e('e2', 'start', 'sql_p'),
        e('e3', 'sql_p', 'map_p'),
        e('e4', 'sql', 'join'),
        e('e5', 'map_p', 'join'),
        e('e6', 'join', 'calc'),
        e('e7', 'calc', 'agg'),
        e('e8', 'agg', 'sort'),
        e('e9', 'sort', 'out'),
      ],
    },
  },
  /* ---------- 快速上手 ---------- */
  {
    key: 'query-filter-output',
    name: '通用查询骨架',
    description: '查询 → 过滤 → 输出 三步骨架，把 SQL 换成你的表即可',
    category: '快速上手',
    demo: false,
    requires: [],
    field_notes: {},
    dsl: {
      nodes: [
        n('start', 'start', '开始', { params: [] }),
        n('sql', 'sql_source', '数据查询', { datasource_id: null, sql: 'SELECT * FROM your_table', params: {} }),
        n('filter', 'transform', '数据转换', { operation: 'filter', rules: [{ expr: '' }] }),
        n('out', 'output', '输出', { fields: [] }),
      ],
      edges: [e('e1', 'start', 'sql'), e('e2', 'sql', 'filter'), e('e3', 'filter', 'out')],
    },
  },
  {
    key: 'constant-output',
    name: '常量数据演示',
    description: '无需数据源，常量数据 → 输出，立即试跑感受流程编排',
    category: '快速上手',
    demo: true,
    requires: [],
    field_notes: { name: '示例名称', amount: '示例金额' },
    dsl: {
      nodes: [
        n('constant', 'constant', '常量数据', {
          fields: ['name', 'amount'],
          rows: [
            { name: '示例', amount: 100 },
            { name: '示例二', amount: 200 },
          ],
        }),
        n('out', 'output', '输出', { fields: [] }),
      ],
      edges: [e('e1', 'constant', 'out')],
    },
  },
  {
    key: 'join-orders-users',
    name: '双表连接（订单 × 用户）',
    description: '两张表按 user_id 内连接，把用户姓名拼到订单上。',
    tags: ['连接', '入门'],
    category: '快速上手',
    demo: false,
    requires: [],
    field_notes: {},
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
    category: '快速上手',
    demo: false,
    requires: [],
    field_notes: {},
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
    description: '用 4 行水果订单计算销售额，再按商品汇总。可直接试运行，也可粘贴自己的 CSV。',
    tags: ['CSV', '示例'],
    category: '快速上手',
    demo: true,
    requires: [],
    field_notes: {},
    dsl: {
      nodes: [
        {
          id: 'n1',
          type: 'csv_source',
          label: 'CSV 数据',
          config: {
            csv_text: SALES_CSV.map((row) => row.join(',')).join('\n') + '\n',
            delimiter: ',',
            has_header: true,
          },
          position: pos(60, 120),
        },
        { id: 'n2', type: 'transform', label: '计算销售额', config: { operation: 'compute', expressions: [{ as: '销售额', expr: '销量 * 单价' }] }, position: pos(340, 120) },
        { id: 'n3', type: 'transform', label: '按商品汇总', config: { operation: 'aggregate', group_by: ['商品'], aggregations: [{ field: '销售额', func: 'sum', as: '总销售额' }] }, position: pos(620, 120) },
        { id: 'n4', type: 'output', label: '销售汇总表', config: { fields: [] }, position: pos(900, 120) },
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
    category: '快速上手',
    demo: false,
    requires: [],
    field_notes: {},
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

/** 按 key 取模板 */
export function getTemplate(key: string): FlowTemplate | undefined {
  return FLOW_TEMPLATES.find((t) => t.key === key)
}

/**
 * 深拷贝模板 DSL 并把 SQL 节点的占位数据源替换为所选数据源。
 * dsId 为 null 时保留占位（创建后手动配置）。
 */
export function bindTemplateDatasource(tpl: FlowTemplate, dsId: number | null): FlowDSL {
  const dsl: FlowDSL = JSON.parse(JSON.stringify(tpl.dsl))
  if (dsId != null) {
    for (const node of dsl.nodes) {
      if (node.type === 'sql_source') node.config.datasource_id = dsId
    }
  }
  dsl.field_notes = { ...tpl.field_notes }
  return dsl
}

/** 分类（保持展示顺序） */
export const TEMPLATE_CATEGORIES = ['销售分析', '库存管理', '用户分析', '对账稽核', '快速上手'] as const
