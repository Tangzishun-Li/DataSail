// 分享链接管理弹窗（B5）：该流程分享链接的统一管理入口（列表/过期时间/复制/撤销）。
// 复用后端 GET/POST/DELETE /api/flows/{id}/share；后端每流程同时只保留一个分享，
// 重新生成会替换旧链接（旧链接立即失效），因此列表最多一行。
// 安全约定：token 明文只在生成时返回一次（服务端只存哈希），
// 因此历史分享只展示前缀与创建/过期时间，完整链接需重新生成后才能再次复制。
import { useCallback, useEffect, useState } from 'react'
import { flowApi, getApiBase } from '../api/client'
import { fmtTime, parseServerTime } from '../lib/time'
import QRCanvas from './QRCanvas'
import { ConfirmDialog, Modal, Select } from './ui'

/** 有效期选项：值 → 标签（0 = 长期有效，与后端 null/0 契约一致） */
const EXPIRY_OPTIONS = [1, 7, 30, 90, 365, 0] as const
const EXPIRY_LABELS: Record<string, string> = {
  '1': '1 天',
  '7': '7 天',
  '30': '30 天',
  '90': '90 天',
  '365': '365 天',
  '0': '长期有效',
}
const expiryLabel = (days: number | null) => (days === null ? '长期有效' : `${days} 天`)

interface ShareInfo {
  token_prefix: string
  expires_at: string | null
  created_at: string | null
  /** Run30-E 访问码保护：是否已设置访问码（不回传 hash/明文） */
  has_access_code: boolean
  /** Run52-C 密码保护：是否已设置访问密码（不回传 hash/明文） */
  has_password: boolean
}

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

const LockIcon = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden className={className}>
    <rect x="3" y="7" width="10" height="7" rx="1.8" stroke="currentColor" strokeWidth="1.3" />
    <path d="M5.2 7V5a2.8 2.8 0 0 1 5.6 0v2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
  </svg>
)

const ClockIcon = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden className={className}>
    <circle cx="8" cy="8" r="6.2" stroke="currentColor" strokeWidth="1.3" />
    <path d="M8 4.8V8l2.2 1.4" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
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

