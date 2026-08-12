import { useEffect, useRef, useState } from 'react'
import { Modal } from './ui'
import { aiApi, ApiError } from '../api/client'
import { copyText } from '../lib/clipboard'
import { toast } from '../lib/toast'

export interface OptimizeSuggestion {
  text: string
  node_id?: string | null
}

/**
 * Run40-B：AI 运行调优建议弹窗——基于该流程最近 N 次运行历史（健康诊断）。
 *
 * 挂载即请求 POST /api/ai/optimize-suggest（flow_id + 可选 version 过滤），
 * 展示分析文案 + 建议列表（每条可复制，也可一键复制全部建议文本）；
 * 无运行历史 / LLM 失败时后端已回退可解释文案，本组件原样渲染不特殊处理。
 */
export default function AiOptimizeDialog({
  flowId,
  version,
  flowName,
  onClose,
}: {
  /** 流程 id（后端取该流程最近运行历史做分析） */
  flowId: number
  /** 可选：只看该版本的运行（如 1.0 / draft） */
  version?: string
  /** 可选：流程名（标题展示用） */
  flowName?: string
  onClose: () => void
}) {
  // 版本只在打开瞬间取一次快照，避免父组件高频重渲染导致重请求
  const versionRef = useRef(version)
  const [loading, setLoading] = useState(true)
  const [result, setResult] = useState<{
    analysis: string
    suggestions: OptimizeSuggestion[]
    runs_analyzed?: number
  } | null>(null)
  const [err, setErr] = useState('')
  const [epoch, setEpoch] = useState(0)

  useEffect(() => {
    let alive = true
    setLoading(true)
    setErr('')
    setResult(null)
    aiApi
      .optimizeSuggest({ flow_id: flowId, version: versionRef.current })
      .then((r) => alive && setResult(r))
      .catch((e) => alive && setErr(e instanceof ApiError ? e.message : '网络错误，请稍后重试'))
      .finally(() => alive && setLoading(false))
    return () => {
      alive = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [flowId, epoch])

  const copy = async (text: string, label: string) => {
    const ok = await copyText(text)
    if (ok) toast.success(`已复制${label}`)
    else toast.error('复制失败，请手动选择文本复制')
  }

  const title = flowName ? `AI 优化建议 · ${flowName}` : `AI 优化建议 · 流程 #${flowId}`

  return (
    <Modal title={title} width={600} onClose={onClose}>
      <div className="space-y-3" data-testid="ai-optimize-dialog">
        {/* 分析对象（流程 id / 版本过滤） */}
        <div className="flex flex-wrap items-center gap-2 text-[10px] text-[var(--text-3)]">
          <span className="rounded bg-[var(--bg2)] px-2 py-1 font-mono">
            流程 #{flowId}
            {version ? ` · 版本 ${version}` : ''}
          </span>
          {result?.runs_analyzed != null && result.runs_analyzed > 0 && (
            <span className="rounded bg-[var(--bg2)] px-2 py-1">基于最近 {result.runs_analyzed} 次运行</span>
          )}
        </div>

        {loading ? (
          <div className="space-y-2 py-4" data-testid="ai-optimize-loading">
            <div className="h-3.5 w-full animate-pulse rounded bg-[var(--bg-input)]" />
            <div className="h-3.5 w-5/6 animate-pulse rounded bg-[var(--bg-input)]" />
            <div className="h-3.5 w-4/6 animate-pulse rounded bg-[var(--bg-input)]" />
            <div className="pt-2 text-center text-[11px] text-[var(--text-3)]">AI 正在分析运行历史，生成调优建议…</div>
          </div>
        ) : err ? (
          <div className="rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-3 text-xs text-[#fca5a5]" data-testid="ai-optimize-error">
            <div>获取建议失败：{err}</div>
            <button onClick={() => setEpoch((e) => e + 1)} className="btn btn-ghost mt-2 px-2.5 py-1 text-[11px]">
              重试
            </button>
          </div>
        ) : result ? (
          <>
            {/* 分析文案 */}
            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <span className="label">运行分析</span>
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

            {/* 建议列表（每条可复制 + 一键复制全部） */}
            {result.suggestions.length > 0 && (
              <div>
                <div className="mb-1.5 flex items-center justify-between">
                  <span className="label">优化建议</span>
                  <button
                    data-testid="ai-optimize-copy-all"
                    onClick={() =>
                      copy(result.suggestions.map((s, i) => `${i + 1}. ${s.text}`).join('\n'), '全部建议')
                    }
                    className="rounded px-1.5 py-0.5 text-[10px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                    title="复制全部建议文本"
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
                      <span className="min-w-0 flex-1 break-words">{s.text}</span>
                      {s.node_id && (
                        <span className="mt-px shrink-0 rounded bg-[#22c55e]/15 px-1.5 py-px font-mono text-[10px] text-[#86efac]">
                          {s.node_id}
                        </span>
                      )}
                      <button
                        data-testid={`ai-optimize-copy-${i}`}
                        onClick={() => copy(s.text, '建议')}
                        className="shrink-0 rounded px-1.5 py-0.5 text-[10px] text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                        title="复制该条建议"
                      >
                        复制
                      </button>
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
