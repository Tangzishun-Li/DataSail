/* FlowCanvas 浮层组件：中文缩放控件 / 节点悬浮预览 / 节点搜索浮层 / 快捷键面板。
 * 从 FlowCanvas 拆出（A6 结构优化）：纯展示组件与画布主逻辑解耦。 */
import { useEffect, useRef, useState } from 'react'
import type { CSSProperties, RefObject } from 'react'
import type { Node } from '@xyflow/react'
import { NODE_META } from '../types'
import type { RFNodeData } from '../lib/dsl'
import { nodeAccent } from './FlowNodeCard'
import ResultTable from './ResultTable'

/* ============ 自定义中文缩放控件（替代默认英文 Controls，含 C1 缩放百分比显示与 50%/100%/适应画布预设） ============
 * H4：自动收起（默认开）——鼠标离开 2s 收成单个百分比圆钮（180ms ds-pop 悬停展开）；
 * 开关由设置页 S1 持久化到 prefs，经 autoCollapse prop 传入。 */
export function CustomControls({
  zoomPct,
  onZoomIn,
  onZoomOut,
  onFit,
  onZoomTo,
  autoCollapse = true,
}: {
  zoomPct: number
  onZoomIn: () => void
  onZoomOut: () => void
  onFit: () => void
  onZoomTo: (pct: number) => void
  autoCollapse?: boolean
}) {
  const [collapsed, setCollapsed] = useState(false)
  const rootRef = useRef<HTMLElement | null>(null)
  const leaveTimer = useRef<number | null>(null)
  const pointerInside = useRef(false)
  const setRootRef = (el: HTMLElement | null) => {
    rootRef.current = el
  }
  const clearTimer = () => {
    if (leaveTimer.current !== null) {
      window.clearTimeout(leaveTimer.current)
      leaveTimer.current = null
    }
  }
  /* H4 自动收起：document mousemove + getBoundingClientRect 判定悬停。
   * 不用 React onMouseLeave —— 收起↔展开会替换根元素（DOM 交换），浏览器对静止指针下的 DOM 替换
   * 不派发 mouseout（下一次 mousemove 的 mouseout 落在已脱离文档的旧元素上，leave 事件丢失，
   * 表现为悬停展开后移开不再收起）；矩形判定与 DOM 交换无关，天然免疫。 */
  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      const el = rootRef.current
      if (!el) return
      const r = el.getBoundingClientRect()
      const inside =
        e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom
      if (inside === pointerInside.current) return
      pointerInside.current = inside
      if (!autoCollapse) return
      clearTimer()
      if (inside) {
        setCollapsed(false)
      } else {
        leaveTimer.current = window.setTimeout(() => {
          // 键盘仍在操作缩放按钮时保留焦点，不让计时器移除当前按钮。
          if (!rootRef.current?.querySelector(':focus-visible')) setCollapsed(true)
        }, 2000)
      }
    }
    window.addEventListener('mousemove', onMove)
    return () => {
      window.removeEventListener('mousemove', onMove)
      clearTimer()
    }
  }, [autoCollapse])
  const popStyle = { '--dur': '180ms' } as CSSProperties
  const btn =
    'flex h-7 w-14 items-center justify-center text-[var(--text-2)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)]'
  const presetBtn =
    'flex h-7 w-14 items-center justify-center text-[11px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)]'
  /* 收起态：单个百分比圆钮（悬停/点击展开） */
  if (autoCollapse && collapsed) {
    return (
      <button
        ref={setRootRef}
        className="ds-pop motion-reduce:animate-none absolute bottom-3 left-3 z-10 flex h-11 w-11 items-center justify-center rounded-full border border-[var(--border)] bg-[var(--canvas-hud-bg)] font-mono text-[11px] tabular-nums text-[var(--text-2)] shadow-[var(--shadow-md)] backdrop-blur transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)]"
        style={popStyle}
        onClick={(e) => {
          e.stopPropagation()
          setCollapsed(false)
          if (e.detail === 0) requestAnimationFrame(() => rootRef.current?.querySelector('button')?.focus())
        }}
        title={`缩放控件（当前 ${Math.round(zoomPct)}%）· 悬停展开`}
        aria-label="展开缩放控件"
      >
        {Math.round(zoomPct)}%
      </button>
    )
  }
  return (
    <div
      ref={setRootRef}
      onBlur={e => {
        if (!autoCollapse || pointerInside.current || e.currentTarget.contains(e.relatedTarget)) return
        clearTimer()
        leaveTimer.current = window.setTimeout(() => {
          if (!rootRef.current?.contains(document.activeElement)) setCollapsed(true)
        }, 2000)
      }}
      className="ds-pop motion-reduce:animate-none absolute bottom-3 left-3 z-10 flex flex-col overflow-hidden rounded-lg border border-[var(--border)] bg-[var(--canvas-hud-bg)] shadow-[var(--shadow-md)] backdrop-blur"
      style={popStyle}
    >
      <button className={btn} onClick={onZoomIn} title="放大（Ctrl+滚轮）" aria-label="放大">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
          <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      </button>
      <div className="h-px bg-[var(--border)]" />
      <button className={btn} onClick={onZoomOut} title="缩小（Ctrl+滚轮）" aria-label="缩小">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
          <path d="M3 8h10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      </button>
      <div className="h-px bg-[var(--border)]" />
      <div
        className="flex h-7 w-14 items-center justify-center font-mono text-[11px] tabular-nums text-[var(--text-2)]"
        title={`当前缩放 ${zoomPct}%`}
      >
        {Math.round(zoomPct)}%
      </div>
      <div className="h-px bg-[var(--border)]" />
      <button className={presetBtn} onClick={() => onZoomTo(50)} title="缩放到 50%">
        50%
      </button>
      <button className={presetBtn} onClick={() => onZoomTo(100)} title="回到 100%">
        100%
      </button>
      <button className={presetBtn} onClick={onFit} title="适应画布" aria-label="适应画布">
        适应画布
      </button>
    </div>
  )
}

