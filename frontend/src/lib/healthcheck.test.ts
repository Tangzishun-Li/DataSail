/**
 * healthcheck.test.ts — Run61-D 各新增检查项的内联单元测试。
 *
 * 用法：npx tsx frontend/src/lib/healthcheck.test.ts
 */
import { checkFlowHealth } from './healthcheck'
import type { FlowDSL } from '../types'

let passed = 0
let failed = 0

function assert(name: string, ok: boolean, detail = '') {
  if (ok) {
    passed++
    console.log(`  PASS ${name}`)
  } else {
    failed++
    console.log(`  FAIL ${name}${detail ? ' [' + detail + ']' : ''}`)
  }
}

function dsl(nodes: FlowDSL['nodes'], edges: FlowDSL['edges'] = []): FlowDSL {
  return { nodes: nodes as any, edges: edges as any }
}

// ---------- 辅助：构造各类问题节点 ----------

const OUTPUT = { id: 'out', type: 'output' as const, label: '输出', config: { fields: [] } }
const START = { id: 'start', type: 'start' as const, label: '开始', config: { params: [] } }
const EDGE = (s: string, t: string) => ({ id: `e_${s}_${t}`, source: s, target: t })

// ====================================================================
// 1. SQL 语法：未闭合引号
// ====================================================================
{
  const bad = dsl([
    START,
    { id: 'n1', type: 'sql_source', label: 'SQL', config: { datasource_id: 1, sql: "SELECT * FROM t WHERE name = 'hello" } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(bad)
  assert('SQL 未闭合单引号 → 检测到', issues.some(i => i.nodeId === 'n1' && i.message.includes('未闭合')), issues.map(i => i.message).join('; '))
}

// ====================================================================
// 2. SQL 语法：未闭合括号
// ====================================================================
{
  const bad = dsl([
    START,
    { id: 'n1', type: 'sql_source', label: 'SQL', config: { datasource_id: 1, sql: 'SELECT (id, name FROM t' } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(bad)
  assert('SQL 未闭合括号 → 检测到', issues.some(i => i.nodeId === 'n1' && i.message.includes('未闭合')), issues.map(i => i.message).join('; '))
}

// ====================================================================
// 3. SQL 语法：缺少 SELECT
// ====================================================================
{
  const bad = dsl([
    START,
    { id: 'n1', type: 'sql_source', label: 'SQL', config: { datasource_id: 1, sql: 'INSERT INTO t VALUES (1)' } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(bad)
  assert('SQL 缺少 SELECT → 检测到', issues.some(i => i.nodeId === 'n1' && i.message.includes('SELECT')), issues.map(i => i.message).join('; '))
}

// ====================================================================
// 4. SQL 合法：无语法问题
// ====================================================================
{
  const good = dsl([
    START,
    { id: 'n1', type: 'sql_source', label: 'SQL', config: { datasource_id: 1, sql: 'SELECT id, name FROM users WHERE age > 18' } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(good)
  const sqlIssues = issues.filter(i => i.nodeId === 'n1' && (i.message.includes('未闭合') || i.message.includes('SELECT')))
  assert('SQL 合法 → 无语法问题', sqlIssues.length === 0, sqlIssues.map(i => i.message).join('; '))
}

// ====================================================================
// 5. SQL 合法：SELECT 关键字在字符串中不误报
// ====================================================================
{
  const good = dsl([
    START,
    { id: 'n1', type: 'sql_source', label: 'SQL', config: { datasource_id: 1, sql: "SELECT * FROM t WHERE name = 'SELECT_test'" } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(good)
  const sqlIssues = issues.filter(i => i.nodeId === 'n1' && i.message.includes('SELECT'))
  assert('SQL SELECT 在引号内不误报', sqlIssues.length === 0, sqlIssues.map(i => i.message).join('; '))
}

// ====================================================================
// 6. 数据源 ID 不存在
// ====================================================================
{
  const bad = dsl([
    START,
    { id: 'n1', type: 'sql_source', label: 'SQL', config: { datasource_id: 99, sql: 'SELECT 1' } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const known = new Set([1, 2, 3])
  const issues = checkFlowHealth(bad, known)
  assert('数据源 ID 99 不在已知列表 → 检测到', issues.some(i => i.nodeId === 'n1' && i.message.includes('#99')), issues.map(i => i.message).join('; '))
}

// ====================================================================
// 7. 数据源 ID 存在 → 无额外问题
// ====================================================================
{
  const good = dsl([
    START,
    { id: 'n1', type: 'sql_source', label: 'SQL', config: { datasource_id: 2, sql: 'SELECT 1' } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const known = new Set([1, 2, 3])
  const issues = checkFlowHealth(good, known)
  const dsIssues = issues.filter(i => i.nodeId === 'n1' && i.message.includes('不存在'))
  assert('数据源 ID 2 存在 → 无问题', dsIssues.length === 0, dsIssues.map(i => i.message).join('; '))
}

// ====================================================================
// 8. 无数据源列表时跳过检查（向后兼容）
// ====================================================================
{
  const ok = dsl([
    START,
    { id: 'n1', type: 'sql_source', label: 'SQL', config: { datasource_id: 999, sql: 'SELECT 1' } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(ok) // 不传 knownDatasourceIds
  const dsIssues = issues.filter(i => i.message.includes('不存在'))
  assert('不传数据源列表 → 跳过存在性检查', dsIssues.length === 0, dsIssues.map(i => i.message).join('; '))
}

// ====================================================================
// 9. transform compute：括号不匹配
// ====================================================================
{
  const bad = dsl([
    START,
    { id: 'n1', type: 'transform', label: '计算', config: { operation: 'compute', expressions: [{ as: 'result', expr: '(a + b * (c - d)' }] } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(bad)
  assert('compute 表达式括号不匹配 → 检测到', issues.some(i => i.nodeId === 'n1' && i.message.includes('未闭合')), issues.map(i => i.message).join('; '))
}

// ====================================================================
// 10. transform compute：方括号不匹配
// ====================================================================
{
  const bad = dsl([
    START,
    { id: 'n1', type: 'transform', label: '计算', config: { operation: 'compute', expressions: [{ as: 'result', expr: 'arr[0 + arr[1]' }] } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(bad)
  assert('compute 表达式方括号不匹配 → 检测到', issues.some(i => i.nodeId === 'n1' && i.message.includes('未闭合')), issues.map(i => i.message).join('; '))
}

// ====================================================================
// 11. transform compute：括号匹配无问题
// ====================================================================
{
  const good = dsl([
    START,
    { id: 'n1', type: 'transform', label: '计算', config: { operation: 'compute', expressions: [{ as: 'result', expr: 'a + (b * (c - d))' }] } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(good)
  const bracketIssues = issues.filter(i => i.nodeId === 'n1' && (i.message.includes('未闭合') || i.message.includes('多余')))
  assert('compute 表达式括号匹配 → 无问题', bracketIssues.length === 0, bracketIssues.map(i => i.message).join('; '))
}

// ====================================================================
// 12. branch：条件为空
// ====================================================================
{
  const bad = dsl([
    START,
    { id: 'n1', type: 'branch', label: '分支', config: { condition: '' } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(bad)
  assert('branch 条件为空 → 检测到', issues.some(i => i.nodeId === 'n1' && i.message.includes('条件表达式为空')), issues.map(i => i.message).join('; '))
}

// ====================================================================
// 13. branch：条件括号不匹配
// ====================================================================
{
  const bad = dsl([
    START,
    { id: 'n1', type: 'branch', label: '分支', config: { condition: '(a > 1 AND b < (c + d)' } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(bad)
  assert('branch 条件括号不匹配 → 检测到', issues.some(i => i.nodeId === 'n1' && i.message.includes('未闭合')), issues.map(i => i.message).join('; '))
}

// ====================================================================
// 14. notify：URL 为空
// ====================================================================
{
  const bad = dsl([
    START,
    { id: 'n1', type: 'notify', label: '推送', config: { channel: 'wecom', url: '', template: 'hello' } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(bad)
  assert('notify URL 为空 → 检测到', issues.some(i => i.nodeId === 'n1' && i.message.includes('Webhook URL 为空')), issues.map(i => i.message).join('; '))
}

// ====================================================================
// 15. notify：模板为空
// ====================================================================
{
  const bad = dsl([
    START,
    { id: 'n1', type: 'notify', label: '推送', config: { channel: 'wecom', url: 'https://example.com/hook', template: '' } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(bad)
  assert('notify 模板为空 → 检测到', issues.some(i => i.nodeId === 'n1' && i.message.includes('消息模板为空')), issues.map(i => i.message).join('; '))
}

// ====================================================================
// 16. notify：URL 和模板都有效 → 无问题
// ====================================================================
{
  const good = dsl([
    START,
    { id: 'n1', type: 'notify', label: '推送', config: { channel: 'wecom', url: 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc', template: '库存告警' } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(good)
  const notifyIssues = issues.filter(i => i.nodeId === 'n1')
  assert('notify URL + 模板有效 → 无问题', notifyIssues.length === 0, notifyIssues.map(i => i.message).join('; '))
}

// ====================================================================
// 17. validate：rules 为空
// ====================================================================
{
  const bad = dsl([
    START,
    { id: 'n1', type: 'validate', label: '校验', config: { rules: [] } },
    OUTPUT,
  ], [EDGE('start', 'n1'), EDGE('n1', 'out')])
  const issues = checkFlowHealth(bad)
  assert('validate rules 为空 → 检测到', issues.some(i => i.nodeId === 'n1' && i.message.includes('没有配置任何校验规则')), issues.map(i => i.message).join('; '))
}

// ====================================================================
// 总结
// ====================================================================
console.log(`\n  TOTAL ${passed + failed}  PASSED ${passed}  FAILED ${failed}`)
if (failed) process.exit(1)
