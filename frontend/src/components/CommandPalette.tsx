// H1：全局 ⌘K 命令面板（AFFiNE 借鉴）——搜索节点 / 跳转页面 / 执行命令一个输入框搞定
// 复用 components/ui.tsx Modal（title 缺省时无标题栏）+ index.css 令牌样式与 kbd（index.css:231）
// 交互：输入即过滤（按 流程/节点/导航/命令 四段分组）· ↑↓ 选择 · Enter 执行 · Esc 关闭 · 焦点自动落入输入框
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { Modal } from './ui'
import { NODE_META, type Flow } from '../types'
import { toast } from '../lib/toast'
import { flowApi } from '../api/client'
import { formatTime } from '../lib/format'

/* ---------- 编辑器内让位标志（与 FlowCanvas.nodeSearchActive 同一约定） ----------
 * 面板开启期间 FlowEditorPage 的页面级快捷键（Ctrl+S 保存等）让位；
 * 画布级快捷键因焦点落在面板输入框内，INPUT 守卫天然让位。 */
export const commandPaletteActive = { current: false }

/* ---------- 当前流程上下文注册表（FlowEditorPage 挂载时注册，命令面板节点搜索的数据源） ---------- */
export interface PaletteFlowNode {
  id: string
  label: string
  type: string
}
export interface PaletteFlowContext {
  flowId: number
  name: string
  nodes: PaletteFlowNode[]
}
export const flowContext: { current: PaletteFlowContext | null } = { current: null }

export function registerFlowContext(ctx: PaletteFlowContext) {
  flowContext.current = ctx
}

/** 按 flowId 校验后注销（快速切换流程时，旧流程的卸载清理不会误清新流程的注册） */
export function clearFlowContext(flowId: number) {
  if (flowContext.current?.flowId === flowId) flowContext.current = null
}

/* ---------- 「打开流程」检索：懒加载一次 + 30s 缓存（避免每次弹面板都请求） ---------- */
const FLOW_LIST_CACHE_TTL = 30_000
let flowListCache: { flows: Flow[]; at: number } | null = null

/* 本地最近打开（localStorage，最多 5 条，按时间倒序去重；不可用时静默降级） */
interface RecentFlow {
  id: number
  name: string
  at: number
}
const RECENT_FLOWS_KEY = 'datasail:recentFlows'
const RECENT_FLOWS_MAX = 5

