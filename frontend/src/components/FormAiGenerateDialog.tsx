// P10-1：AI 生成表单弹窗——自然语言描述 → 表单 definition 预览 → 应用到编辑器
// 复用 E4 AI 生成流程的 LLM 基础设施（后端 POST /api/forms/ai/generate）；
// 可用性由父组件按 GET /api/ai/status 控制入口显隐（enabled=false 不渲染按钮）。
// 注意：AI 文本一律纯文本渲染（换行 white-space: pre-wrap），不引入 markdown 依赖。
import { useState } from 'react'
import { Modal } from './ui'
import { formAiApi, ApiError, type FormAiFieldsSummary } from '../api/client'
import { toast } from '../lib/toast'
import type { FormDefinition } from '../pages/form/FormEditorPage'

const MAX_PROMPT = 4000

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
  onClose,
  onApply,
}: {
  /** 当前表单标题（作为可选上下文传给后端） */
  formTitle: string
  onClose: () => void
  /** 应用生成结果：父组件把 definition 写入编辑器状态 */
  onApply: (definition: FormDefinition) => void
}) {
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

  return (
    <Modal title="AI 生成表单" width={560} onClose={onClose}>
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

      {/* footer */}
      <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] px-4 py-3">
        <button onClick={onClose} className="btn btn-ghost text-[12px]" disabled={generating}>
          取消
        </button>
        {!result ? (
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
        )}
      </div>
    </Modal>
  )
}
