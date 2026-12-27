import { useEffect, useEffectEvent, useState, useCallback, useRef, useMemo } from 'react'
import { useParams, Link, useNavigate } from 'react-router-dom'
import { formsApi, departmentsApi, aiApi, formAnomalyApi, type AnomalyItem } from '../api/client'
import { connectSse, type SseEvent } from '../lib/sse'
import EmptyState from '../components/EmptyState'
import FormAiAnalysisPanel from '../components/FormAiAnalysisPanel'
import FormAnomalyBadge from '../components/FormAnomalyBadge'
import { fmtTime } from '../lib/time'
import { toast } from '../lib/toast'
import type { FormListItem, FormResponseItem, FormFieldStats, DepartmentNode } from '../types'
import {
  PULL_REFRESH_THRESHOLD_PX,
  pullIndicatorOffset,
  shouldTriggerRefresh,
} from '../lib/pullToRefresh'

const PAGE_SIZE = 20
const statusOptions = [
  { value: 'submitted', label: '已提交' },
  { value: 'approved', label: '已通过' },
  { value: 'rejected', label: '已拒绝' },
  { value: 'pending_approval', label: '待审批' },
]

// ---------------------------------------------------------------------------
// Debounce hook
// ---------------------------------------------------------------------------
function useDebounce<T>(value: T, delay: number): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return debounced
}

// ---------------------------------------------------------------------------
// Filter bar component
// ---------------------------------------------------------------------------
interface FilterBarProps {
  form: FormListItem | null
  filters: FilterState
  onFiltersChange: (filters: FilterState) => void
  totalCount: number
}

interface FilterState {
  q: string
  status: string
  dateFrom: string
  dateTo: string
  fieldFilters: Record<string, string>
}

