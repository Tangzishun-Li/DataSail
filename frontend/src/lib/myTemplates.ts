// 我的模板库（Run38-E）：用户把当前流程沉淀为模板 → localStorage 持久化。
// 与内置模板同构（FlowTemplate），getAllTemplates() 合并导出（我的在前）；
// 容量上限 20 个（超出由调用方 toast 提示），key 前缀 "my-template-" + 时间戳。
import type { FlowDSL } from '../types'
import type { FlowTemplate } from './templates'
import { FLOW_TEMPLATES } from './templates'

export const MY_TEMPLATE_CATEGORY = '我的模板'
export const MY_TEMPLATE_LIMIT = 20
const STORAGE_KEY = 'ds_my_templates_v1'
const KEY_PREFIX = 'my-template-'

export type SaveMyTemplateResult = { ok: true; key: string } | { ok: false; reason: 'limit' | 'storage' }

/** 读取全部用户模板（损坏/越界数据静默丢弃，返回内置同构数组） */
export function listMyTemplates(): FlowTemplate[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return []
    const arr = JSON.parse(raw)
    if (!Array.isArray(arr)) return []
    return arr.filter(
      (t): t is FlowTemplate =>
        !!t && typeof t.key === 'string' && typeof t.name === 'string' && !!t.dsl && Array.isArray(t.dsl.nodes),
    )
  } catch {
    return []
  }
}

/**
 * 保存用户模板：key 由内部生成（前缀 + 时间戳，保证唯一），超出上限返回 'limit'。
 * 返回 {ok:false, reason} 时由调用方 toast 提示，不静默吞掉。
 */
export function saveMyTemplate(t: FlowTemplate): SaveMyTemplateResult {
  const list = listMyTemplates()
  if (list.length >= MY_TEMPLATE_LIMIT) return { ok: false, reason: 'limit' }
  const key = `${KEY_PREFIX}${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
  const next = [...list, { ...t, key }]
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
  } catch {
    return { ok: false, reason: 'storage' }
  }
  return { ok: true, key }
}

export type UpdateMyTemplateResult = { ok: true } | { ok: false; reason: 'not_found' | 'storage' }

/**
 * 更新用户模板的名称/描述（Run55-B）：按 key 原地写回 localStorage 对应项，
 * 保留 dsl/category/requires/field_notes/key/created_at 等其余字段不变；
 * 不产生新 key（常用优先计数 templateUsage 按 key 记数，不受影响），
 * 不参与容量上限判断（MY_TEMPLATE_LIMIT 只约束新增，编辑不改变数量）。
 * 读取容错与 listMyTemplates 一致：损坏数据按空表处理 → 返回 not_found。
 */
export function updateMyTemplate(
  key: string,
  patch: { name?: string; description?: string },
): UpdateMyTemplateResult {
  const list = listMyTemplates()
  const idx = list.findIndex((t) => t.key === key)
  if (idx < 0) return { ok: false, reason: 'not_found' }
  const next = [...list]
  next[idx] = {
    ...list[idx],
    ...(patch.name !== undefined ? { name: patch.name } : {}),
    ...(patch.description !== undefined ? { description: patch.description } : {}),
  }
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
  } catch {
    return { ok: false, reason: 'storage' }
  }
  return { ok: true }
}

/** 删除用户模板（key 不存在时静默忽略） */
export function deleteMyTemplate(key: string): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(listMyTemplates().filter((t) => t.key !== key)))
  } catch {
    /* 存储不可用时忽略：下次写入自然覆盖 */
  }
}

/** 内置 + 我的 合并导出（我的在前，供模板选择弹窗/从模板新建使用） */
export function getAllTemplates(): FlowTemplate[] {
  return [...listMyTemplates(), ...FLOW_TEMPLATES]
}

/* ---------- Run45-E：模板资产导出/导入（备份 + 跨浏览器迁移 + 分享给同事） ---------- */

/** 导出载荷：schema_version: 1 包裹（为跨版本演进预留），templates 为我的模板全字段 */
export interface MyTemplatesExportPayload {
  schema_version: 1
  /** 导出时间（ISO 8601，仅展示用） */
  exported_at: string
  templates: FlowTemplate[]
}

/**
 * 导出我的模板：全量读取 localStorage → 返回 schema_version: 1 包裹的载荷。
 * key 重新生成（时间戳 + 随机后缀）——内部 key 不跨库承诺，导入方一律走 saveMyTemplate 重新分配。
 */
export function exportMyTemplates(): MyTemplatesExportPayload {
  const list = listMyTemplates()
  const now = Date.now()
  return {
    schema_version: 1,
    exported_at: new Date().toISOString(),
    templates: list.map((t, i) => ({ ...t, key: `${KEY_PREFIX}${now}-${i}-${Math.random().toString(36).slice(2, 7)}` })),
  }
}

export interface ImportMyTemplatesResult {
  /** 成功入库条数 */
  imported: number
  /** 跳过条数（结构不合法 + 超上限） */
  skipped: number
  /** 逐条跳过原因（name → 原因），供调用方 toast 展示 */
  reasons: { name: string; reason: string }[]
}

/**
 * 导入模板：逐条校验（与 listMyTemplates 过滤规则一致：name 非空 / dsl.nodes 数组），
 * 合法则 saveMyTemplate 入库（key 时间戳唯一，同名模板允许并存、不覆盖）；
 * 超出 MY_TEMPLATE_LIMIT 的条目跳过并给出原因。返回成功/跳过计数与逐条原因。
 */
export function importMyTemplates(list: FlowTemplate[]): ImportMyTemplatesResult {
  const reasons: { name: string; reason: string }[] = []
  let imported = 0
  for (const t of list) {
    const label = t && typeof t.name === 'string' && t.name.trim() ? t.name : '（未命名模板）'
    if (!t || typeof t.name !== 'string' || !t.name.trim() || !t.dsl || !Array.isArray(t.dsl.nodes)) {
      reasons.push({ name: label, reason: '结构不合法（name 为空或 dsl.nodes 非数组）' })
      continue
    }
    const res = saveMyTemplate(t)
    if (res.ok) imported += 1
    else if (res.reason === 'limit') reasons.push({ name: label, reason: `超过 ${MY_TEMPLATE_LIMIT} 个模板上限` })
    else reasons.push({ name: label, reason: '本地存储不可用' })
  }
  return { imported, skipped: reasons.length, reasons }
}

/**
 * 从 DSL 的 sql_source 节点 SQL 收集依赖表（FROM/JOIN/UPDATE/INTO 后的表名），
 * 复用内置模板 requires 的语义，供「数据源是否匹配」提示。
 * 启发式解析：`schema.table` 取前者、`{{参数}}`/子查询不展开——够用即可，不做完整 SQL 解析。
 */
export function collectRequiresFromDsl(dsl: FlowDSL): string[] {
  const tables = new Set<string>()
  const re = /\b(?:from|join|update|into)\s+([a-zA-Z_][a-zA-Z0-9_]*)/gi
  for (const node of dsl.nodes) {
    if (node.type !== 'sql_source') continue
    const sql: unknown = node.config?.sql
    if (typeof sql !== 'string') continue
    let m: RegExpExecArray | null
    while ((m = re.exec(sql))) tables.add(m[1])
  }
  return [...tables]
}
