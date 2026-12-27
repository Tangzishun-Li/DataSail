import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ApiError, filesApi } from '../api/client'
import { toast } from '../lib/toast'
import type { FileAsset, FileFlowReference, FileReplacementPreview } from '../types'
import { Modal } from './ui'

type Props = {
  asset: FileAsset
  file: File
  onChoose: () => void
  onDownload: (asset: FileAsset) => void
  onRefresh: () => void
  onClose: () => void
  onCreateFlow: (asset: FileAsset) => void
}

type Action = 'replace' | 'copy'
type Problem = { title: string; message: string; uncertain?: boolean }
type Sheet = FileReplacementPreview['sheets'][number]

function Messages({ items }: { items: string[] }) {
  if (!items.length) return null
  return (
    <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-[var(--text-warn)]">
      {items.map((item, index) => <li key={index}>{item}</li>)}
    </ul>
  )
}

function Columns({ label, names, changes, previous }: {
  label: string
  names: string[]
  changes: string[]
  previous?: boolean
}) {
  // 后端从左往右逐个匹配同名表头，仅标记多出来的那些位置。
  const remaining = new Map<string, number>()
  for (const name of changes) remaining.set(name, (remaining.get(name) ?? 0) + 1)
  const changed = new Set<number>()
  for (let i = names.length - 1; i >= 0 && remaining.size > 0; i--) {
    const count = remaining.get(names[i])
    if (!count) continue
    changed.add(i)
    if (count === 1) remaining.delete(names[i])
    else remaining.set(names[i], count - 1)
  }
  return (
    <div className="min-w-0">
      <div className="mb-1.5 text-[11px] text-[var(--text-3)]">{label} · {names.length} 列</div>
      <div className="flex flex-wrap gap-1">
        {!names.length && <span className="text-[var(--text-3)]">无可对照的列</span>}
        {names.map((name, index) => (
          <span key={index} className={`max-w-full rounded px-1.5 py-0.5 ${
            changed.has(index)
              ? previous ? 'bg-[var(--danger-soft)] text-[var(--text-danger)]' : 'bg-[var(--ok-soft)] text-[var(--text-ok)]'
              : 'bg-[var(--bg3)] text-[var(--text-2)]'
          }`}>
            {changed.has(index) && (previous ? '− ' : '+ ')}{name}
          </span>
        ))}
      </div>
    </div>
  )
}

function SheetComparison({ sheet, expanded }: { sheet: Sheet; expanded: boolean }) {
  const { old_columns: before, new_columns: after, removed_columns: removed, added_columns: added } = sheet
  return (
    <details open={expanded} className="border-t border-[var(--border)] first:border-t-0">
      <summary className="cursor-pointer px-3 py-2 hover:bg-[var(--bg-hover)]">
        <span className="mr-2 font-medium text-[var(--text)]">{sheet.name || 'CSV'}</span>
        <span className="tnum text-[var(--text-3)]">{before.length} → {after.length} 列</span>
        {!!removed.length && <span className="ml-2 text-[var(--text-danger)]">移除 {removed.length} 列</span>}
        {!!added.length && <span className="ml-2 text-[var(--text-ok)]">新增 {added.length} 列</span>}
        {!!sheet.warnings.length && <span className="ml-2 text-[var(--text-warn)]">需核对</span>}
      </summary>
      <div className="px-3 pb-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <Columns label="原文件" names={before} changes={removed} previous />
          <Columns label="新文件" names={after} changes={added} />
        </div>
        <Messages items={sheet.warnings} />
      </div>
    </details>
  )
}

