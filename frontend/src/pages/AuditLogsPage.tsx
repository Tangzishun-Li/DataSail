import { useCallback, useEffect, useState } from 'react'
import { auditApi } from '../api/client'
import { StaggerRows } from '../lib/motion'
import { fmtTime } from '../lib/time'
import { LoadError, TableSkeleton } from '../components/Skeleton'
import {
  AUDIT_ACTION_LABEL,
  AUDIT_RESOURCE_LABEL,
  type AuditLogItem,
} from '../types'

const ACTION_OPTIONS = Object.keys(AUDIT_ACTION_LABEL)
const RESOURCE_OPTIONS = Object.keys(AUDIT_RESOURCE_LABEL)

/** 详情展示：剔除冗余的 username（已单独成列），剩余字段拼成一行 */
function detailText(d: Record<string, any>): string {
  return Object.entries(d)
    .filter(([k]) => k !== 'username')
    .map(([k, v]) => {
      const val = Array.isArray(v)
        ? v.join('/')
        : v === null || v === undefined
          ? ''
          : typeof v === 'object'
            ? JSON.stringify(v)
            : String(v)
      return `${k}=${val}`
    })
    .join('  ')
}

function actionBadge(action: string): string {
  switch (action) {
    case 'delete':
    case 'login_failed':
    case 'disable':
      return 'badge badge-red'
    case 'create':
    case 'import':
    case 'enable':
      return 'badge badge-green'
    case 'publish':
    case 'share_create':
      return 'badge badge-blue'
    default:
      return 'badge'
  }
}

