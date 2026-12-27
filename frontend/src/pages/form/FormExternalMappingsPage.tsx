// 第三方表单 Webhook 接收 — 外部表单映射管理页（Run65 P7-2）。
// 路由：/forms/external-mappings
// 功能：映射列表（平台/外部表单ID/DataSail表单/状态）+ 新建/编辑弹窗（平台选择、
//       外部表单ID、字段映射 external → DataSail、验签密钥）+ Webhook URL 展示复制。
// 数据面：formWebhookApi（client.ts）→ /api/forms/webhook/mappings*
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { formWebhookApi, formsApi, getApiBase, type ExternalFormMappingItem } from '../../api/client'
import { Modal, ConfirmDialog } from '../../components/ui'
import { toast } from '../../lib/toast'

const PLATFORMS: { value: string; label: string; desc: string }[] = [
  { value: 'typeform', label: 'Typeform', desc: 'HMAC-SHA256 验签（X-Typeform-Signature）' },
  { value: 'jotform', label: 'JotForm', desc: '官方无签名；可选自定义验签' },
  { value: 'tally', label: 'Tally', desc: 'HMAC-SHA256 验签（Tally-Signature）' },
]

const PLATFORM_BADGE: Record<string, { label: string; cls: string }> = {
  typeform: { label: 'Typeform', cls: 'bg-blue-500/15 text-blue-400' },
  jotform: { label: 'JotForm', cls: 'bg-emerald-500/15 text-emerald-400' },
  tally: { label: 'Tally', cls: 'bg-amber-500/15 text-amber-400' },
}

interface FormOption {
  id: number
  name: string
  title: string
  fields: { id: string; label: string }[]
}

// 表单列表单页最多 100 条。分批保留映射需要的字段，避免较早创建的表单无法选中。
async function loadFormOptions(): Promise<FormOption[]> {
  const options = new Map<number, FormOption>()
  const size = 100
  let pages = 1
  for (let page = 1; page <= pages; page++) {
    const { items, total } = await formsApi.list({ page, page_size: size })
    if (page === 1) pages = Math.ceil(total / size)
    for (const f of items) {
      options.set(f.id, {
        id: f.id,
        name: f.name,
        title: f.title,
        fields: (f.definition?.fields || []).map((d: { id: string; label: string }) => ({ id: d.id, label: d.label })),
      })
    }
    if (items.length < size) break
  }
  return [...options.values()]
}

