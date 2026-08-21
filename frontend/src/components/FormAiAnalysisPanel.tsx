import { useState } from 'react'
import {
  formResponseAiApi,
  type FormAiAnalysisResult,
  type FormAiFieldAnalysis,
} from '../api/client'
import { toast } from '../lib/toast'

// ---------------------------------------------------------------------------
// P10-2：AI 回复分析面板 — 每字段情感分布横条 + 关键词 chips + 分类标签 + 总体摘要
// 纯文本渲染（无图表库依赖），由 FormResponsesPage 工具栏「AI 分析」按钮触发。
// ---------------------------------------------------------------------------

const SENTIMENT_META: { key: 'positive' | 'neutral' | 'negative'; label: string; cls: string }[] = [
  { key: 'positive', label: '正面', cls: 'bg-emerald-500/70' },
  { key: 'neutral', label: '中性', cls: 'bg-sky-500/60' },
  { key: 'negative', label: '负面', cls: 'bg-red-500/70' },
]

/** 情感分布堆叠横条（三段宽度按占比，右侧数字标注） */
function SentimentBar({ sentiment }: { sentiment: FormAiFieldAnalysis['sentiment'] }) {
  const total = sentiment.positive + sentiment.neutral + sentiment.negative
  if (!total) {
    return <span className="text-[11px] text-[var(--text-3)]">该字段暂无有效文本</span>
  }
  return (
    <div className="flex flex-col gap-1">
      <div className="flex h-4 w-full overflow-hidden rounded bg-[var(--bg2)]">
        {SENTIMENT_META.map(({ key, cls }) => {
          const count = sentiment[key]
          if (!count) return null
          return (
            <div
              key={key}
              className={`${cls} h-full transition-[width]`}
              style={{ width: `${(count / total) * 100}%` }}
              title={`${key}: ${count}`}
            />
          )
        })}
      </div>
      <div className="flex gap-3">
        {SENTIMENT_META.map(({ key, label }) => (
          <span key={key} className="flex items-center gap-1 text-[11px] text-[var(--text-3)]">
            <span className={`inline-block h-2 w-2 rounded-sm ${SENTIMENT_META.find((m) => m.key === key)!.cls}`} />
            {label} <b className="text-[var(--text-2)]">{sentiment[key]}</b>
          </span>
        ))}
        <span className="ml-auto text-[11px] text-[var(--text-3)]">共 {total} 条</span>
      </div>
    </div>
  )
}

function FieldAnalysisCard({ field }: { field: FormAiFieldAnalysis }) {
  const total = field.sentiment.positive + field.sentiment.neutral + field.sentiment.negative
  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
      <div className="mb-2 flex items-center justify-between">
        <h4 className="text-[12px] font-medium text-[var(--text)]">{field.label}</h4>
        <span className="text-[10px] text-[var(--text-3)]">{field.field_id}</span>
      </div>
      <SentimentBar sentiment={field.sentiment} />
      {field.keywords.length > 0 && (
        <div className="mt-3">
          <p className="mb-1 text-[11px] text-[var(--text-3)]">关键词</p>
          <div className="flex flex-wrap gap-1.5">
            {field.keywords.map((k) => (
              <span
                key={k}
                className="rounded-full bg-[var(--accent)]/10 px-2 py-0.5 text-[11px] text-[var(--accent)]"
                title={`关键词：${k}`}
              >
                {k}
              </span>
            ))}
          </div>
        </div>
      )}
      {field.categories.length > 0 && (
        <div className="mt-2">
          <p className="mb-1 text-[11px] text-[var(--text-3)]">分类</p>
          <div className="flex flex-wrap gap-1.5">
            {field.categories.map((c) => (
              <span
                key={c}
                className="rounded border border-[var(--border)] px-2 py-0.5 text-[11px] text-[var(--text-2)]"
                title={`主题分类：${c}`}
              >
                {c}
              </span>
            ))}
          </div>
        </div>
      )}
      {total === 0 && field.keywords.length === 0 && field.categories.length === 0 && (
        <p className="mt-2 text-[11px] text-[var(--text-3)]">AI 未给出该字段的有效分析</p>
      )}
    </div>
  )
}

export default function FormAiAnalysisPanel({
  formId,
  responseIds,
  onDone,
}: {
  formId: number
  /** 选中回复 id 列表；空数组 = 后端取最近 50 条 */
  responseIds: number[]
  onClose?: () => void
  onDone?: () => void
}) {
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<FormAiAnalysisResult | null>(null)

  const runAnalysis = async () => {
    setLoading(true)
    try {
      const res = await formResponseAiApi.analyze(formId, {
        response_ids: responseIds.length > 0 ? responseIds : undefined,
      })
      setResult(res)
      onDone?.()
    } catch (e: any) {
      toast.error(e?.message || 'AI 分析失败')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)]">
      {/* 头部：标题 + 范围说明 + 运行按钮 */}
      <div className="flex w-full items-center justify-between px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="text-[13px] font-medium text-[var(--text)]">✨ AI 分析</span>
          {!result && !loading && (
            <span className="text-[11px] text-[var(--text-3)]">
              {responseIds.length > 0 ? `将分析选中的 ${responseIds.length} 条回复` : '将分析最近 50 条回复'}
              （仅文本类字段）
            </span>
          )}
          {loading && <span className="text-[11px] text-[var(--text-3)]">分析中，请稍候…</span>}
        </div>
        <button
          onClick={runAnalysis}
          disabled={loading}
          className="btn btn-primary h-7 px-3 text-[12px] disabled:opacity-50"
        >
          {loading ? '分析中…' : result ? '重新分析' : '开始分析'}
        </button>
      </div>

      {/* 结果区 */}
      {result && (
        <div className="border-t border-[var(--border)] px-4 pb-4 pt-3">
          <p className="mb-1 text-[11px] text-[var(--text-3)]">
            已分析 {result.analyzed_count} 条回复
            {result.skipped_fields.length > 0 && ` · 已跳过非文本字段 ${result.skipped_fields.length} 个`}
          </p>
          {/* 总体摘要 */}
          <div className="mb-3 rounded-lg bg-[var(--bg2)] px-3 py-2">
            <p className="mb-0.5 text-[11px] font-medium text-[var(--text-2)]">总体摘要</p>
            <p className="whitespace-pre-wrap text-[12px] leading-relaxed text-[var(--text)]">{result.overall_summary}</p>
          </div>
          {/* 每字段卡片 */}
          {result.field_analyses.length === 0 ? (
            <p className="py-3 text-center text-[12px] text-[var(--text-3)]">没有可展示的字段分析结果</p>
          ) : (
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
              {result.field_analyses.map((f) => (
                <FieldAnalysisCard key={f.field_id} field={f} />
              ))}
            </div>
          )}
          {result.skipped_fields.length > 0 && (
            <p className="mt-2 text-[11px] text-[var(--text-3)]">
              跳过字段（非文本类型）：{result.skipped_fields.join('、')}
            </p>
          )}
        </div>
      )}
    </div>
  )
}
