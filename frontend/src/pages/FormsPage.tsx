import { useEffect, useCallback, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { formsApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import { ConfirmDialog, Menu, Modal } from '../components/ui'
import { toast } from '../lib/toast'
import { fmtTime } from '../lib/time'
import type { FormListItem, FormTemplateItem } from '../types'

const PAGE_SIZE = 20

const STATUS_TABS = [
  { key: '', label: '全部' },
  { key: 'draft', label: '草稿' },
  { key: 'published', label: '已发布' },
  { key: 'closed', label: '已关闭' },
]

const TEMPLATE_CATEGORY_TABS = [
  { key: '', label: '全部' },
  { key: 'system', label: '系统模板' },
  { key: 'custom', label: '我的模板' },
]

function StatusBadge({ status }: { status: string }) {
  const map: Record<string, { label: string; cls: string }> = {
    draft: { label: '草稿', cls: 'bg-[#374151] text-[#9ca3af]' },
    published: { label: '已发布', cls: 'bg-emerald-900/50 text-emerald-400' },
    closed: { label: '已关闭', cls: 'bg-red-900/50 text-red-400' },
  }
  const s = map[status] || { label: status, cls: 'bg-[#374151] text-[#9ca3af]' }
  return (
    <span className={`inline-block rounded-full px-2 py-0.5 text-[11px] font-medium ${s.cls}`}>
      {s.label}
    </span>
  )
}

export default function FormsPage() {
  const navigate = useNavigate()
  const [items, setItems] = useState<FormListItem[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [statusFilter, setStatusFilter] = useState('')
  const [keyword, setKeyword] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [createOpen, setCreateOpen] = useState(false)
  const [newName, setNewName] = useState('')
  const [newTitle, setNewTitle] = useState('')
  const [creating, setCreating] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<FormListItem | null>(null)
  const [shareTarget, setShareTarget] = useState<FormListItem | null>(null)
  const [shareList, setShareList] = useState<{ id: number; token_prefix: string; expires_at: string | null; view_count: number }[]>([])
  const [shareLoading, setShareLoading] = useState(false)
  const debounceRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const [kwDraft, setKwDraft] = useState('')

  // ── Template picker state ──
  const [templateOpen, setTemplateOpen] = useState(false)
  const [templates, setTemplates] = useState<FormTemplateItem[]>([])
  const [templateCat, setTemplateCat] = useState('')
  const [templateLoading, setTemplateLoading] = useState(false)
  const [applyTarget, setApplyTarget] = useState<FormTemplateItem | null>(null)
  const [applyName, setApplyName] = useState('')
  const [applyTitle, setApplyTitle] = useState('')
  const [applying, setApplying] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const res = await formsApi.list({
        status: statusFilter || undefined,
        q: keyword || undefined,
        page,
        page_size: PAGE_SIZE,
      })
      setItems(res.items)
      setTotal(res.total)
    } catch (e: any) {
      setError(e?.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [statusFilter, keyword, page])

  useEffect(() => { load() }, [load])

  // debounce keyword
  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => {
      setKeyword(kwDraft)
      setPage(1)
    }, 300)
    return () => { if (debounceRef.current) clearTimeout(debounceRef.current) }
  }, [kwDraft])

  const handleCreate = async () => {
    if (!newName.trim() || !newTitle.trim()) {
      toast.error('请填写表单名称和标题')
      return
    }
    setCreating(true)
    try {
      const res = await formsApi.create({
        name: newName.trim(),
        title: newTitle.trim(),
        definition: { fields: [], layout: {} },
      })
      toast.success('表单已创建')
      setCreateOpen(false)
      setNewName('')
      setNewTitle('')
      navigate(`/forms/${res.id}/edit`)
    } catch (e: any) {
      toast.error(e?.message || '创建失败')
    } finally {
      setCreating(false)
    }
  }

  const handlePublish = async (item: FormListItem) => {
    try {
      await formsApi.publish(item.id)
      toast.success('表单已发布')
      load()
    } catch (e: any) {
      toast.error(e?.message || '发布失败')
    }
  }

  const handleClose = async (item: FormListItem) => {
    try {
      await formsApi.close(item.id)
      toast.success('表单已关闭')
      load()
    } catch (e: any) {
      toast.error(e?.message || '关闭失败')
    }
  }

  const handleReopen = async (item: FormListItem) => {
    try {
      await formsApi.reopen(item.id)
      toast.success('表单已重新打开')
      load()
    } catch (e: any) {
      toast.error(e?.message || '重新打开失败')
    }
  }

  const handleDelete = async () => {
    if (!deleteTarget) return
    try {
      await formsApi.delete(deleteTarget.id)
      toast.success('已删除')
      setDeleteTarget(null)
      load()
    } catch (e: any) {
      toast.error(e?.message || '删除失败')
    }
  }

  const handleShare = async (item: FormListItem) => {
    setShareTarget(item)
    setShareLoading(true)
    setShareList([])
    try {
      const res = await formsApi.listShares(item.id)
      setShareList(res.items || [])
    } catch {
      setShareList([])
    } finally {
      setShareLoading(false)
    }
  }

  const handleCreateShare = async () => {
    if (!shareTarget) return
    try {
      await formsApi.createShare(shareTarget.id)
      toast.success('分享链接已生成')
      const res = await formsApi.listShares(shareTarget.id)
      setShareList(res.items || [])
      load()
    } catch (e: any) {
      toast.error(e?.message || '生成分享失败')
    }
  }

  const handleRevokeShare = async (shareId: number) => {
    if (!shareTarget) return
    try {
      await formsApi.revokeShare(shareTarget.id, shareId)
      toast.success('分享已撤销')
      const res = await formsApi.listShares(shareTarget.id)
      setShareList(res.items || [])
      load()
    } catch (e: any) {
      toast.error(e?.message || '撤销失败')
    }
  }

  // ── Template handlers ──
  const loadTemplates = useCallback(async (cat: string) => {
    setTemplateLoading(true)
    try {
      const res = await formsApi.listTemplates({ category: cat || undefined })
      setTemplates(res)
    } catch {
      setTemplates([])
    } finally {
      setTemplateLoading(false)
    }
  }, [])

  const handleOpenTemplates = () => {
    setTemplateOpen(true)
    setTemplateCat('')
    loadTemplates('')
  }

  const handleTemplateClick = (tmpl: FormTemplateItem) => {
    setApplyTarget(tmpl)
    setApplyName('')
    setApplyTitle('')
  }

  const handleApplyTemplate = async () => {
    if (!applyTarget) return
    setApplying(true)
    try {
      const body: { name?: string; title?: string } = {}
      if (applyName.trim()) body.name = applyName.trim()
      if (applyTitle.trim()) body.title = applyTitle.trim()
      const res = await formsApi.applyTemplate(applyTarget.id, body)
      toast.success('表单已从模板创建')
      setApplyTarget(null)
      setTemplateOpen(false)
      navigate(`/forms/${res.id}/edit`)
    } catch (e: any) {
      toast.error(e?.message || '创建失败')
    } finally {
      setApplying(false)
    }
  }

  const totalPages = Math.ceil(total / PAGE_SIZE)

  return (
    <div className="flex h-full flex-col gap-4 p-5">
      {/* 顶栏：标题 + 新建按钮 */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-[15px] font-semibold text-[var(--text)]">表单管理</h1>
          <p className="mt-0.5 text-[12px] text-[var(--text-3)]">创建和管理数据收集表单</p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={handleOpenTemplates}
            className="btn btn-ghost text-[12px]"
          >
            从模板新建
          </button>
          <button
            onClick={() => setCreateOpen(true)}
            className="btn btn-primary"
          >
            + 新建表单
          </button>
        </div>
      </div>

      {/* 状态筛选 + 搜索 */}
      <div className="flex items-center gap-3">
        <div className="flex gap-1 rounded-lg bg-[var(--bg2)] p-0.5">
          {STATUS_TABS.map((t) => (
            <button
              key={t.key}
              onClick={() => { setStatusFilter(t.key); setPage(1) }}
              className={`rounded-md px-3 py-1 text-[12px] font-medium transition-colors ${
                statusFilter === t.key
                  ? 'bg-[var(--accent)] text-white'
                  : 'text-[var(--text-2)] hover:text-[var(--text)]'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
        <input
          type="text"
          placeholder="搜索表单名称..."
          value={kwDraft}
          onChange={(e) => setKwDraft(e.target.value)}
          className="input h-8 w-60 text-[12px]"
        />
      </div>

      {/* 错误态 */}
      {error && (
        <div className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-[13px] text-red-400">
          {error}
          <button onClick={load} className="ml-2 underline hover:no-underline">重试</button>
        </div>
      )}

      {/* 加载态 */}
      {loading && items.length === 0 && (
        <div className="flex flex-1 items-center justify-center">
          <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
        </div>
      )}

      {/* 空态 */}
      {!loading && !error && items.length === 0 && (
        <EmptyState
          title="还没有表单"
          description="创建第一个表单来收集数据"
          action={
            <div className="flex gap-2">
              <button onClick={handleOpenTemplates} className="btn btn-ghost text-[12px]">
                从模板新建
              </button>
              <button onClick={() => setCreateOpen(true)} className="btn btn-primary text-[12px]">
                + 新建表单
              </button>
            </div>
          }
        />
      )}

      {/* 列表 */}
      {!loading && items.length > 0 && (
        <div className="flex flex-1 flex-col gap-3">
          <div className="flex flex-col gap-2">
            {items.map((item) => (
              <div
                key={item.id}
                className="group flex items-center gap-4 rounded-xl border border-[var(--border)] bg-[var(--bg-card)] px-4 py-3 transition-colors hover:border-[var(--accent)]/30"
              >
                {/* 名称 */}
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[13px] font-medium text-[var(--text)]">{item.title || item.name}</div>
                  <div className="mt-0.5 truncate text-[11px] text-[var(--text-3)]">{item.name}</div>
                </div>

                {/* 状态 */}
                <div className="w-16 text-center">
                  <StatusBadge status={item.status} />
                </div>

                {/* 回复数 */}
                <div className="w-16 text-center">
                  <span className="text-[12px] text-[var(--text-2)]">{item.response_count}</span>
                  <span className="ml-0.5 text-[11px] text-[var(--text-3)]">回复</span>
                </div>

                {/* 创建时间 */}
                <div className="w-36 text-right text-[11px] text-[var(--text-3)]">
                  {fmtTime(item.created_at)}
                </div>

                {/* 操作 */}
                <div className="w-8">
                  <Menu
                    items={[
                      { key: 'edit', label: '编辑', onClick: () => navigate(`/forms/${item.id}/edit`) },
                      ...(item.status === 'draft' ? [{ key: 'publish', label: '发布', onClick: () => handlePublish(item) }] : []),
                      ...(item.status === 'published' ? [{ key: 'close', label: '关闭', onClick: () => handleClose(item) }] : []),
                      ...(item.status === 'closed' ? [{ key: 'reopen', label: '重新打开', onClick: () => handleReopen(item) }] : []),
                      { key: 'share', label: '分享', onClick: () => handleShare(item) },
                      { key: 'responses', label: '查看回复', onClick: () => navigate(`/forms/${item.id}/responses`) },
                      { key: 'delete', label: '删除', onClick: () => setDeleteTarget(item), danger: true },
                    ]}
                  />
                </div>
              </div>
            ))}
          </div>

          {/* 分页 */}
          {totalPages > 1 && (
            <div className="flex items-center justify-center gap-2 pt-2">
              <button
                disabled={page <= 1}
                onClick={() => setPage((p) => p - 1)}
                className="btn btn-ghost h-7 px-3 text-[12px] disabled:opacity-40"
              >
                上一页
              </button>
              <span className="text-[12px] text-[var(--text-3)]">
                {page} / {totalPages}（共 {total} 条）
              </span>
              <button
                disabled={page >= totalPages}
                onClick={() => setPage((p) => p + 1)}
                className="btn btn-ghost h-7 px-3 text-[12px] disabled:opacity-40"
              >
                下一页
              </button>
            </div>
          )}
        </div>
      )}

      {/* 新建表单弹窗 */}
      {createOpen && (
        <Modal title="新建表单" onClose={() => setCreateOpen(false)}>
          <div className="flex flex-col gap-4 p-5">
            <div>
              <label className="mb-1 block text-[12px] text-[var(--text-2)]">表单标识（英文，唯一）</label>
              <input
                type="text"
                placeholder="如 feedback_v1"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                className="input w-full text-[13px]"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] text-[var(--text-2)]">表单标题（展示给用户）</label>
              <input
                type="text"
                placeholder="如 用户反馈收集"
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
                className="input w-full text-[13px]"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button onClick={() => setCreateOpen(false)} className="btn btn-ghost text-[12px]">
                取消
              </button>
              <button onClick={handleCreate} disabled={creating} className="btn btn-primary text-[12px]">
                {creating ? '创建中...' : '创建'}
              </button>
            </div>
          </div>
        </Modal>
      )}

      {/* 删除确认 */}
      {deleteTarget && (
        <ConfirmDialog
          title="删除表单"
          message={`确定要删除表单「${deleteTarget.title || deleteTarget.name}」吗？此操作不可撤销。`}
          onConfirm={handleDelete}
          onClose={() => setDeleteTarget(null)}
          danger
        />
      )}

      {/* 分享管理弹窗 */}
      {shareTarget && (
        <Modal title={`分享管理 — ${shareTarget.title || shareTarget.name}`} onClose={() => setShareTarget(null)}>
          <div className="flex flex-col gap-3 p-5">
            <button onClick={handleCreateShare} className="btn btn-primary self-start text-[12px]">
              + 生成分享链接
            </button>
            {shareLoading ? (
              <div className="flex justify-center py-4">
                <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
              </div>
            ) : shareList.length === 0 ? (
              <p className="py-2 text-center text-[12px] text-[var(--text-3)]">暂无分享链接</p>
            ) : (
              <div className="flex flex-col gap-2">
                {shareList.map((s) => (
                  <div key={s.id} className="flex items-center justify-between rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2">
                    <div>
                      <span className="font-mono text-[12px] text-[var(--text)]">{s.token_prefix}...</span>
                      <span className="ml-2 text-[11px] text-[var(--text-3)]">浏览 {s.view_count} 次</span>
                    </div>
                    <button onClick={() => handleRevokeShare(s.id)} className="text-[11px] text-red-400 hover:text-red-300">
                      撤销
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </Modal>
      )}

      {/* 模板选择器弹窗 */}
      {templateOpen && !applyTarget && (
        <Modal title="从模板新建表单" onClose={() => setTemplateOpen(false)}>
          <div className="flex flex-col gap-4 p-5">
            {/* 分类筛选 */}
            <div className="flex gap-1 rounded-lg bg-[var(--bg2)] p-0.5">
              {TEMPLATE_CATEGORY_TABS.map((t) => (
                <button
                  key={t.key}
                  onClick={() => { setTemplateCat(t.key); loadTemplates(t.key) }}
                  className={`rounded-md px-3 py-1 text-[12px] font-medium transition-colors ${
                    templateCat === t.key
                      ? 'bg-[var(--accent)] text-white'
                      : 'text-[var(--text-2)] hover:text-[var(--text)]'
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>

            {/* 模板卡片网格 */}
            {templateLoading ? (
              <div className="flex justify-center py-8">
                <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
              </div>
            ) : templates.length === 0 ? (
              <p className="py-4 text-center text-[12px] text-[var(--text-3)]">暂无模板</p>
            ) : (
              <div className="grid grid-cols-2 gap-3 max-h-[400px] overflow-y-auto">
                {templates.map((tmpl) => (
                  <button
                    key={tmpl.id}
                    onClick={() => handleTemplateClick(tmpl)}
                    className="flex flex-col gap-2 rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4 text-left transition-colors hover:border-[var(--accent)]/50 hover:bg-[var(--accent)]/5"
                  >
                    <div className="flex items-center gap-2">
                      <span className="text-[18px]">{tmpl.icon}</span>
                      <span className="text-[13px] font-medium text-[var(--text)] truncate">{tmpl.name}</span>
                    </div>
                    <p className="text-[11px] text-[var(--text-3)] line-clamp-2">{tmpl.description}</p>
                    <div className="text-[11px] text-[var(--text-3)]">
                      {tmpl.field_count} 个字段
                      {tmpl.is_system && <span className="ml-2 text-[var(--accent)]">系统</span>}
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>
        </Modal>
      )}

      {/* 从模板创建确认弹窗 */}
      {applyTarget && (
        <Modal title={`从「${applyTarget.name}」创建表单`} onClose={() => setApplyTarget(null)}>
          <div className="flex flex-col gap-4 p-5">
            <div className="flex items-center gap-2 rounded-lg bg-[var(--bg2)] p-3">
              <span className="text-[20px]">{applyTarget.icon}</span>
              <div>
                <div className="text-[13px] font-medium text-[var(--text)]">{applyTarget.name}</div>
                <div className="text-[11px] text-[var(--text-3)]">{applyTarget.description} · {applyTarget.field_count} 个字段</div>
              </div>
            </div>
            <div>
              <label className="mb-1 block text-[12px] text-[var(--text-2)]">表单标识（留空使用模板名）</label>
              <input
                type="text"
                placeholder={applyTarget.name}
                value={applyName}
                onChange={(e) => setApplyName(e.target.value)}
                className="input w-full text-[13px]"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] text-[var(--text-2)]">表单标题（留空使用模板名）</label>
              <input
                type="text"
                placeholder={applyTarget.name}
                value={applyTitle}
                onChange={(e) => setApplyTitle(e.target.value)}
                className="input w-full text-[13px]"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button onClick={() => setApplyTarget(null)} className="btn btn-ghost text-[12px]">
                取消
              </button>
              <button onClick={handleApplyTemplate} disabled={applying} className="btn btn-primary text-[12px]">
                {applying ? '创建中...' : '创建表单'}
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  )
}
