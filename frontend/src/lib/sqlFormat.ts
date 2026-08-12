/**
 * Run34-C：轻量 SQL 格式化（零第三方依赖，尽力而为，不追求完整 AST）。
 *
 * 能力：
 *  - 主关键字（SELECT/FROM/WHERE/GROUP BY/ORDER BY/HAVING/LIMIT/OFFSET/UNION/WITH/…）
 *    换行，子句体（JOIN/AND/OR/ON/WHEN/THEN/ELSE/END）相对主关键字缩进 2；
 *  - 顶层逗号分隔的列列表换行对齐；括号内（IN (1,2) / COUNT(a,b) / 子查询）保持内联，
 *    子查询内的关键字按括号深度递增缩进；
 *  - {{参数}} 占位符、字符串字面量（'' 双写与 \ 转义）、-- 行注释、块注释原样保留；
 *  - 安全兜底：引号/括号/花括号不配对、块注释未闭合、无可排版点、token 无法完整切分
 *    → 原样返回（绝不破坏用户 SQL）。
 */

/** 主关键字：换行后回到当前括号作用域的基缩进（SELECT DISTINCT / UNION ALL 的修饰词不换行） */
const MAIN_KEYWORDS = new Set([
  'select', 'from', 'where', 'group', 'having', 'order', 'limit', 'offset',
  'union', 'with', 'values', 'insert', 'update', 'delete', 'set',
])

/** 连接族：LEFT/RIGHT/INNER/FULL/OUTER 后跟 JOIN 时只在首个连接词前换行（LEFT OUTER JOIN 不拆行） */
const JOIN_FAMILY = new Set(['join', 'inner', 'left', 'right', 'full', 'outer'])

/** 子句级关键字：换行后相对当前主关键字行缩进 2 */
const SUB_KEYWORDS = new Set(['and', 'or', 'on', 'when', 'then', 'else', 'end'])

/** 已知 SQL 函数名：括号前不加空格（COUNT(*) / COALESCE(a, b)）；其余词后跟 ( 一律加空格（IN ( / INTO t (） */
const KNOWN_FUNCS = new Set([
  'count', 'sum', 'avg', 'min', 'max', 'total', 'coalesce', 'nullif', 'ifnull', 'isnull', 'iif',
  'cast', 'length', 'substr', 'substring', 'replace', 'abs', 'round', 'floor', 'ceil', 'ceiling',
  'mod', 'power', 'pow', 'sqrt', 'exp', 'ln', 'log', 'log10', 'sign', 'greatest', 'least',
  'upper', 'lower', 'trim', 'ltrim', 'rtrim', 'concat', 'concat_ws', 'group_concat', 'printf',
  'instr', 'typeof', 'random', 'unicode', 'hex', 'quote', 'changes', 'last_insert_rowid',
  'date', 'datetime', 'strftime', 'time', 'julianday', 'unixepoch', 'now', 'curdate', 'curtime',
  'date_add', 'date_sub', 'datediff', 'json_extract', 'json_each', 'json_array', 'json_object',
])

type TokKind = 'comment' | 'str' | 'param' | 'word' | 'num' | 'punct' | 'ws'

interface Tok {
  t: string
  k: TokKind
}

/** 单捕获组整体匹配：注释 / 字符串（'' 与 \"\" 双写 + 反斜杠转义）/ {{参数}} / 词 / 数字 / 空白 / 标点 */
const TOKEN_RE =
  /(--[^\n]*|\/\*[\s\S]*?\*\/|'(?:[^'\\]|''|\\.)*'|"(?:[^"\\]|""|\\.)*"|\{\{[^{}]*\}\}|[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|\s+|[^\sA-Za-z0-9_{}'"])/g

function kindOf(tok: string): TokKind {
  const c = tok[0]
  if (c === '-' && tok[1] === '-') return 'comment'
  if (c === '/' && tok[1] === '*') return 'comment'
  if (c === "'" || c === '"') return 'str'
  if (c === '{') return 'param'
  if (c >= '0' && c <= '9') return 'num'
  if (/[A-Za-z_]/.test(c)) return 'word'
  if (/\s/.test(c)) return 'ws'
  return 'punct'
}

/**
 * 安全性扫描：字符串引号必须闭合（'' / "" 双写、\ 转义均视为字符串内容）、
 * 括号/花括号必须配对、块注释必须闭合。任一不满足 → 无法安全格式化。
 */
