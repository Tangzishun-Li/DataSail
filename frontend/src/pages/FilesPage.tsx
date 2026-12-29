import { Fragment, lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import type { FileInfoTab, ImportAsset } from '../components/FileInfoDialog'
import { ApiError, filesApi, getMe } from '../api/client'
import EmptyState from '../components/EmptyState'
import FileReplacementDialog from '../components/FileReplacementDialog'
import FileUsageImpact from '../components/FileUsageImpact'
import { ImportOverlay } from '../components/ImportEntry'
import { ActionSheet } from '../components/ActionSheet'
import { BatchActionBar } from '../components/BatchActionBar'
import { CardGrid } from '../components/CardGrid'
import { MobilePageHeader } from '../components/MobilePageHeader'
import { CardListSkeleton, LoadError, TableSkeleton } from '../components/Skeleton'
import { ConfirmDialog, Modal } from '../components/ui'
import { useIsMobile } from '../lib/mobile'
import { StaggerRows } from '../lib/motion'
import { toast } from '../lib/toast'
import { fmtTime } from '../lib/time'
import type { FileAsset, FileBatchDeleteResult, FileRefs, FileStats } from '../types'

/** 文件大小人性化：B / KB / MB（保留 1 位小数） */
function fmtSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

/** 小写扩展名（含点）；无扩展名返回空串（Run50-B 重命名/替换校验用） */
function extOf(name: string): string {
  const i = name.lastIndexOf('.')
  return i >= 0 ? name.slice(i).toLowerCase() : ''
}

const FileInfoDialog = lazy(() => import('../components/FileInfoDialog'))

/** 同一流程的草稿和多个发布版本引用时只计一次。 */
function RefBadge({ count }: { count: number }) {
  if (count > 0) {
    return (
      <span
        data-testid="file-ref-badge"
        data-refs={count}
        title="按流程去重，统计可见草稿和所有保留的发布版本的直接引用"
        className="badge badge-blue inline-flex shrink-0 items-center gap-1 whitespace-nowrap"
      >
        <span className="h-1.5 w-1.5 rounded-full bg-current" />
        {count} 个流程直接引用
      </span>
    )
  }
  return (
    <span data-testid="file-ref-badge" data-refs={0} title="未发现可见草稿或保留的发布版本直接引用" className="badge inline-flex shrink-0 items-center gap-1 whitespace-nowrap">
      <span className="h-1.5 w-1.5 rounded-full bg-current opacity-60" />
      无直接引用
    </span>
  )
}

/** M4 手机形态：扩展名三色类型图标（xlsx=绿 / csv=蓝 / xlsm=紫，沿用现有状态色 token 口径） */
const FILE_ICON_STYLES: Record<string, { fg: string; bg: string; label: string }> = {
  xlsx: { fg: '#4ade80', bg: 'color-mix(in srgb, #4ade80 14%, transparent)', label: 'XLSX' },
  xls: { fg: '#4ade80', bg: 'color-mix(in srgb, #4ade80 14%, transparent)', label: 'XLS' },
  csv: { fg: 'var(--text-info, #60a5fa)', bg: 'color-mix(in srgb, #60a5fa 14%, transparent)', label: 'CSV' },
  xlsm: { fg: '#c084fc', bg: 'color-mix(in srgb, #c084fc 16%, transparent)', label: 'XLSM' },
}
function fileIconStyle(ext: string) {
  return FILE_ICON_STYLES[ext.slice(1)] ?? { fg: 'var(--text-3)', bg: 'var(--bg-hover)', label: (ext.slice(1) || 'FILE').toUpperCase() }
}
function FileIcon({ name }: { name: string }) {
  const s = fileIconStyle(extOf(name))
  return (
    <span
      aria-hidden
      className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[10px] text-[9px] font-bold tracking-wide"
      style={{ color: s.fg, background: s.bg }}
    >
      {s.label.length > 4 ? s.label.slice(0, 4) : s.label}
    </span>
  )
}

/* ---------- Run49-A 文件列表排序（服务端 sort/order 参数；三态循环 升序→降序→取消） ---------- */
type FileSortKey = 'filename' | 'created_at' | 'size'
type FileSortDir = 'asc' | 'desc'
type FileSortState = { key: FileSortKey; dir: FileSortDir } | null
const FILE_SORT_COLUMNS: { key: FileSortKey; label: string }[] = [
  { key: 'filename', label: '文件名' },
  { key: 'created_at', label: '上传时间' },
  { key: 'size', label: '大小' },
]

/** 排序条按钮（Run35-E 流程列表 / Run25-D 数据源列表同款交互：点击 升序→降序→取消 循环） */
function FileSortBar({ sort, onToggle }: { sort: FileSortState; onToggle: (k: FileSortKey) => void }) {
  return (
    <div data-testid="files-sort-bar" className="flex flex-wrap items-center gap-1.5">
      <span className="mr-1 text-[11px] text-[var(--text-3)]">排序</span>
      {FILE_SORT_COLUMNS.map((col) => {
        const active = sort?.key === col.key
        const dir = active ? sort!.dir : null
        const sortLabel = active ? `，当前${dir === 'asc' ? '升序' : '降序'}` : ''
        return (
          <button
            key={col.key}
            type="button"
            data-testid={`files-sort-${col.key}`}
            onClick={() => onToggle(col.key)}
            aria-label={`按${col.label}排序${sortLabel}`}
            aria-pressed={active}
            title={
              !active
                ? `按${col.label}排序`
                : dir === 'asc'
                  ? `按${col.label}排序（当前升序，再次点击降序）`
                  : `按${col.label}排序（当前降序，再次点击取消）`
            }
            className={`inline-flex cursor-pointer select-none items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] transition-colors ${
              active
                ? 'border-[var(--accent)] bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] text-[var(--accent)]'
                : 'border-[var(--border)] bg-[var(--bg-card)] text-[var(--text-2)] hover:border-[var(--text-3)]'
            }`}
          >
            {col.label}
            {active && (
              <span
                aria-label={`排序指示：按${col.label}${dir === 'asc' ? '升序' : '降序'}`}
                className="text-[9px] leading-none text-[var(--accent)]"
              >
                {dir === 'asc' ? '▲' : '▼'}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}

function DeleteFileDialog({ file, onClose, onRefresh }: {
  file: FileAsset
  onClose: () => void
  onRefresh: () => void
}) {
  const [refs, setRefs] = useState<FileRefs | null>(null)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [busy, setBusy] = useState(false)
  const submitting = useRef(false)
  const mounted = useRef(true)

  useEffect(() => {
    mounted.current = true
    const controller = new AbortController()
    void filesApi.refs(file.id, controller.signal).then(data => {
      if (controller.signal.aborted) return
      if (data.current && data.current.id !== file.id) throw new Error('文件信息不一致，请重新核对。')
      setRefs(data)
    }).catch((err: unknown) => {
      if (!controller.signal.aborted) setError(err instanceof Error ? err.message : '暂时无法核对引用')
    })
    return () => {
      mounted.current = false
      controller.abort()
    }
  }, [file.id, attempt])

  const current = refs?.current ?? file
  const force = !!refs && refs.total > 0
  const close = () => { if (!submitting.current) onClose() }
  const retry = () => {
    setError('')
    setRefs(null)
    setAttempt(value => value + 1)
  }
  const remove = async () => {
    if (submitting.current || !refs) return
    submitting.current = true
    setBusy(true)
    try {
      await filesApi.remove(file.id, force, refs.revision)
      if (!mounted.current) return
      toast.success(force ? `已强制删除文件「${current.filename}」（引用它的流程运行时将报错）` : `已删除文件「${current.filename}」`)
      onClose()
    } catch (err: unknown) {
      if (!mounted.current) return
      if (err instanceof ApiError && err.status === 409) {
        // 只刷新影响清单，禁止沿用旧确认自动重发 DELETE。
        setConflict(true)
        retry()
      } else {
        const uncertain = !(err instanceof ApiError) || err.kind !== 'http' || err.status >= 500
        toast.error(uncertain ? '无法确认删除结果，请核对文件列表。' : `删除失败：${err.message}`)
        onClose()
      }
    } finally {
      submitting.current = false
      if (mounted.current) {
        setBusy(false)
        onRefresh()
      }
    }
  }
  return (
    <Modal title="删除文件" width={680} onClose={close} footer={
      <>
        <button type="button" className="btn" disabled={busy} onClick={close}>取消</button>
        <button type="button" className="btn btn-danger" disabled={!refs || busy} onClick={remove}>
          {busy ? '删除中…' : force ? '强制删除' : '删除'}
        </button>
      </>
    }>
      <div className="space-y-3 text-[13px] leading-relaxed text-(--text-2) [overflow-wrap:anywhere]">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="mr-auto font-semibold text-(--text)">{current.filename} · #{current.id}</span>
          <span className="tnum">{fmtSize(current.size)}</span>
          {current.updated_at && <span>更新于 {fmtTime(current.updated_at)}</span>}
        </div>
        {conflict && <p role="alert" className="rounded-lg bg-(--warn-soft) p-3 text-(--text-warn)">文件或引用已变化，本次删除已取消。请重新核对。</p>}
        {error ? <LoadError compact message={error} onRetry={retry} /> : !refs ? (
          <div role="status">
            正在核对引用…
            <TableSkeleton rows={2} cols={3} />
          </div>
        ) : (
          <>
            <p className="text-(--text-danger)">
              删除后不可恢复。
              {force && <>流程和引用配置将保留，相关流程、定时任务和 API 可能运行失败，包括按版本号调用的历史接口。</>}
            </p>
            <FileUsageImpact flows={refs.flows} impact={refs.impact} busy={busy} />
          </>
        )}
      </div>
    </Modal>
  )
}

/** Run48-E 文件资产治理页：统计条 + 批量清理无引用文件 + 列表（预览/删除保护）。 */
export default function FilesPage() {
  const [importFile, setImportFile] = useState<ImportAsset | 'new' | null>(null)
  const [items, setItems] = useState<FileAsset[]>([])
  const [stats, setStats] = useState<FileStats | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [info, setInfo] = useState<{ file: FileAsset; tab: FileInfoTab } | null>(null)
  const [deleting, setDeleting] = useState<FileAsset | null>(null)
  // Run50-B：重命名（弹窗内联编辑；允许重名，弹窗内提示）与替换上传（文件选择器，仅同扩展名）
  const [renaming, setRenaming] = useState<FileAsset | null>(null)
  const [renameValue, setRenameValue] = useState('')
  const [renameBusy, setRenameBusy] = useState(false)
  const [replacement, setReplacement] = useState<{ asset: FileAsset; file: File; sequence: number } | null>(null)
  const replacementSequence = useRef(0)
  const replaceTarget = useRef<FileAsset | null>(null)
  const replaceInputRef = useRef<HTMLInputElement>(null)
  // Run48-E：批量清理无引用文件（管理员清全量，与统计条口径一致）
  const [isAdmin] = useState(() => getMe()?.is_admin ?? false)
  const [confirmCleanup, setConfirmCleanup] = useState(false)
  const [cleaning, setCleaning] = useState(false)
  // Run51-D：多选批量删除——行 checkbox 勾选 + 表头全选（indeterminate）+ 顶部「批量删除（N）」
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [confirmBatch, setConfirmBatch] = useState(false)
  const [batchDeleting, setBatchDeleting] = useState(false)
  // Run53-B：批量 zip 下载——勾选打包下载，结果 toast 提示 count/skipped；不改变选中态
  const [batchDownloading, setBatchDownloading] = useState(false)
  const selectAllRef = useRef<HTMLInputElement>(null)
  // Run49-A：文件名搜索（≥1 字 300ms 防抖，服务端 keyword 过滤）+ 排序（服务端 sort/order，三态循环）
  const [query, setQuery] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')
  const [sort, setSort] = useState<FileSortState>(null)
  const onSortToggle = (key: FileSortKey) => {
    setSort((s) => {
      if (!s || s.key !== key) return { key, dir: 'asc' }
      if (s.dir === 'asc') return { key, dir: 'desc' }
      return null
    })
  }
  useEffect(() => {
    const t = setTimeout(() => setDebouncedQuery(query), 300)
    return () => clearTimeout(t)
  }, [query])
  /** Esc / 清空按钮即时复原（不等防抖） */
  const clearSearch = () => {
    setQuery('')
    setDebouncedQuery('')
  }

  const loadSequence = useRef(0)
  const load = useCallback(async () => {
    const request = ++loadSequence.current
    setLoading(true)
    setLoadError('')
    try {
      const { items: list, stats: st } = await filesApi.inventory({
        ...(debouncedQuery.trim() ? { keyword: debouncedQuery.trim() } : {}),
        ...(sort ? { sort: sort.key, order: sort.dir } : {}),
      })
      if (request !== loadSequence.current) return
      setItems(list)
      setStats(st)
      // Run51-D：列表重载后清空勾选（删除/清理/搜索/排序都会让旧选中失效）
      setSelected(new Set())
    } catch (err: any) {
      if (request === loadSequence.current) setLoadError(err.message)
    } finally {
      if (request === loadSequence.current) setLoading(false)
    }
  }, [debouncedQuery, sort])
  useEffect(() => {
    load()
  }, [load])

  const openPreview = (file: FileAsset, tab: FileInfoTab = 'table') => setInfo({ file, tab })

  /** Run50-B：重命名弹窗提交——扩展名由后端校验（改后缀 422），重名允许（弹窗已提示） */
  const submitRename = async () => {
    if (!renaming) return
    const name = renameValue.trim()
    if (!name) {
      toast.error('文件名不能为空')
      return
    }
    setRenameBusy(true)
    try {
      await filesApi.rename(renaming.id, name)
      toast.success(`已重命名为「${name}」`)
      setRenaming(null)
      load()
    } catch (err: any) {
      toast.error(`重命名失败：${err.message}`)
    } finally {
      setRenameBusy(false)
    }
  }

  // 与手机操作菜单共享选择器，同步点击以保留浏览器要求的用户手势。
  const chooseReplacement = (asset: FileAsset) => {
    const input = replaceInputRef.current
    if (!input) return
    replaceTarget.current = asset
    input.accept = extOf(asset.filename)
    input.click()
  }

  const onPickReplace = (f: FileAsset, e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = '' // 清空以便重复选择同一文件
    if (!file) return
    if (extOf(file.name) !== extOf(f.filename)) {
      setReplacement(null)
      toast.error(`替换文件扩展名须与原名一致（${extOf(f.filename) || '(原扩展名)'}）`)
      return
    }
    // 即使文件同名同大小，也不能复用上一次的预览、确认状态或 revision。
    setReplacement({ asset: f, file, sequence: ++replacementSequence.current })
  }

  /** Run48-E：批量清理无引用文件（管理员清全量——统计条口径也是全量） */
  const cleanup = async () => {
    setCleaning(true)
    try {
      const r = await filesApi.cleanupOrphans(isAdmin)
      setConfirmCleanup(false)
      toast.success(
        r.deleted > 0 ? `已清理 ${r.deleted} 个无引用文件` : '没有需要清理的无引用文件'
      )
      load()
    } catch (err: any) {
      toast.error(`清理失败：${err.message}`)
    } finally {
      setCleaning(false)
    }
  }

  /* ---------- Run51-D 多选批量删除 ---------- */
  /** 表头全选态：全部可见项都已勾选 → checked；部分勾选 → indeterminate（横杠） */
  const visibleSelected = items.filter((f) => selected.has(f.id))
  const allVisibleSelected = items.length > 0 && visibleSelected.length === items.length
  const someVisibleSelected = visibleSelected.length > 0 && !allVisibleSelected
  useEffect(() => {
    if (selectAllRef.current) selectAllRef.current.indeterminate = someVisibleSelected
  }, [someVisibleSelected])

  const toggleSelect = (id: number) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  /** 弹窗预测：按当前列表 ref_count 估算「将被删」与「因引用被跳过」数量（后端为准，结果见 toast） */
  const selectedItems = items.filter((f) => selected.has(f.id))
  const batchDeletable = selectedItems.filter((f) => (f.ref_count ?? 0) === 0)
  const batchSkippedRef = selectedItems.length - batchDeletable.length
  const batchNames = batchDeletable.slice(0, 5).map((f) => f.filename)

  /** 确认后批量删除：后端逐条做归属/引用检查，被引用文件跳过并在 details 里报告 */
  const batchDelete = async () => {
    if (selected.size === 0) return
    setBatchDeleting(true)
    try {
      const r: FileBatchDeleteResult = await filesApi.batchDelete([...selected])
      setConfirmBatch(false)
      if (r.skipped === 0) {
        toast.success(`已批量删除 ${r.deleted} 个文件`)
      } else {
        // 结果 toast 提示 skipped 明细：列出被引用跳过的文件名（最多 3 个 + 等 N 个）
        const refNames = r.details
          .filter((d) => d.reason === 'referenced' && d.filename)
          .map((d) => d.filename as string)
        const shown = refNames.slice(0, 3).join('、')
        const more = refNames.length > 3 ? `等 ${refNames.length} 个` : ''
        toast.success(
          `已删除 ${r.deleted} 个文件，跳过 ${r.skipped} 个（${shown}${more} 被流程引用，可在列表中单独确认删除）`
        )
      }
      load()
    } catch (err: any) {
      toast.error(`批量删除失败：${err.message}`)
    } finally {
      setBatchDeleting(false)
    }
  }

  /* ---------- Run53-B 文件下载（单文件 + 批量 zip，资产闭环最后一环） ---------- */
  /** 单文件下载：直连 download 端点，浏览器保存原始上传名；失败 toast（404 等由后端 detail 说明） */
  const downloadOne = async (f: FileAsset) => {
    try {
      await filesApi.download(f.id, f.filename)
      toast.success(`已开始下载「${f.filename}」`)
    } catch (err: any) {
      toast.error(`下载失败：${err.message}`)
    }
  }

  /** 批量 zip 下载：勾选文件打包下载；结果 toast 提示 count/skipped；下载不改变选中态（与删除不同） */
  const downloadBatch = async () => {
    if (selected.size === 0) return
    setBatchDownloading(true)
    try {
      const r = await filesApi.batchDownload([...selected])
      toast.success(
        r.skipped > 0 ? `已下载 ${r.count} 个文件，跳过 ${r.skipped} 个` : `已下载 ${r.count} 个文件`
      )
    } catch (err: any) {
      toast.error(`批量下载失败：${err.message}`)
    } finally {
      setBatchDownloading(false)
    }
  }

  /* ---------- M4 手机形态：卡片网格 + 点卡 ActionSheet + 勾选批量模式（架构 §6.4 信息架构） ---------- */
  const isMobile = useIsMobile()
  // 批量模式：页头「批量」进入；BatchActionBar ✕ / 「完成」退出并清空勾选
  const [batchMode, setBatchMode] = useState(false)
  // 点卡弹出的操作菜单（预览/下载/重命名/替换/删除——与桌面行内按钮同批 handler）
  const [sheetFile, setSheetFile] = useState<FileAsset | null>(null)
  /** ActionSheet 动作表：与桌面表格行内按钮一一对应 */
  const sheetActions = (f: FileAsset) => [
    { label: '生成流程', onSelect: () => setImportFile(f) },
    { label: '预览表格', onSelect: () => openPreview(f) },
    { label: '查看流程引用', onSelect: () => openPreview(f, 'refs') },
    { label: '下载', onSelect: () => downloadOne(f) },
    {
      label: '重命名',
      onSelect: () => {
        setRenaming(f)
        setRenameValue(f.filename)
      },
    },
    { label: '替换文件 · 先核对差异', onSelect: () => chooseReplacement(f) },
    { label: '删除', danger: true, onSelect: () => setDeleting(f) },
  ]

  /** 统计 chips 横滚条（手机）：文件数 / 总占用 / 无引用（管理员且有孤儿时 chip 可点直达清理确认） */
  const statChips = (
    <div data-testid="files-stat-chips" className="mb-3 flex gap-2 overflow-x-auto py-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
      <span className="flex shrink-0 items-baseline gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-card)] px-3 py-1.5">
        <span data-testid="file-stats-count" className="tnum text-[15px] font-bold leading-none text-[var(--text)]">{stats ? stats.count : '-'}</span>
        <span className="text-[11px] text-[var(--text-3)]">文件数</span>
      </span>
      <span className="flex shrink-0 items-baseline gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-card)] px-3 py-1.5">
        <span data-testid="file-stats-bytes" className="tnum text-[15px] font-bold leading-none text-[var(--text)]">{stats ? fmtSize(stats.total_bytes) : '-'}</span>
        <span className="text-[11px] text-[var(--text-3)]">总占用</span>
      </span>
      {isAdmin && stats && stats.orphan_count > 0 ? (
        <button
          type="button"
          data-testid="files-mobile-cleanup-chip"
          onClick={() => setConfirmCleanup(true)}
          className="flex shrink-0 cursor-pointer items-baseline gap-1.5 rounded-full border border-[#f87171]/40 bg-[color-mix(in_srgb,#f87171_10%,transparent)] px-3 py-1.5"
        >
          <span data-testid="file-stats-orphans" className="tnum text-[15px] font-bold leading-none text-[#fca5a5]">{stats.orphan_count}</span>
          <span className="text-[11px] text-[#fca5a5]">无引用 · 清理</span>
        </button>
      ) : (
        <span className="flex shrink-0 items-baseline gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-card)] px-3 py-1.5">
          <span data-testid="file-stats-orphans" className={'tnum text-[15px] font-bold leading-none ' + (stats && stats.orphan_count > 0 ? 'text-[#fca5a5]' : 'text-[var(--text)]')}>
            {stats ? stats.orphan_count : '-'}
          </span>
          <span className="text-[11px] text-[var(--text-3)]">无引用</span>
        </span>
      )}
    </div>
  )

  /** 文件卡（手机）：类型图标 + 文件名 + 大小/日期 + 引用徽标；批量模式点击=勾选，普通模式点击=操作菜单 */
  const renderCard = (f: FileAsset) => {
    const checked = selected.has(f.id)
    return (
      <button
        key={f.id}
        type="button"
        data-testid={`file-card-${f.id}`}
        aria-pressed={batchMode ? checked : undefined}
        onClick={() => (batchMode ? toggleSelect(f.id) : setSheetFile(f))}
        className="relative flex cursor-pointer flex-col gap-2 rounded-[14px] border border-[var(--border)] bg-[var(--bg-card)] p-3 text-left transition-colors duration-150 active:bg-[var(--bg-hover)] motion-reduce:transition-none"
      >
        {batchMode && (
          <span
            aria-hidden
            className={
              'absolute right-2 top-2 flex h-[22px] w-[22px] items-center justify-center rounded-full border ' +
              (checked ? 'border-transparent bg-[var(--accent)]' : 'border-[var(--border-strong)]')
            }
          >
            {checked && (
              <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
                <path d="M1.5 5L4 7.5L8.5 2.5" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            )}
          </span>
        )}
        <div className="flex items-start gap-2.5 pr-1">
          <FileIcon name={f.filename} />
          <div className="min-w-0 flex-1 pt-0.5">
            <div className="truncate font-mono text-[12px] leading-snug text-[var(--text)]" title={f.filename}>
              {f.filename}
            </div>
            <div className="tnum mt-1 text-[11px] text-[var(--text-3)]">#{f.id} · {fmtSize(f.size)}</div>
          </div>
        </div>
        <div className="tnum text-[11px] text-[var(--text-3)]">
          {f.updated_at && fmtTime(f.updated_at) !== fmtTime(f.created_at) ? '更新于' : '上传于'} {fmtTime(f.updated_at ?? f.created_at)}
        </div>
        <RefBadge count={f.ref_count ?? 0} />
      </button>
    )
  }

  const exitBatchMode = () => {
    setBatchMode(false)
    setSelected(new Set())
  }

  /* M4：共享弹层（预览/重命名/删除确认/清理确认/批量删除确认）——两种形态共用同一组 JSX。
     必须在两个 return 之前定义，保证手机早退分支同样渲染这些弹层。 */
  const overlays = (
    <Fragment key="file-dialogs">
      <input
        ref={replaceInputRef}
        type="file"
        className="hidden"
        aria-label="选择同格式文件进行核对"
        onChange={(e) => {
          if (replaceTarget.current) onPickReplace(replaceTarget.current, e)
          replaceTarget.current = null
        }}
      />
      {replacement && (
        <FileReplacementDialog
          key={replacement.sequence}
          asset={replacement.asset}
          file={replacement.file}
          onChoose={() => chooseReplacement(replacement.asset)}
          onDownload={downloadOne}
          onRefresh={() => void load()}
          onClose={() => setReplacement(null)}
          onCreateFlow={(asset) => {
            setReplacement(null)
            setImportFile(asset)
          }}
        />
      )}
      {importFile && (
        <ImportOverlay
          initialFile={importFile === 'new' ? undefined : importFile}
          initialSheet={importFile === 'new' ? undefined : importFile.preferredSheet}
          initialEncoding={importFile === 'new' ? undefined : importFile.preferredEncoding}
          onClose={() => {
            setImportFile(null)
            void load()
          }}
        />
      )}
      {info && (
        <Suspense fallback={<Modal title="文件详情" onClose={() => setInfo(null)}><TableSkeleton rows={3} cols={3} /></Modal>}>
          <FileInfoDialog key={info.file.id} file={info.file} initialTab={info.tab} onClose={() => setInfo(null)}
            onDownload={downloadOne} onImport={(asset) => { setInfo(null); setImportFile(asset) }} />
        </Suspense>
      )}

      {renaming && (
        <Modal title={`重命名文件：${renaming.filename}`} width={440} onClose={() => setRenaming(null)}>
          <div className="mb-2 text-[12px] text-[var(--text-3)]">
            只改展示名，文件内容与引用它的流程均不受影响。扩展名须与原文件一致
            （{extOf(renaming.filename) || '(原扩展名)'}）。
          </div>
          {(() => {
            const dup = renameValue.trim() !== renaming.filename && items.some((x) => x.id !== renaming.id && x.filename === renameValue.trim())
            return dup ? (
              <div className="mb-2 rounded-md border border-[#fbbf24]/40 bg-[color-mix(in_srgb,#fbbf24_8%,transparent)] px-2.5 py-1.5 text-[11px] text-[#fbbf24]">
                已有同名文件（重名允许，但列表上会难以区分，建议换个名字）
              </div>
            ) : null
          })()}
          <input
            data-testid="file-rename-input"
            className="input w-full"
            value={renameValue}
            autoFocus
            onChange={(e) => setRenameValue(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') submitRename()
              if (e.key === 'Escape') setRenaming(null)
            }}
            placeholder="输入新文件名"
          />
          <div className="mt-4 flex justify-end gap-2">
            <button type="button" className="btn px-3 py-1.5 text-[12px]" onClick={() => setRenaming(null)}>
              取消
            </button>
            <button
              type="button"
              data-testid="file-rename-confirm"
              className="btn btn-primary px-3 py-1.5 text-[12px]"
              disabled={renameBusy || !renameValue.trim()}
              onClick={submitRename}
            >
              {renameBusy ? '保存中…' : '保存'}
            </button>
          </div>
        </Modal>
      )}

      {deleting && (
        <DeleteFileDialog key={deleting.id} file={deleting} onClose={() => setDeleting(null)} onRefresh={load} />
      )}

      {/* Run48-E 批量清理二次确认：提示无引用文件数量，确认后清并刷新 */}
      {confirmCleanup && stats && (
        <ConfirmDialog
          title="清理无引用文件"
          message={
            <span className="text-[12px] leading-relaxed text-[var(--text-2)]">
              将批量删除 <b className="text-[var(--text-danger)]">{stats.orphan_count}</b> 个未被可见草稿或保留的发布版本直接引用的文件
              {isAdmin ? '（全量：含所有用户的无引用文件）' : ''}，删除后不可恢复。
            </span>
          }
          confirmText="确认清理"
          danger
          onConfirm={cleanup}
          onClose={() => setConfirmCleanup(false)}
        />
      )}

      {/* Run51-D 批量删除二次确认：列出将删文件名（前 5 个）+ 因引用被跳过的数量提示；
       * 被引用文件默认跳过（不做 force），由用户对其单独走单删确认——结果明细见 toast */}
      {confirmBatch && selectedItems.length > 0 && (
        <ConfirmDialog
          title={`批量删除文件（${selectedItems.length}）`}
          message={
            <span className="text-[12px] leading-relaxed text-[var(--text-2)]">
              将删除 <b className="text-[#fca5a5]">{batchDeletable.length}</b> 个未被引用的文件：
              {batchNames.map((n) => (
                <span key={n} className="code-chip mx-0.5 inline-block truncate rounded-md border border-[var(--border)] px-1.5 py-0.5 font-mono text-[11px]">
                  {n}
                </span>
              ))}
              {batchDeletable.length > 5 && <span className="ml-1 text-[var(--text-3)]">等 {batchDeletable.length} 个</span>}
              {batchSkippedRef > 0 && (
                <span className="mt-1 block text-[#fbbf24]">
                  另有 {batchSkippedRef} 个被流程引用的文件将被跳过（可在列表中对其单独确认删除）。
                </span>
              )}
              ，删除后不可恢复。
            </span>
          }
          confirmText="确认删除"
          danger
          onConfirm={batchDelete}
          onClose={() => setConfirmBatch(false)}
        />
      )}
    </Fragment>
  )

  const listNotice = loadError && items.length > 0 && (
    <div role="alert" className="mb-3 rounded-md bg-(--warn-soft) p-2 text-[13px] text-(--text-warn)">
      列表未刷新，当前仍显示上次加载的文件。
      <button type="button" className="ml-1 underline" onClick={load}>重新加载</button>
    </div>
  )

  /* 两种布局共享带固定 key 的弹层，切换窗口宽度时保留当前核对和提交状态。 */
  if (isMobile) {
    return (
      <div className="mx-auto w-full px-3 pb-24 pt-2">
        <MobilePageHeader
          title="文件资产"
          subtitle={batchMode ? `已选 ${selected.size} 个文件` : '选择文件，生成流程'}
          actions={
            batchMode ? (
              <button
                type="button"
                data-testid="files-mobile-batch-done"
                onClick={exitBatchMode}
                className="flex h-9 cursor-pointer items-center rounded-full bg-[color-mix(in_srgb,var(--accent)_14%,transparent)] px-3.5 text-[12px] font-medium text-[var(--text-info)]"
              >
                完成
              </button>
            ) : (
              <>
              <button type="button" className="btn btn-primary" onClick={() => setImportFile('new')}>导入表格</button>
              <button
                type="button"
                data-testid="files-mobile-batch-btn"
                disabled={items.length === 0}
                onClick={() => setBatchMode(true)}
                title="批量勾选后可打包下载 zip 或删除"
                className="flex h-9 cursor-pointer items-center gap-1 rounded-full border border-[var(--border)] px-3.5 text-[12px] text-[var(--text-2)] disabled:opacity-40"
              >
                ⇅ 批量
              </button>
              </>
            )
          }
        />

        {statChips}
        {listNotice}

        {/* Run49-A 同款搜索/排序（复用桌面 state 与 handler，仅布局收窄） */}
        {(items.length > 0 || debouncedQuery.trim()) && (
          <div className="mb-3 flex items-center gap-2">
            <div className="relative min-w-0 flex-1">
              <svg
                aria-hidden="true"
                className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
                width="12"
                height="12"
                viewBox="0 0 16 16"
                fill="none"
              >
                <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
                <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
              <input
                data-testid="files-search-input"
                className="input w-full pl-7 text-[16px]"
                placeholder="搜索文件名…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') clearSearch()
                }}
              />
              {query && (
                <button
                  type="button"
                  data-testid="files-search-clear"
                  onClick={clearSearch}
                  title="清空搜索"
                  aria-label="清空搜索"
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-1 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                >
                  <svg width="10" height="10" viewBox="0 0 9 9" fill="none">
                    <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                  </svg>
                </button>
              )}
            </div>
            <FileSortBar sort={sort} onToggle={onSortToggle} />
          </div>
        )}

        {loading && items.length === 0 ? (
          <CardListSkeleton count={4} />
        ) : loadError && items.length === 0 ? (
          <LoadError message={`文件列表加载失败：${loadError}`} onRetry={load} />
        ) : items.length === 0 ? (
          debouncedQuery.trim() ? (
            <EmptyState
              dataTestId="file-search-empty"
              title="没有找到匹配的文件"
              description={`没有文件名包含「${debouncedQuery.trim()}」的文件，换个关键词试试。`}
              action={
                <button type="button" className="btn" onClick={clearSearch}>
                  清空搜索
                </button>
              }
            />
          ) : (
            <EmptyState
              title="还没有文件资产"
              description="点「导入表格」选取 Excel 或 CSV，再选择需要的列。"
            />
          )
        ) : (
          <>
            <CardGrid>{items.map(renderCard)}</CardGrid>
          </>
        )}

        {sheetFile && (
          <ActionSheet open onClose={() => setSheetFile(null)} title={sheetFile.filename} actions={sheetActions(sheetFile)} />
        )}

        {/* Run53-B/51-D：批量模式浮底操作条——下载 zip / 删除（删除走既有 ConfirmDialog 二次确认） */}
        {batchMode && selected.size > 0 && (
          <BatchActionBar count={selected.size} onClose={exitBatchMode}>
            <button
              data-testid="file-batch-download-btn"
              className="btn btn-primary min-h-[36px] flex-1 px-3 py-1.5 text-[12px]"
              disabled={batchDownloading}
              onClick={downloadBatch}
              title="批量下载勾选的文件（zip 打包，原文件名保存）"
            >
              {batchDownloading ? '打包中…' : '下载 zip'}
            </button>
            <button
              data-testid="file-batch-delete-btn"
              className="btn btn-danger min-h-[36px] flex-1 px-3 py-1.5 text-[12px]"
              disabled={batchDeleting}
              onClick={() => setConfirmBatch(true)}
              title="批量删除勾选的文件（被流程引用的将跳过并提示）"
            >
              {batchDeleting ? '删除中…' : '删除'}
            </button>
          </BatchActionBar>
        )}

        {/* 共享弹层：手机形态同样渲染（与桌面同一组 JSX） */}
        {overlays}
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-6xl p-6">
      <div className="page-head">
        <h1 className="text-[20px] font-bold tracking-tight text-[var(--text)]">文件资产</h1>
        <button className="btn btn-primary shrink-0" onClick={() => setImportFile('new')}>导入 Excel / CSV</button>
      </div>

      {/* Run48-E 统计条：文件数 / 总占用 / 无引用数 + 批量清理按钮（有孤儿才可点） */}
      <div className="card mb-4 flex flex-wrap items-center gap-x-6 gap-y-2 rounded-[14px] px-4 py-3">
        <div className="flex items-baseline gap-2">
          <span data-testid="file-stats-count" className="tnum text-[20px] font-bold leading-none text-[var(--text)]">
            {stats ? stats.count : '-'}
          </span>
          <span className="text-[11px] text-[var(--text-3)]">文件数</span>
        </div>
        <div className="flex items-baseline gap-2">
          <span data-testid="file-stats-bytes" className="tnum text-[20px] font-bold leading-none text-[var(--text)]">
            {stats ? fmtSize(stats.total_bytes) : '-'}
          </span>
          <span className="text-[11px] text-[var(--text-3)]">总占用</span>
        </div>
        <div className="flex items-baseline gap-2">
          <span
            data-testid="file-stats-orphans"
            className={
              'tnum text-[20px] font-bold leading-none ' +
              (stats && stats.orphan_count > 0 ? 'text-[#fca5a5]' : 'text-[var(--text)]')
            }
          >
            {stats ? stats.orphan_count : '-'}
          </span>
          <span className="text-[11px] text-[var(--text-3)]">无引用</span>
        </div>
        <div className="ml-auto flex items-center gap-2">
          {/* Run53-B：批量 zip 下载——勾选后出现计数；下载不改变选中态（与删除不同），结果 toast 提示 count/skipped */}
          <button
            data-testid="file-batch-download-btn"
            className="btn px-3 py-1.5 text-[12px]"
            disabled={selected.size === 0 || batchDownloading}
            onClick={downloadBatch}
            title={selected.size === 0 ? '先在列表中勾选要下载的文件' : '批量下载勾选的文件（zip 打包，原文件名保存）'}
          >
            {batchDownloading ? '打包中…' : `下载${selected.size > 0 ? `（${selected.size}）` : ''}`}
          </button>
          {/* Run51-D：多选批量删除——勾选后出现计数；ConfirmDialog 二次确认（列出将删文件名 + 因引用跳过提示） */}
          <button
            data-testid="file-batch-delete-btn"
            className="btn btn-danger px-3 py-1.5 text-[12px]"
            disabled={selected.size === 0 || batchDeleting}
            onClick={() => setConfirmBatch(true)}
            title={selected.size === 0 ? '先在列表中勾选要删除的文件' : '批量删除勾选的文件（被流程引用的将跳过并提示）'}
          >
            {batchDeleting ? '删除中…' : `批量删除${selected.size > 0 ? `（${selected.size}）` : ''}`}
          </button>
          <button
            data-testid="file-cleanup-orphans-btn"
            className="btn btn-danger px-3 py-1.5 text-[12px]"
            disabled={!stats || stats.orphan_count === 0 || cleaning}
            onClick={() => setConfirmCleanup(true)}
            title={stats && stats.orphan_count === 0 ? '没有无引用文件' : '清理未被可见草稿或保留的发布版本直接引用的文件'}
          >
            清理无引用文件{stats && stats.orphan_count > 0 ? `（${stats.orphan_count}）` : ''}
          </button>
        </div>
      </div>

      {listNotice}
      {/* Run49-A：搜索框（≥1 字 300ms 防抖，Esc/清空即时复原）+ 排序条（三键三态循环，与搜索叠加） */}
      {(items.length > 0 || debouncedQuery.trim()) && (
        <div className="mb-4 flex flex-wrap items-center gap-3">
          <div className="relative">
            <svg
              aria-hidden="true"
              className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
              width="12"
              height="12"
              viewBox="0 0 16 16"
              fill="none"
            >
              <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
              <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
            <input
              data-testid="files-search-input"
              className={`input w-56 pl-7 ${query ? 'pr-7' : ''}`}
              placeholder="搜索文件名…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') clearSearch()
              }}
            />
            {query && (
              <button
                type="button"
                data-testid="files-search-clear"
                onClick={clearSearch}
                title="清空搜索"
                aria-label="清空搜索"
                className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
              >
                <svg width="9" height="9" viewBox="0 0 9 9" fill="none">
                  <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </button>
            )}
          </div>
          <FileSortBar sort={sort} onToggle={onSortToggle} />
        </div>
      )}

      {loading && items.length === 0 ? (
        <CardListSkeleton count={4} />
      ) : loadError && items.length === 0 ? (
        <LoadError message={`文件列表加载失败：${loadError}`} onRetry={load} />
      ) : items.length === 0 ? (
        debouncedQuery.trim() ? (
          <EmptyState
            dataTestId="file-search-empty"
            title="没有找到匹配的文件"
            description={`没有文件名包含「${debouncedQuery.trim()}」的文件，换个关键词试试。`}
            action={
              <button type="button" className="btn" onClick={clearSearch}>
                清空搜索
              </button>
            }
          />
        ) : (
          <EmptyState
            title="还没有文件资产"
            action={<button type="button" className="btn" onClick={() => setImportFile('new')}>选择文件</button>}
          />
        )
      ) : (
        <div className="card ds-fade-in overflow-x-auto rounded-[14px]">
          <table className="tbl">
            <thead>
              <tr>
                {/* Run51-D：表头全选（当前可见列表；部分勾选时 indeterminate 横杠） */}
                <th className="w-8">
                  <input
                    ref={selectAllRef}
                    type="checkbox"
                    data-testid="files-select-all"
                    checked={allVisibleSelected}
                    disabled={items.length === 0}
                    onChange={(e) => setSelected(e.target.checked ? new Set(items.map((f) => f.id)) : new Set())}
                    aria-label={allVisibleSelected ? '取消全选' : '全选当前列表文件'}
                  />
                </th>
                <th>文件名</th>
                <th>大小</th>
                <th>工作表</th>
                <th>上传时间</th>
                <th>直接引用</th>
                <th className="text-right">操作</th>
              </tr>
            </thead>
            <tbody key={items.map((f) => f.id).join(',')}>
              {/* Run33-F T3 行级联入场：key 随 id 集合变化，列表重载后整组行重挂载重播 */}
              <StaggerRows base={40}>
              {items.map((f) => (
                <tr key={f.id} data-testid={`file-row-${f.id}`}>
                  <td className="w-8">
                    <input
                      type="checkbox"
                      data-testid={`file-check-${f.id}`}
                      checked={selected.has(f.id)}
                      onChange={() => toggleSelect(f.id)}
                      aria-label={`选择文件 ${f.filename}`}
                    />
                  </td>
                  <td>
                    <div className="flex items-center gap-2">
                      <span className="max-w-[260px] truncate font-mono text-[12px] text-[var(--text)]" title={f.filename}>
                        {f.filename}
                      </span>
                      <span className="badge shrink-0 text-[10px]">#{f.id}</span>
                    </div>
                  </td>
                  <td className="tnum whitespace-nowrap text-[12px] text-[var(--text-2)]">{fmtSize(f.size)}</td>
                  <td className="tnum text-[12px] text-[var(--text-2)]" title={f.sheet_names?.join('、')}>
                    {f.sheet_names?.length || '—'}
                  </td>
                  <td className="whitespace-nowrap text-[12px] text-[var(--text-2)]" title={f.created_at ?? undefined}>
                    {fmtTime(f.created_at)}
                    {f.updated_at && fmtTime(f.updated_at) !== fmtTime(f.created_at) && (
                      <div className="mt-0.5 text-[11px] text-[var(--text-3)]">更新于 {fmtTime(f.updated_at)}</div>
                    )}
                  </td>
                  <td>
                    <button type="button" onClick={() => openPreview(f, 'refs')}
                      aria-label={`查看「${f.filename}」的流程引用`}
                      className="group inline-flex min-h-8 items-center gap-1 rounded-md hover:underline">
                      <RefBadge count={f.ref_count ?? 0} />
                      <span aria-hidden className="text-(--text-3) group-hover:text-(--text-info)">›</span>
                    </button>
                  </td>
                  <td>
                    <div className="flex flex-wrap justify-end gap-1.5">
                      <button onClick={() => setImportFile(f)} className="btn btn-primary whitespace-nowrap px-2.5 py-1 text-[11px]">
                        生成流程
                      </button>
                      {/* Run53-B：单文件下载——直连 download 端点，浏览器保存原始上传名；失败 toast */}
                      <button
                        onClick={() => downloadOne(f)}
                        data-testid="file-download-btn"
                        className="btn px-2.5 py-1 text-[11px]"
                        title="下载原始文件（备份 / 挪作他用）"
                      >
                        下载
                      </button>
                      <button onClick={() => openPreview(f)} data-testid="file-preview-btn" className="btn px-2.5 py-1 text-[11px]">
                        预览
                      </button>
                      {/* Run50-B：重命名弹窗 + 替换上传（仅同扩展名；替换后 id 不变，引用流程无需改动） */}
                      <button
                        onClick={() => {
                          setRenaming(f)
                          setRenameValue(f.filename)
                        }}
                        data-testid="file-rename-btn"
                        className="btn px-2.5 py-1 text-[11px]"
                      >
                        重命名
                      </button>
                      <label
                        className="btn cursor-pointer px-2.5 py-1 text-[11px] focus-within:ring-2 focus-within:ring-[var(--accent)]"
                        title={`选择 ${extOf(f.filename)} 文件核对差异，确认后才会覆盖原文件`}
                      >
                        替换文件…
                        <input
                          type="file"
                          className="sr-only"
                          aria-label={`替换「${f.filename}」，先核对差异`}
                          data-testid={`file-replace-input-${f.id}`}
                          accept={extOf(f.filename)}
                          disabled={replacement !== null}
                          onChange={(e) => onPickReplace(f, e)}
                        />
                      </label>
                      <button
                        onClick={() => setDeleting(f)}
                        data-testid="file-delete-btn"
                        className="btn btn-danger px-2.5 py-1 text-[11px]"
                      >
                        删除
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
              </StaggerRows>
            </tbody>
          </table>
        </div>
      )}

      {/* 操作弹层与手机布局共用 */}
      {overlays}
    </div>
  )
}
