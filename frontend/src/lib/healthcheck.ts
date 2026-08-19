// 发布/试运行前「体检」：纯前端静态校验流程 DSL，返回问题列表。
// 校验项与后端 engine/validator.py + engine/dsl.py 的约束对齐：
//   孤立节点 / 输出节点缺失或未连线 / sql_source 数据源与 SQL /
//   开始节点未声明的参数引用 / 各节点必填配置项缺失 / 边引用 / 循环依赖。
// 分级：error = 结构性问题（会 422 或拿不到结果，阻断试运行/发布）；
//       warning = 潜在运行时问题（如未声明的参数引用——请求体可携带任意参数透传，仅提示）。
import type { FlowDSL, FlowNode } from '../types'
import { NODE_META } from '../types'

export type HealthSeverity = 'error' | 'warning'

export interface HealthIssue {
  /** 关联节点 id；null = 流程级问题（如缺少输出节点 / 边引用失效） */
  nodeId: string | null
  message: string
  severity: HealthSeverity
}

const IDENT_RE = /^[a-zA-Z_][a-zA-Z0-9_]*$/

/** 脏数据防御：未知节点类型按原 id 展示，不抛错 */
function nodeLabel(n: FlowNode): string {
  return n.label || NODE_META[n.type]?.label || n.type
}

/** 是否看起来像「请求参数引用」：input.xxx 或裸标识符（数字/带引号字符串按字面量放行） */
function paramRefOf(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const v = value.trim()
  const m = v.match(/^input\.([a-zA-Z_][a-zA-Z0-9_]*)$/)
  if (m) return m[1]
  // 裸标识符也可能是参数名（如 status）；数字/表达式按字面量处理
  if (IDENT_RE.test(v)) return v
  return null
}

/** 提取字符串模板里的 {{name}} 参数引用 */
function templateRefs(text: unknown): string[] {
  if (typeof text !== 'string') return []
  const out: string[] = []
  const re = /\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}/g
  let m: RegExpExecArray | null
  while ((m = re.exec(text))) out.push(m[1])
  return out
}

/**
 * 体检入口：返回问题列表（空数组 = 无问题）。
 * 每条问题带节点 id，供面板「点击定位」通过 datasail:focus-node 事件跳转画布。
 * @param knownDatasourceIds 已配置数据源 id 集合（可选；提供时校验 sql_source 数据源引用）
 */