/* ============ H4：首次进入操作提示（localStorage ds_canvas_hint_seen） ============
 * 挂载时若无标记 → 缩放控件上方气泡，7s 自动消失（不持久化，下次进入仍会提示）；
 * 勾选「不再提示」→ 写入 localStorage，此后不再出现。
 * 注：DataSail 缩放控件位于左下（AFFiNE 在右下），气泡锚定在缩放控件上方。 */
export function FirstRunHint() {
  const [visible, setVisible] = useState(() => {
    try {
      return !localStorage.getItem('ds_canvas_hint_seen')
    } catch {
      return false
    }
  })
  useEffect(() => {
    if (!visible) return
    const t = window.setTimeout(() => setVisible(false), 7000)
    return () => window.clearTimeout(t)
  }, [visible])
  const dismissForever = () => {
    try {
      localStorage.setItem('ds_canvas_hint_seen', '1')
    } catch {
      /* ignore */
    }
    setVisible(false)
  }
  if (!visible) return null
  return (
    <div
      data-testid="ds-first-run-hint"
      className="ds-pop motion-reduce:animate-none absolute bottom-56 left-3 z-20 w-[300px] rounded-lg border border-[var(--border-accent)] bg-[var(--bg1)]/95 p-3 shadow-[var(--shadow-md)] backdrop-blur"
      style={{ '--dur': '180ms' } as CSSProperties}
      onClick={(e) => e.stopPropagation()}
    >
      <div className="text-[11px] leading-relaxed text-[var(--text)]">
        滚轮缩放 · 中/右键拖动平移 · Ctrl+滚轮缩放 · 双击节点聚焦
      </div>
      <label className="mt-2 flex w-fit cursor-pointer select-none items-center gap-1.5 text-[10px] text-[var(--text-3)] hover:text-[var(--text-2)]">
        <input
          type="checkbox"
          className="h-3 w-3 accent-[var(--accent)]"
          onChange={dismissForever}
          aria-label="不再提示"
        />
        不再提示
      </label>
    </div>
  )
}

