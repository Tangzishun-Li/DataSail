/** 部门统计页（Run65 Phase 9-5）。
 *
 * 按部门维度的回复统计：饼图/柱状图展示各部门回复占比。
 */
import { useEffect, useState, useCallback } from 'react'
import { useParams, Link } from 'react-router-dom'
import { formsApi } from '../api/client'
import { api } from '../api/client'
import type { DepartmentNode } from '../components/DepartmentTree'
import DepartmentTree from '../components/DepartmentTree'

interface DeptStat {
  department_id: number | null
  department_name: string
  response_count: number
}

export default function DepartmentStatsPage() {
  const { id } = useParams<{ id: string }>()
  const formId = Number(id)
  const [formName, setFormName] = useState('')
  const [stats, setStats] = useState<DeptStat[]>([])
  const [departments, setDepartments] = useState<DepartmentNode[]>([])
  const [loading, setLoading] = useState(true)
  const [selectedDept, setSelectedDept] = useState<DepartmentNode | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [formRes, deptTree, deptStats] = await Promise.all([
        formsApi.get(formId),
        api<DepartmentNode[]>('/api/departments'),
        api<DeptStat[]>(`/api/departments/stats?form_id=${formId}`),
      ])
      setFormName(formRes.title || formRes.name)
      setDepartments(deptTree)
      setStats(deptStats)
    } catch {
      // silently fail
    } finally {
      setLoading(false)
    }
  }, [formId])

  useEffect(() => {
    load()
  }, [load])

  const totalResponses = stats.reduce((s, st) => s + st.response_count, 0)
  const maxCount = Math.max(...stats.map((s) => s.response_count), 1)

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center">
        <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col gap-4 p-5">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <Link
            to={`/forms/${formId}/responses`}
            className="text-[12px] text-[var(--accent)] hover:underline"
          >
            ← 返回回复
          </Link>
          <div>
            <h1 className="text-[15px] font-semibold text-[var(--text)]">
              {formName} — 部门统计
            </h1>
            <p className="mt-0.5 text-[12px] text-[var(--text-3)]">
              共 {totalResponses} 条回复，{stats.length} 个部门
            </p>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {/* 左侧：部门树 */}
        <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
          <h3 className="mb-3 text-[13px] font-medium text-[var(--text)]">
            📊 部门列表
          </h3>
          <DepartmentTree
            data={departments}
            selectedId={selectedDept?.id ?? null}
            onSelect={setSelectedDept}
            selectable
          />
        </div>

        {/* 右侧：统计图表 */}
        <div className="lg:col-span-2">
          {stats.length === 0 ? (
            <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-8 text-center text-[13px] text-[var(--text-3)]">
              暂无部门统计数据
            </div>
          ) : (
            <div className="rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4">
              <h3 className="mb-4 text-[13px] font-medium text-[var(--text)]">
                各部门回复占比
              </h3>
              <div className="flex flex-col gap-3">
                {stats.map((st) => {
                  const pct = totalResponses > 0
                    ? ((st.response_count / totalResponses) * 100).toFixed(1)
                    : '0'
                  return (
                    <div key={st.department_name} className="flex items-center gap-3">
                      <span className="w-28 shrink-0 truncate text-[12px] text-[var(--text-2)]" title={st.department_name}>
                        {st.department_name}
                      </span>
                      <div className="relative h-6 flex-1 overflow-hidden rounded bg-[var(--bg2)]">
                        <div
                          className="absolute inset-y-0 left-0 rounded bg-[var(--accent)]/70 transition-[width]"
                          style={{ width: `${(st.response_count / maxCount) * 100}%` }}
                        />
                      </div>
                      <span className="w-16 shrink-0 text-right text-[11px] text-[var(--text-3)]">
                        {st.response_count} ({pct}%)
                      </span>
                    </div>
                  )
                })}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
