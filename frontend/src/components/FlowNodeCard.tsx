import { Handle, Position, useStore } from '@xyflow/react'
import { lazy, Suspense } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { NOTE_COLORS, NOTE_FONT_SIZES, NOTE_FONT_ESCALATE, NOTE_WIDTH_DEFAULT, NOTE_ZOOM_ESCALATE, clampNoteWidth, NODE_META } from '../types'
import type { NodeType } from '../types'
import type { RFNodeData } from '../lib/dsl'
import type { ChartSpec } from './ChartView'
import { useFlowNodeActions } from './flowNodeActions'

// 按需加载 ECharts（~190KB gzip）：只有画布上出现图表节点小图时才拉取
const ChartView = lazy(() => import('./ChartView'))

/** 试运行着色：ok 绿 / error 红 / 未执行灰（Run 13） */
export type RunStatus = 'ok' | 'error' | 'skipped' | undefined

/* ---------- UI-T6：节点类型强调色（画布专用，不改全局 NODE_META） ----------
 * 按任务规范重绘 6 类核心节点：sql_source 蓝 / transform 紫 / branch 橙 /
 * output 绿 / start 青 / note 灰；其余类型沿用 NODE_META 现有色。
 */
const TYPE_ACCENT: Partial<Record<NodeType, string>> = {
  sql_source: '#3b82f6', // 蓝
  transform: '#8b5cf6', // 紫
  branch: '#f59e0b', // 橙
  output: '#22c55e', // 绿
  start: '#06b6d4', // 青
  note: '#71717a', // 灰
}

/** 节点类型 → 强调色（FlowCanvas 小地图着色共用，保证卡片与 MiniMap 一致） */
export function nodeAccent(type: NodeType): string {
  const meta = NODE_META[type]
  return TYPE_ACCENT[type] ?? (meta ? meta.color : '#3f3f46')
}

/* ---------- 节点图标（内联 SVG，14px 网格，随强调色渲染） ----------
 * 导出供 NodePalette（节点库条目 14px）与画布节点卡片共用同一套线性图标；
 * 画布 app 统一用 SVG 图标，不依赖彩色 emoji 的平台差异渲染。
 */
export const NODE_ICONS: Record<string, ReactNode> = {
  start: <path d="M5 3l6 4-6 4z" />,
  sql_source: (
    <>
      <ellipse cx="7" cy="4" rx="4.5" ry="2" />
      <path d="M2.5 4v6c0 1.1 2 2 4.5 2s4.5-.9 4.5-2V4" />
      <path d="M2.5 7c0 1.1 2 2 4.5 2s4.5-.9 4.5-2" />
    </>
  ),
  http_source: (
    <>
      <circle cx="7" cy="7" r="4.5" />
      <path d="M2.5 7h9" />
      <path d="M7 2.5c-2 1.8-2 7.2 0 9M7 2.5c2 1.8 2 7.2 0 9" />
    </>
  ),
  csv_source: (
    <>
      <path d="M2.5 3h9v8h-9z" />
      <path d="M2.5 5.5h9" />
      <path d="M6.5 5.5v5.5" />
    </>
  ),
  excel_source: (
    <>
      <path d="M4 2.5h4L11 5.5v6H4z" />
      <path d="M8 2.5V5.5h3" />
      <path d="M5.5 8h4M5.5 10h4" />
    </>
  ),
  constant: <path d="M5.5 2.5v9M8.5 2.5v9M2.5 5h9M2.5 9h9" />,
  join: (
    <>
      <path d="M2.5 2.5V6a2.5 2.5 0 0 0 2.5 2.5H7" />
      <path d="M11.5 2.5V6a2.5 2.5 0 0 1-2.5 2.5H7" />
      <path d="M7 8.5V11" />
      <path d="M5 11l2 2 2-2" />
    </>
  ),
  union: (
    <>
      <circle cx="5.6" cy="7" r="3" />
      <circle cx="8.4" cy="7" r="3" />
    </>
  ),
  transform: <path d="M2.5 2.5h9L7.5 7.2v3.3l-1 1.5V7.2z" />,
  // Run40-A：脚本节点 = 终端窗口 + 提示符（代码执行语义）
  script: (
    <>
      <path d="M2.5 3h9v8h-9z" />
      <path d="M4.5 5.6l1.5 1.2-1.5 1.2" />
      <path d="M7.5 8h2.5" />
    </>
  ),
  branch: (
    <>
      <path d="M7 2v3.5" />
      <path d="M3.5 5.5h7" />
      <path d="M3.5 5.5V7a2 2 0 0 0 2 2H7" />
      <path d="M10.5 5.5V7a2 2 0 0 1-2 2H7" />
    </>
  ),
  chart: (
    <>
      <path d="M2.5 11.5v-3M6.5 11.5v-5.5M10.5 11.5v-4" />
      <path d="M2 13h10" />
    </>
  ),
  validate: (
    <>
      <circle cx="7" cy="7" r="4.5" />
      <path d="M5 7.2l1.5 1.5L9.5 5.8" />
    </>
  ),
  window: (
    <>
      <path d="M2.5 3h9v7.5h-9z" />
      <path d="M2.5 5.8h9" />
      <path d="M5.2 5.8v4.7M8.8 5.8v4.7" />
    </>
  ),
  output: (
    <>
      <path d="M7 2v6M4.5 5.5L7 8l2.5-2.5" />
      <path d="M2.5 11.5h9" />
    </>
  ),
  subflow: (
    <>
      <rect x="2" y="2" width="10" height="10" rx="1.6" />
      <rect x="5" y="5" width="5.5" height="5.5" rx="1" />
      <path d="M7.75 8.25v2.25" />
    </>
  ),
  notify: (
    <>
      <path d="M7 2a3.6 3.6 0 0 1 3.6 3.6v1.8l1.1 1.65H2.3l1.1-1.65V5.6A3.6 3.6 0 0 1 7 2z" />
      <path d="M5.6 11.3a1.4 1.4 0 0 0 2.8 0" />
    </>
  ),
  note: (
    <>
      <path d="M3 2.5h8v7L8 12.5H3z" />
      <path d="M11 9.5H8v3" />
    </>
  ),
}