/* ============ Run 13：节点悬浮数据预览（hover 显示前 5 行） ============ */
export function HoverPreview({
  data,
  label,
  x,
  y,
  onEnter,
  onClose,
}: {
  data: { schema: { name: string; type: string }[]; records: any[] }
  label: string
  x: number
  y: number
  /** 指针进入卡片：取消 FlowCanvas 侧的关闭宽限（节点→卡片过渡不闪关） */
  onEnter?: () => void
  onClose: () => void
}) {
  const records = data.records ?? []
  const cols = data.schema?.slice(0, 6).map((c) => c.name) ?? []
  const left = Math.min(x, (window.innerWidth || 1400) - 360)
  const top = Math.min(y, (window.innerHeight || 800) - 200)
  return (
    <div
      className="pointer-events-auto absolute z-30 w-[330px] overflow-hidden rounded-lg border border-[var(--border)] bg-[var(--bg1)]/98 shadow-2xl backdrop-blur"
      style={{ left, top }}
      onMouseEnter={onEnter}
      onMouseLeave={onClose}
    >
      <div className="flex items-center gap-2 border-b border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5">
        <span className="inline-block h-1.5 w-1.5 rounded-full bg-[var(--ok)]" />
        <span className="truncate text-[11px] font-medium text-[var(--text)]">{label}</span>
        <span className="ml-auto shrink-0 text-[10px] text-[var(--text-3)]">
          {records.length} 行 · 前 {Math.min(records.length, 5)} 行
        </span>
      </div>
      {records.length === 0 ? (
        <div className="px-3 py-3 text-center text-[11px] text-[var(--text-3)]">无记录</div>
      ) : (
        // p-2 放滚动容器外：sticky 表头贴齐滚动区顶边，滚动时不留空隙带
        <div className="p-2">
          <ResultTable
            tableClassName="!text-[10px]"
            columns={cols.map((c) => ({ key: c, label: c, width: 90, mono: true }))}
            rows={records.slice(0, 5) as Record<string, unknown>[]}
            resizable
            maxHeight={160}
            emptyText="无记录"
          />
        </div>
      )}
    </div>
  )
}