export default function ShareDialog({
  flowId,
  flowName,
  onClose,
  onChanged,
}: {
  flowId: number
  flowName: string
  onClose: () => void
  /** 生成/撤销成功后回调（父组件可刷新状态或提示） */
  onChanged?: (msg: string) => void
}) {
  const [info, setInfo] = useState<ShareInfo | null>(null)
  const [fresh, setFresh] = useState<{ token: string; expires_at: string | null; has_password: boolean } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  /** 生成时有效期（Run 19-B）：null = 长期有效；默认 7 天与后端缺省一致 */
  const [days, setDays] = useState<number | null>(7)
  /** Run30-E 访问码（可选）：生成时随 POST 设置；已有分享时可通过「保存访问码」PATCH 修改/清除 */
  const [accessCode, setAccessCode] = useState('')
  /** Run52-C 访问密码（可选）：生成时随 POST 设置；已有分享时可通过「保存密码」PATCH 修改/清除 */
  const [password, setPassword] = useState('')
  /** 编辑访问码中（PATCH） */
  const [savingCode, setSavingCode] = useState(false)
  /** 编辑密码中（PATCH） */
  const [savingPassword, setSavingPassword] = useState(false)
  /** 复制成功反馈（1.6s 后自动复原） */
  const [copied, setCopied] = useState(false)
  /** A4：撤销分享（旧链接立即失效）需确认 */
  const [confirmRevoke, setConfirmRevoke] = useState(false)

  const load = useCallback(async () => {
    try {
      setInfo(await flowApi.shareInfo(flowId))
    } catch {
      setInfo(null) // 404 = 尚未分享
    }
  }, [flowId])

  useEffect(() => {
    load()
  }, [load])

  /** Run45-A：完整分享页 URL。前端为 HashRouter，分享页路由在 /#/share/{token}——
   *  无 hash 的 /share/{token} 会被反代到后端 API（浏览器打开是 JSON 而非页面），
   *  故复制/二维码统一用带 hash 的页面地址，扫码/粘贴才能直达分享页（与 Run30-E
   *  访问码闸门无耦合：码照旧在打开页输入，URL 不携带）。桌面端 getApiBase 指向本地
   *  后端时退化为 localhost 地址——与既有复制按钮语义一致，Web 部署（getApiBase 为空）
   *  下即真实域名。 */
  const sharePageUrl = (token: string) => `${getApiBase() || window.location.origin}/#/share/${token}`

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
      // Run52-C：设了密码的分享，复制后单独提示——密码不随链接走，需另行告知对方
      onChanged?.(
        fresh?.has_password ? '已复制分享链接；已设置密码，请单独告知对方' : '已复制分享链接',
      )
    } catch {
      setError('复制失败，请手动复制')
    }
  }

  const create = async () => {
    setBusy(true)
    setError('')
    try {
      const r = await flowApi.share(flowId, days, accessCode, password)
      setFresh(r)
      setAccessCode('')
      setPassword('')
      await load()
      onChanged?.(
        `已生成分享链接（${expiryLabel(days)}有效${r.has_password ? '，已设密码' : ''}${r.has_access_code ? '，已设访问码' : ''}）`,
      )
    } catch (err: any) {
      setError(err.message || '生成失败')
    } finally {
      setBusy(false)
    }
  }

  /** Run30-E：编辑访问码（token 不变）；空输入 = 清除，非空 ≤32 字符 = 设置 */
  const saveCode = async () => {
    setSavingCode(true)
    setError('')
    try {
      const r = await flowApi.patchShareCode(flowId, accessCode)
      setAccessCode('')
      await load()
      onChanged?.(r.has_access_code ? '已设置访问码，打开链接需输入访问码' : '已清除访问码，链接恢复免密访问')
    } catch (err: any) {
      setError(err.message || '保存失败')
    } finally {
      setSavingCode(false)
    }
  }

  /** Run52-C：编辑访问密码（token 不变）；空输入 = 清除密码，非空 4-128 字符 = 设置 */
  const savePassword = async () => {
    setSavingPassword(true)
    setError('')
    try {
      const r = await flowApi.patchShareCode(flowId, '', password)
      setPassword('')
      await load()
      onChanged?.(r.has_password ? '已设置密码，打开链接需输入密码' : '已清除密码，链接恢复免密访问')
    } catch (err: any) {
      setError(err.message || '保存失败')
    } finally {
      setSavingPassword(false)
    }
  }

  const revoke = async () => {
    setConfirmRevoke(false)
    setBusy(true)
    setError('')
    try {
      await flowApi.revokeShare(flowId)
      setFresh(null)
      setInfo(null)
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
      title={`分享链接管理 · ${flowName}`}
      width={520}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className="btn-dialog">
            关闭
          </button>
          {fresh ? (
            <button onClick={() => setConfirmRevoke(true)} disabled={busy} className="btn-dialog btn-dialog-danger">
              撤销分享
            </button>
          ) : info ? (
            <button onClick={() => setConfirmRevoke(true)} disabled={busy} className="btn-dialog">
              重新生成链接
            </button>
          ) : (
            <button onClick={create} disabled={busy} className="btn-dialog btn-dialog-primary">
              {busy && <Spinner />}
              {busy ? '生成中…' : '生成分享链接'}
            </button>
          )}
        </>
      }
    >
      <div className="space-y-3 text-[13px] leading-relaxed text-[var(--text-2)]">
        <p className="flex items-start gap-1.5 text-xs">
          <LinkIcon className="mt-0.5 shrink-0 text-[var(--accent)]" />
          <span>
            分享链接为<strong className="text-[var(--text)]">只读</strong>：任何人拿到链接都可查看流程结构（数据源引用会隐藏），
            但无法修改；有效期可选（1～365 天或长期有效），可设置访问码（≤32 字符，可选）与访问密码（4-128 字符，可选），可随时撤销。
            同一流程同时只保留一个分享链接，重新生成会使旧链接立即失效。
          </span>
        </p>

        {/* 有效期选择（生成/重新生成时生效）+ 当前链接到期时间（Run 19-B） */}
        <div className="flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2 text-[11px] text-[var(--text-2)]">
          <ClockIcon className="shrink-0 text-[var(--text-3)]" />
          <span className="shrink-0">有效期</span>
          <div className="w-28 shrink-0">
            <Select
              value={days === null ? 0 : days}
              options={[...EXPIRY_OPTIONS]}
              optionLabels={EXPIRY_LABELS}
              onChange={(v) => setDays(v === 0 ? null : Number(v))}
              disabled={busy}
              searchable={false}
            />
          </div>
          <span className="ml-auto truncate text-[var(--text-3)]">
            {fresh
              ? fresh.expires_at
                ? `本链接到期 ${fmt(fresh.expires_at)}`
                : '本链接长期有效'
              : info
                ? info.expires_at
                  ? `当前链接到期 ${fmt(info.expires_at)}`
                  : '当前链接长期有效'
                : `生成后按所选有效期生效（${expiryLabel(days)}）`}
          </span>
        </div>

        {/* Run30-E 访问码（可选）：生成时生效；已有分享可单独修改/清除（token 不变） */}
        <div className="flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2 text-[11px] text-[var(--text-2)]">
          <LockIcon className="shrink-0 text-[var(--text-3)]" />
          <span className="shrink-0">访问码</span>
          <input
            value={accessCode}
            onChange={(e) => setAccessCode(e.target.value)}
            maxLength={32}
            disabled={busy || savingCode}
            placeholder={info?.has_access_code ? '已设访问码 · 留空保存 = 清除' : '可选，留空 = 不设'}
            className="input h-8 min-w-0 flex-1 px-2.5 font-mono text-[11px]"
            data-testid="run30e-access-code-input"
          />
          {info && (
            <button
              onClick={saveCode}
              disabled={busy || savingCode}
              className={`shrink-0 rounded-md px-2.5 py-1 text-[12px] font-medium transition-colors disabled:opacity-50 ${
                info.has_access_code && !accessCode.trim()
                  ? 'border border-[var(--danger)]/40 bg-[var(--danger)]/10 text-[var(--text-danger)] hover:bg-[var(--danger)]/20'
                  : 'bg-[var(--accent)] text-white hover:bg-[var(--accent-hover)]'
              }`}
              data-testid="run30e-save-access-code"
            >
              {savingCode ? '保存中…' : info.has_access_code && !accessCode.trim() ? '清除访问码' : '保存访问码'}
            </button>
          )}
        </div>

        {/* Run52-C 访问密码（可选）：生成时生效；已有分享可单独修改/清除（token 不变）。
            密码只用于公开页解锁查看，绝不回传/落库明文；留空保存 = 清除。 */}
        <div className="flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2 text-[11px] text-[var(--text-2)]">
          <LockIcon className="shrink-0 text-[var(--text-3)]" />
          <span className="shrink-0">访问密码</span>
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            maxLength={128}
            disabled={busy || savingPassword}
            placeholder={info?.has_password ? '已设密码 · 留空保存 = 清除' : '可选，留空 = 无需密码'}
            className="input h-8 min-w-0 flex-1 px-2.5 font-mono text-[11px]"
            data-testid="run52c-password-input"
          />
          {info && (
            <button
              onClick={savePassword}
              disabled={busy || savingPassword}
              className={`shrink-0 rounded-md px-2.5 py-1 text-[12px] font-medium transition-colors disabled:opacity-50 ${
                info.has_password && !password.trim()
                  ? 'border border-[var(--danger)]/40 bg-[var(--danger)]/10 text-[var(--text-danger)] hover:bg-[var(--danger)]/20'
                  : 'bg-[var(--accent)] text-white hover:bg-[var(--accent-hover)]'
              }`}
              data-testid="run52c-save-password"
            >
              {savingPassword ? '保存中…' : info.has_password && !password.trim() ? '清除密码' : '保存密码'}
            </button>
          )}
        </div>
        {info?.has_password && (
          <p className="text-[11px] text-[var(--text-3)]" data-testid="run52c-password-hint">
            已设密码：对方打开链接需先输入密码（请通过微信/邮件等渠道单独告知，勿随链接一起转发）。
          </p>
        )}

        {error && (
          <div className="alert alert-error rounded-lg">{error}</div>
        )}

        {/* 刚生成的链接（仅显示一次，可复制）+ Run45-A 二维码（扫码直达分享页） */}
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
                    value={sharePageUrl(fresh.token)}
                    onFocus={(e) => e.currentTarget.select()}
                    className="input w-full truncate font-mono text-[11px]"
                  />
                  <button
                    onClick={() => copy(sharePageUrl(fresh.token))}
                    className={`flex shrink-0 items-center gap-1 rounded-md px-2.5 py-1.5 text-[12px] font-medium transition-all duration-200 ${
                      copied
                        ? 'bg-[var(--ok)]/15 text-[var(--text-ok)] ring-1 ring-[#22c55e]/40'
                        : 'bg-[var(--accent)] text-white hover:bg-[var(--accent-hover)] active:scale-95'
                    }`}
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
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 text-[11px] text-[var(--text-3)]">
                    <ClockIcon />
                    {fresh.expires_at ? <>有效期至 {fmt(fresh.expires_at)}</> : '长期有效'}
                  </span>
                </div>
              </div>
              {/* Run45-A 二维码区块：白底深色码；内容 = 完整分享页 URL（含访问码场景也只含
                  URL，访问码照旧在打开页输入——与 Run30-E need_code 语义零耦合） */}
              <QRCanvas
                value={sharePageUrl(fresh.token)}
                size={112}
                ariaLabel="分享二维码"
                testId="run45a-qr-canvas"
                caption="手机扫码打开"
              />
            </div>
          </div>
        )}

        {/* 当前分享列表（含创建时间/过期时间/撤销） */}
        {!fresh && info && (
          <div className="overflow-hidden rounded-xl border border-[var(--border)]">
            <div className="flex items-center justify-between border-b border-[var(--border)] bg-[var(--bg2)] px-3.5 py-2 text-[11px] font-medium text-[var(--text-2)]">
              <span className="flex items-center gap-1.5">
                <LinkIcon className="text-[var(--accent)]" />
                当前分享链接
              </span>
              <span className={`badge rounded-md ${expired(info.expires_at) ? 'badge-red' : 'badge-green'}`}>
                {expired(info.expires_at) ? '已过期' : '生效中'}
              </span>
            </div>
            <div className="grid grid-cols-[1fr_auto] items-center gap-3 px-3.5 py-3 text-xs">
              <div className="min-w-0 space-y-1.5">
                <div className="flex items-center gap-1.5 font-mono text-[12px] text-[var(--text)]">
                  <span className="h-1.5 w-1.5 rounded-full bg-[var(--ok)] shadow-[0_0_5px_rgba(34,197,94,0.7)]" />
                  {info.token_prefix}…
                  {/* Run30-E 访问码状态（仅布尔，不泄露码） */}
                  {info.has_access_code && (
                    <span className="badge badge-blue ml-1 rounded-md" data-testid="run30e-has-code-badge">
                      已设访问码
                    </span>
                  )}
                  {/* Run52-C 密码状态（仅布尔，不泄露密码） */}
                  {info.has_password && (
                    <span className="badge badge-blue ml-1 rounded-md" data-testid="run52c-has-password-badge">
                      已设密码
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap gap-x-4 gap-y-0.5 text-[11px] text-[var(--text-3)]">
                  <span>创建 {fmt(info.created_at)}</span>
                  <span>过期 {fmt(info.expires_at)}</span>
                </div>
              </div>
              <button
                onClick={revoke}
                disabled={busy}
                className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-2.5 py-1 text-[12px] text-[var(--text-danger)] transition-colors hover:bg-[var(--danger)]/20 disabled:opacity-50"
              >
                撤销
              </button>
            </div>
            <div className="border-t border-[var(--border)] bg-[var(--bg1)] px-3.5 py-2 text-[11px] text-[var(--text-3)]">
              完整链接只在生成时显示一次；需要再次复制请点「重新生成链接」（旧链接立即失效）。
            </div>
          </div>
        )}

        {!fresh && !info && (
          <div className="flex items-start gap-2 rounded-lg border border-dashed border-[var(--border)] bg-[var(--bg2)]/50 px-3.5 py-3 text-xs text-[var(--text-3)]">
            <LinkIcon className="mt-0.5 shrink-0 text-[var(--text-3)]" />
            <span>
              尚未分享。点击右下角「生成分享链接」，把生成的链接发给同事，对方打开后可直接查看，并可复制为自己的流程。
            </span>
          </div>
        )}
      </div>

      {/* A4：撤销 / 重新生成确认（旧链接立即失效） */}
      {confirmRevoke && (
        <ConfirmDialog
          title={fresh ? '撤销分享' : '重新生成分享链接'}
          message={
            fresh
              ? '撤销后旧链接立即失效，已拿到链接的人将无法再查看。确定撤销？'
              : '重新生成后旧链接立即失效，已拿到链接的人将无法再查看。确定重新生成？'
          }
          confirmText={fresh ? '撤销' : '重新生成'}
          danger
          onConfirm={revoke}
          onClose={() => setConfirmRevoke(false)}
        />
      )}
    </Modal>
  )
}
