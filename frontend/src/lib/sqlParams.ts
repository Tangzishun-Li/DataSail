/**
 * Run32-A：SQL 节点参数自动提取。
 * 纯函数集合（无 React 依赖），语义与后端 render_sql_template 对齐：
 *   backend/app/engine/nodes/common.py PARAM_RE = (['"]?)\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}\1
 * 即允许可选引号包裹（'{{a}}' / "{{a}}"）与占位符内部空白，其余不匹配。
 */

/** 与后端 PARAM_RE 同构的正则（global 复用 exec 迭代） */
export const SQL_PARAM_RE = /(['"]?)\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}\1/g

/**
 * 提取 SQL 中所有 {{name}} 占位符，按首次出现顺序去重。
 * 引号包裹（'{{a}}'）与内部空白（{{ a }}）同样识别——与后端渲染口径一致。
 */
export function extractSqlParams(sql: string): string[] {
  const names: string[] = []
  const seen = new Set<string>()
  SQL_PARAM_RE.lastIndex = 0
  let m: RegExpExecArray | null
  while ((m = SQL_PARAM_RE.exec(sql ?? '')) !== null) {
    const name = m[2]
    if (!seen.has(name)) {
      seen.add(name)
      names.push(name)
    }
  }
  return names
}

/** 单个参数的接线状态 */
export type SqlParamStatus = 'mapped' | 'declared' | 'unmapped'

export interface SqlParamInfo {
  name: string
  /** mapped = 节点 config.params 已有该键（任意值均视为已接线）；declared = 流程级「开始」节点已声明（未映射）；unmapped = 两者皆无 */
  status: SqlParamStatus
}

/** 计算 SQL 占位符 × 节点映射 × 流程级声明的对照状态列表（顺序 = SQL 首次出现顺序） */
export function analyzeSqlParams(
  sql: string,
  nodeParams: Record<string, string> | null | undefined,
  flowDeclared: Set<string>,
): SqlParamInfo[] {
  return extractSqlParams(sql).map((name) => {
    if (nodeParams && typeof nodeParams === 'object' && Object.prototype.hasOwnProperty.call(nodeParams, name)) {
      return { name, status: 'mapped' }
    }
    if (flowDeclared.has(name)) return { name, status: 'declared' }
    return { name, status: 'unmapped' }
  })
}

/**
 * 一键接线：为所有未映射参数补 params[name] = "input.name"（幂等——绝不覆盖/删除已有键）。
 * 流程级已声明同名的参数同样接线为 input.<name>（运行时经 input. 前缀解析直接引用请求字段）。
 */
export function wireUnmappedParams(
  nodeParams: Record<string, string> | null | undefined,
  found: SqlParamInfo[],
): Record<string, string> {
  const base: Record<string, string> =
    nodeParams && typeof nodeParams === 'object' && !Array.isArray(nodeParams) ? { ...nodeParams } : {}
  for (const p of found) {
    if (!(p.name in base)) base[p.name] = `input.${p.name}`
  }
  return base
}

/** 需要补进「开始」节点声明的参数名（SQL 用到、流程级未声明——无论节点级是否已映射） */
export function undeclaredParams(found: SqlParamInfo[], flowDeclared: Set<string>): string[] {
  return found.filter((p) => !flowDeclared.has(p.name)).map((p) => p.name)
}
