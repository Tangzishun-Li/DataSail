import { useRef, useState, type ReactNode } from 'react'
import { isTauri } from '../api/client'

const topics: Record<string, string> = {
  flows: 'editor', files: 'import', datasources: 'sources', monitor: 'monitor',
  forms: 'forms', schedules: 'schedules', apikeys: 'publish', settings: 'install',
}

export function guideTopic(path: string) {
  return topics[path.split('/')[1]] ?? 'quickstart'
}

export function GuidePage({ topic = 'quickstart' }: { topic?: string }) {
  return (
    <iframe
      title="DataSail 图文指南"
      src={`./guide/index.html?embedded#${encodeURIComponent(topic)}`}
      className="block h-full w-full border-none"
    />
  )
}

/** 浏览器可把指南与当前草稿并排打开。桌面壳内保留正在编辑的表单。 */
export default function GuideLink({ topic = 'quickstart', children = '图文指南', className, title = '图文指南' }: {
  topic?: string
  children?: ReactNode
  className?: string
  title?: string
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [open, setOpen] = useState(false)
  if (!isTauri()) {
    return (
      <a href={`./guide/index.html#${encodeURIComponent(topic)}`} className={className} target="_blank" rel="noopener noreferrer" title={title} aria-label={title}>
        {children}
      </a>
    )
  }
  return (
    <>
      <button type="button" className={className} title={title} aria-label={title} aria-haspopup="dialog"
        onClick={() => { setOpen(true); dialog.current?.showModal() }}>
        {children}
      </button>
      <dialog ref={dialog} aria-label="图文指南" onClose={() => setOpen(false)}
        className="m-auto h-[94dvh] w-[96vw] rounded-2xl border border-(--border) bg-(--bg1) p-0 text-(--text) backdrop:bg-black/45">
        <div className="flex h-full flex-col">
          <div className="flex justify-end p-1">
            <button className="btn btn-ghost" type="button" onClick={() => dialog.current?.close()}>关闭指南</button>
          </div>
          <div className="min-h-0 flex-1">{open && <GuidePage topic={topic} />}</div>
        </div>
      </dialog>
    </>
  )
}
