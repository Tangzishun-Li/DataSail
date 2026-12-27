// H1：全局 ⌘K 命令面板（AFFiNE 借鉴）——搜索节点 / 跳转页面 / 执行命令一个输入框搞定
// 复用 components/ui.tsx Modal（title 缺省时无标题栏）+ index.css 令牌样式与 kbd（index.css:231）
// 交互：输入即过滤（按 流程/节点/导航/命令 四段分组）· ↑↓ 选择 · Enter 执行 · Esc 关闭 · 焦点自动落入输入框
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { Modal } from './ui'
import { NODE_META } from '../types'
import { toast } from '../lib/toast'
import { flowApi, getCurrentOrgId, getMe, type FlowChoice } from '../api/client'
import { formatTime } from '../lib/format'
import { applyThemeAndNotify, setThemePref } from '../lib/theme'
import { publishShortcut, searchShortcut } from '../lib/shortcuts'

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
let flowListCache: { scope: string; flows: FlowChoice[]; at: number } | null = null

function currentScope() {
  const me = getMe()
  return me ? `${me.id}:${Number(me.is_admin)}:${getCurrentOrgId() ?? 'personal'}` : ''
}

/* 本地最近打开（localStorage，最多 5 条，按时间倒序去重；不可用时静默降级） */
const RECENT_FLOWS_MAX = 5

function loadRecentFlows(scope: string): number[] {
  try {
    const raw = scope && localStorage.getItem(`datasail:recentFlows:${scope}`)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? parsed.filter(Number.isSafeInteger).slice(0, RECENT_FLOWS_MAX) : []
  } catch {
    return []
  }
}