function FilterBar({ form, filters, onFiltersChange, totalCount }: FilterBarProps) {
  const fields = form?.definition?.fields
  // 只展示 select/radio 类型的字段作为筛选项
  const filterableFields = useMemo(
    () => (fields ?? []).filter((f) => f.type === 'select' || f.type === 'radio'),
    [fields],
  )

  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
      <div className="flex flex-wrap items-center gap-3">
        {/* 全文搜索 */}
        <div className="relative min-w-[200px] flex-1">
          <input
            type="text"
            placeholder="搜索回复内容..."
            value={filters.q}
            onChange={(e) => onFiltersChange({ ...filters, q: e.target.value })}
            className="w-full rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-1.5 text-[12px] text-[var(--text)] placeholder-[var(--text-3)] focus:border-[var(--accent)] focus:outline-none"
          />
          {filters.q && (
            <button
              onClick={() => onFiltersChange({ ...filters, q: '' })}
              className="absolute right-2 top-1/2 -translate-y-1/2 text-[11px] text-[var(--text-3)] hover:text-[var(--text)]"
            >
              ✕
            </button>
          )}
        </div>

        {/* 状态筛选 */}
        <select
          value={filters.status}
          onChange={(e) => onFiltersChange({ ...filters, status: e.target.value })}
          className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-1.5 text-[12px] text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
        >
          <option value="">全部状态</option>
          {statusOptions.map((opt) => (
            <option key={opt.value} value={opt.value}>{opt.label}</option>
          ))}
        </select>

        {/* 日期范围 */}
        <div className="flex items-center gap-1.5">
          <input
            type="date"
            value={filters.dateFrom}
            onChange={(e) => onFiltersChange({ ...filters, dateFrom: e.target.value })}
            className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2 py-1.5 text-[12px] text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
          />
          <span className="text-[11px] text-[var(--text-3)]">至</span>
          <input
            type="date"
            value={filters.dateTo}
            onChange={(e) => onFiltersChange({ ...filters, dateTo: e.target.value })}
            className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-2 py-1.5 text-[12px] text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
          />
        </div>

        {/* 字段筛选（select/radio） */}
        {filterableFields.map((f) => {
          const options = f.config?.options || []
          return (
            <select
              key={f.id}
              value={filters.fieldFilters[f.id] || ''}
              onChange={(e) => {
                const newFieldFilters = { ...filters.fieldFilters }
                if (e.target.value) {
                  newFieldFilters[f.id] = e.target.value
                } else {
                  delete newFieldFilters[f.id]
                }
                onFiltersChange({ ...filters, fieldFilters: newFieldFilters })
              }}
              className="rounded-lg border border-[var(--border)] bg-[var(--bg)] px-3 py-1.5 text-[12px] text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
            >
              <option value="">{f.label}</option>
              {options.map((opt: { value: string; label: string }) => (
                <option key={opt.value} value={opt.value}>{opt.label}</option>
              ))}
            </select>
          )
        })}
      </div>

      {/* 结果统计 */}
      <div className="mt-2 flex items-center justify-between">
        <span className="text-[11px] text-[var(--text-3)]">
          共 {totalCount} 条结果
        </span>
        {(filters.q || filters.status || filters.dateFrom || filters.dateTo || Object.keys(filters.fieldFilters).length > 0) && (
          <button
            onClick={() => onFiltersChange({ q: '', status: '', dateFrom: '', dateTo: '', fieldFilters: {} })}
            className="text-[11px] text-[var(--accent)] hover:underline"
          >
            清除筛选
          </button>
        )}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Pure-CSS chart components (no chart library)
// ---------------------------------------------------------------------------

/** Horizontal bar chart for select/radio/multiselect/checkbox */
function BarChart({ distribution }: { distribution: Record<string, number> }) {
  const entries = Object.entries(distribution).filter(([, c]) => c > 0).sort((a, b) => b[1] - a[1])
  if (!entries.length) return <span className="text-[11px] text-[var(--text-3)]">暂无数据</span>
  const maxCount = Math.max(...entries.map(([, c]) => c), 1)
  return (
    <div className="flex flex-col gap-1">
      {entries.map(([label, count]) => (
        <div key={label} className="flex items-center gap-2">
          <span className="w-28 shrink-0 truncate text-[11px] text-[var(--text-2)]" title={label}>{label}</span>
          <div className="relative h-4 flex-1 overflow-hidden rounded bg-[var(--bg2)]">
            <div
              className="absolute inset-y-0 left-0 rounded bg-[var(--accent)]/70 transition-[width]"
              style={{ width: `${(count / maxCount) * 100}%` }}
            />
          </div>
          <span className="w-8 shrink-0 text-right text-[11px] text-[var(--text-3)]">{count}</span>
        </div>
      ))}
    </div>
  )
}

/** Star distribution bar chart for rating (1-5) */
function RatingChart({ distribution, avg }: { distribution: Record<string, number>; avg: number }) {
  const entries = ['5', '4', '3', '2', '1']
  const total = entries.reduce((s, k) => s + (distribution[k] || 0), 0)
  if (!total) return <span className="text-[11px] text-[var(--text-3)]">暂无数据</span>
  const maxCount = Math.max(...entries.map((k) => distribution[k] || 0), 1)
  return (
    <div className="flex flex-col gap-1">
      {entries.map((star) => {
        const count = distribution[star] || 0
        return (
          <div key={star} className="flex items-center gap-2">
            <span className="w-12 shrink-0 text-right text-[11px] text-[var(--text-2)]">{star} ★</span>
            <div className="relative h-4 flex-1 overflow-hidden rounded bg-[var(--bg2)]">
              <div
                className="absolute inset-y-0 left-0 rounded transition-[width]"
                style={{
                  width: `${(count / maxCount) * 100}%`,
                  backgroundColor: `color-mix(in srgb, var(--accent) 70%, transparent)`,
                }}
              />
            </div>
            <span className="w-8 shrink-0 text-right text-[11px] text-[var(--text-3)]">{count}</span>
          </div>
        )
      })}
      <div className="mt-1 text-[11px] text-[var(--text-3)]">
        平均 <span className="font-medium text-[var(--text-2)]">{avg}</span> 分 · {total} 条
      </div>
    </div>
  )
}

/** Histogram for number fields */
function NumberChart({ stats }: { stats: Record<string, any> }) {
  const buckets: { range: string; count: number }[] = stats.distribution || []
  if (!buckets.length) return <span className="text-[11px] text-[var(--text-3)]">暂无数据</span>
  const maxCount = Math.max(...buckets.map((b) => b.count), 1)
  return (
    <div className="flex flex-col gap-1">
      <div className="mb-1 flex gap-3 text-[11px] text-[var(--text-3)]">
        <span>最小 <b className="text-[var(--text-2)]">{stats.min}</b></span>
        <span>最大 <b className="text-[var(--text-2)]">{stats.max}</b></span>
        <span>均值 <b className="text-[var(--text-2)]">{stats.avg}</b></span>
        <span>中位 <b className="text-[var(--text-2)]">{stats.median}</b></span>
      </div>
      {buckets.map((b) => (
        <div key={b.range} className="flex items-center gap-2">
          <span className="w-28 shrink-0 truncate text-[11px] text-[var(--text-2)]" title={b.range}>{b.range}</span>
          <div className="relative h-4 flex-1 overflow-hidden rounded bg-[var(--bg2)]">
            <div
              className="absolute inset-y-0 left-0 rounded bg-[var(--accent)]/70 transition-[width]"
              style={{ width: `${(b.count / maxCount) * 100}%` }}
            />
          </div>
          <span className="w-8 shrink-0 text-right text-[11px] text-[var(--text-3)]">{b.count}</span>
        </div>
      ))}
    </div>
  )
}

/** Word frequency tags for text fields */
function TextChart({ top }: { top: { value: string; count: number }[] }) {
  if (!top.length) return <span className="text-[11px] text-[var(--text-3)]">暂无数据</span>
  const maxCount = Math.max(...top.map((t) => t.count), 1)
  return (
    <div className="flex flex-wrap gap-2">
      {top.map((t) => {
        const ratio = t.count / maxCount
        const fontSize = 11 + ratio * 9
        const opacity = 0.5 + ratio * 0.5
        return (
          <span
            key={t.value}
            className="inline-block rounded bg-[var(--bg2)] px-2 py-0.5 text-[var(--text)]"
            style={{ fontSize: `${fontSize}px`, opacity }}
            title={`${t.value}: ${t.count} 次`}
          >
            {t.value}
          </span>
        )
      })}
    </div>
  )
}

/** Per-field stats card — renders the right chart by field type */
function FieldStatsCard({ field }: { field: FormFieldStats }) {
  const { type, stats, label } = field
  let chart: React.ReactNode = null

  if (type === 'select' || type === 'radio' || type === 'multiselect' || type === 'checkbox') {
    chart = <BarChart distribution={stats.distribution || {}} />
  } else if (type === 'rating') {
    chart = <RatingChart distribution={stats.distribution || {}} avg={stats.avg ?? 0} />
  } else if (type === 'number') {
    chart = <NumberChart stats={stats} />
  } else if (type === 'text' || type === 'textarea' || type === 'email' || type === 'phone' || type === 'url' || type === 'id_card' || type === 'date' || type === 'datetime') {
    chart = <TextChart top={stats.top || []} />
  } else {
    return null
  }

  const answered = stats.answered ?? 0
  const total = stats.total ?? 0

  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
      <div className="mb-2 flex items-center justify-between">
        <h4 className="text-[12px] font-medium text-[var(--text)]">{label}</h4>
        <span className="text-[10px] text-[var(--text-3)]">{answered}/{total} 已填写</span>
      </div>
      {chart}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Collapsible stats panel
// ---------------------------------------------------------------------------

function ResponseStatsPanel({ formId, total }: { formId: number; total: number }) {
  const [statsData, setStatsData] = useState<FormFieldStats[]>([])
  const [loading, setLoading] = useState(false)
  const [expanded, setExpanded] = useState(false)

  useEffect(() => {
    if (!expanded) return
    let active = true
    setLoading(true)
    formsApi.getStats(formId)
      .then(res => { if (active) setStatsData(res.fields || []) })
      .catch(() => { if (active) setStatsData([]) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [expanded, formId, total])

  const visibleFields = statsData.filter((f) => (f.stats.answered ?? 0) > 0)

  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)]">
      <button
        onClick={() => setExpanded(v => !v)}
        className="flex w-full items-center justify-between px-4 py-3 text-left"
      >
        <div className="flex items-center gap-2">
          <span className="text-[13px] font-medium text-[var(--text)]">📊 统计图表</span>
          {!expanded && statsData.length > 0 && (
            <span className="text-[11px] text-[var(--text-3)]">{visibleFields.length} 个字段</span>
          )}
        </div>
        <span className="text-[11px] text-[var(--text-3)]">
          {expanded ? '收起 ▲' : '展开 ▼'}
        </span>
      </button>
      {expanded && (
        <div className="border-t border-[var(--border)] px-4 pb-4 pt-3">
          {loading && (
            <div className="flex items-center justify-center py-6">
              <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
            </div>
          )}
          {!loading && visibleFields.length === 0 && (
            <p className="py-4 text-center text-[12px] text-[var(--text-3)]">暂无可统计数据</p>
          )}
          {!loading && visibleFields.length > 0 && (
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
              {visibleFields.map((f) => (
                <FieldStatsCard key={f.id} field={f} />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Edit Modal
// ---------------------------------------------------------------------------

function EditResponseModal({
  response,
  fields,
  formId,
  onClose,
  onSaved,
}: {
  response: FormResponseItem
  fields: { id: string; type: string; label: string; config?: Record<string, any> }[]
  formId: number
  onClose: () => void
  onSaved: () => void
}) {
  const [answers, setAnswers] = useState<Record<string, any>>({ ...response.answers })
  const [saving, setSaving] = useState(false)

  const handleSave = async () => {
    setSaving(true)
    try {
      await formsApi.editResponse(formId, response.id, { answers })
      toast.success('回复已更新')
      onSaved()
    } catch (e: any) {
      toast.error(e?.message || '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const updateAnswer = (fieldId: string, value: any) => {
    setAnswers((prev) => ({ ...prev, [fieldId]: value }))
  }

  const renderInput = (field: { id: string; type: string; label: string; config?: Record<string, any> }) => {
    const val = answers[field.id]
    const cfg = field.config || {}

    if (field.type === 'textarea') {
      return (
        <textarea
          className="w-full rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
          rows={3}
          value={typeof val === 'string' ? val : JSON.stringify(val ?? '')}
          onChange={(e) => updateAnswer(field.id, e.target.value)}
        />
      )
    }
    if (field.type === 'number') {
      return (
        <input
          type="number"
          className="w-full rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
          value={val ?? ''}
          min={cfg.min}
          max={cfg.max}
          onChange={(e) => updateAnswer(field.id, e.target.value === '' ? '' : Number(e.target.value))}
        />
      )
    }
    if (field.type === 'select' || field.type === 'radio') {
      const options = cfg.options || []
      return (
        <select
          className="w-full rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
          value={val ?? ''}
          onChange={(e) => updateAnswer(field.id, e.target.value)}
        >
          <option value="">请选择</option>
          {options.map((opt: any) => (
            <option key={opt.value || opt.label} value={opt.value || opt.label}>
              {opt.label}
            </option>
          ))}
        </select>
      )
    }
    // Default: text input
    return (
      <input
        type="text"
        className="w-full rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2 text-[13px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
        value={typeof val === 'string' ? val : (val != null ? String(val) : '')}
        onChange={(e) => updateAnswer(field.id, e.target.value)}
      />
    )
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40" onClick={onClose}>
      <div
        className="w-full max-w-lg max-h-[80vh] overflow-y-auto rounded-2xl border border-[var(--border)] bg-[var(--bg-card)] p-5 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-4 flex items-center justify-between">
          <h3 className="text-[14px] font-semibold text-[var(--text)]">编辑回复 #{response.id}</h3>
          <button onClick={onClose} className="text-[18px] text-[var(--text-3)] hover:text-[var(--text)]">✕</button>
        </div>
        <div className="flex flex-col gap-3">
          {fields.map((f) => (
            <div key={f.id} className="flex flex-col gap-1">
              <label className="text-[12px] font-medium text-[var(--text-2)]">{f.label}</label>
              {renderInput(f)}
            </div>
          ))}
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <button onClick={onClose} className="btn btn-ghost text-[12px]">取消</button>
          <button
            onClick={handleSave}
            disabled={saving}
            className="btn btn-primary text-[12px]"
          >
            {saving ? '保存中…' : '保存'}
          </button>
        </div>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Delete Confirmation Modal
// ---------------------------------------------------------------------------

function DeleteConfirmModal({
  response,
  formId,
  onClose,
  onDeleted,
}: {
  response: FormResponseItem
  formId: number
  onClose: () => void
  onDeleted: () => void
}) {
  const [deleting, setDeleting] = useState(false)

  const handleDelete = async () => {
    setDeleting(true)
    try {
      await formsApi.deleteResponse(formId, response.id)
      toast.success('回复已删除')
      onDeleted()
    } catch (e: any) {
      toast.error(e?.message || '删除失败')
    } finally {
      setDeleting(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40" onClick={onClose}>
      <div
        className="w-full max-w-sm rounded-2xl border border-[var(--border)] bg-[var(--bg-card)] p-5 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <h3 className="text-[14px] font-semibold text-[var(--text)]">确认删除</h3>
        <p className="mt-2 text-[13px] text-[var(--text-2)]">
          确定要删除回复 #{response.id}？此操作不可恢复。
        </p>
        <div className="mt-4 flex justify-end gap-2">
          <button onClick={onClose} className="btn btn-ghost text-[12px]">取消</button>
          <button
            onClick={handleDelete}
            disabled={deleting}
            className="btn bg-red-500/90 text-white text-[12px] hover:bg-red-600"
          >
            {deleting ? '删除中…' : '确定删除'}
          </button>
        </div>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Batch Delete Confirmation Modal
// ---------------------------------------------------------------------------

function BatchDeleteConfirmModal({
  count,
  formId,
  responseIds,
  onClose,
  onDeleted,
}: {
  count: number
  formId: number
  responseIds: number[]
  onClose: () => void
  onDeleted: () => void
}) {
  const [deleting, setDeleting] = useState(false)

  const handleDelete = async () => {
    setDeleting(true)
    try {
      const res = await formsApi.batchDeleteResponses(formId, responseIds)
      toast.success(`已删除 ${res.deleted_count} 条回复`)
      if (res.failed_ids.length > 0) {
        toast.error(`${res.failed_ids.length} 条删除失败`)
      }
      onDeleted()
    } catch (e: any) {
      toast.error(e?.message || '批量删除失败')
    } finally {
      setDeleting(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40" onClick={onClose}>
      <div
        className="w-full max-w-sm rounded-2xl border border-[var(--border)] bg-[var(--bg-card)] p-5 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <h3 className="text-[14px] font-semibold text-[var(--text)]">批量删除</h3>
        <p className="mt-2 text-[13px] text-[var(--text-2)]">
          确定要删除选中的 <b>{count}</b> 条回复？此操作不可恢复。
        </p>
        <div className="mt-4 flex justify-end gap-2">
          <button onClick={onClose} className="btn btn-ghost text-[12px]">取消</button>
          <button
            onClick={handleDelete}
            disabled={deleting}
            className="btn bg-red-500/90 text-white text-[12px] hover:bg-red-600"
          >
            {deleting ? '删除中…' : `确定删除 ${count} 条`}
          </button>
        </div>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Main page
// ---------------------------------------------------------------------------

export default function FormResponsesPage() {
  const { id } = useParams<{ id: string }>()
  const formId = Number(id)
  const navigate = useNavigate()
  const [form, setForm] = useState<FormListItem | null>(null)
  const [responses, setResponses] = useState<FormResponseItem[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [expandedId, setExpandedId] = useState<number | null>(null)
  const [sseConnected, setSseConnected] = useState(false)
  const [departments, setDepartments] = useState<DepartmentNode[]>([])
  const [deptFilter, setDeptFilter] = useState<number | ''>('')
  const lastRequest = useRef(0)

  // P5-3: selection / edit / delete state
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const [editingResponse, setEditingResponse] = useState<FormResponseItem | null>(null)
  const [deletingResponse, setDeletingResponse] = useState<FormResponseItem | null>(null)
  const [showBatchDelete, setShowBatchDelete] = useState(false)
  // P10-2: AI 分析入口（无 Key 隐藏；展开面板分析选中回复或最近 50 条）
  const [aiEnabled, setAiEnabled] = useState(false)
  const [showAiPanel, setShowAiPanel] = useState(false)
  // P10-4: 异常检测 state（扫描结果按 response_id 索引，命中行显示 badge）
  const [anomalies, setAnomalies] = useState<Record<number, AnomalyItem>>({})
  const [scanning, setScanning] = useState(false)
  // P5-2: filter state
  const [filters, setFilters] = useState<FilterState>({
    q: '',
    status: '',
    dateFrom: '',
    dateTo: '',
    fieldFilters: {},
  })
  const debouncedQ = useDebounce(filters.q, 300)
  const prevDebouncedQ = useRef(debouncedQ)
  const prevFilters = useRef(filters)

  const load = useCallback(async (background = false) => {
    const request = ++lastRequest.current
    if (!background) {
      setLoading(true)
      setError('')
    }
    try {
      const [formRes, respRes] = await Promise.all([
        formsApi.get(formId),
        formsApi.listResponses(formId, {
          limit: PAGE_SIZE,
          offset: (page - 1) * PAGE_SIZE,
          q: debouncedQ || undefined,
          status: filters.status || undefined,
          date_from: filters.dateFrom || undefined,
          date_to: filters.dateTo || undefined,
          fieldFilters: Object.keys(filters.fieldFilters).length > 0 ? filters.fieldFilters : undefined,
          // P9-5: 部门筛选（'' = 全部）
          department_id: deptFilter !== '' ? (deptFilter as number) : undefined,
        }),
      ])
      if (request !== lastRequest.current) return
      setError('')
      setForm(formRes)
      setResponses(respRes.items)
      const nextTotal = respRes.meta?.total_count ?? respRes.total
      setTotal(nextTotal)
      setSelectedIds(prev => background
        ? new Set(respRes.items.filter(item => prev.has(item.id)).map(item => item.id))
        : new Set())
      return nextTotal
    } catch (e: any) {
      if (request === lastRequest.current && !background) setError(e?.message || '加载失败')
    } finally {
      if (request === lastRequest.current) setLoading(false)
    }
  }, [formId, page, debouncedQ, filters.status, filters.dateFrom, filters.dateTo, filters.fieldFilters, deptFilter])

  useEffect(() => { load() }, [load])

  // 加载部门树（用于筛选下拉，P9-5）
  useEffect(() => {
    departmentsApi.list().then(setDepartments).catch(() => {})
  }, [])

  // P10-2: AI 可用性探测（无 Key 时隐藏「AI 分析」按钮）
  useEffect(() => {
    aiApi.status().then((s) => setAiEnabled(s.enabled)).catch(() => setAiEnabled(false))
  }, [])

  // P8-5: 下拉刷新状态（仅列表滚动置顶时启用，防与纵向滚动冲突）
  const [pullState, setPullState] = useState<'idle' | 'pulling' | 'refreshing'>('idle')
  const [pullOffset, setPullOffset] = useState(0)
  const pullStartRef = useRef<number | null>(null)
  const pullArmedRef = useRef(false) // 本次触摸是否已判定为下拉手势（防抖动误触）

  const finishPull = useCallback((clientY: number) => {
    const startY = pullStartRef.current
    pullStartRef.current = null
    if (startY === null || pullState === 'refreshing') return
    const dy = clientY - startY
    if (pullArmedRef.current && shouldTriggerRefresh(true, dy)) {
      setPullState('refreshing')
      setPullOffset(PULL_REFRESH_THRESHOLD_PX)
      load().finally(() => {
        setPullState('idle')
        setPullOffset(0)
      })
    } else {
      setPullState('idle')
      setPullOffset(0)
    }
    pullArmedRef.current = false
  }, [pullState, load])

  const onTouchStart = useCallback((e: React.TouchEvent) => {
    if (pullState === 'refreshing') return
    if (e.touches.length !== 1) return
    // 仅当列表滚动置顶时才进入下拉跟踪（防与滚动冲突）
    const scroller = document.querySelector('main.overflow-auto') as HTMLElement | null
    const atTop = !scroller || scroller.scrollTop <= 0
    if (!atTop) return
    pullStartRef.current = e.touches[0].clientY
    pullArmedRef.current = false
  }, [pullState])

  const onTouchMove = useCallback((e: React.TouchEvent) => {
    const startY = pullStartRef.current
    if (startY === null || e.touches.length !== 1) return
    const dy = e.touches[0].clientY - startY
    if (dy <= 0) {
      // 回到起点以上：取消武装，让位给正常滚动
      pullStartRef.current = null
      pullArmedRef.current = false
      setPullState('idle')
      setPullOffset(0)
      return
    }
    pullArmedRef.current = true
    setPullState('pulling')
    setPullOffset(pullIndicatorOffset(dy))
  }, [])

  const onTouchEnd = useCallback((e: React.TouchEvent) => {
    finishPull(e.changedTouches[0].clientY)
  }, [finishPull])
  const onTouchCancel = useCallback(() => {
    pullStartRef.current = null
    pullArmedRef.current = false
    setPullState('idle')
    setPullOffset(0)
  }, [])
  const swipeHandlers = { onTouchStart, onTouchMove, onTouchEnd, onTouchCancel }

  // P5-2: 筛选变化时重置到第一页
  useEffect(() => {
    if (
      prevDebouncedQ.current !== debouncedQ ||
      prevFilters.current !== filters
    ) {
      setPage(1)
      prevDebouncedQ.current = debouncedQ
      prevFilters.current = filters
    }
  }, [debouncedQ, filters])

  // SSE 首次连接也会重放历史。合并同一批事件，让服务端按当前筛选和分页计算总数。
  const refreshIfMissing = useEffectEvent(async (ids: Set<number>) => {
    for (const response of responses) ids.delete(response.id)
    if (!ids.size) return
    const background = !!form && !loading
    const count = await load(background)
    if (background && count !== undefined && count > total) toast.success('收到新回复')
  })
  useEffect(() => {
    if (!formId) return
    const pending = new Set<number>()
    let timer: ReturnType<typeof setTimeout> | undefined
    const disconnect = connectSse((event: SseEvent) => {
      if (event.type !== 'form_response.created' || event.data.form_id !== formId) return
      pending.add(event.data.response_id)
      if (timer !== undefined) return
      timer = setTimeout(() => {
        timer = undefined
        void refreshIfMissing(pending)
        pending.clear()
      }, 150)
    }, {
      onStatusChange: (status) => setSseConnected(status === 'open'),
    })
    return () => {
      clearTimeout(timer)
      disconnect()
    }
  }, [formId])

  // Selection helpers
  const toggleSelect = (id: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  // P10-4: 异常检测扫描（空 response_ids = 全量，上限 2000 条由后端控制）
  const runAnomalyScan = async () => {
    setScanning(true)
    try {
      const res = await formAnomalyApi.scan(formId)
      const map: Record<number, AnomalyItem> = {}
      for (const a of res.anomalies) map[a.response_id] = a
      setAnomalies(map)
      if (res.anomalies.length === 0) {
        toast.info(`已扫描 ${res.scanned_count} 条回复，未发现异常`)
      } else {
        toast.success(`已扫描 ${res.scanned_count} 条回复，发现 ${res.anomalies.length} 条异常${res.ai_enabled ? '（AI 复核）' : ''}`)
      }
    } catch (e: any) {
      toast.error(e?.message || '异常检测失败')
    } finally {
      setScanning(false)
    }
  }

  const toggleSelectAll = () => {
    if (selectedIds.size === responses.length) {
      setSelectedIds(new Set())
    } else {
      setSelectedIds(new Set(responses.map((r) => r.id)))
    }
  }

  const isAllSelected = responses.length > 0 && selectedIds.size === responses.length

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
    <div className="flex h-full flex-col gap-4 p-5" {...swipeHandlers}>
      {/* P8-5: 下拉刷新指示器（纯 CSS：旋转箭头 + 松手刷新/刷新中文案） */}
      {pullState !== 'idle' && (
        <div
          className="flex items-center justify-center overflow-hidden"
          style={{
            height: pullOffset,
            transition: pullState === 'pulling' ? 'none' : 'height 200ms ease-out',
          }}
        >
          <span
            className={`flex items-center gap-2 text-[12px] ${
              pullState === 'refreshing' ? 'text-[var(--accent)]' : 'text-[var(--text-3)]'
            }`}
          >
            <svg
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              aria-hidden
              className={pullState === 'refreshing' ? 'animate-spin' : ''}
              style={
                pullState === 'pulling'
                  ? { transform: `rotate(${Math.min(pullOffset / PULL_REFRESH_THRESHOLD_PX, 1) * 180}deg)` }
                  : undefined
              }
            >
              <path d="M21 12a9 9 0 11-3-6.7" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
              <path d="M21 3v6h-6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            {pullState === 'refreshing' ? '刷新中…' : (pullOffset >= PULL_REFRESH_THRESHOLD_PX ? '松手刷新' : '下拉刷新')}
          </span>
        </div>
      )}

      {/* Header */}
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
        <div className="flex items-center gap-2">
          {form && aiEnabled && (
            <button
              onClick={() => setShowAiPanel((v) => !v)}
              className="btn btn-ghost text-[12px]"
              title={selectedIds.size > 0 ? `分析选中的 ${selectedIds.size} 条回复` : '分析最近 50 条回复'}
            >
              ✨ AI 分析
            </button>
          )}
          {form && (
            <a
              href={formsApi.exportCsvUrl(formId)}
              target="_blank"
              rel="noopener noreferrer"
              onClick={(e) => {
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
          {form && (
            <button
              onClick={() => navigate(`/forms/${formId}/usage`)}
              className="btn btn-ghost text-[12px]"
            >
              使用统计
            </button>
          )}
        </div>
      </div>

      {/* P10-2: AI 分析面板（选中回复则分析选中，否则最近 50 条） */}
      {showAiPanel && (
        <FormAiAnalysisPanel
          formId={formId}
          responseIds={Array.from(selectedIds)}
          onClose={() => setShowAiPanel(false)}
        />
      )}

      {/* P5-2: Filter bar */}
      <FilterBar
        form={form}
        filters={filters}
        onFiltersChange={setFilters}
        totalCount={total}
      />

      {/* P5-3: Batch action bar */}
      {selectedIds.size > 0 && (
        <div className="flex items-center gap-3 rounded-xl border border-[var(--accent)]/30 bg-[var(--accent)]/5 px-4 py-2">
          <span className="text-[12px] text-[var(--text-2)]">
            已选中 <b>{selectedIds.size}</b> 条
          </span>
          <button
            onClick={() => setShowBatchDelete(true)}
            className="btn bg-red-500/90 text-white text-[11px] hover:bg-red-600"
          >
            批量删除
          </button>
          <button
            onClick={() => setSelectedIds(new Set())}
            className="btn btn-ghost text-[11px]"
          >
            取消选择
          </button>
        </div>
      )}

      {/* Stats panel (collapsible) */}
      {total > 0 && <ResponseStatsPanel formId={formId} total={total} />}

      {/* 部门筛选 + 部门统计入口 */}
      <div className="flex items-center gap-3">
        {departments.length > 0 && (
          <select
            value={deptFilter}
            onChange={(e) => {
              setDeptFilter(e.target.value === '' ? '' : Number(e.target.value))
              setPage(1)
            }}
            className="input h-8 w-48 text-[12px]"
          >
            <option value="">全部部门</option>
            {departments.map((d) => (
              <option key={d.id} value={d.id}>{d.path}</option>
            ))}
          </select>
        )}
        <Link
          to={`/forms/${formId}/departments`}
          className="btn btn-ghost text-[12px]"
        >
          📊 部门统计
        </Link>
        {/* P10-4: 异常检测入口（扫描后命中行显示 badge） */}
        <button
          onClick={runAnomalyScan}
          disabled={scanning || total === 0}
          className="btn btn-ghost text-[12px] disabled:opacity-40"
          title="本地规则检测异常回复（离群/垃圾/重复/刷票），已配置 AI 时自动二次复核"
        >
          {scanning ? '🔍 检测中…' : anomalies && Object.keys(anomalies).length > 0 ? `⚠️ 异常检测（${Object.keys(anomalies).length}）` : '🔍 异常检测'}
        </button>
      </div>

      {/* Response list */}
      {!loading && responses.length === 0 && (
        <EmptyState title="暂无回复" description="表单发布后，用户提交的回复将显示在这里" />
      )}

      {responses.length > 0 && (
        <div className="flex flex-col gap-2">
          {/* Select-all header */}
          <div className="flex items-center gap-3 px-4 py-1">
            <input
              type="checkbox"
              checked={isAllSelected}
              onChange={toggleSelectAll}
              className="h-3.5 w-3.5 accent-[var(--accent)]"
            />
            <span className="text-[11px] text-[var(--text-3)]">
              {isAllSelected ? '取消全选' : '全选本页'}
            </span>
          </div>

          {responses.map((r) => (
            <div
              key={r.id}
              className={`rounded-xl border bg-[var(--bg-card)] transition-colors ${
                selectedIds.has(r.id)
                  ? 'border-[var(--accent)]/50 bg-[var(--accent)]/5'
                  : 'border-[var(--border)] hover:border-[var(--accent)]/30'
              }`}
            >
              <div className="flex items-center px-4 py-3">
                {/* Checkbox */}
                <input
                  type="checkbox"
                  checked={selectedIds.has(r.id)}
                  onChange={() => toggleSelect(r.id)}
                  className="mr-3 h-3.5 w-3.5 shrink-0 accent-[var(--accent)]"
                />

                {/* Expand trigger */}
                <button
                  onClick={() => setExpandedId(expandedId === r.id ? null : r.id)}
                  className="flex flex-1 items-center justify-between text-left"
                >
                  <div className="flex items-center gap-3">
                    <span className="text-[12px] text-[var(--text-3)]">#{r.id}</span>
                    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${
                      r.status === 'pending_approval'
                        ? 'bg-amber-50 text-amber-600 dark:bg-amber-900/20 dark:text-amber-400'
                        : r.status === 'rejected'
                        ? 'bg-red-50 text-red-600 dark:bg-red-900/20 dark:text-red-400'
                        : 'bg-[var(--bg2)] text-[var(--text-2)]'
                    }`}>
                      {r.status === 'pending_approval' && (
                        <span className="inline-block h-1.5 w-1.5 rounded-full bg-amber-500 animate-pulse" />
                      )}
                      {statusOptions.find((opt) => opt.value === r.status)?.label ?? (r.status || '—')}
                    </span>
                    {r.department_id && (
                      <span className="text-[11px] text-[var(--accent)]">
                        部门#{r.department_id}
                      </span>
                    )}
                    {/* P10-4: 异常检测命中 badge（hover/focus 展示 reasons） */}
                    {anomalies[r.id] && <FormAnomalyBadge anomaly={anomalies[r.id]} />}
                  </div>
                  <span className="text-[11px] text-[var(--text-3)]">{fmtTime(r.created_at)}</span>
                </button>

                {/* Action buttons */}
                <div className="ml-3 flex items-center gap-1 shrink-0">
                  {r.status === 'submitted' && (
                    <button
                      onClick={() => setEditingResponse(r)}
                      className="rounded px-2 py-1 text-[11px] text-[var(--accent)] hover:bg-[var(--accent)]/10"
                      title="编辑回复"
                    >
                      编辑
                    </button>
                  )}
                  <button
                    onClick={() => setDeletingResponse(r)}
                    className="rounded px-2 py-1 text-[11px] text-red-400 hover:bg-red-500/10"
                    title="删除回复"
                  >
                    删除
                  </button>
                </div>
              </div>

              {expandedId === r.id && (
                <div className="border-t border-[var(--border)] px-4 py-3">
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {fields.map((f: any) => {
                      const val = r.answers?.[f.id]
                      return (
                        <div key={f.id} className="flex flex-col gap-0.5">
                          <span className="text-[11px] text-[var(--text-3)]">{f.label}</span>
                          <span className="text-[12px] text-[var(--text)]">
                            {val === '[ENCRYPTED]' ? (
                              <span className="inline-flex items-center gap-1 rounded bg-amber-500/10 px-1.5 py-0.5 text-[11px] text-amber-400">
                                🔒 敏感数据
                              </span>
                            ) : val != null ? (typeof val === 'object' ? JSON.stringify(val) : String(val)) : '（未填写）'}
                          </span>
                        </div>
                      )
                    })}
                    {/* 匿名模式下不显示 IP/UA/用户信息 */}
                    {!form?.settings?.anonymous_mode && (
                      <>
                        {(r as any).respondent_ip && (
                          <div className="flex flex-col gap-0.5">
                            <span className="text-[11px] text-[var(--text-3)]">IP 地址</span>
                            <span className="text-[12px] text-[var(--text)]">{(r as any).respondent_ip}</span>
                          </div>
                        )}
                        {(r as any).respondent_ua && (
                          <div className="flex flex-col gap-0.5 sm:col-span-2">
                            <span className="text-[11px] text-[var(--text-3)]">浏览器</span>
                            <span className="text-[11px] text-[var(--text)] break-all">{(r as any).respondent_ua}</span>
                          </div>
                        )}
                      </>
                    )}
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Pagination */}
      {/* Pagination */}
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

      {/* P5-3: Modals */}
      {editingResponse && (
        <EditResponseModal
          response={editingResponse}
          fields={fields}
          formId={formId}
          onClose={() => setEditingResponse(null)}
          onSaved={() => { setEditingResponse(null); load() }}
        />
      )}
      {deletingResponse && (
        <DeleteConfirmModal
          response={deletingResponse}
          formId={formId}
          onClose={() => setDeletingResponse(null)}
          onDeleted={() => { setDeletingResponse(null); load() }}
        />
      )}
      {showBatchDelete && (
        <BatchDeleteConfirmModal
          count={selectedIds.size}
          formId={formId}
          responseIds={Array.from(selectedIds)}
          onClose={() => setShowBatchDelete(false)}
          onDeleted={() => { setShowBatchDelete(false); load() }}
        />
      )}
    </div>
  )
}
