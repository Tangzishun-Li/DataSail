import { lazy, Suspense, useState, type ComponentProps } from 'react'
import { createPortal } from 'react-dom'

const ImportFlowDialog = lazy(() => import('./ImportFlowDialog'))

/** Render outside scrollable tables, animated cards and the canvas transform. */
export function ImportOverlay(props: ComponentProps<typeof ImportFlowDialog>) {
  return createPortal(
    <Suspense fallback={
      <div className="fixed inset-0 z-[200] grid place-items-center bg-black/40">
        <div className="card flex items-center gap-4 px-5 py-3" role="status">
          正在打开表格导入…
          <button type="button" className="btn" onClick={props.onClose}>取消</button>
        </div>
      </div>
    }>
      <ImportFlowDialog {...props} />
    </Suspense>, document.body,
  )
}

export default function ImportEntry({ className = '', compact = false }: { className?: string; compact?: boolean }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" className={`btn btn-primary shrink-0 gap-2 ${className}`} onClick={() => setOpen(true)}>
        <svg aria-hidden="true" width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor"
          strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
          <path d="M10 12V2m-4 4 4-4 4 4M3 11v4a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-4" />
        </svg>
        {compact ? '导入表格' : '导入 Excel / CSV'}
      </button>
      {open && <ImportOverlay onClose={() => setOpen(false)} />}
    </>
  )
}
