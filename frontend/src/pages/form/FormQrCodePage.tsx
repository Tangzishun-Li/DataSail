// 表单二维码管理页（Run65-P7-4）
// 路由：/forms/qrcode → FormQrCodePage
// 功能：批量选择表单 → 配置尺寸/格式/布局 → 实时预览 → 下载 ZIP / 打印
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { formApi, getApiBase, triggerBlobDownload } from '../api/client'
import type { FormListItem } from '../types'
import { Modal } from '../components/ui'

type QrFormat = 'png' | 'svg'
type QrSize = 'small' | 'medium' | 'large'
type QrLayout = 'grid' | 'list'

const SIZE_LABELS: Record<QrSize, string> = { small: '小 (200px)', medium: '中 (400px)', large: '大 (800px)' }
const LAYOUT_LABELS: Record<QrLayout, string> = { grid: '网格 2x2', list: '列表 2 个/页' }

export default function FormQrCodePage() {
  const navigate = useNavigate()
  const [forms, setForms] = useState<FormListItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [size, setSize] = useState<QrSize>('medium')
  const [format, setFormat] = useState<QrFormat>('png')
  const [layout, setLayout] = useState<QrLayout>('grid')
  const [busy, setBusy] = useState(false)
  const [printOpen, setPrintOpen] = useState(false)

  useEffect(() => {
    formApi.list({ page_size: 100 }).then(r => {
      setForms(r.items)
      setLoading(false)
    }).catch(e => {
      setError(e?.message || '加载失败')
      setLoading(false)
    })
  }, [])

  const toggle = (id: number) => {
    setSelected(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id); else next.add(id)
      return next
    })
  }

  const toggleAll = () => {
    if (selected.size === forms.length) setSelected(new Set())
    else setSelected(new Set(forms.map(f => f.id)))
  }

  const selectedForms = useMemo(
    () => forms.filter(f => selected.has(f.id)),
    [forms, selected],
  )

  const qrUrl = useCallback((formId: number) => formApi.getQrcodeUrl(formId, { size, format }), [size, format])

  const handleBatchDownload = async () => {
    if (selectedForms.length === 0) return
    setBusy(true)
    try {
      const blob = await formApi.downloadBatchQrcode({
        form_ids: selectedForms.map(f => f.id),
        size, format, layout,
      })
      triggerBlobDownload(blob, 'form_qrcodes.zip')
    } catch (e: any) {
      setError(e?.message || '下载失败')
    } finally {
      setBusy(false)
    }
  }

  const handlePrint = () => {
    if (selectedForms.length === 0) return
    setPrintOpen(true)
  }

  return (
    <div className="flex h-full flex-col">
      {/* 顶栏 */}
      <div className="flex items-center justify-between border-b border-[var(--border)] bg-[var(--bg-card)] px-5 py-3">
        <div>
          <h1 className="text-[15px] font-semibold text-[var(--text)]">表单二维码</h1>
          <p className="mt-0.5 text-[12px] text-[var(--text-3)]">
            批量生成表单公开填写链接的二维码，支持打印
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button onClick={handlePrint} disabled={selectedForms.length === 0 || busy}
                  className="btn-dialog disabled:opacity-50">
            打印预览
          </button>
          <button onClick={handleBatchDownload} disabled={selectedForms.length === 0 || busy}
                  className="btn-dialog btn-dialog-primary disabled:opacity-50">
            {busy ? '生成中…' : `下载 ZIP (${selectedForms.length})`}
          </button>
        </div>
      </div>

      <div className="flex min-h-0 flex-1">
        {/* 左侧：表单选择 */}
        <div className="flex w-[280px] shrink-0 flex-col border-r border-[var(--border)] bg-[var(--bg-card)]">
          <div className="flex items-center justify-between border-b border-[var(--border)] px-3 py-2">
            <span className="text-[12px] font-medium text-[var(--text-2)]">
              已选 {selected.size} / {forms.length}
            </span>
            <button onClick={toggleAll} className="text-[11px] text-[var(--accent)] hover:underline">
              {selected.size === forms.length ? '取消全选' : '全选'}
            </button>
          </div>
          <div className="flex-1 overflow-y-auto p-2">
            {loading && <div className="p-3 text-[12px] text-[var(--text-3)]">加载中…</div>}
            {error && <div className="p-3 text-[12px] text-[var(--danger)]">{error}</div>}
            {!loading && forms.length === 0 && (
              <div className="p-3 text-[12px] text-[var(--text-3)]">暂无表单</div>
            )}
            {forms.map(f => (
              <label key={f.id}
                     className={`flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-[12px] transition-colors hover:bg-[var(--bg2)] ${selected.has(f.id) ? 'bg-[var(--accent-soft)]' : ''}`}>
                <input type="checkbox" checked={selected.has(f.id)} onChange={() => toggle(f.id)}
                       className="accent-[var(--accent)]" />
                <span className="min-w-0 flex-1 truncate text-[var(--text)]">{f.title || f.name}</span>
                <span className={`badge rounded text-[10px] ${f.status === 'published' ? 'badge-green' : f.status === 'draft' ? 'badge-yellow' : 'badge-red'}`}>
                  {f.status === 'published' ? '已发布' : f.status === 'draft' ? '草稿' : '已关闭'}
                </span>
              </label>
            ))}
          </div>
        </div>

        {/* 右侧：配置 + 预览 */}
        <div className="flex min-w-0 flex-1 flex-col overflow-y-auto bg-[var(--bg0)] p-5">
          {/* 配置区 */}
          <div className="mb-4 flex flex-wrap items-center gap-4">
            <div className="flex items-center gap-1.5">
              <span className="text-[12px] text-[var(--text-2)]">尺寸</span>
              {(['small', 'medium', 'large'] as QrSize[]).map(s => (
                <button key={s} onClick={() => setSize(s)}
                        className={`rounded-md px-2 py-1 text-[11px] ${size === s ? 'bg-[var(--accent)] text-white' : 'text-[var(--text-2)] hover:bg-[var(--bg2)]'}`}>
                  {SIZE_LABELS[s]}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-1.5">
              <span className="text-[12px] text-[var(--text-2)]">格式</span>
              {(['png', 'svg'] as QrFormat[]).map(f => (
                <button key={f} onClick={() => setFormat(f)}
                        className={`rounded-md px-2 py-1 text-[11px] uppercase ${format === f ? 'bg-[var(--accent)] text-white' : 'text-[var(--text-2)] hover:bg-[var(--bg2)]'}`}>
                  {f}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-1.5">
              <span className="text-[12px] text-[var(--text-2)]">打印布局</span>
              {(['grid', 'list'] as QrLayout[]).map(l => (
                <button key={l} onClick={() => setLayout(l)}
                        className={`rounded-md px-2 py-1 text-[11px] ${layout === l ? 'bg-[var(--accent)] text-white' : 'text-[var(--text-2)] hover:bg-[var(--bg2)]'}`}>
                  {LAYOUT_LABELS[l]}
                </button>
              ))}
            </div>
          </div>

          {/* 预览区 */}
          {selectedForms.length === 0 ? (
            <div className="flex flex-1 items-center justify-center rounded-xl border-2 border-dashed border-[var(--border)] py-20 text-[13px] text-[var(--text-3)]">
              从左侧选择表单，在此预览二维码
            </div>
          ) : (
            <div className="grid grid-cols-[repeat(auto-fill,minmax(180px,1fr))] gap-3">
              {selectedForms.map(f => (
                <QrPreviewCard key={f.id} form={f} url={qrUrl(f.id)} format={format} />
              ))}
            </div>
          )}
        </div>
      </div>

      {/* 打印预览弹窗 */}
      {printOpen && (
        <PrintPreviewModal
          forms={selectedForms}
          size={size}
          format={format}
          layout={layout}
          onClose={() => setPrintOpen(false)}
        />
      )}
    </div>
  )
}

function QrPreviewCard({ form, url, format }: { form: FormListItem; url: string; format: QrFormat }) {
  const [blobUrl, setBlobUrl] = useState('')

  useEffect(() => {
    let revoked = false
    let objectUrl = ''
    formApi.downloadQrcode(form.id, { size: 'medium', format }).then(blob => {
      if (revoked) return
      objectUrl = URL.createObjectURL(blob)
      setBlobUrl(objectUrl)
    }).catch(() => { /* ignore */ })
    return () => { revoked = true; if (objectUrl) URL.revokeObjectURL(objectUrl) }
  }, [form.id, format])

  return (
    <div className="flex flex-col items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-3">
      {blobUrl ? (
        <img src={blobUrl} alt={form.name} className="h-[120px] w-[120px] rounded bg-white" />
      ) : (
        <div className="h-[120px] w-[120px] animate-pulse rounded bg-[var(--bg2)]" />
      )}
      <div className="w-full truncate text-center text-[11px] font-medium text-[var(--text)]">{form.title || form.name}</div>
      <div className="w-full truncate text-center text-[10px] text-[var(--text-3)]">{form.name}</div>
      <div className="w-full truncate text-center text-[10px] text-[var(--text-3)]">{url.replace(getApiBase(), '')}</div>
    </div>
  )
}

function PrintPreviewModal({
  forms, size, format, layout, onClose,
}: {
  forms: FormListItem[]
  size: QrSize
  format: QrFormat
  layout: QrLayout
  onClose: () => void
}) {
  const [urls, setUrls] = useState<Record<number, string>>({})

  useEffect(() => {
    forms.forEach(f => {
      formApi.downloadQrcode(f.id, { size, format }).then(blob => {
        const u = URL.createObjectURL(blob)
        setUrls(prev => ({ ...prev, [f.id]: u }))
      }).catch(() => { /* ignore */ })
    })
  }, [forms, size, format])

  const handlePrint = () => {
    const w = window.open('', '_blank')
    if (!w) return
    const imgs = forms.map(f => {
      const u = urls[f.id]
      if (!u) return ''
      return `<div class="card"><div class="qr-wrap"><img src="${u}" /></div><div class="meta"><div class="name">${f.name}</div><div class="title">${f.title}</div></div></div>`
    }).join('\n')
    w.document.write(`<!DOCTYPE html><html><head><meta charset="utf-8"><title>表单二维码打印</title>
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:-apple-system,"PingFang SC",sans-serif;color:#000;background:#fff}
  .page{width:210mm;min-height:297mm;margin:0 auto;padding:12mm}
  .grid{display:grid;grid-template-columns:1fr 1fr;gap:8mm}
  .list{display:flex;flex-direction:column;gap:10mm}
  .card{border:1px dashed #999;border-radius:4mm;padding:8mm;display:flex;flex-direction:column;align-items:center;gap:4mm;page-break-inside:avoid}
  .list .card{flex-direction:row}
  .qr-wrap img{width:70mm;height:70mm;display:block}
  .meta{text-align:center;max-width:90mm;word-break:break-all}
  .list .meta{text-align:left}
  .name{font-size:14pt;font-weight:700}
  .title{font-size:11pt;margin-top:1.5mm;color:#222}
  .hint{text-align:center;font-size:10pt;margin-bottom:6mm;color:#333}
  @media print{body{-webkit-print-color-adjust:exact;print-color-adjust:exact}.page{padding:0;width:auto}.card{border-color:#666}}
  @page{size:A4;margin:12mm}
</style></head><body><div class="page"><p class="hint">手机扫码填写 · DataSail 表单</p><div class="${layout}">${imgs}</div></div></body></html>`)
    w.document.close()
    w.print()
  }

  return (
    <Modal title="打印预览" width={800} onClose={onClose}>
      <div className="max-h-[60vh] overflow-y-auto">
        <div className={layout === 'grid' ? 'grid grid-cols-2 gap-3' : 'flex flex-col gap-4'}>
          {forms.map(f => (
            <div key={f.id} className="flex flex-col items-center gap-2 rounded-lg border border-[var(--border)] p-3">
              {urls[f.id] ? (
                <img src={urls[f.id]} alt={f.name} className="h-[100px] w-[100px] rounded bg-white" />
              ) : (
                <div className="h-[100px] w-[100px] animate-pulse rounded bg-[var(--bg2)]" />
              )}
              <div className="text-center text-[11px] font-medium text-[var(--text)]">{f.title || f.name}</div>
              <div className="text-center text-[10px] text-[var(--text-3)]">{f.name}</div>
            </div>
          ))}
        </div>
      </div>
      <div className="mt-4 flex justify-end gap-2">
        <button onClick={onClose} className="btn-dialog">取消</button>
        <button onClick={handlePrint} className="btn-dialog btn-dialog-primary">打印</button>
      </div>
    </Modal>
  )
}
