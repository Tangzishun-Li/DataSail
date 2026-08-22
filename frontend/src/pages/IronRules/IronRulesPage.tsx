// 铁律片段库页面（/iron-docs）：搜索 + 分类筛选 + 代码块一键复制
// 数据源 = ./rules/**/*.md（vite import.meta.glob 原文导入），纯前端零后端
import { useEffect, useMemo, useState } from 'react'
import {
  CATEGORIES,
  CATEGORY_LABELS,
  loadAllRules,
  parseBlocks,
  type Category,
  type MdBlock,
  type RuleMeta,
} from './load-rules'

/* ================= 复制工具 ================= */

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    try {
      const ta = document.createElement('textarea')
      ta.value = text
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      document.execCommand('copy')
      ta.remove()
      return true
    } catch {
      return false
    }
  }
}

function CopyButton({ text, label = '复制' }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      type="button"
      aria-label={label}
      onClick={async () => {
        if (await copyText(text)) {
          setCopied(true)
          window.setTimeout(() => setCopied(false), 1600)
        }
      }}
      className={`ml-auto shrink-0 rounded-md border px-2 py-0.5 text-[10px] transition-all duration-200 ${
        copied
          ? 'border-[var(--ok)]/40 bg-[var(--ok)]/10 text-[var(--text-ok)]'
          : 'border-transparent text-[var(--text-3)] hover:text-[var(--text)]'
      }`}
    >
      {copied ? '已复制 ✓' : label}
    </button>
  )
}

/* ================= 渲染件 ================= */

function CodeBlock({ lang, code }: { lang: string; code: string }) {
  return (
    <div className="group relative mb-3 overflow-hidden rounded-lg border border-[var(--border)] bg-[var(--bg-inset)]">
      <div className="flex items-center gap-1.5 border-b border-[var(--border)] bg-[var(--bg1)] px-3 py-1.5">
        <span className="h-2 w-2 rounded-full bg-[var(--danger)]/70" />
        <span className="h-2 w-2 rounded-full bg-[var(--warn)]/70" />
        <span className="h-2 w-2 rounded-full bg-[var(--ok)]/70" />
        {lang && <span className="ml-2 font-mono text-[10px] text-[var(--text-3)]">{lang}</span>}
        <CopyButton text={code} label="复制代码" />
      </div>
      <pre className="m-0 max-h-[420px] overflow-auto p-3.5 font-mono text-[11px] leading-relaxed text-[var(--text-2)]">
        <code>{code}</code>
      </pre>
    </div>
  )
}

