import { useEffect, useState } from 'react'
import { filesApi } from '../api/client'
import type { FileAsset, FileRefs } from '../types'
import type { PreparedFile } from '../lib/fileImport'
import FileUsageImpact from './FileUsageImpact'
import { SourceBar } from './import/FileStep'
import { SheetPreview } from './import/Parts'
import { LoadError, TableSkeleton } from './Skeleton'
import { Modal, Segmented } from './ui'

export type FileInfoTab = 'table' | 'refs'
export type ImportAsset = FileAsset & { preferredSheet?: string; preferredEncoding?: string }

export default function FileInfoDialog({ file, initialTab, onClose, onImport, onDownload }: {
  file: FileAsset
  initialTab: FileInfoTab
  onClose: () => void
  onImport: (file: ImportAsset) => void
  onDownload: (file: FileAsset) => void
}) {
  const [tab, setTab] = useState(initialTab)
  const [sheet, setSheet] = useState(file.sheet_names?.[0] ?? '')
  const [encoding, setEncoding] = useState('auto')
  const [table, setTable] = useState<PreparedFile | null>(null)
  const [refs, setRefs] = useState<FileRefs | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    if (tab === 'table' ? table : refs) return
    let active = true
    const controller = new AbortController()
    setError('')
    const request = tab === 'table'
      ? filesApi.prepare(file.id, { sheet, encoding }, controller.signal).then(data => { if (active) setTable(data) })
      : filesApi.refs(file.id, controller.signal).then(data => { if (active) setRefs(data) })
    request.catch((err) => {
      if (active) setError(err instanceof Error ? err.message : '加载失败，请重试')
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [file.id, tab, table, refs, sheet, encoding, retry])

  return (
    <Modal title={refs?.current?.filename ?? file.filename} width={780} onClose={onClose} footer={
      <>
        <button type="button" className="btn mr-auto" onClick={() => onDownload(file)}>下载原件</button>
        <button type="button" className="btn" onClick={onClose}>关闭</button>
        <button type="button" className="btn btn-primary" onClick={() => onImport({
          ...file, preferredSheet: sheet, preferredEncoding: encoding,
        })}>生成流程</button>
      </>
    }>
      <div className="space-y-4 text-[13px] text-(--text)">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Segmented<FileInfoTab> value={tab} onChange={value => {
            if (value !== tab) {
              setError('')
              setTab(value)
            }
          }} options={[
            { value: 'table', label: '表格预览' },
            { value: 'refs', label: `流程引用 · ${refs?.total ?? file.ref_count ?? 0}` },
          ]} />
          <span className="text-xs text-(--text-3)">文件 #{file.id}</span>
        </div>
        {tab === 'table' && (
          <SourceBar file={file} data={table} sheet={sheet} encoding={encoding} onRead={(next, codec) => {
            if (next === sheet && codec === encoding) return
            setTable(null)
            setError('')
            setSheet(next)
            setEncoding(codec)
          }} />
        )}
        {error ? (
          <LoadError compact message={error} onRetry={() => setRetry(i => i + 1)} />
        ) : tab === 'table' && table ? (
          <>
            {table.warnings.map((warning, i) => (
              <p key={i} className="rounded-lg bg-(--warn-soft) px-3 py-2 text-(--text-warn)">{warning}</p>
            ))}
            {table.sample.length > 0 ? (
              <>
                <p className="text-xs text-(--text-2)">
                  {table.header_row ? `第 ${table.header_row} 行是表头` : '以首个非空行为表头'}
                  {' · '}显示前 {table.sample.length} 行
                </p>
                <SheetPreview headers={table.headers} rows={table.sample} label="原表预览" />
              </>
            ) : <p className="py-4 text-center text-(--text-2)">只有表头，没有数据行。可以切换工作表。</p>}
          </>
        ) : tab === 'refs' && refs ? (
          <FileUsageImpact flows={refs.flows} impact={refs.impact} sourceId={file.id} />
        ) : <TableSkeleton rows={3} cols={3} />}
      </div>
    </Modal>
  )
}