export function checkFlowHealth(dsl: FlowDSL, knownDatasourceIds?: Set<number>): HealthIssue[] {
  const issues: HealthIssue[] = []
  const nodes = dsl.nodes ?? []
  const edges = dsl.edges ?? []

  if (nodes.length === 0) {
    issues.push({ nodeId: null, severity: 'error', message: '流程为空：还没有任何节点' })
    return issues
  }

  const idSet = new Set(nodes.map((n) => n.id))
  const inEdges = new Map<string, string[]>(nodes.map((n) => [n.id, []]))
  const outEdges = new Map<string, string[]>(nodes.map((n) => [n.id, []]))

  // 边引用合法性 + 入/出边索引（脏数据防御：边的两端必须真实存在）
  for (const e of edges) {
    if (!idSet.has(e.source)) issues.push({ nodeId: null, severity: 'error', message: `连线 ${e.id} 引用了不存在的节点（源 ${e.source}）` })
    if (!idSet.has(e.target)) issues.push({ nodeId: null, severity: 'error', message: `连线 ${e.id} 引用了不存在的节点（目标 ${e.target}）` })
    if (idSet.has(e.source) && idSet.has(e.target)) {
      inEdges.get(e.target)!.push(e.source)
      outEdges.get(e.source)!.push(e.target)
    }
  }

  // 循环依赖（Kahn 拓扑检测，与后端 validator 对齐）
  const indeg = new Map(nodes.map((n) => [n.id, (inEdges.get(n.id) ?? []).length]))
  const queue = nodes.filter((n) => indeg.get(n.id) === 0).map((n) => n.id)
  const order: string[] = []
  while (queue.length) {
    const cur = queue.shift()!
    order.push(cur)
    for (const t of outEdges.get(cur) ?? []) {
      indeg.set(t, indeg.get(t)! - 1)
      if (indeg.get(t) === 0) queue.push(t)
    }
  }
  if (order.length !== nodes.length) {
    const cyc = nodes.filter((n) => !order.includes(n.id)).map((n) => nodeLabel(n))
    issues.push({ nodeId: null, severity: 'error', message: `流程存在循环依赖，涉及节点：${cyc.join('、')}` })
  }

  // 输出节点：缺失 / 未连线
  const outputs = nodes.filter((n) => n.type === 'output')
  if (outputs.length === 0) {
    issues.push({ nodeId: null, severity: 'error', message: '缺少输出节点：流程没有「输出」节点，试运行拿不到结果' })
  }
  for (const o of outputs) {
    if ((inEdges.get(o.id) ?? []).length === 0) {
      issues.push({ nodeId: o.id, severity: 'error', message: '输出节点未连接上游，不会有任何数据流到输出' })
    }
  }

  // 开始节点声明的参数名（供「引用未声明」校验）
  const startNode = nodes.find((n) => n.type === 'start')
  const declared = new Set<string>()
  for (const p of (startNode?.config?.params as Array<{ name?: string }> | undefined) ?? []) {
    const name = typeof p?.name === 'string' ? p.name.trim() : ''
    if (name) declared.add(name)
  }
  const undeclared = (ref: string) => `引用了未声明的参数「${ref}」：开始节点未声明，节点参数映射也没有`

  // 每个节点：孤立检测 + 必填配置项
  const PROCESS_TYPES = new Set(['join', 'union', 'transform', 'script', 'branch', 'validate', 'window'])
  for (const n of nodes) {
    // 便签节点不参与数据流执行：跳过全部检查
    if (n.type === 'note') continue
    // Run32-C：禁用节点引擎跳过执行（输出空帧），必填/连线检查一并跳过（不阻塞保存/试运行）；
    // 兼容 Run21-D 遗留 enabled=false
    if (n.disabled === true || n.enabled === false) continue
    const ins = inEdges.get(n.id) ?? []
    const outs = outEdges.get(n.id) ?? []
    const label = nodeLabel(n)

    // 孤立节点：没有任何连线即不参与执行（start 无入边、output 无出边是常态，但零边仍是死的）
    if (ins.length === 0 && outs.length === 0) {
      issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」是孤立节点：没有任何连线，不会参与执行` })
    } else {
      // 非输出节点必须有出边，否则执行结果无处可去
      if (n.type !== 'output' && outs.length === 0) {
        issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」没有出边：执行结果无处可去` })
      }
      // 处理类节点必须有入边（join 例外：左/右表由配置引用，连线非必需）
      if (PROCESS_TYPES.has(n.type) && n.type !== 'join' && ins.length === 0) {
        issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」没有上游数据，永远不会执行` })
      }
    }

    switch (n.type) {
      case 'sql_source': {
        const cfg = n.config ?? {}
        // W8：示例数据（mock）模式不连库——数据源/SQL/参数映射均不参与运行，跳过对应体检
        if (Number(cfg.mock_rows ?? 0) > 0) break
        if (cfg.datasource_id == null || cfg.datasource_id === '') {
          issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」未选择数据源` })
        } else if (knownDatasourceIds && !knownDatasourceIds.has(Number(cfg.datasource_id))) {
          issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」引用的数据源 #${cfg.datasource_id} 不存在（可能已被删除）` })
        }
        const sql = typeof cfg.sql === 'string' ? cfg.sql.trim() : ''
        if (!sql) {
          issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」的 SQL 为空` })
        } else {
          checkTemplateRefs(issues, n, sql, declared, cfg.params, 'SQL')
          for (const err of checkSqlSyntax(sql)) {
            issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」的${err}` })
          }
        }
        checkParamMap(issues, n, cfg.params, declared)
        break
      }
      case 'http_source': {
        const cfg = n.config ?? {}
        const url = typeof cfg.url === 'string' ? cfg.url.trim() : ''
        if (!url) {
          issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」的请求 URL 为空` })
        } else {
          checkTemplateRefs(issues, n, url, declared, cfg.params, 'URL')
        }
        for (const [k, v] of Object.entries((cfg.headers as Record<string, unknown>) ?? {})) {
          checkTemplateRefs(issues, n, typeof v === 'string' ? v : String(v ?? ''), declared, cfg.params, `请求头 ${k}`)
        }
        if (typeof cfg.body === 'string' && cfg.body.trim()) {
          checkTemplateRefs(issues, n, cfg.body, declared, cfg.params, '请求体')
        }
        checkParamMap(issues, n, cfg.params, declared)
        break
      }
      case 'csv_source': {
        const csv = typeof n.config?.csv_text === 'string' ? n.config.csv_text.trim() : ''
        if (!csv) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」的 CSV 文本为空` })
        break
      }
      case 'excel_source': {
        const fileId = n.config?.file_id
        if (fileId == null || fileId === '') {
          issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」未上传 Excel/CSV 文件` })
        }
        break
      }
      case 'join': {
        const cfg = n.config ?? {}
        for (const [key, role] of [
          ['left_node', '左表'],
          ['right_node', '右表'],
        ] as const) {
          const ref = cfg[key]
          if (!ref) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」未选择${role}（${key} 为空）` })
          else if (!idSet.has(ref)) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」的${role}引用节点 ${ref} 不存在` })
        }
        for (const [key, role] of [
          ['left_key', '左表连接键'],
          ['right_key', '右表连接键'],
        ] as const) {
          const v = typeof cfg[key] === 'string' ? cfg[key].trim() : ''
          if (!v) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」的${role}为空` })
        }
        break
      }
      case 'transform': {
        const cfg = n.config ?? {}
        const op = cfg.operation
        if (op === 'filter') {
          for (const r of (cfg.rules ?? []) as Array<{ expr?: string; field?: string }>) {
            if (!r || (!r.expr?.trim() && !r.field?.trim())) {
              issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」有未填写的过滤规则（需要 expr 或 field/op/value）` })
            }
          }
          for (const r of (cfg.rules ?? []) as Array<{ expr?: string }>) {
            checkExprRefs(issues, n, r?.expr, declared)
          }
        } else if (op === 'map') {
          for (const f of (cfg.fields ?? []) as Array<{ field?: string }>) {
            if (!f?.field?.trim()) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」有缺少字段名的映射项` })
          }
        } else if (op === 'aggregate') {
          for (const a of (cfg.aggregations ?? []) as Array<{ field?: string; func?: string }>) {
            if (!a?.field?.trim()) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」有缺少字段名的聚合项` })
          }
        } else if (op === 'compute') {
          for (const e of (cfg.expressions ?? []) as Array<{ as?: string; expr?: string }>) {
            if (!e?.as?.trim() || !e?.expr?.trim()) {
              issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」有未填写的计算表达式（需要 as + expr）` })
            }
            checkExprRefs(issues, n, e?.expr, declared)
            if (typeof e?.expr === 'string' && e.expr.trim()) {
              const bracketErr = checkBracketBalance(e.expr)
              if (bracketErr) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」的表达式「${e.as}」${bracketErr}` })
            }
          }
        } else if (op === 'sort') {
          for (const s of (cfg.sort_by ?? []) as Array<{ field?: string }>) {
            if (!s?.field?.trim()) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」有缺少字段名的排序项` })
          }
        } else if (op === 'sample') {
          // Run57-C 随机抽样：n/pct 至少一个、非负整数、pct≤100（与 PropertyPanel 同口径）
          const hasN = cfg.n !== undefined && cfg.n !== null && cfg.n !== ''
          const hasP = cfg.pct !== undefined && cfg.pct !== null && cfg.pct !== ''
          if (!hasN && !hasP) {
            issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」随机抽样需要填写行数 n 或比例 pct（至少一个）` })
          } else if (hasN && (cfg.n < 0 || !Number.isInteger(Number(cfg.n)))) {
            issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」随机抽样的行数 n 需要是非负整数` })
          } else if (hasP && (cfg.pct < 0 || cfg.pct > 100)) {
            issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」随机抽样的比例 pct 需要在 0-100 之间` })
          }
        } else if (op === 'pivot') {
          // Run59-A 行转列：pivot_field/value_field 必填（与 PropertyPanel/后端同口径）
          if (!String(cfg.pivot_field ?? '').trim()) {
            issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」行转列需要选择做列头的字段（pivot_field）` })
          }
          if (!String(cfg.value_field ?? '').trim()) {
            issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」行转列需要选择做值的字段（value_field）` })
          }
        } else if (op === 'unpivot') {
          // Run59-A 列转行：value_fields 非空（与 PropertyPanel/后端同口径）
          if (!Array.isArray(cfg.value_fields) || cfg.value_fields.length === 0) {
            issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」列转行需要选择要展开的字段（value_fields）` })
          }
        } else if (op === 'flatten') {
          // Run59-C 展开嵌套：separator 非空（与后端 TransformConfig validator 同口径）
          const sep = cfg.flatten_separator ?? '.'
          if (typeof sep === 'string' && sep.trim() === '') {
            issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」展开嵌套的分隔符 separator 不能为空` })
          }
        } else if (op === 'fill') {
          // Run60-B 空值填充：至少一个字段（与后端 TransformConfig validator 同口径）
          const fills = cfg.fill_fields ?? []
          if (!Array.isArray(fills) || fills.length === 0) {
            issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」空值填充需要至少添加一个字段` })
          } else {
            for (const f of fills as Array<{ field?: string }>) {
              if (!f?.field?.trim()) {
                issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」空值填充的字段名不能为空` })
              }
            }
          }
        }
        // limit 支持表达式（如 input.top_n）——按参数引用校验
        if (typeof cfg.limit === 'string' && cfg.limit.trim()) {
          const ref = paramRefOf(cfg.limit)
          if (ref && !declared.has(ref)) issues.push({ nodeId: n.id, severity: 'warning', message: `「${label}」的 limit 表达式${undeclared(ref)}` })
        }
        break
      }
      case 'branch': {
        const cfg = n.config ?? {}
        const cond = typeof cfg.condition === 'string' ? cfg.condition.trim() : ''
        if (!cond) {
          issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」的条件表达式为空` })
        } else {
          checkExprRefs(issues, n, cond, declared)
          const bracketErr = checkBracketBalance(cond)
          if (bracketErr) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」的条件表达式${bracketErr}` })
        }
        for (const src of Object.values((cfg.variables as Record<string, unknown>) ?? {})) {
          const ref = paramRefOf(src)
          if (ref && !declared.has(ref)) issues.push({ nodeId: n.id, severity: 'warning', message: `「${label}」的变量映射${undeclared(ref)}` })
        }
        break
      }
      case 'script': {
        // Run40-A：code 模式（多行 Python）优先；旧版 expressions 模式按原逻辑体检
        const code = (n.config?.code ?? '') as string
        if (code.trim()) break
        for (const e of (n.config?.expressions ?? []) as Array<{ as?: string; expr?: string }>) {
          if (!e?.as?.trim() || !e?.expr?.trim()) {
            issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」有未填写的计算表达式（需要 as + expr）` })
          }
          checkExprRefs(issues, n, e?.expr, declared)
        }
        break
      }
      case 'validate': {
        const cfg = n.config ?? {}
        const rules = (cfg.rules ?? []) as Array<{ field?: string }>
        if (rules.length === 0) {
          issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」没有配置任何校验规则` })
        }
        for (const r of rules) {
          if (!r?.field?.trim()) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」有缺少字段名的校验规则` })
        }
        break
      }
      case 'window': {
        for (const s of (n.config?.order_by ?? []) as Array<{ field?: string }>) {
          if (!s?.field?.trim()) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」有缺少字段名的排序项` })
        }
        break
      }
      case 'subflow': {
        // B5 子流程：未选目标流程 = 死节点；引用环由后端保存校验把关（这里查得到）
        const target = (n.config ?? {}).target_flow_id
        if (target == null || target === '') {
          issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」未选择目标流程` })
        }
        break
      }
      case 'output': {
        for (const f of (n.config?.fields ?? []) as Array<{ field?: string }>) {
          if (!f?.field?.trim()) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」有缺少字段名的输出项` })
        }
        break
      }
      case 'start': {
        const seen = new Set<string>()
        for (const p of (n.config?.params ?? []) as Array<{ name?: string }>) {
          const name = typeof p?.name === 'string' ? p.name.trim() : ''
          if (!name) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」有未命名的参数（参数名不能为空）` })
          else if (seen.has(name)) issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」的参数名重复：${name}` })
          seen.add(name)
        }
        break
      }
      case 'notify': {
        const cfg = n.config ?? {}
        const url = typeof cfg.url === 'string' ? cfg.url.trim() : ''
        if (!url) {
          issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」的 Webhook URL 为空` })
        } else {
          checkTemplateRefs(issues, n, url, declared, cfg.params, 'Webhook URL')
        }
        const tpl = typeof cfg.template === 'string' ? cfg.template.trim() : ''
        if (!tpl) {
          issues.push({ nodeId: n.id, severity: 'error', message: `「${label}」的消息模板为空` })
        } else {
          checkTemplateRefs(issues, n, tpl, declared, cfg.params, '消息模板')
        }
        break
      }
      default:
        break
    }
  }

  return issues
}

