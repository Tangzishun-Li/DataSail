// 表单分享弹窗（Run65-P1-7）：生成/管理表单公开填写链接 + QR 码 + 嵌入代码。
// 复用 QRCanvas 组件；后端 POST /api/forms/{id}/share 生成 token（明文仅返回一次），
// GET /api/forms/{id}/shares 列出活跃链接，DELETE /api/forms/{id}/shares/{sid} 撤销。
import { useCallback, useEffect, useState } from 'react'
import { formApi, getApiBase, type FormShareItem } from '../api/client'
import { fmtTime, parseServerTime } from '../lib/time'
import QRCanvas from './QRCanvas'
import { ConfirmDialog, Modal } from './ui'

// ---------- Icons ----------

const LinkIcon = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden className={className}>
    <path
      d="M6.5 9.5 9.5 6.5M7 11.2 5.8 12.4a2.6 2.6 0 0 1-3.7-3.7L4.2 6.6a2.6 2.6 0 0 1 3.7 0M9 4.8 10.2 3.6a2.6 2.6 0 0 1 3.7 3.7L11.8 9.4a2.6 2.6 0 0 1-3.7 0"
      stroke="currentColor"
      strokeWidth="1.3"
      strokeLinecap="round"
    />
  </svg>
)

const ClockIcon = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden className={className}>
    <circle cx="8" cy="8" r="6.2" stroke="currentColor" strokeWidth="1.3" />
    <path d="M8 4.8V8l2.2 1.4" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
  </svg>
)

const EyeIcon = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden className={className}>
    <path d="M1.5 8s2.6-4.2 6.5-4.2S14.5 8 14.5 8 11.9 12.2 8 12.2 1.5 8 1.5 8Z" stroke="currentColor" strokeWidth="1.3" />
    <circle cx="8" cy="8" r="1.8" stroke="currentColor" strokeWidth="1.3" />
  </svg>
)

const CheckIcon = ({ className = '' }: { className?: string }) => (
  <svg width="11" height="11" viewBox="0 0 12 12" fill="none" aria-hidden className={className}>
    <path d="M2 6.5 4.8 9 10 3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
)

const Spinner = ({ className = '' }: { className?: string }) => (
  <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden className={`ds-spin-slow shrink-0 ${className}`}>
    <circle cx="8" cy="8" r="6" stroke="currentColor" strokeWidth="1.6" opacity="0.25" />
    <path d="M14 8a6 6 0 0 0-6-6" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
  </svg>
)

const CodeIcon = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden className={className}>
    <path d="M5 4 1.5 8 5 12M11 4l3.5 4-3.5 4" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
)

// ---------- Helpers ----------

/** 构建表单公开填写页 URL（HashRouter 不影响，后端 /form/{token} 直接可达） */
function fillUrl(token: string): string {
  const base = getApiBase() || window.location.origin
  return `${base}/form/${token}`
}

/** 构建嵌入 iframe HTML 片段（使用精简版 embed 端点，无品牌头） */
function embedHtml(token: string): string {
  const base = getApiBase() || window.location.origin
  const url = `${base}/form/${token}/embed`
  return `<iframe src="${url}" width="100%" height="600" frameborder="0" style="border:1px solid #e5e7eb;border-radius:8px;" allow="clipboard-write"></iframe>`
}

// ---------- Main Component ----------

