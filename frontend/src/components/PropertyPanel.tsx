import { useEffect, useState } from 'react'
import type { Edge, Node } from '@xyflow/react'
import type { RFNodeData } from '../lib/dsl'

interface Props {
  node?: Node
  edge?: Edge
  onUpdateNode: (id: string, patch: Partial<{ label: string; config: Record<string, any> }>) => void
  onUpdateEdgeCondition: (id: string, condition: boolean | undefined) => void
  onDelete: () => void
}

function Input({ label, value, onChange, mono }: { label: string; value: any; onChange: (v: any) => void; mono?: boolean }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-medium text-gray-500">{label}</span>
      <input
        className={`w-full rounded border border-gray-300 px-2 py-1.5 text-sm ${mono ? 'font-mono text-xs' : ''}`}
        value={value ?? ''}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  )
}

function Select({ label, value, options, onChange }: { label: string; value: any; options: string[]; onChange: (v: any) => void }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-medium text-gray-500">{label}</span>
      <select className="w-full rounded border border-gray-300 px-2 py-1.5 text-sm" value={value ?? ''} onChange={(e) => onChange(e.target.value)}>
        {options.map((o) => (
          <option key={o} value={o}>
            {o}
          </option>
        ))}
      </select>
    </label>
  )
}

export default function PropertyPanel({ node, edge, onUpdateNode, onUpdateEdgeCondition, onDelete }: Props) {
  const data = node?.data as RFNodeData | undefined
  const cfg = data?.config || {}

  // 受控编辑：node 变化时重置本地状态
  const [localCfg, setLocalCfg] = useState<Record<string, any>>(cfg)
  useEffect(() => {
    setLocalCfg(cfg)
  }, [node?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  const patchCfg = (patch: Record<string, any>) => {
    const next = { ...localCfg, ...patch }
    setLocalCfg(next)
    if (node) onUpdateNode(node.id, { config: next })
  }

  if (!node && !edge) {
    return (
      <div className="w-80 shrink-0 border-l border-gray-200 bg-gray-50 p-4 text-center text-sm text-gray-400">
        点击节点或连线查看 / 编辑属性
      </div>
    )
  }

  if (edge) {
    return (
      <div className="w-80 shrink-0 space-y-3 border-l border-gray-200 bg-gray-50 p-4">
        <div className="text-sm font-semibold text-gray-700">连线属性</div>
        <div className="text-xs text-gray-400">
          {edge.source} → {edge.target}
        </div>
        <div className="flex gap-2">
          {['true', 'false', 'none'].map((v) => {
            const cur = edge.label === '是' ? 'true' : edge.label === '否' ? 'false' : 'none'
            return (
              <button
                key={v}
                onClick={() => onUpdateEdgeCondition(edge.id, v === 'true' ? true : v === 'false' ? false : undefined)}
                className={`rounded px-3 py-1.5 text-xs font-medium ${
                  cur === v ? 'bg-blue-600 text-white' : 'bg-white text-gray-600 border border-gray-300'
                }`}
              >
                {v === 'true' ? '是' : v === 'false' ? '否' : '无条件'}
              </button>
            )
          })}
        </div>
        <button onClick={onDelete} className="w-full rounded bg-red-50 py-1.5 text-xs font-medium text-red-600 hover:bg-red-100">
          删除连线
        </button>
      </div>
    )
  }

  const nodeType = data?.nodeType
  return (
    <div className="w-80 shrink-0 space-y-3 overflow-y-auto border-l border-gray-200 bg-gray-50 p-4">
      <div className="text-sm font-semibold text-gray-700">节点属性 · {nodeType}</div>
      <Input label="显示名称" value={data?.label} onChange={(v) => node && onUpdateNode(node.id, { label: v })} />

      {nodeType === 'sql_source' && (
        <>
          <Input label="数据源 ID" value={cfg.datasource_id} onChange={(v) => patchCfg({ datasource_id: v === '' ? null : Number(v) })} />
          <label className="block">
            <span className="mb-1 block text-xs font-medium text-gray-500">SQL（{'{{param}}'} 为参数占位）</span>
            <textarea
              className="h-32 w-full rounded border border-gray-300 p-2 font-mono text-xs"
              value={cfg.sql ?? ''}
              onChange={(e) => patchCfg({ sql: e.target.value })}
              placeholder="SELECT * FROM orders WHERE status = '{{status}}'"
            />
          </label>
          <div className="text-xs text-gray-400">
            参数映射（JSON，如 {'{"status": "input.status"}'}）：请求体字段 → SQL 参数
          </div>
          <textarea
            className="h-24 w-full rounded border border-gray-300 p-2 font-mono text-xs"
            value={JSON.stringify(cfg.params ?? {}, null, 2)}
            onChange={(e) => {
              try {
                patchCfg({ params: JSON.parse(e.target.value) })
              } catch {
                /* 输入中 */
              }
            }}
          />
        </>
      )}

      {nodeType === 'transform' && (
        <>
          <Select
            label="操作"
            value={cfg.operation}
            options={['filter', 'map', 'aggregate', 'dedup', 'compute']}
            onChange={(v) => patchCfg({ operation: v })}
          />
          {cfg.operation === 'filter' && (
            <>
              <label className="block">
                <span className="mb-1 block text-xs font-medium text-gray-500">过滤规则（JSON 数组）</span>
                <textarea
                  className="h-28 w-full rounded border border-gray-300 p-2 font-mono text-xs"
                  value={JSON.stringify(cfg.rules ?? [], null, 2)}
                  onChange={(e) => {
                    try {
                      patchCfg({ rules: JSON.parse(e.target.value) })
                    } catch {
                      /* 输入中 */
                    }
                  }}
                  placeholder='[{"expr": "amount >= 100"}]'
                />
              </label>
              <div className="text-xs text-gray-400">支持 expr 表达式或 {'{field, op, value}'} 结构</div>
            </>
          )}
          {cfg.operation === 'map' && (
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-gray-500">字段映射（JSON）</span>
              <textarea
                className="h-28 w-full rounded border border-gray-300 p-2 font-mono text-xs"
                value={JSON.stringify(cfg.fields ?? [], null, 2)}
                onChange={(e) => {
                  try {
                    patchCfg({ fields: JSON.parse(e.target.value) })
                  } catch {
                    /* 输入中 */
                  }
                }}
                placeholder='[{"field": "user_id", "as": "userId"}]'
              />
            </label>
          )}
          {cfg.operation === 'aggregate' && (
            <>
              <Input label="分组字段（逗号分隔）" value={(cfg.group_by || []).join(',')} onChange={(v) => patchCfg({ group_by: v.split(',').map((s: string) => s.trim()).filter(Boolean) })} />
              <label className="block">
                <span className="mb-1 block text-xs font-medium text-gray-500">聚合（JSON）</span>
                <textarea
                  className="h-24 w-full rounded border border-gray-300 p-2 font-mono text-xs"
                  value={JSON.stringify(cfg.aggregations ?? [], null, 2)}
                  onChange={(e) => {
                    try {
                      patchCfg({ aggregations: JSON.parse(e.target.value) })
                    } catch {
                      /* 输入中 */
                    }
                  }}
                  placeholder='[{"field": "amount", "func": "sum", "as": "total"}]'
                />
              </label>
            </>
          )}
          {cfg.operation === 'dedup' && (
            <Input label="去重字段（逗号分隔）" value={(cfg.dedup_on || []).join(',')} onChange={(v) => patchCfg({ dedup_on: v.split(',').map((s: string) => s.trim()).filter(Boolean) })} />
          )}
          {cfg.operation === 'compute' && (
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-gray-500">计算表达式（JSON）</span>
              <textarea
                className="h-24 w-full rounded border border-gray-300 p-2 font-mono text-xs"
                value={JSON.stringify(cfg.expressions ?? [], null, 2)}
                onChange={(e) => {
                  try {
                    patchCfg({ expressions: JSON.parse(e.target.value) })
                  } catch {
                    /* 输入中 */
                  }
                }}
                placeholder='[{"as": "total", "expr": "price * qty"}]'
              />
            </label>
          )}
        </>
      )}

      {nodeType === 'branch' && (
        <>
          <label className="block">
            <span className="mb-1 block text-xs font-medium text-gray-500">条件表达式（逐条记录求值）</span>
            <textarea
              className="h-20 w-full rounded border border-gray-300 p-2 font-mono text-xs"
              value={cfg.condition ?? ''}
              onChange={(e) => patchCfg({ condition: e.target.value })}
              placeholder="amount >= 500"
            />
          </label>
          <div className="rounded bg-amber-50 p-2 text-xs text-amber-700">
            提示：连出两条边后，选中连线分别设为「是」「否」。
          </div>
        </>
      )}

      {nodeType === 'output' && (
        <label className="block">
          <span className="mb-1 block text-xs font-medium text-gray-500">输出字段（JSON，空=全部）</span>
          <textarea
            className="h-28 w-full rounded border border-gray-300 p-2 font-mono text-xs"
            value={JSON.stringify(cfg.fields ?? [], null, 2)}
            onChange={(e) => {
              try {
                patchCfg({ fields: JSON.parse(e.target.value) })
              } catch {
                /* 输入中 */
              }
            }}
            placeholder='[{"field": "user_id", "as": "userId"}]'
          />
        </label>
      )}

      <button onClick={onDelete} className="w-full rounded bg-red-50 py-1.5 text-xs font-medium text-red-600 hover:bg-red-100">
        删除节点
      </button>
    </div>
  )
}
