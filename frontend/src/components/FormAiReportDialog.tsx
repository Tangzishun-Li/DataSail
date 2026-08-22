import { useState } from 'react'
import {
  formResponseAiApi,
  type FormAiReportFieldStats,
  type FormAiReportResult,
} from '../api/client'
import { toast } from '../lib/toast'

// ---------------------------------------------------------------------------
// P10-5：AI 总结报告全屏弹窗 — 标题/摘要/highlights 列表/字段洞察卡片/建议列表
// + 本地统计底稿（趋势迷你图/字段 top3 横条）+ 底部「复制 Markdown」按钮（纯文本拼接）。
// 由 FormAnalyticsPage 工具栏「AI 报告」按钮触发；无 Key 时入口已隐藏，此处兜底提示。
// ---------------------------------------------------------------------------

const RANGE_OPTIONS = [
  { value: 7, label: '7 天' },
  { value: 30, label: '30 天' },
  { value: 90, label: '90 天' },
]

/** 每日趋势迷你条形图（纯 CSS，最多展示最近 15 天） */
function MiniTrend({ trend }: { trend: Record<string, number> }) {
  const entries = Object.entries(trend)
  if (!entries.length) {
    return <span className="text-[11px] text-[var(--text-3)]">所选范围内暂无回复</span>
  }
  const display = entries.length > 15 ? entries.slice(-15) : entries
  const maxCount = Math.max(...display.map(([, c]) => c), 1)
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-end gap-1" style={{ height: 64 }}>
        {display.map(([date, count]) => (
          <div key={date} className="flex flex-1 flex-col items-center gap-0.5" title={`${date}: ${count} 条`}>
            <div
              className="w-full rounded-t"
              style={{
                height: `${Math.max((count / maxCount) * 100, 4)}%`,
                backgroundColor: 'color-mix(in srgb, var(--accent) 70%, transparent)',
                minHeight: 2,
              }}
            />
          </div>
        ))}
      </div>
      <div className="flex justify-between text-[10px] text-[var(--text-3)]">
        <span>{display[0][0].slice(5)}</span>
        <span>{entries.length} 天 · 峰值 {maxCount} 条/天</span>
        <span>{display[display.length - 1][0].slice(5)}</span>
      </div>
    </div>
  )
}

/** 字段统计卡：top3 横条 + 数字摘要（number/rating/money） */
function FieldStatCard({ fieldId, field }: { fieldId: string; field: FormAiReportFieldStats }) {
  const maxTop = field.top3[0]?.count || 1
  const numeric = field.avg !== undefined
  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
      <div className="mb-2 flex items-center gap-2">
        <span className="text-[13px] font-medium text-[var(--text)]">{field.label}</span>
        <span className="rounded-full bg-[var(--bg2)] px-1.5 py-0.5 text-[10px] text-[var(--text-3)]">
          {field.type}
        </span>
        <span className="ml-auto text-[10px] text-[var(--text-3)]">{field.total_answers} 条有效答案</span>
      </div>
      {numeric && (
        <div className="mb-2 flex gap-3 text-[12px] text-[var(--text-2)]">
          <span>均值 <b>{field.avg}</b></span>
          <span>最小 <b>{field.min}</b></span>
          <span>最大 <b>{field.max}</b></span>
        </div>
      )}
      {field.top3.length > 0 ? (
        <div className="flex flex-col gap-1">
          {field.top3.map(({ value, count }) => (
            <div key={value} className="flex items-center gap-2">
              <span className="w-28 shrink-0 truncate text-[11px] text-[var(--text-2)]" title={value}>
                {value}
              </span>
              <div className="relative h-3.5 flex-1 overflow-hidden rounded bg-[var(--bg2)]">
                <div
                  className="absolute inset-y-0 left-0 rounded bg-[var(--accent)]/60"
                  style={{ width: `${(count / maxTop) * 100}%` }}
                />
              </div>
              <span className="w-8 shrink-0 text-right text-[11px] text-[var(--text-3)]">{count}</span>
            </div>
          ))}
        </div>
      ) : (
        !numeric && <span className="text-[11px] text-[var(--text-3)]">该字段暂无答案</span>
      )}
      {/* AI 洞察（有叙事时叠加在字段卡内） */}
      {/* field_insights 由父组件按 field_id 匹配后传入渲染 */}
      <span hidden data-field-id={fieldId} />
    </div>
  )
}

