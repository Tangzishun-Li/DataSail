// Run65-P7-3：表单嵌入预览页
// 路由：/forms/:id/embed → FormEmbedPreviewPage
// 功能：展示 3 种嵌入方式（iframe 直嵌 / SDK 弹窗 / SDK 内嵌）+ 可复制代码 + 配置项 + 实时预览
// 依赖：formApi.listShares 获取分享 token（无链接时引导先去生成）
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { formApi, formsApi, getApiBase, type FormShareItem } from '../../api/client'
import { Modal } from '../../components/ui'
import { toast } from '../../lib/toast'
import { iframeSnippet, sdkInlineSnippet, sdkPopupSnippet, type EmbedOptions } from './FormEmbedPreviewPage.shared'

/* ── 类型 ── */

type EmbedMode = 'iframe' | 'sdk-inline' | 'sdk-popup'

/* ── 图标 ── */

const CodeIcon = () => (
  <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden>
    <path d="M5 4 1.5 8 5 12M11 4l3.5 4-3.5 4" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
)

const CopyIcon = () => (
  <svg width="11" height="11" viewBox="0 0 12 12" fill="none" aria-hidden>
    <rect x="3.5" y="3.5" width="6" height="6" rx="1" stroke="currentColor" strokeWidth="1.2" />
    <path d="M8.5 3.5V2.8A1.3 1.3 0 0 0 7.2 1.5H2.8A1.3 1.3 0 0 0 1.5 2.8v4.4a1.3 1.3 0 0 0 1.3 1.3h.7" stroke="currentColor" strokeWidth="1.2" />
  </svg>
)

const CheckIcon = () => (
  <svg width="11" height="11" viewBox="0 0 12 12" fill="none" aria-hidden>
    <path d="M2 6.5 4.8 9 10 3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
)

/* ── 可复制代码块 ── */

function CodeBlock({ code, testId }: { code: string; testId?: string }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
    } catch {
      toast.error('复制失败，请手动选择复制')
    }
  }
  return (
    <div className="relative rounded-lg border border-[var(--border)] bg-[var(--bg2)]">
      <textarea
        readOnly
        value={code}
        onFocus={(e) => e.currentTarget.select()}
        className="h-auto w-full resize-none rounded-lg bg-transparent p-3 pr-16 font-mono text-[11px] leading-relaxed text-[var(--text-2)]"
        rows={Math.min(12, code.split('\n').length + 1)}
        data-testid={testId}
      />
      <button
        type="button"
        onClick={copy}
        className={`absolute right-2 top-2 flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition-all ${
          copied
            ? 'bg-[var(--ok)]/15 text-[var(--text-ok)] ring-1 ring-[#22c55e]/40'
            : 'bg-[var(--accent)] text-white hover:bg-[var(--accent-hover)] active:scale-95'
        }`}
        data-testid={testId ? `${testId}-copy` : undefined}
      >
        {copied ? <CheckIcon /> : <CopyIcon />}
        {copied ? '已复制' : '复制'}
      </button>
    </div>
  )
}

/* ── 主页面 ── */

