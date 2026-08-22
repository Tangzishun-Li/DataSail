import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { formTemplatesApi } from '../api/client'
import EmptyState from '../components/EmptyState'
import { Modal } from '../components/ui'
import { toast } from '../lib/toast'
import { fmtTime } from '../lib/time'
import type { MarketplaceTemplateItem, TemplateDetailResponse } from '../types'

const SORT_OPTIONS = [
  { key: 'latest', label: '最新发布' },
  { key: 'downloads', label: '最多安装' },
]

export default function TemplateMarketPage() {
  const navigate = useNavigate()
  const [items, setItems] = useState<MarketplaceTemplateItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [q, setQ] = useState('')
  const [sort, setSort] = useState<'latest' | 'downloads'>('latest')
  const [preview, setPreview] = useState<TemplateDetailResponse | null>(null)
  const [installing, setInstalling] = useState<number | null>(null)
  const debounceRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const res = await formTemplatesApi.marketplace({ q: q || undefined, sort })
      setItems(res.items)
    } catch (e: any) {
      setError(e?.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [q, sort])

  useEffect(() => { load() }, [load])

  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => load(), 300)
    return () => { if (debounceRef.current) clearTimeout(debounceRef.current) }
  }, [q, sort, load])

  const openPreview = async (id: number) => {
    try {
      const d = await formTemplatesApi.detail(id)
      setPreview(d)
    } catch (e: any) {
      toast.error(e?.message || '加载详情失败')
    }
  }

  const handleInstall = async (id: number) => {
    setInstalling(id)
    try {
      await formTemplatesApi.install(id)
      toast.success('已安装到我的模板')
      load()
    } catch (e: any) {
      toast.error(e?.message || '安装失败')
    } finally {
      setInstalling(null)
    }
  }

  return (
    <div className="flex h-full flex-col gap-4 p-5">
      {/* 顶栏 */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-[15px] font-semibold text-[var(--text)]">模板市场</h1>
          <p className="mt-0.5 text-[12px] text-[var(--text-3)]">浏览并安装社区共享模板</p>
        </div>
        <button className="btn btn-ghost text-[12px]" onClick={() => navigate('/forms')}>
          ← 返回表单管理
        </button>
      </div>

      {/* 搜索 + 排序 */}
      <div className="flex items-center gap-3">
        <input
          type="text"
          placeholder="搜索模板名称..."
          value={q}
          onChange={(e) => setQ(e.target.value)}
          className="input h-8 w-72 text-[12px]"
        />
        <div className="flex gap-1 rounded-lg bg-[var(--bg2)] p-0.5">
          {SORT_OPTIONS.map((s) => (
            <button
              key={s.key}
              onClick={() => setSort(s.key as 'latest' | 'downloads')}
              className={`rounded-md px-3 py-1 text-[12px] font-medium transition-colors ${
                sort === s.key
                  ? 'bg-[var(--accent)] text-white'
                  : 'text-[var(--text-2)] hover:text-[var(--text)]'
              }`}
            >
              {s.label}
            </button>
          ))}
        </div>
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
          title="暂无社区模板"
          description="还没有模板发布到市场。在「我的模板」中点击「发布到市场」分享第一个吧！"
        />
      )}

      {/* 卡片网格 */}
      {!loading && items.length > 0 && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {items.map((item) => (
            <div
              key={item.id}
              className="group flex flex-col rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4 transition-colors hover:border-[var(--accent)]/30"
            >
              <div className="mb-2 flex items-center gap-2">
                <span className="text-[20px]">{item.icon}</span>
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[13px] font-medium text-[var(--text)]">{item.name}</div>
                  <div className="truncate text-[11px] text-[var(--text-3)]">{item.description || '暂无描述'}</div>
                </div>
              </div>
              <div className="mb-3 flex items-center gap-3 text-[11px] text-[var(--text-3)]">
                <span>{item.field_count} 个字段</span>
                <span>⬇ {item.downloads}</span>
                {item.publisher_name && <span>by {item.publisher_name}</span>}
              </div>
              <div className="mt-auto flex items-center gap-2">
                <button
                  onClick={() => openPreview(item.id)}
                  className="btn btn-ghost h-7 flex-1 text-[12px]"
                >
                  预览
                </button>
                <button
                  onClick={() => handleInstall(item.id)}
                  disabled={installing === item.id}
                  className="btn btn-primary h-7 flex-1 text-[12px]"
                >
                  {installing === item.id ? '安装中...' : '安装到我的模板'}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 预览弹窗 */}
      {preview && (
        <Modal title={`预览 — ${preview.name}`} onClose={() => setPreview(null)}>
          <div className="flex max-h-[70vh] flex-col gap-3 overflow-y-auto p-5">
            <div>
              <span className="mr-2 text-[20px]">{preview.icon}</span>
              <span className="text-[14px] font-medium">{preview.name}</span>
            </div>
            <p className="text-[13px] text-[var(--text-2)]">{preview.description}</p>
            <div className="text-[12px] text-[var(--text-3)]">
              {preview.field_count} 个字段 · ⬇ {preview.downloads}
            </div>
            <div className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-3">
              <div className="mb-1 text-[12px] font-medium text-[var(--text)]">字段列表</div>
              <ul className="flex flex-col gap-1">
                {(preview.definition?.fields || []).map((f: any, i: number) => (
                  <li key={f.id || i} className="text-[12px] text-[var(--text-2)]">
                    · {f.label || f.id}（{f.type}）
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </Modal>
      )}
    </div>
  )
}