function saveRecentFlows(scope: string, recents: number[]) {
  try {
    // 名称始终以本次可见列表为准，浏览器只按账号和空间记住顺序。
    if (scope) localStorage.setItem(`datasail:recentFlows:${scope}`, JSON.stringify(recents.slice(0, RECENT_FLOWS_MAX)))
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

const SECTION_ORDER: Section[] = ['节点', '命令', '流程', '导航']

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
  const resultsId = useId()
  const scope = currentScope()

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
  const [flows, setFlows] = useState<FlowChoice[] | null>(null)
  const [flowsFailed, setFlowsFailed] = useState(false)
  const recents = useMemo(() => loadRecentFlows(scope), [scope])
  const [reload, setReload] = useState(0)
  useEffect(() => {
    if (scope && flowListCache?.scope === scope && Date.now() - flowListCache.at < FLOW_LIST_CACHE_TTL) {
      setFlows(flowListCache.flows)
      return
    }
    flowListCache = null
    setFlows(null)
    setFlowsFailed(false)
    let alive = true
    flowApi
      .choices(true)
      .then((data) => {
        if (!alive || currentScope() !== scope) return
        flowListCache = { scope, flows: data, at: Date.now() }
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
  }, [scope, reload])

  const close = () => {
    commandPaletteActive.current = false
    onClose()
  }

  const q = query.trim().toLowerCase()

  /** 打开流程：写入本地最近打开（去重置顶、最多 5 条）后跳转编辑器 */
  const openFlow = (f: FlowChoice) => {
    if (scope !== currentScope()) return
    saveRecentFlows(scope, [f.id, ...recents.filter((id) => id !== f.id)])
    navigate(`/flows/${f.id}`)
  }
  const flowEntry = (f: FlowChoice, recent = false): CmdEntry => ({
    id: `flow-${f.id}`,
    section: '流程',
    label: f.name,
    sub: `#${f.id} · ${f.current_version || '草稿'} · ${formatTime(f.updated_at)}`,
    kbd: recent ? '最近' : '↵',
    hay: `${f.name} #${f.id} ${(f.tags ?? []).join(' ')} ${f.description || ''}`,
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
        for (const f of sorted) list.push(flowEntry(f))
      } else {
        const seen = new Set<number>()
        for (const r of recents) {
          const f = sorted.find((x) => x.id === r)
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
        id: 'cmd-import-table',
        section: '命令',
        label: '导入 Excel / CSV',
        sub: '从本机或文件资产选择表格，映射字段并建立流程',
        hay: '导入表格 上传文件 数据 xlsx xlsm excel csv 映射字段',
        run: () => navigate('/flows?import=table'),
      },
      {
        id: 'cmd-reuse-table',
        section: '命令',
        label: '换表复用',
        sub: '选择已有流程，用新表更新草稿',
        hay: '换表复用 更换表格 换文件 复用流程 日报 更新表格',
        run: () => navigate('/flows?show=reusable'),
      },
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
              kbd: publishShortcut,
              hay: '发布 上线 publish 流程',
              run: () => window.dispatchEvent(new Event('datasail:publish')),
            },
          ]
        : []),
      {
        id: 'cmd-theme',
        section: '命令',
        label: document.documentElement.dataset.theme === 'dark' ? '切换到浅色主题' : '切换到深色主题',
        kbd: '↵',
        hay: '主题 明暗 亮色 浅色 深色 暗色 夜间 切换 外观 theme',
        run: () => {
          const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'
          setThemePref(next)
          applyThemeAndNotify(next)
          toast.success(next === 'dark' ? '已切换到深色主题' : '已切换到浅色主题')
        },
      },
      {
        id: 'cmd-theme-system',
        section: '命令',
        label: '主题跟随系统',
        hay: '跟随系统 自动 主题 外观 theme',
        run: () => {
          setThemePref('system')
          applyThemeAndNotify('system')
          toast.success('主题已跟随系统')
        },
      }
    )
    return list
  }, [inEditor, navItems, navigate, flows, recents, q, scope])

  /* 输入即过滤（命中 label / 类型 / 路径 / 关键字） */
  const filtered = useMemo(
    () => {
      const words = q.split(/\s+/)
      return entries.filter((e) => {
        const text = `${e.label} ${e.hay}`.toLowerCase()
        return words.every((word) => text.includes(word))
      })
    },
    [entries, q]
  )
  /* 按显示顺序分组，键盘与鼠标共用同一套索引。 */
  const groups = useMemo(() => {
    const g: { section: Section; items: CmdEntry[] }[] = []
    for (const s of SECTION_ORDER) {
      const items = filtered.filter((e) => e.section === s)
      if (items.length) g.push({ section: s, items })
    }
    return g
  }, [filtered])
  const choices = useMemo(() => groups.flatMap((g) => g.items), [groups])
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
    if (e.nativeEvent.isComposing || e.keyCode === 229) return
    const n = choices.length
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setSel((i) => (n ? (i + 1) % n : 0))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setSel((i) => (n ? (i - 1 + n) % n : 0))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      const item = choices[sel]
      if (item) run(item)
    }
    // Escape 关闭由 Modal 的全局 Esc 监听兜底（输入框内同样生效），此处不重复处理
  }

  const fc = flowContext.current
  return (
    <Modal width={640} ariaLabel="搜索与快捷操作" onClose={onClose}>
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
          placeholder={inEditor ? '搜索节点、流程或操作…' : '搜索流程、页面或操作…'}
          role="combobox"
          aria-expanded
          aria-autocomplete="list"
          aria-controls={resultsId}
          aria-activedescendant={choices[sel] ? `${resultsId}-${sel}` : undefined}
          aria-label="命令面板搜索"
          data-testid="cmd-palette-input"
          className="min-w-0 flex-1 bg-transparent text-[14px] text-[var(--text)] outline-none placeholder:text-[var(--text-3)]"
        />
        <kbd className="hidden md:inline">{searchShortcut}</kbd>
        <button type="button" className="btn btn-ghost md:hidden" onClick={close}>取消</button>
      </div>
      {/* 结果列表：ds-pop 入场 + max-h 内滚动 */}
      <div id={resultsId} role="listbox" aria-label="搜索结果" ref={listRef} className="ds-pop -mx-1 max-h-[min(420px,55dvh)] overflow-y-auto px-1 motion-reduce:animate-none">
        {rows.length === 0 && flows !== null && !flowsFailed && (
          <div className="px-3 py-10 text-center text-[12px] text-[var(--text-3)]">
            没找到匹配项。可以输入流程名、标签或「换表」试试。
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
              id={`${resultsId}-${r.idx}`}
              role="option"
              aria-selected={r.idx === sel}
              type="button"
              data-testid="cmd-palette-item"
              data-active={r.idx === sel}
              onMouseEnter={() => setSel(r.idx)}
              onClick={() => run(r.entry)}
              className={`flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors duration-75 ${
                r.idx === sel
                  ? 'bg-[color-mix(in_srgb,var(--accent)_14%,transparent)]'
                  : 'hover:bg-(--bg2)'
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
      </div>
      {flowsFailed && (
        <div className="flex items-center justify-between gap-2 pt-2 text-[12px] text-(--text-danger)">
          流程未能加载，其他操作仍可使用。
          <button type="button" className="btn" onClick={() => setReload((i) => i + 1)}>重试</button>
        </div>
      )}
        {!flowsFailed && flows === null && (
          <div className="px-3 py-2.5 text-center text-[12px] text-[var(--text-3)]">加载流程中…</div>
        )}
      {/* 底部快捷键提示 */}
      <div className="mt-3 hidden items-center gap-3 border-t border-[var(--border)] pt-2.5 text-[11px] text-[var(--text-3)] md:flex">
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
        <span className="ml-auto">{inEditor ? 'F2 在画布内查找节点' : '可按流程名、编号或标签搜索'}</span>
      </div>
    </Modal>
  )
}
