import { useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import type { Edge, Node } from '@xyflow/react'
import { dataSourceApi } from '../api/client'
import { NODE_META } from '../types'
import type { StartParam } from '../types'
import type { RFNodeData } from '../lib/dsl'

interface Props {
  nodes: Node[]
  node?: Node
  edge?: Edge
  onUpdateNode: (id: string, patch: Partial<{ label: string; config: Record<string, any> }>) => void
  onUpdateEdgeCondition: (id: string, condition: boolean | undefined) => void
  onDelete: () => void
}

/* ---------- 基础控件 ---------- */

function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <div>
      <span className="label">{label}</span>
      {children}
      {hint && <div className="mt-1 hint">{hint}</div>}
    </div>
  )
}

function Input({
  label,
  value,
  onChange,
  mono,
  placeholder,
  type,
  hint,
}: {
  label?: string
  value: any
  onChange: (v: any) => void
  mono?: boolean
  placeholder?: string
  type?: string
  hint?: string
}) {
  return (
    <Field label={label || ''} hint={hint}>
      <input
        className={`input ${mono ? 'font-mono text-xs' : ''}`}
        type={type}
        value={value ?? ''}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
    </Field>
  )
}

function Select({
  label,
  value,
  options,
  onChange,
  optionLabels,
}: {
  label: string
  value: any
  options: string[]
  optionLabels?: Record<string, string>
  onChange: (v: any) => void
}) {
  return (
    <Field label={label}>
      <select className="input" value={value ?? ''} onChange={(e) => onChange(e.target.value)}>
        {options.map((o) => (
          <option key={o} value={o}>
            {optionLabels?.[o] ?? o}
          </option>
        ))}
      </select>
    </Field>
  )
}

function TextArea({
  label,
  value,
  onChange,
  rows,
  placeholder,
  hint,
}: {
  label: string
  value: any
  onChange: (v: any) => void
  rows?: number
  placeholder?: string
  hint?: string
}) {
  return (
    <Field label={label} hint={hint}>
      <textarea className="input" rows={rows ?? 6} value={value ?? ''} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
    </Field>
  )
}

