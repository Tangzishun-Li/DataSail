import { useId, useRef, useState, type ReactNode } from 'react'
import { toast } from '../lib/toast'

type Operation = 'filter' | 'map' | 'compute'
type Rule = Record<string, any>
type Builtin = { name: string; desc: string }
type Props = {
  operation: Operation
  rows: Rule[]
  fields: string[]
  functions: Builtin[]
  onChange: (next: Rule[]) => void
  renderJson: (onValidity: (valid: boolean) => void) => ReactNode
}

const titles = { map: '字段映射', compute: '计算列', filter: '筛选条件' }
const casts: Record<string, string> = { '': '保持原样', str: '文本', int: '整数', float: '数值', bool: '布尔值' }
const operators: Record<string, string> = {
  eq: '等于', ne: '不等于', gt: '大于', gte: '大于等于', lt: '小于', lte: '小于等于',
  contains: '包含', is_null: '为空', not_null: '不为空',
}

// 表单只改用户实际操作的字段。复杂规则、列表比较、旧格式由 JSON 编辑器原样接管。
function canEdit(op: Operation, rule: Rule) {
  if (!rule || typeof rule !== 'object' || Array.isArray(rule)) return false
  if (op === 'filter') {
    if (rule.expr != null) return typeof rule.expr === 'string'
    return typeof rule.field === 'string' && Object.prototype.hasOwnProperty.call(operators, rule.op) &&
      (rule.value == null || ['string', 'number', 'boolean'].includes(typeof rule.value))
  }
  if (rule.as != null && rule.as_ != null) return false
  if (typeof (rule.as ?? rule.as_ ?? '') !== 'string') return false
  return op === 'compute' ? typeof rule.expr === 'string' : typeof rule.field === 'string' &&
    Object.prototype.hasOwnProperty.call(casts, rule.cast ?? '')
}

function Expression({ value, fields, functions, onChange }: {
  value: string
  fields: string[]
  functions: Builtin[]
  onChange: (value: string) => void
}) {
  const input = useRef<HTMLTextAreaElement>(null)
  function insert(valueToAdd: string, isFunction = false) {
    const el = input.current
    if (!el || !valueToAdd) return
    // 整个列名必须是一个可引用的名字，不能把表头中的减号、空格或括号当成表达式。
    if (!isFunction && (!/^[\p{ID_Start}_]\p{ID_Continue}*$/u.test(valueToAdd) || valueToAdd.normalize('NFKC') !== valueToAdd)) {
      toast.error('此字段名不能直接用于表达式，请先在「映射字段」中改名。')
      return
    }
    const start = el.selectionStart
    const end = el.selectionEnd
    const selected = value.slice(start, end)
    const added = isFunction ? `${valueToAdd}(${selected})` : valueToAdd
    onChange(value.slice(0, start) + added + value.slice(end))
    const cursor = start + added.length - (isFunction && !selected ? 1 : 0)
    requestAnimationFrame(() => {
      if (!el.isConnected) return
      el.focus()
      el.setSelectionRange(cursor, cursor)
    })
  }
  return (
    <div className="space-y-1.5">
      <label className="block">表达式
        <textarea ref={input} className="input mt-1 w-full font-mono" rows={3} value={value}
          onChange={e => onChange(e.target.value)} />
      </label>
      <div className="grid grid-cols-2 gap-1.5">
        <select className="input min-w-0" value="" aria-label="插入字段" disabled={!fields.length}
          onChange={e => insert(e.target.value)}>
          <option value="" disabled>插入字段</option>
          {fields.map(name => <option key={name} value={name}>{name}</option>)}
        </select>
        <select className="input min-w-0" value="" aria-label="插入函数" onChange={e => insert(e.target.value, true)}>
          <option value="" disabled>插入函数</option>
          {functions.map(fn => <option key={fn.name} value={fn.name}>{fn.name} · {fn.desc}</option>)}
        </select>
      </div>
    </div>
  )
}

function FilterValue({ value, onChange }: { value: string | number | boolean | null; onChange: (v: unknown) => void }) {
  const kind = value == null ? 'null' : typeof value
  return (
    <div className="flex gap-1.5">
      <select className="input !w-auto shrink-0" aria-label="比较值类型" value={kind} onChange={e => {
        switch (e.target.value) {
          case 'string': onChange(value == null ? '' : String(value)); break
          case 'number': onChange(value !== '' && value != null && Number.isFinite(Number(value)) ? Number(value) : 0); break
          case 'boolean': onChange(value === 'true' || value === 1); break
          default: onChange(null)
        }
      }}>
        <option value="string">文本</option><option value="number">数值</option>
        <option value="boolean">布尔值</option><option value="null">空值</option>
      </select>
      {typeof value === 'boolean' ? (
        <select className="input min-w-0 flex-1" aria-label="比较值" value={String(value)} onChange={e => onChange(e.target.value === 'true')}>
          <option value="true">真</option><option value="false">假</option>
        </select>
      ) : typeof value === 'number' ? (
        <input type="number" step="any" className="input min-w-0 flex-1" aria-label="比较值" value={value}
          onChange={e => { if (Number.isFinite(e.target.valueAsNumber)) onChange(e.target.valueAsNumber) }} />
      ) : value != null ? (
        <input className="input min-w-0 flex-1" aria-label="比较值" value={value} placeholder="比较值"
          onChange={e => onChange(e.target.value)} />
      ) : null}
    </div>
  )
}