/** 最新发布版可能已换过表，不能将第一个仍引用原文件的历史版本标为最新。 */
export function FileReferenceLine({ flow }: { flow: FileFlowReference }) {
  const history = (flow.published_versions ?? []).filter((version) => version !== flow.published_version)
  return (
    <div className="flex flex-wrap items-center gap-1.5 [overflow-wrap:anywhere]">
      <span className="font-medium text-[var(--text)]">{flow.name}</span>
      <span className="mr-auto text-[var(--text-3)]">#{flow.id}</span>
      {flow.draft && <span className="badge badge-blue">草稿</span>}
      {flow.published_version && <span className="badge badge-amber">最新发布 {flow.published_version}</span>}
      {history.length > 3 ? (
        <details className="max-w-full text-[var(--text-warn)]">
          <summary className="cursor-pointer rounded-md bg-[var(--warn-soft)] px-2 py-1">历史版本 · {history.length} 个</summary>
          <p className="mt-1">{history.join('、')}</p>
        </details>
      ) : history.length > 0 && <span className="badge badge-amber">历史版本 {history.join('、')}</span>}
    </div>
  )
}

function Impact({ report }: { report: FileReplacementPreview }) {
  const published = report.flows.reduce((sum, flow) => sum + (flow.published_versions?.length ?? (flow.published_version ? 1 : 0)), 0)
  return (
    <>
      <section>
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <h3 className="text-[13px] font-semibold text-[var(--text)]">直接引用 · {report.flows.length} 个流程</h3>
          {published > 0 && <span className="badge badge-amber">涉及 {published} 个发布版本</span>}
        </div>
        {report.flows.length ? (
          <ul className="divide-y divide-[var(--border)] rounded-lg border border-[var(--border)]">
            {report.flows.map((flow) => (
              <li key={flow.id} className="px-3 py-2">
                <FileReferenceLine flow={flow} />
                <Messages items={flow.risks} />
              </li>
            ))}
          </ul>
        ) : <p>未发现可见草稿或保留的发布版本直接引用此文件。</p>}
        <p className="mt-1.5 text-[11px] text-[var(--text-3)]">
          核对范围包括可见草稿和所有保留的发布版本。仅检查直接引用，不检查间接引用或逐行数据。
        </p>
      </section>
      <section>
        <h3 className="mb-2 text-[13px] font-semibold text-[var(--text)]">工作表和列</h3>
        {!!report.removed_sheets.length && (
          <p className="mb-1.5 text-[var(--text-danger)]">移除工作表 · {report.removed_sheets.join('、')}</p>
        )}
        {!!report.added_sheets.length && (
          <p className="mb-1.5 text-[var(--text-ok)]">新增工作表 · {report.added_sheets.join('、')}</p>
        )}
        {report.sheets.length > 0 && (
          <div className="overflow-hidden rounded-lg border border-[var(--border)]">
            {report.sheets.map((sheet, index) => (
              <SheetComparison
                key={sheet.name}
                sheet={sheet}
                expanded={index === 0 || sheet.warnings.length > 0 || sheet.removed_columns.length > 0}
              />
            ))}
          </div>
        )}
      </section>
    </>
  )
}

