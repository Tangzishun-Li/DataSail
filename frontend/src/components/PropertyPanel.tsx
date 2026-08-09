import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { Edge, Node } from '@xyflow/react'
import { dataSourceApi } from '../api/client'
import { NODE_META } from '../types'
import type { StartParam, TableSchema } from '../types'
import type { RFNodeData } from '../lib/dsl'
import { MultiSelect, Select, Toggle } from './ui'

interface Props {
  nodes: Node[]
  edges?: Edge[]
  node?: Node
  edge?: Edge
  onUpdateNode: (id: string, patch: Partial<{ label: string; config: Record<string, any> }>) => void
  onUpdateEdgeCondition: (id: string, condition: boolean | undefined) => void
  onDelete: () => void
  /** 字段字典：字段名 → 中文备注（问题9：节点编辑时也能看到字段含义） */
  fieldNotes?: Record<string, string>
  onOpenFieldNotes?: () => void
  /** E1：当前节点的上游字段名（试运行 schema 优先，静态推断兜底；空 = 自由输入） */
  /** E2：上游节点最近一次试运行的输出字段（窗口函数节点分区/排序字段选择用） */
  upstreamFields?: string[]
  /** C6：最近一次试运行结果缓存的各节点 schema（node_id → 字段列表），供 transform 字段选择器取上游字段 */
  schemasByNode?: Record<string, { name: string; type: string }[]>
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
            <Select
              value={p.type}
              options={PARAM_TYPES}
              onChange={(v) => update(i, { type: v as StartParam['type'] })}
              mono
            />
            <label className="flex cursor-pointer items-center gap-2 text-xs text-[#a1a1aa]">
              <Toggle checked={!!p.required} onChange={(v) => update(i, { required: v })} />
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
  const nodeOptions = nodes
    .filter((n) => n.id !== (cfg.left_node === n.id ? cfg.right_node : cfg.left_node))
    .map((n) => {
      const d = n.data as RFNodeData
      // P1-1：选项显示「显示名（类型）」，内部 id 只做 value，不裸露给用户
      const label = d.label || NODE_META[d.nodeType]?.label || '未知节点'
      return { id: n.id, label: `${label}（${NODE_META[d.nodeType]?.label ?? '节点'}）` }
    })
  const nodeLabels = Object.fromEntries(nodeOptions.map((o) => [o.id, o.label]))

