import { useRef, useState } from 'react'
import type { FileAsset } from '../../types'
import type { ImportConfig, ImportMode, LegacyImportConfig, PreparedFile } from '../../lib/fileImport'
import { formatTime } from '../../lib/format'
import { Choice, Icon, SheetPreview } from './Parts'

function FileBadge({ file }: { file: FileAsset }) {
  const csv = file.filename.toLowerCase().endsWith('.csv')
  return (
    <span className={`grid size-10 shrink-0 place-items-center rounded-xl text-[11px] font-bold ${csv ? 'bg-(--accent-soft) text-(--text-info)' : 'bg-(--ok-soft) text-(--text-ok)'}`}>
      {csv ? 'CSV' : file.filename.split('.').at(-1)?.toUpperCase()}
    </span>
  )
}

export function FilePicker({ assets, loadError, onChoose, onUpload, onInventorySample, original }: {
  assets: FileAsset[] | null
  loadError: string
  onChoose: (file: FileAsset) => void
  onUpload: (files: FileList | null) => void
  onInventorySample?: () => void
  original?: ImportConfig | LegacyImportConfig
}) {
  const input = useRef<HTMLInputElement>(null)
  const [drag, setDrag] = useState(false)
  const [query, setQuery] = useState('')
  const filtered = assets?.filter(f => f.filename.toLowerCase().includes(query.toLowerCase().trim()))
  return (
    <div className="space-y-5">
      {original && (
        <div className="rounded-xl border border-(--border) bg-(--bg2) px-4 py-3">
          <p className="flex flex-wrap items-center gap-x-2">
            <span className="text-(--text-2)">当前节点</span>
            <strong className="min-w-0 truncate" title={original.filename}>{original.filename}</strong>
            {original.sheet && <span className="break-all text-(--text-2)">工作表 · {original.sheet}</span>}
            {original.import_spec && <span className="text-(--text-2)">{original.import_spec.columns.length} 个字段</span>}
          </p>
        </div>
      )}
      <input ref={input} type="file" hidden accept=".csv,.xlsx,.xlsm" aria-label="选择本机表格" onChange={(event) => {
        onUpload(event.target.files)
        event.target.value = ''
      }} />
      <button type="button" onClick={() => input.current?.click()} title="上传后文件会保留在文件库，取消导入也不会删除"
        onDragOver={(event) => { event.preventDefault(); setDrag(true) }}
        onDragLeave={() => setDrag(false)}
        onDrop={(event) => { event.preventDefault(); setDrag(false); onUpload(event.dataTransfer.files) }}
        className={`group flex w-full cursor-pointer flex-col items-center gap-2 rounded-2xl border border-dashed px-3 py-7 text-center transition-colors hover:border-(--accent) hover:bg-(--accent-soft) md:py-10 ${drag ? 'border-(--accent) bg-(--accent-soft)' : 'border-(--border-strong) bg-(--bg2)'}`}>
        <span className="pointer-events-none mb-1 rounded-2xl bg-(--accent-soft) p-3 text-(--text-info)"><Icon name="upload" size={24} /></span>
        <span className="pointer-events-none text-[16px] font-semibold"><span className="text-(--text-info)">选择文件</span><span className="max-md:hidden">，或拖到这里</span></span>
        <span className="pointer-events-none text-(--text-2)">上传至文件库 · CSV / XLSX / XLSM · 最大 10 MB</span>
      </button>
      {onInventorySample && (
        <button type="button" className="btn" onClick={onInventorySample} title="将库存样表上传到文件库">
          <Icon name="inventory" />使用库存样表
        </button>
      )}
      {loadError && <p className="text-(--text-warn)" role="alert">{loadError}</p>}
      {!assets && !loadError && <p role="status">正在读取文件库…</p>}
      {assets && assets.length > 0 && (
        <section>
          <div className="mb-3 flex items-center justify-between gap-2">
            <h3 className="font-medium">从文件库选择</h3>
            {assets.length > 4 && <input value={query} onChange={e => setQuery(e.target.value)} className="input max-w-[55%] md:max-w-60" type="search" placeholder="按文件名搜索" aria-label="按文件名搜索" />}
          </div>
          <div className="max-h-52 divide-y divide-(--border-soft) overflow-y-auto rounded-xl border border-(--border)">
            {filtered?.map(asset => (
              <button key={asset.id} className="flex w-full items-center gap-3 px-3 py-2 text-left hover:bg-(--bg2)" onClick={() => onChoose(asset)}>
                <FileBadge file={asset} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium" title={asset.filename}>{asset.filename}</span>
                  <span className="text-xs text-(--text-2)">#{asset.id} · {formatTime(asset.updated_at || asset.created_at)}{original?.file_id === asset.id && ' · 当前节点使用中'}</span>
                </span>
                <Icon name="arrow" />
              </button>
            ))}
            {!filtered?.length && <p className="p-4 text-(--text-2)">找不到匹配的文件</p>}
          </div>
        </section>
      )}
    </div>
  )
}