function CopySaved({ copy, report }: { copy: FileAsset; report: FileReplacementPreview }) {
  const drafts = report.flows.filter((flow) => flow.draft && flow.can_reuse)
  return (
    <div className="space-y-3">
      <div className="rounded-lg bg-[var(--ok-soft)] p-3">
        <p className="font-semibold text-[var(--text-ok)]">{copy.filename} · #{copy.id}</p>
        <p className="mt-1 text-[var(--text-2)]">已另存为独立文件。原文件 #{report.current.id} 和现有流程引用保持不变。</p>
      </div>
      {drafts.length > 0 && (
        <>
          <p>打开草稿核对字段并确认。若有多个文件来源，请先选择要换表的节点。此操作不会改动已发布版本。</p>
          <ul className="divide-y divide-[var(--border)] rounded-lg border border-[var(--border)]">
            {drafts.map((flow) => (
              <li key={flow.id}>
                <Link
                  to={`/flows/${flow.id}?reuse=file&source=${report.current.id}&asset=${copy.id}`}
                  className="flex items-center justify-between gap-3 px-3 py-2.5 hover:bg-[var(--bg-hover)]"
                >
                  <span>{flow.name} <span className="text-[var(--text-3)]">#{flow.id}</span></span>
                  <span className="shrink-0 text-[var(--text-info)]">在草稿中换文件 →</span>
                </Link>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}

export default function FileReplacementDialog({ asset, file, onChoose, onDownload, onRefresh, onClose, onCreateFlow }: Props) {
  const [report, setReport] = useState<FileReplacementPreview | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [problem, setProblem] = useState<Problem | null>(null)
  const [acknowledged, setAcknowledged] = useState(false)
  const [saving, setSaving] = useState<Action | null>(null)
  const [copy, setCopy] = useState<FileAsset | null>(null)
  const submitting = useRef(false)
  const mounted = useRef(true)

  // 父组件在每次选文件时更换 key。取消、重选和重试均不能将旧预览用于另一份文件。
  useEffect(() => {
    mounted.current = true
    const controller = new AbortController()
    void filesApi.replacementPreview(asset.id, file, controller.signal).then((result) => {
      if (controller.signal.aborted) return
      if (result.current.id !== asset.id || !result.revision) throw new Error('文件版本信息不完整，请重新核对。')
      setReport(result)
    }).catch((error: unknown) => {
      if (controller.signal.aborted) return
      setProblem({ title: '暂时无法核对差异', message: error instanceof Error ? error.message : '请重新选择文件或稍后重试。' })
    })
    return () => {
      mounted.current = false
      controller.abort()
    }
  }, [asset.id, file, attempt])

  const requiresAck = !!report && (
    report.flows.length > 0 || report.removed_sheets.length > 0 || report.warnings.length > 0 ||
    report.sheets.some((sheet) => sheet.removed_columns.length || sheet.warnings.length)
  )
  const current = report?.current ?? asset
  const incoming = report?.incoming ?? { filename: file.name, size: file.size }
  const submit = async (action: Action) => {
    if (!report || copy || submitting.current || (action === 'replace' && requiresAck && !acknowledged)) return
    submitting.current = true
    setSaving(action)
    try {
      const saved = action === 'copy'
        ? await filesApi.upload(file)
        : await filesApi.replace(asset.id, file, report.revision)
      if (!mounted.current) return
      onRefresh()
      if (action === 'copy') {
        setCopy(saved)
      } else {
        toast.success(`已覆盖「${saved.filename}」，文件编号仍为 #${saved.id}`)
        onClose()
      }
    } catch (error: unknown) {
      if (!mounted.current) return
      // 写请求超时可能已落库，禁止按原确认重复提交。409 也必须重新取得预览。
      const conflict = error instanceof ApiError && error.status === 409
      const uncertain = !(error instanceof ApiError) || error.kind !== 'http' || error.status >= 500
      setReport(null)
      setAcknowledged(false)
      setProblem({
        title: conflict ? '文件或直接引用有变化，请重新核对' : uncertain ? '暂时无法确认保存结果' : '文件未保存',
        message: error instanceof Error ? error.message : '请求中断，请检查网络。',
        uncertain,
      })
      if (uncertain || conflict) onRefresh()
    } finally {
      submitting.current = false
      if (mounted.current) setSaving(null)
    }
  }

  const close = () => { if (!submitting.current) onClose() }
  const footer = (
    <div className="w-full space-y-2 text-[12px] text-[var(--text-2)]">
      {!copy && requiresAck && (
        <label className="flex cursor-pointer items-start gap-2 leading-relaxed">
          <input
            type="checkbox"
            checked={acknowledged}
            disabled={!!saving}
            onChange={(event) => setAcknowledged(event.target.checked)}
            className="mt-0.5 shrink-0"
          />
          我已核对影响。覆盖后，引用此文件的草稿和已发布接口都会读取新内容，包括按版本号调用的历史接口。
        </label>
      )}
      <div className="flex flex-wrap items-center justify-end gap-2">
        <button type="button" className="btn max-md:min-h-10" disabled={!!saving} onClick={close}>
          {copy ? '完成' : problem?.uncertain ? '返回文件列表' : '取消'}
        </button>
        {copy ? (
          <button type="button" className="btn btn-primary max-md:min-h-10" onClick={() => onCreateFlow(copy)}>用新文件生成流程</button>
        ) : report ? (
          <>
            <button type="button" className="btn btn-primary max-md:min-h-10" disabled={!!saving} onClick={() => submit('copy')}>
              {saving === 'copy' ? '另存中…' : '另存为新文件'}
            </button>
            <button
              type="button"
              className="btn btn-danger max-md:min-h-10"
              disabled={!!saving || (requiresAck && !acknowledged)}
              onClick={() => submit('replace')}
            >
              {saving === 'replace' ? '覆盖中…' : '确认覆盖原文件'}
            </button>
          </>
        ) : problem && !problem.uncertain ? (
          <button type="button" className="btn btn-primary max-md:min-h-10" onClick={() => {
            setProblem(null)
            setAttempt((old) => old + 1)
          }}>重新核对</button>
        ) : null}
      </div>
    </div>
  )

  return (
    <Modal title={copy ? '已另存为新文件' : '替换文件前核对'} width={680} onClose={close} footer={footer}>
      <div
        className="space-y-4 text-[12px] leading-relaxed text-[var(--text-2)] [overflow-wrap:anywhere] max-md:max-h-[calc(100dvh-15rem-env(safe-area-inset-bottom))] max-md:overflow-y-auto max-md:overscroll-contain"
        onTouchStart={(event) => event.stopPropagation()}
      >
        {copy && report ? <CopySaved copy={copy} report={report} /> : (
          <>
            <div className="grid overflow-hidden rounded-lg border border-[var(--border)] sm:grid-cols-2">
              <div className="min-w-0 p-3">
                <div className="flex items-center justify-between gap-2 text-[11px]">
                  <span>原文件 · #{current.id}</span>
                  <button type="button" disabled={!!saving} onClick={() => onDownload(current)} className="text-[var(--text-info)] hover:underline">下载原件</button>
                </div>
                <div className="my-0.5 font-semibold text-[var(--text)]">{current.filename}</div>
                <div className="tnum text-[11px] text-[var(--text-3)]">
                  {current.size.toLocaleString()} 字节{current.sheet_names.length > 0 && ` · ${current.sheet_names.length} 张工作表`}
                </div>
              </div>
              <div className="min-w-0 bg-[var(--accent-soft)] p-3">
                <div className="flex items-center justify-between gap-2 text-[11px]">
                  <span>所选文件</span>
                  {!problem?.uncertain && <button type="button" disabled={!!saving} onClick={onChoose} className="text-[var(--text-info)] hover:underline">重新选择</button>}
                </div>
                <div className="my-0.5 font-semibold text-[var(--text)]">{incoming.filename}</div>
                <div className="tnum text-[11px] text-[var(--text-3)]">
                  {incoming.size.toLocaleString()} 字节{report && report.incoming.sheet_names.length > 0 && ` · ${report.incoming.sheet_names.length} 张工作表`}
                </div>
              </div>
            </div>
            {problem ? (
              <div role="alert" className="space-y-1 rounded-lg bg-[var(--warn-soft)] p-3 text-[var(--text-warn)]">
                <p className="font-semibold">{problem.title}</p>
                <p>{problem.message}</p>
                {problem.uncertain && <p>请先回到文件列表核对文件编号和更新时间，避免重复提交。</p>}
              </div>
            ) : report ? (
              <>
                <div>
                  <p>覆盖会保留原文件名和编号，替换原内容。另存会创建独立文件，现有流程继续使用原件。</p>
                  <Messages items={report.warnings} />
                </div>
                <Impact report={report} />
              </>
            ) : <p role="status" className="py-4 text-center">正在核对工作表、列和流程引用，原文件尚未改动…</p>}
          </>
        )}
      </div>
    </Modal>
  )
}
