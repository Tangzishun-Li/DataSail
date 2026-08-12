/* Run37-B：SQL 节点「最近 SQL」历史（localStorage，纯前端、零后端）。
 *
 * 隐私约定：只在用户「失焦提交」时记录（SqlEditor onBlur 提交的完整 SQL），
 * 历史面板自身不落盘任何中间输入；{{param}} 模板原样保存（trim 后逐字节入历史）。
 *
 * 约束：最近 10 条、按内容去重（时间倒序，重复项提前）、单条/总量双上限防膨胀。
 */
export interface RecentSql {
  sql: string
  /** 最近一次写入时间（毫秒时间戳） */
  ts: number
}

const RECENT_SQLS_KEY = 'datasail:recent-sqls'
/** 历史条数上限 */
export const RECENT_SQLS_MAX = 10
/** 单条 SQL 长度上限（超出直接丢弃——超长脚本不属于「最近复用」场景，也防 localStorage 被塞爆） */
const RECENT_SQL_ENTRY_MAX = 16_000
/** 历史 JSON 总字节上限（超出丢最旧；极端情况只剩 1 条仍超限 = 单条超大，保自身不再丢） */
const RECENT_SQLS_TOTAL_MAX = 64_000

export function loadRecentSqls(): RecentSql[] {
  try {
    const raw = localStorage.getItem(RECENT_SQLS_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed
      .filter((e) => e && typeof e === 'object' && typeof e.sql === 'string')
      .map((e) => ({ sql: e.sql, ts: typeof e.ts === 'number' ? e.ts : 0 }))
      .slice(0, RECENT_SQLS_MAX)
  } catch {
    /* localStorage 不可用（隐私模式等）时静默降级 */
    return []
  }
}

function saveRecentSqls(list: RecentSql[]) {
  try {
    localStorage.setItem(RECENT_SQLS_KEY, JSON.stringify(list))
  } catch {
    /* 配额满/隐私模式：静默丢弃（历史是增强功能，不影响主流程） */
  }
}

/** 记录一条最近 SQL：去重置顶（重复项提前）、超限丢最旧。返回更新后的列表，调用方可直接 setState。 */
export function pushRecentSql(raw: string): RecentSql[] {
  const sql = raw.trim()
  if (!sql || sql.length > RECENT_SQL_ENTRY_MAX) return loadRecentSqls()
  const entry: RecentSql = { sql, ts: Date.now() }
  let list = [entry, ...loadRecentSqls().filter((e) => e.sql !== sql)].slice(0, RECENT_SQLS_MAX)
  while (list.length > 1 && JSON.stringify(list).length > RECENT_SQLS_TOTAL_MAX) list.pop()
  saveRecentSqls(list)
  return list
}

/** 清空最近 SQL 历史 */
export function clearRecentSqls() {
  try {
    localStorage.removeItem(RECENT_SQLS_KEY)
  } catch {
    /* ignore */
  }
}