const DEFAULT_ICON = <path d="M7 2.5L11.5 7 7 11.5 2.5 7z" />
export { DEFAULT_ICON }

/** 节点类型图标（H2：转换菜单复用；颜色/边框/底色随强调色，150ms 过渡见注入样式） */
export function NodeIcon({ type, accent }: { type: NodeType; accent: string }) {
  return (
    <span
      className="ds-node-icon flex h-6 w-6 shrink-0 items-center justify-center rounded-[8px]"
      style={{
        color: accent,
        border: `1px solid ${accent}40`,
        background: `${accent}24`,
        boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.08)',
      }}
      aria-hidden="true"
    >
      <svg width="13" height="13" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
        {NODE_ICONS[type] ?? DEFAULT_ICON}
      </svg>
    </span>
  )
}

/* ---------- W4：锁定角标（右上角小锁图标，样式对齐现有状态角标：圆角胶囊 + 淡色底） ---------- */
export function LockBadge() {
  return (
    <span
      data-locked-badge
      className="flex shrink-0 items-center gap-0.5 rounded bg-[#f59e0b]/15 px-1 py-px text-[#fbbf24]"
      title="已锁定：不可拖动 / 删除 / 复制 / 断开（属性面板仍可编辑配置）"
    >
      <svg width="9" height="9" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <rect x="3" y="7" width="10" height="7" rx="1.5" stroke="currentColor" strokeWidth="1.4" />
        <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" stroke="currentColor" strokeWidth="1.4" />
      </svg>
    </span>
  )
}