export default function AuditLogsPage() {
  const [items, setItems] = useState<AuditLogItem[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [loading, setLoading] = useState(false)
  /** D2：列表加载失败态（与导出类 error 分离；失败显示 LoadError + 重试） */
  const [loadError, setLoadError] = useState('')
  const [error, setError] = useState('')
  // 筛选表单（与已应用的查询分离：改条件后点「查询」才生效）
  const [form, setForm] = useState({ user: '', action: '', resource: '', startDate: '', endDate: '' })
  const [query, setQuery] = useState({ user: '', action: '', resource: '', startDate: '', endDate: '', keyword: '' })
  // 关键词搜索：输入防抖 300ms 即时生效，与下方条件 AND 叠加（空关键词=不过滤）
  const [kw, setKw] = useState('')
  const [exporting, setExporting] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError('')
    try {
      const r = await auditApi.list({
        ...query,
        start_at: query.startDate || undefined,
        end_at: query.endDate || undefined,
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
  }, [query, page, pageSize])

  useEffect(() => {
    load()
  }, [load])

  // 关键词搜索防抖：停止输入 300ms 后应用，并回到第一页（与查询按钮的条件 AND 叠加）
  useEffect(() => {
    const t = setTimeout(() => {
      setQuery((q) => (q.keyword === kw ? q : { ...q, keyword: kw }))
      setPage(1)
    }, 300)
    return () => clearTimeout(t)
  }, [kw])

  const applyFilter = () => {
    setPage(1)
    // 保留当前已生效的关键词，与表单条件叠加（AND）
    setQuery({ ...form, keyword: kw })
  }

  const resetFilter = () => {
    setForm({ user: '', action: '', resource: '', startDate: '', endDate: '' })
    setKw('')
    setQuery({ user: '', action: '', resource: '', startDate: '', endDate: '', keyword: '' })
    setPage(1)
  }

  /** O3：导出 CSV——沿用当前已应用的筛选条件，blob + a[download] 触发下载；导出中禁用按钮防重复点击 */
  const exportCsv = async () => {
    if (exporting) return
    setExporting(true)
    setError('')
    try {
      const res = await auditApi.export({ ...query })
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      const now = new Date()
      const pad = (n: number) => String(n).padStart(2, '0')
      a.download = `audit_logs_${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}.csv`
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
    } catch (err: any) {
      setError(err.message || '导出失败')
    } finally {
      setExporting(false)
    }
  }

  const totalPages = Math.max(1, Math.ceil(total / pageSize))

  return (
    <div className="mx-auto max-w-7xl p-6">
      <h1 className="text-lg font-bold text-[var(--text)]">审计日志</h1>
      <p className="mb-5 mt-0.5 text-xs text-[var(--text-3)]">
        记录关键操作（登录/登出、流程创建/编辑/发布/删除、数据源与 API Key 增删、用户管理、定时任务变更）。
        仅管理员可见；密码、API Key 等敏感值不落库，详情只保留名称与 ID 级别信息。
      </p>

      {error && <div className="card mb-4 border-[var(--danger)]/40 p-3 text-xs text-[var(--text-danger)]">{error}</div>}

      {/* 筛选栏 */}
      <div className="card mb-4 p-4">
        {/* 关键词搜索：防抖即时生效，与下方条件 AND 叠加（空关键词=不过滤） */}
        <div className="relative mb-3">
          <input
            className="input pr-9"
            placeholder="搜索关键词：匹配 用户名 / 操作 / 资源 / 详情 中的任意文本"
            value={kw}
            onChange={(e) => setKw(e.target.value)}
            data-testid="audit-keyword-search"
          />
          {kw && (
            <button
              className="absolute right-2 top-1/2 -translate-y-1/2 text-[var(--text-3)] transition-colors hover:text-[var(--text)]"
              onClick={() => setKw('')}
              title="清空关键词"
              aria-label="清空关键词"
              data-testid="audit-keyword-clear"
            >
              ✕
            </button>
          )}
        </div>
        <div className="grid gap-3 sm:grid-cols-[1fr_180px_180px_150px_150px_auto_auto]">
          <input
          className="input"
          placeholder="用户名（精确匹配，如 admin）"
          value={form.user}
          onChange={(e) => setForm({ ...form, user: e.target.value })}
          onKeyDown={(e) => e.key === 'Enter' && applyFilter()}
        />
        <select
          className="input"
          value={form.action}
          onChange={(e) => setForm({ ...form, action: e.target.value })}
        >
          <option value="">全部操作</option>
          {ACTION_OPTIONS.map((a) => (
            <option key={a} value={a}>
              {AUDIT_ACTION_LABEL[a]}
            </option>
          ))}
        </select>
        <select
          className="input"
          value={form.resource}
          onChange={(e) => setForm({ ...form, resource: e.target.value })}
        >
          <option value="">全部资源</option>
          {RESOURCE_OPTIONS.map((r) => (
            <option key={r} value={r}>
              {AUDIT_RESOURCE_LABEL[r]}
            </option>
          ))}
        </select>
        <input
          type="date"
          className="input"
          value={form.startDate}
          max={form.endDate || undefined}
          onChange={(e) => setForm({ ...form, startDate: e.target.value })}
          onKeyDown={(e) => e.key === 'Enter' && applyFilter()}
          title="开始日期（含，00:00:00 起）"
          aria-label="开始日期"
        />
        <input
          type="date"
          className="input"
          value={form.endDate}
          min={form.startDate || undefined}
          onChange={(e) => setForm({ ...form, endDate: e.target.value })}
          onKeyDown={(e) => e.key === 'Enter' && applyFilter()}
          title="结束日期（含，23:59:59 止）"
          aria-label="结束日期"
        />
        <button onClick={applyFilter} className="btn btn-primary">
          查询
        </button>
        <button onClick={resetFilter} className="btn btn-ghost">
          重置
        </button>
        <button onClick={exportCsv} disabled={exporting} className="btn btn-ghost" data-testid="audit-export-csv">
          {exporting ? '导出中…' : '导出 CSV'}
        </button>
        </div>
      </div>

      {/* 日志表格 */}
      {loading && items.length === 0 ? (
        <TableSkeleton rows={6} cols={7} />
      ) : loadError && items.length === 0 ? (
        <LoadError message={`审计日志加载失败：${loadError}`} onRetry={load} />
      ) : (
        <div className="card overflow-x-auto">
          <table className="tbl">
            <thead>
              <tr>
                <th>时间</th>
                <th>用户</th>
                <th>操作</th>
                <th>资源</th>
                <th>资源 ID</th>
                <th>详情</th>
                <th>IP</th>
              </tr>
            </thead>
            <tbody key={items.map((it) => it.id).join(',')}>
              {/* Run33-F T3 行级联入场：key 随翻页/筛选结果变化，整组行重挂载重播 */}
              <StaggerRows base={40}>
              {items.map((it) => (
                <tr key={it.id}>
                  <td className="whitespace-nowrap text-[var(--text-2)]">
                    {fmtTime(it.created_at, '-')}

                  </td>
                  <td className="whitespace-nowrap font-medium text-[var(--text)]">{it.username || `#${it.user_id ?? '?'}`}</td>
                  <td className="whitespace-nowrap">
                    <span className={actionBadge(it.action)}>
                      {AUDIT_ACTION_LABEL[it.action] || it.action}
                    </span>
                  </td>
                  <td className="whitespace-nowrap text-[var(--text-2)]">
                    {AUDIT_RESOURCE_LABEL[it.resource_type] || it.resource_type}
                  </td>
                  <td className="whitespace-nowrap text-[var(--text-3)]">{it.resource_id ?? '-'}</td>
                  <td
                    className="max-w-[420px] truncate font-mono text-[11px] text-[var(--text-info)]"
                    title={JSON.stringify(it.detail)}
                  >
                    {detailText(it.detail)}
                  </td>
                  <td className="whitespace-nowrap font-mono text-[11px] text-[var(--text-3)]">{it.ip || '-'}</td>
                </tr>
              ))}
              </StaggerRows>
              {items.length === 0 && !loading && (
                <tr>
                  <td colSpan={7} className="py-10 text-center text-[var(--text-3)]">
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
            onChange={(e) => {
              setPageSize(Number(e.target.value))
              setPage(1)
            }}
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
          >
            上一页
          </button>
          <span>
            第 {page} / {totalPages} 页
          </span>
          <button
            className="btn btn-ghost px-3 py-1"
            disabled={page >= totalPages}
            onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
          >
            下一页
          </button>
        </div>
      </div>
    </div>
  )
}
