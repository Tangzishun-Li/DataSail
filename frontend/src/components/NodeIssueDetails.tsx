import { useEffect, useMemo, useState } from 'react'
import { runsApi } from '../api/client'
import { cellAddress } from '../lib/cellAddress'
import { getReusableFileConfig, type SourceCell } from '../lib/fileImport'
import { NODE_META, type FlowDSL, type NodeIssue } from '../types'
import { Modal } from './ui'

export interface IssueReview {
  current: FlowDSL | null
  changed?: boolean
  onOpen: (cell: SourceCell) => void
}

function hasCoordinates(cell: SourceCell) {
  return cell && Number.isSafeInteger(cell.index) && cell.index >= 0 &&
    Number.isSafeInteger(cell.row) && cell.row > 0 &&
    typeof cell.sheet === 'string' && typeof cell.field === 'string'
}

// 失败节点本身也可能就是读取文件的节点。历史结果只能指回仍在这条输入链上的文件。
function sourceFiles(flow: FlowDSL | null, nodeId: string) {
  const files = new Map<string, NonNullable<ReturnType<typeof getReusableFileConfig>>>()
  if (!flow) return files
  const nodes = new Map(flow.nodes.map(n => [n.id, n]))
  const inputs = new Map<string, string[]>()
  for (const { source, target } of flow.edges) {
    const list = inputs.get(target) ?? []
    list.push(source)
    inputs.set(target, list)
  }
  const seen = new Set([nodeId])
  for (const id of seen) {
    const node = nodes.get(id)
    if (!node || node.disabled || node.enabled === false) continue
    const cfg = getReusableFileConfig(node)
    if (cfg) files.set(id, cfg)
    for (const source of inputs.get(id) ?? []) seen.add(source)
  }
  return files
}

export function NodeIssueDetails({ nodeId, issue, review }: {
  nodeId: string
  issue: NodeIssue
  review: IssueReview
}) {
  const { current, changed, onOpen } = review
  const files = useMemo(() => sourceFiles(current, nodeId), [current, nodeId])
  const cells = Array.isArray(issue.cells) ? issue.cells.filter(hasCoordinates) : []
  const row = issue.input_row
  const hasRow = row != null && Number.isSafeInteger(row) && row > 0
  if (!hasRow && !issue.field && !cells.length) return null
  return (
    <div className="mt-2 space-y-2 text-[13px] leading-5 text-(--text)">
      {(hasRow || issue.field) && (
        <div className="flex flex-wrap gap-2 font-medium">
          {hasRow && <span>第 {row} 条输入</span>}
          {issue.field && <span className="break-all">字段「{issue.field}」</span>}
        </div>
      )}
      {cells.length > 0 && (
        <section aria-label="相关单元格" className="overflow-hidden rounded-lg border border-(--border) bg-(--bg1)">
          <h4 className="flex flex-wrap items-center justify-between gap-1 px-3 py-2 font-medium">
            相关单元格
            {issue.truncated && <span className="text-(--text-warn)">仅列出部分来源</span>}
          </h4>
          <ul className="max-h-52 overflow-y-auto overscroll-contain">
            {cells.map((cell, i) => {
              const cfg = files.get(cell.source_node_id)
              const spec = cfg?.import_spec
              const sheet = cfg?.sheet || cfg?.sheet_names?.[0]
              const match = cfg && cfg.file_id === cell.file_id && (!sheet || sheet === cell.sheet) &&
                typeof cell.revision === 'string' && !!cell.revision &&
                (!spec || (spec.revision === cell.revision &&
                  spec.columns.some(c => c.index === cell.index && c.source === cell.field)))
              return (
                <li key={i} className="flex flex-wrap items-center gap-2 border-t border-(--border) px-3 py-2">
                  <div className="min-w-0 flex-1 basis-28">
                    <div className="break-all font-medium">
                      <span className="mr-2 font-mono text-(--text-info)">{cellAddress(cell)}</span>{cell.field}
                    </div>
                    <div className="break-all text-(--text-2)">
                      {cfg?.file_id === cell.file_id ? cfg.filename : `文件 #${cell.file_id}`}
                      {cell.sheet && ` · ${cell.sheet}`}
                    </div>
                  </div>
                  {match && !changed
                    ? <button type="button" className="btn shrink-0" onClick={() => onOpen(cell)}
                        aria-label={`查看原表 ${cell.sheet} ${cellAddress(cell)} ${cell.field}`}>查看原表</button>
                    : <span className="text-(--text-warn)">{changed ? '需重新试运行' : '来源已变更或不可用'}</span>}
                </li>
              )
            })}
          </ul>
        </section>
      )}
    </div>
  )
}

// URL 仅提供运行与节点的标识。来源、表头和文件版本均从有权限的运行记录读取。
export function HistoricalIssueDialog({ flowId, runId, nodeId, review, onClose }: {
  flowId: number
  runId: number
  nodeId: string
  review: IssueReview
  onClose: () => void
}) {
  const [issue, setIssue] = useState<NodeIssue | null>()
  const [error, setError] = useState('')
  const node = review.current?.nodes.find(n => n.id === nodeId)
  useEffect(() => {
    let active = true
    runsApi.get(runId).then(run => {
      if (!active) return
      const frames = run.node_outputs
      const frame = frames && Object.prototype.hasOwnProperty.call(frames, nodeId) ? frames[nodeId] : null
      setIssue(run.id === runId && run.flow_id === flowId && run.status === 'error' &&
        frame?.status === 'error' ? frame.issue ?? null : null)
    }).catch(() => {
      if (active) setError('无法读取本次运行。请检查访问权限或重新试运行。')
    })
    return () => { active = false }
  }, [flowId, runId, nodeId])

  return (
    <Modal title={`运行 #${runId} · ${node?.label || (node && NODE_META[node.type]?.label) || '节点定位'}`}
      width={500} onClose={onClose}>
      <div className="p-4 text-sm" role="status">
        {error || (!node || issue === null ? '当前草稿无法匹配这次运行的位置。请重新试运行。'
          : !issue ? '正在读取运行记录…'
          : <>
            <div className="break-words text-(--text-danger)">{issue.message}</div>
            <NodeIssueDetails nodeId={nodeId} issue={issue} review={review} />
          </>)}
      </div>
    </Modal>
  )
}
