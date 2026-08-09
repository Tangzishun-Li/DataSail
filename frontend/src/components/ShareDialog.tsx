// 分享链接管理弹窗（B5）：该流程分享链接的统一管理入口（列表/过期时间/复制/撤销）。
// 复用后端 GET/POST/DELETE /api/flows/{id}/share；后端每流程同时只保留一个分享，
// 重新生成会替换旧链接（旧链接立即失效），因此列表最多一行。
// 安全约定：token 明文只在生成时返回一次（服务端只存哈希），
// 因此历史分享只展示前缀与创建/过期时间，完整链接需重新生成后才能再次复制。
import { useCallback, useEffect, useState } from 'react'
import { flowApi, getApiBase } from '../api/client'
import { ConfirmDialog, Modal } from './ui'

interface ShareInfo {
  token_prefix: string
  expires_at: string | null
  created_at: string | null
}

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

  const fmt = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : '—')
  const expired = (iso: string | null) => !!iso && new Date(iso).getTime() < Date.now()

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
          同一流程同时只保留一个分享链接，重新生成会使旧链接立即失效。
        </p>

        {error && (
          <div className="alert alert-error">{error}</div>
        )}

        {/* 刚生成的链接（仅显示一次，可复制） */}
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
              <span className="text-[11px] text-[#6f6f78]">有效期至 {fmt(fresh.expires_at)}</span>
              <button
                onClick={() => copy(fullUrl(`/share/${fresh.token}`))}
                className="rounded-md bg-[#3b82f6] px-2.5 py-1 text-[12px] font-medium text-white hover:bg-[#2563eb]"
              >
                复制链接
              </button>
            </div>
          </div>
        )}

        {/* 当前分享列表（含创建时间/过期时间/撤销） */}
        {!fresh && info && (
          <div className="overflow-hidden rounded-lg border border-[#333338]">
            <div className="flex items-center justify-between border-b border-[#333338] bg-[#232327] px-3 py-1.5 text-[11px] font-medium text-[#a1a1aa]">
              <span>当前分享链接</span>
              <span className={`badge ${expired(info.expires_at) ? '' : 'badge-green'}`}>
                {expired(info.expires_at) ? '已过期' : '生效中'}
              </span>
            </div>
            <div className="grid grid-cols-[1fr_auto] items-center gap-3 px-3 py-2.5 text-xs">
              <div className="min-w-0 space-y-1">
                <div className="font-mono text-[12px] text-[#e4e4e7]">{info.token_prefix}…</div>
                <div className="flex flex-wrap gap-x-4 gap-y-0.5 text-[11px] text-[#6f6f78]">
                  <span>创建 {fmt(info.created_at)}</span>
                  <span>过期 {fmt(info.expires_at)}</span>
                </div>
              </div>
              <button
                onClick={revoke}
                disabled={busy}
                className="rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-2.5 py-1 text-[12px] text-[#fca5a5] hover:bg-[#ef4444]/20 disabled:opacity-50"
              >
                撤销
              </button>
            </div>
            <div className="border-t border-[#333338] bg-[#1f1f23] px-3 py-2 text-[11px] text-[#6f6f78]">
              完整链接只在生成时显示一次；需要再次复制请点「重新生成链接」（旧链接立即失效）。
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
