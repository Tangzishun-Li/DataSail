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