function MdTable({ header, rows }: { header: string[]; rows: string[][] }) {
  return (
    <div className="mb-3 overflow-x-auto rounded-lg border border-[var(--border)]">
      <table className="w-full border-collapse text-[12px]">
        <thead>
          <tr className="bg-[var(--bg1)]">
            {header.map((h, i) => (
              <th key={i} className="border-b border-[var(--border)] px-3 py-1.5 text-left font-semibold text-[var(--text)]">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className={i % 2 ? 'bg-white/[0.02]' : ''}>
              {r.map((c, j) => (
                <td key={j} className="border-b border-[var(--border-soft)] px-3 py-1.5 align-top text-[var(--text-2)]">
                  {c}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function BlockView({ block }: { block: MdBlock }) {
  switch (block.kind) {
    case 'h3':
      return <h4 className="mb-1.5 mt-4 flex items-center gap-1.5 text-[13px] font-semibold text-[var(--text)] first:mt-0"><span className="h-3.5 w-1 shrink-0 rounded-full bg-gradient-to-b from-[var(--accent)] to-[var(--accent-dim)]" />{block.text}</h4>
    case 'p':
      return <p className="mb-2 text-[13px] leading-relaxed text-[var(--text-2)]">{block.text}</p>
    case 'list':
      return (
        <ul className="mb-2 list-disc space-y-0.5 pl-5 text-[13px] leading-relaxed text-[var(--text-2)]">
          {block.items.map((it, i) => (
            <li key={i}>{it}</li>
          ))}
        </ul>
      )
    case 'table':
      return <MdTable header={block.header} rows={block.rows} />
    case 'code':
      return <CodeBlock lang={block.lang} code={block.code} />
  }
}

/* ================= 主组件 ================= */

export default function IronRulesPage() {
  const [rules, setRules] = useState<RuleMeta[]>([])
  const [loading, setLoading] = useState(true)
  const [query, setQuery] = useState('')
  const [cat, setCat] = useState<Category | 'all'>('all')

  useEffect(() => {
    loadAllRules()
      .then(setRules)
      .finally(() => setLoading(false))
  }, [])

  /* 搜索：标题 + 标签 + 正文全文；分类过滤 */
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return rules.filter((r) => {
      if (cat !== 'all' && r.category !== cat) return false
      if (!q) return true
      return (
        r.title.toLowerCase().includes(q) ||
        r.id.toLowerCase().includes(q) ||
        r.tags.some((t) => t.toLowerCase().includes(q)) ||
        r.content.toLowerCase().includes(q)
      )
    })
  }, [rules, query, cat])

  const catCount = useMemo(() => {
    const m = new Map<string, number>()
    for (const r of rules) m.set(r.category, (m.get(r.category) ?? 0) + 1)
    return m
  }, [rules])

  return (
    <div className="mx-auto flex h-full w-full max-w-[1200px] gap-6 px-6 py-6">
      {/* 左侧：搜索 + 分类目录 */}
      <aside className="sticky top-6 hidden w-56 shrink-0 self-start lg:block">
        <div className="rounded-xl border border-[var(--border)] bg-[var(--bg1)]/95 p-3 shadow-[var(--shadow-low)] backdrop-blur">
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索铁律：鉴权 / sql / 命名…"
            data-testid="iron-search"
            className="w-full rounded-lg border border-[var(--border)] bg-[var(--bg-inset)] px-3 py-1.5 text-[12px] text-[var(--text)] outline-none placeholder:text-[var(--text-3)] focus:border-[var(--accent)]/60"
          />
          <nav className="mt-2 space-y-0.5">
            <button
              type="button"
              onClick={() => setCat('all')}
              className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-[12px] transition-colors ${
                cat === 'all' ? 'bg-[var(--accent-soft)] font-medium text-[var(--text)]' : 'text-[var(--text-2)] hover:bg-white/[0.05]'
              }`}
            >
              全部 <span className="font-mono text-[10px] text-[var(--text-3)]">{rules.length}</span>
            </button>
            {CATEGORIES.map((c) => (
              <button
                key={c}
                type="button"
                onClick={() => setCat(c)}
                className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-[12px] transition-colors ${
                  cat === c ? 'bg-[var(--accent-soft)] font-medium text-[var(--text)]' : 'text-[var(--text-2)] hover:bg-white/[0.05]'
                }`}
              >
                {CATEGORY_LABELS[c]}
                <span className="font-mono text-[10px] text-[var(--text-3)]">{catCount.get(c) ?? 0}</span>
              </button>
            ))}
          </nav>
          <div className="mt-2 border-t border-[var(--border)] pt-2 text-[10px] leading-relaxed text-[var(--text-3)]">
            点代码块右上「复制」→ 终端直接 ⌘V。源文件在 frontend/src/pages/IronRules/rules/
          </div>
        </div>
      </aside>

      {/* 右侧：规则卡片流 */}
      <main className="min-w-0 flex-1">
        {/* 窄屏搜索条 */}
        <div className="mb-3 lg:hidden">
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索铁律…"
            className="w-full rounded-lg border border-[var(--border)] bg-[var(--bg1)] px-3 py-2 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]/60"
          />
          <div className="mt-1.5 flex flex-wrap gap-1">
            {(['all', ...CATEGORIES] as const).map((c) => (
              <button
                key={c}
                type="button"
                onClick={() => setCat(c)}
                className={`rounded-full border px-2.5 py-0.5 text-[11px] ${
                  cat === c ? 'border-[var(--accent)]/50 bg-[var(--accent-soft)] text-[var(--text)]' : 'border-[var(--border)] text-[var(--text-3)]'
                }`}
              >
                {c === 'all' ? '全部' : CATEGORY_LABELS[c]}
              </button>
            ))}
          </div>
        </div>

        {loading && <div className="py-16 text-center text-[13px] text-[var(--text-3)]">加载铁律库…</div>}

        {!loading && filtered.length === 0 && (
          <div className="rounded-xl border border-dashed border-[var(--border)] py-16 text-center text-[13px] text-[var(--text-3)]">
            没有命中「{query}」——换个关键词试试，或清空分类筛选。
          </div>
        )}

        <div className="space-y-4">
          {filtered.map((r) => (
            <section key={r.id} id={`rule-${r.id}`} data-testid="iron-rule-card" className="card rounded-xl p-4">
              <div className="mb-1 flex flex-wrap items-center gap-2">
                <h3 className="text-[14px] font-bold text-[var(--text)]">{r.title}</h3>
                <span className="rounded-full bg-[var(--accent-soft)] px-2 py-px font-mono text-[9px] text-[var(--accent-hover)]">{CATEGORY_LABELS[r.category]}</span>
                <span className="font-mono text-[9px] text-[var(--text-3)]">v{r.version}</span>
                <CopyButton text={r.content} label="复制全文" />
              </div>
              {r.tags.length > 0 && (
                <div className="mb-2 flex flex-wrap gap-1">
                  {r.tags.map((t) => (
                    <span key={t} className="rounded bg-[var(--bg3)] px-1.5 py-px font-mono text-[10px] text-[var(--text-3)]">
                      #{t}
                    </span>
                  ))}
                </div>
              )}
              {parseBlocks(r.content).map((b, i) => (
                <BlockView key={i} block={b} />
              ))}
              {r.source && <div className="mt-2 border-t border-[var(--border-soft)] pt-1.5 text-[10px] text-[var(--text-3)]">来源：{r.source}{r.updated && ` · ${r.updated}`}</div>}
            </section>
          ))}
        </div>
      </main>
    </div>
  )
}