function isSafe(sql: string): boolean {
  let inS = false
  let inD = false
  let parens = 0
  let braces = 0
  let i = 0
  const n = sql.length
  while (i < n) {
    const c = sql[i]
    if (inS) {
      if (c === '\\') {
        i += 2
        continue
      }
      if (c === "'") {
        if (sql[i + 1] === "'") {
          i += 2
          continue
        }
        inS = false
      }
      i++
      continue
    }
    if (inD) {
      if (c === '\\') {
        i += 2
        continue
      }
      if (c === '"') {
        if (sql[i + 1] === '"') {
          i += 2
          continue
        }
        inD = false
      }
      i++
      continue
    }
    if (c === "'") {
      inS = true
      i++
      continue
    }
    if (c === '"') {
      inD = true
      i++
      continue
    }
    if (c === '-' && sql[i + 1] === '-') {
      while (i < n && sql[i] !== '\n') i++
      continue
    }
    if (c === '/' && sql[i + 1] === '*') {
      const end = sql.indexOf('*/', i + 2)
      if (end < 0) return false
      i = end + 2
      continue
    }
    if (c === '(') parens++
    else if (c === ')') parens--
    else if (c === '{') braces++
    else if (c === '}') braces--
    if (parens < 0 || braces < 0) return false
    i++
  }
  return !inS && !inD && parens === 0 && braces === 0
}

/** JOIN 家族换行点判定：join 本身（前面不是 inner/left/right/full/outer）或连接词串的头部 */
function isJoinHead(toks: Tok[], i: number, prevWord: string | null): boolean {
  const w = toks[i].t.toLowerCase()
  if (w === 'join') return !(prevWord && JOIN_FAMILY.has(prevWord))
  for (let j = i + 1; j < toks.length; j++) {
    const t = toks[j].t.toLowerCase()
    if (t === 'join') return true
    if (!JOIN_FAMILY.has(t)) return false
  }
  return false
}

/** 拆词为 token；出现无法识别的字符（如游离花括号/未配对引号）→ null（调用方原样返回） */
function tokenize(sql: string): Tok[] | null {
  const toks: Tok[] = []
  TOKEN_RE.lastIndex = 0
  let m: RegExpExecArray | null
  let last = 0
  while ((m = TOKEN_RE.exec(sql)) !== null) {
    if (m.index > last) return null // 有字符未被任何分支匹配（安全扫描应已排除，双保险）
    toks.push({ t: m[0], k: kindOf(m[0]) })
    last = m.index + m[0].length
  }
  if (last < sql.length) return null
  return toks
}

/**
 * 轻量 SQL 格式化。输入不合法/无法安全排版时原样返回（防破坏）。
 * 输出保证：{{参数}} 与字符串字面量内容逐字节不变。
 */
export function formatSql(sql: string): string {
  if (!sql) return sql
  const trimmed = sql.trim()
  if (!trimmed || trimmed.length > 200_000) return sql
  if (!isSafe(trimmed)) return sql

  const toks = tokenize(trimmed)
  if (!toks) return sql
  // 忽略空白，仅保留有意义 token
  const sig = toks.filter((t) => t.k !== 'ws')
  if (sig.length === 0) return sql

  let out = ''
  let lineStart = true
  let parenDepth = 0
  let mainIndent = 0
  let prevTok = ''
  let prevWord: string | null = null
  let prevIsWord = false
  let broke = false

  const newline = (indent: number) => {
    out += '\n' + ' '.repeat(indent)
    lineStart = true
    broke = true
  }

  for (let i = 0; i < sig.length; i++) {
    const { t, k } = sig[i]

    /* ---- 换行判定（限定符 . 之后是字段名，一律不换行） ---- */
    if (k === 'word' && prevTok !== '.') {
      const w = t.toLowerCase()
      if (MAIN_KEYWORDS.has(w)) {
        if (!lineStart) newline(2 * parenDepth)
        mainIndent = 2 * parenDepth
      } else if (SUB_KEYWORDS.has(w)) {
        if (!lineStart) newline(mainIndent + 2)
      } else if (JOIN_FAMILY.has(w) && isJoinHead(sig, i, prevWord)) {
        if (!lineStart) newline(mainIndent + 2)
      }
    }

    /* ---- 分隔空格：行首 / 前导标点 / ( 或 . 之后 不加；已知函数调用 COUNT( 不加 ---- */
    if (!lineStart) {
      const noSpace =
        t === ',' || t === ')' || t === '.' || t === ';' ||
        prevTok === '(' || prevTok === '.' ||
        (t === '(' && prevIsWord && prevWord !== null && KNOWN_FUNCS.has(prevWord))
      if (!noSpace) out += ' '
    }

    out += t
    lineStart = false
    prevTok = t
    prevIsWord = k === 'word'
    if (k === 'word') prevWord = t.toLowerCase()

    /* ---- 括号深度 / 逗号、分号换行 ---- */
    if (k === 'punct') {
      if (t === '(') parenDepth++
      else if (t === ')') parenDepth = Math.max(0, parenDepth - 1)
      else if (t === ',' && parenDepth === 0) {
        newline(mainIndent + 2)
      } else if (t === ';') {
        newline(mainIndent)
      }
    }
  }

  return broke ? out : sql
}
