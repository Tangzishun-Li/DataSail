import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { NODE_META } from '../types'
import type { DebugResult, FlowDSL, FlowNode, NodeOutputFrame } from '../types'
import { formatCell } from './ResultTable'
import { Icon } from './import/Parts'
import { NodeIssueDetails, type IssueReview } from './NodeIssueDetails'

type Props = {
  debug: DebugResult
  dsl: FlowDSL
  nodeId: string
  review: IssueReview
  onClose: () => void
  onSelectNode: (id: string) => void
}

const ROWS = 40
const COLUMNS = 24
const credential = /password|passwd|pwd|secret|token|api[_ -]?key|private[_ -]?key|authorization|cookie|session[_ -]?id|密码|口令|秘钥|密钥|令牌/i
const personal = /phone|mobile|e[_-]?mail|id[_-]?card|身份证|银行卡|手机号|电话|邮箱/i

function nameOf(node: FlowNode) {
  return node.label || NODE_META[node.type]?.label || '未知节点'
}

function maskedKeys(data: unknown): string[] {
  if (!data || typeof data !== 'object' || !('_masked_columns' in data)) return []
  return Array.isArray(data._masked_columns) ? data._masked_columns : []
}

// 中间帧可能保留原值。沿重命名关系双向传递输出层标记，不把原值放进单元格或 title。
function protectedFields(debug: DebugResult, dsl: FlowDSL) {
  const hidden = new Set([
    ...maskedKeys(debug.output),
    ...Object.values(debug.outputs ?? {}).flatMap(maskedKeys),
    ...Object.values(debug.node_outputs).flatMap(maskedKeys),
  ])
  const aliases = new Map<string, Set<string>>()
  function link(from: string, to: string) {
    if (!aliases.has(from)) aliases.set(from, new Set())
    aliases.get(from)!.add(to)
  }
  for (const { config, id, type } of dsl.nodes) {
    if (type === 'join') {
      const prefix = config.right_prefix || 'r_'
      const right = new Set(debug.node_outputs[config.right_node]?.schema?.map(c => c.name))
      for (const { name } of debug.node_outputs[id]?.schema ?? []) {
        if (!name.startsWith(prefix)) continue
        const field = name.slice(prefix.length)
        for (const original of [field, field.replace(/_\d+$/, '')]) {
          if (right.has(original)) {
            link(original, name)
            link(name, original)
          }
        }
      }
    }
    for (const list of [config.fields, config.aggregations]) {
      if (!Array.isArray(list)) continue
      for (const item of list) {
        const from = item?.field
        const to = item?.as || item?.as_
        if (typeof from !== 'string' || !to || typeof to !== 'string') continue
        link(from, to)
        link(to, from)
      }
    }
  }
  const sensitive = (name: string) => credential.test(name) || personal.test(name)
  for (const key of aliases.keys()) if (sensitive(key)) hidden.add(key)
  for (const key of hidden) for (const alias of aliases.get(key) ?? []) hidden.add(alias)
  return (name: string) => hidden.has(name) || sensitive(name)
}