/** 把报告拼成 Markdown 纯文本（复制用，不引库） */
function buildMarkdown(formTitle: string, report: FormAiReportResult): string {
  const lines: string[] = []
  const n = report.narrative
  lines.push(`# ${n ? n.title : `${formTitle} — 回复分析报告`}`)
  lines.push('')
  if (n?.summary) {
    lines.push(n.summary)
    lines.push('')
  }
  lines.push(
    `> 统计范围：近 ${report.range_days} 天 · 共 ${report.stats.total_responses} 条回复（生成于 ${report.generated_at.slice(0, 19).replace('T', ' ')}）`,
  )
  if (n?.highlights.length) {
    lines.push('', '## 关键发现')
    n.highlights.forEach((h) => lines.push(`- ${h}`))
  }
  if (n?.field_insights.length || Object.keys(report.stats.fields).length) {
    lines.push('', '## 字段洞察')
    for (const [fid, f] of Object.entries(report.stats.fields)) {
      const insight = n?.field_insights.find((i) => i.field_id === fid)?.insight
      const top = f.top3.map((t) => `${t.value}(${t.count})`).join('、')
      const nums = f.avg !== undefined ? `均值 ${f.avg} [${f.min}-${f.max}]` : ''
      const statLine = [f.total_answers ? `${f.total_answers} 条` : '', top, nums].filter(Boolean).join(' · ')
      lines.push(`- **${f.label}**：${statLine}${insight ? `\n  - AI 洞察：${insight}` : ''}`)
    }
  }
  if (n?.recommendations.length) {
    lines.push('', '## 建议')
    n.recommendations.forEach((r, i) => lines.push(`${i + 1}. ${r}`))
  }
  return lines.join('\n')
}

