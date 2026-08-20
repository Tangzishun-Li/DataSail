// Run65-P9-4: 审批链配置页
// 路由：/forms/:id/approval → FormApprovalConfigPage
import { useCallback, useEffect, useState } from 'react'
import { useParams, Link } from 'react-router-dom'
import { approvalApi, formsApi } from '../api/client'
import { toast } from '../lib/toast'
import type { ApprovalChainItem, ApprovalStepItem } from '../types'

export default function FormApprovalConfigPage() {
  const { id } = useParams<{ id: string }>()
  const formId = Number(id)
  const [formName, setFormName] = useState('')
  const [chains, setChains] = useState<ApprovalChainItem[]>([])
  const [loading, setLoading] = useState(true)
  const [newChainName, setNewChainName] = useState('')
  const [editingChain, setEditingChain] = useState<number | null>(null)
  const [newStepApproverId, setNewStepApproverId] = useState('')
  const [newStepComment, setNewStepComment] = useState(false)

  const loadChains = useCallback(async () => {
    setLoading(true)
    try {
      const [formRes, chainRes] = await Promise.all([
        formsApi.get(formId),
        approvalApi.listChains(formId),
      ])
      setFormName(formRes.title || formRes.name)
      setChains(chainRes || [])
    } catch (e: any) {
      toast.error(e?.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [formId])

  useEffect(() => { loadChains() }, [loadChains])

  const handleCreateChain = async () => {
    if (!newChainName.trim()) return toast.error('请输入审批链名称')
    try {
      await approvalApi.createChain(formId, {
        name: newChainName.trim(),
        is_active: chains.length === 0,
      })
      setNewChainName('')
      toast.success('审批链已创建')
      loadChains()
    } catch (e: any) {
      toast.error(e?.message || '创建失败')
    }
  }

  const handleToggleActive = async (chain: ApprovalChainItem) => {
    try {
      await approvalApi.updateChain(formId, chain.id, { is_active: !chain.is_active })
      toast.success(chain.is_active ? '已禁用' : '已启用')
      loadChains()
    } catch (e: any) {
      toast.error(e?.message || '操作失败')
    }
  }

  const handleDeleteChain = async (chainId: number) => {
    if (!confirm('确定删除该审批链？')) return
    try {
      await approvalApi.deleteChain(formId, chainId)
      toast.success('已删除')
      loadChains()
    } catch (e: any) {
      toast.error(e?.message || '删除失败')
    }
  }

  const handleAddStep = async (chainId: number) => {
    if (!newStepApproverId.trim()) return toast.error('请输入审批人用户 ID')
    try {
      const nextOrder = chains.find(c => c.id === chainId)?.steps.length ?? 0
      await approvalApi.createStep(formId, chainId, {
        step_order: nextOrder + 1,
        approver_type: 'user',
        approver_id: Number(newStepApproverId),
        require_comment: newStepComment,
      })
      setNewStepApproverId('')
      setNewStepComment(false)
      toast.success('步骤已添加')
      loadChains()
    } catch (e: any) {
      toast.error(e?.message || '添加失败')
    }
  }

  const handleDeleteStep = async (chainId: number, stepId: number) => {
    try {
      await approvalApi.deleteStep(formId, chainId, stepId)
      toast.success('步骤已删除')
      loadChains()
    } catch (e: any) {
      toast.error(e?.message || '删除失败')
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
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <Link to={`/forms/${formId}/edit`} className="text-[12px] text-[var(--accent)] hover:underline">
            ← 返回编辑
          </Link>
          <div>
            <h1 className="text-[15px] font-semibold text-[var(--text)]">审批设置 — {formName}</h1>
            <p className="mt-0.5 text-[12px] text-[var(--text-3)]">
              配置表单回复的审批流程，启用后提交回复需审批通过才算完成
            </p>
          </div>
        </div>
      </div>

      {/* Create chain */}
      <div className="flex items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
        <input
          value={newChainName}
          onChange={(e) => setNewChainName(e.target.value)}
          placeholder="新审批链名称"
          className="input h-8 flex-1 text-[12px]"
          onKeyDown={(e) => e.key === 'Enter' && handleCreateChain()}
        />
        <button onClick={handleCreateChain} className="btn btn-primary h-8 px-4 text-[12px]">
          创建审批链
        </button>
      </div>

      {/* Chain list */}
      {chains.length === 0 && (
        <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-8 text-center">
          <p className="text-[13px] text-[var(--text-3)]">暂无审批链，创建一条以启用审批流</p>
        </div>
      )}

      {chains.map((chain) => (
        <div
          key={chain.id}
          className={`rounded-xl border bg-[var(--bg-card)] p-4 ${
            chain.is_active ? 'border-[var(--accent)]/40' : 'border-[var(--border)]'
          }`}
        >
          {/* Chain header */}
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <h3 className="text-[13px] font-medium text-[var(--text)]">{chain.name}</h3>
              {chain.is_active ? (
                <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-600 dark:bg-emerald-900/20 dark:text-emerald-400">
                  已启用
                </span>
              ) : (
                <span className="rounded-full bg-gray-100 px-2 py-0.5 text-[10px] font-medium text-gray-500 dark:bg-gray-800 dark:text-gray-400">
                  已禁用
                </span>
              )}
              <span className="text-[11px] text-[var(--text-3)]">
                {chain.step_count} 个步骤
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                onClick={() => handleToggleActive(chain)}
                className={`btn h-7 px-3 text-[11px] ${
                  chain.is_active ? 'btn-ghost' : 'btn-primary'
                }`}
              >
                {chain.is_active ? '禁用' : '启用'}
              </button>
              <button
                onClick={() => setEditingChain(editingChain === chain.id ? null : chain.id)}
                className="btn btn-ghost h-7 px-3 text-[11px]"
              >
                {editingChain === chain.id ? '收起' : '编辑步骤'}
              </button>
              <button
                onClick={() => handleDeleteChain(chain.id)}
                className="btn btn-ghost h-7 px-3 text-[11px] text-red-400 hover:text-red-500"
              >
                删除
              </button>
            </div>
          </div>

          {/* Steps */}
          {editingChain === chain.id && (
            <div className="mt-3 border-t border-[var(--border)] pt-3">
              {chain.steps.length === 0 ? (
                <p className="mb-2 text-[12px] text-[var(--text-3)]">暂无步骤，请添加审批步骤</p>
              ) : (
                <div className="mb-3 flex flex-col gap-2">
                  {chain.steps.map((step: ApprovalStepItem) => (
                    <div
                      key={step.id}
                      className="flex items-center justify-between rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2"
                    >
                      <div className="flex items-center gap-3">
                        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-[var(--accent)]/10 text-[11px] font-bold text-[var(--accent)]">
                          {step.step_order}
                        </span>
                        <span className="text-[12px] text-[var(--text)]">
                          审批人 ID: {step.approver_id ?? '未设置'}
                        </span>
                        {step.require_comment && (
                          <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-600 dark:bg-amber-900/20 dark:text-amber-400">
                            需备注
                          </span>
                        )}
                      </div>
                      <button
                        onClick={() => handleDeleteStep(chain.id, step.id)}
                        className="text-[11px] text-[var(--text-3)] hover:text-red-400"
                      >
                        删除
                      </button>
                    </div>
                  ))}
                </div>
              )}

              {/* Add step form */}
              <div className="flex items-center gap-2 rounded-lg border border-dashed border-[var(--border-strong)] p-2">
                <span className="shrink-0 text-[11px] text-[var(--text-3)]">
                  第 {chain.steps.length + 1} 步:
                </span>
                <input
                  value={newStepApproverId}
                  onChange={(e) => setNewStepApproverId(e.target.value)}
                  placeholder="审批人用户 ID"
                  className="input h-7 w-24 text-[11px]"
                  type="number"
                />
                <label className="flex items-center gap-1 text-[11px] text-[var(--text-3)]">
                  <input
                    type="checkbox"
                    checked={newStepComment}
                    onChange={(e) => setNewStepComment(e.target.checked)}
                    className="h-3.5 w-3.5"
                  />
                  需备注
                </label>
                <button
                  onClick={() => handleAddStep(chain.id)}
                  className="btn btn-primary h-7 px-3 text-[11px]"
                >
                  添加步骤
                </button>
              </div>
            </div>
          )}
        </div>
      ))}
    </div>
  )
}