/* ---------- UI-T6：节点卡片动效（本组件自注入，随组件加载生效） ---------- */
let nodeStylesInjected = false
function ensureNodeStyles() {
  if (nodeStylesInjected || typeof document === 'undefined') return
  nodeStylesInjected = true
  const style = document.createElement('style')
  style.id = 'ds-node-card-styles'
  style.textContent = `
/* ---- UI-T6 节点卡片：入场 / 选中微弹 / 删除淡出 / hover 上浮 ---- */
.ds-node-card {
  transition: transform 160ms cubic-bezier(0.2, 0.8, 0.2, 1),
    border-color 160ms cubic-bezier(0.2, 0.8, 0.2, 1),
    box-shadow 160ms cubic-bezier(0.2, 0.8, 0.2, 1),
    background 150ms cubic-bezier(0.2, 0.8, 0.2, 1);
}
/* H2：节点类型就地转换——图标（颜色/边框/渐变底）与表头分隔线 150ms 过渡（--dur-fast 同量级） */
.ds-node-icon {
  transition: color 150ms cubic-bezier(0.2, 0.8, 0.2, 1),
    border-color 150ms cubic-bezier(0.2, 0.8, 0.2, 1),
    background 150ms cubic-bezier(0.2, 0.8, 0.2, 1);
}
.ds-node-header {
  transition: border-color 150ms cubic-bezier(0.2, 0.8, 0.2, 1);
}
.ds-node-card:hover {
  transform: translateY(-2px);
}
@keyframes ds-node-enter {
  from { opacity: 0; transform: scale(0.94); }
}
.ds-node-enter {
  animation: ds-node-enter 0.2s cubic-bezier(0.2, 0.8, 0.2, 1) backwards;
}
@keyframes ds-node-select {
  0% { opacity: 0.55; transform: scale(0.965); }
  60% { transform: scale(1.015); }
  100% { transform: none; }
}
.ds-node-select {
  animation: ds-node-select 0.18s cubic-bezier(0.2, 0.8, 0.2, 1) backwards;
}
@keyframes ds-node-leave {
  to { opacity: 0; transform: scale(0.94); }
}
.ds-node-leave {
  animation: ds-node-leave 0.16s ease forwards;
}
@media (prefers-reduced-motion: reduce) {
  .ds-node-card { transition: none; }
  .ds-node-card:hover { transform: none; }
  .ds-node-enter, .ds-node-select, .ds-node-leave { animation: none !important; }
}
`
  document.head.appendChild(style)
}
ensureNodeStyles()

/* ---------- H3：节点 hover 快捷条 / 便签选中浮条（就近操作免右键） ----------
 * 浮条定位在卡片右上角外缘（-top-2.5 -right-2.5），与 React Flow 选中态视觉区分：
 * 深色毛玻璃胶囊 + 24px 图标钮；onPointerDown 拦截防误触拖拽，与 nodesDraggable 不冲突。
 */
const BAR_BASE =
  'absolute -right-2.5 -top-2.5 z-20 flex items-center gap-0.5 rounded-[10px] border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_90%,transparent)] p-0.5 shadow-[0_8px_24px_rgba(0,0,0,0.5),0_1px_4px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,255,255,0.06)] backdrop-blur-md transition-opacity duration-150 motion-reduce:transition-none'