/* 容错 JSON 编辑器：输入过程中不报错，仅保留合法值 */
function JsonArea({ label, value, onChange, rows, placeholder, hint }: { label: string; value: any; onChange: (v: any) => void; rows?: number; placeholder?: string; hint?: string }) {
  const [text, setText] = useState('')
  const [invalid, setInvalid] = useState(false)

  useEffect(() => {
    setText(JSON.stringify(value ?? (Array.isArray(value) ? [] : {}), null, 2))
    setInvalid(false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(value)])

  return (
    <Field label={label} hint={hint}>
      <textarea
        className={`input ${invalid ? '!border-red-500' : ''}`}
        rows={rows ?? 6}
        value={text}
        placeholder={placeholder}
        onChange={(e) => {
          setText(e.target.value)
          try {
            const parsed = JSON.parse(e.target.value)
            setInvalid(false)
            onChange(parsed)
          } catch {
            setInvalid(true)
          }
        }}
      />
    </Field>
  )
}

/* ---------- 主面板 ---------- */

export default function PropertyPanel({ nodes, node, edge, onUpdateNode, onUpdateEdgeCondition, onDelete }: Props) {
  const data = node?.data as RFNodeData | undefined
  const cfg = useMemo(() => data?.config || {}, [data?.config])
  const [datasources, setDatasources] = useState<{ id: number; name: string; db_type: string }[]>([])

  useEffect(() => {
    dataSourceApi
      .list()
      .then(setDatasources)
      .catch(() => setDatasources([]))
  }, [])

  const patchCfg = (patch: Record<string, any>) => {
    if (node) onUpdateNode(node.id, { config: { ...cfg, ...patch } })
  }

  if (!node && !edge) {
    return (
      <div className="flex w-[300px] shrink-0 flex-col border-l border-[#333338] bg-[#1c1c1f]">
        <div className="border-b border-[#333338] px-4 py-3">
          <div className="text-[13px] font-semibold text-[#e4e4e7]">属性</div>
        </div>
        <div className="flex flex-1 flex-col items-center justify-center gap-3 px-5 text-center">
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none" opacity="0.35">
            <rect x="4" y="4" width="7" height="7" rx="1.5" stroke="#a1a1aa" strokeWidth="1.5" />
            <rect x="13" y="13" width="7" height="7" rx="1.5" stroke="#a1a1aa" strokeWidth="1.5" />
            <path d="M11 7.5h2a3 3 0 0 1 3 3v2.5" stroke="#a1a1aa" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
          <div className="text-xs leading-relaxed text-[#6f6f78]">
            点击节点或连线查看 / 编辑属性
            <br />
            节点自动对齐 16px 网格
            <br />
            Delete 删除选中 · 拖拽空白处平移画布
          </div>
          <div className="w-full border-t border-[#333338] pt-3 text-left">
            <div className="label !mb-1.5">节点一览</div>
            <div className="grid grid-cols-1 gap-1">
              {(['start', 'sql_source', 'join', 'transform', 'branch', 'output'] as const).map((t) => (
                <div key={t} className="flex items-center gap-2 text-[11px] text-[#a1a1aa]">
                  <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: NODE_META[t].color }} />
                  {NODE_META[t].label}
                  <span className="ml-auto truncate text-[10px] text-[#6f6f78]">{NODE_META[t].description}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    )
  }

  if (edge) {
    return (
      <div className="flex w-[300px] shrink-0 flex-col border-l border-[#333338] bg-[#1c1c1f]">
        <div className="border-b border-[#333338] px-4 py-3">
          <div className="text-[13px] font-semibold text-[#e4e4e7]">连线属性</div>
          <div className="mt-0.5 font-mono text-[11px] text-[#6f6f78]">
            {edge.source} → {edge.target}
          </div>
        </div>
        <div className="space-y-4 p-4">
          <div>
            <span className="label">分支条件</span>
            <div className="flex gap-1.5">
              {(
                [
                  ['none', '无条件'],
                  ['true', '是'],
                  ['false', '否'],
                ] as const
              ).map(([v, label]) => {
                const cur = edge.label === '是' ? 'true' : edge.label === '否' ? 'false' : 'none'
                return (
                  <button
                    key={v}
                    onClick={() => onUpdateEdgeCondition(edge.id, v === 'true' ? true : v === 'false' ? false : undefined)}
                    className={`btn flex-1 justify-center ${cur === v ? 'btn-primary' : ''}`}
                  >
                    {label}
                  </button>
                )
              })}
            </div>
            <div className="mt-2 hint">只有「条件分支」节点的出边需要设置是/否；其余连线保持「无条件」。</div>
          </div>
          <button onClick={onDelete} className="btn btn-danger w-full justify-center">
            删除连线
          </button>
        </div>
      </div>
    )
  }

  const nodeType = data!.nodeType
  const meta = NODE_META[nodeType]
  return (
    <div className="flex w-[300px] shrink-0 flex-col border-l border-[#333338] bg-[#1c1c1f]">
      <div className="flex items-center gap-2 border-b border-[#333338] px-4 py-3">
        <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: meta.color }} />
        <span className="text-[13px] font-semibold text-[#e4e4e7]">节点属性</span>
        <span className="badge ml-auto">{meta.label}</span>
      </div>
      <div className="border-b border-[#333338] px-4 pb-2.5 pt-2">
        <div className="flex items-center justify-between">
          <span className="label !mb-0">节点 ID（join 配置用）</span>
          <button
            onClick={() => navigator.clipboard?.writeText(node!.id)}
            className="rounded border border-[#333338] bg-[#232327] px-1.5 py-0.5 text-[10px] text-[#6f6f78] hover:text-[#e4e4e7]"
            title="复制节点 ID"
          >
            复制
          </button>
        </div>
        <div className="mt-1 truncate font-mono text-[10px] text-[#a1a1aa]">{node!.id}</div>
      </div>
      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        <Input label="显示名称" value={data?.label} onChange={(v) => node && onUpdateNode(node.id, { label: v })} />

        {nodeType === 'start' && <StartEditor cfg={cfg} patchCfg={patchCfg} />}

        {nodeType === 'sql_source' && (
          <>
            <Field label="数据源">
              <select className="input" value={cfg.datasource_id ?? ''} onChange={(e) => patchCfg({ datasource_id: e.target.value === '' ? null : Number(e.target.value) })}>
                <option value="">未选择</option>
                {datasources.map((ds) => (
                  <option key={ds.id} value={ds.id}>
                    #{ds.id} {ds.name} ({ds.db_type})
                  </option>
                ))}
              </select>
              {datasources.length === 0 && <div className="mt-1 hint">暂无数据源，请先到「数据源」页创建。</div>}
            </Field>
            <TextArea
              label="SQL（只读查询）"
              value={cfg.sql}
              onChange={(v) => patchCfg({ sql: v })}
              rows={8}
              placeholder={"SELECT * FROM orders WHERE status = '{{status}}'"}
              hint={'{{参数名}} 为绑定参数（防注入）；参数值来自请求体或「开始」节点。'}
            />
            <JsonArea
              label="参数映射（可选）"
              value={cfg.params ?? {}}
              onChange={(v) => patchCfg({ params: v })}
              rows={5}
              placeholder='{ "status": "input.status" }'
              hint={'键 = SQL 参数名，值 = 请求字段（"input.xxx"）或常量。留空则同名匹配请求字段。'}
            />
          </>
        )}

        {nodeType === 'join' && (
          <JoinEditor cfg={cfg} patchCfg={patchCfg} nodes={nodes} />
        )}

        {nodeType === 'transform' && (
          <TransformEditor cfg={cfg} patchCfg={patchCfg} />
        )}

        {nodeType === 'branch' && (
          <>
            <TextArea
              label="条件表达式（逐条记录求值）"
              value={cfg.condition}
              onChange={(v) => patchCfg({ condition: v })}
              rows={4}
              placeholder="stock < 20"
              hint="可引用记录字段与「开始」节点参数；支持比较/算术/布尔运算。"
            />
            <div className="rounded-md border border-[#f59e0b]/30 bg-[#f59e0b]/10 px-3 py-2 text-[11px] leading-relaxed text-[#fcd34d]">
              连出两条边后，选中连线在「连线属性」中分别设为「是」「否」。
            </div>
          </>
        )}

        {nodeType === 'output' && (
          <JsonArea
            label="输出字段（空数组 = 全部字段）"
            value={cfg.fields ?? []}
            onChange={(v) => patchCfg({ fields: v })}
            rows={8}
            placeholder='[{"field": "product_id", "as": "productId"}]'
            hint='{"field": 原字段, "as": 输出名称}'
          />
        )}
      </div>
      <div className="border-t border-[#333338] p-3">
        <button onClick={onDelete} className="btn btn-danger w-full justify-center">
          删除节点
        </button>
      </div>
    </div>
  )
}

