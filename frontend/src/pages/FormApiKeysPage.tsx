// P5-5：表单数据开放 API Key 管理页
// 路由：/forms/:id/apikeys
import { useEffect, useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { formApiKeyApi, formsApi, getApiBase } from '../api/client'
import { toast } from '../lib/toast'
import type { FormApiKeyItem } from '../types'

const IconCopy = () => (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <rect x="9" y="9" width="13" height="13" rx="2" />
    <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
  </svg>
)

const IconCheck = () => (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
    <polyline points="20 6 9 17 4 12" />
  </svg>
)

const IconArrowLeft = () => (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <line x1="19" y1="12" x2="5" y2="12" />
    <polyline points="12 19 5 12 12 5" />
  </svg>
)

export default function FormApiKeysPage() {
  const { id: formIdStr } = useParams<{ id: string }>()
  const formId = Number(formIdStr)
  const navigate = useNavigate()
  const [keys, setKeys] = useState<FormApiKeyItem[]>([])
  const [formTitle, setFormTitle] = useState('')
  const [loading, setLoading] = useState(true)
  const [newKeyName, setNewKeyName] = useState('')
  const [newKey, setNewKey] = useState('')
  const [newKeyItem, setNewKeyItem] = useState<FormApiKeyItem | null>(null)
  const [creating, setCreating] = useState(false)
  const [deleting, setDeleting] = useState<FormApiKeyItem | null>(null)
  const [copied, setCopied] = useState(false)

  const load = async () => {
    setLoading(true)
    try {
      const [keysData, form] = await Promise.all([
        formApiKeyApi.list(formId),
        formsApi.get(formId),
      ])
      setKeys(keysData)
      setFormTitle(form.title)
    } catch (err: any) {
      toast.error(`加载失败：${err.message}`)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (formId) load()
  }, [formId])

  const createKey = async () => {
    if (!newKeyName.trim()) return toast.error('请输入 Key 名称')
    setCreating(true)
    try {
      const r = await formApiKeyApi.create(formId, { name: newKeyName.trim() })
      setNewKey(r.key)
      setNewKeyItem(r)
      setNewKeyName('')
      toast.success('API Key 创建成功（仅显示一次，请立即保存）')
      load()
    } catch (err: any) {
      toast.error(`创建失败：${err.message}`)
    } finally {
      setCreating(false)
    }
  }

  const deleteKey = async (k: FormApiKeyItem) => {
    try {
      await formApiKeyApi.remove(formId, k.id)
      setDeleting(null)
      toast.success(`已删除 Key「${k.name}」`)
      load()
    } catch (err: any) {
      toast.error(`删除失败：${err.message}`)
    }
  }

  const copyKey = async () => {
    try {
      await navigator.clipboard.writeText(newKey)
      setCopied(true)
      toast.success('Key 已复制')
      setTimeout(() => setCopied(false), 1200)
    } catch {
      toast.error('复制失败')
    }
  }

  const apiBase = getApiBase()

  return (
    <div className="mx-auto max-w-4xl p-6">
      {/* 返回按钮 + 标题 */}
      <div className="mb-6">
        <button
          onClick={() => navigate(`/forms/${formId}/edit`)}
          className="btn btn-ghost mb-2 text-[12px] text-[var(--text-3)] hover:text-[var(--text)]"
        >
          <IconArrowLeft /> 返回编辑器
        </button>
        <h1 className="text-[20px] font-bold tracking-tight text-[var(--text)]">
          开放 API — {formTitle}
        </h1>
        <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[var(--text-3)]">
          创建 API Key 后，第三方系统（BI 工具、自动化平台）可通过
          <code className="font-mono text-[var(--text-2)]"> GET /api/open/form/{formId}/data</code>
          读取表单回复数据。
          请求头：
          <code className="font-mono text-[var(--text-2)]"> Authorization: Bearer {'<'}API Key{'>'}</code>
        </p>
      </div>

      {/* 新建 Key */}
      <div className="mb-4 flex gap-2">
        <input
          type="text"
          placeholder="Key 名称（如：BI 数据源）"
          value={newKeyName}
          onChange={(e) => setNewKeyName(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && createKey()}
          className="input flex-1"
        />
        <button onClick={createKey} disabled={creating} className="btn btn-primary">
          {creating ? '创建中...' : '创建 Key'}
        </button>
      </div>

      {/* 刚创建的 Key 展示区 */}
      {newKey && newKeyItem && (
        <div className="mb-4 rounded-lg border border-green-200 bg-green-50 p-4 dark:border-green-800 dark:bg-green-950/30">
          <div className="mb-2 text-[13px] font-semibold text-green-800 dark:text-green-200">
            ✅ Key 创建成功（仅显示一次，请立即保存）
          </div>
          <div className="mb-3 flex items-center gap-2">
            <code className="flex-1 rounded bg-white px-3 py-2 font-mono text-[13px] text-[var(--text)] dark:bg-[var(--bg2)]">
              {newKey}
            </code>
            <button onClick={copyKey} className="btn btn-sm">
              {copied ? <IconCheck /> : <IconCopy />}
              {copied ? '已复制' : '复制'}
            </button>
          </div>

          {/* curl 示例 */}
          <details className="text-[12px]">
            <summary className="cursor-pointer text-[var(--text-2)] hover:text-[var(--text)]">
              curl 示例
            </summary>
            <pre className="mt-2 overflow-x-auto rounded bg-[var(--bg2)] p-3 font-mono text-[11px] text-[var(--text-2)]">
{`# JSON 格式
curl -H "Authorization: Bearer ${newKey}" \\
  "${apiBase}/api/open/form/${formId}/data?format=json&limit=100"

# CSV 格式
curl -H "Authorization: Bearer ${newKey}" \\
  "${apiBase}/api/open/form/${formId}/data?format=csv" \\
  -o form_data.csv`}
            </pre>
          </details>
        </div>
      )}

      {/* Key 列表 */}
      {loading ? (
        <div className="py-8 text-center text-[13px] text-[var(--text-3)]">加载中...</div>
      ) : keys.length === 0 ? (
        <div className="py-12 text-center text-[13px] text-[var(--text-3)]">
          暂无 API Key，创建一个以启用数据开放接口
        </div>
      ) : (
        <div className="overflow-hidden rounded-lg border border-[var(--border)]">
          <table className="w-full text-[13px]">
            <thead>
              <tr className="border-b border-[var(--border)] bg-[var(--bg2)] text-left text-[var(--text-3)]">
                <th className="px-4 py-2">名称</th>
                <th className="px-4 py-2">Key 前缀</th>
                <th className="px-4 py-2">创建时间</th>
                <th className="px-4 py-2">状态</th>
                <th className="px-4 py-2 text-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {keys.map((k) => (
                <tr key={k.id} className="border-b border-[var(--border)] last:border-0 hover:bg-[var(--bg2)]/50">
                  <td className="px-4 py-2 font-medium text-[var(--text)]">{k.name}</td>
                  <td className="px-4 py-2 font-mono text-[var(--text-2)]">{k.key_prefix}...</td>
                  <td className="px-4 py-2 text-[var(--text-3)]">
                    {new Date(k.created_at).toLocaleDateString()}
                  </td>
                  <td className="px-4 py-2">
                    {k.enabled ? (
                      <span className="inline-flex items-center rounded-full bg-green-100 px-2 py-0.5 text-[11px] font-medium text-green-800 dark:bg-green-900/30 dark:text-green-300">
                        启用
                      </span>
                    ) : (
                      <span className="inline-flex items-center rounded-full bg-red-100 px-2 py-0.5 text-[11px] font-medium text-red-800 dark:bg-red-900/30 dark:text-red-300">
                        禁用
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-2 text-right">
                    <button
                      onClick={() => setDeleting(k)}
                      className="btn btn-ghost btn-sm text-red-500 hover:text-red-700"
                    >
                      删除
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* 删除确认弹窗 */}
      {deleting && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
          <div className="w-[400px] rounded-lg bg-[var(--bg)] p-6 shadow-xl">
            <h3 className="mb-2 text-[15px] font-semibold text-[var(--text)]">删除 API Key</h3>
            <p className="mb-4 text-[13px] text-[var(--text-3)]">
              确定要删除 Key「{deleting.name}」？删除后使用该 Key 的第三方系统将无法获取数据。
            </p>
            <div className="flex justify-end gap-2">
              <button onClick={() => setDeleting(null)} className="btn">
                取消
              </button>
              <button onClick={() => deleteKey(deleting)} className="btn btn-primary bg-red-500 hover:bg-red-600">
                确认删除
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
