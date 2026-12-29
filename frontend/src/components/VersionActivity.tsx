import { Fragment, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { flowApi, isTauri, type VersionCall } from '../api/client'
import { fmtTime } from '../lib/time'

const statuses: Record<string, string> = {
  ok: '成功', error: '失败', running: '运行中', rate_limited: '已限流', cancelled: '已取消',
}

export function VersionCallTable({ flowId, calls, compact = false }: {
  flowId: number
  calls: VersionCall[]
  compact?: boolean
}) {
  const [expanded, setExpanded] = useState<number>()
  const desktop = isTauri()
  return (
    <div className={`min-h-0 overflow-auto rounded-lg border border-(--border) bg-(--bg1) ${compact ? 'max-h-48' : ''}`}>
      <table className="w-full whitespace-nowrap text-left text-sm tabular-nums">
        <thead className="sticky top-0 bg-(--bg2) text-(--text-2)">
          <tr>
            <th className="px-3 py-2 font-medium">版本</th>
            <th className="px-3 py-2 text-right font-medium">调用</th>
            <th className="px-3 py-2 text-right font-medium">成功</th>
            <th className="px-3 py-2 font-medium">最近一次</th>
          </tr>
        </thead>
        <tbody>
          {calls.map(row => {
            const open = expanded === row.last_id
            return (
              <Fragment key={row.version}>
                <tr className="border-t border-(--border)">
                  <th scope="row" className="px-3 py-2 font-medium">{row.version}</th>
                  <td className="px-3 py-2 text-right">{row.total.toLocaleString()}</td>
                  <td className="px-3 py-2 text-right">{row.successful.toLocaleString()}</td>
                  <td className="px-3 py-2">
                    <button type="button" className="text-(--text-info) hover:underline" aria-expanded={open}
                      onClick={() => setExpanded(open ? undefined : row.last_id)}>
                      {fmtTime(row.last_at)} {open ? '▴' : '▾'}
                    </button>
                  </td>
                </tr>
                {open && <tr className="bg-(--bg2)">
                  <td colSpan={4} className="px-3 py-2">
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                      <span>运行号 {row.last_id}</span>
                      <span className={row.status === 'ok' ? 'text-(--text-ok)' : 'text-(--text-warn)'}>
                        {statuses[row.status] ?? row.status}
                      </span>
                      {row.status !== 'running' && <span>{row.duration_ms} ms · {row.row_count} 行</span>}
                      {!desktop && <Link className="ml-auto text-(--text-info) hover:underline"
                        to={`/monitor?flow_id=${flowId}&source=open&run_id=${row.last_id}`}
                        target="_blank" rel="noopener noreferrer">打开运行详情 ↗</Link>}
                    </div>
                  </td>
                </tr>}
              </Fragment>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

export default function VersionActivity({ flowId, selected, onClear }: {
  flowId: number
  selected: string
  onClear: () => void
}) {
  const [days, setDays] = useState(30)
  const [refresh, setRefresh] = useState(0)
  const [rows, setRows] = useState<VersionCall[]>()
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    setRows(undefined)
    setError('')
    flowApi.versionUsage(flowId, days).then(data => {
      if (active) setRows(data)
    }).catch(err => {
      if (active) setError(err instanceof Error ? err.message : '读取接口调用记录失败')
    })
    return () => { active = false }
  }, [flowId, days, refresh])
  const visible = selected ? rows?.filter(row => row.version === selected) : rows
  return (
    <section className="flex min-h-0 flex-1 flex-col gap-3 text-sm" aria-label="开放接口调用">
      <div className="flex flex-wrap items-center gap-2">
        {selected ? <button className="btn" type="button" onClick={onClear} aria-label="查看全部版本">{selected} ×</button>
          : <h3 className="font-medium">已保留的发布版本</h3>}
        <select aria-label="调用统计时段" value={days} onChange={e => setDays(Number(e.target.value))}
          className="ml-auto rounded-md border border-(--border) bg-(--bg-input) px-2 py-1.5">
          {[7, 30, 90].map(n => <option key={n} value={n}>近 {n} 天</option>)}
        </select>
        <button type="button" className="btn" onClick={() => setRefresh(v => v + 1)}>刷新</button>
      </div>
      {error ? <p role="alert" className="text-(--text-danger)">{error}</p>
        : !visible ? <p role="status">正在读取调用记录…</p>
        : !visible.length ? <p role="status" className="rounded-lg bg-(--bg2) px-4 py-8 text-center">
          {selected} 近 {days} 天未查到开放接口调用记录
        </p>
        : <VersionCallTable flowId={flowId} calls={visible} />}
    </section>
  )
}