/* ---------- 开始节点：参数声明编辑器 ---------- */

const PARAM_TYPES = ['string', 'integer', 'float', 'boolean', 'json']

function StartEditor({ cfg, patchCfg }: { cfg: Record<string, any>; patchCfg: (p: Record<string, any>) => void }) {
  const params: StartParam[] = cfg.params ?? []

  const update = (i: number, patch: Partial<StartParam>) => {
    const next = params.map((p, idx) => (idx === i ? { ...p, ...patch } : p))
    patchCfg({ params: next })
  }
  const remove = (i: number) => patchCfg({ params: params.filter((_, idx) => idx !== i) })
  const add = () =>
    patchCfg({ params: [...params, { name: `param${params.length + 1}`, type: 'string', required: false, default: null, description: '' }] })

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="label !mb-0">请求参数</span>
        <button onClick={add} className="btn px-2 py-1 text-[11px]">
          + 添加参数
        </button>
      </div>
      {params.length === 0 && <div className="hint">{'声明此流程对外开放的请求参数。SQL 中的 {{name}} 与表达式可直接引用参数名。'}</div>}
      {params.map((p, i) => (
        <div key={i} className="rounded-md border border-[#333338] bg-[#232327] p-2.5">
          <div className="mb-2 flex items-center gap-1.5">
            <input
              className="input flex-1 font-mono text-xs"
              placeholder="参数名"
              value={p.name}
              onChange={(e) => update(i, { name: e.target.value })}
            />
            <button onClick={() => remove(i)} className="btn btn-danger px-2 py-1 text-[11px]" title="删除参数">
              删除
            </button>
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <select className="input" value={p.type} onChange={(e) => update(i, { type: e.target.value as StartParam['type'] })}>
              {PARAM_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
            <label className="flex cursor-pointer items-center gap-1.5 text-xs text-[#a1a1aa]">
              <input type="checkbox" checked={!!p.required} onChange={(e) => update(i, { required: e.target.checked })} />
              必填
            </label>
          </div>
          <div className="mt-1.5 grid grid-cols-1 gap-1.5">
            <input
              className="input font-mono text-xs"
              placeholder="默认值（可选）"
              value={p.default ?? ''}
              onChange={(e) => update(i, { default: p.type === 'integer' || p.type === 'float' ? (e.target.value === '' ? null : Number(e.target.value)) : e.target.value })}
            />
            <input
              className="input"
              placeholder="说明（可选）"
              value={p.description ?? ''}
              onChange={(e) => update(i, { description: e.target.value })}
            />
          </div>
        </div>
      ))}
    </div>
  )
}