export default function FormShareDialog({
  formId,
  formName,
  onClose,
  onChanged,
}: {
  formId: number
  formName: string
  onClose: () => void
  onChanged?: (msg: string) => void
}) {
  const [shares, setShares] = useState<FormShareItem[]>([])
  const [fresh, setFresh] = useState<{ token: string; expires_at: string | null } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)
  const [confirmRevoke, setConfirmRevoke] = useState<FormShareItem | null>(null)
  const [showEmbed, setShowEmbed] = useState(false)

  const load = useCallback(async () => {
    try {
      const r = await formApi.listShares(formId)
      setShares(r.items)
    } catch {
      setShares([])
    }
  }, [formId])

  useEffect(() => {
    load()
  }, [load])

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
      onChanged?.('已复制填写链接')
    } catch {
      setError('复制失败，请手动复制')
    }
  }

  const create = async () => {
    setBusy(true)
    setError('')
    try {
      const r = await formApi.createShare(formId)
      setFresh({ token: r.token, expires_at: r.expires_at })
      await load()
      onChanged?.('已生成新的填写链接')
    } catch (err: any) {
      setError(err.message || '生成失败')
    } finally {
      setBusy(false)
    }
  }

  const revoke = async () => {
    if (!confirmRevoke) return
    const target = confirmRevoke
    setConfirmRevoke(null)
    setBusy(true)
    setError('')
    try {
      await formApi.revokeShare(formId, target.id)
      setShares((prev) => prev.filter((s) => s.id !== target.id))
      onChanged?.('已撤销分享，链接立即失效')
    } catch (err: any) {
      setError(err.message || '撤销失败')
    } finally {
      setBusy(false)
    }
  }

  const fmt = (iso: string | null) => fmtTime(iso)
  const expired = (iso: string | null) => !!iso && (parseServerTime(iso)?.getTime() ?? 0) < Date.now()

  return (
    <Modal
      title={`分享表单 · ${formName}`}
      width={520}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className="btn-dialog">
            关闭
          </button>
          <button onClick={create} disabled={busy} className="btn-dialog btn-dialog-primary">
            {busy && <Spinner />}
            {busy ? '生成中…' : '生成新链接'}
          </button>
        </>
      }
    >
      <div className="space-y-3 text-[13px] leading-relaxed text-[var(--text-2)]">
        <p className="flex items-start gap-1.5 text-xs">
          <LinkIcon className="mt-0.5 shrink-0 text-[var(--accent)]" />
          <span>
            分享链接为<strong className="text-[var(--text)]">公开填写链接</strong>：任何人拿到链接即可直接填写表单，无需登录。
            每次点击「生成新链接」会创建一个新的 token，旧链接不会失效（表单可同时拥有多个有效链接）。
          </span>
        </p>

        {error && <div className="alert alert-error rounded-lg">{error}</div>}

        {/* 刚生成的链接：可复制 + QR 码 + 嵌入代码 */}
        {fresh && (
          <div className="ds-pop rounded-xl border border-[var(--ok)]/30 bg-[var(--ok)]/[0.08] p-3.5">
            <div className="mb-2 flex items-center gap-1.5 text-xs font-medium text-[var(--text-ok)]">
              <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden className="ds-check shrink-0">
                <circle cx="6" cy="6" r="5" stroke="currentColor" strokeWidth="1.2" />
                <path d="M3.6 6.2 5.2 7.8 8.4 4.4" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              链接已生成（仅显示一次，请立即复制）
            </div>
            <div className="flex items-start gap-4">
              <div className="min-w-0 flex-1">
                <div className="mb-2.5 flex items-center gap-2">
                  <input
                    readOnly
                    value={fillUrl(fresh.token)}
                    onFocus={(e) => e.currentTarget.select()}
                    className="input w-full truncate font-mono text-[11px]"
                    data-testid="form-share-url"
                  />
                  <button
                    onClick={() => copy(fillUrl(fresh.token))}
                    className={`flex shrink-0 items-center gap-1 rounded-md px-2.5 py-1.5 text-[12px] font-medium transition-all duration-200 ${
                      copied
                        ? 'bg-[var(--ok)]/15 text-[var(--text-ok)] ring-1 ring-[#22c55e]/40'
                        : 'bg-[var(--accent)] text-white hover:bg-[var(--accent-hover)] active:scale-95'
                    }`}
                    data-testid="form-share-copy"
                  >
                    {copied ? (
                      <>
                        <CheckIcon />
                        已复制
                      </>
                    ) : (
                      <>
                        <svg width="11" height="11" viewBox="0 0 12 12" fill="none" aria-hidden>
                          <rect x="3.5" y="3.5" width="6" height="6" rx="1" stroke="currentColor" strokeWidth="1.2" />
                          <path d="M8.5 3.5V2.8A1.3 1.3 0 0 0 7.2 1.5H2.8A1.3 1.3 0 0 0 1.5 2.8v4.4a1.3 1.3 0 0 0 1.3 1.3h.7" stroke="currentColor" strokeWidth="1.2" />
                        </svg>
                        复制链接
                      </>
                    )}
                  </button>
                </div>
                {/* QR 码 */}
                <QRCanvas
                  value={fillUrl(fresh.token)}
                  size={112}
                  ariaLabel="填写二维码"
                  testId="form-share-qr"
                  caption="手机扫码填写"
                />
              </div>
            </div>
            {/* 嵌入代码折叠区 */}
            <div className="mt-2.5">
              <button
                onClick={() => setShowEmbed(!showEmbed)}
                className="flex items-center gap-1.5 text-[11px] text-[var(--accent)] transition-colors hover:underline"
                data-testid="form-share-embed-toggle"
              >
                <CodeIcon />
                {showEmbed ? '收起嵌入代码' : '获取嵌入代码'}
              </button>
              {showEmbed && (
                <div className="mt-2 rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-2.5">
                  <textarea
                    readOnly
                    value={embedHtml(fresh.token)}
                    className="h-16 w-full resize-none rounded border border-[var(--border)] bg-[var(--bg1)] p-2 font-mono text-[10px] text-[var(--text-2)]"
                    onFocus={(e) => e.currentTarget.select()}
                    data-testid="form-share-embed-code"
                  />
                  <button
                    onClick={() => copy(embedHtml(fresh.token))}
                    className="mt-1.5 rounded-md bg-[var(--accent)] px-2 py-1 text-[11px] text-white transition-colors hover:bg-[var(--accent-hover)]"
                  >
                    复制嵌入代码
                  </button>
                </div>
              )}
            </div>
          </div>
        )}

        {/* 分享链接列表 */}
        {shares.length > 0 && (
          <div className="overflow-hidden rounded-xl border border-[var(--border)]">
            <div className="flex items-center justify-between border-b border-[var(--border)] bg-[var(--bg2)] px-3.5 py-2 text-[11px] font-medium text-[var(--text-2)]">
              <span className="flex items-center gap-1.5">
                <LinkIcon className="text-[var(--accent)]" />
                活跃分享链接（{shares.length}）
              </span>
            </div>
            {shares.map((s, idx) => (
              <div
                key={s.id}
                data-testid={`form-share-row-${s.id}`}
                className={`grid grid-cols-[1fr_auto] items-center gap-3 px-3.5 py-3 text-xs ${
                  idx > 0 ? 'border-t border-[var(--border)]' : ''
                }`}
              >
                <div className="min-w-0 space-y-1.5">
                  <div className="flex items-center gap-2 font-mono text-[12px] text-[var(--text)]">
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        expired(s.expires_at)
                          ? 'bg-[var(--danger)]'
                          : 'bg-[var(--ok)] shadow-[0_0_5px_rgba(34,197,94,0.7)]'
                      }`}
                    />
                    {s.token_prefix}…
                    {expired(s.expires_at) && (
                      <span className="badge badge-red rounded-md text-[10px]">已过期</span>
                    )}
                  </div>
                  <div className="flex flex-wrap gap-x-4 gap-y-0.5 text-[11px] text-[var(--text-3)]">
                    <span className="flex items-center gap-1">
                      <ClockIcon className="shrink-0" />
                      {fmt(s.created_at)}
                      {s.expires_at && <> · 到期 {fmt(s.expires_at)}</>}
                    </span>
                    <span className="flex items-center gap-1">
                      <EyeIcon className="shrink-0" />
                      {s.view_count > 0 ? `访问 ${s.view_count} 次` : '未访问'}
                    </span>
                  </div>
                </div>
                <button
                  onClick={() => setConfirmRevoke(s)}
                  disabled={busy}
                  className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-2.5 py-1 text-[12px] text-[var(--text-danger)] transition-colors hover:bg-[var(--danger)]/20 disabled:opacity-50"
                  data-testid={`form-share-revoke-${s.id}`}
                >
                  撤销
                </button>
              </div>
            ))}
          </div>
        )}

        {shares.length === 0 && !fresh && (
          <div className="flex items-start gap-2 rounded-lg border border-dashed border-[var(--border)] bg-[var(--bg2)]/50 px-3.5 py-3 text-xs text-[var(--text-3)]">
            <LinkIcon className="mt-0.5 shrink-0 text-[var(--text-3)]" />
            <span>尚未生成分享链接。点击「生成新链接」创建填写链接。</span>
          </div>
        )}
      </div>

      {/* 撤销确认 */}
      {confirmRevoke && (
        <ConfirmDialog
          title="撤销分享链接"
          message="撤销后该链接立即失效，已拿到链接的人将无法再填写。确定撤销？"
          confirmText="撤销"
          danger
          onConfirm={revoke}
          onClose={() => setConfirmRevoke(null)}
        />
      )}
    </Modal>
  )
}
