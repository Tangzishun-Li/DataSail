/** 部门树组件（Run65 Phase 9-5）。
 *
 * 可展开/折叠的树形部门结构，支持选择部门。
 * 与后端 /api/departments 树形接口对齐。
 */
import { useState } from 'react'

export interface DepartmentNode {
  id: number
  name: string
  parent_id: number | null
  level: number
  path: string
  children: DepartmentNode[]
}

interface DepartmentTreeProps {
  /** 外部控制的选中部门 ID */
  selectedId?: number | null
  /** 选择回调 */
  onSelect?: (dept: DepartmentNode | null) => void
  /** 是否可选择（false = 仅展示） */
  selectable?: boolean
  /** 树数据（从外部加载传入） */
  data?: DepartmentNode[]
}

/** 单个树节点 */
function TreeNode({
  node,
  selectedId,
  onSelect,
  selectable,
  defaultExpanded,
}: {
  node: DepartmentNode
  selectedId?: number | null
  onSelect?: (dept: DepartmentNode) => void
  selectable?: boolean
  defaultExpanded?: boolean
}) {
  const [expanded, setExpanded] = useState(defaultExpanded ?? node.level < 1)
  const hasChildren = node.children.length > 0
  const isSelected = selectedId === node.id

  const handleClick = () => {
    if (selectable && onSelect) {
      onSelect(node)
    }
    if (hasChildren) {
      setExpanded((v) => !v)
    }
  }

  return (
    <div>
      <div
        className={`flex items-center gap-1.5 rounded-md px-2 py-1 text-[12px] transition-colors ${
          isSelected
            ? 'bg-[var(--accent)]/15 text-[var(--accent)]'
            : 'text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]'
        } ${selectable ? 'cursor-pointer' : ''}`}
        style={{ paddingLeft: `${node.level * 16 + 8}px` }}
        onClick={handleClick}
      >
        {hasChildren ? (
          <svg
            width="10"
            height="10"
            viewBox="0 0 10 10"
            fill="none"
            className={`shrink-0 text-[var(--text-3)] transition-transform duration-150 ${
              expanded ? 'rotate-90' : ''
            }`}
          >
            <path
              d="M3.5 2L6.5 5L3.5 8"
              stroke="currentColor"
              strokeWidth="1.4"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        ) : (
          <span className="w-[10px] shrink-0" />
        )}
        <span className="truncate">{node.name}</span>
        {hasChildren && (
          <span className="ml-auto text-[10px] text-[var(--text-3)]">
            {node.children.length}
          </span>
        )}
      </div>
      {expanded &&
        node.children.map((child) => (
          <TreeNode
            key={child.id}
            node={child}
            selectedId={selectedId}
            onSelect={onSelect}
            selectable={selectable}
          />
        ))}
    </div>
  )
}

/** 部门树主组件 */
export default function DepartmentTree({
  selectedId,
  onSelect,
  selectable = true,
  data,
}: DepartmentTreeProps) {
  if (!data || data.length === 0) {
    return (
      <div className="py-4 text-center text-[12px] text-[var(--text-3)]">
        暂无部门数据
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-0.5">
      {data.map((node) => (
        <TreeNode
          key={node.id}
          node={node}
          selectedId={selectedId}
          onSelect={onSelect}
          selectable={selectable}
          defaultExpanded
        />
      ))}
    </div>
  )
}
