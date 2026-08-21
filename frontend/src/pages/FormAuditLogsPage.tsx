// P6-5：表单审计日志页面
// 路由：/forms/:id/audit-logs → FormAuditLogsPage
// 功能：表格展示 + 按操作类型/时间范围筛选 + 分页
import { useCallback, useEffect, useState } from 'react'
import { useParams, Link } from 'react-router-dom'
import { formAuditApi, formsApi } from '../api/client'
import { fmtTime } from '../lib/time'
import { LoadError, TableSkeleton } from '../components/Skeleton'
import type { FormAuditLogItem } from '../types'
import { AUDIT_ACTION_LABEL } from '../types'

const ACTION_OPTIONS = [
  'created', 'published', 'closed', 'deleted',
  'viewed_responses', 'exported',
]

function detailText(d: Record<string, any>): string {
  return Object.entries(d)
    .map(([k, v]) => {
      const val = Array.isArray(v) ? v.join('/')
        : v === null || v === undefined ? ''
        : typeof v === 'object' ? JSON.stringify(v)
        : String(v)
      return `${k}=${val}`
    })
    .join('  ')
}

function actionBadge(action: string): string {
  switch (action) {
    case 'deleted': return 'badge badge-red'
    case 'created': return 'badge badge-green'
    case 'published': return 'badge badge-blue'
    case 'exported': return 'badge badge-blue'
    default: return 'badge'
  }
}

export default function FormAuditLogsPage() {
  const { id } = useParams<{ id: string }>()
  const formId = Number(id)

  const [formName, setFormName] = useState('')
  const [items, setItems] = useState<FormAuditLogItem[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState('')

  // 筛选
  const [action, setAction] = useState('')
  const [fromDate, setFromDate] = useState('')
  const [toDate, setToDate] = useState('')

  const load = useCallback(async () => {
    if (!formId) return
    setLoading(true)
    setLoadError('')
    try {
      const r = await formAuditApi.list(formId, {
        action: action || undefined,
        from: fromDate || undefined,
        to: toDate || undefined,
        page,
        page_size: pageSize,
      })
      setItems(r.items)
      setTotal(r.total)
    } catch (err: any) {
      setLoadError(err.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }, [formId, action, fromDate, toDate, page, pageSize])

  useEffect(() => { load() }, [load])

  // 加载表单名称
  useEffect(() => {
    if (!formId) return
    formsApi.get(formId).then((f) => setFormName(f.name)).catch(() => {})
  }, [formId])

  const applyFilter = () => { setPage(1) }
  const resetFilter = () => {
    setAction('')
    setFromDate('')
    setToDate('')
    setPage(1)
  }

  const totalPages = Math.max(1, Math.ceil(total / pageSize))

  return (
    <div className="mx-auto max-w-7xl p-6">
      <div className="mb-4 flex items-center gap-2 text-[12px] text-[var(--text-2)]">
        <Link to="/forms" className="hover:text-[var(--text)]">表单管理</Link>
        <span>/</span>
        <Link to={`/forms/${formId}/edit`} className="hover:text-[var(--text)]">
          {formName || `#${formId}`}
        </Link>
        <span>/</span>
        <span className="text-[var(--text)]">审计日志</span>
      </div>

      <h1 className="text-lg font-bold text-[var(--text)]">表单审计日志</h1>
      <p className="mb-5 mt-0.5 text-xs text-[var(--text-3)]">
        记录该表单的关键操作：创建、发布、关闭、删除、查看回复、导出数据。
      </p>

      {/* 筛选栏 */}
      <div className="card mb-4 p-4">
        <div className="grid gap-3 sm:grid-cols-[180px_150px_150px_auto_auto]">
          <select
            className="input"
            value={action}
            onChange={(e) => setAction(e.target.value)}
          >
            <option value="">全部操作</option>
            {ACTION_OPTIONS.map((a) => (
              <option key={a} value={a}>
                {AUDIT_ACTION_LABEL[a] || a}
              </option>
            ))}
          </select>
          <input
            type="date"
            className="input"
            value={fromDate}
            max={toDate || undefined}
            onChange={(e) => setFromDate(e.target.value)}
          />
          <input
            type="date"
            className="input"
            value={toDate}
            min={fromDate || undefined}
            onChange={(e) => setToDate(e.target.value)}
          />
          <button onClick={applyFilter} className="btn btn-primary">查询</button>
          <button onClick={resetFilter} className="btn btn-ghost">重置</button>
        </div>
      </div>

      {/* 表格 */}
      {loading && items.length === 0 ? (
        <TableSkeleton rows={6} cols={5} />
      ) : loadError && items.length === 0 ? (
        <LoadError message={`审计日志加载失败：${loadError}`} onRetry={load} />
      ) : (
        <div className="card overflow-x-auto">
          <table className="tbl">
            <thead>
              <tr>
                <th>时间</th>
                <th>操作人</th>
                <th>操作</th>
                <th>详情</th>
                <th>IP</th>
              </tr>
            </thead>
            <tbody>
              {items.map((it) => (
                <tr key={it.id}>
                  <td className="whitespace-nowrap text-[var(--text-2)]">
                    {fmtTime(it.created_at, '-')}
                  </td>
                  <td className="whitespace-nowrap font-medium text-[var(--text)]">
                    {it.username || `#${it.user_id ?? '?'}`}
                  </td>
                  <td className="whitespace-nowrap">
                    <span className={actionBadge(it.action)}>
                      {AUDIT_ACTION_LABEL[it.action] || it.action}
                    </span>
                  </td>
                  <td
                    className="max-w-[420px] truncate font-mono text-[11px] text-[var(--text-info)]"
                    title={JSON.stringify(it.detail)}
                  >
                    {detailText(it.detail)}
                  </td>
                  <td className="whitespace-nowrap font-mono text-[11px] text-[var(--text-3)]">
                    {it.ip_address || '-'}
                  </td>
                </tr>
              ))}
              {items.length === 0 && !loading && (
                <tr>
                  <td colSpan={5} className="py-10 text-center text-[var(--text-3)]">
                    暂无审计记录
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* 分页 */}
      <div className="mt-4 flex items-center justify-between text-[12px] text-[var(--text-2)]">
        <div className="flex items-center gap-2">
          共 {total} 条记录
          <select
            className="input w-auto"
            value={pageSize}
            onChange={(e) => { setPageSize(Number(e.target.value)); setPage(1) }}
          >
            <option value={20}>20 条/页</option>
            <option value={50}>50 条/页</option>
            <option value={100}>100 条/页</option>
          </select>
        </div>
        <div className="flex items-center gap-2">
          <button
            className="btn btn-ghost px-3 py-1"
            disabled={page <= 1}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
          >上一页</button>
          <span>第 {page} / {totalPages} 页</span>
          <button
            className="btn btn-ghost px-3 py-1"
            disabled={page >= totalPages}
            onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
          >下一页</button>
        </div>
      </div>
    </div>
  )
}
