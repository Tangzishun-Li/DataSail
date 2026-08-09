import { useEffect, useMemo, useState } from 'react'
import type { Edge, Node } from '@xyflow/react'
import { dataSourceApi } from '../api/client'
import { NODE_META } from '../types'
import type { RFNodeData } from '../lib/dsl'
import { Select } from './ui'
import { Field, Input, JsonArea, TextArea } from './propertyControls'
import {
  ChartEditor, ConstantEditor, CsvSourceEditor, ExcelSourceEditor, HttpSourceEditor,
  JoinEditor, StartEditor, TransformEditor, UnionEditor,
} from './nodeEditors'

interface Props {
  nodes: Node[]
  node?: Node
  edge?: Edge
  edges?: Edge[]
  onUpdateNode: (id: string, patch: Partial<{ label: string; config: Record<string, any> }>) => void
  onUpdateEdgeCondition: (id: string, condition: boolean | undefined) => void
  onDelete: () => void
  /** 字段字典：字段名 → 中文备注（问题9：节点编辑时也能看到字段含义） */
  fieldNotes?: Record<string, string>
  onOpenFieldNotes?: () => void
}

/* ---------- 主面板 ---------- */

export default function PropertyPanel({ nodes, node, edge, edges = [], onUpdateNode, onUpdateEdgeCondition, onDelete, fieldNotes, onOpenFieldNotes }: Props) {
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

  // 字段字典相关：本节点配置里出现过的字段（问题9c：节点编辑时可见字段中文备注）
  // 注意：必须放在所有条件 return 之前（Hooks 顺序规则）
  const relevantNotes = useMemo(() => {
    if (!fieldNotes || !Object.keys(fieldNotes).length) return [] as [string, string][]
    const blob = JSON.stringify(cfg)
    return Object.entries(fieldNotes)
      .filter(([f]) => f && blob.includes(f))
      .slice(0, 12) as [string, string][]
  }, [fieldNotes, cfg])

  if (!node && !edge) {
    return (
      <div className="flex h-full w-[300px] shrink-0 flex-col border-l border-[#333338] bg-[#1c1c1f]">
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
              {(Object.keys(NODE_META) as Array<keyof typeof NODE_META>).map((t) => (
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
      <div className="flex h-full w-[300px] shrink-0 flex-col border-l border-[#333338] bg-[#1c1c1f]">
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
    <div className="flex h-full w-[300px] shrink-0 flex-col border-l border-[#333338] bg-[#1c1c1f]">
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
              <Select
                value={cfg.datasource_id ?? ''}
                options={['', ...datasources.map((ds) => ds.id)]}
                onChange={(v) => patchCfg({ datasource_id: v === '' ? null : Number(v) })}
                placeholder="未选择"
                optionLabels={{
                  ...Object.fromEntries(datasources.map((ds) => [ds.id, `#${ds.id} ${ds.name}（${ds.db_type}）`])),
                }}
              />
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

        {nodeType === 'http_source' && <HttpSourceEditor cfg={cfg} patchCfg={patchCfg} />}

        {nodeType === 'csv_source' && <CsvSourceEditor cfg={cfg} patchCfg={patchCfg} />}

        {nodeType === 'excel_source' && <ExcelSourceEditor cfg={cfg} patchCfg={patchCfg} />}

        {nodeType === 'note' && (
          <TextArea
            label="便签内容"
            value={cfg.text}
            onChange={(v) => patchCfg({ text: v })}
            rows={6}
            placeholder="写点备注：数据口径、待办、说明…（便签不参与数据流执行）"
          />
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

        {nodeType === 'union' && <UnionEditor cfg={cfg} patchCfg={patchCfg} />}

        {nodeType === 'constant' && <ConstantEditor cfg={cfg} patchCfg={patchCfg} />}

        {nodeType === 'script' && (
          <JsonArea
            label="计算表达式（顺序执行，可用前一条结果）"
            value={cfg.expressions ?? []}
            onChange={(v) => patchCfg({ expressions: v })}
            rows={8}
            placeholder='[{"as": "gross", "expr": "price * qty"}, {"as": "tax", "expr": "gross * 0.06"}]'
            hint="expr 可引用记录字段、开始节点参数与内置函数；每条按顺序求值，后一条可引用前一条产出的字段。"
          />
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

        {nodeType === 'chart' && (
          <ChartEditor cfg={cfg} patchCfg={patchCfg} nodes={nodes} edges={edges} nodeId={node!.id} />
        )}

        {/* 字段字典：本节点用到的字段的中文备注（问题9c：编辑时也能看懂字段含义） */}
        {relevantNotes.length > 0 && (
          <div className="rounded-md border border-[#333338] bg-[#232327] p-3">
            <div className="label !mb-1.5">字段备注（中文名）</div>
            <div className="space-y-1">
              {relevantNotes.map(([f, note]) => (
                <div key={f} className="flex items-baseline gap-2 text-[11px]">
                  <span className="shrink-0 font-mono text-[#93c5fd]">{f}</span>
                  <span className="truncate text-[#a1a1aa]" title={note}>
                    {note}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
        {fieldNotes && Object.keys(fieldNotes).length > 0 && (
          <button onClick={onOpenFieldNotes} className="btn w-full justify-center !text-[11px]">
            字段字典（{Object.keys(fieldNotes).length} 条）
          </button>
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