const encodingLabels = { auto: '自动识别', 'utf-8': 'UTF-8', gbk: 'GBK', gb18030: 'GB18030', 'latin-1': 'Latin-1' }
export function SourceBar({ file, data, sheet, encoding, onRead, onReplace }: {
  file: FileAsset
  data: PreparedFile | null
  sheet: string
  encoding: string
  onRead?: (sheet: string, encoding: string) => void
  onReplace?: () => void
}) {
  const csv = file.filename.toLowerCase().endsWith('.csv')
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <FileBadge file={file} />
      <div className="min-w-0 flex-1">
        <div className="truncate text-[14px] font-medium" title={file.filename}>{file.filename}</div>
        <div className="truncate text-(--text-2)">
          {sheet && !onRead && <>{sheet} · </>}{data && <>{data.total.toLocaleString()} 行 · {data.headers.length} 列</>}
          {!!data?.skipped && <> · 跳过 {data.skipped} 个空行</>}
        </div>
      </div>
      {onRead && (
        <div className="flex w-60 max-w-[48%] items-center gap-2 max-md:order-last max-md:w-full max-md:max-w-none">
          <span className="shrink-0 text-xs text-(--text-2)">{csv ? '编码' : '工作表'}</span>
          <div className="min-w-0 flex-1">
            {csv
              ? <Choice label="CSV 编码" value={encoding} options={Object.keys(encodingLabels)} optionLabels={encodingLabels} onChange={v => onRead('', v)} />
              : <Choice label="工作表" value={sheet} options={file.sheet_names} onChange={v => onRead(v, 'auto')} />}
          </div>
        </div>
      )}
      {onReplace && <button className="btn" onClick={onReplace}>更换文件</button>}
    </div>
  )
}

const modes = [
  { mode: 'sales', title: '销售汇总', copy: '销量乘以单价，再按商品汇总销售额', icon: 'sales' },
  { mode: 'inventory', title: '库存预警', copy: '按行计算库存缺口，生成补货清单', icon: 'inventory' },
  { mode: 'custom', title: '自由选列', copy: '选择保留哪些列，调整列名和数据类型', icon: 'table' },
] as const

export function FileDetails({ data, mode, editing, onMode }: {
  data: PreparedFile
  mode: ImportMode
  editing: boolean
  onMode: (mode: ImportMode) => void
}) {
  if (!data.total) return <p className="text-(--text-warn)">表头下没有数据，请更换文件或工作表。</p>
  return (
    <>
      {!editing && <div className="grid grid-cols-3 gap-2 sm:gap-3" role="group" aria-label="选择处理方式">
          {modes.map(item => (
            <button key={item.mode} aria-pressed={mode === item.mode} aria-label={item.title} title={item.copy} onClick={() => onMode(item.mode)}
              className={`relative flex flex-col items-center gap-2 rounded-xl border px-1 py-3 text-left transition-colors sm:flex-row sm:gap-3 sm:px-3 ${mode === item.mode ? 'border-(--accent) bg-(--accent-soft)' : 'border-(--border) hover:bg-(--bg2)'}`}>
              <span className={mode === item.mode ? 'text-(--text-info)' : 'text-(--text-2)'}><Icon name={item.icon} size={22} /></span>
              <span className="flex-1 text-[14px] font-semibold">{item.title}</span>
              {mode === item.mode && <span className="rounded-full bg-(--accent-active) p-0.5 text-white max-sm:absolute max-sm:top-1 max-sm:right-1"><Icon name="check" size={13} /></span>}
            </button>
          ))}
        </div>}
      <section>
        <h3 className="mb-2 flex flex-wrap items-center gap-x-3 font-medium">
          原表预览
          {data.header_row && data.header_row > 1 && <span className="font-normal text-(--text-2)">表头第 {data.header_row} 行</span>}
        </h3>
        <SheetPreview label="原表预览" headers={data.headers} rows={data.sample} />
      </section>
    </>
  )
}
