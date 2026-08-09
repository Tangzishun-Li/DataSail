/* Run 13：Webhook 触发链接弹窗。
 * 从 FlowEditorPage 拆出（A6 结构优化）。 */
import { useEffect, useState } from 'react'
import { ConfirmDialog, Modal } from '../../components/ui'
import { webhookApi } from '../../api/client'

/* ============ Run 13：Webhook 触发链接弹窗 ============ */

export function WebhookDialog({ flowId, onClose, flash }: { flowId: number; onClose: () => void; flash: (ok: boolean, text: string) => void }) {
  const [info, setInfo] = useState<{ token_prefix: string; enabled: boolean; url: string; created_at: string | null } | null>(null)
  const [token, setToken] = useState<string | null>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  /** A4：撤销 / 重新生成（旧链接立即失效）需确认 */
  const [confirming, setConfirming] = useState<null | 'create' | 'revoke'>(null)

  const load = async () => {
    setErr('')
    try {
      setInfo(await webhookApi.info(flowId))
    } catch {
      setInfo(null) // 404 = 尚未生成
    }
  }
  useEffect(() => {
    load()
  }, [flowId])

  const create = async () => {
    setBusy(true)
    setErr('')
    try {
      const r = await webhookApi.create(flowId)
      setToken(r.token)
      setInfo({ token_prefix: r.token.slice(0, 8), enabled: true, url: r.url, created_at: null })
      flash(true, 'Webhook 已生成（旧链接已失效）')
    } catch (e: any) {
      setErr(e.message || '生成失败')
    } finally {
      setBusy(false)
    }
  }

  const revoke = async () => {
    setBusy(true)
    setErr('')
    try {
      await webhookApi.revoke(flowId)
      setInfo(null)
      setToken(null)
      flash(true, 'Webhook 已撤销，旧链接立即失效')
    } catch (e: any) {
      setErr(e.message || '撤销失败')
    } finally {
      setBusy(false)
    }
  }

  const fullUrl = token ? `${window.location.origin}${token}` : null

  return (
    <Modal title="Webhook 触发运行" width={600} onClose={onClose}>
      <div className="space-y-3">
        <p className="text-xs text-[#6f6f78]">
          生成一个无需鉴权的 URL：任何系统 <strong className="text-[#a1a1aa]">POST</strong> 该地址即可触发本流程
          「最新已发布版本」运行，请求体即流程参数。适合对接第三方系统、脚本、低代码平台。
        </p>
        {err && <div className="alert alert-error">{err}</div>}

        {token && (
          <div className="rounded-md border border-[#22c55e]/30 bg-[#22c55e]/10 p-3">
            <div className="label !mb-1 !text-[#86efac]">完整触发地址（仅显示这一次，请妥善保存）</div>
            <div className="flex gap-1.5">
              <code className="min-w-0 flex-1 break-all rounded bg-[#232327] px-2 py-1.5 font-mono text-[11px] text-[#86efac]">
                {fullUrl}
              </code>
              <button
                onClick={() => {
                  navigator.clipboard?.writeText(fullUrl ?? '')
                  flash(true, '已复制 Webhook 地址')
                }}
                className="btn shrink-0 px-2 py-1 text-[11px]"
              >
                复制
              </button>
            </div>
            <div className="mt-2 text-[11px] text-[#6f6f78]">
              调用示例：curl -X POST {fullUrl} -H "Content-Type: application/json" -d {'{"city": "Beijing"}'}
            </div>
          </div>
        )}

        {!token && info && (
          <div className="rounded-md border border-[#333338] bg-[#232327] p-3 text-[11px] text-[#a1a1aa]">
            已有一个 Webhook（前缀 {info.token_prefix}，{info.enabled ? '启用中' : '已停用'}）。重新生成会替换旧链接。
          </div>
        )}

        <div className="flex gap-2">
          <button
            onClick={() => {
              // 已有 Webhook（含已生成未关闭的）：重生成会使旧链接失效 → 先确认；首次生成直接执行
              if (token || info) setConfirming('create')
              else create()
            }}
            disabled={busy}
            className="btn btn-primary text-[11px]"
          >
            {token ? '重新生成（旧链接失效）' : info ? '重新生成' : '生成 Webhook'}
          </button>
          {info && (
            <button onClick={() => setConfirming('revoke')} disabled={busy} className="btn btn-danger text-[11px]">
              撤销
            </button>
          )}
        </div>
        <div className="hint">Webhook 只运行「已发布」的最新版本；未发布流程请先发布。运行记录可在「调用记录」中查看（来源：Webhook）。</div>
      </div>

      {/* A4：撤销 / 重新生成确认（旧链接立即失效，破坏性操作需确认） */}
      {confirming && (
        <ConfirmDialog
          title={confirming === 'revoke' ? '撤销 Webhook' : '重新生成 Webhook'}
          message={
            confirming === 'revoke'
              ? '撤销后旧链接立即失效，所有依赖该地址的调用方将无法再触发本流程。确定撤销？'
              : '重新生成后旧链接立即失效，所有依赖该地址的调用方将无法再触发本流程。确定重新生成？'
          }
          confirmText={confirming === 'revoke' ? '撤销' : '重新生成'}
          danger
          onConfirm={() => (confirming === 'revoke' ? revoke() : create())}
          onClose={() => setConfirming(null)}
        />
      )}
    </Modal>
  )
}
