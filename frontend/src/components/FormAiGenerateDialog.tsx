// P10-1：AI 生成表单弹窗——自然语言描述 → 表单 definition 预览 → 应用到编辑器
// P10-3：智能推荐字段 tab——输入主题 → 建议字段卡片 → 逐个/全部添加到当前表单
// 复用 E4 AI 生成流程的 LLM 基础设施（后端 POST /api/forms/ai/generate、/suggest-fields）；
// 可用性由父组件按 GET /api/ai/status 控制入口显隐（enabled=false 不渲染按钮）。
// 注意：AI 文本一律纯文本渲染（换行 white-space: pre-wrap），不引入 markdown 依赖。
import { useState } from 'react'
import { Modal } from './ui'
import {
  formAiApi,
  ApiError,
  type FormAiFieldsSummary,
  type FormAiSuggestedField,
} from '../api/client'
import { toast } from '../lib/toast'
import type { FormDefinition } from '../pages/form/FormEditorPage'

const MAX_PROMPT = 4000
const MAX_TOPIC = 500

/** 字段类型 → 中文标签（与编辑器 FIELD_TYPES 命名对齐；未知类型原样展示） */
const TYPE_LABELS: Record<string, string> = {
  text: '单行文本',
  textarea: '多行文本',
  number: '数字',
  date: '日期',
  datetime: '日期时间',
  select: '下拉选择',
  multiselect: '多选',
  radio: '单选按钮',
  checkbox: '复选框组',
  email: '邮箱',
  rating: '评分',
  file: '文件上传',
  phone: '电话',
  url: '链接',
  id_card: '身份证',
  address: '地址',
  signature: '签名',
  money: '金额',
  section: '分节标题',
  divider: '分隔线',
  description: '说明文字',
  hidden: '隐藏字段',
}

