// Run65-P9-4: 审批队列页
// 路由：/approvals → ApprovalQueuePage
import { useCallback, useEffect, useState } from 'react'
import { approvalApi } from '../api/client'
import { toast } from '../lib/toast'
import { fmtTime } from '../lib/time'
import ApprovalStatusBadge from '../components/ApprovalStatusBadge'
import type { PendingApprovalItem, ApprovalDetailItem } from '../types'

export default function ApprovalQueuePage() {
  const [pending, setPending] = useState<PendingApprovalItem[]>([])
  const [loading, setLoading] = useState(true)
  const [selected, setSelected] = useState<number | null>(null)
  const [detail, setDetail] = useState<ApprovalDetailItem | null>(null)
  const [comment, setComment] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const loadPending = useCallback(async () => {
    setLoading(true)
    try {
      const res = await approvalApi.listPending()
      setPending(res || [])
    } catch (e: any) {
      toast.error(e?.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { loadPending() }, [loadPending])

  const loadDetail = async (approvalId: number) => {
    try {
      const res = await approvalApi.getDetail(approvalId)
      setDetail(res)
      setSelected(approvalId)
      setComment('')
    } catch (e: any) {
      toast.error(e?.message || '加载详情失败')
    }
  }

  const handleApprove = async () => {
    if (!selected) return
    setSubmitting(true)
    try {
      await approvalApi.approve(selected, comment)
      toast.success('审批通过')
      setSelected(null)
      setDetail(null)
      setComment('')
      loadPending()
    } catch (e: any) {
      toast.error(e?.message || '审批失败')
    } finally {
      setSubmitting(false)
    }
  }

  const handleReject = async () => {
    if (!selected) return
    if (!comment.trim()) return toast.error('驳回必须填写意见')
    setSubmitting(true)
    try {
      await approvalApi.reject(selected, comment)
      toast.success('已驳回')
      setSelected(null)
      setDetail(null)
      setComment('')
      loadPending()
    } catch (e: any) {
      toast.error(e?.message || '驳回失败')
    } finally {
      setSubmitting(false)
    }
  }

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center">
        <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col gap-4 p-5">
      {/* Header */}
      <div>
        <h1 className="text-[15px] font-semibold text-[var(--text)]">审批队列</h1>
        <p className="mt-0.5 text-[12px] text-[var(--text-3)]">
          {pending.length} 条待审批
        </p>
      </div>

      {pending.length === 0 ? (
        <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-8 text-center">
          <p className="text-[13px] text-[var(--text-3)]">暂无待审批项</p>
        </div>
      ) : (
        <div className="flex gap-4">
          {/* Pending list */}
          <div className="flex w-[320px] shrink-0 flex-col gap-2">
            {pending.map((item) => (
              <button
                key={item.id}
                onClick={() => loadDetail(item.id)}
                className={`w-full rounded-xl border p-3 text-left transition-all ${
                  selected === item.id
                    ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                    : 'border-[var(--border)] bg-[var(--bg-card)] hover:border-[var(--border-strong)]'
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="text-[12px] font-medium text-[var(--text)]">
                    回复 #{item.response_id}
                  </span>
                  <span className="text-[10px] text-[var(--text-3)]">
                    {fmtTime(item.created_at)}
                  </span>
                </div>
                <div className="mt-1 flex items-center gap-2">
                  <span className="text-[11px] text-[var(--text-3)]">
                    {item.chain_name} · 第{item.current_step}步
                  </span>
                </div>
                {item.answers && Object.keys(item.answers).length > 0 && (
                  <div className="mt-1.5 truncate text-[11px] text-[var(--text-2)]">
                    {Object.entries(item.answers).slice(0, 3).map(([k, v]) => (
                      <span key={k} className="mr-2">
                        {String(v).slice(0, 30)}
                      </span>
                    ))}
                  </div>
                )}
              </button>
            ))}
          </div>

          {/* Detail panel */}
          <div className="flex-1 rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
            {!detail ? (
              <div className="flex h-full items-center justify-center">
                <p className="text-[13px] text-[var(--text-3)]">选择一项查看详情</p>
              </div>
            ) : (
              <div className="flex flex-col gap-4">
                {/* Detail header */}
                <div className="flex items-center justify-between">
                  <div>
                    <h2 className="text-[14px] font-medium text-[var(--text)]">
                      审批详情 — 回复 #{detail.response_id}
                    </h2>
                    <p className="text-[12px] text-[var(--text-3)]">
                      审批链: {detail.chain_name}
                    </p>
                  </div>
                  <ApprovalStatusBadge status={detail.status} detail={detail} />
                </div>

                {/* Steps progress */}
                <div>
                  <h3 className="mb-2 text-[12px] font-medium text-[var(--text-2)]">审批步骤</h3>
                  <div className="flex flex-col gap-2">
                    {detail.steps.map((step) => {
                      const record = detail.records.find(r => r.step_order === step.step_order)
                      const isCurrent = step.step_order === detail.current_step && detail.status === 'pending'
                      return (
                        <div
                          key={step.id}
                          className={`flex items-center gap-3 rounded-lg border px-3 py-2 ${
                            isCurrent
                              ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                              : record
                              ? record.action === 'approve'
                                ? 'border-emerald-200 bg-emerald-50/50 dark:border-emerald-800 dark:bg-emerald-900/10'
                                : 'border-red-200 bg-red-50/50 dark:border-red-800 dark:bg-red-900/10'
                              : 'border-[var(--border)] bg-[var(--bg2)]'
                          }`}
                        >
                          <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-[var(--bg2)] text-[11px] font-bold text-[var(--text-2)]">
                            {step.step_order}
                          </span>
                          <div className="flex-1">
                            <span className="text-[12px] text-[var(--text)]">
                              审批人 ID: {step.approver_id ?? '未设置'}
                            </span>
                            {record && (
                              <span className="ml-2 text-[11px] text-[var(--text-3)]">
                                {record.action === 'approve' ? '✓ 通过' : '✗ 驳回'}
                                {record.comment && ` — ${record.comment}`}
                              </span>
                            )}
                          </div>
                          {step.require_comment && (
                            <span className="text-[10px] text-amber-600">需备注</span>
                          )}
                        </div>
                      )
                    })}
                  </div>
                </div>

                {/* Answers preview */}
                {detail.status === 'pending' && (
                  <div>
                    <h3 className="mb-2 text-[12px] font-medium text-[var(--text-2)]">回复内容</h3>
                    <div className="grid grid-cols-2 gap-2">
                      {pending.find(p => p.id === selected)?.answers &&
                        Object.entries(pending.find(p => p.id === selected)!.answers).map(([k, v]) => (
                          <div key={k} className="flex flex-col gap-0.5">
                            <span className="text-[11px] text-[var(--text-3)]">{k}</span>
                            <span className="text-[12px] text-[var(--text)]">
                              {v != null ? (typeof v === 'object' ? JSON.stringify(v) : String(v)) : '—'}
                            </span>
                          </div>
                        ))}
                    </div>
                  </div>
                )}

                {/* Action panel */}
                {detail.status === 'pending' && (
                  <div className="border-t border-[var(--border)] pt-4">
                    <textarea
                      value={comment}
                      onChange={(e) => setComment(e.target.value)}
                      placeholder="审批意见（驳回时必填）"
                      className="input mb-3 h-20 w-full resize-none text-[12px]"
                    />
                    <div className="flex gap-2">
                      <button
                        onClick={handleApprove}
                        disabled={submitting}
                        className="btn h-8 px-4 text-[12px] bg-emerald-500 text-white hover:bg-emerald-600 disabled:opacity-50"
                      >
                        通过
                      </button>
                      <button
                        onClick={handleReject}
                        disabled={submitting}
                        className="btn h-8 px-4 text-[12px] bg-red-500 text-white hover:bg-red-600 disabled:opacity-50"
                      >
                        驳回
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
