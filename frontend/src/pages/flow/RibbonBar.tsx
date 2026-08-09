/* Office/WPS 风格功能区（问题12）：标签页 + 工具按钮 + 图标。
 * 从 FlowEditorPage 拆出（A6 结构优化）。 */
import type { ReactNode } from 'react'

/** 功能区标签页（文件 / 编辑 / 运行 / 视图 / 数据） */
export type RibbonTab = 'file' | 'edit' | 'run' | 'view' | 'data'

/* ============ Office/WPS 风格功能区（问题12） ============ */

export const RIB_TABS: { key: RibbonTab; label: string }[] = [
  { key: 'file', label: '文件' },
  { key: 'edit', label: '编辑' },
  { key: 'run', label: '运行' },
  { key: 'view', label: '视图' },
  { key: 'data', label: '数据' },
]

/** 功能区工具按钮：图标 + 小标签 + 可选快捷键提示，像 Office 一样成组摆放 */
export function RibbonTool({
  icon,
  label,
  onClick,
  hint,
  disabled,
  danger,
  primary,
  active,
}: {
  icon: ReactNode
  label: string
  onClick: () => void
  hint?: string
  disabled?: boolean
  danger?: boolean
  primary?: boolean
  active?: boolean
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      title={hint ? `${label}（${hint}）` : label}
      aria-pressed={active}
      className={`flex min-w-[58px] flex-col items-center gap-0.5 rounded-md border px-2 py-1 transition-colors disabled:cursor-not-allowed disabled:opacity-35 ${
        active
          ? 'border-[#3b82f6]/40 bg-[#3b82f6]/10 text-[#93c5fd]'
          : primary
            ? 'border-[#3b82f6]/50 bg-[#3b82f6]/15 text-[#93c5fd] hover:bg-[#3b82f6]/25'
            : danger
            ? 'border-transparent text-[#f87171] hover:border-[#ef4444]/40 hover:bg-[#ef4444]/10'
            : 'border-transparent text-[#c9c9d1] hover:border-[#3a3a41] hover:bg-[#232327]'
      }`}
    >
      <span className={`text-[#a1a1aa] ${primary ? '!text-[#93c5fd]' : danger ? '!text-[#f87171]' : ''}`}>{icon}</span>
      <span className="whitespace-nowrap text-[10px] leading-none">{label}</span>
      {hint && <span className="whitespace-nowrap text-[8px] leading-none text-[#6f6f78]">{hint}</span>}
    </button>
  )
}

/** 功能区分组：竖分隔线（Office 的「组」概念，不写字避免竖排文字） */
export function RibbonGroup({ children }: { children: ReactNode }) {
  return <div className="flex h-full items-center gap-1.5 border-r border-[#2a2a30] pr-3 last:border-r-0">{children}</div>
}

/* 功能区图标（12px 线性图标，无 emoji） */
const RI = ({ d, extra }: { d: string; extra?: string }) => (
  <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden>
    <path d={d} stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" {...(extra ? { opacity: extra } : {})} />
  </svg>
)

export const RIBBON_ICONS: Record<string, ReactNode> = {
  save: <RI d="M3 2h8l2 2v10H3z M11 2v4H5V2 M5 14v-4h6v4" />,
  copy: <RI d="M5 5h9v9H5z M2 11V2h9" />,
  export: <RI d="M8 2v8 M5 7l3 3 3-3 M2 13h12" />,
  import: <RI d="M8 2v8 M5 7l3-3 3 3 M2 13h12" />,
  share: <RI d="M6 5h7v7 M13 5L5 13 M11 9a2 2 0 11-3 3" />,
  archive: <RI d="M2 4h12v9H2z M2 4l1-2h10l1 2 M6 8h4" />,
  trash: <RI d="M2 4h12 M6 4V2h4v2 M4 4l1 10h6l1-10 M6.5 7v4 M9.5 7v4" />,
  undo: <RI d="M6 3L2 7l4 4 M2 7h7a5 5 0 015 5" />,
  redo: <RI d="M10 3l4 4-4 4 M14 7H7a5 5 0 00-5 5" />,
  layout: <RI d="M2 2h5v5H2z M9 2h5v5H9z M2 9h5v5H2z M9 9h5v5H9z" />,
  delete: <RI d="M8 1v7 M8 8l4-4 M8 8L4 4 M8 8l4 4 M8 8L4 12" />,
  play: <RI d="M4 2l10 6-10 6z" />,
  publish: <RI d="M8 2v9 M5 5l3-3 3 3 M2 14h12" />,
  runs: <RI d="M8 1a7 7 0 110 14A7 7 0 018 1 M8 4v4l3 2" />,
  clock: <RI d="M8 1a7 7 0 110 14A7 7 0 018 1 M8 4v4l3 2" />,
  palette: <RI d="M2 4h12v8H2z M5 9h.01 M8 9h.01 M11 9h.01 M6 12h4" />,
  panel: <RI d="M2 2h12v12H2z M6 2v12" />,
  minimap: <RI d="M2 4a2 2 0 012-2h8a2 2 0 012 2v8a2 2 0 01-2 2H4a2 2 0 01-2-2z M2 6h12" />,
  book: <RI d="M2 2h4a3 3 0 013 3v9a3 3 0 00-3-3H2z M14 2h-4a3 3 0 00-3 3v9a3 3 0 013-3h4z" />,
  db: <RI d="M2 4c0-1.1 2.7-2 6-2s6 .9 6 2-2.7 2-6 2-6-.9-6-2z M2 4v8c0 1.1 2.7 2 6 2s6-.9 6-2V4 M2 8c0 1.1 2.7 2 6 2s6-.9 6-2" />,
  // Run 13：测试用例（烧瓶）/ Webhook（节点与钩子）
  vial: <RI d="M6 2h4 M7 2v5L3 13a2 2 0 002 2h6a2 2 0 002-2L9 7V2 M5 11h6" />,
  webhook: <RI d="M8 13a3 3 0 100-6 3 3 0 000 6z M8 13v3 M5.5 11L3 13 M11 9l4-4 M13 5h2v2" />,
}
