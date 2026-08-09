#!/usr/bin/env node
// C3 流程模板库端到端验证：每个场景模板 → 绑定演示数据源 → 创建流程 → 试运行 → 断言有结果 → 清理。
// 运行方式（node ≥22.6，type stripping）：
//   node --experimental-strip-types scripts/verify_templates.mjs
import { FLOW_TEMPLATES, bindTemplateDatasource } from '../frontend/src/lib/templates.ts'

const BASE = process.env.DATASAIL_BASE ?? 'http://127.0.0.1:8000'

async function api(path, { method = 'GET', body, token } = {}) {
  const res = await fetch(BASE + path, {
    method,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await res.text()
  let data = null
  try { data = text ? JSON.parse(text) : null } catch { data = text }
  if (!res.ok) throw new Error(`${method} ${path} → HTTP ${res.status}: ${text.slice(0, 200)}`)
  return data
}

const INVENTORY_DB = new URL('../examples/inventory/inventory.db', import.meta.url).pathname
const ECOMMERCE_DB = new URL('../examples/ecommerce/ecommerce.db', import.meta.url).pathname

// 模板 → 演示数据源（进销存 / 电商）
const DS_FOR = {
  'sales-daily': 'ecommerce',
  'sales-monthly': 'inventory',
  'stock-query': 'inventory',
  'stock-alert': 'inventory',
  'user-retention': 'ecommerce',
  'topn-analysis': 'ecommerce',
  reconcile: 'inventory',
  'order-margin': 'ecommerce',
  'query-filter-output': null, // 通用骨架：SQL 占位表，仅验证创建
  'constant-output': null, // 演示模板：无需数据源
}

async function main() {
  console.log(`== C3 模板库验证 @ ${BASE} ==`)
  const login = await api('/api/auth/login', { method: 'POST', body: { username: 'admin', password: 'admin123' } })
  const token = login.access_token
  const h = { token }

  // 1. 建两个演示数据源
  const dsIds = {}
  for (const [kind, dbPath] of [['inventory', INVENTORY_DB], ['ecommerce', ECOMMERCE_DB]]) {
    const r = await api('/api/datasources', {
      method: 'POST',
      body: { name: `C3验证-${kind}`, db_type: 'sqlite', host: '', port: 0, database: '', username: '', password: '', options: { path: dbPath } },
      ...h,
    })
    dsIds[kind] = r.id
    await api(`/api/datasources/${r.id}/test`, { method: 'POST', ...h })
    console.log(`  [ok] 数据源 ${kind} #${r.id}`)
  }

  const created = { flows: [], datasources: Object.values(dsIds) }
  const results = []
  let failed = 0

  // 2. 模板清单自检
  const cats = new Set(FLOW_TEMPLATES.map((t) => t.category))
  console.log(`  [ok] 模板库共 ${FLOW_TEMPLATES.length} 个，分类：${[...cats].join(' / ')}`)
  const keys = new Set(FLOW_TEMPLATES.map((t) => t.key))
  if (keys.size !== FLOW_TEMPLATES.length) throw new Error('模板 key 重复！')
  for (const t of FLOW_TEMPLATES) {
    const ids = t.dsl.nodes.map((x) => x.id)
    if (new Set(ids).size !== ids.length) throw new Error(`模板 ${t.key} 节点 id 重复！`)
    // 验收：模板带字段字典/备注（骨架模板允许为空，场景模板必须有）
    if (t.requires.length > 0 && !Object.keys(t.field_notes).length) throw new Error(`模板 ${t.key} 缺字段字典！`)
  }
  console.log('  [ok] 模板结构自检通过（key 唯一 / 节点 id 唯一 / 字段字典齐全）')

  // 3. 逐模板验证
  for (const tpl of FLOW_TEMPLATES) {
    const dsKind = DS_FOR[tpl.key]
    const dsId = dsKind ? dsIds[dsKind] : null
    const dsl = bindTemplateDatasource(tpl, dsId)

    // SQL 节点应已绑定（骨架/演示模板除外）
    for (const node of dsl.nodes) {
      if (node.type === 'sql_source' && dsKind && node.config.datasource_id !== dsId) {
        throw new Error(`模板 ${tpl.key} 的 SQL 节点未绑定数据源 ${dsId}`)
      }
    }

    const flow = await api('/api/flows', {
      method: 'POST',
      body: { name: `C3验证-${tpl.key}`, description: tpl.description, dsl },
      ...h,
    })
    created.flows.push(flow.id)

    if (dsKind === null && tpl.key !== 'constant-output') {
      console.log(`  [ok] ${tpl.name.padEnd(8)} 创建 #${flow.id}（骨架模板，跳过试运行）`)
      results.push({ tpl: tpl.key, rows: 0, note: 'skeleton' })
      continue
    }

    const run = await api(`/api/flows/${flow.id}/debug-run`, { method: 'POST', body: { params: {} }, ...h })
    const out = run.output
    const rows = out?.records?.length ?? 0
    const ok = run.error === undefined || run.error === null
    const pass = ok && rows > 0
    if (!pass) failed++
    console.log(`  [${pass ? 'ok' : 'FAIL'}] ${tpl.name.padEnd(8)} ${rows} 行 ${run.duration_ms}ms${run.error ? `  error=${String(run.error).slice(0, 80)}` : ''}`)
    results.push({ tpl: tpl.key, rows, ok: pass, error: run.error ?? null })
  }

  // 4. 清理
  for (const id of created.flows) await api(`/api/flows/${id}`, { method: 'DELETE', ...h }).catch(() => {})
  for (const id of created.datasources) await api(`/api/datasources/${id}`, { method: 'DELETE', ...h }).catch(() => {})
  console.log(`  [ok] 已清理 ${created.flows.length} 个流程 / ${created.datasources.length} 个数据源`)

  if (failed > 0) {
    console.error(`\n[失败] ${failed} 个模板未通过`)
    process.exit(1)
  }
  console.log('\n[done] 全部模板通过：任一模板 → 绑数据源 → 创建 → 试运行出结果')
}

main().catch((err) => {
  console.error(`\n[失败] ${err.message}`)
  process.exit(1)
})
