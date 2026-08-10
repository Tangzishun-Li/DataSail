/* FlowCanvas 浮层组件：中文缩放控件 / 节点悬浮预览 / 节点搜索浮层 / 快捷键面板。
 * 从 FlowCanvas 拆出（A6 结构优化）：纯展示组件与画布主逻辑解耦。 */
import type { RefObject } from 'react'
import type { Node } from '@xyflow/react'
import { NODE_META } from '../types'
import type { RFNodeData } from '../lib/dsl'
import { nodeAccent } from './FlowNodeCard'

/* ============ 自定义中文缩放控件（替代默认英文 Controls，含 C1 缩放百分比显示与 50%/100%/适应画布预设） ============ */
export function CustomControls({
  zoomPct,
  onZoomIn,
  onZoomOut,
  onFit,
  onZoomTo,
}: {
  zoomPct: number
  onZoomIn: () => void
  onZoomOut: () => void
  onFit: () => void
  onZoomTo: (pct: number) => void
}) {
  const btn =
    'flex h-7 w-14 items-center justify-center text-[var(--text-2)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)]'
  const presetBtn =
    'flex h-7 w-14 items-center justify-center text-[11px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)]'
  return (
    <div className="absolute bottom-3 left-3 z-10 flex flex-col overflow-hidden rounded-lg border border-[var(--border)] bg-[var(--bg1)]/90 shadow-lg backdrop-blur">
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

/* ============ Run 13：节点悬浮数据预览（hover 显示前 5 行） ============ */
export function HoverPreview({
  data,
  label,
  x,
  y,
  onClose,
}: {
  data: { schema: { name: string; type: string }[]; records: any[] }
  label: string
  x: number
  y: number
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
        <div className="overflow-x-auto p-2">
          <table className="tbl !text-[10px]">
            <thead>
              <tr>
                {cols.map((c) => (
                  <th key={c}>{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {records.slice(0, 5).map((r, i) => (
                <tr key={i}>
                  {cols.map((c) => (
                    <td key={c} className="max-w-[90px] truncate font-mono">
                      {formatHoverCell(r[c])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function formatHoverCell(v: any): string {
  if (typeof v === 'number' && Number.isFinite(v)) {
    if (Number.isInteger(v)) return v.toLocaleString('zh-CN')
    return Number(v.toFixed(6)).toLocaleString('zh-CN', { maximumFractionDigits: 6 })
  }
  return String(v ?? '')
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
