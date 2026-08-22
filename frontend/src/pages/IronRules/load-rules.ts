// 铁律片段库加载器：import 全部规则 .md 原文 → 解析 YAML frontmatter → RuleMeta[]
// 不引第三方库：frontmatter 是受限子集（字符串/字符串数组），正则解析足够。
export type Category = 'api' | 'security' | 'naming' | 'rail-spec' | 'git'

export interface RuleMeta {
  id: string
  title: string
  category: Category
  tags: string[]
  version: string
  updated: string
  source: string
  content: string // 去掉 frontmatter 后的 Markdown 正文
}

export const CATEGORY_LABELS: Record<Category, string> = {
  api: 'API 契约',
  security: '安全铁律',
  naming: '命名规范',
  'rail-spec': '轨道文本',
  git: 'Git 规范',
}

export const CATEGORIES = Object.keys(CATEGORY_LABELS) as Category[]

/* vite 批量原文导入（新增 .md 文件自动进库，零登记成本） */
const modules = import.meta.glob('./rules/**/*.md', {
  query: '?raw',
  import: 'default',
}) as Record<string, () => Promise<string>>

/** 从路径提取分类与 id：./rules/api/api-contract.md → ('api', 'api-contract') */
function parsePath(path: string): { category: Category; id: string } | null {
  const m = /\.\/rules\/([a-z-]+)\/([a-z0-9-]+)\.md$/.exec(path)
  if (!m) return null
  return { category: m[1] as Category, id: m[2] }
}

const FRONTMATTER_RE = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?/

/** 解析单个 md：frontmatter 键值对 + 正文。容错：缺字段给默认值，不抛异常。 */
export function parseRule(raw: string, category: Category, fallbackId: string): RuleMeta {
  const meta: RuleMeta = {
    id: fallbackId,
    title: fallbackId,
    category,
    tags: [],
    version: '1.0.0',
    updated: '',
    source: '',
    content: raw,
  }
  const fm = FRONTMATTER_RE.exec(raw)
  if (!fm) return meta
  meta.content = raw.slice(fm[0].length).replace(/^\s*\n/, '')
  for (const line of fm[1].split(/\r?\n/)) {
    const kv = /^([a-zA-Z_]+):\s*(.*)$/.exec(line.trim())
    if (!kv) continue
    const [, key, value] = kv
    switch (key) {
      case 'id':
        meta.id = value || meta.id
        break
      case 'title':
        meta.title = value || meta.title
        break
      case 'category':
        if ((CATEGORIES as string[]).includes(value)) meta.category = value as Category
        break
      case 'tags':
        // 支持 [a, b] 行内数组形式；空值忽略
        meta.tags = value
          .replace(/^\[|\]$/g, '')
          .split(',')
          .map((t) => t.trim())
          .filter(Boolean)
        break
      case 'version':
        meta.version = value
        break
      case 'updated':
        meta.updated = value
        break
      case 'source':
        meta.source = value
        break
    }
  }
  return meta
}

/** 加载全部规则，按 分类→id 排序 */
export async function loadAllRules(): Promise<RuleMeta[]> {
  const rules: RuleMeta[] = []
  for (const [path, load] of Object.entries(modules)) {
    const info = parsePath(path)
    if (!info) continue
    const raw = await load()
    rules.push(parseRule(raw, info.category, info.id))
  }
  rules.sort((a, b) =>
    a.category === b.category ? a.id.localeCompare(b.id) : a.category.localeCompare(b.category),
  )
  return rules
}

/* ================= 极简 Markdown → 渲染结构 ================= */

export type MdBlock =
  | { kind: 'h3'; text: string }
  | { kind: 'p'; text: string }
  | { kind: 'list'; items: string[] }
  | { kind: 'table'; header: string[]; rows: string[][] }
  | { kind: 'code'; lang: string; code: string }

/** 把规则正文切成块（标题/段落/列表/表格/代码块），供页面渲染 */
export function parseBlocks(md: string): MdBlock[] {
  const blocks: MdBlock[] = []
  const lines = md.split('\n')
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    if (line.startsWith('```')) {
      const lang = line.slice(3).trim()
      const buf: string[] = []
      i++
      while (i < lines.length && !lines[i].startsWith('```')) buf.push(lines[i++])
      i++ // 跳过收尾 ```
      blocks.push({ kind: 'code', lang, code: buf.join('\n') })
      continue
    }
    if (line.startsWith('### ') || line.startsWith('## ')) {
      blocks.push({ kind: 'h3', text: line.replace(/^#{2,3}\s+/, '') })
      i++
      continue
    }
    if (/^[-*]\s+/.test(line)) {
      const items: string[] = []
      while (i < lines.length && /^[-*]\s+/.test(lines[i])) items.push(lines[i++].replace(/^[-*]\s+/, ''))
      blocks.push({ kind: 'list', items })
      continue
    }
    if (line.startsWith('|') && i + 1 < lines.length && /^\|[\s:-]+\|/.test(lines[i + 1] ?? '')) {
      const cells = (l: string) =>
        l
          .split('|')
          .slice(1, -1)
          .map((c) => c.trim())
      const header = cells(line)
      i += 2
      const rows: string[][] = []
      while (i < lines.length && lines[i].startsWith('|')) rows.push(cells(lines[i++]))
      blocks.push({ kind: 'table', header, rows })
      continue
    }
    if (line.trim() === '') {
      i++
      continue
    }
    // 普通段落（连续非空非特殊行合并）
    const para: string[] = []
    while (
      i < lines.length &&
      lines[i].trim() !== '' &&
      !lines[i].startsWith('#') &&
      !lines[i].startsWith('```') &&
      !/^[-*]\s+/.test(lines[i]) &&
      !lines[i].startsWith('|')
    )
      para.push(lines[i++])
    blocks.push({ kind: 'p', text: para.join(' ') })
  }
  return blocks
}
