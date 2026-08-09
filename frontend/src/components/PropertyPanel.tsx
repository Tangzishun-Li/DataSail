import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { Edge, Node } from '@xyflow/react'
import { dataSourceApi, filesApi } from '../api/client'
import { NODE_META } from '../types'
import type { StartParam } from '../types'
import type { RFNodeData } from '../lib/dsl'
import { Select, Toggle } from './ui'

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
  /** C6：最近一次试运行结果缓存的各节点 schema（node_id → 字段列表），供 transform 字段选择器取上游字段 */
  schemasByNode?: Record<string, { name: string; type: string }[]>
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

function SelectField({
  label,
  value,
  options,
  onChange,
  optionLabels,
  mono,
  placeholder,
}: {
  label: string
  value: any
  options: (string | number)[]
  onChange: (v: any) => void
  optionLabels?: Record<string, string>
  mono?: boolean
  placeholder?: string
}) {
  return (
    <Field label={label}>
      <Select
        value={value}
        options={options}
        onChange={onChange}
        optionLabels={optionLabels}
        mono={mono}
        placeholder={placeholder}
      />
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

/* ---------- C6：表达式辅助 ---------- */

/** 内置函数清单：与 backend/app/engine/nodes.py _SAFE_BUILTINS 一一对应（以代码为准） */
const EXPR_FUNCTIONS: { name: string; desc: string }[] = [
  { name: 'int', desc: '转整数' },
  { name: 'float', desc: '转浮点数' },
  { name: 'str', desc: '转字符串' },
  { name: 'bool', desc: '转布尔' },
  { name: 'len', desc: '取长度' },
  { name: 'abs', desc: '绝对值' },
  { name: 'round', desc: '四舍五入' },
  { name: 'min', desc: '最小值' },
  { name: 'max', desc: '最大值' },
  { name: 'sum', desc: '求和' },
  { name: 'lower', desc: '转小写' },
  { name: 'upper', desc: '转大写' },
  { name: 'strip', desc: '去首尾空白' },
  { name: 'now', desc: '当前时间 ISO' },
]

/** 未取得上游 schema 时的静态常见字段兜底字典 */
const COMMON_EXPR_FIELDS = [
  'id', 'name', 'title', 'status', 'type', 'category', 'price', 'qty', 'quantity',
  'amount', 'total', 'count', 'date', 'created_at', 'updated_at', 'remark',
  'description', 'note', 'city', 'region', 'phone', 'email', 'user_id', 'order_id',
]

/* 容错 JSON 编辑器：输入过程中不报错，仅保留合法值 */
function JsonArea({
  label,
  value,
  onChange,
  rows,
  placeholder,
  hint,
  expr,
}: {
  label: string
  value: any
  onChange: (v: any) => void
  rows?: number
  placeholder?: string
  hint?: string
  /** C6：传入后渲染字段/函数芯片条，并在输入 {{ 时弹出字段候选下拉（键盘 ↑↓/回车/esc） */
  expr?: { fields: string[]; functions: { name: string; desc: string }[] }
}) {
  const [text, setText] = useState('')
  const [invalid, setInvalid] = useState(false)
  const taRef = useRef<HTMLTextAreaElement>(null)
  // {{ 触发状态：start = {{ 起点，query = 已输入的部分字段名
  const [trigger, setTrigger] = useState<{ start: number; query: string } | null>(null)
  const [anchor, setAnchor] = useState<{ top: number; left: number; width: number } | null>(null)
  const [sel, setSel] = useState(0)
  // esc 关闭后抑制重开：记录被抑制时的「光标位置:光标前文本」签名，文本不变不再弹出（keyup 会重新触发检测）
  const suppressSigRef = useRef<string | null>(null)

  useEffect(() => {
    setText(JSON.stringify(value ?? (Array.isArray(value) ? [] : {}), null, 2))
    setInvalid(false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(value)])

  // 候选字段：上游 schema 优先，无 schema 时静态字典兜底
  const candidates = useMemo(() => {
    const all = expr && expr.fields.length ? expr.fields : COMMON_EXPR_FIELDS
    if (!trigger) return []
    const q = trigger.query.toLowerCase()
    if (!q) return all.slice(0, 50)
    const starts = all.filter((f) => f.toLowerCase().startsWith(q))
    const contains = all.filter((f) => !starts.includes(f) && f.toLowerCase().includes(q))
    return [...starts, ...contains].slice(0, 50)
  }, [trigger, expr])

  // 弹窗打开期间任意滚动即关闭（fixed 定位避免被面板滚动容器裁剪，滚动后位置会漂移）
  useEffect(() => {
    if (!trigger) return
    const close = () => setTrigger(null)
    window.addEventListener('scroll', close, true)
    return () => window.removeEventListener('scroll', close, true)
  }, [trigger])

  // 候选变化时高亮回到第一项（只看值变化，避免每次 keyup 重建 trigger 对象把键盘导航重置掉）
  useEffect(() => {
    setSel(0)
  }, [trigger?.start, trigger?.query])

  // 唯一入口：既更新本地文本，也走原 JSON 校验 → 合法则上抛，非法仅标红
  const commit = (next: string) => {
    setText(next)
    try {
      const parsed = JSON.parse(next)
      setInvalid(false)
      onChange(parsed)
    } catch {
      setInvalid(true)
    }
  }

  // 提交后父级会按 JSON.stringify 重排文本，光标用插入片段重新定位
  const restoreCursor = (snippet: string, offset: number) => {
    requestAnimationFrame(() => {
      const ta = taRef.current
      if (!ta) return
      ta.focus()
      const idx = ta.value.indexOf(snippet)
      const pos = idx >= 0 ? idx + offset : ta.value.length
      ta.setSelectionRange(pos, pos)
      refreshTrigger(ta)
    })
  }

  // 检测光标前是否有未闭合的 {{：有则开候选下拉，无则关闭（esc 抑制期内不重开）
  const refreshTrigger = (ta: HTMLTextAreaElement) => {
    const before = ta.value.slice(0, ta.selectionStart)
    const m = before.match(/\{\{([a-zA-Z0-9_]*)$/)
    if (m) {
      const sig = `${ta.selectionStart}:${before}`
      if (suppressSigRef.current === sig) {
        setTrigger(null)
        return
      }
      setTrigger({ start: ta.selectionStart - m[0].length, query: m[1] })
      const r = ta.getBoundingClientRect()
      setAnchor({ top: r.bottom + 4, left: r.left, width: Math.max(r.width, 260) })
    } else {
      suppressSigRef.current = null
      setTrigger(null)
    }
  }

  const insertAtCursor = (snippet: string, cursorOffset?: number) => {
    const ta = taRef.current
    if (!ta) return
    const start = ta.selectionStart
    const end = ta.selectionEnd
    commit(text.slice(0, start) + snippet + text.slice(end))
    restoreCursor(snippet, cursorOffset ?? snippet.length)
  }

  const pickCandidate = (name: string) => {
    const ta = taRef.current
    if (!ta || !trigger) return
    const snippet = `{{${name}}}`
    setTrigger(null)
    commit(text.slice(0, trigger.start) + snippet + text.slice(ta.selectionStart))
    restoreCursor(snippet, snippet.length)
  }

  return (
    <Field label={label} hint={hint}>
      {expr && (
        <div className="mb-1.5 space-y-1">
          <div className="flex flex-wrap items-center gap-1">
            <span className="shrink-0 text-[10px] text-[#6f6f78]">字段</span>
            {expr.fields.length ? (
              expr.fields.slice(0, 24).map((f) => (
                <button
                  key={f}
                  type="button"
                  className="expr-chip expr-chip-field rounded border border-[#333338] bg-[#232327] px-1.5 py-px font-mono text-[10px] text-[#93c5fd] transition-colors hover:border-[#3b82f6]/60 hover:text-[#bfdbfe] active:bg-[#2b2b30]"
                  title={`在光标处插入 {{${f}}}`}
                  onClick={() => insertAtCursor(`{{${f}}}`)}
                >
                  {f}
                </button>
              ))
            ) : (
              <span className="text-[10px] leading-relaxed text-[#f59e0b]/80" title="先试运行本流程，即可从上游节点结果中取到真实字段">
                未取得上游字段（当前为常用字段兜底）
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-1">
            <span className="shrink-0 text-[10px] text-[#6f6f78]">函数</span>
            {expr.functions.map((fn) => (
              <button
                key={fn.name}
                type="button"
                className="expr-chip expr-chip-fn rounded border border-[#333338] bg-[#232327] px-1.5 py-px font-mono text-[10px] text-[#86efac] transition-colors hover:border-[#22c55e]/60 hover:text-[#bbf7d0] active:bg-[#2b2b30]"
                title={fn.desc}
                onClick={() => insertAtCursor(`${fn.name}()`, fn.name.length + 1)}
              >
                {fn.name}
              </button>
            ))}
          </div>
        </div>
      )}
      <textarea
        ref={taRef}
        data-expr-area={expr ? label : undefined}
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
          refreshTrigger(e.target)
        }}
        onKeyDown={(e) => {
          if (!trigger || !candidates.length) return
          if (e.key === 'ArrowDown') {
            e.preventDefault()
            setSel((s) => (s + 1) % candidates.length)
          } else if (e.key === 'ArrowUp') {
            e.preventDefault()
            setSel((s) => (s - 1 + candidates.length) % candidates.length)
          } else if (e.key === 'Enter') {
            e.preventDefault()
            const c = candidates[Math.min(sel, candidates.length - 1)]
            if (c) pickCandidate(c)
          } else if (e.key === 'Escape') {
            e.preventDefault()
            const ta = taRef.current
            if (ta) suppressSigRef.current = `${ta.selectionStart}:${ta.value.slice(0, ta.selectionStart)}`
            setTrigger(null)
          }
        }}
        onKeyUp={(e) => refreshTrigger(e.currentTarget)}
        onClick={(e) => refreshTrigger(e.currentTarget)}
        onSelect={(e) => refreshTrigger(e.currentTarget)}
      />
      {trigger && candidates.length > 0 && anchor && (
        <div
          className="expr-popup z-50 overflow-y-auto rounded-md border border-[#333338] bg-[#1f1f23] p-1 shadow-xl"
          style={{ position: 'fixed', top: anchor.top, left: anchor.left, width: anchor.width, maxHeight: 208 }}
          onMouseDown={(e) => e.preventDefault()}
        >
          {candidates.map((f, i) => (
            <button
              key={f}
              type="button"
              className={`block w-full truncate rounded px-2 py-1 text-left font-mono text-[11px] ${
                i === sel ? 'bg-[#3b82f6]/20 text-[#bfdbfe]' : 'text-[#a1a1aa] hover:bg-[#2b2b30]'
              }`}
              onMouseEnter={() => setSel(i)}
              onClick={() => pickCandidate(f)}
            >
              {f}
            </button>
          ))}
        </div>
      )}
    </Field>
  )
}

/* ---------- 主面板 ---------- */

export default function PropertyPanel({ nodes, edges, node, edge, onUpdateNode, onUpdateEdgeCondition, onDelete, fieldNotes, onOpenFieldNotes, schemasByNode }: Props) {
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
          <TransformEditor cfg={cfg} patchCfg={patchCfg} nodeId={node!.id} edges={edges} schemasByNode={schemasByNode} />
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