export default function TransformRules({ operation, rows, onChange, fields, functions, renderJson }: Props) {
  const listId = useId()
  const formAvailable = Array.isArray(rows) && rows.every(row => canEdit(operation, row))
  const [raw, setRaw] = useState(!formAvailable)
  const [valid, setValid] = useState(true)
  const json = raw || !formAvailable
  const names = [...new Set(fields.filter(f => typeof f === 'string' && f.trim()))]
  const used = new Set(formAvailable ? rows.map(r => r.field) : [])
  const missing = names.filter(f => !used.has(f))
  const outputName = (r: Rule) => (r.as ?? r.as_) || r.field
  const outputs = formAvailable ? rows.map(outputName) : []
  const move = (i: number, offset: number) => {
    const next = rows.slice()
    const [removed] = next.splice(i, 1)
    next.splice(i + offset, 0, removed)
    onChange(next)
  }
  return (
    <div className="space-y-2.5 text-[13px] text-(--text-2)">
      <div className="flex items-center justify-between gap-1">
        <h3 className="font-medium text-(--text)">{titles[operation]}</h3>
        <div className="flex rounded-lg border border-(--border) bg-(--bg2) p-0.5" role="group" aria-label="规则编辑方式">
          {(['表单', 'JSON'] as const).map(label => {
            const active = json === (label === 'JSON')
            return (
              <button key={label} type="button" aria-pressed={active} onClick={() => setRaw(label === 'JSON')}
                disabled={label === '表单' && (!formAvailable || !valid)}
                title={label === '表单' && !formAvailable ? '此配置保留在 JSON 模式' : label}
                className={`rounded-md px-2.5 py-1 disabled:opacity-50 ${active ? 'bg-(--bg1) font-medium text-(--text-info) shadow-sm' : 'hover:text-(--text)'}`}>
                {label}
              </button>
            )
          })}
        </div>
      </div>
      {json ? renderJson(setValid) : <>
        <datalist id={listId}>{names.map(name => <option key={name} value={name} />)}</datalist>
        {rows.map((row, i) => {
          const update = (patch: Rule) => onChange(rows.map((r, index) => index === i ? { ...r, ...patch } : r))
          const alias = row.as_ !== undefined && row.as === undefined ? 'as_' : 'as'
          const expression = operation === 'compute' || (operation === 'filter' && row.expr != null)
          const insertable = operation === 'compute' ? [...new Set([...names, ...outputs.slice(0, i).filter(Boolean)])] : names
          const duplicate = operation === 'map' && outputName(row) && outputs.indexOf(outputName(row)) < i
          return (
            <fieldset key={i} className="min-w-0 space-y-2 rounded-xl border border-(--border) bg-(--bg1) p-3">
              <legend className="sr-only">{titles[operation]} {i + 1}</legend>
              <div className="flex items-center gap-1">
                <span className="mr-auto font-medium tabular-nums text-(--text)">第 {i + 1} 条</span>
                {rows.length > 1 && <>
                  <button type="button" className="btn btn-ghost px-2" aria-label={`上移第 ${i + 1} 条`}
                    disabled={i === 0} onClick={() => move(i, -1)}>↑</button>
                  <button type="button" className="btn btn-ghost px-2" aria-label={`下移第 ${i + 1} 条`}
                    disabled={i === rows.length - 1} onClick={() => move(i, 1)}>↓</button>
                </>}
                <button type="button" className="btn btn-ghost px-2 text-(--text-danger)" aria-label={`删除第 ${i + 1} 条`}
                  onClick={() => onChange(rows.filter((_, j) => j !== i))}>删除</button>
              </div>
              {!expression && (
                <label className="block">{operation === 'map' ? '原字段' : '字段'}
                  <input className="input mt-1 w-full" list={listId} placeholder="选择或输入字段" value={row.field}
                    onChange={e => update({ field: e.target.value })} />
                </label>
              )}
              {operation !== 'filter' && (
                <label className="block">输出名称
                  <input className="input mt-1 w-full" value={row[alias] ?? ''} placeholder={operation === 'map' ? row.field || '沿用原名' : '新列名称'}
                    onChange={e => update({ [alias]: e.target.value })} />
                </label>
              )}
              {duplicate && <p role="alert" className="text-(--text-warn)">输出名称重复，会覆盖前一列。</p>}
              {operation === 'map' && (
                <label className="block">类型
                  <select className="input mt-1 w-full" value={row.cast ?? ''} onChange={e => update({ cast: e.target.value || null })}>
                    {Object.entries(casts).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                  </select>
                </label>
              )}
              {expression
                ? <Expression value={row.expr} fields={insertable} functions={functions} onChange={expr => update({ expr })} />
                : operation === 'filter' && <>
                  <select className="input w-full" aria-label="比较方式" value={row.op} onChange={e => update({ op: e.target.value })}>
                    {Object.entries(operators).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                  </select>
                  {!['is_null', 'not_null'].includes(row.op) && (
                    <FilterValue value={row.value} onChange={value => update({ value })} />
                  )}
                </>}
            </fieldset>
          )
        })}
        <div className="flex flex-wrap gap-2">
          {operation === 'map' && <>
            <button type="button" className="btn flex-1 justify-center" onClick={() => onChange([...rows, { field: '', as: '' }])}>添加字段</button>
            {missing.length > 0 && <button type="button" className="btn flex-1 justify-center"
              onClick={() => onChange([...rows, ...missing.map(field => ({ field, as: '' }))])}>添加全部字段</button>}
          </>}
          {operation === 'compute' && <button type="button" className="btn flex-1 justify-center"
            onClick={() => onChange([...rows, { as: '', expr: '' }])}>添加计算列</button>}
          {operation === 'filter' && <>
            <button type="button" className="btn flex-1 justify-center"
              onClick={() => onChange([...rows, { field: '', op: 'eq', value: '' }])}>添加条件</button>
            <button type="button" className="btn flex-1 justify-center"
              onClick={() => onChange([...rows, { expr: '' }])}>添加表达式</button>
          </>}
        </div>
      </>}
    </div>
  )
}
