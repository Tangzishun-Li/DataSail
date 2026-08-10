import { useEffect, useMemo, useRef, useState } from 'react'
import type { NodeCategory, NodeType } from '../types'
import { NODE_CATEGORY_LABEL, NODE_META } from '../types'
import { NodeIcon, nodeAccent } from './FlowNodeCard'

const ORDER: NodeCategory[] = ['input', 'process', 'output']

/** 分类装饰色（输入/处理/输出），与 NodePalette 分组标题一致 */
const CATEGORY_COLOR: Record<NodeCategory, string> = {
  input: '#3b82f6',
  process: '#22c55e',
  output: '#a78bfa',
}

const MENU_WIDTH = 288
const MENU_MAX_H = 380

interface Props {
  /** 屏幕坐标（fixed 定位；超出视口自动收敛） */
  x: number
  y: number
  /** 当前节点类型（该项打勾） */
  currentType: NodeType
  onSelect: (type: NodeType) => void
  onClose: () => void
}

/** H2：节点类型就地转换菜单——/ 斜杠菜单与右键「转换为…」共用。
 * T2 Menu 毛玻璃样式（ds-pop）+ 输入/处理/输出分组平铺（不嵌套）+ 即输即滤 +
 * ↑↓ 选择 Enter 确认 + 当前类型打勾。 */
