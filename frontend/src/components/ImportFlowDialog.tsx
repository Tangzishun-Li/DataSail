import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { filesApi, flowApi } from '../api/client'
import { buildImportFlow, suggestColumns, suggestName } from '../lib/fileImport'
import type { ImportColumn, ImportConfig, ImportFix, ImportMode, PreparedFile } from '../lib/fileImport'
import type { FileAsset } from '../types'
import { FileDetails, FilePicker, SourceBar } from './import/FileStep'
import Mapping, { mappingIssue } from './import/Mapping'
import { cellKey, Icon } from './import/Parts'
import Preview from './import/Preview'

interface Props {
  onClose: () => void
  initialFile?: FileAsset
  initialConfig?: ImportConfig
  onApply?: (config: ImportConfig) => void
}

const steps = ['选择文件', '映射字段', '预览数据']

function failure(error: unknown) {
  return error instanceof Error ? error.message : '无法读取数据，请稍后再试。'
}

export default function ImportFlowDialog({ onClose, initialFile, initialConfig, onApply }: Props) {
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
  const [result, setResult] = useState<PreparedFile | null>(null)
  const [mode, setMode] = useState<ImportMode>(saved?.mode ?? 'custom')
  const preferredMode = useRef(saved?.mode)
  const customConfirmed = useRef(saved?.mode === 'custom')
  const selectedSales = useRef(new Set(saved?.mode === 'sales' ? saved.columns.map(column => column.target) : []))
  const [mappings, setMappings] = useState<Partial<Record<ImportMode, ImportColumn[]>>>(
    saved ? { [saved.mode]: saved.columns } : {}
  )
  const [name, setName] = useState<string>()
  const [fixes, setFixes] = useState<ImportFix[]>(saved?.fixes ?? [])
  const [originals, setOriginals] = useState<Record<string, string>>({})
  const [edits, setEdits] = useState<Record<string, string>>({})
  const revision = useRef(saved?.revision)
  const columns = mappings[mode] ?? []
  const flowName = name ?? suggestName(file?.filename ?? '', mode)
  const visible = !picking && !!file
  const fixing = step === 2 && !!result?.issue_count
  const title = onApply ? '调整表格映射' : '从表格创建流程'
  const canProceed = step === 0 ? visible && !!raw?.total
    : step === 1 ? !mappingIssue(columns)
      : fixing ? result!.issues.some(issue => edits[cellKey(issue)]?.trim()) : !!result && (!!onApply || !!flowName.trim())

  useLayoutEffect(() => {
    const panel = dialog.current!
    panel.showModal()
    return () => panel.close()
  }, [])

  useLayoutEffect(() => {
    if (body.current) body.current.scrollTop = 0
  }, [step, picking, result])

  function go(next: number) {
    setError('')
    setStep(next)
    body.current?.focus({ preventScroll: true })
  }

  function rememberSelection(selection: ImportColumn[]) {
    if (mode === 'custom') {
      customConfirmed.current = true
      return
    }
    // 区分主动选择的无名列和从未匹配过的字段，后者换表后仍可自动推荐。
    for (const column of selection) {
      if (column.index >= 0) selectedSales.current.add(column.target)
    }
  }

  async function read(asset: FileAsset, selectedSheet = '', codec = 'auto') {
    setFile(asset)
    setSheet(selectedSheet)
    setEncoding(codec)
    setRaw(null)
    setResult(null)
    setPicking(false)
    go(0)
    setBusy('正在读取…')
    try {
      const data = await filesApi.prepare(asset.id, { sheet: selectedSheet, encoding: codec })
      setSheet(data.sheet)
      setRaw(data)
      // 用户还在挑选工作表时，不把第一张工作表的自动推断当成已确认的映射。
      const sameRevision = revision.current === data.revision
      const priorSales = mappings.sales?.filter(column => selectedSales.current.has(column.target))
      const sales = suggestColumns(data.headers, 'sales', priorSales, sameRevision)
      const custom = suggestColumns(data.headers, 'custom', customConfirmed.current ? mappings.custom : undefined, sameRevision).slice(0, 512)
      if (!onApply && !preferredMode.current) setMode(sales.filter(c => c.index >= 0).length >= 2 ? 'sales' : 'custom')
      setMappings({ sales, custom })
      // 行号只有在同一个文件版本、工作表和编码下才能复用。
      if (!sameRevision) {
        setNotice(fixes.length || Object.keys(edits).length ? '表格来源已更改，已移除旧的单元格修正。请重新确认。' : '')
        setFixes([])
        setOriginals({})
        setEdits({})
      }
      revision.current = data.revision
    } catch (err) {
      setError(failure(err))
    } finally {
      setBusy('')
    }
  }

  function choose(asset: FileAsset) {
    const preferred = sheet || initialConfig?.sheet || ''
    return read(asset, asset.sheet_names.includes(preferred) ? preferred : asset.sheet_names[0] || '')
  }

  // 以当前文件库为准，原节点指向的文件可能已更名、被替换或移除。
  useEffect(() => {
    let active = true
    filesApi.list().then(list => {
      if (!active) return
      setAssets(current => current ? [...current, ...list.filter(f => !current.some(v => v.id === f.id))] : list)
      if (!initialConfig && !initialFile) return
      const asset = list.find(item => item.id === (initialFile?.id ?? initialConfig?.file_id))
      if (asset) {
        void read(asset, initialConfig?.sheet || asset.sheet_names[0] || '', initialConfig?.encoding || 'auto')
      } else {
        setError('找不到原文件，请重新选择。原来的字段映射会尽量保留。')
        setPicking(true)
        setBusy('')
      }
    }).catch(err => {
      if (!active) return
      setListError(failure(err))
      if (initialFile) void read(initialFile, initialConfig?.sheet || '', initialConfig?.encoding || 'auto')
      else if (initialConfig) { setBusy(''); setPicking(true) }
    })
    return () => { active = false }
  }, [])

  async function upload(files: FileList | null) {
    if (!files?.length || busy) return
    const input = files[0]
    if (files.length !== 1) return setError('一次请选择一份表格。')
    if (!/\.(csv|xlsx|xlsm)$/i.test(input.name)) return setError('请选择 CSV、XLSX 或 XLSM 文件。')
    if (!input.size) return setError('文件为空，请选择有数据的表格。')
    if (input.size > 10 * 1024 * 1024) return setError('文件超过 10 MB，请精简后再上传。')
    setBusy('正在上传…')
    setError('')
    try {
      const asset = await filesApi.upload(input)
      setAssets(list => [asset, ...(list ?? []).filter(f => f.id !== asset.id)])
      await choose(asset)
    } catch (err) {
      setError(failure(err))
      setBusy('')
    }
  }

  function config(changes = fixes): ImportConfig {
    const selected = new Set(columns.map(column => column.index))
    return {
      file_id: file!.id, filename: file!.filename, sheet_names: file!.sheet_names,
      sheet, encoding, has_header: true,
      import_spec: {
        mode, revision: raw!.revision,
        columns: columns.map(col => ({ ...col, target: col.target.trim() })),
        fixes: changes.filter(item => selected.has(item.index)),
      },
    }
  }

  async function preview(undo?: string) {
    const changes = new Map(fixes.map(fix => [cellKey(fix), fix]))
    const pending = { ...edits }
    if (undo) {
      // 撤销只影响当前格，其他尚未应用的输入留在编辑框中。
      changes.delete(undo)
      delete pending[undo]
    } else if (fixing) {
      for (const issue of result!.issues) {
        const key = cellKey(issue)
        if (!edits[key]?.trim()) continue
        changes.set(key, { row: issue.row, index: issue.index, value: edits[key] })
        delete pending[key]
      }
    }
    setBusy('正在整理…')
    setError('')
    try {
      const data = await filesApi.prepare(file!.id, { sheet, encoding, import_spec: config([...changes.values()]).import_spec })
      if (data.revision !== revision.current) {
        setError('文件已更新，请返回选择文件，重新读取后再继续。')
        return
      }
      setOriginals(previous => ({ ...previous, ...Object.fromEntries(data.issues.map(item => [cellKey(item), item.value])) }))
      // 未通过转换的值只能作为草稿。返回映射修改类型后，重新从原值预览。
      for (const issue of data.issues) {
        const key = cellKey(issue)
        const rejected = changes.get(key)
        if (rejected) {
          pending[key] = rejected.value
          changes.delete(key)
        }
      }
      setFixes([...changes.values()])
      setEdits(data.issue_count ? pending : {})
      setResult(data)
      go(2)
    } catch (err) {
      setError(failure(err))
    } finally {
      setBusy('')
    }
  }

  async function proceed() {
    if (busy || !canProceed) return
    if (step === 0) {
      preferredMode.current = mode
      rememberSelection(columns)
      return go(1)
    }
    if (step === 1 || fixing) return preview()
    setBusy('正在保存…')
    setError('')
    try {
      const imported = config()
      if (onApply) {
        onApply(imported)
        onClose()
      } else {
        const flow = await flowApi.create({
          name: flowName.trim(),
          description: `从 ${imported.filename}${sheet ? ` 的「${sheet}」` : ''} 读取数据，${mode === 'sales' ? '按商品汇总销售额' : `保留 ${columns.length} 个字段`}。`,
          dsl: buildImportFlow(imported),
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
    if (picking && file) setPicking(false)
    else if (step > 0) go(step - 1)
    else onClose()
    setError('')
  }
  const action = step === 0 ? '映射字段' : step === 1 ? '预览数据' : fixing ? '应用修正' : onApply ? '应用到节点' : '创建并打开'

  return (
    <dialog ref={dialog} aria-label={title} aria-busy={!!busy}
      className="ds-modal-in fixed inset-0 m-auto max-h-[90dvh] w-[min(900px,94vw)] flex-col overflow-hidden rounded-2xl border border-(--border) bg-(--bg1) p-0 text-[13px] text-(--text) shadow-(--shadow-high) backdrop:bg-black/60 backdrop:backdrop-blur-sm open:flex max-md:h-dvh max-md:max-h-dvh max-md:w-screen max-md:max-w-none max-md:rounded-none motion-reduce:animate-none"
      onCancel={event => { event.preventDefault(); if (!busy) onClose() }}
      onClick={event => event.stopPropagation()}
      onKeyDown={event => {
        event.stopPropagation()
        if (event.key !== 'Escape' || event.nativeEvent.isComposing) return
        const open = dialog.current?.querySelector<HTMLButtonElement>('.ds-pop')?.parentElement?.querySelector('button')
        if (open) { event.preventDefault(); open.click(); open.focus() }
      }}>
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-(--border) px-4 py-4 md:px-6">
        <h2 className="text-[16px] font-semibold">{title}</h2>
        <ol className="flex items-center gap-2 max-md:order-last max-md:w-full max-md:justify-between md:gap-4">
          {steps.map((name, i) => (
            <li key={name} aria-current={step === i ? 'step' : undefined}>
              <button disabled={i >= step || !!busy} onClick={() => go(i)}
                className={`flex items-center gap-1.5 text-xs ${step === i ? 'font-medium text-(--text-info)' : 'text-(--text-2)'}`}>
                <span className={`grid size-5 place-items-center rounded-full text-[11px] ${step === i ? 'bg-(--accent-active) text-white' : i < step ? 'bg-(--ok-soft) text-(--text-ok)' : 'bg-(--bg3)'}`}>
                  {i < step ? <Icon name="check" size={13} /> : i + 1}
                </span>
                {name}
              </button>
            </li>
          ))}
        </ol>
        <button aria-label="关闭" className="btn btn-ghost p-1.5" onClick={onClose} disabled={!!busy}><Icon name="close" size={18} /></button>
      </header>
      <div ref={body} tabIndex={-1} className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-4 outline-none md:p-6">
        <fieldset disabled={!!busy} className="min-w-0 space-y-5">
          {picking && <FilePicker assets={assets} loadError={listError} onChoose={choose} onUpload={upload} />}
          {visible && <>
            <SourceBar file={file!} data={raw} sheet={sheet} encoding={encoding}
              onRead={step === 0 ? (s, enc) => read(file!, s, enc) : undefined}
              onReplace={() => { go(0); setPicking(true) }} />
            {step === 0 && notice && <p role="status" className="text-(--text-warn)">{notice}</p>}
            {(step === 2 ? result : raw)?.warnings.map((warning, i) => <p role="status" key={i} className="text-(--text-warn)">{warning}</p>)}
            {step === 0 && raw && <FileDetails data={raw} mode={mode} editing={!!onApply} onMode={value => {
              preferredMode.current = value
              setMode(value)
            }} />}
            {step === 1 && raw && <Mapping data={raw} mode={mode} columns={columns}
              onChange={updated => { rememberSelection(updated); setMappings({ ...mappings, [mode]: updated }); setError('') }} />}
            {step === 2 && result && <Preview config={config()} result={result} edits={edits} originals={originals}
              onEdit={(key, value) => setEdits(current => ({ ...current, [key]: value }))} onUndo={preview} />}
            {step === 2 && !fixing && !onApply && (
              <label className="flex flex-wrap items-center gap-3 font-medium">
                流程名称
                <input className="input min-w-0 flex-1 font-normal" value={flowName} maxLength={128} aria-label="流程名称" placeholder="输入流程名称" onChange={e => setName(e.target.value)} />
              </label>
            )}
          </>}
        </fieldset>
      </div>
      {error && <div role="alert" className="flex max-h-[16dvh] shrink-0 items-center gap-3 overflow-auto bg-(--danger-soft) px-4 py-2 break-words text-(--text-danger) md:px-6">
        <span className="min-w-0 flex-1">{error}</span>
        {visible && <button className="btn" onClick={() => read(file!, sheet, encoding)}>重新读取</button>}
      </div>}
      <footer className="flex shrink-0 items-center justify-end gap-2 border-t border-(--border) px-4 py-3 pb-[max(12px,env(safe-area-inset-bottom))] md:px-6">
        <span className="mr-auto text-xs text-(--text-2)" role="status">
          {busy || (visible && <span className="max-sm:hidden">只保存映射和修正，原文件不变</span>)}
        </span>
        <button className="btn py-2" disabled={!!busy} onClick={back}>{step > 0 || (picking && file) ? '上一步' : '取消'}</button>
        {visible && <button className="btn btn-primary px-4 py-2" disabled={!!busy || !canProceed} onClick={proceed}>
          {action}{step < 2 && <Icon name="arrow" size={15} />}
        </button>}
      </footer>
    </dialog>
  )
}
