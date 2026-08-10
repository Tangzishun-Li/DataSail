import { useEffect, useRef, useState } from 'react'
import { Modal } from './ui'
import { aiApi, ApiError } from '../api/client'
import { copyText } from '../lib/clipboard'
import { toast } from '../lib/toast'
import type { FlowDSL } from '../types'

/**
 * K2：AI 运行错误分析弹窗——试运行失败一键归因。
 *
 * 挂载即请求 POST /api/ai/explain-error（DSL 摘要 + 错误原文 + 可选节点 id），
 * 展示原因分析 + 修复建议列表（均可复制）；加载态 / 失败态完整。
 * 后端在 LLM 失败时回退友好文案「AI 分析暂不可用…」，本组件原样渲染不特殊处理。
 */
export default function AiExplainDialog({
  error,
  nodeId,
  flowDsl,
  onClose,
}: {
  /** 运行错误原文（FlowRun.error / 节点 runError） */
  error: string
  /** 可选：出错节点 id（画布节点入口传入） */
  nodeId?: string
  /** 当前流程 DSL：画布状态（未保存修改也在内）；null 时后端仍可基于错误原文分析 */
  flowDsl: FlowDSL | null
  onClose: () => void
}) {
  // DSL 只在打开瞬间取一次：父组件挂载时传入即快照，避免画布后续编辑导致重请求
  const dslRef = useRef(flowDsl)
  const [loading, setLoading] = useState(true)
  const [result, setResult] = useState<{ analysis: string; suggestions: string[] } | null>(null)
  const [err, setErr] = useState('')
  const [epoch, setEpoch] = useState(0)

  useEffect(() => {
    let alive = true
    setLoading(true)
    setErr('')
    setResult(null)
    aiApi
      .explainError({ flow_dsl: dslRef.current ?? { nodes: [], edges: [] }, error, node_id: nodeId })
      .then((r) => alive && setResult(r))
      .catch((e) => alive && setErr(e instanceof ApiError ? e.message : '网络错误，请稍后重试'))
      .finally(() => alive && setLoading(false))
    return () => {
      alive = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [error, nodeId, epoch])

  const copy = async (text: string, label: string) => {
    const ok = await copyText(text)
    if (ok) toast.success(`已复制${label}`)
    else toast.error('复制失败，请手动选择文本复制')
  }

  return (
    <Modal title={nodeId ? `AI 分析 · 节点 ${nodeId}` : 'AI 分析 · 运行失败原因'} width={560} onClose={onClose}>
      <div className="space-y-3">
        {/* 错误原文（只读，小字） */}
        <div>
          <div className="label mb-1.5">错误原文</div>
          <div className="max-h-28 overflow-auto rounded-md border border-[#ef4444]/30 bg-[#ef4444]/5 px-3 py-2 font-mono text-[11px] leading-relaxed text-[#fca5a5]">
            {error}
          </div>
        </div>

        {loading ? (
          <div className="space-y-2 py-4" data-testid="ai-explain-loading">
            <div className="h-3.5 w-full animate-pulse rounded bg-[var(--bg-input)]" />
            <div className="h-3.5 w-5/6 animate-pulse rounded bg-[var(--bg-input)]" />
            <div className="h-3.5 w-4/6 animate-pulse rounded bg-[var(--bg-input)]" />
            <div className="pt-2 text-center text-[11px] text-[var(--text-3)]">AI 正在分析错误原因…</div>
          </div>
        ) : err ? (
          <div className="rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-3 text-xs text-[#fca5a5]" data-testid="ai-explain-error">
            <div>分析失败：{err}</div>
            <button onClick={() => setEpoch((e) => e + 1)} className="btn btn-ghost mt-2 px-2.5 py-1 text-[11px]">
              重试
            </button>
          </div>
        ) : result ? (
          <>
            {/* 原因分析 */}
            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <span className="label">原因分析</span>
                <button
                  onClick={() => copy(result.analysis, '分析')}
                  className="rounded px-1.5 py-0.5 text-[10px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                  title="复制分析内容"
                >
                  复制
                </button>
              </div>
              <div className="whitespace-pre-wrap break-words rounded-md border border-[var(--border)] bg-[var(--bg2)] px-3 py-2.5 text-[13px] leading-relaxed text-[var(--text)]">
                {result.analysis}
              </div>
            </div>

            {/* 修复建议（可复制列表） */}
            {result.suggestions.length > 0 && (
              <div>
                <div className="mb-1.5 flex items-center justify-between">
                  <span className="label">修复建议</span>
                  <button
                    onClick={() =>
                      copy(result.suggestions.map((s, i) => `${i + 1}. ${s}`).join('\n'), '建议')
                    }
                    className="rounded px-1.5 py-0.5 text-[10px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                    title="复制全部建议"
                  >
                    复制全部
                  </button>
                </div>
                <ol className="space-y-1.5">
                  {result.suggestions.map((s, i) => (
                    <li
                      key={i}
                      className="flex gap-2 rounded-md border border-[var(--border)] bg-[var(--bg2)] px-3 py-2 text-xs leading-relaxed text-[var(--text-2)]"
                    >
                      <span className="mt-px shrink-0 rounded bg-[#3b82f6]/15 px-1.5 py-px font-mono text-[10px] text-[#93c5fd]">
                        {i + 1}
                      </span>
                      <span className="min-w-0 flex-1 break-words">{s}</span>
                    </li>
                  ))}
                </ol>
              </div>
            )}
          </>
        ) : null}
      </div>
    </Modal>
  )
}
