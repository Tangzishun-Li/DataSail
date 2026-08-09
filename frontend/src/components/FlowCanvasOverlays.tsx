/* FlowCanvas 浮层组件：中文缩放控件 / 节点悬浮预览 / 快捷键面板。
 * 从 FlowCanvas 拆出（A6 结构优化）：纯展示组件与画布主逻辑解耦。 */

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
    'flex h-7 w-14 items-center justify-center text-[#a1a1aa] transition-colors hover:bg-[#2b2b30] hover:text-[#e4e4e7]'
  const presetBtn =
    'flex h-7 w-14 items-center justify-center text-[11px] text-[#a1a1aa] transition-colors hover:bg-[#2b2b30] hover:text-[#e4e4e7]'
  return (
    <div className="absolute bottom-3 left-3 z-10 flex flex-col overflow-hidden rounded-lg border border-[#333338] bg-[#1c1c1f]/90 shadow-lg backdrop-blur">
      <button className={btn} onClick={onZoomIn} title="放大（Ctrl+滚轮）" aria-label="放大">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
          <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      </button>
      <div className="h-px bg-[#333338]" />
      <button className={btn} onClick={onZoomOut} title="缩小（Ctrl+滚轮）" aria-label="缩小">
        <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
          <path d="M3 8h10" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      </button>
      <div className="h-px bg-[#333338]" />
      <div
        className="flex h-7 w-14 items-center justify-center font-mono text-[11px] tabular-nums text-[#a1a1aa]"
        title={`当前缩放 ${zoomPct}%`}
      >
        {Math.round(zoomPct)}%
      </div>
      <div className="h-px bg-[#333338]" />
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
      className="pointer-events-auto absolute z-30 w-[330px] overflow-hidden rounded-lg border border-[#333338] bg-[#1c1c1f]/98 shadow-2xl backdrop-blur"
      style={{ left, top }}
      onMouseLeave={onClose}
    >
      <div className="flex items-center gap-2 border-b border-[#333338] bg-[#232327] px-3 py-1.5">
        <span className="inline-block h-1.5 w-1.5 rounded-full bg-[#22c55e]" />
        <span className="truncate text-[11px] font-medium text-[#e4e4e7]">{label}</span>
        <span className="ml-auto shrink-0 text-[10px] text-[#6f6f78]">
          {records.length} 行 · 前 {Math.min(records.length, 5)} 行
        </span>
      </div>
      {records.length === 0 ? (
        <div className="px-3 py-3 text-center text-[11px] text-[#6f6f78]">无记录</div>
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
          <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-[#6f6f78]">{g.title}</div>
          <div className="space-y-1">
            {g.items.map(([keys, desc]) => (
              <div key={keys} className="flex items-center justify-between gap-3 rounded px-2 py-1 hover:bg-[#232327]">
                <kbd className="rounded border border-[#3a3a41] bg-[#2b2b30] px-1.5 py-0.5 font-mono text-[10px] text-[#93c5fd]">
                  {keys}
                </kbd>
                <span className="text-right text-[11px] text-[#a1a1aa]">{desc}</span>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}
