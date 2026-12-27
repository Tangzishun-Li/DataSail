import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import ResultTable from './ResultTable'
import type { ResultColumn } from './ResultTable'
import type { DebugResult } from '../types'

/** Run27-D 结果全屏浮层开启标志：挂载期间编辑器/画布快捷键让位
 * （与 CommandPalette.commandPaletteActive / FlowCanvas.nodeSearchActive 同一约定，
 * FlowEditorPage 与 FlowCanvas 的 keydown 守卫同步检查）。 */
export const resultFullscreenActive = { current: false }

// 按需加载 ECharts：只有试运行结果是图表节点时才拉取（与 FlowEditorPage 同策略）
const ChartView = lazy(() => import('./ChartView'))

/**
 * Run27-D 试运行结果「全屏查看」：独立全屏浮层（portal 到 body，fixed inset-0 z-50），
 * 复用 ResultTable 组件——stickyHeader / 列宽拖拽 / 列排序 / 行内搜索 / 右键复制 / 单元格 title 全保留。
 * 与 CommandPalette 相同的让位约定：挂载期间置 resultFullscreenActive，编辑器/画布快捷键让位
 * （FlowEditorPage 与 FlowCanvas 的 keydown 守卫同步检查）。
 */
export default function ResultFullscreen({
  debug,
  fieldNotes,
  onClose,
  onExportCsv,
}: {
  debug: DebugResult
  fieldNotes?: Record<string, string>
  onClose: () => void
  onExportCsv?: (rows: any[], columns: string[]) => void
}) {
  const output = useMemo(() => debug.output?.records ?? [], [debug])
  const allCols = useMemo(() => {
    const names = new Set<string>()
    for (const r of output) for (const k of Object.keys(r)) names.add(k)
    return [...names]
  }, [output])

  // 大结果集分段加载（与面板 A3 一致：200 行/段），全屏内保留「加载更多」
  const [rowLimit, setRowLimit] = useState(200)
  const rows = output.slice(0, rowLimit)

  // Esc 关闭（输入框内不劫持，与 Run25-B 全屏编辑同一约定）；退出按钮在右上角
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      const t = e.target as HTMLElement | null
      const tag = t?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || t?.isContentEditable) return
      onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  /* 让位标志：全屏浮层挂载期间编辑器/画布快捷键让位（Ctrl+S / Ctrl+Enter / Delete / Ctrl+Z 等） */
  useEffect(() => {
    resultFullscreenActive.current = true
    return () => {
      resultFullscreenActive.current = false
    }
  }, [])

  // 表格区域高度：占满视口剩余（头部/统计行固定，表格内部滚动）
  const tableWrapRef = useRef<HTMLDivElement>(null)
  const [tableMaxH, setTableMaxH] = useState(600)
  useEffect(() => {
    const el = tableWrapRef.current
    if (!el) return
    const ro = new ResizeObserver(() => setTableMaxH(el.clientHeight))
    ro.observe(el)
    setTableMaxH(el.clientHeight)
    return () => ro.disconnect()
  }, [])

  const columns: ResultColumn[] = useMemo(
    () =>
      allCols.map((c) => ({
        key: c,
        label: fieldNotes?.[c] ?? c,
        width: 140,
        mono: true,
      })),
    [allCols, fieldNotes]
  )
  // Run40-E：输出层脱敏列清单（列头 🔒 提示「已脱敏」）
  const maskedColumns = useMemo(() => debug.output?._masked_columns ?? [], [debug])

  const truncated = debug.output?._truncated

  return createPortal(
    <div
      data-testid="debug-fullscreen"
      className="ds-fade-in fixed inset-0 z-50 flex flex-col bg-[var(--bg0)]"
      role="dialog"
      aria-modal="true"
      aria-label="试运行结果全屏查看"
    >
      {/* 头部：标题 + 状态 + 统计 + 退出 */}
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-[var(--border)] bg-[var(--bg1)] px-3 py-2.5">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1">
          <span className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text)]">
            试运行结果
            {debug.error ? (
              <span className="inline-flex items-center gap-1 rounded-md border border-[var(--danger)]/30 bg-[var(--danger-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-danger)]">
                <i className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--danger)]" />
                运行失败
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 rounded-md border border-[var(--ok)]/30 bg-[var(--ok-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-ok)]">
                <i className="ds-pulse-dot !h-1.5 !w-1.5" />
                成功
              </span>
            )}
          </span>
          <span data-testid="debug-fullscreen-stats" className="truncate text-[11px] text-[var(--text-3)]">
            耗时 {debug.duration_ms} ms · 共 {output.length} 行 · {allCols.length} 列
            {output.length > rowLimit ? ` · 已加载 ${rows.length} 行` : ''}
            {debug.output?.chart ? ' · 图表节点输出' : ''}
          </span>
        </div>
        {!!output.length && onExportCsv && (
          <button className="btn btn-primary shrink-0 text-xs" onClick={() => onExportCsv(output, allCols)}>
            下载 CSV
          </button>
        )}
        <button
          data-testid="debug-fullscreen-exit"
          onClick={onClose}
          className="btn shrink-0 px-2.5 py-1 text-[11px]"
          title="退出全屏 (Esc)"
        >
          退出
          <kbd className="ml-1 rounded border border-[var(--border-strong)] bg-[var(--bg3)] px-1 text-[9px] leading-[14px] text-[var(--text-3)] max-md:hidden">
            Esc
          </kbd>
        </button>
      </div>

      {/* 主体：图表放大（如适用）+ 表格（复用 ResultTable） */}
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
        {debug.output?.chart && (
          <div className="shrink-0">
            <div className="label mb-1.5">图表预览（全屏放大）</div>
            <div className="rounded-md border border-[var(--border)] bg-[var(--bg0)] p-2">
              <Suspense fallback={<div className="h-[340px] animate-pulse bg-[var(--bg1)]" />}>
                <ChartView chart={debug.output.chart} height={340} />
              </Suspense>
            </div>
          </div>
        )}

        {/* W1：结果被截断 → 明确提示（与面板一致） */}
        {truncated && (
          <div className="shrink-0 rounded-md border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-3 py-2 text-[11px] leading-relaxed text-[var(--text-warn)]">
            ⚠ {debug.output?.warning || '结果行数超限已被截断'}
          </div>
        )}

        <div className="shrink-0">
          <div className="label mb-1.5">最终输出（全部 {allCols.length} 列）</div>
        </div>

        <div ref={tableWrapRef} className="min-h-[280px] flex-1">
          {rows.length === 0 ? (
            <div className="rounded-md border border-dashed border-[var(--border)] p-6 text-center text-xs text-[var(--text-3)]">
              无记录
            </div>
          ) : (
            <ResultTable
              wrapperClassName="rounded-xl border border-[var(--border)] shadow-[var(--shadow-low)]"
              tableClassName="!text-xs"
              columns={columns}
              rows={rows}
              stickyHeader
              resizable
              columnToggle
              storageKey="debug-fullscreen"
              maxHeight={tableMaxH}
              emptyText="无记录"
              maskedColumns={maskedColumns}
            />
          )}
        </div>

        {output.length > rowLimit && (
          <button
            data-testid="debug-fullscreen-loadmore"
            onClick={() => setRowLimit((l) => l + 200)}
            className="relative z-10 shrink-0 rounded-md border border-[var(--border)] bg-[var(--bg2)] px-2 py-1.5 text-[11px] text-[var(--text-2)] hover:text-[var(--text)]"
          >
            加载更多（已显示 {rows.length} / {output.length} 行）
          </button>
        )}
      </div>
    </div>,
    document.body
  )
}