/* ---------- 连接节点：左右表选择 ---------- */

function JoinEditor({ cfg, patchCfg, nodes }: { cfg: Record<string, any>; patchCfg: (p: Record<string, any>) => void; nodes: Node[] }) {
  const NodeSelect = ({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder: string }) => (
    <select className="input font-mono text-xs" value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{placeholder}</option>
      {nodes
        .filter((n) => n.id !== (value === cfg.left_node ? cfg.right_node : cfg.left_node))
        .map((n) => {
          const d = n.data as RFNodeData
          return (
            <option key={n.id} value={n.id}>
              {n.id} · {d.label}
            </option>
          )
        })}
    </select>
  )

  return (
    <>
      <Field label="左表（主表）">
        <NodeSelect value={cfg.left_node ?? ''} onChange={(v) => patchCfg({ left_node: v })} placeholder="选择左表节点…" />
      </Field>
      <Field label="右表（关联表）">
        <NodeSelect value={cfg.right_node ?? ''} onChange={(v) => patchCfg({ right_node: v })} placeholder="选择右表节点…" />
      </Field>
      <Select
        label="连接类型"
        value={cfg.join_type}
        options={['inner', 'left']}
        optionLabels={{ inner: '内连接 INNER（只留匹配行）', left: '左连接 LEFT（保留左表全部）' }}
        onChange={(v) => patchCfg({ join_type: v })}
      />
      <div className="grid grid-cols-2 gap-2">
        <Input label="左表 Key" value={cfg.left_key} onChange={(v) => patchCfg({ left_key: v })} mono placeholder="product_id" />
        <Input label="右表 Key" value={cfg.right_key} onChange={(v) => patchCfg({ right_key: v })} mono placeholder="id" />
      </div>
      <Input label="右表字段前缀（可选）" value={cfg.right_prefix} onChange={(v) => patchCfg({ right_prefix: v })} mono placeholder="如 inv_" hint="留空时：与左表重名字段自动加 r_ 前缀，join key 列不输出。" />
      <div className="hint">左右表须与当前节点连线，且位于其上游；未连线会执行报错。</div>
    </>
  )
}

/* ---------- 转换节点 ---------- */

const OP_OPTIONS = ['filter', 'map', 'aggregate', 'dedup', 'compute', 'sort', 'limit']
const OP_LABELS: Record<string, string> = {
  filter: '过滤 filter',
  map: '字段映射 map',
  aggregate: '聚合 aggregate',
  dedup: '去重 dedup',
  compute: '字段计算 compute',
  sort: '排序 sort',
  limit: '分页 limit',
}