export default function ConvertNodeMenu({ x, y, currentType, onSelect, onClose }: Props) {
  const [query, setQuery] = useState('')
  const [index, setIndex] = useState(0)
  const rootRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement>(null)

  /* 过滤后的平铺列表（分组标题不计入键盘索引；组内保持 NODE_META 声明顺序） */
  const flat = useMemo(() => {
    const q = query.trim().toLowerCase()
    const list: { type: NodeType; cat: NodeCategory }[] = []
    for (const [type, meta] of Object.entries(NODE_META) as [NodeType, (typeof NODE_META)[NodeType]][]) {
      if (
        q &&
        !meta.label.toLowerCase().includes(q) &&
        !meta.description.toLowerCase().includes(q) &&
        !type.toLowerCase().includes(q)
      )
        continue
      list.push({ type, cat: meta.category })
    }
    // 稳定排序：按分组顺序，组内保持声明顺序
    return list.sort((a, b) => ORDER.indexOf(a.cat) - ORDER.indexOf(b.cat))
  }, [query])

  /* 换词回到第一条 */
  useEffect(() => setIndex(0), [query])
  /* 打开即聚焦：/ 与右键路径都能直接输入过滤 */
  useEffect(() => {
    const t = setTimeout(() => inputRef.current?.focus(), 30)
    return () => clearTimeout(t)
  }, [])
  /* 键盘高亮行滚入可视区 */
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>('[data-active="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [index, query])
  /* 点击菜单外部关闭（mousedown 早于 click，先于画布选中变化收掉） */
  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) onClose()
    }
    window.addEventListener('mousedown', onDown)
    return () => window.removeEventListener('mousedown', onDown)
  }, [onClose])

  const move = (dir: 1 | -1) => {
    if (!flat.length) return
    setIndex((i) => (i + dir + flat.length) % flat.length)
  }

  const left = Math.max(8, Math.min(x, (window.innerWidth || 1440) - MENU_WIDTH - 8))
  const top = Math.max(8, Math.min(y, (window.innerHeight || 900) - MENU_MAX_H - 8))

  return (
    <div
      ref={rootRef}
      data-testid="convert-menu"
      className="ds-pop fixed z-50 overflow-hidden rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_92%,transparent)] shadow-[0_16px_48px_rgba(0,0,0,0.6),0_2px_8px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,255,255,0.05)] backdrop-blur-xl"
      style={{ left, top, width: MENU_WIDTH }}
      onClick={(e) => e.stopPropagation()}
    >
      {/* 搜索行：即输即滤 */}
      <div className="flex items-center gap-2 border-b border-[var(--border)] px-3 py-2.5">
        <svg width="12" height="12" viewBox="0 0 16 16" fill="none" className="shrink-0 text-[var(--text-3)]">
          <circle cx="7" cy="7" r="5" stroke="currentColor" strokeWidth="1.4" />
          <path d="M11 11l3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
        <input
          ref={inputRef}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') {
              e.preventDefault()
              move(1)
            } else if (e.key === 'ArrowUp') {
              e.preventDefault()
              move(-1)
            } else if (e.key === 'Enter') {
              e.preventDefault()
              const item = flat[index]
              if (item) onSelect(item.type)
            } else if (e.key === 'Escape') {
              e.stopPropagation()
              onClose()
            }
          }}
          className="min-w-0 flex-1 bg-transparent text-[13px] text-[var(--text)] outline-none placeholder:text-[var(--text-3)]"
          placeholder="输入过滤节点类型…"
        />
        <span className="shrink-0 text-[10px] tabular-nums text-[var(--text-3)]">
          {flat.length ? `${index + 1}/${flat.length}` : ''}
        </span>
      </div>

      {/* 分组平铺列表（一级不嵌套：组标题 + 类型行，图标 + 名称 + 描述） */}
      {flat.length > 0 ? (
        <div ref={listRef} className="max-h-[318px] overflow-y-auto px-1.5 py-1.5">
          {ORDER.map((cat) => {
            const items = flat.filter((f) => f.cat === cat)
            if (!items.length) return null
            return (
              <div key={cat}>
                <div className="mb-1 mt-1 flex items-center gap-1.5 px-1.5">
                  <span
                    className="inline-block h-1.5 w-1.5 shrink-0 rounded-full"
                    style={{ background: CATEGORY_COLOR[cat], boxShadow: `0 0 5px ${CATEGORY_COLOR[cat]}55` }}
                  />
                  <span className="text-[10px] font-semibold tracking-wider text-[var(--text-3)]">
                    {NODE_CATEGORY_LABEL[cat]}
                  </span>
                  <span className="ml-auto shrink-0 rounded-full border border-[var(--border)] bg-[var(--bg-card)] px-1.5 py-px text-[9px] tabular-nums text-[var(--text-3)]">
                    {items.length}
                  </span>
                </div>
                {items.map((item) => {
                  const meta = NODE_META[item.type]
                  const isCurrent = item.type === currentType
                  const active = flat.indexOf(item) === index
                  return (
                    <button
                      key={item.type}
                      type="button"
                      data-testid="convert-item"
                      data-node-type={item.type}
                      data-current={isCurrent ? 'true' : undefined}
                      data-active={active ? 'true' : undefined}
                      onClick={() => onSelect(item.type)}
                      onMouseEnter={() => setIndex(flat.indexOf(item))}
                      title={isCurrent ? `${meta.label}（当前类型）` : `转换为「${meta.label}」`}
                      className={`flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left transition-colors duration-100 ${
                        active
                          ? 'bg-[color-mix(in_srgb,var(--accent)_16%,transparent)]'
                          : 'hover:bg-[color-mix(in_srgb,white_5%,transparent)]'
                      }`}
                    >
                      <NodeIcon type={item.type} accent={nodeAccent(item.type)} />
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center gap-1.5">
                          <span className="truncate text-[13px] font-medium text-[var(--text)]">{meta.label}</span>
                          {isCurrent && (
                            <svg
                              width="11"
                              height="11"
                              viewBox="0 0 16 16"
                              fill="none"
                              className="shrink-0 text-[#22c55e]"
                              aria-label="当前类型"
                            >
                              <path
                                d="M3 8.5l3.5 3.5L13 4.5"
                                stroke="currentColor"
                                strokeWidth="1.8"
                                strokeLinecap="round"
                                strokeLinejoin="round"
                              />
                            </svg>
                          )}
                        </span>
                        <span className="block truncate text-[11px] text-[var(--text-3)]">{meta.description}</span>
                      </span>
                    </button>
                  )
                })}
              </div>
            )
          })}
        </div>
      ) : (
        <div className="px-3 py-6 text-center text-xs text-[var(--text-3)]">未找到匹配类型</div>
      )}

      {/* 操作提示条 */}
      <div className="flex items-center justify-between border-t border-[var(--border)] px-3 py-1 text-[10px] text-[var(--text-3)]">
        <span>↑/↓ 选择 · Enter 转换</span>
        <span>Esc 关闭</span>
      </div>
    </div>
  )
}
