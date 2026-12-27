import { createContext, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { FlowNode } from '../types'
import { getReusableFileConfig, type ImportConfig } from '../lib/fileImport'
import { ImportOverlay } from './ImportEntry'
import { Icon } from './import/Parts'

// 画布属性面板与功能区共用同一条保存路径，避免在多文件流程中再次选择当前节点。
export const ReuseFileContext = createContext<((nodeId: string) => void) | null>(null)

export function reusableFileNodes(nodes: FlowNode[]) {
  return nodes.flatMap(node => {
    const config = getReusableFileConfig(node)
    return config ? [{ node, config }] : []
  })
}

export type ReuseRequest = { nodeId?: string; assetId?: number; sourceId?: number }

type Props = {
  files: ReturnType<typeof reusableFileNodes>
  request: ReuseRequest
  onApply: (node: FlowNode, config: ImportConfig) => Promise<void>
  onClose: () => void
}

export default function ReuseFileDialog({ files, request, onApply, onClose }: Props) {
  const [selected, setSelected] = useState(request.nodeId ?? (files.length === 1 ? files[0].node.id : undefined))
  const target = files.find(file => file.node.id === selected)
  const dialog = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => {
    const panel = dialog.current
    if (!panel) return
    panel.showModal()
    return () => panel.close()
  }, [selected])

  if (target) {
    return (
      <ImportOverlay
        initialConfig={target.config}
        chooseReplacement
        replacementAssetId={request.assetId}
        onApply={next => onApply(target.node, next)}
        onClose={onClose}
      />
    )
  }

  return createPortal(
    <dialog ref={dialog} aria-label="换表复用"
      className="ds-modal-in fixed inset-0 m-auto max-h-[86dvh] w-[min(500px,94vw)] flex-col overflow-hidden rounded-2xl border border-(--border) bg-(--bg1) p-0 text-[13px] text-(--text) shadow-(--shadow-high) backdrop:bg-black/60 backdrop:backdrop-blur-sm open:flex motion-reduce:animate-none"
      onCancel={e => { e.preventDefault(); onClose() }}
      onClick={e => e.stopPropagation()} onKeyDown={e => e.stopPropagation()}>
      <header className="flex shrink-0 items-center justify-between gap-3 px-5 pt-4">
        <h2 className="text-base font-semibold">{files.length ? '选择要换表的节点' : '当前草稿没有可换表的节点'}</h2>
        <button type="button" className="btn btn-ghost p-1.5" aria-label="关闭" onClick={onClose}><Icon name="close" /></button>
      </header>
      <div className="min-h-0 space-y-3 overflow-y-auto overscroll-contain px-5 pt-2 pb-5">
        {files.length ? (
          <>
            <p className="leading-5 text-(--text-2)">只换选中节点的表格。其他节点和连线保持不变，共享原文件也会保留。</p>
            {files.map(({ node, config }, index) => (
              <button key={node.id} type="button" onClick={() => setSelected(node.id)}
                className="flex w-full items-center gap-3 rounded-xl border border-(--border) bg-(--bg2) px-3 py-3 text-left transition-colors hover:border-(--accent) hover:bg-(--accent-soft) focus-visible:outline-(--accent)">
                <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-(--accent-soft) text-(--text-info)">
                  <Icon name="table" size={18} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium" title={node.label}>
                    {index + 1}. {node.label || '文件数据'}{(node.disabled || node.enabled === false) && ' · 已停用'}
                  </span>
                  <span className="mt-1 block break-all text-xs leading-5 text-(--text-2)">
                    {config.filename || `文件 #${config.file_id}`}{config.sheet && ` · ${config.sheet}`}
                  </span>
                </span>
                <Icon name="arrow" />
              </button>
            ))}
            <p className="text-xs leading-5 text-(--text-2)">确认映射后保存草稿，再试运行查看结果。已发布的版本不变。</p>
          </>
        ) : (
          <>
            <p className="leading-6 text-(--text-2)">
              换表需要已选文件、带表头的 Excel / CSV 节点。可在电脑端添加「Excel 数据」并选择文件，或从流程列表导入表格。粘贴的 CSV 文本仍可在原节点编辑。
            </p>
            <button type="button" className="btn btn-primary ml-auto flex" onClick={onClose}>返回流程</button>
          </>
        )}
      </div>
    </dialog>,
    document.body,
  )
}
