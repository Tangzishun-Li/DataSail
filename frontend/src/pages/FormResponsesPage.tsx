import { useEffect, useState, useCallback, useRef } from 'react'
import { useParams, Link } from 'react-router-dom'
import { formsApi } from '../api/client'
import { connectSse, type SseEvent } from '../lib/sse'
import EmptyState from '../components/EmptyState'
import { fmtTime } from '../lib/time'
import { toast } from '../lib/toast'
import type { FormListItem, FormResponseItem } from '../types'

const PAGE_SIZE = 20

/** 简易横向条形图（无图表库） */
function FieldDistribution({ responses, fields }: { responses: FormResponseItem[]; fields: { id: string; label: string }[] }) {
  if (!responses.length || !fields.length) return null
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
      <h3 className="text-[13px] font-medium text-[var(--text)]">字段分布统计</h3>
      {fields.map((f) => {
        const counts: Record<string, number> = {}
        for (const r of responses) {
          const val = r.answers?.[f.id]
          const key = val != null ? String(val) : '（未填写）'
          counts[key] = (counts[key] || 0) + 1
        }
        const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, 8)
        const maxCount = Math.max(...entries.map(([, c]) => c), 1)
        return (
          <div key={f.id} className="flex flex-col gap-1">
            <span className="text-[12px] font-medium text-[var(--text-2)]">{f.label}</span>
            {entries.map(([val, count]) => (
              <div key={val} className="flex items-center gap-2">
                <span className="w-32 truncate text-[11px] text-[var(--text-3)]" title={val}>{val}</span>
                <div className="relative h-4 flex-1 overflow-hidden rounded bg-[var(--bg2)]">
                  <div
                    className="absolute inset-y-0 left-0 rounded bg-[var(--accent)]/70 transition-[width]"
                    style={{ width: `${(count / maxCount) * 100}%` }}
                  />
                </div>
                <span className="w-8 text-right text-[11px] text-[var(--text-3)]">{count}</span>
              </div>
            ))}
          </div>
        )
      })}
    </div>
  )
}

export default function FormResponsesPage() {
  const { id } = useParams<{ id: string }>()
  const formId = Number(id)
  const [form, setForm] = useState<FormListItem | null>(null)
  const [responses, setResponses] = useState<FormResponseItem[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [expandedId, setExpandedId] = useState<number | null>(null)
  const [sseConnected, setSseConnected] = useState(false)
  const responsesRef = useRef(responses)
  responsesRef.current = responses

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [formRes, respRes] = await Promise.all([
        formsApi.get(formId),
        formsApi.listResponses(formId, { page, page_size: PAGE_SIZE }),
      ])
      setForm(formRes)
      setResponses(respRes.items)
      setTotal(respRes.total)
    } catch (e: any) {
      setError(e?.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [formId, page])

  useEffect(() => { load() }, [load])

  // SSE 实时推送：新回复到达时自动 prepend 到列表
  useEffect(() => {
    if (!formId) return
    const disconnect = connectSse((event: SseEvent) => {
      if (event.type !== 'form_response.created') return
      const d = event.data
      if (d.form_id !== formId) return

      // 构造新回复对象
      const newResp: FormResponseItem = {
        id: d.response_id,
        answers: d.answers || {},
        files: null,
        status: d.status || 'submitted',
        created_at: d.created_at || event.created_at,
      }

      // 仅在第 1 页时 prepend（其他页跳过，避免混乱）
      if (page === 1) {
        setResponses((prev) => {
          // 去重（防止 SSE 重连补发导致重复）
          if (prev.some((r) => r.id === newResp.id)) return prev
          return [newResp, ...prev].slice(0, PAGE_SIZE)
        })
      }
      setTotal((prev) => prev + 1)
      toast.success('收到新回复')
    }, {
      onStatusChange: (status) => setSseConnected(status === 'open'),
    })
    return disconnect
  }, [formId, page])

  const totalPages = Math.ceil(total / PAGE_SIZE)
  const fields = form?.definition?.fields || []

  if (loading && !form) {
    return (
      <div className="flex h-full items-center justify-center">
        <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
      </div>
    )
  }

  if (error) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 p-5">
        <p className="text-[13px] text-red-400">{error}</p>
        <Link to="/forms" className="text-[12px] text-[var(--accent)] hover:underline">← 返回列表</Link>
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col gap-4 p-5">
      {/* 顶栏 */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <Link to="/forms" className="text-[12px] text-[var(--accent)] hover:underline">← 返回列表</Link>
          <div>
            <h1 className="text-[15px] font-semibold text-[var(--text)]">
              {form?.title || form?.name || '表单回复'}
            </h1>
            <p className="mt-0.5 text-[12px] text-[var(--text-3)]">
              共 {total} 条回复
              {sseConnected && (
                <span className="ml-2 inline-block h-1.5 w-1.5 rounded-full bg-emerald-400" title="实时推送已连接" />
              )}
            </p>
          </div>
        </div>
        {form && (
          <a
            href={formsApi.exportCsvUrl(formId)}
            target="_blank"
            rel="noopener noreferrer"
            onClick={(e) => {
              // fetch with auth
              e.preventDefault()
              const url = formsApi.exportCsvUrl(formId)
              fetch(url, {
                headers: { Authorization: `Bearer ${localStorage.getItem('datasail_token') || ''}` },
              }).then((r) => {
                if (!r.ok) throw new Error('导出失败')
                return r.blob()
              }).then((blob) => {
                const a = document.createElement('a')
                a.href = URL.createObjectURL(blob)
                a.download = `${form?.name || 'form'}_responses.csv`
                a.click()
                URL.revokeObjectURL(a.href)
                toast.success('CSV 已导出')
              }).catch((e2: any) => toast.error(e2?.message || '导出失败'))
            }}
            className="btn btn-ghost text-[12px]"
          >
            导出 CSV
          </a>
        )}
      </div>

      {/* 分布统计 */}
      {responses.length > 0 && fields.length > 0 && (
        <FieldDistribution responses={responses} fields={fields} />
      )}

      {/* 回复列表 */}
      {!loading && responses.length === 0 && (
        <EmptyState title="暂无回复" description="表单发布后，用户提交的回复将显示在这里" />
      )}

      {responses.length > 0 && (
        <div className="flex flex-col gap-2">
          {responses.map((r) => (
            <div
              key={r.id}
              className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] transition-colors hover:border-[var(--accent)]/30"
            >
              <button
                onClick={() => setExpandedId(expandedId === r.id ? null : r.id)}
                className="flex w-full items-center justify-between px-4 py-3 text-left"
              >
                <div className="flex items-center gap-3">
                  <span className="text-[12px] text-[var(--text-3)]">#{r.id}</span>
                  <span className="text-[12px] text-[var(--text-2)]">
                    {r.status || '—'}
                  </span>
                </div>
                <span className="text-[11px] text-[var(--text-3)]">{fmtTime(r.created_at)}</span>
              </button>

              {expandedId === r.id && (
                <div className="border-t border-[var(--border)] px-4 py-3">
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {fields.map((f) => {
                      const val = r.answers?.[f.id]
                      return (
                        <div key={f.id} className="flex flex-col gap-0.5">
                          <span className="text-[11px] text-[var(--text-3)]">{f.label}</span>
                          <span className="text-[12px] text-[var(--text)]">
                            {val != null ? (typeof val === 'object' ? JSON.stringify(val) : String(val)) : '（未填写）'}
                          </span>
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>
      )}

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
            {page} / {totalPages}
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
}