/** {{name}} 模板引用：name 必须在开始节点声明，或在节点自己的参数映射里 */
function checkTemplateRefs(
  issues: HealthIssue[],
  n: FlowNode,
  text: string,
  declared: Set<string>,
  paramMap: unknown,
  where: string
) {
  for (const name of templateRefs(text)) {
    if (declared.has(name)) continue
    const map = (paramMap ?? {}) as Record<string, unknown>
    if (map[name] !== undefined) continue // 节点自己有映射 → 再查映射值
    issues.push({
      nodeId: n.id,
      severity: 'warning',
      message: `「${nodeLabel(n)}」的${where}引用了未声明的参数 {{${name}}}（开始节点未声明）`,
    })
  }
}

/** 参数映射（sql_source.params / http_source.params）：值 input.xxx 或裸标识符必须已声明 */
function checkParamMap(issues: HealthIssue[], n: FlowNode, paramMap: unknown, declared: Set<string>) {
  for (const [k, v] of Object.entries((paramMap ?? {}) as Record<string, unknown>)) {
    const ref = paramRefOf(v)
    if (ref && !declared.has(ref)) {
      issues.push({ nodeId: n.id, severity: 'warning', message: `「${nodeLabel(n)}」的参数映射 ${k} → ${v} 引用了未声明的参数「${ref}」（开始节点未声明）` })
    }
  }
}