export default function FormAiReportDialog({
  formId,
  formTitle,
  onClose,
}: {
  formId: number
  formTitle: string
  onClose: () => void
}) {
  const [rangeDays, setRangeDays] = useState(30)
  const [loading, setLoading] = useState(false)
  const [report, setReport] = useState<FormAiReportResult | null>(null)

  const generate = async (days: number) => {
    setLoading(true)
    try {
      const res = await formResponseAiApi.aiReport(formId, { days })
      setReport(res)
      toast.success(res.degraded ? 'AI 叙事不可用，已生成本地统计报告' : 'AI 报告已生成')
    } catch (e: any) {
      toast.error(e?.message || 'AI 报告生成失败')
    } finally {
      setLoading(false)
    }
  }

  const copyMarkdown = async () => {
    if (!report) return
    try {
      await navigator.clipboard.writeText(buildMarkdown(formTitle, report))
      toast.success('Markdown 已复制到剪贴板')
    } catch {
      toast.error('复制失败，请手动选择文本')
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-[var(--bg)]">
      {/* 顶栏 */}
      <div className="flex shrink-0 items-center justify-between border-b border-[var(--border)] px-5 py-3">
        <div className="flex items-center gap-3">
          <h2 className="text-[14px] font-semibold text-[var(--text)]">📋 AI 总结报告 — {formTitle}</h2>
          {/* 范围切换 */}
          <div className="flex gap-1 rounded-lg bg-[var(--bg2)] p-0.5">
            {RANGE_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                onClick={() => {
                  setRangeDays(opt.value)
                  if (report) generate(opt.value)
                }}
                disabled={loading}
                className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
                  rangeDays === opt.value
                    ? 'bg-[var(--accent)] text-white'
                    : 'text-[var(--text-2)] hover:text-[var(--text)]'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
          {!report && !loading && (
            <button
              onClick={() => generate(rangeDays)}
              disabled={loading}
              className="btn btn-primary h-7 px-3 text-[12px]"
            >
              生成报告
            </button>
          )}
          {loading && <span className="text-[11px] text-[var(--text-3)]">生成中，请稍候…</span>}
          {report && !loading && (
            <button
              onClick={() => generate(rangeDays)}
              disabled={loading}
              className="btn btn-ghost h-7 px-3 text-[11px]"
            >
              重新生成
            </button>
          )}
        </div>
        <button onClick={onClose} className="btn btn-ghost text-[12px]" aria-label="关闭">
          ✕ 关闭
        </button>
      </div>

      {/* 内容区 */}
      <div className="flex-1 overflow-auto p-5">
        {!report ? (
          !loading && (
            <div className="flex h-full items-center justify-center">
              <p className="text-[12px] text-[var(--text-3)]">
                选择统计范围后点击「生成报告」，AI 将基于本地统计数据撰写总结
              </p>
            </div>
          )
        ) : (
          <div className="mx-auto flex max-w-4xl flex-col gap-4 pb-6">
            {/* 降级提示 */}
            {report.degraded && (
              <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-2.5 text-[12px] text-amber-600 dark:text-amber-400">
                ⚠️ {report.degraded_reason || 'AI 叙事暂不可用，以下仅展示本地统计'}
              </div>
            )}

            {/* 标题 + 摘要 */}
            {report.narrative && (
              <>
                <h3 className="text-[17px] font-bold text-[var(--text)]">{report.narrative.title}</h3>
                <p className="whitespace-pre-wrap rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4 text-[13px] leading-relaxed text-[var(--text)]">
                  {report.narrative.summary}
                </p>
              </>
            )}

            {/* 关键发现 highlights */}
            {report.narrative && report.narrative.highlights.length > 0 && (
              <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
                <p className="mb-2 text-[12px] font-medium text-[var(--text-2)]">✨ 关键发现</p>
                <ul className="flex list-inside list-disc flex-col gap-1">
                  {report.narrative.highlights.map((h, i) => (
                    <li key={i} className="text-[12px] leading-relaxed text-[var(--text)]">{h}</li>
                  ))}
                </ul>
              </div>
            )}

            {/* 本地统计：总览三卡 */}
            <div className="grid grid-cols-3 gap-3">
              <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-3 text-center">
                <div className="text-[10px] text-[var(--text-3)]">总回复数</div>
                <div className="mt-1 text-[18px] font-bold text-[var(--text)]">{report.stats.total_responses}</div>
              </div>
              <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-3 text-center">
                <div className="text-[10px] text-[var(--text-3)]">文本类有效内容</div>
                <div className="mt-1 text-[18px] font-bold text-[var(--text)]">{report.stats.text_responses_count}</div>
              </div>
              <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-3 text-center">
                <div className="text-[10px] text-[var(--text-3)]">统计范围</div>
                <div className="mt-1 text-[18px] font-bold text-[var(--text)]">{report.range_days} 天</div>
              </div>
            </div>

            {/* 趋势迷你图 */}
            <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
              <p className="mb-2 text-[12px] font-medium text-[var(--text-2)]">📈 每日回复趋势</p>
              <MiniTrend trend={report.stats.daily_trend} />
            </div>

            {/* 字段统计 + AI 洞察 */}
            {Object.keys(report.stats.fields).length > 0 && (
              <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                {Object.entries(report.stats.fields).map(([fid, f]) => {
                  const insight = report.narrative?.field_insights.find((i) => i.field_id === fid)
                  return (
                    <div key={fid}>
                      <FieldStatCard fieldId={fid} field={f} />
                      {insight && (
                        <p className="mt-1.5 rounded-lg bg-[var(--accent)]/5 px-3 py-2 text-[11px] leading-relaxed text-[var(--accent)]">
                          💡 {insight.insight}
                        </p>
                      )}
                    </div>
                  )
                })}
              </div>
            )}

            {/* 建议 recommendations */}
            {report.narrative && report.narrative.recommendations.length > 0 && (
              <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
                <p className="mb-2 text-[12px] font-medium text-[var(--text-2)]">🎯 行动建议</p>
                <ol className="flex list-inside list-decimal flex-col gap-1">
                  {report.narrative.recommendations.map((r, i) => (
                    <li key={i} className="text-[12px] leading-relaxed text-[var(--text)]">{r}</li>
                  ))}
                </ol>
              </div>
            )}
          </div>
        )}
      </div>

      {/* 底栏：复制 Markdown */}
      {report && (
        <div className="flex shrink-0 items-center justify-end gap-3 border-t border-[var(--border)] px-5 py-3">
          <span className="mr-auto text-[10px] text-[var(--text-3)]">
            生成于 {report.generated_at.slice(0, 19).replace('T', ' ')} · 窗口内共 {report.responses_in_window} 条回复
          </span>
          <button onClick={copyMarkdown} className="btn btn-primary h-8 px-4 text-[12px]">
            📄 复制 Markdown
          </button>
        </div>
      )}
    </div>
  )
}