/* ============ Run 13：快捷键面板（Ctrl+/） ============ */
export function ShortcutTable({ groups }: { groups: { title: string; items: [string, string][] }[] }) {
  return (
    <div className="space-y-4">
      {groups.map((g) => (
        <div key={g.title}>
          <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--text-3)]">{g.title}</div>
          <div className="space-y-1">
            {g.items.map(([keys, desc]) => (
              <div key={keys} className="flex items-center justify-between gap-3 rounded px-2 py-1 hover:bg-[var(--bg2)]">
                <kbd className="rounded border border-[var(--border-strong)] bg-[var(--bg3)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-info)]">
                  {keys}
                </kbd>
                <span className="text-right text-[11px] text-[var(--text-2)]">{desc}</span>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}

/* ============ F2：画布节点搜索浮层（Ctrl+F，画布顶部中央窄条，不挡画布主体） ============
 * 纯展示：匹配计算 / 定位跳转由 FlowCanvas 负责，本组件只渲染并转发键盘交互。 */
export function NodeSearchBar({
  query,
  onQueryChange,
  matches,
  selectedIndex,
  inputRef,
  listRef,
  onMove,
  onSelect,
  onClose,
}: {
  query: string
  onQueryChange: (q: string) => void
  /** 实时过滤后的节点（按画布顺序） */
  matches: Node[]
  /** 当前高亮的匹配序号 */
  selectedIndex: number
  inputRef: RefObject<HTMLInputElement | null>
  listRef: RefObject<HTMLDivElement | null>
  /** ↑/↓ 移动高亮（方向：1 下 / -1 上） */
  onMove: (dir: 1 | -1) => void
  /** 鼠标选择某条（设序号并定位） */
  onSelect: (i: number) => void
  onClose: () => void
}) {
  const showEmpty = query.trim().length > 0 && matches.length === 0
  return (
    <div
      className="absolute left-1/2 top-3 z-30 w-[420px] -translate-x-1/2 overflow-hidden rounded-lg border border-[var(--accent)]/40 bg-[var(--bg1)]/95 shadow-2xl backdrop-blur transition-colors focus-within:border-[var(--accent)]/70 focus-within:ring-2 focus-within:ring-[#3b82f6]/15"
      onClick={(e) => e.stopPropagation()}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          onClose()
          e.stopPropagation()
        }
      }}
    >
      {/* 输入行：搜索图标 + 输入框（容器 focus-within 承担聚焦态）+ 计数 + 关闭 */}
      <div className="flex items-center gap-2 px-2.5 py-2">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none" className="shrink-0 text-[var(--text-3)]">
          <circle cx="7" cy="7" r="5" stroke="currentColor" strokeWidth="1.4" />
          <path d="M11 11l3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
        <input
          ref={inputRef}
          className="min-w-0 flex-1 bg-transparent text-[13px] text-[var(--text)] outline-none placeholder:text-[var(--text-3)]"
          placeholder="搜索节点名称 / 类型 / 数据源…"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') {
              e.preventDefault()
              onMove(1)
            } else if (e.key === 'ArrowUp') {
              e.preventDefault()
              onMove(-1)
            } else if (e.key === 'Enter') {
              e.preventDefault()
              onSelect(selectedIndex)
            }
          }}
        />
        <span className="shrink-0 text-[10px] tabular-nums text-[var(--text-3)]">
          {matches.length ? `${selectedIndex + 1}/${matches.length}` : ''}
        </span>
        <button
          onClick={onClose}
          className="shrink-0 rounded px-1 text-[var(--text-3)] hover:text-[var(--text)]"
          title="关闭（Esc）"
          aria-label="关闭搜索"
        >
          <svg width="11" height="11" viewBox="0 0 16 16" fill="none">
            <path d="M3 3l10 10M13 3L3 13" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
          </svg>
        </button>
      </div>

      {/* 结果列表：节点名 + 类型色点 + 数据源名（若有）；↑/↓ 高亮、Enter/点击定位 */}
      {matches.length > 0 && (
        <div ref={listRef} className="max-h-44 overflow-y-auto border-t border-[var(--border)] py-1">
          {matches.map((n, i) => {
            const d = n.data as RFNodeData
            const meta = NODE_META[d.nodeType]
            const ds = d.datasourceName
            const active = i === selectedIndex
            return (
              <button
                key={n.id}
                data-active={active ? 'true' : undefined}
                onClick={() => onSelect(i)}
                onMouseEnter={() => onSelect(i)}
                title={`${d.label || meta?.label} · ${meta?.label}${ds ? ` · ${ds}` : ''}`}
                className={`flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left text-xs ${
                  active ? 'bg-[var(--accent)]/20 text-[var(--text)]' : 'text-[var(--text-2)] hover:bg-[var(--bg3)]'
                }`}
              >
                <span
                  className="inline-block h-1.5 w-1.5 shrink-0 rounded-full"
                  style={{ background: nodeAccent(d.nodeType) }}
                />
                <span className="min-w-0 flex-1 truncate">{d.label || meta?.label}</span>
                {ds && (
                  <span className="max-w-[150px] shrink-0 truncate text-[10px] text-[var(--text-3)]" title={ds}>
                    {ds}
                  </span>
                )}
              </button>
            )
          })}
        </div>
      )}

      {/* 未找到匹配节点 */}
      {showEmpty && (
        <div className="border-t border-[var(--border)] px-3 py-3 text-center text-[11px] text-[var(--text-3)]">
          未找到匹配节点
        </div>
      )}

      {/* 操作提示条 */}
      <div className="flex items-center justify-between border-t border-[var(--border)] bg-[var(--bg2)]/60 px-2.5 py-1 text-[10px] text-[var(--text-3)]">
        <span>↑/↓ 选择 · Enter 定位</span>
        <span>Esc 关闭</span>
      </div>
    </div>
  )
}
