// 分享弹窗（C2）：生成只读分享链接 + 复制；已有分享时展示有效期并可重新生成/撤销。
// 安全约定：token 明文只在生成时返回一次（服务端只存哈希），
// 因此「已分享」状态下不再展示完整链接，只能重新生成或撤销。
import { useCallback, useEffect, useState } from 'react'
import { flowApi, getApiBase } from '../api/client'
import { ConfirmDialog, Modal } from './ui'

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
  const [info, setInfo] = useState<{ token_prefix: string; expires_at: string | null } | null>(null)
  const [fresh, setFresh] = useState<{ token: string; expires_at: string | null } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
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

  const fullUrl = (path: string) => `${getApiBase() || window.location.origin}${path}`

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      onChanged?.('已复制分享链接')
    } catch {
      setError('复制失败，请手动复制')
    }
  }

  const create = async () => {
    setBusy(true)
    setError('')
    try {
      const r = await flowApi.share(flowId)
      setFresh(r)
      await load()
      onChanged?.('已生成分享链接（7 天有效）')
    } catch (err: any) {
      setError(err.message || '生成失败')
    } finally {
      setBusy(false)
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

  const fmtExpiry = (iso: string | null) =>
    iso ? new Date(iso).toLocaleString() : '—'

  return (
    <Modal
      title={`分享「${flowName}」`}
      width={480}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className="rounded-md border border-[#333338] bg-[#232327] px-3 py-1.5 text-[13px] text-[#d4d4d8] hover:bg-[#2b2b30]">
            关闭
          </button>
          {fresh ? (
            <button onClick={() => setConfirmRevoke(true)} disabled={busy} className="rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-1.5 text-[13px] text-[#fca5a5] hover:bg-[#ef4444]/20 disabled:opacity-50">
              撤销分享
            </button>
          ) : info ? (
            <button onClick={() => setConfirmRevoke(true)} disabled={busy} className="rounded-md border border-[#333338] bg-[#232327] px-3 py-1.5 text-[13px] text-[#d4d4d8] hover:bg-[#2b2b30] disabled:opacity-50">
              重新生成链接
            </button>
          ) : (
            <button onClick={create} disabled={busy} className="rounded-md bg-[#3b82f6] px-3 py-1.5 text-[13px] font-medium text-white hover:bg-[#2563eb] disabled:opacity-50">
              {busy ? '生成中…' : '生成分享链接'}
            </button>
          )}
        </>
      }
    >
      <div className="space-y-3 text-[13px] leading-relaxed text-[#a1a1aa]">
        <p className="text-xs">
          分享链接为<strong className="text-[#e4e4e7]">只读</strong>：任何人拿到链接都可查看流程结构（数据源引用会隐藏），
          但无法修改；默认 <strong className="text-[#e4e4e7]">7 天</strong>后过期，可随时撤销。
        </p>

        {error && (
          <div className="rounded-md border border-[#ef4444]/30 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fca5a5]">{error}</div>
        )}

        {fresh && (
          <div className="rounded-lg border border-[#22c55e]/30 bg-[#22c55e]/10 p-3">
            <div className="mb-1.5 text-xs font-medium text-[#86efac]">链接已生成（仅显示一次，请立即复制）</div>
            <div className="mb-2 flex items-center gap-2">
              <input
                readOnly
                value={fullUrl(`/share/${fresh.token}`)}
                onFocus={(e) => e.currentTarget.select()}
                className="input w-full font-mono text-[11px]"
              />
            </div>
            <div className="flex items-center justify-between">
              <span className="text-[11px] text-[#6f6f78]">有效期至 {fmtExpiry(fresh.expires_at)}</span>
              <button
                onClick={() => copy(fullUrl(`/share/${fresh.token}`))}
                className="rounded-md bg-[#3b82f6] px-2.5 py-1 text-[12px] font-medium text-white hover:bg-[#2563eb]"
              >
                复制链接
              </button>
            </div>
          </div>
        )}

        {!fresh && info && (
          <div className="rounded-lg border border-[#333338] bg-[#232327] p-3">
            <div className="flex items-center justify-between">
              <span className="text-xs text-[#a1a1aa]">
                已分享（{info.token_prefix}…），有效期至 <span className="text-[#e4e4e7]">{fmtExpiry(info.expires_at)}</span>
              </span>
              <span className="badge badge-green">生效中</span>
            </div>
            <div className="mt-2 text-[11px] text-[#6f6f78]">
              完整链接只在生成时显示一次；需要再次拿到链接请点「重新生成链接」（旧链接立即失效）。
            </div>
          </div>
        )}

        {!fresh && !info && (
          <div className="text-xs text-[#6f6f78]">
            尚未分享。点击右下角「生成分享链接」，把生成的链接发给同事，对方打开后可直接查看，并可复制为自己的流程。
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