function ActionBtn({
  dataAct,
  label,
  danger,
  onClick,
  children,
}: {
  dataAct: string
  label: string
  danger?: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      data-act={dataAct}
      title={label}
      aria-label={label}
      onClick={(e) => {
        e.stopPropagation()
        onClick()
      }}
      className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-[var(--text-2)] transition-colors duration-100 active:scale-95 ${
        danger
          ? 'hover:bg-[color-mix(in_srgb,var(--danger)_16%,transparent)] hover:text-[#f87171]'
          : 'hover:bg-white/10 hover:text-[var(--text)]'
      }`}
    >
      <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
        {children}
      </svg>
    </button>
  )
}

/** 常规节点 hover 快捷条：复制 / 断开连线 / 删除（删除钮 hover 红色警示） */
function NodeHoverBar({ nodeId }: { nodeId: string }) {
  const actions = useFlowNodeActions()
  if (!actions) return null
  return (
    <div
      data-hover-bar
      className={`${BAR_BASE} pointer-events-none opacity-0 group-hover:pointer-events-auto group-hover:opacity-100 group-focus-within:pointer-events-auto group-focus-within:opacity-100`}
      onPointerDown={(e) => e.stopPropagation()}
      onClick={(e) => e.stopPropagation()}
    >
      <ActionBtn dataAct="copy" label="复制节点（含连线）" onClick={() => actions.copyNode(nodeId)}>
        <path d="M5 5h9v9H5z M2 11V2h9" />
      </ActionBtn>
      <ActionBtn dataAct="disconnect" label="断开所有连线" onClick={() => actions.disconnectNode(nodeId)}>
        <path d="M8 1v6M8 8l4-4M8 8L4 4M8 8l4 4M8 8L4 12" />
      </ActionBtn>
      <ActionBtn dataAct="delete" danger label="删除节点" onClick={() => actions.deleteNode(nodeId)}>
        <path d="M2 4h12 M6 4V2h4v2 M4 4l1 10h6l1-10" />
      </ActionBtn>
    </div>
  )
}

/** 便签选中浮条：折叠 / 复制 / 改色（循环 NOTE_COLORS）/ 删除（A1-4 四钮适配版） */
function NoteActionBar({ nodeId, selected, collapsed }: { nodeId: string; selected: boolean; collapsed: boolean }) {
  const actions = useFlowNodeActions()
  if (!actions) return null
  return (
    <div
      data-note-bar
      className={`${BAR_BASE} ${selected ? 'opacity-100' : 'pointer-events-none opacity-0'}`}
      onPointerDown={(e) => e.stopPropagation()}
      onClick={(e) => e.stopPropagation()}
    >
      <ActionBtn dataAct="collapse" label={collapsed ? '展开便签' : '折叠便签'} onClick={() => actions.toggleNoteCollapse(nodeId)}>
        <path d={collapsed ? 'M1 3l3 3 3-3' : 'M1 5l3-3 3 3'} />
      </ActionBtn>
      <ActionBtn dataAct="copy" label="复制便签" onClick={() => actions.copyNode(nodeId)}>
        <path d="M5 5h9v9H5z M2 11V2h9" />
      </ActionBtn>
      <ActionBtn dataAct="color" label="改色（循环）" onClick={() => actions.cycleNoteColor(nodeId)}>
        <path d="M8 1.8a6.2 6.2 0 1 0 0 12.4c1.2 0 1.6-.8 1.6-1.6 0-1 .8-1.5 1.7-1.5H12a2.9 2.9 0 0 0 2.9-2.9A6.2 6.2 0 0 0 8 1.8z" />
        <circle cx="4.6" cy="6.4" r="0.9" fill="currentColor" stroke="none" />
        <circle cx="8" cy="4.4" r="0.9" fill="currentColor" stroke="none" />
        <circle cx="11.4" cy="6.4" r="0.9" fill="currentColor" stroke="none" />
      </ActionBtn>
      <ActionBtn dataAct="delete" danger label="删除便签" onClick={() => actions.deleteNode(nodeId)}>
        <path d="M2 4h12 M6 4V2h4v2 M4 4l1 10h6l1-10" />
      </ActionBtn>
    </div>
  )
}

export default function FlowNodeCard({
  data,
  selected,
  id,
  onToggleCollapse,
}: {
  data: RFNodeData
  selected?: boolean
  /** React Flow 注入的节点 id（K2：失败节点 AI 分析入口用） */
  id?: string
  /** M4：标题条常驻折叠按钮回调（写 config.collapsed，随 DSL 持久化） */
  onToggleCollapse?: (noteId: string) => void
}) {
  const meta = NODE_META[data.nodeType]
  const accent = nodeAccent(data.nodeType)
  // 便签节点：纯注释卡片，无连接点；底色/字号来自 config（C9）
  if (data.nodeType === 'note') {
    return (
      <NoteCard data={data} selected={selected} id={id} onToggleCollapse={onToggleCollapse} />
    )
  }
  // Run33-E：运行中实时状态优先于结果回填（liveStatus 由 SSE 事件驱动，着色规则同款）
  const status = ((data.liveStatus as RunStatus) ?? (data.runStatus as RunStatus)) as RunStatus
  // Run32-C：禁用节点——半透明 + 「已禁用」角标（disabled=true 时引擎跳过执行、输出空帧）
  const disabled = data.disabled === true
  // P1-2：定位反馈——data.flash 为时间戳时以 key 重挂载，触发描边闪烁动画（清除后回到静态 key，不反复重挂）
  const flashKey = data.flash ?? 'static'
  const chartSpec = nodeChartSpec(data)

  // 状态边框 + 光晕：选中(蓝) > 试运行(绿/红) > 类型色（细边框 + 微弱内发光）
  let borderColor = `${accent}40`
  let boxShadow = 'inset 0 1px 0 rgba(255,255,255,0.045), 0 2px 10px rgba(0,0,0,0.45)'
  if (selected) {
    borderColor = '#3b82f6'
    boxShadow = '0 0 0 1px rgba(59,130,246,0.4), 0 0 24px rgba(59,130,246,0.26), 0 4px 16px rgba(0,0,0,0.45), inset 0 1px 0 rgba(255,255,255,0.05)'
  } else if (status === 'ok') {
    borderColor = 'rgba(34,197,94,0.55)'
    boxShadow = 'inset 0 1px 0 rgba(255,255,255,0.045), 0 0 18px rgba(34,197,94,0.13), 0 2px 10px rgba(0,0,0,0.45)'
  } else if (status === 'error') {
    borderColor = 'rgba(239,68,68,0.55)'
    boxShadow = 'inset 0 1px 0 rgba(255,255,255,0.045), 0 0 18px rgba(239,68,68,0.15), 0 2px 10px rgba(0,0,0,0.45)'
  }
  const cardStyle: CSSProperties = {
    minWidth: 190,
    maxWidth: 320,
    borderColor,
    boxShadow,
    // Run21-D：禁用节点半透明（保留布局与连线，视觉上「休眠」）
    ...(disabled ? { opacity: 0.45 } : {}),
  }

  return (
    <div
      key={flashKey}
      data-node-type={data.nodeType}
      data-node-disabled={disabled ? 'true' : undefined}
      className={`ds-node-card group relative rounded-[12px] border bg-[var(--bg2)] ${data.flash ? 'node-flash' : ''} ${
        selected ? 'ds-node-select' : 'ds-node-enter'
      } ${data.leaving ? 'ds-node-leave' : ''} ${selected ? 'ring-2 ring-[#3b82f6]/25' : ''} ${
        data.liveRunning ? 'ds-node-running' : ''
      }`}
      style={cardStyle}
    >
      <Handle type="target" position={Position.Left} />
      {/* H3：hover 快捷条（复制/断开连线/删除），浮在卡片右上角外缘 */}
      <NodeHoverBar nodeId={id ?? ''} />
      {/* UI-T6：试运行状态点（左上角，成功绿/失败红/跳过灰 + 脉冲），保留右上角文字角标 */}
      {status && (
        <span
          className="ds-pulse-dot absolute -left-1 -top-1 z-10 ring-2 ring-[#151517]"
          title={
            status === 'ok'
              ? '本次试运行成功'
              : status === 'skipped'
                ? '本次试运行已跳过（节点被禁用）'
                : `本次试运行失败：${data.runError ?? ''}`
          }
          style={
            {
              background: status === 'ok' ? '#22c55e' : status === 'skipped' ? '#9ca3af' : '#ef4444',
              '--accent-glow':
                status === 'ok' ? 'rgba(34,197,94,0.5)' : status === 'skipped' ? 'rgba(156,163,175,0.5)' : 'rgba(239,68,68,0.5)',
            } as CSSProperties
          }
        />
      )}
      <div className="ds-node-header flex items-center gap-2 border-b px-3 py-2" style={{ borderColor: `${accent}26` }}>
        <NodeIcon type={data.nodeType} accent={accent} />
        <span className="min-w-0 flex-1 truncate text-[13px] font-semibold text-[var(--text)]">{data.label || meta.label}</span>
        {/* Run32-C：已禁用角标（浅灰胶囊，排在锁定角标前） */}
        {disabled && (
          <span
            data-testid="node-disabled-badge"
            className="shrink-0 rounded bg-[#71717a]/20 px-1 py-px text-[9px] font-medium text-[var(--text-3)]"
            title="已禁用：引擎跳过执行，输出空帧（下游照常运行）"
          >
            已禁用
          </span>
        )}
        {/* W4：锁定角标（右上角小锁图标；锁定节点防误拖/误删/误复制） */}
        {data.locked && <LockBadge />}
        {/* 试运行状态角标（Run 13：成功绿 / 失败红 / 无状态不显示；Run32-C：skipped 灰） */}
        {status && (
          <span
            className={`shrink-0 rounded px-1 py-px text-[9px] font-medium ${
              status === 'ok'
                ? 'bg-[var(--ok)]/15 text-[var(--text-ok)]'
                : status === 'skipped'
                  ? 'bg-[#71717a]/20 text-[var(--text-3)]'
                  : 'bg-[var(--danger)]/15 text-[var(--text-danger)]'
            }`}
          >
            {status === 'ok' ? '成功' : status === 'skipped' ? '已跳过' : '失败'}
          </span>
        )}
        <span className="shrink-0 text-[10px] text-[var(--text-3)]">{meta.label}</span>
      </div>
      <div className="px-3 py-2 text-xs text-[var(--text-2)]">
        <NodeSummary data={data} />
      </div>
      {/* K2：失败节点旁「AI 分析」入口（点击 → 编辑器弹窗展示原因分析 + 修复建议） */}
      {status === 'error' && data.runError && typeof data.onExplainError === 'function' && (
        <div className="border-t px-2 pb-1.5 pt-1" style={{ borderColor: 'rgba(239,68,68,0.25)' }}>
          <button
            data-testid="node-ai-explain"
            onClick={(e) => {
              e.stopPropagation()
              data.onExplainError(id ?? '', data.runError)
            }}
            className="flex w-full items-center justify-center gap-1 rounded-md bg-[#ef4444]/10 py-1 text-[10px] font-medium text-[#fca5a5] transition-colors hover:bg-[#ef4444]/20 active:scale-[0.98]"
            title="让 AI 结合流程 DSL 分析失败原因并给出修复建议"
          >
            <svg width="9" height="9" viewBox="0 0 12 12" fill="none" aria-hidden="true">
              <path
                d="M6 1.5v2M6 8.5v2M1.5 6h2M8.5 6h2M3 3l1.4 1.4M7.6 7.6L9 9M9 3L7.6 4.4M3 9l1.4-1.4"
                stroke="currentColor"
                strokeWidth="1.1"
                strokeLinecap="round"
              />
              <circle cx="6" cy="6" r="1.6" stroke="currentColor" strokeWidth="1.1" />
            </svg>
            AI 分析
          </button>
        </div>
      )}
      {/* B2：试运行后图表节点直接在卡片下方渲染小图 */}
      {chartSpec && (
        <div className="border-t px-2 pb-1 pt-1.5" style={{ borderColor: `${accent}1f` }}>
          <Suspense fallback={<div className="h-[96px]" />}>
            <ChartView chart={chartSpec} compact />
          </Suspense>
        </div>
      )}
      <Handle type="source" position={Position.Right} />
    </div>
  )
}

/* ---------- M4 便签增强（AFFiNE 借鉴）：标题条常驻折叠 + 宽度可配 + zoom 联动字号 ---------- */
const NOTE_COLLAPSED_H = 36 // 折叠态窄条高度（px）

function NoteCard({
  data,
  selected,
  id,
  onToggleCollapse,
}: {
  data: RFNodeData
  selected?: boolean
  id?: string
  onToggleCollapse?: (noteId: string) => void
}) {
  const c = NOTE_COLORS[data.config?.color] ?? NOTE_COLORS.yellow
  const accent = nodeAccent('note')
  const collapsed = !!data.config?.collapsed
  // Run32-C：禁用便签同样半透明（引擎本就跳过便签，纯视觉提示）
  const disabled = data.disabled === true
  // M4：宽度可配（默认 224，范围 160-480），存 config.width 随 DSL 持久化
  const width = clampNoteWidth(data.config?.width ?? NOTE_WIDTH_DEFAULT)
  // M4：zoom < 0.7 → 内容字号升档（保证缩小时可读）；≥ 0.7 恢复配置字号
  const zoom = useStore((s) => s.transform[2])
  const fsKey = data.config?.font_size ?? 'md'
  const fs = NOTE_FONT_SIZES[zoom < NOTE_ZOOM_ESCALATE ? (NOTE_FONT_ESCALATE[fsKey] ?? 'lg') : fsKey] ?? NOTE_FONT_SIZES.md

  return (
    <div
      data-note-collapsed={collapsed ? 'true' : 'false'}
      data-node-disabled={disabled ? 'true' : undefined}
      className={`ds-node-card relative rounded-[12px] border ${selected ? 'ds-node-select' : 'ds-node-enter'} ${
        data.leaving ? 'ds-node-leave' : ''
      }`}
      style={{
        width,
        height: collapsed ? NOTE_COLLAPSED_H : undefined,
        // C9：底色来自预设色板（NOTE_COLORS），文字/边框同源配色；此前误用深色卡片底导致「纯黑便签」
        backgroundColor: c.bg,
        // Run21-D：禁用便签半透明
        ...(disabled ? { opacity: 0.45 } : {}),
        ...(selected
          ? {
              borderColor: '#3b82f6',
              boxShadow: '0 0 0 1px rgba(59,130,246,0.4), 0 0 24px rgba(59,130,246,0.28), 0 4px 16px rgba(0,0,0,0.45)',
            }
          : {
              borderColor: c.border,
              boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.04), 0 2px 10px rgba(0,0,0,0.45)',
            }),
      }}
    >
      {/* H3：便签选中浮条（折叠/复制/改色/删除），浮在卡片右上角外缘 */}
      <NoteActionBar nodeId={id ?? ''} selected={!!selected} collapsed={collapsed} />
      {/* 标题条：左侧常驻折叠按钮（不依赖选中态，复用分组 chevron 交互）+ 图标 + 标题 */}
      <div
        className={`ds-node-header flex items-center gap-1.5 border-b px-3 ${collapsed ? 'h-full' : 'py-1.5'}`}
        style={{ borderColor: `${c.border}33` }}
      >
        <button
          type="button"
          className="flex h-4 w-4 shrink-0 items-center justify-center rounded hover:bg-white/20"
          title={collapsed ? '展开便签' : '收起便签'}
          aria-label={collapsed ? '展开便签' : '收起便签'}
          onClick={(e) => {
            e.stopPropagation()
            onToggleCollapse?.(id ?? '')
          }}
        >
          <svg width="9" height="9" viewBox="0 0 8 8" fill="none">
            <path d={collapsed ? 'M1 3l3 3 3-3' : 'M1 5l3-3 3 3'} stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
        {data.config?.icon ? (
          // M5：便签自定义图标（16px，左上角；无图标不占位）
          <span
            data-testid="note-card-icon"
            className="flex h-4 w-4 shrink-0 items-center justify-center text-[16px] leading-none"
            aria-hidden="true"
          >
            {data.config.icon}
          </span>
        ) : (
          <NodeIcon type="note" accent={accent} />
        )}
        <span className="truncate text-[13px] font-semibold" style={{ color: c.text }}>
          {data.label || '便签'}
        </span>
        {/* W4：便签锁定角标（与常规节点卡一致） */}
        {data.locked && <LockBadge />}
      </div>
      {/* 折叠态：仅保留标题条（36px 窄条）；展开态渲染正文 */}
      {!collapsed && (
        <div
          data-note-body
          className={`whitespace-pre-wrap break-words px-3 py-2 leading-relaxed ${fs.cls}`}
          style={{ color: c.text }}
        >
          {data.config?.text || <span className="opacity-60">双击编辑便签内容…</span>}
        </div>
      )}
    </div>
  )
}

/** 由节点配置 + 试运行输出（data.debug = 引擎侧聚合后的数据帧）拼出可渲染的 chart 配置 */
function nodeChartSpec(data: RFNodeData): ChartSpec | null {
  if (data.nodeType !== 'chart') return null
  const cfg = data.config || {}
  const debug = data.debug as { records: any[] } | undefined
  if (!debug || !debug.records?.length) return null
  const type = cfg.chart_type
  const xField = cfg.x_field
  const seriesCfg: { field: string; as?: string; label?: string }[] = cfg.series ?? []
  if (!type || !xField || !seriesCfg.length) return null
  const series = seriesCfg.map((s) => {
    const col = s.as || s.field
    return {
      field: col,
      label: s.label || col,
      values: debug.records.map((r) => r[col] ?? null),
    }
  })
  return {
    type,
    x: xField,
    x_values: debug.records.map((r) => r[xField] ?? ''),
    series,
  }
}

function NodeSummary({ data }: { data: RFNodeData }) {
  const cfg = data.config || {}
  switch (data.nodeType) {
    case 'start':
      return <div className="text-[11px] text-[var(--text-3)]">{(cfg.params || []).length} 个参数</div>
    case 'sql_source':
      return (
        <div className="space-y-1">
          {/* P1-1：显示数据源名称而非「数据源 #5」；ID 只留 title 悬浮 */}
          <div className="text-[11px] text-[var(--text-3)]" title={cfg.datasource_id != null ? `数据源 #${cfg.datasource_id}` : undefined}>
            {cfg.datasource_id != null ? data.datasourceName || `数据源 #${cfg.datasource_id}` : '未选择数据源'}
          </div>
          {cfg.sql && (
            <div className="max-h-12 overflow-hidden break-words rounded bg-[var(--bg-input)] p-1.5 font-mono text-[10px] leading-snug text-[var(--text-2)]">
              {cfg.sql}
            </div>
          )}
        </div>
      )
    case 'excel_source':
      return (
        <div className="space-y-1">
          <div className="text-[11px] text-[var(--text-3)]">{cfg.filename || (cfg.file_id != null ? `文件 #${cfg.file_id}` : '未选择文件')}</div>
          {cfg.sheet && <div className="text-[10px] text-[var(--text-3)]">sheet: {cfg.sheet}</div>}
          {!cfg.file_id && <div className="text-[10px] text-[var(--text-warn)]">↑ 属性面板上传 Excel/CSV</div>}
        </div>
      )
    case 'join': {
      // P1-1：左/右表以上游节点显示名呈现，内部 id 只留 title 悬浮
      // Run60-C：join 类型映射（RIGHT/FULL/CROSS 新增）
      const JOIN_LABEL: Record<string, string> = {
        inner: 'INNER',
        left: 'LEFT',
        right: 'RIGHT',
        full: 'FULL',
        cross: 'CROSS',
      }
      return (
        <div className="break-words text-[11px] text-[var(--text-2)]" title={`左表 ${cfg.left_node} · 右表 ${cfg.right_node}`}>
          {data.nodeNames?.[cfg.left_node] || cfg.left_node || '?'} + {data.nodeNames?.[cfg.right_node] || cfg.right_node || '?'}
          <div className="break-words text-[var(--text-3)]">
            {(JOIN_LABEL[cfg.join_type] || 'INNER')} JOIN on {cfg.left_key || '?'} = {cfg.right_key || '?'}
          </div>
        </div>
      )
    }
    case 'transform':
      return <div className="text-[11px] text-[var(--text-3)]">{OP_LABEL[cfg.operation] || cfg.operation}</div>
    case 'script': {
      // Run40-A：code 模式（多行 Python）预览前 3 行；旧版 expressions 模式显示条数
      const code = (cfg.code || '').trim()
      if (code) {
        const lines = code.split('\n')
        return (
          <div className="max-h-14 overflow-hidden break-words rounded bg-[var(--bg-input)] p-1.5 font-mono text-[10px] leading-snug text-[var(--text-2)]">
            {lines.slice(0, 3).join('\n')}
            {lines.length > 3 ? '\n…' : ''}
          </div>
        )
      }
      const n = (cfg.expressions || []).length
      return <div className="text-[11px] text-[var(--text-3)]">{n ? `${n} 条表达式（旧版）` : '未填写代码'}</div>
    }
    case 'window': {
      const fnLabel = WINDOW_LABEL[cfg.function] || cfg.function || '未设置函数'
      const parts = cfg.partition_by?.length ? `按 ${(cfg.partition_by || []).join(', ')} 分区` : '全表'
      return (
        <div className="break-words text-[11px] text-[var(--text-2)]">
          {fnLabel}
          <div className="text-[var(--text-3)]">
            {parts}
            {cfg.alias ? ` → ${cfg.alias}` : ''}
          </div>
        </div>
      )
    }
    case 'branch':
      return <div className="max-h-10 overflow-hidden break-words font-mono text-[10px] text-[var(--text-2)]">{cfg.condition || '未设置条件'}</div>
    case 'chart': {
      const series = cfg.series || []
      return (
        <div className="text-[11px] text-[var(--text-3)]">
          {CHART_TYPE_LABEL[cfg.chart_type] || cfg.chart_type}
          {cfg.x_field ? ` · x=${cfg.x_field}` : ' · 未配置'}
          {series.length ? ` · ${series.length} 系列` : ''} · {AGG_LABEL[cfg.aggregate] || cfg.aggregate}
        </div>
      )
    }

    case 'validate':
      return (
        <div className="text-[11px] text-[var(--text-3)]">
          {(cfg.rules || []).length} 条规则 · {cfg.mode === 'rows' ? '异常行' : '校验报告'}
        </div>
      )
    case 'subflow': {
      if (cfg.target_flow_id == null) return <div className="text-xs text-[var(--text-3)]">未选择流程</div>
      const name = data.flowName || `流程 #${cfg.target_flow_id}`
      const binding = cfg.target_version ? `固定 ${cfg.target_version}` : '跟随草稿'
      return (
        <div className="flex items-center gap-2 text-xs text-[var(--text-2)]" title={`${name} · ${binding}`}>
          <span className="min-w-0 flex-1 truncate">{name}</span>
          <span className={`badge shrink-0 ${cfg.target_version ? 'badge-blue' : ''}`}>{binding}</span>
        </div>
      )
    }
    case 'output':
      return <div className="text-[11px] text-[var(--text-3)]">{(cfg.fields || []).length ? `${(cfg.fields || []).length} 个输出字段` : '输出全部字段'}</div>
    default:
      return null
  }
}

const OP_LABEL: Record<string, string> = {
  filter: '过滤',
  map: '字段映射',
  aggregate: '聚合',
  dedup: '去重',
  compute: '字段计算',
  sort: '排序',
  limit: '分页/截断',
}

const CHART_TYPE_LABEL: Record<string, string> = {
  bar: '柱状图',
  line: '折线图',
  pie: '饼图',
}

const AGG_LABEL: Record<string, string> = {
  sum: '求和',
  avg: '平均',
  count: '计数',
  min: '最小',
  max: '最大',
}

const WINDOW_LABEL: Record<string, string> = {
  row_number: '编号 row_number',
  rank: '排名 rank',
  dense_rank: '排名 dense_rank',
  lag: '前一行 lag',
  lead: '后一行 lead',
}