export default function FormAiGenerateDialog({
  formTitle,
  existingFields = [],
  onClose,
  onApply,
  onAddFields,
}: {
  /** 当前表单标题（作为可选上下文传给后端） */
  formTitle: string
  /** P10-3：当前表单已有字段（用于「已存在」禁用态展示） */
  existingFields?: { type: string; label: string }[]
  onClose: () => void
  /** 应用生成结果：父组件把 definition 写入编辑器状态 */
  onApply: (definition: FormDefinition) => void
  /** P10-3：把推荐字段追加到当前表单定义 */
  onAddFields: (fields: FormAiSuggestedField[]) => void
}) {
  // tab: 'generate' = AI 生成表单（P10-1）；'suggest' = 推荐字段（P10-3）
  const [tab, setTab] = useState<'generate' | 'suggest'>('generate')

  // ── P10-1 生成表单 ──
  const [prompt, setPrompt] = useState('')
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<{
    definition: {
      description?: string
      fields: Record<string, any>[]
      layout: Record<string, any>
    }
    fields_summary: FormAiFieldsSummary[]
    warnings?: string[] | null
  } | null>(null)

  const generate = async () => {
    if (!prompt.trim() || generating) return
    setGenerating(true)
    setError('')
    setResult(null)
    try {
      const r = await formAiApi.aiGenerateForm(prompt.trim(), formTitle || undefined)
      setResult(r)
    } catch (e: any) {
      setError(e instanceof ApiError ? e.message : '网络错误，请稍后重试')
    } finally {
      setGenerating(false)
    }
  }

  const apply = () => {
    if (!result) return
    const def = result.definition
    onApply({
      title: formTitle,
      description: typeof def.description === 'string' ? def.description : '',
      fields: (def.fields || []).map((f: Record<string, any>, i: number) => ({
        ...f,
        order: typeof f.order === 'number' ? f.order : i,
      })) as FormDefinition['fields'],
      layout: def.layout || {},
    })
    toast.success(`已应用 AI 生成的 ${result.fields_summary.length} 个字段`)
    onClose()
  }

  // ── P10-3 推荐字段 ──
  const [topic, setTopic] = useState('')
  const [suggesting, setSuggesting] = useState(false)
  const [suggestError, setSuggestError] = useState('')
  const [suggestResult, setSuggestResult] = useState<{
    suggested_fields: FormAiSuggestedField[]
    tips?: string | null
    degraded: boolean
  } | null>(null)
  const [addedLabels, setAddedLabels] = useState<Set<string>>(new Set())

  const existingLabels = new Set(existingFields.map((f) => f.label))

  const suggest = async () => {
    if (!topic.trim() || suggesting) return
    setSuggesting(true)
    setSuggestError('')
    setSuggestResult(null)
    setAddedLabels(new Set())
    try {
      const r = await formAiApi.suggestFields(
        topic.trim(),
        existingFields.map((f) => ({ type: f.type, label: f.label })),
      )
      setSuggestResult(r)
    } catch (e: any) {
      setSuggestError(e instanceof ApiError ? e.message : '网络错误，请稍后重试')
    } finally {
      setSuggesting(false)
    }
  }

  /** 单条是否不可添加：已添加过 / 表单中已存在同名字段 */
  const isAdded = (f: FormAiSuggestedField) => addedLabels.has(f.label) || existingLabels.has(f.label)

  const addOne = (f: FormAiSuggestedField) => {
    if (isAdded(f)) return
    onAddFields([f])
    setAddedLabels((prev) => new Set(prev).add(f.label))
    toast.success(`已添加「${f.label}」`)
  }

  const addable = (suggestResult?.suggested_fields || []).filter((f) => !isAdded(f))
  const addAll = () => {
    if (!addable.length) return
    onAddFields(addable)
    setAddedLabels((prev) => new Set([...prev, ...addable.map((f) => f.label)]))
    toast.success(`已添加 ${addable.length} 个推荐字段`)
  }

  return (
    <Modal title="AI 表单助手" width={560} onClose={onClose}>
      {/* tab 切换 */}
      <div className="mb-3 flex gap-1 rounded-md border border-[var(--border)] bg-[var(--bg2)] p-0.5">
        {(
          [
            ['generate', 'AI 生成表单', 'editor-ai-tab-generate'],
            ['suggest', '推荐字段', 'editor-ai-tab-suggest'],
          ] as const
        ).map(([key, label, testid]) => (
          <button
            key={key}
            type="button"
            data-testid={testid}
            onClick={() => setTab(key)}
            className={`flex-1 rounded px-2 py-1.5 text-[12px] font-medium transition-colors ${
              tab === key
                ? 'bg-[var(--bg-panel)] text-[var(--text)] shadow-sm'
                : 'text-[var(--text-3)] hover:text-[var(--text-2)]'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === 'generate' ? (
        <div className="space-y-3">
          {/* 需求描述 */}
          <div>
            <div className="label mb-1.5">用自然语言描述你需要的表单</div>
            <textarea
              value={prompt}
              onChange={(e) => setPrompt(e.target.value.slice(0, MAX_PROMPT))}
              placeholder={'例如：做一个新员工入职信息登记表，需要姓名、手机号、入职日期、部门（下拉选择）、自我介绍，姓名和手机号必填'}
              rows={5}
              className="w-full resize-y rounded-md border border-[var(--border)] bg-[var(--bg-input)] px-3 py-2 text-[13px] leading-relaxed text-[var(--text)] outline-none placeholder:text-[var(--text-3)] focus:border-[var(--accent)]"
              style={{ whiteSpace: 'pre-wrap' }}
              disabled={generating}
            />
            <div className="mt-1 text-right text-[10px] text-[var(--text-3)]">
              {prompt.length}/{MAX_PROMPT}
            </div>
          </div>

          {/* 生成中态 */}
          {generating && (
            <div className="space-y-2 py-4" data-testid="form-ai-loading">
              <div className="h-3.5 w-full animate-pulse rounded bg-[var(--bg-input)]" />
              <div className="h-3.5 w-5/6 animate-pulse rounded bg-[var(--bg-input)]" />
              <div className="h-3.5 w-4/6 animate-pulse rounded bg-[var(--bg-input)]" />
              <div className="pt-2 text-center text-[11px] text-[var(--text-3)]">AI 正在生成表单定义…</div>
            </div>
          )}

          {/* 失败态（可重试） */}
          {error && !generating && (
            <div
              className="max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-3 text-xs leading-relaxed text-[#fca5a5]"
              data-testid="form-ai-error"
            >
              {error}
              <div>
                <button onClick={generate} className="btn btn-ghost mt-2 px-2.5 py-1 text-[11px]">
                  重试
                </button>
              </div>
            </div>
          )}

          {/* 结果预览：字段列表（纯文本渲染） */}
          {result && !generating && (
            <div data-testid="form-ai-result">
              {result.warnings && result.warnings.length > 0 && (
                <div className="mb-2 space-y-1 rounded-md border border-[#f59e0b]/40 bg-[#f59e0b]/10 px-3 py-2 text-[11px] leading-relaxed text-[#fcd34d]">
                  {result.warnings.map((w, i) => (
                    <div key={i} className="whitespace-pre-wrap break-words">
                      {w}
                    </div>
                  ))}
                </div>
              )}
              <div className="label mb-1.5">生成结果 · {result.fields_summary.length} 个字段</div>
              <div className="max-h-56 space-y-1.5 overflow-auto rounded-md border border-[var(--border)] bg-[var(--bg2)] p-2">
                {result.fields_summary.map((f, i) => (
                  <div
                    key={i}
                    className="flex items-center gap-2 rounded-md border border-[var(--border)] bg-[var(--bg-panel)] px-2.5 py-1.5 text-xs"
                  >
                    <span className="shrink-0 rounded bg-[#3b82f6]/15 px-1.5 py-px font-mono text-[10px] text-[#93c5fd]">
                      {TYPE_LABELS[f.type] || f.type || '未知'}
                    </span>
                    <span className="min-w-0 flex-1 truncate text-[var(--text)]">{f.label}</span>
                  </div>
                ))}
              </div>
              <div className="mt-1.5 text-[10px] leading-relaxed text-[var(--text-3)]">
                应用后会替换当前编辑器中的全部字段，可在编辑器里继续调整。
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-3">
          {/* 主题输入 */}
          <div>
            <div className="label mb-1.5">描述表单主题，AI 推荐需要的字段</div>
            <textarea
              value={topic}
              onChange={(e) => setTopic(e.target.value.slice(0, MAX_TOPIC))}
              placeholder={'例如：新员工入职信息登记 / 培训满意度调查 / 活动报名'}
              rows={2}
              className="w-full resize-y rounded-md border border-[var(--border)] bg-[var(--bg-input)] px-3 py-2 text-[13px] leading-relaxed text-[var(--text)] outline-none placeholder:text-[var(--text-3)] focus:border-[var(--accent)]"
              style={{ whiteSpace: 'pre-wrap' }}
              disabled={suggesting}
            />
            <div className="mt-1 text-right text-[10px] text-[var(--text-3)]">
              {topic.length}/{MAX_TOPIC}
              {existingFields.length > 0 && (
                <span className="ml-2">将避开已有 {existingFields.length} 个字段</span>
              )}
            </div>
          </div>

          {/* 推荐中态 */}
          {suggesting && (
            <div className="space-y-2 py-4" data-testid="form-ai-suggest-loading">
              <div className="h-3.5 w-full animate-pulse rounded bg-[var(--bg-input)]" />
              <div className="h-3.5 w-5/6 animate-pulse rounded bg-[var(--bg-input)]" />
              <div className="pt-2 text-center text-[11px] text-[var(--text-3)]">AI 正在推荐字段…</div>
            </div>
          )}

          {/* 失败态（可重试） */}
          {suggestError && !suggesting && (
            <div
              className="max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-3 text-xs leading-relaxed text-[#fca5a5]"
              data-testid="form-ai-suggest-error"
            >
              {suggestError}
              <div>
                <button onClick={suggest} className="btn btn-ghost mt-2 px-2.5 py-1 text-[11px]">
                  重试
                </button>
              </div>
            </div>
          )}

          {/* 推荐结果：字段卡片 */}
          {suggestResult && !suggesting && (
            <div data-testid="form-ai-suggest-result">
              {suggestResult.tips && (
                <div
                  className="mb-2 rounded-md border border-[#3b82f6]/30 bg-[#3b82f6]/10 px-3 py-2 text-[11px] leading-relaxed text-[#93c5fd]"
                  data-testid="form-ai-suggest-tips"
                >
                  💡 {suggestResult.tips}
                </div>
              )}
              {suggestResult.degraded && (
                <div className="mb-2 rounded-md border border-[#f59e0b]/40 bg-[#f59e0b]/10 px-3 py-2 text-[11px] text-[#fcd34d]">
                  AI 推荐暂时不可用，请稍后再试
                </div>
              )}
              <div className="label mb-1.5">
                推荐字段 · {suggestResult.suggested_fields.length} 个
              </div>
              <div className="max-h-64 space-y-1.5 overflow-auto rounded-md border border-[var(--border)] bg-[var(--bg2)] p-2">
                {suggestResult.suggested_fields.map((f, i) => {
                  const exists = existingLabels.has(f.label)
                  const added = addedLabels.has(f.label)
                  return (
                    <div
                      key={i}
                      className="flex items-center gap-2 rounded-md border border-[var(--border)] bg-[var(--bg-panel)] px-2.5 py-1.5 text-xs"
                    >
                      <span className="shrink-0 rounded bg-[#3b82f6]/15 px-1.5 py-px font-mono text-[10px] text-[#93c5fd]">
                        {TYPE_LABELS[f.type] || f.type || '未知'}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[var(--text)]">
                          {f.label}
                          {f.required && <span className="ml-1 text-[#f87171]">*</span>}
                        </span>
                        {f.reason && (
                          <span className="block truncate text-[10px] text-[var(--text-3)]">{f.reason}</span>
                        )}
                      </span>
                      {exists ? (
                        <span className="shrink-0 rounded bg-[var(--bg2)] px-2 py-1 text-[10px] text-[var(--text-3)]">
                          已存在
                        </span>
                      ) : added ? (
                        <span className="shrink-0 rounded bg-[#22c55e]/15 px-2 py-1 text-[10px] text-[#86efac]">
                          已添加
                        </span>
                      ) : (
                        <button
                          onClick={() => addOne(f)}
                          className="btn btn-ghost shrink-0 px-2 py-1 text-[11px]"
                          data-testid={`form-ai-add-${i}`}
                        >
                          + 添加
                        </button>
                      )}
                    </div>
                  )
                })}
              </div>
              <div className="mt-1.5 text-[10px] leading-relaxed text-[var(--text-3)]">
                添加会追加到当前表单字段末尾，不影响已有字段。
              </div>
            </div>
          )}
        </div>
      )}

      {/* footer */}
      <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] px-4 py-3">
        <button onClick={onClose} className="btn btn-ghost text-[12px]" disabled={generating || suggesting}>
          取消
        </button>
        {tab === 'generate' ? (
          !result ? (
            <button
              onClick={generate}
              disabled={!prompt.trim() || generating}
              className="btn btn-primary text-[12px]"
              data-testid="form-ai-generate-btn"
            >
              {generating ? '生成中…' : '生成'}
            </button>
          ) : (
            <button onClick={apply} className="btn btn-primary text-[12px]" data-testid="form-ai-apply-btn">
              应用到编辑器
            </button>
          )
        ) : !suggestResult ? (
          <button
            onClick={suggest}
            disabled={!topic.trim() || suggesting}
            className="btn btn-primary text-[12px]"
            data-testid="form-ai-suggest-btn"
          >
            {suggesting ? '推荐中…' : '获取推荐'}
          </button>
        ) : (
          <button
            onClick={addAll}
            disabled={!addable.length}
            className="btn btn-primary text-[12px]"
            data-testid="form-ai-add-all-btn"
          >
            {addable.length ? `全部添加（${addable.length}）` : '已全部添加'}
          </button>
        )}
      </div>
    </Modal>
  )
}
