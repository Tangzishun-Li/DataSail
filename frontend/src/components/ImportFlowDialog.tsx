import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ApiError, filesApi, flowApi } from '../api/client'
import { buildImportFlow, defaultInventoryThreshold, inventoryOptions, suggestColumns, suggestName, validInventoryThreshold } from '../lib/fileImport'
import type { BatchRequest, ImportColumn, ImportConfig, ImportFix, ImportMode, LegacyImportConfig, PreparedFile, SourceCell } from '../lib/fileImport'
import type { FileAsset } from '../types'
import { FileDetails, FilePicker, SourceBar } from './import/FileStep'
import Mapping, { mappingIssue } from './import/Mapping'
import { cellKey, Icon } from './import/Parts'
import Preview from './import/Preview'
import BatchEditor from './import/BatchEditor'
import {
  cellMatches, firstPage, invalidKeys, issuePageSize, originalValues, reviewChanges, sourceMismatch,
  type BatchDraft, type ReviewAction,
} from './import/review'
import ReplacementSummary, { type OriginalTable } from './import/ReplacementSummary'

export interface ImportFlowDialogProps {
  onClose: () => void
  initialMode?: ImportMode
  initialFile?: FileAsset
  initialSheet?: string
  initialEncoding?: string
  initialConfig?: ImportConfig | LegacyImportConfig
  focusCell?: SourceCell
  readOnly?: boolean
  chooseReplacement?: boolean
  replacementAssetId?: number
  onApply?: (config: ImportConfig) => void | Promise<void>
}

interface TableDraft {
  key: string
  headers: string[]
  mode: ImportMode
  mappings: Partial<Record<ImportMode, ImportColumn[]>>
  fixes: ImportFix[]
  originals: Record<string, string>
  edits: Record<string, string>
}

const steps = ['选择文件', '映射字段', '预览数据']
const downloadStatus = '正在下载…'

function failure(error: unknown) {
  return error instanceof Error ? error.message : '无法读取数据，请稍后再试。'
}

async function inventorySample() {
  const response = await fetch('./guide/media/store-inventory.csv')
  const text = response.ok ? await response.text() : ''
  if (!/^门店,货号,品名,现存量\r?\n/.test(text)) throw new Error('无法读取库存样表，请重新打开后再试。')
  return new File([text], 'store-inventory.csv', { type: 'text/csv' })
}

