// P5-4: 表单 Webhook 回调配置页
// 路由：/forms/:id/webhooks → FormWebhookConfigPage
// 功能：webhook 列表 + 新建/编辑表单 + 测试发送
import { useCallback, useEffect, useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { formsApi } from '../api/client'
import { toast } from '../lib/toast'
import type { WebhookConfigItem } from '../types'

const METHODS = ['POST', 'PUT', 'PATCH'] as const

export default function FormWebhookConfigPage() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const formId = Number(id)

  const [items, setItems] = useState<WebhookConfigItem[]>([])
  const [loading, setLoading] = useState(true)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [showForm, setShowForm] = useState(false)

  // 表单状态
  const [url, setUrl] = useState('')
  const [method, setMethod] = useState('POST')
  const [secret, setSecret] = useState('')
  const [retryCount, setRetryCount] = useState(3)
  const [enabled, setEnabled] = useState(true)
  const [saving, setSaving] = useState(false)
  const [testingId, setTestingId] = useState<number | null>(null)

  const load = useCallback(async () => {
    try {
      const res = await formsApi.listWebhooks(formId)
      setItems(res.items)
    } catch (e: any) {
      toast.error(e?.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [formId])

  useEffect(() => { load() }, [load])

  const openCreate = () => {
    setEditingId(null)
    setUrl('')
    setMethod('POST')
    setSecret('')
    setRetryCount(3)
    setEnabled(true)
    setShowForm(true)
  }

  const openEdit = (item: WebhookConfigItem) => {
    setEditingId(item.id)
    setUrl(item.url)
    setMethod(item.method)
    setSecret('')
    setRetryCount(item.retry_count)
    setEnabled(item.enabled)
    setShowForm(true)
  }

  const handleSave = async () => {
    if (!url.trim()) {
      toast.error('请输入 URL')
      return
    }
    setSaving(true)
    try {
      if (editingId) {
        const body: Record<string, any> = { url, method, retry_count: retryCount, enabled }
        if (secret) body.secret = secret
        await formsApi.updateWebhook(formId, editingId, body)
      } else {
        await formsApi.createWebhook(formId, {
          url,
          method,
          secret: secret || undefined,
          retry_count: retryCount,
          enabled,
        })
      }
      toast.success(editingId ? '已更新' : '已创建')
      setShowForm(false)
      load()
    } catch (e: any) {
      toast.error(e?.message || '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async (whId: number) => {
    if (!confirm('确定删除此 webhook？')) return
    try {
      await formsApi.deleteWebhook(formId, whId)
      toast.success('已删除')
      load()
    } catch (e: any) {
      toast.error(e?.message || '删除失败')
    }
  }

  const handleTest = async (whId: number) => {
    setTestingId(whId)
    try {
      const res = await formsApi.testWebhook(formId, whId)
      if (res.success) {
        toast.success(`测试成功 (${res.status_code})`)
      } else {
        toast.error(`测试失败: ${res.detail || '未知错误'}`)
      }
    } catch (e: any) {
      toast.error(e?.message || '测试失败')
    } finally {
      setTestingId(null)
    }
  }

  return (
    <div className="flex h-full flex-col">
      {/* 顶栏 */}
      <div className="flex items-center gap-3 border-b border-[var(--border)] px-4 py-3">
        <button
          onClick={() => navigate(`/forms/${formId}/edit`)}
          className="text-[var(--text-2)] hover:text-[var(--text)] transition-colors"
          title="返回编辑器"
        >
          ← 返回
        </button>
        <h1 className="text-[14px] font-semibold">Webhook 回调配置</h1>
        <div className="flex-1" />
        <button onClick={openCreate} className="btn btn-primary h-7 px-3 text-[12px]">
          + 新建
        </button>
      </div>

      {/* 列表 */}
      <div className="flex-1 overflow-y-auto p-4">
        {loading ? (
          <div className="text-center py-8 text-[var(--text-3)]">加载中...</div>
        ) : items.length === 0 ? (
          <div className="text-center py-16">
            <div className="text-[var(--text-3)] text-[14px] mb-2">暂无 Webhook 配置</div>
            <div className="text-[var(--text-3)] text-[12px]">提交表单回复后，会自动 POST 到配置的 URL</div>
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            {items.map((item) => (
              <div
                key={item.id}
                className="flex items-center gap-3 rounded-lg border border-[var(--border)] bg-[var(--bg-card)] px-4 py-3"
              >
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="text-[12px] font-mono text-[var(--text)] truncate max-w-[300px]">
                      {item.url}
                    </span>
                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-[var(--bg2)] text-[var(--text-2)]">
                      {item.method}
                    </span>
                    {!item.enabled && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-red-100 text-red-600">
                        已禁用
                      </span>
                    )}
                    {item.secret_configured && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-green-100 text-green-600">
                        签名
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-[var(--text-3)] mt-0.5">
                    重试 {item.retry_count} 次 · 创建于 {item.created_at ? new Date(item.created_at).toLocaleDateString() : '—'}
                  </div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    onClick={() => handleTest(item.id)}
                    disabled={testingId === item.id}
                    className="h-6 px-2 text-[11px] rounded border border-[var(--border)] hover:bg-[var(--bg2)] transition-colors disabled:opacity-50"
                    title="测试发送"
                  >
                    {testingId === item.id ? '发送中...' : '测试'}
                  </button>
                  <button
                    onClick={() => openEdit(item)}
                    className="h-6 px-2 text-[11px] rounded border border-[var(--border)] hover:bg-[var(--bg2)] transition-colors"
                  >
                    编辑
                  </button>
                  <button
                    onClick={() => handleDelete(item.id)}
                    className="h-6 px-2 text-[11px] rounded border border-red-200 text-red-500 hover:bg-red-50 transition-colors"
                  >
                    删除
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 编辑弹窗 */}
      {showForm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30">
          <div className="w-[440px] rounded-xl border border-[var(--border)] bg-[var(--bg-card)] shadow-xl p-5">
            <h2 className="text-[14px] font-semibold mb-4">
              {editingId ? '编辑 Webhook' : '新建 Webhook'}
            </h2>

            <div className="flex flex-col gap-3">
              <label className="flex flex-col gap-1">
                <span className="text-[12px] font-medium text-[var(--text-2)]">URL *</span>
                <input
                  type="url"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  placeholder="https://example.com/webhook"
                  className="h-8 px-3 text-[13px] rounded-lg border border-[var(--border)] bg-[var(--bg0)] focus:border-[var(--accent)] focus:outline-none"
                />
              </label>

              <div className="flex gap-3">
                <label className="flex flex-col gap-1 flex-1">
                  <span className="text-[12px] font-medium text-[var(--text-2)]">方法</span>
                  <select
                    value={method}
                    onChange={(e) => setMethod(e.target.value)}
                    className="h-8 px-2 text-[13px] rounded-lg border border-[var(--border)] bg-[var(--bg0)]"
                  >
                    {METHODS.map((m) => <option key={m} value={m}>{m}</option>)}
                  </select>
                </label>

                <label className="flex flex-col gap-1 flex-1">
                  <span className="text-[12px] font-medium text-[var(--text-2)]">重试次数</span>
                  <input
                    type="range"
                    min={0}
                    max={10}
                    value={retryCount}
                    onChange={(e) => setRetryCount(Number(e.target.value))}
                    className="mt-1"
                  />
                  <span className="text-[11px] text-[var(--text-3)] text-center">{retryCount}</span>
                </label>
              </div>

              <label className="flex flex-col gap-1">
                <span className="text-[12px] font-medium text-[var(--text-2)]">
                  签名密钥（可选，HMAC-SHA256）
                </span>
                <input
                  type="text"
                  value={secret}
                  onChange={(e) => setSecret(e.target.value)}
                  placeholder={editingId ? '留空不修改' : '留空则不签名'}
                  className="h-8 px-3 text-[13px] rounded-lg border border-[var(--border)] bg-[var(--bg0)] focus:border-[var(--accent)] focus:outline-none"
                />
              </label>

              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={enabled}
                  onChange={(e) => setEnabled(e.target.checked)}
                  className="rounded"
                />
                <span className="text-[12px] text-[var(--text-2)]">启用</span>
              </label>
            </div>

            <div className="flex justify-end gap-2 mt-5">
              <button
                onClick={() => setShowForm(false)}
                className="h-7 px-3 text-[12px] rounded-lg border border-[var(--border)] hover:bg-[var(--bg2)]"
              >
                取消
              </button>
              <button
                onClick={handleSave}
                disabled={saving}
                className="btn btn-primary h-7 px-4 text-[12px]"
              >
                {saving ? '保存中...' : '保存'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
