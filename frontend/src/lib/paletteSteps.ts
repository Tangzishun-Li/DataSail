import type { NodeCategory, NodeType } from '../types'
import { NODE_META } from '../types'
import { nodeDefaults } from './dsl'

// 拖放只传操作标识，配置由接收端生成，不从 DataTransfer 接受任意配置或字段。
export const PALETTE_STEP_MIME = 'application/datasail-step'

const PALETTE_STEPS = [
  { id: 'filter', label: '筛选行', keywords: '筛选数据 过滤行 条件过滤 保留行 排除行', hint: '设置条件，保留符合条件的行' },
  { id: 'map', label: '映射字段', keywords: '字段映射 选择字段 选择列 选列 重命名列 改列名 类型转换 转换类型 cast', hint: '选择要保留的列、改名或转换类型' },
  { id: 'compute', label: '计算一列', keywords: '字段计算 添加计算列 计算字段 新增列 新增一列 添加一列 派生列 公式 表达式', hint: '用公式生成新列，例如单价乘以数量' },
  { id: 'aggregate', label: '按列分组', keywords: '分组汇总 按字段分组 聚合 求和 合计 平均值 计数 group by groupby group_by sum avg count', hint: '选分组字段，再添加求和、计数等汇总规则' },
  { id: 'dedup', label: '去重', keywords: '按列去重 去除重复 删除重复行 去掉重复值 唯一值 distinct', hint: '按指定字段去重，留空时按整行去重' },
  { id: 'sort', label: '排序', keywords: '按列排序 升序 降序 从小到大 从大到小 order by', hint: '选择排序字段和升降顺序' },
] as const

export type PaletteStepId = (typeof PALETTE_STEPS)[number]['id']

export function paletteNodeData(type: NodeType, stepId?: string) {
  if (type === 'transform' && stepId) {
    const step = PALETTE_STEPS.find((item) => item.id === stepId)
    if (step) return { nodeType: type, label: step.label, config: { operation: step.id } }
  }
  return { nodeType: type, label: NODE_META[type].label, config: nodeDefaults(type) }
}

const NODE_KEYWORDS: Partial<Record<NodeType, string>> = {
  start: '请求参数 入参 传参',
  excel_source: '导入文件 导入Excel 导入CSV 上传文件 读取表格 电子表格 工作表 xlsx',
  csv_source: '粘贴表格 粘贴文本 粘贴CSV',
  sql_source: '数据库查询 连接数据库 读表',
  http_source: '接口请求 调用接口 请求接口 获取JSON',
  form_source: '表单提交 收集表单 问卷',
  constant: '手动输入 手工建表 固定值',
  join: '关联表 两表关联 合并两张表 合并表格 按列合并 横向合并 左连接 内连接 匹配字段 lookup',
  union: '追加行 拼接表 合并表格 合并多张表 纵向合并 并集',
  validate: '检查数据 数据检查 验证规则 缺失值 必填项 数据质量',
  window: '排名 行号 上一行',
  branch: '条件判断 分流',
  chart: '画图 可视化 生成图表',
  script: '写代码 编程',
  subflow: '复用流程 调用流程',
  notify: '发送通知 发消息',
  output: '返回结果 输出结果 导出数据 API响应',
  note: '添加说明 备注 注释',
}

// 高级操作中有些必须先指定真实列名才能保存。搜索时引导到原有配置入口。
const ADVANCED_OPERATIONS = [
  ['分页', 'limit 截取 前几行'],
  ['随机抽样', 'sample 取样'],
  ['行转列', 'pivot 透视表'],
  ['列转行', 'unpivot 逆透视'],
  ['展开嵌套', 'flatten 展开数组'],
  ['空值填充', 'fill 填充空值 补空值'],
  ['条件赋值', 'conditional case when'],
  ['分列展开', 'split_rows 拆分行'],
  ['滑动窗口', 'rolling 移动平均'],
  ['分组重编号', 'reindex 重新编号'],
]

export function searchPalette(query: string) {
  const terms = query.trim().normalize('NFKC').toLowerCase().split(/\s+/)
  const matches = (text: string) => {
    const normalized = text.toLowerCase()
    return terms.every((term) => normalized.includes(term))
  }
  const steps = PALETTE_STEPS.filter(({ id, label, keywords }) => matches(`${id} ${label} ${keywords}`))
  const advanced = !steps.length && terms[0] ? ADVANCED_OPERATIONS.filter((row) => matches(row.join(' '))) : []
  const exact = advanced.find(([, keywords]) => keywords.split(' ')[0] === terms.join(' '))
  const operation = exact?.[0] ?? (advanced.length === 1 ? advanced[0][0] : undefined)
  const groups: Record<NodeCategory, NodeType[]> = { input: [], process: [], output: [] }
  for (const type of Object.keys(NODE_META) as NodeType[]) {
    const meta = NODE_META[type]
    if ((type === 'transform' && advanced.length) || matches(`${type} ${meta.label} ${meta.description} ${NODE_KEYWORDS[type] ?? ''}`)) {
      groups[meta.category].push(type)
    }
  }
  return { groups, steps, operation }
}