function loadRecentFlows(): RecentFlow[] {
  try {
    const raw = localStorage.getItem(RECENT_FLOWS_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? parsed.slice(0, RECENT_FLOWS_MAX) : []
  } catch {
    return []
  }
}

function saveRecentFlows(recents: RecentFlow[]) {
  try {
    localStorage.setItem(RECENT_FLOWS_KEY, JSON.stringify(recents.slice(0, RECENT_FLOWS_MAX)))
  } catch {
    /* localStorage 不可用（隐私模式等）时静默降级 */
  }
}

export interface PaletteNavItem {
  to: string
  label: string
  icon?: ReactNode
}

/* ---------- 条目模型 ---------- */
type Section = '节点' | '流程' | '导航' | '命令'
interface CmdEntry {
  id: string
  section: Section
  label: string
  sub?: string
  /** 右侧 kbd 提示（真实快捷键优先，否则 ↵ 表示回车执行） */
  kbd?: string
  hay: string
  icon?: ReactNode
  run: () => void
}

const SECTION_ORDER: Section[] = ['节点', '流程', '导航', '命令']

export default function CommandPalette({
  navItems,
  onClose,
}: {
  navItems: PaletteNavItem[]
  onClose: () => void
}) {
  const navigate = useNavigate()
  const location = useLocation()
  const [query, setQuery] = useState('')
  const [sel, setSel] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement>(null)

  const inEditor = /^\/flows\/\d+/.test(location.pathname)

  /* 面板开启 → 页面级快捷键让位（模块标志，FlowEditorPage 同步检查）；卸载复位 */
  useEffect(() => {
    commandPaletteActive.current = true
    return () => {
      commandPaletteActive.current = false
    }
  }, [])

  /* 焦点自动落入输入框（等 Modal 入场动画挂载完成） */
  useEffect(() => {
    const t = window.setTimeout(() => inputRef.current?.focus(), 40)
    return () => window.clearTimeout(t)
  }, [])

  /* 「打开流程」数据：面板打开即懒加载一次（30s 缓存，避免每次弹面板都请求）；失败静默降级为无结果 */
  const [flows, setFlows] = useState<Flow[] | null>(null)
  const [flowsFailed, setFlowsFailed] = useState(false)
  const [recents, setRecents] = useState<RecentFlow[]>(() => loadRecentFlows())
  useEffect(() => {
    if (flowListCache && Date.now() - flowListCache.at < FLOW_LIST_CACHE_TTL) {
      setFlows(flowListCache.flows)
      return
    }
    let alive = true
    flowApi
      .list()
      .then((data) => {
        if (!alive) return
        flowListCache = { flows: data, at: Date.now() }
        setFlows(data)
      })
      .catch(() => {
        if (!alive) return
        setFlowsFailed(true)
        setFlows([])
      })
    return () => {
      alive = false
    }
  }, [])

  const close = () => {
    commandPaletteActive.current = false
    onClose()
  }

  const q = query.trim().toLowerCase()

  /** 打开流程：写入本地最近打开（去重置顶、最多 5 条）后跳转编辑器 */
  const openFlow = (f: Flow) => {
    const next = [{ id: f.id, name: f.name, at: Date.now() }, ...recents.filter((r) => r.id !== f.id)].slice(
      0,
      RECENT_FLOWS_MAX
    )
    saveRecentFlows(next)
    setRecents(next)
    navigate(`/flows/${f.id}`)
  }
  const flowEntry = (f: Flow, recent = false): CmdEntry => ({
    id: `flow-${f.id}`,
    section: '流程',
    label: f.name,
    sub: `#${f.id} · 更新于 ${formatTime(f.updated_at)}`,
    kbd: recent ? '最近' : '↵',
    hay: `${f.name} ${f.id}`,
    run: () => openFlow(f),
  })

  /* 四类条目：① 当前流程节点（仅编辑器内）② 流程检索（全局）③ 导航（NAV + 设置 + 管理员项）④ 命令（动作注册表） */
  const entries = useMemo<CmdEntry[]>(() => {
    const list: CmdEntry[] = []
    const fc = flowContext.current
    if (inEditor && fc && fc.nodes.length > 0) {
      for (const n of fc.nodes) {
        const meta = NODE_META[n.type as keyof typeof NODE_META]
        list.push({
          id: `node-${n.id}`,
          section: '节点',
          label: n.label || n.id,
          sub: meta?.label ?? n.type,
          kbd: '↵',
          hay: `${n.label} ${n.id} ${n.type} ${meta?.label ?? ''} ${meta?.description ?? ''}`,
          run: () => {
            window.dispatchEvent(new CustomEvent('datasail:focus-node', { detail: { id: n.id } }))
          },
        })
      }
    }
    /* ② 流程检索（全局，编辑器内外均可用）：空关键字 = 最近打开置顶 + 其余按更新时间倒序；有关键字 = 按名称/ID 模糊匹配 */
    if (flows) {
      const sorted = [...flows].sort((a, b) => (b.updated_at || '').localeCompare(a.updated_at || ''))
      if (q) {
        for (const f of sorted) {
          if (f.name.toLowerCase().includes(q) || String(f.id).includes(q)) list.push(flowEntry(f))
        }
      } else {
        const seen = new Set<number>()
        for (const r of recents) {
          const f = sorted.find((x) => x.id === r.id)
          if (f && !seen.has(f.id)) {
            seen.add(f.id)
            list.push(flowEntry(f, true))
          }
        }
        for (const f of sorted) {
          if (!seen.has(f.id)) {
            seen.add(f.id)
            list.push(flowEntry(f))
          }
        }
      }
    }
    for (const n of navItems) {
      list.push({
        id: `nav-${n.to}`,
        section: '导航',
        label: n.label,
        icon: n.icon,
        kbd: '↵',
        hay: `${n.label} ${n.to}`,
        run: () => navigate(n.to),
      })
    }
    list.push(
      {
        id: 'cmd-new-flow',
        section: '命令',
        label: '新建流程',
        kbd: '↵',
        hay: '新建流程 创建 新建 流程',
        run: () => navigate('/flows?new=1'),
      },
      ...(inEditor
        ? [
            {
              id: 'cmd-fit-view',
              section: '命令' as Section,
              label: '适应画布',
              kbd: '↵',
              hay: '适应画布 缩放 fit 全部 画布',
              run: () => window.dispatchEvent(new Event('datasail:fit-view')),
            },
            {
              id: 'cmd-publish',
              section: '命令' as Section,
              label: '发布当前流程',
              kbd: '⌘⇧S',
              hay: '发布 上线 publish 流程',
              run: () => window.dispatchEvent(new Event('datasail:publish')),
            },
          ]
        : []),
      {
        id: 'cmd-theme',
        section: '命令',
        label: '切换明暗主题',
        kbd: '↵',
        hay: '主题 明暗 亮色 深色 切换 外观',
        run: () => toast.info('明暗主题切换将在 H5 主题与设置页落地后开放（当前为占位命令）'),
      }
    )
    return list
  }, [inEditor, navItems, navigate, flows, recents, q])

  /* 输入即过滤（命中 label / 类型 / 路径 / 关键字） */
  const filtered = useMemo(
    () => (q ? entries.filter((e) => e.hay.toLowerCase().includes(q)) : entries),
    [entries, q]
  )
  /* 按 节点 → 导航 → 命令 分组，空组隐藏 */
  const groups = useMemo(() => {
    const g: { section: Section; items: CmdEntry[] }[] = []
    for (const s of SECTION_ORDER) {
      const items = filtered.filter((e) => e.section === s)
      if (items.length) g.push({ section: s, items })
    }
    return g
  }, [filtered])
  /* 平铺行（header/item 交错），供选中索引定位 */
  const rows = useMemo(() => {
    const r: ({ kind: 'header'; section: Section } | { kind: 'item'; entry: CmdEntry; idx: number })[] = []
    let i = 0
    for (const g of groups) {
      r.push({ kind: 'header', section: g.section })
      for (const it of g.items) r.push({ kind: 'item', entry: it, idx: i++ })
    }
    return r
  }, [groups])

  /* 换词回到第一条；高亮行滚入可视区 */
  useEffect(() => setSel(0), [q])
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>('[data-active="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [sel, q])

  const run = (e: CmdEntry) => {
    close()
    e.run()
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    const n = filtered.length
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setSel((i) => (n ? (i + 1) % n : 0))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setSel((i) => (n ? (i - 1 + n) % n : 0))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      const item = filtered[sel]
      if (item) run(item)
    }
    // Escape 关闭由 Modal 的全局 Esc 监听兜底（输入框内同样生效），此处不重复处理
  }

  const fc = flowContext.current
  return (
    <Modal width={640} onClose={onClose}>
      {/* 搜索行：大输入框 + ⌘K 提示（复用 Modal/Input 令牌样式） */}
      <div className="flex items-center gap-2.5 border-b border-[var(--border)] px-1 pb-3">
        <svg
          width="15"
          height="15"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          className="shrink-0 text-[var(--text-3)]"
          aria-hidden
        >
          <circle cx="11" cy="11" r="7" />
          <path d="m21 21-4.3-4.3" />
        </svg>
        <input
          ref={inputRef}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder="搜索流程、节点、跳转页面、执行命令…"
          aria-label="命令面板搜索"
          data-testid="cmd-palette-input"
          className="min-w-0 flex-1 bg-transparent text-[14px] text-[var(--text)] outline-none placeholder:text-[var(--text-3)]"
        />
        <kbd>⌘K</kbd>
      </div>
      {/* 结果列表：ds-pop 入场 + max-h 内滚动 */}
      <div ref={listRef} className="ds-pop -mx-1 max-h-[380px] overflow-y-auto px-1 motion-reduce:animate-none">
        {rows.length === 0 && (
          <div className="px-3 py-10 text-center text-[12px] text-[var(--text-3)]">
            无匹配结果 · 试试「流程」「监控」「新建」
          </div>
        )}
        {rows.map((r) =>
          r.kind === 'header' ? (
            <div
              key={`h-${r.section}`}
              className="px-2.5 pb-1 pt-2.5 text-[10px] font-semibold tracking-wider text-[var(--text-3)]"
            >
              {r.section === '节点' && fc
                ? `节点 · ${fc.name}`
                : r.section === '流程' && flows
                  ? `流程 · ${flows.length}`
                  : r.section}
            </div>
          ) : (
            <button
              key={r.entry.id}
              type="button"
              data-testid="cmd-palette-item"
              data-active={r.idx === sel}
              onMouseEnter={() => setSel(r.idx)}
              onClick={() => run(r.entry)}
              className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors duration-75 ${
                r.idx === sel
                  ? 'bg-[color-mix(in_srgb,var(--accent)_14%,transparent)]'
                  : 'hover:bg-[color-mix(in_srgb,white_4%,transparent)]'
              }`}
            >
              {r.entry.icon && <span className="shrink-0 text-[var(--text-3)]">{r.entry.icon}</span>}
              <span className="min-w-0 flex-1">
                <span
                  className={`block truncate text-[13px] ${
                    r.idx === sel ? 'text-[var(--text)]' : 'text-[var(--text-2)]'
                  }`}
                >
                  {r.entry.label}
                </span>
                {r.entry.sub && <span className="block truncate text-[11px] text-[var(--text-3)]">{r.entry.sub}</span>}
              </span>
              {r.entry.kbd && <kbd className="shrink-0">{r.entry.kbd}</kbd>}
            </button>
          )
        )}
        {flowsFailed && (
          <div className="px-3 py-2.5 text-center text-[12px] text-[var(--text-3)]">流程加载失败</div>
        )}
        {!flowsFailed && flows === null && (
          <div className="px-3 py-2.5 text-center text-[12px] text-[var(--text-3)]">加载流程中…</div>
        )}
      </div>
      {/* 底部快捷键提示 */}
      <div className="mt-3 flex items-center gap-3 border-t border-[var(--border)] pt-2.5 text-[11px] text-[var(--text-3)]">
        <span className="flex items-center gap-1">
          <kbd>↑</kbd>
          <kbd>↓</kbd>
          选择
        </span>
        <span className="flex items-center gap-1">
          <kbd>↵</kbd>
          执行
        </span>
        <span className="flex items-center gap-1">
          <kbd>Esc</kbd>
          关闭
        </span>
        <span className="ml-auto">{inEditor ? '⌘K 与 F2 节点搜索互斥' : '任意页面 ⌘K 唤起'}</span>
      </div>
    </Modal>
  )
}