/** 表达式里的 input.xxx 引用（过滤/计算/分支条件/脚本表达式） */
function checkExprRefs(issues: HealthIssue[], n: FlowNode, expr: unknown, declared: Set<string>) {
  if (typeof expr !== 'string') return
  const re = /input\.([a-zA-Z_][a-zA-Z0-9_]*)/g
  let m: RegExpExecArray | null
  while ((m = re.exec(expr))) {
    if (!declared.has(m[1])) {
      issues.push({ nodeId: n.id, severity: 'warning', message: `「${nodeLabel(n)}」的表达式引用了未声明的参数 input.${m[1]}（开始节点未声明）` })
    }
  }
}

/** Run61-D：括号/方括号/花括号/引号配对检测（忽略引号内的字符） */
function checkBracketBalance(text: string): string | null {
  const stack: string[] = []
  const pairs: Record<string, string> = { ')': '(', ']': '[', '}': '{' }
  let inSingleQuote = false
  let inDoubleQuote = false
  let inBacktick = false
  for (const ch of text) {
    if (ch === "'" && !inDoubleQuote && !inBacktick) { inSingleQuote = !inSingleQuote; continue }
    if (ch === '"' && !inSingleQuote && !inBacktick) { inDoubleQuote = !inDoubleQuote; continue }
    if (ch === '`' && !inSingleQuote && !inDoubleQuote) { inBacktick = !inBacktick; continue }
    if (inSingleQuote || inDoubleQuote || inBacktick) continue
    if (ch === '(' || ch === '[' || ch === '{') stack.push(ch)
    else if (ch === ')' || ch === ']' || ch === '}') {
      const expected = pairs[ch]
      if (!stack.length || stack[stack.length - 1] !== expected) return `多余的「${ch}」`
      stack.pop()
    }
  }
  if (inSingleQuote) return '未闭合的单引号'
  if (inDoubleQuote) return '未闭合的双引号'
  if (inBacktick) return '未闭合的反引号'
  if (stack.length) return `${stack.length} 个未闭合的「${stack[stack.length - 1]}」`
  return null
}

/** Run61-D：SQL 基本语法校验（引号/括号配对 + SELECT 关键字存在） */
function checkSqlSyntax(text: string): string[] {
  const errs: string[] = []
  const bracketErr = checkBracketBalance(text)
  if (bracketErr) errs.push(`SQL ${bracketErr}`)
  if (!/\bSELECT\b/i.test(text)) errs.push('SQL 缺少 SELECT 关键字')
  return errs
}