function TransformEditor({ cfg, patchCfg }: { cfg: Record<string, any>; patchCfg: (p: Record<string, any>) => void }) {
  const op = cfg.operation ?? 'filter'
  return (
    <>
      <Select label="操作" value={op} options={OP_OPTIONS} optionLabels={OP_LABELS} onChange={(v) => patchCfg({ operation: v })} />

      {op === 'filter' && (
        <JsonArea
          label="过滤规则"
          value={cfg.rules ?? []}
          onChange={(v) => patchCfg({ rules: v })}
          rows={7}
          placeholder='[{"expr": "stock < 20"}]'
          hint='支持 expr 表达式（可引用参数）或 {"field","op","value"} 结构；op: eq/ne/gt/gte/lt/lte/contains/in/is_null/not_null'
        />
      )}

      {op === 'map' && (
        <JsonArea
          label="字段映射"
          value={cfg.fields ?? []}
          onChange={(v) => patchCfg({ fields: v })}
          rows={7}
          placeholder='[{"field": "product_id", "as": "productId", "cast": "int"}]'
          hint='{"field": 原字段, "as": 新名称, "cast": 可选 int/float/str/bool}'
        />
      )}

      {op === 'aggregate' && (
        <>
          <Input label="分组字段（逗号分隔）" value={(cfg.group_by || []).join(',')} onChange={(v) => patchCfg({ group_by: v.split(',').map((s: string) => s.trim()).filter(Boolean) })} mono />
          <JsonArea
            label="聚合"
            value={cfg.aggregations ?? []}
            onChange={(v) => patchCfg({ aggregations: v })}
            rows={6}
            placeholder='[{"field": "amount", "func": "sum", "as": "total"}]'
            hint="func: sum/avg/min/max/count/count_distinct"
          />
        </>
      )}

      {op === 'dedup' && (
        <Input label="去重字段（逗号分隔，留空=整行）" value={(cfg.dedup_on || []).join(',')} onChange={(v) => patchCfg({ dedup_on: v.split(',').map((s: string) => s.trim()).filter(Boolean) })} mono />
      )}

      {op === 'compute' && (
        <JsonArea
          label="计算表达式"
          value={cfg.expressions ?? []}
          onChange={(v) => patchCfg({ expressions: v })}
          rows={7}
          placeholder='[{"as": "stock_value", "expr": "stock * cost_price"}]'
          hint="expr 可引用记录字段、开始节点参数与内置函数（int/round/now 等）"
        />
      )}

      {op === 'sort' && (
        <div className="space-y-2">
          {(cfg.sort_by ?? []).map((s: { field: string; order: string }, i: number) => (
            <div key={i} className="flex items-center gap-1.5">
              <input
                className="input flex-1 font-mono text-xs"
                placeholder="字段名"
                value={s.field}
                onChange={(e) => {
                  const next = [...(cfg.sort_by ?? [])]
                  next[i] = { ...s, field: e.target.value }
                  patchCfg({ sort_by: next })
                }}
              />
              <select
                className="input w-24"
                value={s.order}
                onChange={(e) => {
                  const next = [...(cfg.sort_by ?? [])]
                  next[i] = { ...s, order: e.target.value }
                  patchCfg({ sort_by: next })
                }}
              >
                <option value="asc">升序</option>
                <option value="desc">降序</option>
              </select>
              <button
                onClick={() => patchCfg({ sort_by: (cfg.sort_by ?? []).filter((_: any, idx: number) => idx !== i) })}
                className="btn btn-danger px-2 py-1 text-[11px]"
              >
                删
              </button>
            </div>
          ))}
          <button onClick={() => patchCfg({ sort_by: [...(cfg.sort_by ?? []), { field: '', order: 'asc' }] })} className="btn w-full justify-center text-[11px]">
            + 添加排序字段
          </button>
          <div className="hint">多字段按顺序生效；空值恒排最后。</div>
        </div>
      )}

      {op === 'limit' && (
        <div className="grid grid-cols-2 gap-2">
          <Input label="条数 limit" value={cfg.limit} onChange={(v) => patchCfg({ limit: Number(v) || 0 })} type="number" />
          <Input label="跳过 offset" value={cfg.offset} onChange={(v) => patchCfg({ offset: Number(v) || 0 })} type="number" />
        </div>
      )}
    </>
  )
}
