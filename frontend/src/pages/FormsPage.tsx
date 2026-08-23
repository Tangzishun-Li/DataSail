import { useEffect, useCallback, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { formsApi, formTemplatesApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import { ConfirmDialog, Menu, Modal } from '../components/ui'
import { ActionSheet, type Action } from '../components/ActionSheet'
import { CardGrid } from '../components/CardGrid'
import { MobilePageHeader } from '../components/MobilePageHeader'
import { useIsMobile } from '../lib/mobile'
import { toast } from '../lib/toast'
import { fmtTime } from '../lib/time'
import {
  getFormResponseNotifyEnabled,
  setFormResponseNotifyEnabled,
  formNotifyPermission,
  requestFormNotifyPermission,
  type SystemNotifyPermissionLike,
} from '../lib/notify'
import type { FormListItem, FormTemplateItem, FormTrashItem } from '../types'

/* ── P7-5 同步状态指示 ── */

function SyncStatusIcon({ formId }: { formId: number }) {
  const [status, setStatus] = useState<'unknown' | 'configured' | 'success' | 'failed'>('unknown')

  const loadStatus = useCallback(async () => {
    try {
      const cfg = await formsApi.getSyncConfig(formId)
      if (!cfg || !cfg.enabled) {
        setStatus('unknown')
        return
      }
      if (cfg.last_sync_status === 'success') setStatus('success')
      else if (cfg.last_sync_status === 'failed') setStatus('failed')
      else setStatus('configured')
    } catch {
      setStatus('unknown')
    }
  }, [formId])

  useEffect(() => { loadStatus() }, [loadStatus])

  if (status === 'unknown') return null
  const map: Record<string, { color: string; label: string }> = {
    configured: { color: 'text-[#9ca3af]', label: '已配置同步' },
    success: { color: 'text-emerald-400', label: '同步正常' },
    failed: { color: 'text-red-400', label: '同步失败' },
  }
  const s = map[status]
  return (
    <span title={s.label}>
      <svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.2" className={s.color}>
        <circle cx="7" cy="7" r="5" />
        <path d="M7 4v3l2 2" />
      </svg>
    </span>
  )
}

const PAGE_SIZE = 20

/* ── P8-3 新回复浏览器通知开关 ── */

const PERM_HINTS: Record<string, string> = {
  granted: '已允许系统通知',
  denied: '浏览器已禁止本站通知（需到浏览器站点设置恢复）',
  default: '点击开关后在浏览器弹窗中允许',
  unsupported: '当前浏览器不支持通知',
}

/** 新回复浏览器通知开关 + 权限状态展示。权限请求只在用户点击开启时发起（绝不自动弹）。 */
function FormNotifyToggle() {
  const [enabled, setEnabled] = useState(() => getFormResponseNotifyEnabled())
  const [permission, setPermission] = useState<SystemNotifyPermissionLike | null>(null)

  useEffect(() => {
    let alive = true
    formNotifyPermission().then((p) => {
      if (alive) setPermission(p)
    })
    return () => {
      alive = false
    }
  }, [])

  const onToggle = async () => {
    const next = !enabled
    if (next) {
      // 仅在用户点击「开启」时请求权限；拒绝/不支持则开关不亮，提示原因
      const p = await requestFormNotifyPermission()
      setPermission(p)
      if (p !== 'granted') {
        toast.error(PERM_HINTS[p] ?? '无法开启通知')
        return
      }
    }
    setFormResponseNotifyEnabled(next)
    setEnabled(next)
    if (next) toast.success('新回复通知已开启（页面或后台标签页存活期间生效）')
  }

  return (
    <button
      onClick={onToggle}
      title={`表单收到新回复时弹浏览器通知（页面存活期间，含后台标签页）。${permission ? PERM_HINTS[permission] ?? '' : ''}`}
      className={`btn text-[12px] ${enabled ? 'btn-primary' : 'btn-ghost'}`}
    >
      <svg width="13" height="13" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.2">
        <path d="M7 1.5a3.5 3.5 0 0 0-3.5 3.5v2.2c0 .9-.35 1.76-.97 2.4L1.8 10.4h10.4l-.73-.8a3.4 3.4 0 0 1-.97-2.4V5A3.5 3.5 0 0 0 7 1.5Z" />
        <path d="M5.6 12.2a1.5 1.5 0 0 0 2.8 0" />
      </svg>
      新回复通知{enabled ? '：开' : ''}
      {permission === 'denied' && <span className="text-[10px] opacity-70">（被拒）</span>}
      {permission === 'unsupported' && <span className="text-[10px] opacity-70">（不支持）</span>}
    </button>
  )
}

const STATUS_TABS = [
  { key: '', label: '全部' },
  { key: 'draft', label: '草稿' },
  { key: 'published', label: '已发布' },
  { key: 'closed', label: '已关闭' },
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
  // M5：手机形态开关（<768px 卡片网格 + ActionSheet；≥768px 桌面渲染路径零改动）
  const isMobile = useIsMobile()
  const [sheetItem, setSheetItem] = useState<FormListItem | null>(null)
  const [tab, setTab] = useState<'forms' | 'templates' | 'trash'>('forms')

  // ── Forms tab state ──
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
  // P11-2 表单克隆
  const [cloneTarget, setCloneTarget] = useState<FormListItem | null>(null)
  const [cloneName, setCloneName] = useState('')
  const [cloning, setCloning] = useState(false)
  const [shareTarget, setShareTarget] = useState<FormListItem | null>(null)
  const [shareList, setShareList] = useState<{ id: number; token_prefix: string; expires_at: string | null; view_count: number }[]>([])
  const [shareLoading, setShareLoading] = useState(false)
  const debounceRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const [kwDraft, setKwDraft] = useState('')

  // ── Templates tab state ──
  const [templates, setTemplates] = useState<FormTemplateItem[]>([])
  const [tplLoading, setTplLoading] = useState(false)
  const [tplCategoryFilter, setTplCategoryFilter] = useState('') // ''=all, 'system', 'custom'
  const [deleteTplTarget, setDeleteTplTarget] = useState<FormTemplateItem | null>(null)
  const [applyTarget, setApplyTarget] = useState<FormTemplateItem | null>(null)
  const [applyName, setApplyName] = useState('')
  const [applyTitle, setApplyTitle] = useState('')
  const [applyLoading, setApplyLoading] = useState(false)

  // ── Trash tab state ──
  const [trashItems, setTrashItems] = useState<FormTrashItem[]>([])
  const [trashLoading, setTrashLoading] = useState(false)
  const [trashError, setTrashError] = useState('')
  const [purgeTarget, setPurgeTarget] = useState<FormTrashItem | null>(null)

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

  const loadTemplates = useCallback(async () => {
    setTplLoading(true)
    try {
      const res = await formTemplatesApi.list({
        category: tplCategoryFilter || undefined,
      })
      setTemplates(res.items)
    } catch (e: any) {
      toast.error(e?.message || '加载模板失败')
    } finally {
      setTplLoading(false)
    }
  }, [tplCategoryFilter])

  useEffect(() => {
    if (tab === 'templates') loadTemplates()
  }, [tab, loadTemplates])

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

  // ── P11-2 表单克隆 ──
  const openCloneDialog = (item: FormListItem) => {
    setCloneTarget(item)
    setCloneName(`${item.name} 的副本`)
  }

  const handleClone = async () => {
    if (!cloneTarget) return
    setCloning(true)
    try {
      const res = await formsApi.clone(cloneTarget.id, { name: cloneName.trim() || undefined })
      toast.success(`已克隆为「${res.title}」（草稿）`)
      setCloneTarget(null)
      setCloneName('')
      load()
    } catch (e: any) {
      toast.error(e?.message || '克隆失败')
    } finally {
      setCloning(false)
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
  const handleDeleteTemplate = async () => {
    if (!deleteTplTarget) return
    try {
      await formTemplatesApi.delete(deleteTplTarget.id)
      toast.success('模板已删除')
      setDeleteTplTarget(null)
      loadTemplates()
    } catch (e: any) {
      toast.error(e?.message || '删除失败')
    }
  }

  const handleApplyTemplate = async () => {
    if (!applyTarget || !applyName.trim() || !applyTitle.trim()) return
    setApplyLoading(true)
    try {
      const res = await formTemplatesApi.apply(applyTarget.id, {
        name: applyName.trim(),
        title: applyTitle.trim(),
      })
      toast.success('已从模板创建表单')
      setApplyTarget(null)
      setApplyName('')
      setApplyTitle('')
      navigate(`/forms/${res.id}/edit`)
    } catch (e: any) {
      toast.error(e?.message || '创建失败')
    } finally {
      setApplyLoading(false)
    }
  }

  const handlePublishToggle = async (tpl: FormTemplateItem) => {
    try {
      if (tpl.is_public) {
        await formTemplatesApi.unpublish(tpl.id)
        toast.success('已下架')
      } else {
        await formTemplatesApi.publish(tpl.id)
        toast.success('已发布到模板市场')
      }
      loadTemplates()
    } catch (e: any) {
      toast.error(e?.message || '操作失败')
    }
  }

  const openApplyDialog = (tpl: FormTemplateItem) => {
    setApplyTarget(tpl)
    setApplyName(`${tpl.name.replace(/\s+/g, '_').toLowerCase()}_v1`)
    setApplyTitle(tpl.name)
  }

  // ── Trash handlers ──
  const loadTrash = useCallback(async () => {
    setTrashLoading(true)
    setTrashError('')
    try {
      const res = await formsApi.trashList()
      setTrashItems(res.items)
    } catch (e: any) {
      setTrashError(e?.message || '加载回收站失败')
    } finally {
      setTrashLoading(false)
    }
  }, [])

  useEffect(() => {
    if (tab === 'trash') loadTrash()
  }, [tab, loadTrash])

  const handleRestore = async (item: FormTrashItem) => {
    try {
      const res = await formsApi.trashRestore(item.id)
      toast.success(res.name_renamed ? `已恢复为「${res.name}」` : '已恢复')
      loadTrash()
    } catch (e: any) {
      toast.error(e?.message || '恢复失败')
    }
  }

  const handlePurge = async () => {
    if (!purgeTarget) return
    try {
      await formsApi.trashPurge(purgeTarget.id)
      toast.success('已彻底删除')
      setPurgeTarget(null)
      loadTrash()
    } catch (e: any) {
      toast.error(e?.message || '删除失败')
    }
  }

  const totalPages = Math.ceil(total / PAGE_SIZE)

  return (
    <div className={`flex h-full flex-col gap-4 max-md:gap-3 ${isMobile ? 'max-md:p-0' : 'p-5'}`}>
      {/* 手机页头（仅 <768px 挂载；桌面 DOM 零新增） */}
      {isMobile && (
        <MobilePageHeader
          title={tab === 'forms' ? '表单管理' : tab === 'templates' ? '我的模板' : '回收站'}
          subtitle="创建和管理数据收集表单"
          actions={
            tab === 'forms' ? (
              <button onClick={() => setCreateOpen(true)} className="btn btn-primary text-[13px]">
                + 新建
              </button>
            ) : undefined
          }
        />
      )}
      {/* 顶栏：标题 + Tab + 新建按钮（桌面原样；手机隐藏标题行，Tab 下移） */}
      <div className="flex items-center justify-between max-md:flex-col max-md:items-stretch max-md:gap-2.5 max-md:px-3 max-md:pt-1">
        <div className="flex items-center gap-4">
          {!isMobile && (
            <div>
              <h1 className="text-[15px] font-semibold text-[var(--text)]">表单管理</h1>
              <p className="mt-0.5 text-[12px] text-[var(--text-3)]">创建和管理数据收集表单</p>
            </div>
          )}
          {/* Tab 切换 */}
          <div className="flex gap-1 rounded-lg bg-[var(--bg2)] p-0.5">
            {[
              { key: 'forms' as const, label: '表单' },
              { key: 'templates' as const, label: '我的模板' },
              { key: 'trash' as const, label: '回收站' },
            ].map((t) => (
              <button
                key={t.key}
                onClick={() => setTab(t.key)}
                className={`rounded-md px-3 py-1 text-[12px] font-medium transition-colors ${
                  tab === t.key
                    ? 'bg-[var(--accent)] text-white'
                    : 'text-[var(--text-2)] hover:text-[var(--text)]'
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>
        <div className="flex items-center gap-2">
          {tab === 'forms' && !isMobile && (
            <>
              <FormNotifyToggle />
              <button
                onClick={() => { setTab('templates') }}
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
            </>
          )}
        </div>
      </div>

      {/* ═══ 表单 Tab ═══ */}
      {tab === 'forms' && (
        <>
          {/* 状态筛选 + 搜索（手机：筛选横滚 + 搜索全宽两行） */}
          <div className="flex items-center gap-3 max-md:flex-col max-md:items-stretch max-md:gap-2 max-md:px-3">
            <div className="flex gap-1 rounded-lg bg-[var(--bg2)] p-0.5 max-md:overflow-x-auto">
              {STATUS_TABS.map((t) => (
                <button
                  key={t.key}
                  onClick={() => { setStatusFilter(t.key); setPage(1) }}
                  className={`rounded-md px-3 py-1 text-[12px] font-medium whitespace-nowrap transition-colors ${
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
              className="input h-8 w-60 text-[12px] max-md:h-10 max-md:w-full max-md:text-[16px]"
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
                <button onClick={() => setCreateOpen(true)} className="btn btn-primary text-[12px]">
                  + 新建表单
                </button>
              }
            />
          )}

          {/* 列表（桌面行卡原样；手机 = 表单卡网格 + 点卡 ActionSheet） */}
          {!loading && items.length > 0 && (
            isMobile ? (
              <div className="flex flex-1 flex-col gap-3 max-md:px-3">
                <CardGrid>
                  {items.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => setSheetItem(item)}
                      className="flex min-h-[88px] flex-col rounded-[14px] border border-[var(--border)] bg-[var(--bg-card)] p-3 text-left transition-colors active:border-[var(--accent)]/40"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <span className="min-w-0 truncate text-[13px] font-medium text-[var(--text)]">
                          {item.title || item.name}
                        </span>
                        <StatusBadge status={item.status} />
                      </div>
                      <span className="mt-1 truncate text-[11px] text-[var(--text-3)]">{item.name}</span>
                      <span className="mt-auto pt-2 text-[11px] text-[var(--text-3)]">
                        {item.response_count} 条回复 · {fmtTime(item.created_at)}
                      </span>
                    </button>
                  ))}
                </CardGrid>
                {totalPages > 1 && (
                  <div className="flex items-center justify-center gap-2 pb-2">
                    <button
                      disabled={page <= 1}
                      onClick={() => setPage((p) => p - 1)}
                      className="btn btn-ghost h-9 px-4 text-[13px] disabled:opacity-40"
                    >
                      上一页
                    </button>
                    <span className="text-[12px] text-[var(--text-3)]">
                      {page} / {totalPages}
                    </span>
                    <button
                      disabled={page >= totalPages}
                      onClick={() => setPage((p) => p + 1)}
                      className="btn btn-ghost h-9 px-4 text-[13px] disabled:opacity-40"
                    >
                      下一页
                    </button>
                  </div>
                )}
              </div>
            ) : (
            <div className="flex flex-1 flex-col gap-3">
              <div className="flex flex-col gap-2">
                {items.map((item) => (
                  <div
                    key={item.id}
                    className="group flex items-center gap-4 rounded-xl border border-[var(--border)] bg-[var(--bg-card)] px-4 py-3 transition-colors hover:border-[var(--accent)]/30 max-md:flex-wrap"
                  >
                    {/* 名称 */}
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[13px] font-medium text-[var(--text)]">{item.title || item.name}</div>
                      <div className="mt-0.5 truncate text-[11px] text-[var(--text-3)]">{item.name}</div>
                    </div>

                    {/* 状态 */}
                    <div className="flex w-20 items-center justify-center gap-1.5">
                      <StatusBadge status={item.status} />
                      <SyncStatusIcon formId={item.id} />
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
                          { key: 'clone', label: '克隆', onClick: () => openCloneDialog(item) },
                          { key: 'responses', label: '查看回复', onClick: () => navigate(`/forms/${item.id}/responses`) },
                          { key: 'analytics', label: '分析', onClick: () => navigate(`/forms/${item.id}/analytics`) },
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
            )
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
              message={`确定要删除表单「${deleteTarget.title || deleteTarget.name}」吗？移入回收站，30 天后自动清除。`}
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

          {/* P11-2 克隆表单弹窗 */}
          {cloneTarget && (
            <Modal title={`克隆表单 — ${cloneTarget.title || cloneTarget.name}`} onClose={() => setCloneTarget(null)}>
              <div className="flex flex-col gap-4 p-5">
                <div>
                  <label className="mb-1 block text-[12px] text-[var(--text-2)]">新表单标识（英文，唯一）</label>
                  <input
                    type="text"
                    placeholder={`${cloneTarget.name} 的副本`}
                    value={cloneName}
                    onChange={(e) => setCloneName(e.target.value)}
                    className="input w-full text-[13px]"
                  />
                  <p className="mt-1 text-[11px] text-[var(--text-3)]">
                    将深拷贝字段定义与设置，生成一份草稿副本；回复与分享链接不会被复制。
                  </p>
                </div>
                <div className="flex justify-end gap-2">
                  <button onClick={() => setCloneTarget(null)} className="btn btn-ghost text-[12px]">
                    取消
                  </button>
                  <button onClick={handleClone} disabled={cloning} className="btn btn-primary text-[12px]">
                    {cloning ? '克隆中...' : '克隆'}
                  </button>
                </div>
              </div>
            </Modal>
          )}

          {/* 手机：表单卡操作菜单（编辑/发布/关闭/重开/分享/克隆/回复/分析/删除） */}
          {isMobile && sheetItem && (
            <ActionSheet
              open
              title={sheetItem.title || sheetItem.name}
              onClose={() => setSheetItem(null)}
              actions={
                [
                  { label: '编辑', onSelect: () => navigate(`/forms/${sheetItem.id}/edit`) },
                  sheetItem.status === 'draft' ? { label: '发布', onSelect: () => handlePublish(sheetItem) } : null,
                  sheetItem.status === 'published' ? { label: '关闭收集', onSelect: () => handleClose(sheetItem) } : null,
                  sheetItem.status === 'closed' ? { label: '重新打开', onSelect: () => handleReopen(sheetItem) } : null,
                  { label: '查看回复', onSelect: () => navigate(`/forms/${sheetItem.id}/responses`) },
                  { label: '分析', onSelect: () => navigate(`/forms/${sheetItem.id}/analytics`) },
                  { label: '分享管理', onSelect: () => handleShare(sheetItem) },
                  { label: '克隆', onSelect: () => openCloneDialog(sheetItem) },
                  {
                    label: '删除',
                    danger: true,
                    onSelect: () => setDeleteTarget(sheetItem),
                  },
                ].filter((a): a is Action => a !== null)
              }
            />
          )}
        </>
      )}

      {/* ═══ 模板 Tab ═══ */}
      {tab === 'templates' && (
        <>
          {/* 分类筛选 + 模板市场入口（手机换行堆叠） */}
          <div className="flex items-center justify-between max-md:flex-col max-md:items-stretch max-md:gap-2 max-md:px-3">
            <div className="flex gap-1 rounded-lg bg-[var(--bg2)] p-0.5">
              {[
                { key: '', label: '全部' },
                { key: 'system', label: '系统模板' },
                { key: 'custom', label: '我的模板' },
              ].map((t) => (
                <button
                  key={t.key}
                  onClick={() => setTplCategoryFilter(t.key)}
                  className={`rounded-md px-3 py-1 text-[12px] font-medium whitespace-nowrap transition-colors ${
                    tplCategoryFilter === t.key
                      ? 'bg-[var(--accent)] text-white'
                      : 'text-[var(--text-2)] hover:text-[var(--text)]'
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>
            <button
              onClick={() => navigate('/templates-market')}
              className="btn btn-ghost text-[12px]"
            >
              🏪 模板市场
            </button>
          </div>

          {/* 加载态 */}
          {tplLoading && templates.length === 0 && (
            <div className="flex flex-1 items-center justify-center">
              <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
            </div>
          )}

          {/* 空态 */}
          {!tplLoading && templates.length === 0 && (
            <EmptyState
              title="还没有模板"
              description="在表单编辑器中将当前表单保存为模板"
            />
          )}

          {/* 模板卡片列表 */}
          {!tplLoading && templates.length > 0 && (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {templates.map((tpl) => (
                <div
                  key={tpl.id}
                  className="flex flex-col rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4 transition-colors hover:border-[var(--accent)]/30"
                >
                  <div className="mb-2 flex items-center gap-2">
                    <span className="text-[18px]">{tpl.icon}</span>
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[13px] font-medium text-[var(--text)]">{tpl.name}</div>
                      <div className="truncate text-[11px] text-[var(--text-3)]">{tpl.description || '暂无描述'}</div>
                    </div>
                    {tpl.is_system && (
                      <span className="shrink-0 rounded bg-[var(--accent-soft)] px-1.5 py-0.5 text-[9px] font-medium text-[var(--accent)]">
                        系统
                      </span>
                    )}
                  </div>

                  <div className="mb-3 text-[11px] text-[var(--text-3)]">
                    {tpl.field_count} 个字段
                  </div>

                  <div className="mt-auto flex items-center gap-2">
                    <button
                      onClick={() => openApplyDialog(tpl)}
                      className="btn btn-primary h-7 flex-1 text-[12px]"
                    >
                      使用此模板
                    </button>
                    {!tpl.is_system && tpl.category === 'custom' && (
                      <button
                        onClick={() => handlePublishToggle(tpl)}
                        className={`btn h-7 flex-1 text-[12px] ${
                          tpl.is_public
                            ? 'btn-ghost text-amber-400'
                            : 'btn-ghost text-emerald-400'
                        }`}
                        title={tpl.is_public ? '从市场下架' : '发布到模板市场'}
                      >
                        {tpl.is_public ? '下架' : '发布'}
                      </button>
                    )}
                    {!tpl.is_system && (
                      <button
                        onClick={() => setDeleteTplTarget(tpl)}
                        className="flex h-7 w-7 shrink-0 items-center justify-center rounded text-[var(--text-3)] hover:bg-red-500/10 hover:text-red-400"
                        title="删除模板"
                      >
                        <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
                          <path d="M2.5 3.5h7M4.5 3.5V2.5a1 1 0 0 1 1-1h1a1 1 0 0 1 1 1v1M5 5.5v3M7 5.5v3M3.5 3.5l.5 6.5a1 1 0 0 0 1 1h2a1 1 0 0 0 1-1l.5-6.5" />
                        </svg>
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* 删除模板确认 */}
          {deleteTplTarget && (
            <ConfirmDialog
              title="删除模板"
              message={`确定要删除模板「${deleteTplTarget.name}」吗？此操作不可撤销。`}
              onConfirm={handleDeleteTemplate}
              onClose={() => setDeleteTplTarget(null)}
              danger
            />
          )}

          {/* 使用模板弹窗 */}
          {applyTarget && (
            <Modal title={`使用模板 — ${applyTarget.name}`} onClose={() => setApplyTarget(null)}>
              <div className="flex flex-col gap-4 p-5">
                <div>
                  <label className="mb-1 block text-[12px] text-[var(--text-2)]">表单标识（英文，唯一）</label>
                  <input
                    type="text"
                    value={applyName}
                    onChange={(e) => setApplyName(e.target.value)}
                    className="input w-full text-[13px]"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[12px] text-[var(--text-2)]">表单标题</label>
                  <input
                    type="text"
                    value={applyTitle}
                    onChange={(e) => setApplyTitle(e.target.value)}
                    className="input w-full text-[13px]"
                  />
                </div>
                <div className="flex justify-end gap-2">
                  <button onClick={() => setApplyTarget(null)} className="btn btn-ghost text-[12px]">
                    取消
                  </button>
                  <button onClick={handleApplyTemplate} disabled={applyLoading} className="btn btn-primary text-[12px]">
                    {applyLoading ? '创建中...' : '创建表单'}
                  </button>
                </div>
              </div>
            </Modal>
          )}
        </>
      )}

      {/* ═══ 回收站 Tab ═══ */}
      {tab === 'trash' && (
        <>
          {trashError && (
            <div className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-[13px] text-red-400">
              {trashError}
              <button onClick={loadTrash} className="ml-2 underline hover:no-underline">重试</button>
            </div>
          )}

          {trashLoading && trashItems.length === 0 && (
            <div className="flex flex-1 items-center justify-center">
              <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
            </div>
          )}

          {!trashLoading && !trashError && trashItems.length === 0 && (
            <EmptyState
              title="回收站为空"
              description="删除的表单会进入回收站，30 天后自动清除"
            />
          )}

          {!trashLoading && trashItems.length > 0 && (
            <div className="flex flex-1 flex-col gap-3">
              <div className="flex flex-col gap-2">
                {trashItems.map((item) => (
                  <div
                    key={item.id}
                    className="group flex items-center gap-4 rounded-xl border border-[var(--border)] bg-[var(--bg-card)] px-4 py-3 transition-colors hover:border-[var(--accent)]/30 max-md:flex-wrap"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[13px] font-medium text-[var(--text)]">{item.title || item.name}</div>
                      <div className="mt-0.5 truncate text-[11px] text-[var(--text-3)]">{item.name}</div>
                    </div>

                    <div className="w-20 text-center">
                      <span className="text-[12px] text-[var(--text-2)]">{item.response_count}</span>
                      <span className="ml-0.5 text-[11px] text-[var(--text-3)]">回复</span>
                    </div>

                    <div className="w-36 text-right text-[11px] text-[var(--text-3)]">
                      {fmtTime(item.deleted_at)}
                    </div>

                    <div className="flex w-24 flex-col text-center max-md:mb-2 max-md:w-auto">
                      <span className={`inline-block rounded-full px-2 py-0.5 text-[11px] font-medium ${
                        item.days_left > 7 ? 'bg-emerald-900/50 text-emerald-400'
                        : item.days_left > 0 ? 'bg-amber-900/50 text-amber-400'
                        : 'bg-red-900/50 text-red-400'
                      }`}>
                        {item.days_left > 0 ? `${item.days_left} 天后清除` : '即将清除'}
                      </span>
                    </div>

                    <div className="flex gap-1 max-md:w-full max-md:justify-end">
                      <button
                        onClick={() => handleRestore(item)}
                        className="btn btn-ghost h-7 px-2 text-[11px] text-[var(--accent)] max-md:h-9 max-md:px-4 max-md:text-[13px]"
                      >
                        恢复
                      </button>
                      <button
                        onClick={() => setPurgeTarget(item)}
                        className="btn btn-ghost h-7 px-2 text-[11px] text-red-400 hover:text-red-300 max-md:h-9 max-md:px-4 max-md:text-[13px]"
                      >
                        彻底删除
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {purgeTarget && (
            <ConfirmDialog
              title="彻底删除表单"
              message={`确定要彻底删除表单「${purgeTarget.title || purgeTarget.name}」吗？此操作不可撤销，所有回复和分享将被永久删除。`}
              onConfirm={handlePurge}
              onClose={() => setPurgeTarget(null)}
              danger
            />
          )}
        </>
      )}
    </div>
  )
}
