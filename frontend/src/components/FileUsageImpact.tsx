import { useState } from 'react'
import { Link } from 'react-router-dom'
import { openApiUrl } from '../api/client'
import { copyText } from '../lib/clipboard'
import { toast } from '../lib/toast'
import type { FileFlowReference, FileImpact, FileUsageStep } from '../types'

type DirectFlow = FileFlowReference & { risks?: string[] }
type Group = 'flows' | 'parents' | 'schedules' | 'endpoints'
type Props = {
  flows: DirectFlow[]
  impact?: FileImpact
  sourceId?: number
  busy?: boolean
}

const pageSize = 4
const endpointStates = { active: '已开放', disabled: '已下架', archived: '已归档', deleted: '回收站' }

function groupById<T>(rows: T[], idOf: (row: T) => number) {
  const byId = new Map<number, T[]>()
  for (const row of rows) {
    const id = idOf(row)
    const group = byId.get(id)
    if (group) group.push(row)
    else byId.set(id, [row])
  }
  return [...byId.values()]
}

/** 最新发布版可能已换过表，不能将第一个仍引用原文件的历史版本标为最新。 */
function DirectReference({ flow, sourceId }: { flow: DirectFlow; sourceId?: number }) {
  const history = (flow.published_versions ?? []).filter(version => version !== flow.published_version)
  return (
    <li className="space-y-2 p-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="font-medium text-(--text)">{flow.name}</span>
        <span className="mr-auto text-(--text-3)">#{flow.id}</span>
        {flow.draft && <span className="badge badge-blue">草稿</span>}
        {flow.published_version && <span className="badge badge-amber">最新发布 {flow.published_version}</span>}
        {history.length > 3 ? (
          <details className="max-w-full text-(--text-warn)">
            <summary className="cursor-pointer rounded-md bg-(--warn-soft) px-2 py-1">历史版本 · {history.length} 个</summary>
            <p className="mt-1">{history.join('、')}</p>
          </details>
        ) : history.length > 0 && <span className="badge badge-amber">历史版本 {history.join('、')}</span>}
      </div>
      {!!flow.risks?.length && (
        <ul className="list-disc space-y-1 pl-4 text-(--text-warn)">
          {flow.risks.map((risk, index) => <li key={index}>{risk}</li>)}
        </ul>
      )}
      {sourceId != null && flow.can_reuse && (
        <div className="flex flex-wrap justify-end gap-2">
          <Link className="btn" to={`/flows/${flow.id}`}>打开流程</Link>
          <Link className="btn btn-primary" to={`/flows/${flow.id}?reuse=file&source=${sourceId}`}>换表复用</Link>
        </div>
      )}
    </li>
  )
}

function FlowVersion({ flow_id, name, version }: FileUsageStep) {
  return (
    <span className="inline-flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
      <span className="font-medium text-(--text)">{name}</span>
      <span className="text-(--text-3)">#{flow_id}</span>
      <span className="badge badge-blue">{version ?? '草稿'}</span>
    </span>
  )
}

function ParentPath({ path }: { path: FileUsageStep[] }) {
  const steps = (
    <ol aria-label="文件影响路径" className="flex flex-wrap items-center gap-2">
      {path.map((step, index) => (
        <li key={index} className="inline-flex min-w-0 items-center gap-2">
          {index > 0 && <span aria-hidden="true">→</span>}
          <FlowVersion {...step} />
        </li>
      ))}
    </ol>
  )
  if (path.length <= 3) return steps
  return (
    <details>
      <summary className="cursor-pointer py-1">
        {path[0].name} · {path[0].version ?? '草稿'} → {path.at(-1)?.name} · {path.at(-1)?.version ?? '草稿'}（{path.length} 步）
      </summary>
      {steps}
    </details>
  )
}

function ParentFlow({ items, busy }: { items: FileImpact['parents']; busy?: boolean }) {
  const parent = items[0].path.at(-1)!
  const paths = items.map(({ path }) => <ParentPath key={path.at(-1)?.version ?? 'draft'} path={path} />)
  return (
    <li className="space-y-2 p-3">
      <div className="space-y-2">{paths.slice(0, 2)}</div>
      {paths.length > 2 && (
        <details className="space-y-2">
          <summary className="cursor-pointer py-1 text-(--text-info)">其余 {paths.length - 2} 个版本</summary>
          {paths.slice(2)}
        </details>
      )}
      <div className="flex justify-end">
        {!items[0].available ? <span className="badge">已归档或移至回收站</span> : !busy && (
          <Link className="btn" to={`/flows/${parent.flow_id}`}>打开上层草稿</Link>
        )}
      </div>
    </li>
  )
}

function Endpoint({ endpoint }: { endpoint: FileImpact['endpoints'][number] }) {
  // 开放接口的 GET 也会运行流程。始终呈现为可选中的纯文本，不渲染为链接。
  const url = endpoint.state === 'active' ? openApiUrl(endpoint.flow_id, endpoint.version) : ''
  async function copyAddress() {
    if (await copyText(url)) toast.success('已复制 API 地址')
    else toast.error('复制失败，请手动选择地址复制')
  }
  return (
    <li className="space-y-2 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <FlowVersion {...endpoint} />
        <span className={url ? 'badge badge-green' : 'badge'}>{endpointStates[endpoint.state]}</span>
      </div>
      {url && (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <code dir="ltr" className="min-w-0 flex-1 basis-48 select-all rounded-md bg-(--bg3) px-2 py-1.5">{url}</code>
          <button type="button" className="btn" onClick={copyAddress}>复制地址</button>
        </div>
      )}
    </li>
  )
}

