import { createContext, useContext } from 'react'

/**
 * H3：节点就近操作（hover 快捷条 / 便签选中浮条）的动作通道。
 *
 * FlowCanvas 提供实现（复用其 copySelection / deleteSelected / disconnectNode /
 * updateNode 等既有 handler），FlowNodeCard 消费；独立成文件避免
 * FlowCanvas ↔ FlowNodeCard 循环依赖。未提供 Provider（组件在画布外渲染，
 * 如单测）时 useFlowNodeActions() 返回 null，调用方自行降级。
 */
export interface FlowNodeActions {
  /** 复制节点（含其关联连线），粘贴到 +40px 偏移处（与右键菜单同路径） */
  copyNode: (nodeId: string) => void
  /** 断开该节点的全部连线 */
  disconnectNode: (nodeId: string) => void
  /** 删除该节点（含关联连线，走淡出动画 + 撤销栈） */
  deleteNode: (nodeId: string) => void
  /** 便签：按 NOTE_COLORS 键序循环改色 */
  cycleNoteColor: (nodeId: string) => void
  /** 便签：折叠 / 展开正文 */
  toggleNoteCollapse: (nodeId: string) => void
}

export const FlowNodeActionsContext = createContext<FlowNodeActions | null>(null)

export function useFlowNodeActions(): FlowNodeActions | null {
  return useContext(FlowNodeActionsContext)
}