export default function FormExternalMappingsPage() {
  const navigate = useNavigate()
  const [items, setItems] = useState<ExternalFormMappingItem[]>([])
  const [forms, setForms] = useState<FormOption[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  // 编辑弹窗状态
  const [editorOpen, setEditorOpen] = useState(false)
  const [editing, setEditing] = useState<ExternalFormMappingItem | null>(null)
  const [platform, setPlatform] = useState('typeform')
  const [externalFormId, setExternalFormId] = useState('')
  const [formId, setFormId] = useState<number | ''>('')  // '' = 请选择
  const [fieldPairs, setFieldPairs] = useState<{ ext: string; internal: string }[]>([])
  const [secret, setSecret] = useState('')
  const [saving, setSaving] = useState(false)

  const [deleteTarget, setDeleteTarget] = useState<ExternalFormMappingItem | null>(null)
  const [copiedId, setCopiedId] = useState<number | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [mappings, formList] = await Promise.all([
        formWebhookApi.listMappings(),
        loadFormOptions(),
      ])
      setItems(mappings.items)
      setForms(formList)
    } catch (e: any) {
      setError(e?.message && !e.message.includes('[object Object]') ? e.message : '外部映射或表单列表加载失败，请稍后重试。')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const selectedForm = useMemo(() => forms.find((f) => f.id === formId) || null, [forms, formId])

  const openCreate = () => {
    setEditing(null)
    setPlatform('typeform')
    setExternalFormId('')
    setFormId('')
    setFieldPairs([])
    setSecret('')
    setEditorOpen(true)
  }

  const openEdit = (m: ExternalFormMappingItem) => {
    setEditing(m)
    setPlatform(m.platform)
    setExternalFormId(m.external_form_id)
    setFormId(m.form_id)
    setFieldPairs(
      Object.entries(m.field_mapping || {}).map(([ext, internal]) => ({ ext, internal })),
    )
    setSecret('') // 密钥不回显；留空 = 不修改
    setEditorOpen(true)
  }

  const handleSave = async () => {
    if (!externalFormId.trim()) {
      toast.error('请填写外部表单 ID')
      return
    }
    if (!formId) {
      toast.error('请选择 DataSail 表单')
      return
    }
    setSaving(true)
    try {
      const field_mapping: Record<string, string> = {}
      for (const p of fieldPairs) {
        if (p.ext.trim() && p.internal.trim()) field_mapping[p.ext.trim()] = p.internal.trim()
      }
      if (editing) {
        const patch: Record<string, unknown> = { field_mapping }
        if (secret.trim()) patch.signature_secret = secret.trim()
        await formWebhookApi.updateMapping(editing.id, patch)
        toast.success('映射已更新')
      } else {
        await formWebhookApi.createMapping({
          form_id: Number(formId),
          platform,
          external_form_id: externalFormId.trim(),
          field_mapping,
          signature_secret: secret.trim(),
        })
        toast.success('映射已创建')
      }
      setEditorOpen(false)
      await load()
    } catch (e: any) {
      toast.error(e?.message || '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async () => {
    if (!deleteTarget) return
    try {
      await formWebhookApi.deleteMapping(deleteTarget.id)
      toast.success('映射已删除')
      setDeleteTarget(null)
      await load()
    } catch (e: any) {
      toast.error(e?.message || '删除失败')
    }
  }

  const handleToggleActive = async (m: ExternalFormMappingItem) => {
    try {
      await formWebhookApi.updateMapping(m.id, { is_active: !m.is_active })
      await load()
    } catch (e: any) {
      toast.error(e?.message || '操作失败')
    }
  }

  const copyUrl = async (m: ExternalFormMappingItem) => {
    const url = `${getApiBase()}${m.webhook_url}`
    try {
      await navigator.clipboard.writeText(url)
      setCopiedId(m.id)
      window.setTimeout(() => setCopiedId(null), 1600)
      toast.success('Webhook URL 已复制')
    } catch {
      toast.error('复制失败，请手动复制')
    }
  }

  return (
    <div className="flex h-full flex-col">
      {/* 顶栏 */}
      <div className="ds-glass flex h-[44px] shrink-0 items-center gap-3 border-b border-[var(--border)] px-4">
        <button
          type="button"
          onClick={() => navigate('/forms')}
          className="flex h-7 items-center gap-1 rounded-lg px-2 text-[12px] text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
        >
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5">
            <path d="M7.5 2.5l-4 4 4 4" />
          </svg>
          返回
        </button>
        <div className="h-4 w-px bg-[var(--border)]" />
        <span className="text-[13px] font-semibold">外部表单集成</span>
        <span className="text-[11px] text-[var(--text-3)]">接收 Typeform / JotForm / Tally 的 Webhook 推送</span>
        <div className="flex-1" />
        <button type="button" onClick={openCreate} className="btn btn-primary h-7 px-3 text-[12px]">
          + 新建映射
        </button>
      </div>

      {/* 列表 */}
      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {loading ? (
          <div className="flex h-full items-center justify-center">
            <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
          </div>
        ) : error ? (
          <div className="flex h-full flex-col items-center justify-center gap-3">
            <div className="text-[13px] text-red-400">{error}</div>
            <button onClick={load} className="btn btn-ghost text-[12px]">重试</button>
          </div>
        ) : items.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-3">
            <div className="text-[14px] text-[var(--text-3)]">还没有外部表单映射</div>
            <div className="text-[12px] text-[var(--text-3)]">
              创建映射后，把 Webhook URL 配置到外部平台，外部回复会自动汇入 DataSail
            </div>
            <button type="button" onClick={openCreate} className="btn btn-primary mt-1 text-[12px]">
              + 新建映射
            </button>
          </div>
        ) : (
          <div className="mx-auto flex max-w-[860px] flex-col gap-2">
            {items.map((m) => {
              const badge = PLATFORM_BADGE[m.platform] || { label: m.platform, cls: 'bg-neutral-500/15 text-neutral-400' }
              return (
                <div
                  key={m.id}
                  className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-3"
                >
                  <div className="flex items-center gap-2">
                    <span className={`rounded-md px-1.5 py-0.5 text-[10px] font-medium ${badge.cls}`}>
                      {badge.label}
                    </span>
                    <span className="font-mono text-[12px] text-[var(--text)]">{m.external_form_id}</span>
                    <svg width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" strokeWidth="1.2" className="text-[var(--text-3)]">
                      <path d="M1 5h8M6 2l3 3-3 3" />
                    </svg>
                    <span className="text-[12px] text-[var(--text)]">{m.form_title || m.form_name}</span>
                    <span
                      className={`rounded-full px-1.5 py-0.5 text-[10px] ${
                        m.is_active ? 'bg-emerald-500/15 text-emerald-400' : 'bg-neutral-500/15 text-[var(--text-3)]'
                      }`}
                    >
                      {m.is_active ? '启用' : '停用'}
                    </span>
                    {m.has_secret && (
                      <span className="rounded-full bg-violet-500/15 px-1.5 py-0.5 text-[10px] text-violet-400">验签</span>
                    )}
                    <div className="flex-1" />
                    <button
                      type="button"
                      onClick={() => handleToggleActive(m)}
                      className="rounded px-2 py-1 text-[11px] text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
                    >
                      {m.is_active ? '停用' : '启用'}
                    </button>
                    <button
                      type="button"
                      onClick={() => openEdit(m)}
                      className="rounded px-2 py-1 text-[11px] text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
                    >
                      编辑
                    </button>
                    <button
                      type="button"
                      onClick={() => setDeleteTarget(m)}
                      className="rounded px-2 py-1 text-[11px] text-red-400 hover:bg-red-500/10 hover:text-red-300"
                    >
                      删除
                    </button>
                  </div>
                  <div className="mt-2 flex items-center gap-2 rounded-lg bg-[var(--bg2)] px-2.5 py-1.5">
                    <span className="text-[10px] text-[var(--text-3)]">Webhook URL</span>
                    <code className="min-w-0 flex-1 truncate font-mono text-[11px] text-[var(--text-2)]">
                      {getApiBase()}{m.webhook_url}
                    </code>
                    <button
                      type="button"
                      onClick={() => copyUrl(m)}
                      className="shrink-0 rounded px-1.5 py-0.5 text-[10px] text-[var(--accent)] hover:bg-[var(--accent-soft)]"
                    >
                      {copiedId === m.id ? '已复制' : '复制'}
                    </button>
                  </div>
                  {Object.keys(m.field_mapping || {}).length > 0 && (
                    <div className="mt-1.5 flex flex-wrap gap-1">
                      {Object.entries(m.field_mapping).map(([ext, internal]) => (
                        <span key={ext} className="rounded bg-[var(--bg2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-3)]">
                          {ext} → {internal}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* 新建/编辑弹窗 */}
      {editorOpen && (
        <Modal title={editing ? `编辑映射 — ${editing.external_form_id}` : '新建外部表单映射'} onClose={() => setEditorOpen(false)}>
          <div className="flex max-h-[70vh] flex-col gap-4 overflow-y-auto p-5">
            {/* 平台选择 */}
            <div>
              <label className="mb-1.5 block text-[12px] text-[var(--text-2)]">平台</label>
              <div className="flex gap-2">
                {PLATFORMS.map((p) => (
                  <button
                    key={p.value}
                    type="button"
                    disabled={!!editing}
                    onClick={() => setPlatform(p.value)}
                    title={p.desc}
                    className={`flex-1 rounded-lg border px-3 py-2 text-[12px] transition-colors disabled:opacity-60 ${
                      platform === p.value
                        ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--text)]'
                        : 'border-[var(--border)] text-[var(--text-2)] hover:bg-[var(--bg2)]'
                    }`}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
              <p className="mt-1 text-[10px] text-[var(--text-3)]">
                {PLATFORMS.find((p) => p.value === platform)?.desc}
              </p>
            </div>

            {/* 外部表单 ID */}
            <div>
              <label className="mb-1 block text-[12px] text-[var(--text-2)]">外部表单 ID</label>
              <input
                type="text"
                value={externalFormId}
                onChange={(e) => setExternalFormId(e.target.value)}
                disabled={!!editing}
                className="input w-full font-mono text-[12px] disabled:opacity-60"
                placeholder="如 Typeform 的 form_id / JotForm 的 formID / Tally 的 formId"
              />
            </div>

            {/* DataSail 表单 */}
            <div>
              <label className="mb-1 block text-[12px] text-[var(--text-2)]">DataSail 表单</label>
              <select
                value={formId}
                onChange={(e) => setFormId(e.target.value ? Number(e.target.value) : '')}
                disabled={!!editing}
                className="input w-full text-[12px] disabled:opacity-60"
              >
                <option value="">请选择表单…</option>
                {forms.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.title || f.name}（#{f.id}）
                  </option>
                ))}
              </select>
            </div>

            {/* 字段映射 */}
            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <label className="text-[12px] text-[var(--text-2)]">字段映射（外部字段 → DataSail 字段）</label>
                <button
                  type="button"
                  onClick={() => setFieldPairs((p) => [...p, { ext: '', internal: '' }])}
                  className="text-[11px] text-[var(--accent)] hover:underline"
                >
                  + 添加映射
                </button>
              </div>
              {fieldPairs.length === 0 ? (
                <p className="rounded-lg border border-dashed border-[var(--border)] px-3 py-2 text-[11px] text-[var(--text-3)]">
                  不配置映射时，外部字段 ID 原样保留在回复数据中
                </p>
              ) : (
                <div className="flex flex-col gap-1.5">
                  {fieldPairs.map((pair, i) => (
                    <div key={i} className="flex items-center gap-1.5">
                      <input
                        type="text"
                        value={pair.ext}
                        onChange={(e) =>
                          setFieldPairs((p) => p.map((x, j) => (j === i ? { ...x, ext: e.target.value } : x)))
                        }
                        className="input h-7 flex-1 font-mono text-[11px]"
                        placeholder="外部字段 ID"
                      />
                      <svg width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" strokeWidth="1.2" className="shrink-0 text-[var(--text-3)]">
                        <path d="M1 5h8M6 2l3 3-3 3" />
                      </svg>
                      <select
                        value={pair.internal}
                        onChange={(e) =>
                          setFieldPairs((p) => p.map((x, j) => (j === i ? { ...x, internal: e.target.value } : x)))
                        }
                        className="input h-7 flex-1 text-[11px]"
                      >
                        <option value="">DataSail 字段…</option>
                        {(selectedForm?.fields || []).map((f) => (
                          <option key={f.id} value={f.id}>
                            {f.label}（{f.id}）
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        onClick={() => setFieldPairs((p) => p.filter((_, j) => j !== i))}
                        className="flex h-6 w-6 shrink-0 items-center justify-center rounded text-[var(--text-3)] hover:bg-red-500/10 hover:text-red-400"
                      >
                        <svg width="8" height="8" viewBox="0 0 8 8" fill="none" stroke="currentColor" strokeWidth="1.5">
                          <path d="M2 2l4 4M6 2l-4 4" />
                        </svg>
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 验签密钥 */}
            <div>
              <label className="mb-1 block text-[12px] text-[var(--text-2)]">
                验签密钥{editing ? '（留空 = 不修改）' : '（可选）'}
              </label>
              <input
                type="password"
                value={secret}
                onChange={(e) => setSecret(e.target.value)}
                className="input w-full font-mono text-[12px]"
                placeholder={platform === 'jotform' ? 'JotForm 官方无签名，留空跳过验签' : '外部平台 Webhook Secret'}
              />
            </div>

            <div className="flex justify-end gap-2">
              <button onClick={() => setEditorOpen(false)} className="btn btn-ghost text-[12px]">
                取消
              </button>
              <button
                onClick={handleSave}
                disabled={saving}
                className="btn btn-primary text-[12px]"
              >
                {saving ? '保存中...' : editing ? '保存修改' : '创建映射'}
              </button>
            </div>
          </div>
        </Modal>
      )}

      {/* 删除确认 */}
      {deleteTarget && (
        <ConfirmDialog
          title="删除映射"
          message={`确定删除外部表单「${deleteTarget.external_form_id}」的映射吗？删除后该平台的 Webhook 推送将不再被接收。`}
          onConfirm={handleDelete}
          onClose={() => setDeleteTarget(null)}
          danger
        />
      )}
    </div>
  )
}