export default function FileUsageImpact({ flows, impact, sourceId, busy }: Props) {
  const [group, setGroup] = useState<Group>('flows')
  const [page, setPage] = useState(0)
  // 同一流程可能命中多个定义，同一任务也可能同时命中主流程和下游流程。
  const parents = groupById(impact?.parents.filter(row => row.path.length) ?? [], row => row.path.at(-1)!.flow_id)
  const schedules = groupById(impact?.schedules ?? [], row => row.id)
    .sort(([a], [b]) => Number(b.enabled) - Number(a.enabled))
  const endpoints = [...(impact?.endpoints ?? [])]
    .sort((a, b) => Number(b.state === 'active') - Number(a.state === 'active'))
  const groups: { id: Group; label: string; count: number }[] = [
    { id: 'flows', label: '直接引用', count: flows.length },
    { id: 'parents', label: '上层流程', count: parents.length },
    { id: 'schedules', label: '定时任务', count: schedules.length },
    { id: 'endpoints', label: 'API 地址', count: endpoints.length },
  ]
  const current = groups.find(item => item.id === group)!
  const count = Math.ceil(current.count / pageSize)
  const start = page * pageSize
  const end = start + pageSize
  // 保证分页时优先呈现需要核对映射的流程，并保留跨页的风险总数。
  const risky = flows.filter(flow => flow.risks?.length)
  const direct = risky.length ? [...risky, ...flows.filter(flow => !flow.risks?.length)] : flows
  return (
    <section aria-label="文件影响范围" className="space-y-2 text-[13px] text-(--text-2) [overflow-wrap:anywhere]">
      {impact?.truncated && <p role="alert" className="rounded-lg bg-(--warn-soft) p-2 text-(--text-warn)">关联较多，仅列出部分影响。</p>}
      {!impact && flows.length > 0 && <p className="text-(--text-warn)">当前服务仅提供直接引用 · {flows.length} 个流程</p>}
      {impact && flows.length > 0 && (
        <div role="group" aria-label="引用类型" className="grid grid-cols-2 gap-1 rounded-xl bg-(--bg3) p-1 sm:grid-cols-4">
          {groups.map(item => (
            <button
              key={item.id}
              type="button"
              aria-pressed={group === item.id}
              disabled={!item.count}
              className={`flex min-h-9 flex-wrap items-center justify-center gap-1 rounded-lg px-1 font-medium transition-colors ${
                item.id === group ? 'bg-(--bg-panel) text-(--text-info) shadow-sm' : 'enabled:hover:bg-(--bg-hover) disabled:text-(--text-3)'
              }`}
              onClick={() => { setGroup(item.id); setPage(0) }}
            >
              {item.label} <span className="tnum">{item.count}</span>
            </button>
          ))}
        </div>
      )}
      {!!risky.length && <p role="alert" className="text-(--text-warn)">{risky.length} 个直接引用的流程需核对</p>}
      {!flows.length ? <p>未发现可见草稿或保留的发布版本直接引用此文件。</p> : (
        <ul aria-label={current.label} className="divide-y divide-(--border) rounded-xl border border-(--border)">
          {group === 'flows' && direct.slice(start, end).map(flow => (
            <DirectReference key={flow.id} flow={flow} sourceId={sourceId} />
          ))}
          {group === 'parents' && parents.slice(start, end).map(items => (
            <ParentFlow key={items[0].path.at(-1)?.flow_id} items={items} busy={busy} />
          ))}
          {group === 'schedules' && schedules.slice(start, end).map(targets => {
            const [task] = targets
            return <li key={task.id} className="space-y-2 p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium text-(--text)">{task.name}</span>
                <span className="mr-auto text-(--text-3)">#{task.id}</span>
                <span className={task.enabled ? 'badge badge-green' : 'badge'}>{task.enabled ? '已启用' : '已停用'}</span>
                {!busy && <Link className="btn" to={`/schedules?schedule_id=${task.id}`}>查看任务</Link>}
              </div>
              {targets.map(target => (
                <div key={target.via} className="flex flex-wrap items-center gap-2">
                  {target.via === 'downstream' ? '下游流程' : '主流程'}
                  <FlowVersion flow_id={target.flow_id} name={target.flow_name} version={target.version} />
                </div>
              ))}
            </li>
          })}
          {group === 'endpoints' && endpoints.slice(start, end).map(endpoint => (
            <Endpoint key={`${endpoint.flow_id}:${endpoint.version}`} endpoint={endpoint} />
          ))}
        </ul>
      )}
      {count > 1 && (
        <div className="flex items-center justify-between gap-2">
          <button type="button" className="btn" disabled={!page} onClick={() => setPage(page - 1)}>上一页</button>
          <span aria-live="polite" className="tnum">{page + 1} / {count}</span>
          <button type="button" className="btn" disabled={page + 1 >= count} onClick={() => setPage(page + 1)}>下一页</button>
        </div>
      )}
    </section>
  )
}