export default function FormEmbedPreviewPage() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const formId = Number(id)

  const [formTitle, setFormTitle] = useState('')
  const [formStatus, setFormStatus] = useState('')
  const [shares, setShares] = useState<FormShareItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [mode, setMode] = useState<EmbedMode>('sdk-inline')
  const [previewOpen, setPreviewOpen] = useState(false)
  const [creating, setCreating] = useState(false)

  const [opts, setOpts] = useState<EmbedOptions>({
    height: 600,
    locale: 'zh',
    theme: 'default',
    afterSubmit: 'message',
  })

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [form, shareRes] = await Promise.all([
        formsApi.get(formId),
        formApi.listShares(formId).catch(() => ({ items: [] as FormShareItem[] })),
      ])
      setFormTitle(form.title || form.name)
      setFormStatus(form.status)
      setShares(shareRes.items)
    } catch (e: any) {
      setError(e?.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [formId])

  useEffect(() => {
    load()
  }, [load])

  // 取最新一个活跃分享的 token 明文？——token 明文只在创建时返回一次，
  // 这里用 token_prefix 展示；完整代码片段需要明文 token，
  // 因此提供「重新生成链接」按钮（旧链接不失效，符合 P1-7 语义）。
  const [freshToken, setFreshToken] = useState<string | null>(null)

  const createShare = useCallback(async () => {
    setCreating(true)
    try {
      const r = await formApi.createShare(formId)
      setFreshToken(r.token)
      toast.success('已生成新的嵌入链接')
      await load()
    } catch (e: any) {
      toast.error(e?.message || '生成失败')
    } finally {
      setCreating(false)
    }
  }, [formId, load])

  const baseUrl = useMemo(() => getApiBase() || window.location.origin, [])
  const embedToken = freshToken

  const code = useMemo(() => {
    if (!embedToken) return ''
    if (mode === 'iframe') return iframeSnippet(baseUrl, embedToken, opts)
    if (mode === 'sdk-popup') return sdkPopupSnippet(baseUrl, embedToken, opts)
    return sdkInlineSnippet(baseUrl, embedToken, opts)
  }, [mode, embedToken, baseUrl, opts])

  const previewUrl = embedToken
    ? `${baseUrl}/form/${embedToken}/embed`
    : ''

  const MODES: { key: EmbedMode; label: string; desc: string }[] = [
    { key: 'iframe', label: 'iframe 直接嵌入', desc: '最简单，一段 iframe 标签即可，高度固定' },
    { key: 'sdk-inline', label: 'SDK 内嵌（推荐）', desc: 'JS SDK 注入 iframe，高度自适应 + 提交回调' },
    { key: 'sdk-popup', label: 'SDK 弹窗模式', desc: '点击按钮在新窗口打开表单，适合侧边栏/文章页' },
  ]

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center">
        <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
      </div>
    )
  }

  if (error) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4">
        <div className="text-[14px] text-red-400">{error}</div>
        <button onClick={() => navigate('/forms')} className="btn btn-ghost text-[12px]">
          返回表单列表
        </button>
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col">
      {/* 顶栏 */}
      <div className="ds-glass flex h-[44px] shrink-0 items-center gap-3 border-b border-[var(--border)] px-4">
        <button
          type="button"
          onClick={() => navigate(`/forms/${formId}/edit`)}
          className="flex h-7 items-center gap-1 rounded-lg px-2 text-[12px] text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
        >
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5">
            <path d="M7.5 2.5l-4 4 4 4" />
          </svg>
          返回编辑
        </button>
        <div className="h-4 w-px bg-[var(--border)]" />
        <div className="flex flex-1 items-center gap-2">
          <span className="text-[14px] font-semibold text-[var(--text)]">嵌入表单</span>
          <span className="truncate text-[12px] text-[var(--text-3)]">{formTitle}</span>
          {formStatus !== 'published' && (
            <span className="rounded bg-[var(--text-warn)]/15 px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-warn)]" data-testid="embed-unpublished-badge">
              未发布 — 嵌入代码需表单发布后才生效
            </span>
          )}
        </div>
      </div>

      {/* 主体 */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* 左侧：配置 + 代码 */}
        <div className="flex w-[440px] shrink-0 flex-col gap-4 overflow-y-auto border-r border-[var(--border)] bg-[var(--bg-card)] p-4" data-testid="embed-config-panel">
          {/* 嵌入方式 */}
          <section>
            <div className="mb-2 text-[12px] font-semibold text-[var(--text-2)]">嵌入方式</div>
            <div className="flex flex-col gap-1.5">
              {MODES.map((m) => (
                <button
                  key={m.key}
                  type="button"
                  onClick={() => setMode(m.key)}
                  className={`flex flex-col items-start gap-0.5 rounded-lg border px-3 py-2 text-left transition-all ${
                    mode === m.key
                      ? 'border-[var(--accent)] bg-[var(--accent-soft)] shadow-[0_0_0_1px_var(--accent)]'
                      : 'border-[var(--border)] bg-[var(--bg1)] hover:border-[var(--border-strong)]'
                  }`}
                  data-testid={`embed-mode-${m.key}`}
                >
                  <span className="text-[12px] font-medium text-[var(--text)]">{m.label}</span>
                  <span className="text-[10px] text-[var(--text-3)]">{m.desc}</span>
                </button>
              ))}
            </div>
          </section>

          {/* 配置项 */}
          <section>
            <div className="mb-2 text-[12px] font-semibold text-[var(--text-2)]">配置</div>
            <div className="flex flex-col gap-3 rounded-lg border border-[var(--border)] bg-[var(--bg1)] p-3">
              <label className="flex items-center justify-between gap-3">
                <span className="text-[12px] text-[var(--text-2)]">高度（px）</span>
                <input
                  type="number"
                  min={200}
                  max={4000}
                  step={20}
                  value={opts.height}
                  onChange={(e) => setOpts((p) => ({ ...p, height: Math.max(200, Number(e.target.value) || 600) }))}
                  className="input h-7 w-24 text-[12px]"
                  data-testid="embed-height-input"
                />
              </label>
              <label className="flex items-center justify-between gap-3">
                <span className="text-[12px] text-[var(--text-2)]">语言</span>
                <select
                  value={opts.locale}
                  onChange={(e) => setOpts((p) => ({ ...p, locale: e.target.value as 'zh' | 'en' }))}
                  className="input h-7 w-24 text-[12px]"
                  data-testid="embed-locale-select"
                >
                  <option value="zh">中文</option>
                  <option value="en">English</option>
                </select>
              </label>
              <label className="flex items-center justify-between gap-3">
                <span className="text-[12px] text-[var(--text-2)]">主题</span>
                <select
                  value={opts.theme}
                  onChange={() => setOpts((p) => ({ ...p }))}
                  className="input h-7 w-24 text-[12px]"
                  disabled
                  title="当前版本仅提供默认主题"
                >
                  <option value="default">默认（浅色）</option>
                </select>
              </label>
              <label className="flex items-center justify-between gap-3">
                <span className="text-[12px] text-[var(--text-2)]">提交后行为</span>
                <select
                  value={opts.afterSubmit}
                  onChange={(e) => setOpts((p) => ({ ...p, afterSubmit: e.target.value as EmbedOptions['afterSubmit'] }))}
                  className="input h-7 w-28 text-[12px]"
                  data-testid="embed-after-submit-select"
                >
                  <option value="message">显示成功提示</option>
                  <option value="redirect" disabled title="即将支持">跳转自定义链接</option>
                  <option value="close" disabled title="即将支持">自动关闭弹窗</option>
                </select>
              </label>
            </div>
          </section>

          {/* 分享链接 */}
          <section>
            <div className="mb-2 flex items-center justify-between">
              <span className="text-[12px] font-semibold text-[var(--text-2)]">嵌入链接</span>
              <button
                type="button"
                onClick={createShare}
                disabled={creating}
                className="btn btn-primary h-6 px-2.5 text-[11px]"
                data-testid="embed-create-share"
              >
                {creating ? '生成中…' : freshToken ? '重新生成链接' : '生成嵌入链接'}
              </button>
            </div>
            {shares.length > 0 && (
              <div className="mb-2 text-[11px] text-[var(--text-3)]">
                当前有 {shares.length} 个活跃链接；重新生成会创建新链接，旧链接不失效。
              </div>
            )}
            {!freshToken && (
              <div className="rounded-lg border border-dashed border-[var(--border)] bg-[var(--bg2)]/50 px-3 py-2.5 text-[11px] text-[var(--text-3)]" data-testid="embed-no-token-hint">
                嵌入代码包含表单 token（仅生成时返回一次），点击「生成嵌入链接」获取。
              </div>
            )}
          </section>

          {/* 代码片段 */}
          {freshToken && (
            <section>
              <div className="mb-2 flex items-center gap-1.5 text-[12px] font-semibold text-[var(--text-2)]">
                <CodeIcon />
                嵌入代码（复制到你的网页）
              </div>
              <CodeBlock code={code} testId="embed-code" />
              {mode === 'sdk-popup' && (
                <div className="mt-2 text-[10px] leading-relaxed text-[var(--text-3)]">
                  弹窗模式通过 window.open 打开独立填写页，无跨域 iframe 限制，适合严格 CSP 的站点。
                </div>
              )}
            </section>
          )}
        </div>

        {/* 右侧：实时预览 */}
        <div className="flex min-w-0 flex-1 flex-col bg-[var(--bg0)] p-4">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[12px] font-semibold text-[var(--text-2)]">嵌入效果预览</span>
            {freshToken && (
              <button
                type="button"
                onClick={() => setPreviewOpen(true)}
                className="btn btn-ghost h-7 px-3 text-[12px]"
                data-testid="embed-preview-open"
              >
                在弹窗中打开
              </button>
            )}
          </div>
          {freshToken ? (
            <div className="min-h-0 flex-1 overflow-hidden rounded-xl border border-[var(--border)] bg-white shadow-inner">
              <iframe
                src={previewUrl}
                title="嵌入预览"
                className="h-full w-full border-0"
                data-testid="embed-preview-iframe"
                sandbox="allow-scripts allow-same-origin allow-forms"
              />
            </div>
          ) : (
            <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed border-[var(--border)]">
              <div className="text-[13px] text-[var(--text-3)]">生成嵌入链接后此处展示实际嵌入效果</div>
              <div className="text-[11px] text-[var(--text-3)]">预览即第三方网页看到的样子（iframe 内嵌填写页）</div>
            </div>
          )}
        </div>
      </div>

      {/* 弹窗预览 */}
      {previewOpen && freshToken && (
        <Modal title="嵌入效果预览（弹窗模式效果）" width={560} onClose={() => setPreviewOpen(false)}>
          <div className="overflow-hidden rounded-lg border border-[var(--border)] bg-white">
            <iframe
              src={previewUrl}
              title="弹窗预览"
              className="h-[60vh] w-full border-0"
              sandbox="allow-scripts allow-same-origin allow-forms"
            />
          </div>
        </Modal>
      )}
    </div>
  )
}