function message(text: string) {
  if (credential.test(text)) return '消息含敏感字段，详情已隐藏。'
  return text.slice(0, 1200)
    .replace(/https?:\/\/\S+|[\w.+-]+@[\w.-]+\.\w+|\b\d{11,19}X?\b/gi, '••••')
    .replace(/(['"])[^'"\n]*\1/g, '「已隐藏」')
}

// 只在查看输出节点自身时取对外返回值。下游收到的是裁剪和格式化之前的节点帧。
function outputFrame(debug: DebugResult, node: FlowNode, payload: DebugResult['output'] | NonNullable<DebugResult['outputs']>[string]): NodeOutputFrame | undefined {
  const frame = debug.node_outputs[node.id]
  if (node.type !== 'output' || !payload) return frame
  const records = Array.isArray(payload) ? payload : payload.records
  const fields = node.config.fields
  const schema = Array.isArray(fields) && fields.length
    ? fields.map(f => ({ name: f.as || f.as_ || f.field, type: '' }))
    : frame?.schema ?? []
  return {
    ...frame, schema, records,
    row_count: Array.isArray(payload) ? records.length : payload.count,
    _truncated: frame?._truncated || ('_truncated' in payload && payload._truncated === true),
    warning: frame?.warning || ('warning' in payload && typeof payload.warning === 'string' ? payload.warning : ''),
  }
}

function describeFrame(frame?: NodeOutputFrame) {
  if (!frame || frame.skipped || frame.status === 'skipped' || frame.status === 'error') return
  const records = frame.records ?? []
  const columns = new Map((frame.schema ?? []).map(({ name, type }) => [name, type]))
  // 旧快照有时只保留记录。限制推断范围，并在界面上明确列数来自样本。
  const inferred = !columns.size && !!records.length
  if (inferred) {
    for (const record of records.slice(0, ROWS)) {
      for (const name of Object.keys(record)) columns.set(name, '')
    }
  }
  return {
    records,
    count: frame.row_count ?? records.length,
    truncated: !!frame._truncated,
    names: [...columns.keys()],
    columns,
    sample: inferred && records.length > ROWS,
  }
}

type Data = ReturnType<typeof describeFrame>

function delta(amount: number, unit: string) {
  if (!amount) return unit === '行' ? '行数不变' : '列数不变'
  return `${amount > 0 ? '增加' : '减少'} ${Math.abs(amount).toLocaleString('zh-CN')} ${unit}`
}

function Changes({ before, after }: { before: NonNullable<Data>; after: NonNullable<Data> }) {
  const added = after.names.filter(name => !before.columns.has(name))
  const removed = before.names.filter(name => !after.columns.has(name))
  const changed = after.names.filter(name => before.columns.get(name) && after.columns.get(name)
    && before.columns.get(name) !== after.columns.get(name))
  const incomplete = before.sample || after.sample || !before.names.length || !after.names.length
  const items = [
    { title: '仅输出有', names: added, color: 'text-(--text-ok)' },
    { title: '仅输入有', names: removed, color: 'text-(--text-warn)' },
    { title: '类型变化', names: changed, color: 'text-(--text-info)' },
  ]
  return (
    <div aria-live="polite" className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-(--border) bg-(--bg2) px-4 py-2.5 text-xs md:px-6">
      <span className="font-medium">
        {before.truncated || after.truncated ? '按已返回数据计算 · ' : ''}
        {delta(after.count - before.count, '行')}
        {!incomplete && ` · ${delta(after.names.length - before.names.length, '列')}`}
      </span>
      {!incomplete && items.map(({ title, names, color }) => names.length > 0 && (
        <span key={title} className={`max-w-64 truncate ${color}`} title={names.slice(0, 30).join('、')}>
          {title} · {names.slice(0, 3).join('、')}{names.length > 3 && ` 等 ${names.length} 列`}
        </span>
      ))}
    </div>
  )
}

function Pager({ label, page, pages, onChange }: {
  label: string
  page: number
  pages: number
  onChange: (page: number) => void
}) {
  if (pages <= 1) return null
  return (
    <div className="flex items-center gap-1 text-xs text-(--text-2) tabular-nums">
      <button type="button" aria-label={`上一页${label}`} disabled={!page} onClick={() => onChange(page - 1)}
        className="grid size-7 rotate-180 place-items-center rounded hover:bg-(--bg3) disabled:opacity-30">
        <Icon name="arrow" size={14} />
      </button>
      {label} · {page + 1} / {pages}
      <button type="button" aria-label={`下一页${label}`} disabled={page + 1 >= pages} onClick={() => onChange(page + 1)}
        className="grid size-7 place-items-center rounded hover:bg-(--bg3) disabled:opacity-30">
        <Icon name="arrow" size={14} />
      </button>
    </div>
  )
}

function cellValue(value: unknown) {
  if (Array.isArray(value)) return `数组 · ${value.length} 项`
  if (value && typeof value === 'object') return '嵌套对象'
  const text = formatCell(value)
  return text.length > 200 ? text.slice(0, 200) + '…' : text
}

type GroupSelection = {
  active: number | null
  keys: string[]
  select: (index: number) => void
}

// Python 的分组键按原值比较，不能拿展示后的千分位或已打码的字符串反查。
function sameKey(value: unknown, target: unknown) {
  if (value == null || target == null) return value == null && target == null
  if (typeof value === 'boolean' || typeof value === 'number') {
    return (typeof target === 'boolean' || typeof target === 'number') && Number(value) === Number(target)
  }
  return typeof value === 'string' && value === target
}

function readableGroup(row: Record<string, unknown>, keys: string[]) {
  return keys.every(key => {
    if (!Object.hasOwn(row, key)) return false
    const value = row[key]
    return value == null || typeof value === 'string' || typeof value === 'boolean' ||
      (typeof value === 'number' && Math.abs(value) <= Number.MAX_SAFE_INTEGER)
  })
}

function groupKeys(node: FlowNode, before: Data, after: Data, hidden: (key: string) => boolean): string[] {
  const { operation, group_by, aggregations } = node.config
  if (node.type !== 'transform' || operation !== 'aggregate' || !Array.isArray(group_by) ||
      !before?.records.length || !after?.records.length) return []
  const aliases = new Set((Array.isArray(aggregations) ? aggregations : []).map(a => a.as || a.as_ || `${a.func}_${a.field}`))
  if (group_by.some(key => typeof key !== 'string' || !before.columns.has(key) || !after.columns.has(key) ||
      hidden(key) || aliases.has(key))) return []
  return group_by
}

function Preview({ data, hide, label, groups }: {
  data: NonNullable<Data>
  hide: (key: string) => boolean
  label: string
  groups?: GroupSelection
}) {
  const [rowPage, setRowPage] = useState(0)
  const [colPage, setColPage] = useState(0)
  const names = data.names.slice(colPage * COLUMNS, (colPage + 1) * COLUMNS)
  const rows = data.records.slice(rowPage * ROWS, (rowPage + 1) * ROWS)
  const locked = new Set(names.filter(hide))
  return (
    <>
      <div key={`${rowPage}/${colPage}`} role="region" aria-label={label} tabIndex={0}
        className="min-h-0 flex-1 overflow-auto overscroll-contain">
        <table className="w-full text-left text-[13px] whitespace-nowrap tabular-nums">
          <thead>
            <tr>
              {names.map(name => (
                <th key={name} scope="col" className="sticky top-0 max-w-60 truncate border-b border-(--border) bg-(--bg2) px-4 py-2.5 font-medium" title={name}>
                  {name || '无列名'}
                  {locked.has(name)
                    ? <span className="ml-2 text-[11px] font-normal text-(--text-warn)">已隐藏</span>
                    : <span className="ml-2 text-[11px] font-normal text-(--text-2)">{data.columns.get(name)}</span>}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i} className={`border-b border-(--border-soft) ${groups?.active === rowPage * ROWS + i ? 'bg-(--accent-soft)' : 'hover:bg-(--bg2)'}`}>
                {names.map(name => {
                  const hidden = locked.has(name)
                  const value = hidden || !Object.hasOwn(row, name) ? undefined : row[name]
                  const text = hidden ? '••••' : cellValue(value)
                  return (
                    <td key={name} className={`max-w-56 truncate px-4 py-2 ${value == null ? 'text-(--text-2)' : ''}`}
                      title={hidden ? '值已隐藏' : text}>
                      {groups && !hidden && readableGroup(row, groups.keys) ? (
                        <button type="button"
                          aria-label={`查看「${name} ${value === '' ? '空字符串' : text}」的分组明细`}
                          aria-pressed={groups.active === rowPage * ROWS + i}
                          className="max-w-full cursor-pointer truncate rounded text-left align-middle font-medium text-(--text-info) underline decoration-dotted underline-offset-4 hover:decoration-solid focus-visible:outline-2"
                          onClick={() => groups.select(rowPage * ROWS + i)}>
                          {value === '' ? '空字符串' : text}
                        </button>
                      ) : value === '' ? <span className="text-(--text-3)">空字符串</span> : text}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
        {!rows.length && <Empty text={data.count ? '本次未保留可预览的记录。' : '本次返回 0 行。'} />}
      </div>
      {(data.records.length > ROWS || data.names.length > COLUMNS) && (
        <footer className="flex shrink-0 flex-wrap items-center justify-end gap-x-3 border-t border-(--border) px-3 py-1">
          <Pager label="列" pages={Math.ceil(data.names.length / COLUMNS)} page={colPage} onChange={setColPage} />
          <Pager label="记录" pages={Math.ceil(data.records.length / ROWS)} page={rowPage} onChange={setRowPage} />
        </footer>
      )}
    </>
  )
}

function Empty({ text }: { text: string }) {
  return (
    <div className="flex min-h-28 flex-1 flex-col items-center justify-center gap-3 px-6 py-8 text-center text-(--text-2)">
      <Icon name="table" size={24} />
      <span>{text}</span>
    </div>
  )
}

function Pane({ label, node, debug, frame, data, hint, hide, unknownMask, current, groups, review }: {
  label: string
  node?: FlowNode
  debug: DebugResult
  frame?: NodeOutputFrame
  data: Data
  hint?: string
  hide: (key: string) => boolean
  unknownMask: boolean
  current: boolean
  groups?: GroupSelection
  review: IssueReview
}) {
  const status: string | undefined = node && (debug.node_status?.[node.id] ?? frame?.status)
  const error = node && (debug.node_errors?.[node.id] || frame?.error || frame?.issue?.message)
  const failed = status === 'error' || !!error
  const skipped = status === 'skipped' || frame?.skipped
  const available = !failed && !skipped ? data : undefined
  const duration = node && debug.node_durations?.[node.id]
  const notes = [
    hint,
    frame?.mocked && '示例数据',
    frame?.cached && '缓存命中',
    frame?._truncated && '本次结果或上游数据已截断',
    frame?.warning && message(frame.warning),
    available && available.count > available.records.length && `仅保留 ${available.records.length} 行预览`,
    available && available.sample && `列名取自前 ${ROWS} 行`,
    available && unknownMask && '缺少数据源脱敏记录，已隐藏所有值',
  ].filter(Boolean)
  return (
    <section aria-label={label} className="flex min-h-64 min-w-0 flex-col overflow-hidden rounded-xl border border-(--border) bg-(--bg1)">
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-(--border) px-4 py-3">
        <div className="min-w-0 flex-1">
          <h3 className={`mb-1 flex items-center gap-1.5 text-xs font-medium ${current ? 'text-(--text-info)' : 'text-(--text-2)'}`}>
            <Icon name="table" size={14} /> {label}
            {duration != null && <span className="ml-1 font-normal text-(--text-2)">{duration} ms</span>}
          </h3>
          <p className="truncate text-[15px] font-semibold" title={node && nameOf(node)}>{node ? nameOf(node) : '无上游节点'}</p>
        </div>
        {available && (
          <div className="text-right text-xs text-(--text-2) tabular-nums">
            {available.truncated && '已返回 '}
            <strong className="text-lg font-semibold text-(--text)">{available.count.toLocaleString('zh-CN')}</strong> 行
            <span className="mx-2">·</span>
            {available.names.length
              ? <>{available.sample && '样本 '}<strong className="text-lg font-semibold text-(--text)">{available.names.length}</strong> 列</>
              : '列数未知'}
          </div>
        )}
      </header>
      {notes.length > 0 && (
        <div className="max-h-20 shrink-0 overflow-auto border-b border-(--border) px-4 py-2 text-xs leading-5 break-words text-(--text-warn)">
          {notes.join(' · ')}
        </div>
      )}
      {status === 'cancelled' ? <Empty text="本次试运行已取消。" />
        : failed ? <div role="alert" className="m-4 overflow-auto rounded-lg bg-(--danger-soft) p-4 leading-relaxed whitespace-pre-wrap break-words text-(--text-danger)">
          <strong className="mb-1 block">节点运行失败</strong>{message(error || debug.error || '本次未返回错误详情。')}
          {frame?.issue && node && <NodeIssueDetails nodeId={node.id} issue={frame.issue} review={review} />}
        </div>
        : skipped ? <Empty text="节点已跳过。" />
        : !node ? <Empty text="这个步骤没有连接上游数据。" />
        : !data ? <Empty text="本次试运行未返回该节点的数据。" />
        : !data.names.length ? <Empty text={data.count ? '未返回可预览的字段。' : '本次返回 0 行，未提供列信息。'} />
        : <Preview data={data} hide={unknownMask ? () => true : hide} label={label} groups={groups} />}
    </section>
  )
}

// 旧版 SQL 试运行没有逐帧脱敏清单，不能通过最终返回的字段反推哪些列已被裁掉。
function unknownMasks(dsl: FlowDSL, debug: DebugResult) {
  const uncertain = new Set<string>()
  const next = new Map<string, string[]>()
  for (const { source, target } of dsl.edges) {
    if (!next.has(source)) next.set(source, [])
    next.get(source)!.push(target)
  }
  for (const { id, type } of dsl.nodes) {
    const frame = debug.node_outputs[id]
    if (type === 'sql_source' && frame && !('_masked_columns' in frame && Array.isArray(frame._masked_columns))) {
      uncertain.add(id)
    }
  }
  for (const id of uncertain) for (const target of next.get(id) ?? []) uncertain.add(target)
  return uncertain
}

function Comparison({ dsl, debug, node, onSelectNode, review }: Pick<Props, 'dsl' | 'debug' | 'onSelectNode' | 'review'> & { node: FlowNode }) {
  const [edgeId, setEdgeId] = useState('')
  const [panel, setPanel] = useState<'input' | 'output'>('output')
  const [group, setGroup] = useState<number | null>(null)
  const byId = new Map(dsl.nodes.map(n => [n.id, n]))
  const sources = dsl.edges.flatMap(edge => {
    const upstream = byId.get(edge.source)
    if (edge.target !== node.id || !upstream || upstream.type === 'note') return []
    const role = node.type === 'join'
      ? node.config.left_node === upstream.id ? '左表' : node.config.right_node === upstream.id ? '右表' : ''
      : upstream.type === 'branch' && edge.condition != null ? edge.condition ? '条件成立' : '条件不成立' : ''
    return [{ id: edge.id, upstream, name: role ? `${role} · ${nameOf(upstream)}` : nameOf(upstream) }]
  })
  const source = (sources.find(s => s.id === edgeId) ?? sources[0])?.upstream
  const rawInput = source && debug.node_outputs[source.id]
  const singleOutput = node.type === 'output' && dsl.nodes.filter(n => n.type === 'output' || n.type === 'chart').length === 1
  const payload = debug.outputs?.[node.id] ?? (singleOutput ? debug.output : null)
  const rawOutput = outputFrame(debug, node, payload)
  const before = describeFrame(rawInput)
  const after = describeFrame(rawOutput)
  const hide = useMemo(() => protectedFields(debug, dsl), [debug, dsl])
  const uncertain = useMemo(() => unknownMasks(dsl, debug), [debug, dsl])
  const reference = NODE_META[node.type]?.category === 'input'
  const comparable = !reference && sources.length === 1 && source?.type !== 'branch'
  const keys = comparable && source && !uncertain.has(node.id) && !uncertain.has(source.id)
    ? groupKeys(node, before, after, hide) : []
  const selected = group != null && keys.length ? after?.records[group] : undefined
  const matched = selected && before ? before.records.filter(row => keys.every(key =>
    sameKey(Object.hasOwn(row, key) ? row[key] : null, selected[key])
  )) : undefined
  const input = before && matched ? { ...before, records: matched, count: matched.length } : before
  const partial = before && (before.truncated || before.count !== before.records.length)
  const chooseGroup = (index: number) => {
    setGroup(group === index ? null : index)
    setPanel('input')
  }
  const inputHint = source?.type === 'branch' ? '这是分流前的整表，本次未记录各分支实际流入的数据。'
    : reference && source ? '仅展示前序节点结果，数据源独立读取数据。'
    : sources.length > 1 ? '仅展示所选上游的输出。' : undefined
  const isFinal = node.type === 'output' && !!payload
  const outputHint = node.type === 'branch' ? '本次只记录了分流前的整表。'
    : node.type === 'output' && rawOutput && !isFinal ? '仅有字段裁剪、格式化前的节点数据。' : undefined
  return (
    <>
      {source && (
        <div className="flex flex-wrap items-center gap-2 border-b border-(--border) px-4 py-2 text-xs md:px-6">
          <span className="text-(--text-2)">上游来源</span>
          {sources.length > 1
            ? <select aria-label="上游来源" className="input min-w-0 max-w-72 flex-1" value={edgeId || sources[0].id}
              onChange={e => setEdgeId(e.target.value)}>
              {sources.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
            : <span className="max-w-52 truncate font-medium">{sources[0].name}</span>}
          <button type="button" className="rounded-md px-2 py-1.5 text-(--text-info) hover:bg-(--accent-soft)"
            onClick={() => onSelectNode(source.id)}>查看上一步</button>
        </div>
      )}
      {comparable && before && after && <Changes before={before} after={after} />}
      {keys.length > 0 && before && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-(--border) bg-(--accent-soft) px-4 py-2.5 text-xs md:px-6" role="status">
          {selected && matched ? (
            <>
              <strong className="max-w-full truncate text-(--text-info)">
                {keys.map(key => `${key} = ${selected[key] === '' ? '空字符串' : cellValue(selected[key])}`).join(' · ')}
              </strong>
              <span>{partial ? '在可见样本中匹配' : '匹配'} {matched.length} / {before.records.length} 行输入</span>
              <button type="button" className="ml-auto shrink-0 rounded px-2 py-1 font-medium text-(--text-info) hover:bg-(--bg1)"
                onClick={() => setGroup(null)}>显示全部输入</button>
            </>
          ) : (
            <>
              <strong className="max-w-full truncate text-(--text-info)">按 {keys.join('、')} 分组</strong>
              {partial && <span>仅显示可见样本</span>}
            </>
          )}
        </div>
      )}
      <div className="flex gap-1 border-b border-(--border) px-3 py-2 md:hidden">
        {(['input', 'output'] as const).map(key => (
          <button key={key} type="button" aria-pressed={panel === key} onClick={() => setPanel(key)}
            className={`flex-1 rounded-lg py-2 ${panel === key ? 'bg-(--accent-soft) font-medium text-(--text-info)' : 'text-(--text-2)'}`}>
            {key === 'output' ? '输出' : comparable ? '输入' : '上游'}
          </button>
        ))}
      </div>
      <div className="grid min-h-72 flex-1 grid-cols-1 grid-rows-1 gap-4 bg-(--bg0) p-3 md:grid-cols-2 md:p-5">
        <div className={panel === 'input' ? 'contents' : 'hidden md:contents'}>
          <Pane key={`${source?.id}-${group}`} label={selected ? '分组明细' : comparable || !source ? '上一步输入' : '上游输出'} node={source}
            debug={debug} frame={rawInput} data={input} hint={inputHint} hide={hide} unknownMask={!!source && uncertain.has(source.id)} current={false} review={review} />
        </div>
        <div className={panel === 'output' ? 'contents' : 'hidden md:contents'}>
          <Pane label="当前节点输出" node={node} debug={debug} frame={rawOutput} data={after} hint={outputHint} review={review}
            groups={keys.length ? { active: group, keys, select: chooseGroup } : undefined}
            hide={hide} unknownMask={!isFinal && uncertain.has(node.id)} current />
        </div>
      </div>
    </>
  )
}

export default function NodeInspector({ debug, dsl, nodeId, onClose, onSelectNode, review }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const nodes = dsl.nodes.filter(node => node.type !== 'note')
  const node = nodes.find(n => n.id === nodeId)

  useLayoutEffect(() => {
    const element = dialog.current!
    element.showModal()
    return () => element.close()
  }, [])

  return createPortal(
    <dialog ref={dialog} aria-label="节点输入输出对照"
      className="ds-modal-in fixed inset-0 m-auto h-[min(760px,88dvh)] w-[min(1280px,94vw)] flex-col overflow-auto overscroll-contain rounded-2xl border border-(--border) bg-(--bg1) p-0 text-[13px] text-(--text) shadow-(--shadow-high) backdrop:bg-black/60 backdrop:backdrop-blur-sm open:flex max-md:h-dvh max-md:max-h-dvh max-md:w-screen max-md:max-w-none max-md:rounded-none motion-reduce:animate-none"
      onCancel={event => { event.preventDefault(); onClose() }}
      onKeyDown={event => event.stopPropagation()}
      onClick={event => event.stopPropagation()}>
      <header className="flex shrink-0 flex-wrap items-center gap-3 border-b border-(--border) px-4 py-3 md:px-6 md:py-4">
        <h2 className="flex items-center gap-2 text-base font-semibold"><Icon name="table" size={18} />节点对照</h2>
        {review.changed && <span className="text-(--text-warn)">草稿已修改，当前为上次结果</span>}
        <select className="input min-w-0 max-md:order-last md:max-w-72 md:flex-1" aria-label="切换节点"
          value={node?.id ?? ''} onChange={event => onSelectNode(event.target.value)}>
          {!node && <option disabled value="">请选择节点</option>}
          {nodes.map((n, i) => (
            <option key={n.id} value={n.id}>
              {i + 1}. {nameOf(n)} · {NODE_META[n.type]?.label}
              {debug.node_status?.[n.id] === 'error' ? ' · 失败' : debug.node_status?.[n.id] === 'skipped' ? ' · 跳过' : ''}
            </option>
          ))}
        </select>
        <button type="button" className="btn" disabled={!node} onClick={() => { onSelectNode(nodeId); onClose() }}>
          定位到画布
        </button>
        <button type="button" aria-label="关闭节点对照" title="关闭 (Esc)" onClick={onClose}
          className="grid size-8 place-items-center rounded-lg text-(--text-2) hover:bg-(--bg3) hover:text-(--text)">
          <Icon name="close" size={18} />
        </button>
      </header>
      {node ? <Comparison key={node.id} node={node} debug={debug} dsl={dsl} review={review} onSelectNode={onSelectNode} />
        : <Empty text="请选择试运行中的一个数据节点。" />}
    </dialog>,
    document.body,
  )
}
