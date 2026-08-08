/* 属性面板基础表单控件：Field/Input/SelectField/TextArea/JsonArea。
 * 从 PropertyPanel 拆出（A6 结构优化）：主面板与节点编辑器共用，避免循环依赖。 */
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { Select } from './ui'

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <div>
      <span className="label">{label}</span>
      {children}
      {hint && <div className="mt-1 hint">{hint}</div>}
    </div>
  )
}

export function Input({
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

export function SelectField({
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

export function TextArea({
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
export function JsonArea({ label, value, onChange, rows, placeholder, hint }: { label: string; value: any; onChange: (v: any) => void; rows?: number; placeholder?: string; hint?: string }) {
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