  return (
    <>
      <Field label="左表（主表）">
        <Select
          value={cfg.left_node ?? ''}
          options={['', ...nodeOptions.map((o) => o.id)]}
          onChange={(v) => patchCfg({ left_node: v })}
          placeholder="选择左表节点…"
          optionLabels={nodeLabels}
          mono
        />
      </Field>
      <Field label="右表（关联表）">
        <Select
          value={cfg.right_node ?? ''}
          options={['', ...nodeOptions.map((o) => o.id)]}
          onChange={(v) => patchCfg({ right_node: v })}
          placeholder="选择右表节点…"
          optionLabels={nodeLabels}
          mono
        />
      </Field>
      <SelectField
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

function TransformEditor({
  cfg,
  patchCfg,
  nodeId,
  edges,
  schemasByNode,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  nodeId?: string
  edges?: Edge[]
  schemasByNode?: Record<string, { name: string; type: string }[]>
}) {
  const op = cfg.operation ?? 'filter'

  // C6：上游节点试运行结果缓存的字段列表（含本节点输出，compute 后一条可引用前一条产出的字段）
  const upstreamFields = useMemo(() => {
    const out: string[] = []
    const collect = (nid: string) => {
      const schema = schemasByNode?.[nid]
      if (schema) for (const c of schema) if (!out.includes(c.name)) out.push(c.name)
    }
    if (nodeId) {
      for (const e of edges ?? []) if (e.target === nodeId) collect(e.source)
      collect(nodeId)
    }
    return out
  }, [edges, nodeId, schemasByNode])

  const exprHelper = useMemo(
    () => ({ fields: upstreamFields, functions: EXPR_FUNCTIONS }),
    [upstreamFields]
  )

  return (
    <>
      <SelectField label="操作" value={op} options={OP_OPTIONS} optionLabels={OP_LABELS} onChange={(v) => patchCfg({ operation: v })} />

      {op === 'filter' && (
        <JsonArea
          label="过滤规则"
          value={cfg.rules ?? []}
          onChange={(v) => patchCfg({ rules: v })}
          rows={7}
          placeholder='[{"expr": "stock < 20"}]'
          hint='支持 expr 表达式（可引用参数）或 {"field","op","value"} 结构；op: eq/ne/gt/gte/lt/lte/contains/in/is_null/not_null'
          expr={exprHelper}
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
          expr={exprHelper}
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
              <Select
                value={s.order}
                options={['asc', 'desc']}
                onChange={(v) => {
                  const next = [...(cfg.sort_by ?? [])]
                  next[i] = { ...s, order: v }
                  patchCfg({ sort_by: next })
                }}
                optionLabels={{ asc: '升序', desc: '降序' }}
              />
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

/* ---------- 窗口函数节点（Run 16 E2） ---------- */

const WINDOW_FUNCTIONS = ['row_number', 'rank', 'dense_rank', 'lag', 'lead']
const WINDOW_FUNC_LABELS: Record<string, string> = {
  row_number: '编号 row_number（1,2,3…）',
  rank: '排名 rank（并列跳号）',
  dense_rank: '排名 dense_rank（并列不跳号）',
  lag: '前一行 lag（环比昨日）',
  lead: '后一行 lead',
}

interface WindowOrderRow {
  field: string
  direction: string
}

/** 上游字段选择器：有试运行 schema 时用下拉，否则退回手输 */
function FieldPicker({
  label,
  value,
  onChange,
  options,
  placeholder,
  hint,
}: {
  label: string
  value: string
  onChange: (v: string) => void
  options: string[]
  placeholder?: string
  hint?: string
}) {
  if (options.length > 0) {
    return (
      <SelectField
        label={label}
        value={value}
        options={['', ...options]}
        onChange={(v) => onChange(String(v))}
        placeholder={placeholder ?? '选择字段…'}
        mono
      />
    )
  }
  return <Input label={label} value={value} onChange={onChange} mono placeholder={placeholder} hint={hint} />
}

function WindowEditor({
  cfg,
  patchCfg,
  upstreamFields,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  upstreamFields: string[]
}) {
  const fn = cfg.function ?? 'row_number'
  const isLagLead = fn === 'lag' || fn === 'lead'
  const orderBy: WindowOrderRow[] = cfg.order_by ?? []
  const updateOrder = (i: number, patch: Partial<WindowOrderRow>) => {
    const next = orderBy.map((s, idx) => (idx === i ? { ...s, ...patch } : s))
    patchCfg({ order_by: next })
  }
  return (
    <>
      <SelectField
        label="函数"
        value={fn}
        options={WINDOW_FUNCTIONS}
        optionLabels={WINDOW_FUNC_LABELS}
        onChange={(v) => patchCfg({ function: v })}
      />

      {upstreamFields.length > 0 ? (
        <Field label="分区字段（可多选，空 = 全表一个分区）">
          <MultiSelect
            value={cfg.partition_by ?? []}
            options={upstreamFields}
            onChange={(v) => patchCfg({ partition_by: v.map(String) })}
            placeholder="选择分区字段…"
          />
        </Field>
      ) : (
        <Input
          label="分区字段（逗号分隔，空 = 全表一个分区）"
          value={(cfg.partition_by ?? []).join(',')}
          onChange={(v) => patchCfg({ partition_by: v.split(',').map((s: string) => s.trim()).filter(Boolean) })}
          mono
          hint="先试运行一次，即可从上游输出字段中直接点选。"
        />
      )}

      <div className="space-y-2">
        <span className="label">排序字段（分区内按此排序，可多行）</span>
        {orderBy.map((s, i) => (
          <div key={i} className="flex items-center gap-1.5">
            <FieldPicker
              label=""
              value={s.field}
              onChange={(v) => updateOrder(i, { field: v })}
              options={upstreamFields}
              placeholder="字段名"
            />
            <Select
              value={s.direction}
              options={['asc', 'desc']}
              onChange={(v) => updateOrder(i, { direction: String(v) })}
              optionLabels={{ asc: '升序', desc: '降序' }}
            />
            <button
              onClick={() => patchCfg({ order_by: orderBy.filter((_: any, idx: number) => idx !== i) })}
              className="btn btn-danger px-2 py-1 text-[11px]"
            >
              删
            </button>
          </div>
        ))}
        <button
          onClick={() => patchCfg({ order_by: [...orderBy, { field: '', direction: 'asc' }] })}
          className="btn w-full justify-center text-[11px]"
        >
          + 添加排序字段
        </button>
        <div className="hint">空值恒排最后（升降序一致）；多字段按顺序生效。</div>
      </div>

      <Input label="输出列名 alias（必填）" value={cfg.alias} onChange={(v) => patchCfg({ alias: v })} mono placeholder="如 rank_no / prev_sales" />

      {isLagLead && (
        <>
          <FieldPicker
            label="取值字段（空 = 第一个排序字段）"
            value={cfg.field ?? ''}
            onChange={(v) => patchCfg({ field: v })}
            options={upstreamFields}
            placeholder="要取前/后行值的字段"
          />
          <div className="grid grid-cols-2 gap-2">
            <Input label="偏移 offset" value={cfg.offset ?? 1} onChange={(v) => patchCfg({ offset: Number(v) || 1 })} type="number" hint="往前/后数几行（≥1）" />
            <Input label="缺省 default" value={cfg.default ?? ''} onChange={(v) => patchCfg({ default: v })} placeholder="null" hint="越界时填充的值（默认 null）" />
          </div>
        </>
      )}
      <div className="rounded-md border border-[#f97316]/30 bg-[#f97316]/10 px-3 py-2 text-[11px] leading-relaxed text-[#fdba74]">
        典型用法：分组 TopN = row_number 分区排序后接「数据转换 · 分页」；环比 = lag 按日期排序取上一行销量。
      </div>
    </>
  )
}

/* ---------- 集合运算节点 ---------- */

const UNION_OPTIONS = ['union', 'intersect', 'except']
const UNION_LABELS: Record<string, string> = {
  union: '并集 union（全部合并）',
  intersect: '交集 intersect（只在所有输入中出现）',
  except: '差集 except（只保留第一路输入独有）',
}

function UnionEditor({ cfg, patchCfg }: { cfg: Record<string, any>; patchCfg: (p: Record<string, any>) => void }) {
  return (
    <>
      <SelectField
        label="运算方式"
        value={cfg.operation ?? 'union'}
        options={UNION_OPTIONS}
        optionLabels={UNION_LABELS}
        onChange={(v) => patchCfg({ operation: v })}
      />
      <div className="rounded-md border border-[#14b8a6]/30 bg-[#14b8a6]/10 px-3 py-2 text-[11px] leading-relaxed text-[#5eead4]">
        可接入多条入边（数据流合并）。union 不去重，需要去重请在后接「数据转换 · 去重」。
      </div>
    </>
  )
}

/* ---------- HTTP 请求节点 ---------- */

const HTTP_METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']

function HttpSourceEditor({ cfg, patchCfg }: { cfg: Record<string, any>; patchCfg: (p: Record<string, any>) => void }) {
  const withBody = ['POST', 'PUT', 'PATCH'].includes(cfg.method ?? 'GET')
  return (
    <>
      <SelectField
        label="请求方法"
        value={cfg.method ?? 'GET'}
        options={HTTP_METHODS}
        onChange={(v) => patchCfg({ method: v })}
        mono
      />
      <Input
        label="请求地址"
        value={cfg.url}
        onChange={(v) => patchCfg({ url: v })}
        mono
        placeholder="https://api.example.com/items?kw={{kw}}"
        hint={'支持 {{参数名}} 模板；非 ASCII 字符（如中文）自动编码。'}
      />
      {withBody && (
        <TextArea
          label="请求体（JSON 字符串模板）"
          value={cfg.body}
          onChange={(v) => patchCfg({ body: v })}
          rows={5}
          placeholder='{ "query": "{{kw}}", "page": "{{page}}" }'
          hint="POST/PUT/PATCH 时发送；未填写则不发送 body。"
        />
      )}
      <JsonArea
        label="请求头（可选）"
        value={cfg.headers ?? {}}
        onChange={(v) => patchCfg({ headers: v })}
        rows={4}
        placeholder='{ "Authorization": "Bearer {{token}}" }'
        hint="键值均可使用 {{参数名}} 模板。"
      />
      <JsonArea
        label="参数映射（可选）"
        value={cfg.params ?? {}}
        onChange={(v) => patchCfg({ params: v })}
        rows={4}
        placeholder='{ "kw": "input.kw" }'
        hint='键 = 模板参数名，值 = 请求字段（"input.xxx"）或常量。留空则同名匹配请求字段。'
      />
      <Input
        label="响应提取路径（可选）"
        value={cfg.data_path}
        onChange={(v) => patchCfg({ data_path: v })}
        mono
        placeholder="data.items"
        hint="按点分路径从响应中提取数组/对象，如 data.items；留空用响应整体。"
      />
      <Input
        label="超时（秒）"
        value={cfg.timeout ?? 10}
        onChange={(v) => patchCfg({ timeout: Number(v) || 10 })}
        type="number"
        hint="响应解析：JSON 数组 → 多行；JSON 对象 → 单行。"
      />
    </>
  )
}

/* ---------- CSV 数据节点 ---------- */

const CSV_DELIMITERS = [
  { v: ',', label: '逗号 ,' },
  { v: '\t', label: 'Tab（制表符）' },
  { v: ';', label: '分号 ;' },
  { v: '|', label: '竖线 |' },
]

function CsvSourceEditor({ cfg, patchCfg }: { cfg: Record<string, any>; patchCfg: (p: Record<string, any>) => void }) {
  const fillSample = () =>
    patchCfg({
      csv_text:
        'city,sales,quarter\nbeijing,1200,Q1\nshanghai,1800,Q1\nbeijing,1400,Q2\nshanghai,2100,Q2\n',
    })
  return (
    <>
      <TextArea
        label="CSV 文本（粘贴即用）"
        value={cfg.csv_text ?? ''}
        onChange={(v) => patchCfg({ csv_text: v })}
        rows={12}
        placeholder={'city,sales\nbeijing,1200\nshanghai,1800'}
        hint="首行作为列名（可关闭）；空单元格转为 null；数字自动识别为数值。"
      />
      <div className="flex items-center justify-between">
        <SelectField
          label="分隔符"
          value={cfg.delimiter ?? ','}
          options={CSV_DELIMITERS.map((d) => d.v)}
          optionLabels={Object.fromEntries(CSV_DELIMITERS.map((d) => [d.v, d.label]))}
          onChange={(v) => patchCfg({ delimiter: v })}
        />
        <label className="flex cursor-pointer items-center gap-2 text-xs text-[#a1a1aa]">
          <Toggle checked={!!cfg.has_header} onChange={(v) => patchCfg({ has_header: v })} />
          首行为列名
        </label>
      </div>
      <button onClick={fillSample} className="btn w-full justify-center !text-[11px]">
        填入示例数据
      </button>
    </>
  )
}

/* ---------- Excel/CSV 文件数据节点（Run 13） ---------- */

function ExcelSourceEditor({ cfg, patchCfg }: { cfg: Record<string, any>; patchCfg: (p: Record<string, any>) => void }) {
  const fileRef = useRef<HTMLInputElement>(null)
  const [uploading, setUploading] = useState(false)
  const [uploadErr, setUploadErr] = useState('')
  const [preview, setPreview] = useState<{ schema: { name: string; type: string }[]; records: any[]; total: number } | null>(null)
  const [previewErr, setPreviewErr] = useState('')

  const fileId = cfg.file_id ?? null
  const sheet = cfg.sheet ?? ''

  const doUpload = async (f: File) => {
    setUploading(true)
    setUploadErr('')
    try {
      const r = await filesApi.upload(f)
      patchCfg({
        file_id: r.id,
        filename: r.filename,
        sheet_names: r.sheet_names ?? [],
        sheet: r.sheet_names?.length ? r.sheet_names[0] : '',
      })
      loadPreview(r.id, r.sheet_names?.length ? r.sheet_names[0] : '')
    } catch (err: any) {
      setUploadErr(err.message || '上传失败')
    } finally {
      setUploading(false)
    }
  }

  const loadPreview = async (fid: number, sh: string) => {
    setPreviewErr('')
    setPreview(null)
    try {
      setPreview(await filesApi.preview(fid, sh, cfg.has_header ?? true))
    } catch (err: any) {
      setPreviewErr(err.message || '预览失败')
    }
  }

  const switchSheet = (sh: string) => {
    patchCfg({ sheet: sh })
    if (fileId) loadPreview(fileId, sh)
  }

  return (
    <>
      <Field label="Excel / CSV 文件">
        <input
          ref={fileRef}
          type="file"
          accept=".xlsx,.xlsm,.csv"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) doUpload(f)
            if (fileRef.current) fileRef.current.value = ''
          }}
        />
        <div className="flex gap-1.5">
          <button onClick={() => fileRef.current?.click()} disabled={uploading} className="btn flex-1 justify-center !text-[11px]">
            {uploading ? '上传中…' : cfg.filename ? '更换文件' : '上传文件'}
          </button>
          {fileId && (
            <button
              onClick={() => {
                patchCfg({ file_id: null, filename: '', sheet: '' })
                setPreview(null)
              }}
              className="btn btn-ghost !text-[11px]"
              title="移除已选文件"
            >
              移除
            </button>
          )}
        </div>
        {uploadErr && <div className="mt-1 text-[11px] text-[#fca5a5]">{uploadErr}</div>}
        {cfg.filename && (
          <div className="mt-1.5 truncate font-mono text-[11px] text-[#86efac]" title={`文件 #${fileId}`}>
            {cfg.filename}
          </div>
        )}
        <div className="mt-1 hint">支持 .xlsx / .xlsm / .csv，上限 10MB；上传后即校验可解析。</div>
      </Field>

      {fileId && (
        <>
          <SelectField
            label="工作表（sheet）"
            value={sheet}
            options={cfg.sheet_names ?? []}
            onChange={switchSheet}
            placeholder="第一个 sheet"
          />
          <label className="flex cursor-pointer items-center gap-2 text-xs text-[#a1a1aa]">
            <Toggle checked={!!cfg.has_header} onChange={(v) => patchCfg({ has_header: v })} />
            首行为列名
          </label>
          {preview && (
            <div>
              <span className="label">前 {preview.records.length} 行预览（共 {preview.total} 行）</span>
              <div className="overflow-x-auto rounded-md border border-[#333338]">
                <table className="tbl !text-[10px]">
                  <thead>
                    <tr>
                      {preview.schema.map((c) => (
                        <th key={c.name}>{c.name}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {preview.records.map((r, i) => (
                      <tr key={i}>
                        {preview.schema.map((c) => (
                          <td key={c.name} className="max-w-[90px] truncate font-mono">
                            {r[c.name] === null || r[c.name] === undefined ? '' : String(r[c.name])}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
          {previewErr && <div className="text-[11px] text-[#fca5a5]">{previewErr}</div>}
        </>
      )}
    </>
  )
}

/* ---------- 常量数据节点 ---------- */

function ConstantEditor({ cfg, patchCfg }: { cfg: Record<string, any>; patchCfg: (p: Record<string, any>) => void }) {
  const fields: string[] = cfg.fields ?? []
  const rows: Record<string, any>[] = cfg.rows ?? []
  const [jsonDraft, setJsonDraft] = useState('')
  const [importErr, setImportErr] = useState('')

  const updateFields = (v: string) =>
    patchCfg({ fields: v.split(',').map((s: string) => s.trim()).filter(Boolean) })

  const updateRow = (i: number, key: string, value: string) => {
    const next = rows.map((r, idx) => {
      if (idx !== i) return r
      const nr = { ...r }
      if (value === '') delete nr[key]
      else nr[key] = value
      return nr
    })
    patchCfg({ rows: next })
  }
  const removeRow = (i: number) => patchCfg({ rows: rows.filter((_, idx) => idx !== i) })
  const addRow = () => {
    const row: Record<string, any> = {}
    for (const f of fields) row[f] = ''
    patchCfg({ rows: [...rows, row] })
  }

  return (
    <>
      <Input
        label="字段（逗号分隔）"
        value={fields.join(',')}
        onChange={updateFields}
        mono
        placeholder="id, name, qty"
        hint="先定义字段，再添加行；字段变更后按新字段补空值。"
      />
      <div className="rounded-md border border-[#333338] bg-[#232327] p-2.5">
        <div className="label !mb-1.5">粘贴 JSON 批量导入</div>
        <textarea
          className="input min-h-[72px] resize-y font-mono text-xs"
          placeholder='[{"id": 1, "name": "苹果", "qty": 5}]'
          value={jsonDraft}
          onChange={(e) => setJsonDraft(e.target.value)}
        />
        {importErr && <div className="mt-1 text-[11px] text-[#f87171]">{importErr}</div>}
        <button
          onClick={() => {
            try {
              const data = JSON.parse(jsonDraft)
              if (!Array.isArray(data) || data.some((r) => typeof r !== 'object' || r === null || Array.isArray(r))) {
                setImportErr('请输入对象数组，如 [{"id": 1, "name": "a"}]')
                return
              }
              const next = data as Record<string, any>[]
              const flds = Array.from(new Set(next.flatMap((r) => Object.keys(r))))
              const norm = next.map((r) => {
                const nr: Record<string, any> = {}
                for (const f of flds) nr[f] = r[f] ?? ''
                return nr
              })
              patchCfg({ rows: norm, fields: flds })
              setImportErr('')
              setJsonDraft('')
            } catch {
              setImportErr('JSON 解析失败，请检查格式')
            }
          }}
          className="btn mt-1.5 w-full justify-center !text-[11px]"
        >
          导入并替换数据行
        </button>
      </div>
      <div>
        <div className="mb-1.5 flex items-center justify-between">
          <span className="label !mb-0">数据行</span>
          <button onClick={addRow} className="btn px-2 py-1 text-[11px]">
            + 添加行
          </button>
        </div>
        {rows.length === 0 && <div className="hint">暂无数据行。常用于：手工字典表、固定档位、阈值列表等，供 join/union 使用。</div>}
        <div className="space-y-1.5">
          {rows.map((r, i) => (
            <div key={i} className="rounded-md border border-[#333338] bg-[#232327] p-2">
              <div className="flex flex-wrap items-center gap-1.5">
                {fields.map((f) => (
                  <input
                    key={f}
                    className="input w-24 font-mono text-xs"
                    placeholder={f}
                    value={r[f] ?? ''}
                    onChange={(e) => updateRow(i, f, e.target.value)}
                  />
                ))}
                <button onClick={() => removeRow(i)} className="btn btn-danger px-2 py-1 text-[11px]" title="删除行">
                  删除
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>
    </>
  )
}

/* ---------- 图表节点（B2）：类型切换 / 字段选择（上游 schema 提示）/ 聚合方式 / 多系列 ---------- */

const CHART_TYPES = ['bar', 'line', 'pie']
const CHART_TYPE_LABELS: Record<string, string> = {
  bar: '柱状图 bar',
  line: '折线图 line',
  pie: '饼图 pie',
}
const AGG_OPTIONS = ['sum', 'avg', 'count', 'min', 'max']
const AGG_LABELS: Record<string, string> = {
  sum: '求和 sum',
  avg: '平均 avg',
  count: '计数 count（非空行数）',
  min: '最小 min',
  max: '最大 max',
}

/** 静态收集上游节点的输出字段（沿入边 + join 左/右表引用），作为图表字段的下拉提示。
 * 无法静态推断的来源（如 SQL 列）仍可手动输入。 */
function collectUpstreamFields(nodes: Node[], edges: Edge[], nodeId: string): string[] {
  const byId = new Map(nodes.map((n) => [n.id, n]))
  const seen = new Set<string>()
  const fields: string[] = []
  const push = (f: string) => {
    if (f && !fields.includes(f)) fields.push(f)
  }
  const visit = (id: string) => {
    if (seen.has(id)) return
    seen.add(id)
    const n = byId.get(id)
    if (!n) return
    const d = n.data as RFNodeData | undefined
    const cfg = d?.config || {}
    switch (d?.nodeType) {
      case 'constant':
        for (const f of cfg.fields ?? []) push(f)
        break
      case 'transform': {
        const op = cfg.operation
        if (op === 'map') for (const f of cfg.fields ?? []) push(f.as_ || f.field)
        else if (op === 'aggregate') {
          for (const g of cfg.group_by ?? []) push(g)
          for (const a of cfg.aggregations ?? []) push(a.as_ || `${a.func}_${a.field}`)
        } else if (op === 'compute') {
          for (const e of cfg.expressions ?? []) push(e.as_)
        } else if (op === 'dedup') {
          for (const f of cfg.dedup_on ?? []) push(f)
        } else if (op === 'sort') {
          for (const s of cfg.sort_by ?? []) push(s.field)
        } else if (op === 'filter') {
          for (const r of cfg.rules ?? []) if (r.field) push(r.field)
        }
        break
      }
      case 'script':
        for (const e of cfg.expressions ?? []) push(e.as_)
        break
      case 'output':
        for (const f of cfg.fields ?? []) push(f.as_ || f.field)
        break
      case 'start':
        for (const p of cfg.params ?? []) push(p.name)
        break
      case 'join':
        visit(cfg.left_node)
        visit(cfg.right_node)
        break
      default:
        break
    }
    for (const e of edges) if (e.target === id) visit(e.source)
  }
  visit(nodeId)
  return fields
}

/** 上游字段提示条：点击填充当前输入框 */
function FieldHints({ hints, onPick, empty }: { hints: string[]; onPick: (f: string) => void; empty: string }) {
  if (!hints.length) return <div className="hint">{empty}</div>
  return (
    <div className="flex flex-wrap gap-1">
      {hints.map((f) => (
        <button
          key={f}
          type="button"
          onClick={() => onPick(f)}
          className="rounded border border-[#333338] bg-[#232327] px-1.5 py-0.5 font-mono text-[10px] text-[#93c5fd] transition-colors hover:border-[#3b82f6]/50 hover:bg-[#3b82f6]/10"
          title="来自上游节点的输出字段，点击填入"
        >
          {f}
        </button>
      ))}
    </div>
  )
}

function ChartEditor({
  cfg,
  patchCfg,
  nodes,
  edges,
  nodeId,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  nodes: Node[]
  edges: Edge[]
  nodeId: string
}) {
  const hints = useMemo(() => collectUpstreamFields(nodes, edges, nodeId), [nodes, edges, nodeId])
  const series: { field: string; as?: string; label?: string }[] = cfg.series ?? []
  const chartType = cfg.chart_type ?? 'bar'

  const updateSeries = (i: number, patch: Partial<{ field: string; as: string; label: string }>) => {
    const next = series.map((s, idx) => (idx === i ? { ...s, ...patch } : s))
    patchCfg({ series: next })
  }
  const removeSeries = (i: number) => patchCfg({ series: series.filter((_, idx) => idx !== i) })
  const addSeries = (field = '') => patchCfg({ series: [...series, { field, label: '' }] })

  return (
    <>
      <SelectField label="图表类型" value={chartType} options={CHART_TYPES} optionLabels={CHART_TYPE_LABELS} onChange={(v) => patchCfg({ chart_type: v })} />
      <SelectField label="聚合方式（引擎侧聚合）" value={cfg.aggregate ?? 'sum'} options={AGG_OPTIONS} optionLabels={AGG_LABELS} onChange={(v) => patchCfg({ aggregate: v })} />

      <Input
        label="X 轴字段（分组）"
        value={cfg.x_field}
        onChange={(v) => patchCfg({ x_field: v })}
        mono
        placeholder="region / 城市"
        hint="按该字段分组聚合；饼图按它分扇区。"
      />
      <FieldHints hints={hints} onPick={(f) => patchCfg({ x_field: f })} empty="暂无可推断的上游字段，可手动输入（如 SQL 列名）。" />

      <div>
        <div className="mb-1.5 flex items-center justify-between">
          <span className="label !mb-0">系列字段（数值）</span>
          <button onClick={() => addSeries()} className="btn px-2 py-1 text-[11px]">
            + 添加系列
          </button>
        </div>
        {chartType === 'pie' && <div className="mb-1.5 hint">饼图只用第一个系列。</div>}
        {series.length === 0 && <div className="hint">至少一个数值字段，如 amount / 销售额。</div>}
        <div className="space-y-1.5">
          {series.map((s, i) => (
            <div key={i} className="rounded-md border border-[#333338] bg-[#232327] p-2">
              <div className="flex items-center gap-1.5">
                <input
                  className="input min-w-0 flex-1 font-mono text-xs"
                  placeholder="数值字段"
                  value={s.field ?? ''}
                  onChange={(e) => updateSeries(i, { field: e.target.value })}
                />
                <button onClick={() => removeSeries(i)} className="btn btn-danger px-2 py-1 text-[11px]" title="删除系列">
                  删
                </button>
              </div>
              <input
                className="input mt-1.5 w-full text-xs"
                placeholder="图例名（可选，默认字段名）"
                value={s.label ?? ''}
                onChange={(e) => updateSeries(i, { label: e.target.value })}
              />
            </div>
          ))}
        </div>
        <div className="mt-1.5">
          <FieldHints hints={hints} onPick={(f) => addSeries(f)} empty="" />
          {hints.length > 0 && <div className="mt-0.5 hint">点击上方字段可直接添加为系列。</div>}
        </div>
      </div>
      <div className="rounded-md border border-[#f472b6]/30 bg-[#f472b6]/10 px-3 py-2 text-[11px] leading-relaxed text-[#f9a8d4]">
        聚合在引擎侧完成：试运行 / 发布后 ?format=chart 返回的就是图表配置 JSON，前端可直接渲染。
      </div>
    </>
  )
}

/* ---------- 数据校验节点（E1） ---------- */

const VALIDATE_RULE_TYPES = ['not_null', 'type', 'range', 'enum', 'regex']
const VALIDATE_RULE_LABELS: Record<string, string> = {
  not_null: '非空 not_null',
  type: '类型 type',
  range: '范围 range',
  enum: '枚举 enum',
  regex: '正则 regex',
}
const VALIDATE_EXPECT_TYPES = ['integer', 'float', 'string', 'boolean']
const VALIDATE_EXPECT_LABELS: Record<string, string> = {
  integer: '整数 integer',
  float: '数字 float（含整数）',
  string: '字符串 string',
  boolean: '布尔 boolean',
}

function ValidateEditor({
  cfg,
  patchCfg,
  upstreamFields,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  upstreamFields: string[]
}) {
  const rules: any[] = cfg.rules ?? []
  const mode = cfg.mode ?? 'report'

  const update = (i: number, patch: Record<string, any>) => {
    const next = rules.map((r, idx) => (idx === i ? { ...r, ...patch } : r))
    patchCfg({ rules: next })
  }
  const remove = (i: number) => patchCfg({ rules: rules.filter((_, idx) => idx !== i) })
  const add = () => patchCfg({ rules: [...rules, { field: '', type: 'not_null', params: {}, msg: '' }] })

  return (
    <>
      <Field label="输出模式">
        <div className="flex gap-1.5">
          {(
            [
              ['report', '校验报告'],
              ['rows', '异常行'],
            ] as const
          ).map(([v, label]) => (
            <button
              key={v}
              onClick={() => patchCfg({ mode: v })}
              className={`btn flex-1 justify-center ${mode === v ? 'btn-primary' : ''}`}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="mt-1 hint">报告 = 每规则一行统计（通过/失败数）；异常行 = 只输出未通过的数据（追加 _errors 列）。</div>
      </Field>

      <div className="flex items-center justify-between">
        <span className="label !mb-0">校验规则</span>
        <button onClick={add} className="btn px-2 py-1 text-[11px]">
          + 添加规则
        </button>
      </div>
      {rules.length === 0 && <div className="hint">添加规则后试运行：不满足规则的记录会被统计 / 标记。</div>}
      {rules.map((r, i) => (
        <div key={i} className="space-y-1.5 rounded-md border border-[#333338] bg-[#232327] p-2.5">
          <div className="flex items-center gap-1.5">
            <span className="shrink-0 text-[10px] text-[#6f6f78]">#{i + 1}</span>
            <RuleFieldPicker value={r.field ?? ''} upstreamFields={upstreamFields} onChange={(v) => update(i, { field: v })} />
            <button onClick={() => remove(i)} className="btn btn-danger shrink-0 px-2 py-1 text-[11px]" title="删除规则">
              删
            </button>
          </div>
          <Select
            value={r.type}
            options={VALIDATE_RULE_TYPES}
            optionLabels={VALIDATE_RULE_LABELS}
            onChange={(v) => update(i, { type: v, params: v === 'not_null' ? {} : r.params ?? {} })}
            placeholder="规则类型"
          />
          <RuleParams rule={r} update={update} index={i} />
          <input
            className="input text-xs"
            placeholder="失败提示（可选，默认自动生成）"
            value={r.msg ?? ''}
            onChange={(e) => update(i, { msg: e.target.value })}
          />
        </div>
      ))}
    </>
  )
}

/* 字段选择：有上游 schema 时下拉（可切自定义），无 schema 时自由输入 */
function RuleFieldPicker({
  value,
  upstreamFields,
  onChange,
}: {
  value: string
  upstreamFields: string[]
  onChange: (v: string) => void
}) {
  const [free, setFree] = useState(upstreamFields.length === 0 || !upstreamFields.includes(value))

  // 上游字段列表变化（如试运行后拿到真实 schema）：当前值不在列表里则保持自由输入，不打断编辑
  useEffect(() => {
    if (upstreamFields.length === 0 || !upstreamFields.includes(value)) setFree(true)
  }, [upstreamFields, value])

  if (!free && upstreamFields.length > 0) {
    return (
      <Select
        value={value}
        options={[...upstreamFields, '__free__']}
        optionLabels={{ __free__: '自定义字段…' }}
        onChange={(v) => {
          if (v === '__free__') {
            setFree(true)
            onChange('')
          } else {
            onChange(v)
          }
        }}
        mono
        placeholder="选择字段"
      />
    )
  }
  return <input className="input min-w-0 flex-1 font-mono text-xs" placeholder="字段名（自由输入）" value={value ?? ''} onChange={(e) => onChange(e.target.value)} />
}

/* 规则参数区：随规则类型切换 */
function RuleParams({
  rule,
  update,
  index,
}: {
  rule: any
  update: (i: number, p: Record<string, any>) => void
  index: number
}) {
  const params: Record<string, any> = rule.params ?? {}
  const setParams = (p: Record<string, any>) => update(index, { params: { ...params, ...p } })

  if (rule.type === 'type') {
    return (
      <Select
        value={params.expect ?? ''}
        options={['', ...VALIDATE_EXPECT_TYPES]}
        optionLabels={VALIDATE_EXPECT_LABELS}
        onChange={(v) => setParams({ expect: v === '' ? undefined : v })}
        mono
        placeholder="期望类型"
      />
    )
  }
  if (rule.type === 'range') {
    return (
      <div className="grid grid-cols-2 gap-1.5">
        <input
          className="input font-mono text-xs"
          placeholder="最小值（可空）"
          type="number"
          value={params.min ?? ''}
          onChange={(e) => setParams({ min: e.target.value === '' ? undefined : Number(e.target.value) })}
        />
        <input
          className="input font-mono text-xs"
          placeholder="最大值（可空）"
          type="number"
          value={params.max ?? ''}
          onChange={(e) => setParams({ max: e.target.value === '' ? undefined : Number(e.target.value) })}
        />
      </div>
    )
  }
  if (rule.type === 'enum') {
    return (
      <input
        className="input font-mono text-xs"
        placeholder="允许值（逗号分隔），如 PAID, REFUNDED"
        value={(params.values ?? []).join(',')}
        onChange={(e) => setParams({ values: e.target.value.split(',').map((s: string) => s.trim()).filter(Boolean) })}
      />
    )
  }
  if (rule.type === 'regex') {
    return (
      <input
        className="input font-mono text-xs"
        placeholder="正则，如 ^[A-Z]{2}-\d+$"
        value={params.pattern ?? ''}
        onChange={(e) => setParams({ pattern: e.target.value })}
      />
    )
  }
  return null // not_null 无参数
}
