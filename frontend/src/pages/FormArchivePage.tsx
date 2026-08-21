// Run65-P5-6：表单回复数据归档
// 路由：/forms/:id/archive → FormArchivePage
// 功能：日期范围选择 + 预览/执行归档 + 归档文件列表
import { useEffect, useState, useCallback } from 'react'
import { useParams, Link } from 'react-router-dom'
import { formsApi } from '../api/client'
import { toast } from '../lib/toast'
import EmptyState from '../components/EmptyState'

/* ── Types ── */

interface ArchiveFile {
  filename: string
  size: number
  archived_at: string
  count: number
}

/* ── Helpers ── */

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function fmtTime(iso: string): string {
  if (!iso || iso === 'unknown') return '—'
  try {
    return new Date(iso).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' })
  } catch {
    return iso
  }
}

/* ── Main Component ── */

export default function FormArchivePage() {
  const { id } = useParams<{ id: string }>()
  const formId = Number(id)

  const [formName, setFormName] = useState('')
  const [dateBefore, setDateBefore] = useState(() => {
    // 默认归档 30 天前的数据
    const d = new Date()
    d.setDate(d.getDate() - 30)
    return d.toISOString().slice(0, 10)
  })
  const [cleanup, setCleanup] = useState(false)
  const [loading, setLoading] = useState(false)
  const [archives, setArchives] = useState<ArchiveFile[]>([])
  const [archivesLoading, setArchivesLoading] = useState(true)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [lastResult, setLastResult] = useState<{ archived_count: number; file_path: string; deleted_count?: number } | null>(null)

  // 加载表单信息 + 归档列表
  const loadArchives = useCallback(async () => {
    setArchivesLoading(true)
    try {
      const [formRes, archivesRes] = await Promise.all([
        formsApi.get(formId),
        formsApi.listArchives(formId),
      ])
      setFormName(formRes.title || formRes.name)
      setArchives(archivesRes.items || [])
    } catch (err: any) {
      toast.error(err?.message || '加载失败')
    } finally {
      setArchivesLoading(false)
    }
  }, [formId])

  useEffect(() => { loadArchives() }, [loadArchives])

  // 执行归档
  const handleArchive = async () => {
    if (!dateBefore) {
      toast.error('请选择截止日期')
      return
    }
    setLoading(true)
    setConfirmOpen(false)
    try {
      const result = await formsApi.archive(formId, { date_before: dateBefore, cleanup })
      setLastResult(result)
      toast.success(`归档完成：${result.archived_count} 条记录${cleanup && result.deleted_count ? `，已删除 ${result.deleted_count} 条` : ''}`)
      loadArchives()
    } catch (err: any) {
      toast.error(err?.message || '归档失败')
    } finally {
      setLoading(false)
    }
  }

  // 删除归档文件
  const handleDeleteArchive = async (filename: string) => {
    if (!confirm(`确定删除归档文件 ${filename}？此操作不可恢复。`)) return
    try {
      await formsApi.deleteArchive(formId, filename)
      toast.success('已删除')
      loadArchives()
    } catch (err: any) {
      toast.error(err?.message || '删除失败')
    }
  }

  // 下载归档文件
  const handleDownloadArchive = (filename: string) => {
    const a = document.createElement('a')
    a.href = `/storage/archives/${filename}`
    a.download = filename
    a.click()
  }

  return (
    <div className="mx-auto max-w-4xl p-6">
      {/* 面包屑 + 标题 */}
      <div className="mb-6 flex items-center gap-3">
        <Link to={`/forms/${formId}/edit`} className="text-[var(--text-3)] hover:text-[var(--text)] text-sm">
          ← 返回编辑
        </Link>
        <span className="text-[var(--text-3)]">/</span>
        <h1 className="text-lg font-semibold text-[var(--text)]">数据归档</h1>
        {formName && <span className="text-sm text-[var(--text-3)]">· {formName}</span>}
      </div>

      {/* 归档配置 */}
      <div className="rounded-xl border border-[var(--border)] bg-[var(--bg)] p-5 mb-6">
        <h2 className="text-sm font-medium text-[var(--text)] mb-4">归档配置</h2>
        <div className="flex flex-wrap items-end gap-4">
          <div className="flex flex-col gap-1">
            <label className="text-[11px] text-[var(--text-3)]">归档 X 之前的数据</label>
            <input
              type="date"
              value={dateBefore}
              onChange={(e) => setDateBefore(e.target.value)}
              className="h-8 rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 text-[13px] text-[var(--text)] focus:outline-none focus:ring-1 focus:ring-[var(--accent)]"
            />
          </div>
          <label className="flex items-center gap-2 cursor-pointer h-8">
            <input
              type="checkbox"
              checked={cleanup}
              onChange={(e) => setCleanup(e.target.checked)}
              className="accent-[var(--accent)]"
            />
            <span className="text-[13px] text-[var(--text-2)]">归档后物理删除</span>
          </label>
          <button
            type="button"
            onClick={() => setConfirmOpen(true)}
            disabled={loading || !dateBefore}
            className="btn btn-primary h-8 px-4 text-[13px] disabled:opacity-50"
          >
            {loading ? '归档中...' : '执行归档'}
          </button>
        </div>

        {/* 最近结果 */}
        {lastResult && (
          <div className="mt-4 rounded-lg bg-[var(--bg2)] p-3 text-[12px] text-[var(--text-2)]">
            已归档 <b className="text-[var(--text)]">{lastResult.archived_count}</b> 条记录
            {lastResult.deleted_count ? `，已删除 ${lastResult.deleted_count} 条` : ''}
          </div>
        )}
      </div>

      {/* 归档文件列表 */}
      <div className="rounded-xl border border-[var(--border)] bg-[var(--bg)] p-5">
        <h2 className="text-sm font-medium text-[var(--text)] mb-4">归档文件</h2>
        {archivesLoading ? (
          <div className="text-center py-8 text-[var(--text-3)] text-sm">加载中...</div>
        ) : archives.length === 0 ? (
          <EmptyState icon="📦" title="暂无归档文件" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-[13px]">
              <thead>
                <tr className="border-b border-[var(--border)] text-left text-[var(--text-3)]">
                  <th className="pb-2 font-medium">文件名</th>
                  <th className="pb-2 font-medium">记录数</th>
                  <th className="pb-2 font-medium">大小</th>
                  <th className="pb-2 font-medium">归档时间</th>
                  <th className="pb-2 font-medium text-right">操作</th>
                </tr>
              </thead>
              <tbody>
                {archives.map((a) => (
                  <tr key={a.filename} className="border-b border-[var(--border)] last:border-0 hover:bg-[var(--bg2)]">
                    <td className="py-2.5 text-[var(--text)] font-mono text-[12px]">{a.filename}</td>
                    <td className="py-2.5 text-[var(--text-2)]">{a.count} 条</td>
                    <td className="py-2.5 text-[var(--text-2)]">{formatBytes(a.size)}</td>
                    <td className="py-2.5 text-[var(--text-3)]">{fmtTime(a.archived_at)}</td>
                    <td className="py-2.5 text-right">
                      <button
                        onClick={() => handleDownloadArchive(a.filename)}
                        className="text-[var(--accent)] hover:underline text-[12px] mr-3"
                      >
                        下载
                      </button>
                      <button
                        onClick={() => handleDeleteArchive(a.filename)}
                        className="text-red-500 hover:underline text-[12px]"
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
      </div>

      {/* 确认弹窗 */}
      {confirmOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
          <div className="rounded-xl bg-[var(--bg)] border border-[var(--border)] p-6 w-96 shadow-xl">
            <h3 className="text-[15px] font-semibold text-[var(--text)] mb-3">确认归档</h3>
            <p className="text-[13px] text-[var(--text-2)] mb-2">
              将归档 <b>{dateBefore}</b> 之前的所有回复数据。
            </p>
            {cleanup && (
              <p className="text-[13px] text-red-500 mb-2">
                ⚠️ 已开启物理删除，归档后原始记录将从数据库中删除。
              </p>
            )}
            <p className="text-[13px] text-[var(--text-3)] mb-4">
              归档文件将保存为 JSON，可在下方列表中下载。
            </p>
            <div className="flex justify-end gap-2">
              <button
                onClick={() => setConfirmOpen(false)}
                className="h-8 px-4 rounded-lg text-[13px] text-[var(--text-2)] hover:bg-[var(--bg2)]"
              >
                取消
              </button>
              <button
                onClick={handleArchive}
                className="h-8 px-4 rounded-lg text-[13px] font-medium bg-[var(--accent)] text-white hover:opacity-90"
              >
                确认归档
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