export default function ImportFlowDialog({
  onClose, initialMode, initialFile, initialSheet, initialEncoding, initialConfig, focusCell, readOnly, chooseReplacement, replacementAssetId, onApply,
}: ImportFlowDialogProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  const body = useRef<HTMLDivElement>(null)
  const navigate = useNavigate()
  const saved = initialConfig?.import_spec
  const [step, setStep] = useState(0)
  const [busy, setBusy] = useState(initialConfig || initialFile ? '正在读取…' : '')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [assets, setAssets] = useState<FileAsset[] | null>(null)
  const [listError, setListError] = useState('')
  const [picking, setPicking] = useState(!initialFile && !initialConfig)
  const [file, setFile] = useState<FileAsset>()
  const [sheet, setSheet] = useState('')
  const [encoding, setEncoding] = useState('auto')
  const [raw, setRaw] = useState<PreparedFile | null>(null)
  const [originalTable, setOriginalTable] = useState<OriginalTable>()
  const [result, setResult] = useState<PreparedFile | null>(null)
  const openingMode = saved?.mode ?? (onApply ? 'custom' : initialMode)
  const preferredMode = useRef<ImportMode | undefined>(openingMode)
  const [mode, setMode] = useState<ImportMode>(openingMode ?? 'custom')
  const [threshold, setThreshold] = useState(String(defaultInventoryThreshold))
  const inventoryThreshold = mode === 'inventory' && !onApply
    ? (/^\d+$/.test(threshold.trim()) ? Number(threshold) : NaN) : undefined
  const invalidThreshold = inventoryThreshold !== undefined && !validInventoryThreshold(inventoryThreshold)
  const customConfirmed = useRef(saved?.mode === 'custom')
  const inventoryConfirmed = useRef(saved?.mode === 'inventory')
  const selectedFields = useRef({
    sales: new Set(saved?.mode === 'sales' ? saved.columns.map(column => column.target) : []),
    inventory: new Set(saved?.mode === 'inventory' ? saved.columns.map(column => column.target) : []),
  })
  const [mappings, setMappings] = useState<Partial<Record<ImportMode, ImportColumn[]>>>(
    saved ? { [saved.mode]: saved.columns } : {}
  )
  const [name, setName] = useState<string>()
  const [fixes, setFixes] = useState<ImportFix[]>(saved?.fixes ?? [])
  const [originals, setOriginals] = useState<Record<string, string>>({})
  const [edits, setEdits] = useState<Record<string, string>>({})
  const [page, setPage] = useState(firstPage)
  const [batch, setBatch] = useState<BatchDraft>()
  const [beforeBatch, setBeforeBatch] = useState<ImportFix[]>()
  const [stale, setStale] = useState(false)
  const download = useRef<AbortController | null>(null)
  // 草稿只留在本次弹窗中。相同内容的独立资产也不能共用单元格修正。
  const drafts = useRef(new Map<string, TableDraft>())
  const activeTable = useRef<TableDraft | null>(null)
  const lastSelection = useRef(new Map<number, { sheet: string; encoding: string }>())
  const columns = mappings[mode] ?? []
  const outputColumns = useMemo(() => columns.map(col => ({ ...col, target: col.target.trim() })), [columns])
  const selected = useMemo(() => new Set(columns.map(column => column.index)), [columns])
  const visibleFixes = useMemo(() => fixes.filter(item => selected.has(item.index)), [fixes, selected])
  const hasCellChanges = useMemo(() => {
    if (!focusCell) return true
    const initial = saved?.fixes ?? []
    return initial.length !== visibleFixes.length || initial.some((fix, i) => {
      const next = visibleFixes[i]
      return fix.index !== next.index || fix.row !== next.row || fix.value !== next.value
    })
  }, [focusCell, saved?.fixes, visibleFixes])
  const flowName = name ?? suggestName(file?.filename ?? '', mode)
  const visible = !picking && !!file && (!focusCell || !!result)
  const pending = Object.keys(edits).length
  const fixing = step === 2 && (!!result?.issue_count || !!pending)
  const title = focusCell ? '定位原表' : onApply ? (chooseReplacement || picking || replacementAssetId !== undefined ? '更换流程表格' : '调整表格映射') : '从表格创建流程'
  const canProceed = batch ? !!batch.rule.replacement.trim() && (!batch.preview || !!batch.preview.count)
    : step === 0 ? visible && !!raw?.total
    : step === 1 ? !mappingIssue(columns) && !invalidThreshold
      : fixing ? Object.values(edits).some(value => value.trim()) : !!result && (!!onApply || !!flowName.trim()) && hasCellChanges

  useLayoutEffect(() => {
    const panel = dialog.current!
    panel.showModal()
    return () => panel.close()
  }, [])

  useLayoutEffect(() => {
    if (body.current) body.current.scrollTop = 0
  }, [step, picking, result, !!batch, !!batch?.preview])

  function go(next: number) {
    if (step === 2 && next !== 2 && result) {
      // 未通过转换的输入不可在调整映射后悄悄生效。
      const invalid = invalidKeys(result)
      if (invalid.size) setFixes(fixes.filter(item => !invalid.has(cellKey(item))))
      setBeforeBatch(undefined)
    }
    setError('')
    setStep(next)
    body.current?.focus({ preventScroll: true })
  }

  async function readCell(asset: FileAsset, sheet: string, encoding: string, cell: SourceCell) {
    const focus = { row: cell.row, index: cell.index, revision: cell.revision }
    if (asset.id !== cell.file_id || !cell.revision || (saved && saved.revision !== cell.revision)) {
      throw new Error(sourceMismatch)
    }
    let spec = saved
    if (!spec) {
      // 旧节点需要先读出表头，再用全部原列预览。禁止自动改列名或截断旧数据。
      const source = await filesApi.prepare(asset.id, { sheet, encoding, focus })
      if (!cellMatches(source, cell)) throw new Error(sourceMismatch)
      const columns = suggestColumns(source.headers, 'custom')
      if (mappingIssue(columns) || columns.some(column => column.source !== column.target)) {
        throw new Error('原表列名或列数需要核对。请先打开节点调整映射，再试运行。')
      }
      spec = { mode: 'custom', columns, fixes: [], revision: cell.revision }
    }
    if (!spec.columns.some(column => column.index === cell.index && column.source === cell.field)) {
      throw new Error(sourceMismatch)
    }
    const data = await filesApi.prepare(asset.id, { sheet, encoding, focus, import_spec: spec, issue_limit: issuePageSize })
    if (!cellMatches(data, cell)) throw new Error(sourceMismatch)
    setSheet(data.sheet)
    setRaw(data)
    setMode(spec.mode)
    setMappings({ [spec.mode]: spec.columns })
    setFixes(spec.fixes)
    setEdits({})
    setOriginals(originalValues(data))
    setResult(data)
    go(2)
  }

  function rememberSelection(selection: ImportColumn[]) {
    if (mode === 'custom') {
      customConfirmed.current = true
      return
    }
    if (mode === 'inventory') inventoryConfirmed.current = true
    // 区分主动选择的无名列和从未匹配过的字段，后者换表后仍可自动推荐。
    for (const column of selection) {
      if (column.index >= 0) selectedFields.current[mode].add(column.target)
    }
  }

  async function read(asset: FileAsset, selectedSheet = '', codec = 'auto', openPicker = false) {
    if (file && raw) {
      const draft = {
        key: `${file.id}:${raw.revision}`, headers: raw.headers,
        mode, mappings, fixes, originals, edits,
      }
      drafts.current.set(draft.key, draft)
      activeTable.current = draft
    }
    setFile(asset)
    setSheet(selectedSheet)
    setEncoding(codec)
    setRaw(null)
    setResult(null)
    setPage(firstPage)
    setBeforeBatch(undefined)
    setBatch(undefined)
    setStale(false)
    setPicking(openPicker)
    setNotice('')
    go(0)
    setBusy('正在读取…')
    try {
      if (focusCell) return await readCell(asset, selectedSheet, codec, focusCell)
      const data = await filesApi.prepare(asset.id, { sheet: selectedSheet, encoding: codec })
      setSheet(data.sheet)
      setRaw(data)
      const key = `${asset.id}:${data.revision}`
      const previous = activeTable.current
      const restored = drafts.current.get(key)
      const isOriginal = !!initialConfig && asset.id === initialConfig.file_id && (saved
        ? saved.revision === data.revision
        : (!initialConfig.sheet || initialConfig.sheet === data.sheet) && initialConfig.encoding === codec)
      if (isOriginal) {
        setOriginalTable({
          headers: data.headers, headerRow: data.header_row, sheet: data.sheet, total: data.total,
          revision: data.revision, columns: saved?.columns ?? suggestColumns(data.headers, 'custom'),
        })
      }
      // 用户还在挑选工作表时，不把第一张工作表的自动推断当成已确认的映射。
      const sameRevision = previous ? previous.key === key : isOriginal
      const prior = previous?.mappings ?? mappings
      const priorSales = prior.sales?.filter(column => selectedFields.current.sales.has(column.target))
      const priorInventory = inventoryConfirmed.current ? prior.inventory?.filter(column =>
        selectedFields.current.inventory.has(column.target) || inventoryOptions.some(field => field === column.target)
      ) : undefined
      const sales = suggestColumns(data.headers, 'sales', priorSales, sameRevision, previous?.headers)
      const inventory = suggestColumns(data.headers, 'inventory', priorInventory, sameRevision, previous?.headers)
      const custom = suggestColumns(data.headers, 'custom', customConfirmed.current ? prior.custom : undefined, sameRevision, previous?.headers)
      if (initialConfig && !saved) customConfirmed.current = true
      const salesCount = sales.filter(col => col.index >= 0).length
      const inferred = salesCount === sales.length ? 'sales' : inventory.every(col => col.index >= 0) ? 'inventory'
        : salesCount >= 2 ? 'sales' : 'custom'
      const next: TableDraft = {
        ...(restored ?? {
          key, headers: data.headers,
          mappings: { sales, inventory, custom: initialConfig ? custom : custom.slice(0, 512) },
          fixes: sameRevision ? fixes : [],
          edits: {}, originals: {},
        }),
        mode: preferredMode.current ?? restored?.mode ?? inferred,
      }
      if (restored && !sameRevision) {
        setNotice('已恢复这张表在本次操作中的字段选择和输入。')
      } else if (!sameRevision && previous && (previous.fixes.length || Object.keys(previous.edits).length)) {
        setNotice('上一张表的修正和输入已暂存。关闭窗口前切回同一版本即可恢复。')
      }
      lastSelection.current.set(asset.id, { sheet: data.sheet, encoding: codec })
      drafts.current.set(key, next)
      activeTable.current = next
      setMode(next.mode)
      setMappings(next.mappings)
      setFixes(next.fixes)
      setOriginals(next.originals)
      setEdits(next.edits)
    } catch (err) {
      setError(focusCell && err instanceof ApiError && err.status === 409 ? sourceMismatch : failure(err))
    } finally {
      setBusy('')
    }
  }

  function choose(asset: FileAsset) {
    const last = lastSelection.current.get(asset.id)
    const preferred = last?.sheet || sheet || initialConfig?.sheet || ''
    return read(asset, asset.sheet_names.includes(preferred) ? preferred : asset.sheet_names[0] || '', last?.encoding ?? 'auto')
  }

  // 以当前文件库为准，原节点指向的文件可能已更名、被替换或移除。
  useEffect(() => {
    let active = true
    filesApi.list({ includeRefs: false }).then(async list => {
      if (!active) return
      setAssets(current => current ? [...current, ...list.filter(f => !current.some(v => v.id === f.id))] : list)
      if (!initialConfig && !initialFile) return
      const asset = list.find(item => item.id === (initialFile?.id ?? initialConfig?.file_id))
      const replacement = initialConfig && list.find(item => item.id === replacementAssetId)
      const pickingNew = !!initialConfig && (chooseReplacement || replacementAssetId !== undefined)
      if (focusCell && !asset) {
        setError('当前文件库中找不到原表。请核对来源节点后重新试运行。')
        setBusy('')
        return
      }
      if (asset) {
        const preferred = initialConfig?.sheet || initialSheet
        const sheetName = preferred && asset.sheet_names.includes(preferred) ? preferred : asset.sheet_names[0] || ''
        await read(asset, sheetName, initialConfig?.encoding || initialEncoding || 'auto', pickingNew)
        if (active && preferred && !asset.sheet_names.includes(preferred)) {
          setNotice(`原工作表「${preferred}」已不存在，请重新核对当前工作表。`)
        }
        if (!active) return
      }
      // 只从当前账号可见的文件库解析 URL 携带的资产，预选永远停在核对页。
      if (replacement) {
        if (asset?.id === replacement.id) setPicking(false)
        else await choose(replacement)
      } else if (initialConfig && replacementAssetId !== undefined) {
        setError('无法从当前文件库选择指定的新表，请上传文件或手动选择。')
        setPicking(true)
        setBusy('')
      } else if (!asset) {
        setError('找不到原文件，请重新选择。原来的字段映射会尽量保留。')
        setPicking(true)
        setBusy('')
      }
    }).catch(err => {
      if (!active) return
      setListError(failure(err))
      if (focusCell) { setBusy(''); setError(failure(err)) }
      else if (initialFile) void read(initialFile, initialConfig?.sheet || initialSheet || '', initialConfig?.encoding || initialEncoding || 'auto')
      else if (initialConfig) { setBusy(''); setPicking(true) }
    })
    return () => { active = false; download.current?.abort() }
  }, [])

  async function upload(files: FileList | null | 'inventory') {
    if (busy || !files?.length) return
    if (files !== 'inventory' && files.length !== 1) return setError('一次请选择一份表格。')
    setBusy(files === 'inventory' ? '正在读取库存样表…' : '正在上传…')
    setError('')
    try {
      const input = files === 'inventory' ? await inventorySample() : files[0]
      if (!/\.(csv|xlsx|xlsm)$/i.test(input.name)) throw new Error('请选择 CSV、XLSX 或 XLSM 文件。')
      if (!input.size) throw new Error('文件为空，请选择有数据的表格。')
      if (input.size > 10 * 1024 * 1024) throw new Error('文件超过 10 MB，请精简后再上传。')
      const asset = await filesApi.upload(input)
      if (files === 'inventory') preferredMode.current = 'inventory'
      setAssets(list => [asset, ...(list ?? []).filter(f => f.id !== asset.id)])
      await choose(asset)
    } catch (err) {
      setError(failure(err))
      setBusy('')
    }
  }

  function config(changes = fixes): ImportConfig {
    return {
      file_id: file!.id, filename: file!.filename, sheet_names: file!.sheet_names,
      sheet, encoding, has_header: true,
      import_spec: {
        mode, revision: raw!.revision,
        columns: outputColumns,
        fixes: changes === fixes ? visibleFixes : changes.filter(item => selected.has(item.index)),
      },
    }
  }

  function handleError(err: unknown) {
    if (err instanceof ApiError && err.status === 409) {
      setStale(true)
      setError(focusCell ? sourceMismatch : '文件已更新，请重新读取并核对映射。')
    } else setError(failure(err))
  }

  function editBatch(rule?: BatchRequest) {
    setError('')
    setBatch(rule ? { rule } : undefined)
  }

  function edit(key: string, value?: string) {
    setEdits(current => {
      const next = { ...current }
      if (value !== undefined) next[key] = value
      else delete next[key]
      return next
    })
  }

  async function exportIssues() {
    if (busy || stale) return
    setBusy(downloadStatus)
    setError('')
    const controller = new AbortController()
    download.current = controller
    try {
      // 导出当前范围的全部问题，不将分页参数传给下载接口。
      await filesApi.downloadIssues(file!.id, {
        sheet, encoding, import_spec: config().import_spec, issue_filter: page.filter,
      }, controller.signal)
    } catch (err) {
      if (!controller.signal.aborted) handleError(err)
    } finally {
      download.current = null
      setBusy('')
    }
  }

  async function prepare(changes: ImportFix[], query = firstPage, rule?: BatchRequest) {
    const focus = focusCell && { row: focusCell.row, index: focusCell.index, revision: focusCell.revision }
    const data = await filesApi.prepare(file!.id, {
      sheet, encoding, import_spec: config(changes).import_spec, focus, batch: rule,
      inventory_threshold: inventoryThreshold,
      issue_filter: query.filter, issue_offset: query.offset, issue_limit: issuePageSize,
    })
    if (data.revision !== raw?.revision || data.sheet !== sheet || (focusCell && !cellMatches(data, focusCell))) {
      throw new ApiError(409, sourceMismatch)
    }
    return data
  }

  async function review(action: ReviewAction) {
    if (busy || stale) return
    const changes = reviewChanges(action, fixes, edits, selected, beforeBatch)
    const query = action.kind === 'page' ? action.page : firstPage
    setBusy(action.kind === 'simulate' ? '正在预览…' : '正在整理…')
    setError('')
    try {
      const data = await prepare(changes, query, action.kind === 'simulate' ? action.batch.rule : undefined)
      if (action.kind === 'simulate') {
        const candidate = data.batch
        if (!candidate || candidate.count !== candidate.rows.length || (candidate.count && !candidate.sample.length)) {
          throw new Error('未能取得完整的修正预览。')
        }
        setBatch({ rule: action.batch.rule, preview: candidate, remaining: data.issue_count, warnings: data.warnings })
        return
      }
      // 预览与确认分开请求，文件在两次操作之间变化时保留本地修正，不套用旧行号。
      if (action.kind === 'confirm') {
        if (action.batch.remaining !== data.issue_count) throw new Error('问题数量与预览不一致，请重新预览。')
        setBeforeBatch(fixes)
        setBatch(undefined)
      } else if (action.kind !== 'page') setBeforeBatch(undefined)
      if (action.kind === 'apply' || action.kind === 'clear') setEdits({})
      if (action.kind === 'preview') {
        // 切回同一版本的表格时保留尚未提交的输入，跳过已移除的原列。
        setEdits(data.issue_count ? Object.fromEntries(Object.entries(edits).filter(([key]) =>
          selected.has(Number(key.split('-')[1]))
        )) : {})
      }
      if (action.kind === 'undo') edit(action.key)
      setOriginals(previous => ({ ...previous, ...originalValues(data) }))
      setFixes(changes)
      setPage(query)
      setResult(data)
      go(2)
    } catch (err) {
      handleError(err)
    } finally {
      setBusy('')
    }
  }

  async function proceed() {
    if (busy || stale || !canProceed) return
    if (batch) return review({ kind: batch.preview ? 'confirm' : 'simulate', batch })
    if (step === 0) {
      preferredMode.current = mode
      rememberSelection(columns)
      return go(1)
    }
    if (step === 1 || fixing) return review({ kind: step === 1 ? 'preview' : 'apply' })
    if (readOnly) return
    setBusy('正在保存…')
    setError('')
    if (focusCell || visibleFixes.length) {
      try {
        const checked = await prepare(fixes)
        if (checked.issue_count) {
          setResult(checked)
          setPage(firstPage)
          return setBusy('')
        }
      } catch (err) {
        handleError(err)
        return setBusy('')
      }
    }
    try {
      const imported = config()
      if (onApply) {
        await onApply(imported)
        onClose()
      } else {
        const purpose = mode === 'sales' ? '按商品汇总销售额' : mode === 'inventory'
          ? '按行计算补货量，按缺口从大到小列出需补货的商品' : `保留 ${columns.length} 个字段`
        const flow = await flowApi.create({
          name: flowName.trim(),
          description: `从 ${imported.filename}${sheet ? ` 的「${sheet}」` : ''} 读取数据，${purpose}。`,
          dsl: buildImportFlow(imported, inventoryThreshold),
        })
        onClose()
        navigate(`/flows/${flow.id}?from=import`)
      }
    } catch (err) {
      setError(failure(err))
      setBusy('')
    }
  }

  function back() {
    if (batch) return editBatch()
    if (focusCell) return onClose()
    if (picking && file) setPicking(false)
    else if (step > 0) go(step - 1)
    else onClose()
    setError('')
  }
  const action = batch ? (batch.preview ? `确认修正 ${batch.preview.count.toLocaleString()} 处` : '预览修正')
    : step === 0 ? '映射字段' : step === 1 ? '预览数据' : fixing ? '应用修正' : onApply ? '应用到节点' : '创建并打开'

  return (
    <dialog ref={dialog} aria-label={title} aria-busy={!!busy}
      className="ds-modal-in fixed inset-0 m-auto max-h-[90dvh] w-[min(900px,94vw)] flex-col overflow-hidden rounded-2xl border border-(--border) bg-(--bg1) p-0 text-[13px] text-(--text) shadow-(--shadow-high) backdrop:bg-black/60 backdrop:backdrop-blur-sm open:flex max-md:h-dvh max-md:max-h-dvh max-md:w-screen max-md:max-w-none max-md:rounded-none motion-reduce:animate-none"
      onCancel={event => {
        event.preventDefault()
        if (download.current) download.current.abort()
        else if (!busy) batch && !stale ? editBatch() : onClose()
      }}
      onClick={event => event.stopPropagation()}
      onKeyDown={event => {
        event.stopPropagation()
        if (event.key !== 'Escape' || event.nativeEvent.isComposing) return
        const open = dialog.current?.querySelector<HTMLButtonElement>('.ds-pop')?.parentElement?.querySelector('button')
        if (open) { event.preventDefault(); open.click(); open.focus() }
      }}>
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-(--border) px-4 py-4 md:px-6">
        <h2 className="text-[16px] font-semibold">{title}{readOnly && ' · 只读'}</h2>
        {!focusCell && <ol className="flex items-center gap-2 max-md:order-last max-md:w-full max-md:justify-between md:gap-4">
          {steps.map((name, i) => (
            <li key={name} aria-current={step === i ? 'step' : undefined}>
              <button disabled={i >= step || !!busy || !!batch || stale} onClick={() => go(i)}
                className={`flex items-center gap-1.5 ${step === i ? 'font-medium text-(--text-info)' : 'text-(--text-2)'}`}>
                <span className={`grid size-5 place-items-center rounded-full text-[11px] ${step === i ? 'bg-(--accent-active) text-white' : i < step ? 'bg-(--ok-soft) text-(--text-ok)' : 'bg-(--bg3)'}`}>
                  {i < step ? <Icon name="check" size={13} /> : i + 1}
                </span>
                {name}
              </button>
            </li>
          ))}
        </ol>}
        <button aria-label="关闭" className="btn btn-ghost p-1.5" onClick={onClose} disabled={!!busy}><Icon name="close" size={18} /></button>
      </header>
      <div ref={body} tabIndex={-1} className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-4 outline-none md:p-6">
        {focusCell && !result && !busy && <p role="alert">{error}</p>}
        <fieldset disabled={!!busy || stale} className="min-w-0 space-y-4">
          {picking && <FilePicker assets={assets} loadError={listError} onChoose={choose} onUpload={upload} original={initialConfig}
            onInventorySample={!file && !initialConfig && !onApply && (!initialMode || initialMode === 'inventory') ? () => upload('inventory') : undefined} />}
          {visible && <>
            <SourceBar file={file!} data={raw} sheet={sheet} encoding={encoding}
              onRead={step === 0 && !focusCell ? (s, enc) => read(file!, s, enc) : undefined}
              onReplace={focusCell || batch ? undefined : () => { go(0); setPicking(true) }} />
            {initialConfig && raw && !focusCell && !batch && <ReplacementSummary initial={initialConfig} original={originalTable} current={config()}
              data={raw} compact={step !== 0} />}
            {step === 0 && notice && <p role="status" className="text-(--text-info)">{notice}</p>}
            {(batch?.warnings ?? (step === 2 ? result : raw)?.warnings)?.map((warning, i) =>
              <p role="status" key={i} className="text-(--text-warn)">{warning}</p>)}
            {step === 0 && raw && <FileDetails data={raw} mode={mode} editing={!!onApply} onMode={value => {
              preferredMode.current = value
              setMode(value)
            }} />}
            {step === 1 && raw && <Mapping data={raw} mode={mode} columns={columns}
              threshold={inventoryThreshold !== undefined ? { value: threshold, invalid: invalidThreshold, onChange: setThreshold } : undefined}
              onChange={updated => { rememberSelection(updated); setMappings({ ...mappings, [mode]: updated }); setError('') }} />}
            {step === 2 && result && (batch
              ? <BatchEditor columns={outputColumns} groups={result.issue_groups ?? []} batch={batch} onChange={editBatch} />
              : <Preview config={config()} result={result} edits={edits} originals={originals} page={page}
                  canRestore={!!beforeBatch} onEdit={edit} onReset={() => setEdits({})} onReview={review}
                  onBatch={editBatch} onDownload={exportIssues} />)}
            {step === 2 && onApply && !fixing && (
              <p className="rounded-lg bg-(--accent-soft) px-3 py-2 leading-5 text-(--text-info)">
                {focusCell && !saved && '此节点将启用字段映射。'}{(chooseReplacement || focusCell) && '本次将保存整个草稿。'}
                原文件和已发布版本保持不变。仅跟随草稿的调用方会读到保存后的改动。
              </p>
            )}
            {step === 2 && !fixing && !onApply && (
              <label className="flex flex-wrap items-center gap-3 font-medium">
                流程名称
                <input className="input min-w-0 flex-1 font-normal" value={flowName} maxLength={128} aria-label="流程名称" placeholder="输入流程名称" onChange={e => setName(e.target.value)} />
              </label>
            )}
          </>}
        </fieldset>
      </div>
      {error && (!focusCell || result) && <div role="alert" className="flex max-h-[16dvh] shrink-0 items-center gap-3 overflow-auto bg-(--danger-soft) px-4 py-2 break-words text-(--text-danger) md:px-6">
        <span className="min-w-0 flex-1">{error}</span>
        {visible && !focusCell && <button className="btn" onClick={() => read(file!, sheet, encoding)}>重新读取</button>}
      </div>}
      <footer className="flex shrink-0 items-center justify-end gap-2 border-t border-(--border) px-4 py-3 pb-[max(12px,env(safe-area-inset-bottom))] md:px-6">
        <span className="mr-auto truncate text-(--text-2)" role="status">{busy}</span>
        {busy === downloadStatus ? (
          <button type="button" className="btn shrink-0 py-2" onClick={() => download.current?.abort()}>取消下载</button>
        ) : (
          <button className="btn shrink-0 py-2" disabled={!!busy} onClick={stale ? onClose : back}>
            {stale || (focusCell && !batch) ? (onApply ? '返回流程' : '取消') : batch ? '返回问题' : picking && file ? '返回当前表' : step > 0 ? '上一步' : '取消'}
          </button>
        )}
        {visible && !stale && <button className="btn btn-primary shrink-0 px-4 py-2" disabled={!!busy || !canProceed || (readOnly && step === 2 && !fixing && !batch)} onClick={proceed}>
          {action}{step < 2 && <Icon name="arrow" size={15} />}
        </button>}
      </footer>
    </dialog>
  )
}
