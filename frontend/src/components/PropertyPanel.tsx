import { useCallback, useContext, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { Edge, Node } from '@xyflow/react'
import { ApiError, dataSourceApi, filesApi, flowApi, type VersionOptions } from '../api/client'
import { NODE_META, NOTE_COLORS, NOTE_FONT_SIZES, NOTE_ICONS, NOTE_WIDTH_DEFAULT, clampNoteWidth } from '../types'
import type { StartParam, TableSchema } from '../types'
import type { RFNodeData } from '../lib/dsl'
import { analyzeSqlParams, undeclaredParams, wireUnmappedParams } from '../lib/sqlParams'
import type { SqlParamInfo } from '../lib/sqlParams'
import { formatSql } from '../lib/sqlFormat'
import { clearRecentSqls, loadRecentSqls, pushRecentSql, RECENT_SQLS_MAX } from '../lib/recentSqls'
import type { RecentSql } from '../lib/recentSqls'
import { toast } from '../lib/toast'
import { Modal, MultiSelect, Segmented, Select, Toggle } from './ui'
import { Skeleton } from '../lib/motion'
import { NodeIcon, nodeAccent } from './FlowNodeCard'
import { NodeDataPanel, NodeDirectory, type NodeReviewProps } from './NodeDataPanel'
import TransformRules from './TransformRules'
import { ImportOverlay } from './ImportEntry'
import { ReuseFileContext } from './ReuseFileDialog'
import { getReusableFileConfig, type ImportConfig } from '../lib/fileImport'

interface Props extends NodeReviewProps {
  nodes: Node[]
  edges?: Edge[]
  node?: Node
  edge?: Edge
  onUpdateNode: (id: string, patch: Partial<{ label: string; config: Record<string, any>; disabled: boolean }>) => void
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
  /** 子流程不能引用自身，其他流程需区分草稿与发布版本的依赖。 */
  flowId?: number
  /** B5：流程列表（子流程属性面板下拉候选） */
  flows?: { id: number; name: string }[]
  /** Run40-A：当前节点最近一次试运行的失败信息（node_status=error 的 node_errors 原文；脚本节点据此红框 + 行号提示） */
  nodeError?: string
}

/* ---------- 基础控件 ---------- */

function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <div>
      {label && <span className="label !text-[13px]" title={hint}>{label}</span>}
      {children}
    </div>
  )
}

/* ---------- 现代小节头：左侧色条 + 标题 + 折叠动画（150ms，尊重 prefers-reduced-motion） ---------- */

function Section({
  title,
  accent = 'var(--accent)',
  defaultOpen = true,
  right,
  children,
}: {
  title: string
  accent?: string
  defaultOpen?: boolean
  right?: ReactNode
  children: ReactNode
}) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        data-testid={`ds-section-${title}`}
        className="group flex w-full items-center gap-2 rounded-md py-0.5 pl-1 pr-1 text-left transition-colors hover:bg-[color-mix(in_srgb,white_4%,transparent)]"
      >
        <span
          className="h-3.5 w-[3px] shrink-0 rounded-full transition-opacity group-hover:opacity-80"
          style={{ background: accent }}
        />
        <span className="text-[13px] font-semibold text-[var(--text-2)] transition-colors group-hover:text-[var(--text)]">
          {title}
        </span>
        {right && <span className="ml-auto shrink-0">{right}</span>}
        <svg
          width="10"
          height="10"
          viewBox="0 0 10 10"
          fill="none"
          className={`shrink-0 text-[var(--text-3)] transition-transform duration-150 motion-reduce:transition-none ${
            open ? 'rotate-180' : ''
          }`}
        >
          <path d="M2 3.5L5 6.5L8 3.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      <div
        className={`grid transition-[grid-template-rows] duration-150 motion-reduce:transition-none ${
          open ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]'
        }`}
      >
        <div className="min-h-0 overflow-hidden">
          <div className="pt-2">{children}</div>
        </div>
      </div>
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
  error,
  testid,
}: {
  label?: string
  value: any
  onChange: (v: any) => void
  mono?: boolean
  placeholder?: string
  type?: string
  hint?: string
  /** 必填缺失 / 非法输入：红框 + 错误信息 */
  error?: string | null
  /** E2E 冒烟定位用 */
  testid?: string
}) {
  return (
    <Field label={label || ''} hint={hint}>
      <input
        className={`input ${mono ? 'font-mono text-xs' : ''} ${error ? 'input-danger' : ''}`}
        type={type}
        value={value ?? ''}
        placeholder={placeholder}
        data-testid={testid}
        onChange={(e) => onChange(e.target.value)}
      />
      {error && (
        <div className="mt-1 flex items-center gap-1 text-[11px] text-[var(--text-danger)]">
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none" className="shrink-0">
            <circle cx="5" cy="5" r="4" stroke="currentColor" strokeWidth="1.1" />
            <path d="M5 3v2.4" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" />
            <circle cx="5" cy="7" r="0.7" fill="currentColor" />
          </svg>
          {error}
        </div>
      )}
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
  testid,
}: {
  label: string
  value: any
  options: (string | number)[]
  onChange: (v: any) => void
  optionLabels?: Record<string, string>
  mono?: boolean
  placeholder?: string
  /** E2E 冒烟定位用（透传 Select） */
  testid?: string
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
        testid={testid}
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

/** 内置函数清单：与 backend/app/engine/nodes/common.py _SAFE_BUILTINS 一一对应（以代码为准），顺序保持一致 */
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
  /* Run38-C：数据清洗常用函数（顺序与 backend _SAFE_BUILTINS 一致） */
  { name: 'contains', desc: '是否包含子串' },
  { name: 'startswith', desc: '是否以…开头' },
  { name: 'endswith', desc: '是否以…结尾' },
  { name: 'replace', desc: '替换全部子串' },
  { name: 'split', desc: '按分隔符拆成列表（默认逗号）' },
  { name: 'join', desc: '列表拼接为字符串' },
  { name: 'substr', desc: '截取子串（1 基，对齐 SQL）' },
  { name: 'regex_extract', desc: '正则提取（第 group 组，默认 1，group=0 整个匹配）' },
  { name: 'regex_replace', desc: '正则替换（支持 \\1 反向引用）' },
  { name: 'trim', desc: '去首尾空白（strip 别名）' },
  { name: 'pad_left', desc: '左侧补字符到指定宽度（默认补 0）' },
  { name: 'pad_right', desc: '右侧补字符到指定宽度（默认补空格）' },
  { name: 'coalesce', desc: '取第一个非空值' },
  { name: 'ifnull', desc: '空值兜底（coalesce 别名）' },
  { name: 'format_date', desc: '按格式格式化日期' },
  { name: 'date_add', desc: '日期加减（天/月/年）' },
  { name: 'floor', desc: '向下取整' },
  { name: 'ceil', desc: '向上取整' },
  { name: 'round_digits', desc: '保留 n 位小数' },
  { name: 'to_int', desc: '安全转整数（失败返回默认值）' },
  { name: 'to_float', desc: '安全转浮点（失败返回默认值）' },
  { name: 'to_str', desc: '转字符串（None 转空串）' },
  { name: 'is_none', desc: '是否为 None' },
  { name: 'is_numeric', desc: '是否为数值或可解析为数值的字符串' },
  { name: 'pow', desc: '幂运算（base**exp）' },
  { name: 'year', desc: '提取年份' },
  { name: 'month', desc: '提取月份（1-12）' },
  { name: 'day', desc: '提取日（1-31）' },
  { name: 'hour', desc: '提取小时（0-23，需 datetime）' },
  { name: 'minute', desc: '提取分钟（0-59，需 datetime）' },
  { name: 'weekday', desc: '星期几（0=周一…6=周日）' },
  { name: 'not_empty', desc: '非空判断（非 None 且非空串）' },
  { name: 'is_empty', desc: '是否为空（None 或空串）' },
  { name: 'date_diff', desc: '日期差（天/月/年）' },
  { name: 'date_trunc', desc: '日期截断（到天/周/月/季/年）' },
  { name: 'date_part', desc: '日期部件提取（增强版）' },
  /* Run64-E：表达式高频缺口补全 */
  { name: 'clamp', desc: '值域钳位 clamp(val,lo,hi)' },
  { name: 'concat', desc: '字符串拼接' },
  { name: 'map_value', desc: '值映射 map_value(val,k1,v1,k2,v2,default)' },
  { name: 'reverse', desc: '字符串反转' },
  { name: 'title', desc: '标题大小写' },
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
  onRulesValidity,
}: {
  label: string
  value: any
  onChange: (v: any) => void
  onRulesValidity?: (valid: boolean) => void
  rows?: number
  placeholder?: string
  hint?: string
  /** C6：传入后渲染字段/函数芯片条，并在输入 {{ 时弹出字段候选下拉（键盘 ↑↓/回车/esc） */
  expr?: { fields: string[]; functions: { name: string; desc: string }[] }
}) {
  const [text, setText] = useState('')
  const [invalid, setInvalid] = useState(false)
  useEffect(() => { onRulesValidity?.(!invalid) }, [invalid, onRulesValidity])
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

  // 候选：上游字段优先（无 schema 时静态字典兜底），再追加内置函数名（Run38-C：
  // {{ 弹出的候选里也能直接搜到函数，选中函数插入 name() 光标落在括号内）
  const candidates = useMemo(() => {
    if (!trigger) return []
    const fields = expr && expr.fields.length ? expr.fields : COMMON_EXPR_FIELDS
    const fns = expr ? expr.functions.map((f) => f.name) : []
    const q = trigger.query.toLowerCase()
    const filter = (items: string[]) => {
      if (!q) return items
      const starts = items.filter((f) => f.toLowerCase().startsWith(q))
      const contains = items.filter((f) => !starts.includes(f) && f.toLowerCase().includes(q))
      return [...starts, ...contains]
    }
    const out: { name: string; kind: 'field' | 'fn' }[] = [
      ...filter(fields).slice(0, 24).map((name) => ({ name, kind: 'field' as const })),
      ...filter(fns).map((name) => ({ name, kind: 'fn' as const })),
    ]
    return out.slice(0, 60)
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
      if (onRulesValidity && (!Array.isArray(parsed) || parsed.some(r => !r || typeof r !== 'object' || Array.isArray(r)))) {
        setInvalid(true)
        return
      }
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

  const pickCandidate = (c: { name: string; kind: 'field' | 'fn' }) => {
    const ta = taRef.current
    if (!ta || !trigger) return
    setTrigger(null)
    if (c.kind === 'fn') {
      // 函数候选：插入 name()，光标落在括号内（与函数芯片点击一致）
      const snippet = `${c.name}()`
      commit(text.slice(0, trigger.start) + snippet + text.slice(ta.selectionStart))
      restoreCursor(snippet, c.name.length + 1)
    } else {
      const snippet = `{{${c.name}}}`
      commit(text.slice(0, trigger.start) + snippet + text.slice(ta.selectionStart))
      restoreCursor(snippet, snippet.length)
    }
  }

  return (
    <Field label={label} hint={hint}>
      {expr && (
        <div className="mb-1.5 space-y-1">
          <div className="flex flex-wrap items-center gap-1">
            <span className="shrink-0 text-[10px] text-[var(--text-3)]">字段</span>
            {expr.fields.length ? (
              expr.fields.slice(0, 24).map((f) => (
                <button
                  key={f}
                  type="button"
                  className="expr-chip expr-chip-field rounded border border-[var(--border)] bg-[var(--bg-card)] px-1.5 py-px font-mono text-[10px] text-[var(--text-info)] transition-colors hover:border-[var(--accent)]/60 hover:text-[var(--text-info)] active:bg-[var(--bg-hover)]"
                  title={`在光标处插入 {{${f}}}`}
                  onClick={() => insertAtCursor(`{{${f}}}`)}
                >
                  {f}
                </button>
              ))
            ) : (
              <span className="text-sm text-[var(--text-2)]" title="试运行后查看上游字段">
                暂无上游字段
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-1">
            <span className="shrink-0 text-[10px] text-[var(--text-3)]">函数</span>
            {expr.functions.map((fn) => (
              <button
                key={fn.name}
                type="button"
                className="expr-chip expr-chip-fn rounded border border-[var(--border)] bg-[var(--bg-card)] px-1.5 py-px font-mono text-[10px] text-[var(--text-ok)] transition-colors hover:border-[var(--ok)]/60 hover:text-[var(--text-ok)] active:bg-[var(--bg-hover)]"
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
        aria-label={label}
        aria-invalid={invalid}
        className={`input ${invalid ? '!border-red-500' : ''}`}
        rows={rows ?? 6}
        value={text}
        placeholder={placeholder}
        onChange={(e) => {
          commit(e.target.value)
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
      {invalid && <p role="alert" className="mt-1 text-[13px] text-(--text-danger)">
        {onRulesValidity ? '需要 JSON 对象数组，当前修改尚未应用。' : 'JSON 格式错误，当前修改尚未应用。'}
      </p>}
      {trigger && candidates.length > 0 && anchor && (
        <div
          className="expr-popup z-50 overflow-y-auto rounded-md border border-[var(--border)] bg-[var(--bg-panel)] p-1 shadow-xl"
          style={{ position: 'fixed', top: anchor.top, left: anchor.left, width: anchor.width, maxHeight: 208 }}
          onMouseDown={(e) => e.preventDefault()}
        >
          {candidates.map((c, i) => (
            <button
              key={c.kind + ':' + c.name}
              type="button"
              className={`block w-full truncate rounded px-2 py-1 text-left font-mono text-[11px] ${
                i === sel ? 'bg-[var(--accent)]/20 text-[var(--text-info)]' : 'text-[var(--text-2)] hover:bg-[var(--bg-hover)]'
              }`}
              onMouseEnter={() => setSel(i)}
              onClick={() => pickCandidate(c)}
            >
              {c.kind === 'fn' ? `${c.name}()` : c.name}
            </button>
          ))}
        </div>
      )}
    </Field>
  )
}

/* ---------- Run40-A：脚本节点代码编辑器 ---------- */

/** 旧版 expressions → Python 代码迁移：逐条翻译为顺序赋值（保持「后一条可用前一条」语义）。 */
function migrateExpressionsToCode(exprs: any[]): string {
  const lines: string[] = ['out = []', 'for r in data:', '    r2 = dict(r)']
  for (const e of exprs || []) {
    if (e && typeof e.as_ === 'string' && typeof e.expr === 'string') {
      lines.push(`    r2[${JSON.stringify(e.as_)}] = ${e.expr}`)
    }
  }
  lines.push('    out.append(r2)', 'data = out')
  return lines.join('\n')
}

function ScriptEditor({
  cfg,
  patchCfg,
  nodeError,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  nodeError?: string
}) {
  const code = typeof cfg.code === 'string' ? cfg.code : ''
  const exprs: any[] = cfg.expressions ?? []
  const legacyOnly = !code.trim() && exprs.length > 0
  // 试运行失败行号：CodeError line N: msg / CodeError: line N: msg → 提取 N 展示「第 N 行」
  const lineMatch = nodeError ? /CodeError[:\s]+line\s+(\d+)/i.exec(nodeError) : null
  const errLine = lineMatch ? parseInt(lineMatch[1], 10) : null

  return (
    <div className="space-y-2">
      {legacyOnly && (
        <div className="rounded-md border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-3 py-2 text-[11px] leading-relaxed text-[var(--text-warn)]">
          该节点是旧版表达式脚本（{exprs.length} 条，只读展示）。
          <button
            type="button"
            className="ml-1.5 underline underline-offset-2 hover:text-[var(--text)]"
            onClick={() => patchCfg({ code: migrateExpressionsToCode(exprs) })}
          >
            转为 Python 代码
          </button>
          （转换后 code 优先执行，清空代码可回退表达式模式）
        </div>
      )}
      <Field
        label="Python 代码（输入 data / 输出 data）"
        hint="data 为上游数据帧（list[dict]，无上游时为空数组）；params 为「开始」节点参数。最终把结果赋给 data。白名单内置函数：len/str/int/float/bool/abs/min/max/sum/sorted/list/dict/set/zip/enumerate/round/range/any/all/type/repr/map/filter/pow/print 等；禁止 import/open/exec/eval/compile 与文件/网络访问。执行超时 2 秒，输出上限 1 万行；出错显示「CodeError line N: 原因」。"
      >
        <textarea
          data-testid="script-code-editor"
          spellCheck={false}
          className={`input w-full resize-y font-mono !text-[12px] leading-relaxed ${nodeError ? 'input-danger' : ''}`}
          rows={14}
          value={code}
          placeholder={'result = []\nfor r in data:\n    result.append({**r, "gross": r["price"] * r["qty"]})\ndata = result'}
          onChange={(e) => patchCfg({ code: e.target.value })}
        />
      </Field>
      {nodeError && (
        <div
          data-testid="script-error-hint"
          className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-[11px] leading-relaxed text-[var(--text-danger)]"
        >
          {errLine != null && (
            <span className="mr-1.5 inline-flex items-center rounded bg-[var(--danger)]/20 px-1.5 py-px font-mono text-[10px]">
              第 {errLine} 行
            </span>
          )}
          {nodeError}
        </div>
      )}
    </div>
  )
}

/* ---------- SQL 编辑器：轻量语法高亮 + 光标处插入（C1：写 SQL 不靠背字段名） ---------- */

const SQL_KEYWORDS = new Set([
  'select', 'from', 'where', 'and', 'or', 'not', 'in', 'like', 'between', 'is', 'null',
  'group', 'by', 'having', 'order', 'limit', 'offset', 'join', 'inner', 'left', 'right',
  'full', 'outer', 'on', 'as', 'distinct', 'union', 'all', 'case', 'when', 'then', 'else',
  'end', 'exists', 'asc', 'desc', 'with', 'insert', 'update', 'delete', 'drop', 'alter',
  'create', 'table', 'values', 'into', 'set', 'count', 'sum', 'avg', 'min', 'max',
  'over', 'partition', 'cast', 'if', 'coalesce',
])

function escapeHtml(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

/** 简单 SQL 高亮：注释灰 / {{参数}} 琥珀 / 字符串绿 / 数字紫 / 关键字天蓝 / 已知表字段淡紫 */
function highlightSql(sql: string, known: Set<string>): string {
  // 字符串里的 {{参数}}（项目约定写法，如 '{{status}}'）也要单独着色 → 拆出来处理
  const paramInString = /(\{\{\s*[a-zA-Z_][a-zA-Z0-9_]*\s*\}\})/g
  const re =
    /(--[^\n]*)|(\/\*[\s\S]*?\*\/)|('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][A-Za-z0-9_]*)|(\s+)|([^\sA-Za-z0-9_]+)/g
  let out = ''
  let last = 0
  let m: RegExpExecArray | null
  while ((m = re.exec(sql))) {
    out += escapeHtml(sql.slice(last, m.index))
    const full = m[0]
    if (m[1] || m[2]) {
      out += `<span style="color:#6f6f78">${escapeHtml(full)}</span>`
    } else if (m[3]) {
      // 字符串：内部 {{参数}} 用琥珀色单独标出（split 会把捕获组 {{...}} 单独返回）
      const parts = full.split(paramInString)
      for (const p of parts) {
        if (!p) continue
        const isParam = p.startsWith('{{') && p.endsWith('}}')
        out += isParam
          ? `<span style="color:#fbbf24">${escapeHtml(p)}</span>`
          : `<span style="color:#86efac">${escapeHtml(p)}</span>`
      }
    } else if (m[4]) {
      out += `<span style="color:#f0abfc">${escapeHtml(full)}</span>`
    } else if (m[5]) {
      const color = SQL_KEYWORDS.has(m[5].toLowerCase())
        ? '#7dd3fc'
        : known.has(m[5])
          ? '#c4b5fd'
          : ''
      out += color ? `<span style="color:${color}">${escapeHtml(full)}</span>` : escapeHtml(full)
    } else {
      out += escapeHtml(full)
    }
    last = m.index + full.length
  }
  return out + escapeHtml(sql.slice(last))
}

/** Run31-A：SQL 自动补全（表名/字段名）——输入上下文触发（FROM/JOIN/WHERE/`.` 之后）或 Ctrl+Space 手动 */
/** 后面跟「表名」的关键词：FROM us| → 表 */
const SQL_TABLE_CTX = new Set(['from', 'join', 'into', 'update', 'table', 'truncate'])
/** 后面跟「字段名」的关键词：WHERE s| → 字段 */
const SQL_FIELD_CTX = new Set(['where', 'and', 'or', 'on', 'having', 'group', 'order', 'by', 'set', 'select', 'distinct', 'case', 'when', 'then', 'else'])

interface SqlCandidate {
  name: string
  type?: string
}

interface SqlPopup {
  kind: 'table' | 'field'
  /** 待替换词起点（字段补全时在限定符 . 之后） */
  start: number
  /** 光标位置（待替换词终点） */
  end: number
  /** 当前输入词（子串高亮 + 过滤基准，随输入实时刷新） */
  word: string
  /** 已过滤排序的候选 */
  items: SqlCandidate[]
  /** 浮层视口坐标（跟随光标，不遮挡输入） */
  anchor: { top: number; left: number }
}

/** 候选子串高亮：匹配段用强调色（大小写不敏感） */
function highlightMatch(name: string, q: string): ReactNode {
  const idx = name.toLowerCase().indexOf(q.toLowerCase())
  if (idx < 0) return name
  return (
    <>
      {name.slice(0, idx)}
      <span className="text-[var(--accent)]">{name.slice(idx, idx + q.length)}</span>
      {name.slice(idx + q.length)}
    </>
  )
}

/** SQL 输入框：透明文字 textarea 叠在着色层 pre 之上，原生编辑体验 + 高亮 + 表/字段补全浮层 */
function SqlEditor({
  value,
  onChange,
  rows,
  placeholder,
  known,
  insertRef,
  tables,
  onCommit,
  toolbarExtra,
}: {
  value: string
  onChange: (v: string) => void
  rows?: number
  placeholder?: string
  /** 已知标识符（表名/字段名）→ 淡紫高亮 */
  known: Set<string>
  /** 表结构树通过该 ref 调用 insertAtCursor */
  insertRef: { current: ((text: string) => void) | null }
  /** 补全数据：当前 SQL 节点所选数据源的表结构（表 → 字段/类型）；null/空 = 静默不弹 */
  tables?: TableSchema[] | null
  /** Run37-B：失焦提交（记录最近 SQL 的钩子——只在用户离开编辑区时触发，不存中间输入） */
  onCommit?: (v: string) => void
  /** Run37-B：工具栏额外控件（「最近」下拉） */
  toolbarExtra?: ReactNode
}) {
  const taRef = useRef<HTMLTextAreaElement>(null)
  const preRef = useRef<HTMLPreElement>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  const mirrorRef = useRef<HTMLDivElement>(null)
  const posRef = useRef({ start: 0, end: 0 })
  const touchedRef = useRef(false)
  /** Esc 关闭 / 补全插入后的一次性抑制签名（caret:光标前文本）——防止 keyup 立刻重弹 */
  const suppressRef = useRef('')

  const [popup, setPopup] = useState<SqlPopup | null>(null)
  const [sel, setSel] = useState(0)

  const track = () => {
    touchedRef.current = true
    const el = taRef.current
    if (el) posRef.current = { start: el.selectionStart, end: el.selectionEnd }
  }

  const syncScroll = () => {
    const ta = taRef.current
    const pre = preRef.current
    if (ta && pre) {
      pre.scrollTop = ta.scrollTop
      pre.scrollLeft = ta.scrollLeft
    }
  }

  /* ---------- 补全数据：表名列表 / 表→字段 / 全表字段并集（去重，保留首个类型） ---------- */
  const completionData = useMemo(() => {
    const tableNames: string[] = []
    const fieldOf = new Map<string, SqlCandidate[]>()
    const allFields: SqlCandidate[] = []
    const seen = new Set<string>()
    for (const t of tables ?? []) {
      tableNames.push(t.name)
      const cols = t.columns.map((c) => ({ name: c.name, type: c.type }))
      fieldOf.set(t.name, cols)
      for (const c of cols) {
        if (!seen.has(c.name)) {
          seen.add(c.name)
          allFields.push(c)
        }
      }
    }
    return { tableNames, fieldOf, allFields }
  }, [tables])

  /** 光标处补全上下文（尽力而为：字符串内 / 无上下文 → null）。start = 待替换词起点 */
  const detectContext = (text: string, caret: number): { kind: 'table' | 'field'; start: number } | null => {
    const before = text.slice(0, caret)
    // 光标在字符串字面量内（奇数个未转义单引号）→ 不弹，避免打扰
    let inStr = false
    for (let i = 0; i < before.length; i++) {
      if (before[i] === "'" && (i === 0 || before[i - 1] !== '\\')) inStr = !inStr
    }
    if (inStr) return null
    let start = caret
    while (start > 0 && /[A-Za-z0-9_]/.test(text[start - 1])) start--
    const word = text.slice(start, caret)
    if (word && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(word)) return null
    const rawPre = before.slice(0, start)
    // 限定符：t. 或 users. → 字段（限定符解析交给 buildItems：别名 → 表 → 字段，未知则并集）
    if (rawPre.endsWith('.')) return { kind: 'field', start }
    // 向前找最近的上文关键词（逗号连表/连字段也回溯：FROM a, b| / SELECT a, b|）
    const toks = rawPre.split(/[^A-Za-z0-9_]+/).filter(Boolean).map((t) => t.toLowerCase())
    for (let i = toks.length - 1; i >= 0; i--) {
      if (SQL_TABLE_CTX.has(toks[i])) return { kind: 'table', start }
      if (SQL_FIELD_CTX.has(toks[i])) return { kind: 'field', start }
    }
    return null
  }

  /** 构建候选：子串过滤，前缀命中优先、组内字母序，上限 60 */
  const buildItems = (kind: 'table' | 'field', text: string, start: number, caret: number): SqlCandidate[] => {
    const q = text.slice(start, caret).toLowerCase()
    let all: SqlCandidate[]
    if (kind === 'table') {
      all = completionData.tableNames.map((n) => ({ name: n }))
    } else {
      const pre = text.slice(0, start)
      const q2 = pre.split(/[^A-Za-z0-9_]+/).filter(Boolean).pop()?.toLowerCase() ?? ''
      // 别名解析直接用「当前事件的最新文本」而非 memo 值——连击输入时 value prop 尚未提交，
      // 用旧文本会让刚输入的别名（FROM users u. → u）解析不到
      const am = new Map<string, string>()
      const re = /\b(?:from|join)\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+as\s+|\s+)([A-Za-z_][A-Za-z0-9_]*)/gi
      let mm: RegExpExecArray | null
      while ((mm = re.exec(text))) {
        const tbl = mm[1].toLowerCase()
        const alias = mm[2].toLowerCase()
        if (!SQL_KEYWORDS.has(alias)) am.set(alias, tbl)
      }
      const tbl = am.get(q2) ?? (completionData.fieldOf.has(q2) ? q2 : undefined)
      all = tbl ? (completionData.fieldOf.get(tbl) ?? []) : completionData.allFields
    }
    const hit = all.filter((it) => it.name.toLowerCase().includes(q))
    const pref = hit.filter((it) => it.name.toLowerCase().startsWith(q)).sort((a, b) => a.name.localeCompare(b.name))
    const rest = hit.filter((it) => !it.name.toLowerCase().startsWith(q)).sort((a, b) => a.name.localeCompare(b.name))
    return [...pref, ...rest].slice(0, 60)
  }

  /** 隐形镜像层测光标位置（与着色层同字体/同折行/同 padding → 视口坐标） */
  const measureCaret = (text: string, caret: number): { top: number; left: number } | null => {
    const ta = taRef.current
    const mirror = mirrorRef.current
    if (!ta || !mirror) return null
    mirror.textContent = text.slice(0, caret)
    const marker = document.createElement('span')
    marker.textContent = '\u200B'
    mirror.appendChild(marker)
    mirror.scrollTop = ta.scrollTop
    mirror.scrollLeft = ta.scrollLeft
    const mr = marker.getBoundingClientRect()
    let top = mr.bottom + 4
    if (top + 224 > window.innerHeight) top = Math.max(4, mr.top - 224)
    return { top, left: Math.max(8, mr.left) }
  }

  /** 刷新补全（输入 / 光标移动时调用）。force = Ctrl+Space 手动触发，上下文判空时默认补表名 */
  const refreshCompletion = (text: string, caret: number, force = false, forceKind: 'table' | 'field' | null = null) => {
    const sig = `${caret}:${text.slice(0, caret)}`
    if (!force && suppressRef.current === sig) return
    suppressRef.current = ''
    const ctx = detectContext(text, caret)
    if (!ctx && !force) {
      setPopup(null)
      return
    }
    // 无表结构数据（未选数据源 / 加载失败 / 无表）→ 静默不弹
    if (completionData.tableNames.length === 0) {
      setPopup(null)
      return
    }
    const kind = force ? (forceKind ?? ctx?.kind ?? 'table') : ctx!.kind
    const start = ctx ? ctx.start : caret
    const items = buildItems(kind, text, start, caret)
    if (items.length === 0) {
      setPopup(null)
      return
    }
    const anchor = measureCaret(text, caret)
    if (!anchor) {
      setPopup(null)
      return
    }
    setPopup({ kind, start, end: caret, word: text.slice(start, caret), items, anchor })
    setSel(0)
  }

  const insertAtCursor = useCallback(
    (text: string) => {
      const el = taRef.current
      const cur = value ?? ''
      // 焦点在 textarea 时用实时选区；否则用最近记录的光标位置（从未点进编辑器则插到末尾）
      const pos =
        el && document.activeElement === el
          ? { start: el.selectionStart, end: el.selectionEnd }
          : touchedRef.current
            ? posRef.current
            : { start: cur.length, end: cur.length }
      const next = cur.slice(0, pos.start) + text + cur.slice(pos.end)
      const caret = pos.start + text.length
      posRef.current = { start: caret, end: caret }
      touchedRef.current = true
      suppressRef.current = `${caret}:${next.slice(0, caret)}`
      setPopup(null)
      onChange(next)
      requestAnimationFrame(() => {
        if (el) {
          el.focus()
          el.setSelectionRange(caret, caret)
        }
      })
    },
    [value, onChange],
  )

  useEffect(() => {
    insertRef.current = insertAtCursor
  })

  /** 补全落地：仅替换待补词（FROM us| → FROM users；u.| → u.email），光标落在候选后 */
  const applyCompletion = (name: string) => {
    if (!popup) return
    const el = taRef.current
    const cur = value ?? ''
    const next = cur.slice(0, popup.start) + name + cur.slice(popup.end)
    const caret = popup.start + name.length
    posRef.current = { start: caret, end: caret }
    touchedRef.current = true
    suppressRef.current = `${caret}:${next.slice(0, caret)}`
    setPopup(null)
    onChange(next)
    requestAnimationFrame(() => {
      if (el) {
        el.focus()
        el.setSelectionRange(caret, caret)
      }
    })
  }

  /** Run34-C：格式化按钮——formatSql 当前内容 → 替换编辑器值 → 光标保持在原偏移附近 → toast（无变化不提示） */
  const handleFormat = () => {
    const el = taRef.current
    const cur = el?.value ?? value ?? ''
    if (!cur.trim()) return
    const formatted = formatSql(cur)
    if (formatted === cur) return
    // 焦点在编辑器内 → 光标保持原偏移（截断到新长度）；否则回到开头
    const caret =
      el && document.activeElement === el ? Math.min(el.selectionStart, formatted.length) : 0
    posRef.current = { start: caret, end: caret }
    touchedRef.current = true
    setPopup(null)
    onChange(formatted)
    toast.success('已格式化')
    requestAnimationFrame(() => {
      if (el) {
        el.focus()
        el.setSelectionRange(caret, caret)
      }
    })
  }

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    // Ctrl/Cmd+Space：手动触发补全（上下文判空时默认补表名）
    if (e.key === ' ' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault()
      const el = e.currentTarget
      const ctx = detectContext(el.value, el.selectionStart)
      refreshCompletion(el.value, el.selectionStart, true, ctx?.kind ?? null)
      return
    }
    if (!popup || popup.items.length === 0) return
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setSel((s) => (s + 1) % popup.items.length)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setSel((s) => (s - 1 + popup.items.length) % popup.items.length)
    } else if (e.key === 'Tab' || e.key === 'Enter') {
      e.preventDefault()
      const it = popup.items[Math.min(sel, popup.items.length - 1)]
      if (it) applyCompletion(it.name)
    } else if (e.key === 'Escape') {
      e.preventDefault()
      const ta = e.currentTarget
      suppressRef.current = `${ta.selectionStart}:${ta.value.slice(0, ta.selectionStart)}`
      setPopup(null)
    }
  }

  const html = useMemo(() => highlightSql(value ?? '', known) || '\u00A0', [value, known])

  return (
    <>
      {/* Run34-C：编辑器工具栏——格式化（轻量排版，{{参数}}/字符串字面量/注释原样保留） */}
      {/* Run37-B：「最近」下拉（toolbarExtra）位于格式化左侧 */}
      <div className="mb-1 flex items-center justify-end">
        {toolbarExtra}
        <button
          type="button"
          data-testid="sql-format-btn"
          onClick={handleFormat}
          title="格式化 SQL（{{参数}} 与字符串字面量原样保留）"
          className="flex items-center gap-1 rounded border border-[var(--border)] bg-[var(--bg-hover)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)] transition-colors hover:text-[var(--text)]"
        >
          <svg
            width="10"
            height="10"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.4"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M12.8 2.6 5.4 10" />
            <path d="M8 3.2 9.3 5.5 11.6 6.8 9.3 8.1 8 10.4 6.7 8.1 4.4 6.8 6.7 5.5z" fill="currentColor" stroke="none" />
          </svg>
          格式化
        </button>
      </div>
      <div ref={wrapRef} className="relative">
      <pre
        ref={preRef}
        aria-hidden
        className="sql-editor-overlay input pointer-events-none absolute inset-0 m-0 overflow-hidden"
        dangerouslySetInnerHTML={{ __html: html }}
      />
      {/* 隐形镜像层：与着色层同布局，仅用于测量光标视口坐标（补全浮层定位） */}
      <div
        ref={mirrorRef}
        aria-hidden
        className="sql-editor-overlay input pointer-events-none invisible absolute inset-0 m-0 overflow-hidden"
      />
      <textarea
        ref={taRef}
        data-testid="sql-editor"
        className="sql-editor-overlay sql-editor-input input relative resize-y overflow-auto"
        rows={rows ?? 8}
        value={value ?? ''}
        placeholder={placeholder}
        spellCheck={false}
        onChange={(e) => {
          onChange(e.target.value)
          refreshCompletion(e.target.value, e.target.selectionStart)
        }}
        onScroll={syncScroll}
        onSelect={(e) => {
          track()
          refreshCompletion(e.currentTarget.value, e.currentTarget.selectionStart)
        }}
        onClick={(e) => {
          track()
          refreshCompletion(e.currentTarget.value, e.currentTarget.selectionStart)
        }}
        onKeyUp={(e) => refreshCompletion(e.currentTarget.value, e.currentTarget.selectionStart)}
        onKeyDown={onKeyDown}
        onBlur={(e) => {
          setPopup(null)
          // Run37-B：失焦提交——只在用户离开编辑区时记录最近 SQL（不存中间输入）
          onCommit?.(e.currentTarget.value)
        }}
      />
      {popup && popup.items.length > 0 && (
        <div
          data-testid="sql-complete-popup"
          className="z-50 max-h-56 overflow-y-auto rounded-md border border-[var(--border)] bg-[var(--bg-panel)] p-1 shadow-xl"
          style={{ position: 'fixed', top: popup.anchor.top, left: popup.anchor.left, minWidth: 200, maxWidth: 300 }}
          onMouseDown={(e) => e.preventDefault()}
        >
          {popup.items.map((it, i) => (
            <button
              key={`${popup.kind}-${it.name}`}
              type="button"
              data-testid="sql-complete-item"
              className={`flex w-full items-baseline gap-2 rounded px-2 py-1 text-left font-mono text-[11px] ${
                i === sel ? 'bg-[var(--accent)]/20 text-[var(--text-info)]' : 'text-[var(--text-2)] hover:bg-[var(--bg-hover)]'
              }`}
              onMouseEnter={() => setSel(i)}
              onClick={() => applyCompletion(it.name)}
            >
              <span className="truncate">{popup.word ? highlightMatch(it.name, popup.word) : it.name}</span>
              {it.type && <span className="ml-auto shrink-0 truncate text-[9px] text-[var(--text-3)]">{it.type}</span>}
            </button>
          ))}
        </div>
      )}
      </div>
    </>
  )
}

/* ---------- Run37-B：SQL「最近」下拉——localStorage 历史，失焦提交才记录，点击一键回填 ---------- */
const RECENT_PANEL_W = 320
const RECENT_PANEL_MAX_H = 288

function RecentSqlDropdown({ onPick }: { onPick: (sql: string) => void }) {
  const [open, setOpen] = useState(false)
  const [recents, setRecents] = useState<RecentSql[]>(() => loadRecentSqls())
  /** 面板视口坐标（跟随按钮，固定定位逃出属性面板滚动容器，同补全浮层做法） */
  const [anchor, setAnchor] = useState<{ top: number; left: number } | null>(null)
  const btnRef = useRef<HTMLButtonElement>(null)

  const toggle = () => {
    if (!open) {
      setRecents(loadRecentSqls()) // 每次打开重新读盘（跨面板/刷新后同步）
      const r = btnRef.current?.getBoundingClientRect()
      if (r) {
        let top = r.bottom + 4
        if (top + RECENT_PANEL_MAX_H > window.innerHeight) top = Math.max(4, r.top - RECENT_PANEL_MAX_H - 4)
        setAnchor({ top, left: Math.max(8, r.right - RECENT_PANEL_W) })
      }
    }
    setOpen(!open)
  }

  const pick = (sql: string) => {
    setOpen(false)
    onPick(sql)
  }

  const clear = () => {
    clearRecentSqls()
    setRecents([])
  }

  return (
    <div
      className="relative mr-1"
      onBlur={(e) => {
        // 焦点离开按钮+面板整体（relatedTarget 在外部）→ 收起
        if (!e.currentTarget.contains(e.relatedTarget as globalThis.Node | null)) setOpen(false)
      }}
    >
      <button
        ref={btnRef}
        type="button"
        data-testid="sql-recent-btn"
        onClick={toggle}
        title="最近使用的 SQL（仅保存在本浏览器，失焦提交时记录）"
        className="flex items-center gap-1 rounded border border-[var(--border)] bg-[var(--bg-hover)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)] transition-colors hover:text-[var(--text)]"
      >
        <svg width="10" height="10" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <circle cx="8" cy="8" r="6.2" />
          <path d="M8 4.6V8l2.4 1.4" />
        </svg>
        最近
        {recents.length > 0 && (
          <span className="badge shrink-0 !px-1 !py-0 !text-[9px]">{recents.length}</span>
        )}
      </button>
      {open && anchor && (
        <div
          data-testid="sql-recent-panel"
          className="z-50 overflow-y-auto rounded-md border border-[var(--border)] bg-[var(--bg-panel)] p-1 shadow-xl"
          style={{ position: 'fixed', top: anchor.top, left: anchor.left, width: RECENT_PANEL_W, maxHeight: RECENT_PANEL_MAX_H }}
          onMouseDown={(e) => e.preventDefault()} /* 保持按钮焦点：面板内点击不触发编辑器失焦提交 */
        >
          {recents.length === 0 ? (
            <div className="px-2 py-2 text-[11px] text-[var(--text-3)]">
              暂无最近 SQL（编辑 SQL 后失焦自动记录，仅保存在本浏览器）
            </div>
          ) : (
            <>
              {recents.map((e, i) => (
                <button
                  key={`${e.ts}-${i}`}
                  type="button"
                  data-testid="sql-recent-item"
                  title={e.sql} /* 完整内容 tooltip（截断行悬停可读全量） */
                  onClick={() => pick(e.sql)}
                  className="flex w-full items-center gap-2 rounded px-2 py-1 text-left font-mono text-[11px] text-[var(--text-2)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                >
                  <span className="truncate">{e.sql.replace(/\s+/g, ' ').trim()}</span>
                </button>
              ))}
              <div className="mt-1 flex items-center justify-between border-t border-[var(--border)] px-1 pt-1">
                <span className="text-[9px] text-[var(--text-3)]">最多 {RECENT_SQLS_MAX} 条 · 仅本浏览器</span>
                <button
                  type="button"
                  data-testid="sql-recent-clear"
                  onClick={clear}
                  className="rounded px-1.5 py-0.5 text-[10px] text-[var(--text-warn)] transition-colors hover:bg-[var(--warn)]/10"
                >
                  清空历史
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  )
}

/* ---------- 数据查询节点编辑器：数据源 + 表结构树 + SQL ---------- */

function SqlSourceEditor({
  cfg,
  patchCfg,
  datasources,
  datasourcesLoading = false,
  startParams = [],
  onSyncStartParams,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  datasources: { id: number; name: string; db_type: string; tags?: string[] }[]
  /** 数据源列表异步加载中：数据源下拉显示骨架屏 */
  datasourcesLoading?: boolean
  /** 流程级「开始」节点已声明的参数（用于判断「已声明 / 未映射」） */
  startParams?: StartParam[]
  /** 一键同步：把 SQL 用到但流程级未声明的参数名补进「开始」节点声明 */
  onSyncStartParams?: (names: string[]) => void
}) {
  const dsId: number | null = cfg.datasource_id ?? null
  const [tables, setTables] = useState<TableSchema[] | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  /** Run51-A：表结构树搜索——表名/字段名子串过滤（大小写不敏感，≥1 字即时生效；Esc/清空复原；不改变展开语义） */
  const [tableSearch, setTableSearch] = useState('')
  /** Run53-C：数据源下拉搜索——name/db_type/tags 子串过滤（大小写不敏感，≥1 字即时生效；Esc/×清空复原；只影响候选列表，不清当前值） */
  const [dsSearch, setDsSearch] = useState('')
  const insertRef = useRef<((text: string) => void) | null>(null)
  /** Run32-A：一键提取/同步后的就地反馈文案 */
  const [extractNote, setExtractNote] = useState<string | null>(null)

  /* ---------- Run52-A：SQL 执行计划（EXPLAIN）弹窗 ---------- */
  const [explainLoading, setExplainLoading] = useState(false)
  const [explainOpen, setExplainOpen] = useState(false)
  const [explainPlan, setExplainPlan] = useState<{ columns: string[]; rows: unknown[][] } | null>(null)

  const load = useCallback(() => {
    if (!dsId) return
    setLoading(true)
    setError(null)
    dataSourceApi
      .tables(dsId)
      .then((r) => {
        setTables(r.tables)
        // 加载完成后默认展开第一张表，减少一次点击
        setExpanded((prev) => (prev.size ? prev : new Set(r.tables.slice(0, 1).map((t) => t.name))))
      })
      .catch((e: any) => {
        setTables(null)
        setError(e?.message || String(e))
      })
      .finally(() => setLoading(false))
  }, [dsId])

  // 切换数据源自动刷新表结构
  useEffect(() => {
    setTables(null)
    setError(null)
    setExpanded(new Set())
    setTableSearch('') // Run51-A：换数据源清空搜索词，避免旧库关键词误导新树
    load()
  }, [load])

  const known = useMemo(() => {
    const s = new Set<string>()
    for (const t of tables ?? []) {
      s.add(t.name)
      for (const c of t.columns) s.add(c.name)
    }
    return s
  }, [tables])

  /* ---------- Run51-A：表结构树搜索过滤（前端本地，零后端改动） ---------- */
  // 搜索词：trim + 小写，空串 = 不过滤
  const searchTerm = tableSearch.trim().toLowerCase()
  // 表名命中 → 整表展示全列；仅字段命中 → 表保留、只展示命中列（类型/主键标识不丢）
  const filteredTables = useMemo(() => {
    if (!searchTerm) return tables ?? []
    return (tables ?? []).filter(
      (t) =>
        t.name.toLowerCase().includes(searchTerm) ||
        t.columns.some((c) => c.name.toLowerCase().includes(searchTerm)),
    )
  }, [tables, searchTerm])
  const visibleCols = (t: TableSchema) => {
    if (!searchTerm || t.name.toLowerCase().includes(searchTerm)) return t.columns
    return t.columns.filter((c) => c.name.toLowerCase().includes(searchTerm))
  }

  /* ---------- Run53-C：数据源下拉搜索过滤（上层过滤 datasources，不改 Select 组件、零新依赖） ---------- */
  // 搜索词：trim + 小写，空串 = 全量（Select 原生行为不变）
  const dsSearchTerm = dsSearch.trim().toLowerCase()
  const filteredDatasources = useMemo(() => {
    if (!dsSearchTerm) return datasources
    return datasources.filter((ds) =>
      [ds.name, ds.db_type, ...(ds.tags ?? [])]
        .join(' ')
        .toLowerCase()
        .includes(dsSearchTerm),
    )
  }, [datasources, dsSearchTerm])

  const toggle = (name: string) =>
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(name)) next.delete(name)
      else next.add(name)
      return next
    })

  const insert = (text: string) => insertRef.current?.(text)

  /* ---------- Run50-E：INSERT/UPDATE 模板生成（回写目标表向导，复用表结构树） ---------- */

  /** INSERT 模板：列名取表结构；勾选「排除主键」跳过主键列（常见自增 id）；{{pN}} 与全局 {{param}} 约定一致 */
  const [skipPk, setSkipPk] = useState(true)
  /** 模板生成后的就地反馈（含无主键等告警） */
  const [tplNote, setTplNote] = useState<string | null>(null)

  const genInsertTemplate = (t: TableSchema) => {
    const cols = skipPk ? t.columns.filter((c) => !c.primary_key) : t.columns
    const skipped = t.columns.length - cols.length
    if (cols.length === 0) {
      insert(`INSERT INTO ${t.name} DEFAULT VALUES`)
      setTplNote(`表「${t.name}」全为主键列：已生成 DEFAULT VALUES 骨架，请手动补列`)
      return
    }
    const names = cols.map((c) => c.name).join(', ')
    const values = cols.map((_, i) => `{{p${i + 1}}}`).join(', ')
    insert(`INSERT INTO ${t.name} (${names}) VALUES (${values})`)
    setTplNote(
      `已插入 INSERT 模板：${cols.length} 列${skipped ? `（已排除主键 ${skipped} 列）` : ''}；` +
        'SQL 节点只读（sqlguard 拦截写语句），请复制模板到目标库客户端替换 {{pN}} 后执行',
    )
  }

  const genUpdateTemplate = (t: TableSchema) => {
    const pks = t.columns.filter((c) => c.primary_key)
    const setCols = t.columns.filter((c) => !c.primary_key)
    const sets = setCols.map((c, i) => `${c.name} = {{p${i + 1}}}`).join(', ')
    if (!sets) {
      insert(`UPDATE ${t.name} SET -- 该表无非主键列，无字段可更新`)
      setTplNote(`表「${t.name}」所有列均为主键，无字段可 SET`)
      return
    }
    if (pks.length === 0) {
      insert(`UPDATE ${t.name} SET ${sets} -- ⚠ 该表无主键，请手动补充 WHERE 条件`)
      setTplNote(`表「${t.name}」无主键：已生成 SET 骨架，请手动补充 WHERE 条件`)
      return
    }
    const where = pks.map((c, i) => `${c.name} = {{pkey${pks.length > 1 ? i + 1 : ''}}}`).join(' AND ')
    insert(`UPDATE ${t.name} SET ${sets} WHERE ${where}`)
    setTplNote(
      (pks.length > 1
        ? `已插入 UPDATE 模板：复合主键 ${pks.map((c) => c.name).join('、')} 已进 WHERE；`
        : `已插入 UPDATE 模板：主键 ${pks[0].name} 进 WHERE（{{pkey}}）；`) +
        '只读节点，模板请复制到目标库客户端执行',
    )
  }

  /* ---------- Run32-A：SQL 参数自动提取（{{name}} → 映射/声明一键接线） ---------- */

  // 节点级映射（防脏 JSON 数组/非对象）
  const nodeParams: Record<string, any> | null =
    cfg.params && typeof cfg.params === 'object' && !Array.isArray(cfg.params) ? cfg.params : null
  const flowDeclared = useMemo(() => new Set(startParams.map((p) => p.name)), [startParams])
  // 占位符 × 映射 × 声明的对照状态（SQL 首次出现顺序，随输入实时更新）
  const found: SqlParamInfo[] = useMemo(
    () => analyzeSqlParams(cfg.sql ?? '', nodeParams, flowDeclared),
    [cfg.sql, nodeParams, flowDeclared],
  )
  // 需要补进「开始」节点声明的参数（SQL 用到、流程级未声明——接线后仍可同步声明）
  const syncable = useMemo(
    () => undeclaredParams(found, flowDeclared),
    [found, flowDeclared],
  )
  const syncEnabled = !!onSyncStartParams && syncable.length > 0

  /** 一键接线：仅补未映射键 params[name] = "input.name"，绝不覆盖/删除已有映射（幂等） */
  const extractParams = () => {
    const next = wireUnmappedParams(nodeParams, found)
    const added = found.filter((p) => p.status !== 'mapped').map((p) => p.name)
    if (added.length) {
      patchCfg({ params: next })
      setExtractNote(`已接线 ${added.length} 个参数：${added.map((n) => `input.${n}`).join('、')}`)
    } else {
      setExtractNote('所有参数均已接线，无需变更')
    }
  }

  /** 一键同步：把 SQL 用到但流程级未声明的参数补进「开始」节点（已有声明不动） */
  const syncStart = () => {
    if (!syncable.length || !onSyncStartParams) return
    onSyncStartParams(syncable)
    setExtractNote(`已同步 ${syncable.length} 个参数声明到「开始」节点：${syncable.join('、')}`)
  }

  /* ---------- Run52-A：执行计划（EXPLAIN，只走优化器不执行查询） ---------- */
  const sqlText = (cfg.sql ?? '').trim()
  const explainEnabled = sqlText.length > 0

  const runExplain = async () => {
    if (explainLoading) return
    if (!sqlText) return
    if (!dsId) {
      toast.error('请先选择数据源，再查看执行计划')
      return
    }
    setExplainLoading(true)
    try {
      const r = await dataSourceApi.explain(dsId, { sql: sqlText })
      setExplainPlan(r)
      setExplainOpen(true)
    } catch (e: any) {
      // 错误原文 toast：sqlguard 422（写语句/空 SQL）、mssql 422、连接失败 400 等
      toast.error(e?.message || String(e))
    } finally {
      setExplainLoading(false)
    }
  }

  const fmtCell = (v: unknown) => (v === null || v === undefined ? '' : String(v))

  return (
    <>
      <Section title="数据源" accent="#3b82f6">
        <Field label="数据源">
          {datasourcesLoading && datasources.length === 0 ? (
            <Skeleton h={34} r={10} />
          ) : datasources.length === 0 ? null : (
            <>
              {/* Run53-C：数据源下拉搜索框（≥1 字即时过滤 name/db_type/tags；Esc / × 清空复原；只影响候选列表，不清当前选中值） */}
              <div className="relative mb-1.5">
                <svg
                  aria-hidden="true"
                  className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
                  width="12"
                  height="12"
                  viewBox="0 0 16 16"
                  fill="none"
                >
                  <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
                  <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
                <input
                  data-testid="sql-ds-search"
                  className={`input h-7 w-full py-0 pl-7 text-[11px] ${dsSearch ? 'pr-7' : ''}`}
                  placeholder="搜索数据源名称/类型/标签"
                  value={dsSearch}
                  onChange={(e) => setDsSearch(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') {
                      if (dsSearch) e.stopPropagation() // Run53-C：输入中 Esc 只清搜索，不触发面板其他快捷键
                      setDsSearch('')
                    }
                  }}
                />
                {dsSearch && (
                  <button
                    type="button"
                    data-testid="sql-ds-search-clear"
                    onClick={() => setDsSearch('')}
                    title="清空搜索"
                    aria-label="清空搜索"
                    className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                  >
                    <svg width="9" height="9" viewBox="0 0 9 9" fill="none">
                      <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                    </svg>
                  </button>
                )}
              </div>
              {dsSearchTerm && filteredDatasources.length === 0 ? (
                <div
                  data-testid="sql-ds-search-empty"
                  className="flex items-center justify-between gap-2 rounded-md border border-dashed border-[var(--border-strong)] px-2 py-1.5"
                >
                  <span className="text-[11px] text-[var(--text-3)]">无匹配数据源：名称/类型/标签不含「{dsSearch.trim()}」</span>
                  <button
                    type="button"
                    onClick={() => setDsSearch('')}
                    className="shrink-0 rounded border border-[var(--border)] bg-[var(--bg-hover)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)] hover:text-[var(--text)]"
                  >
                    清空搜索
                  </button>
                </div>
              ) : (
                <Select
                  value={dsId ?? ''}
                  options={['', ...filteredDatasources.map((ds) => ds.id)]}
                  onChange={(v) => {
                    patchCfg({ datasource_id: v === '' ? null : Number(v) })
                    setDsSearch('') // Run53-C：切换数据源清空搜索词，防旧词误导（同 Run51-A 换库清空先例）
                  }}
                  placeholder="未选择"
                  optionLabels={{
                    ...Object.fromEntries(
                      filteredDatasources.map((ds) => [
                        ds.id,
                        `#${ds.id} ${ds.name}（${ds.db_type}${ds.tags && ds.tags.length > 0 ? ` · ${ds.tags.join(',')}` : ''}）`,
                      ]),
                    ),
                  }}
                />
              )}
            </>
          )}
          {!datasourcesLoading && datasources.length === 0 && (
            <div className="mt-1 text-[13px] text-(--text-2)">暂无数据源</div>
          )}
        </Field>

        {/* 表结构侧栏：表 → 字段，点击插入光标处（数据来自所选数据源） */}
        <div data-testid="schema-tree" className="mt-2 rounded-md border border-[var(--border)] bg-[var(--bg-card)] p-2.5">
          <div className="mb-1 flex items-center justify-between gap-2">
            <span className="label !mb-0">表结构</span>
            <div className="flex items-center gap-2">
              <label
                className="flex cursor-pointer select-none items-center gap-1 text-[10px] text-[var(--text-2)] hover:text-[var(--text)]"
                title="生成 INSERT 模板时跳过主键列（常见自增 id）；UPDATE 恒排除，主键只进 WHERE"
              >
                <input
                  type="checkbox"
                  data-testid="sql-tpl-skip-pk"
                  checked={skipPk}
                  onChange={(e) => setSkipPk(e.target.checked)}
                  className="accent-[var(--accent)]"
                />
                排除主键
              </label>
              <button
                onClick={load}
                disabled={!dsId || loading}
                className="rounded border border-[var(--border)] bg-[var(--bg-hover)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)] hover:text-[var(--text)] disabled:opacity-40"
              >
                {loading ? '加载中…' : '刷新'}
              </button>
            </div>
          </div>
          {!dsId ? (
            <div className="text-[13px] text-(--text-2)">未选择数据源</div>
          ) : error ? (
            <div className="text-[13px] text-(--text-danger)">{error}</div>
          ) : tables && tables.length === 0 ? (
            <div className="text-[13px] text-(--text-2)">该数据源没有表</div>
          ) : (
            <>
              {/* Run51-A：表结构树搜索框（≥1 字即时过滤；Esc / 清空按钮复原） */}
              <div className="relative mb-1.5">
                <svg
                  aria-hidden="true"
                  className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
                  width="12"
                  height="12"
                  viewBox="0 0 16 16"
                  fill="none"
                >
                  <circle cx="7" cy="7" r="4.5" stroke="currentColor" strokeWidth="1.5" />
                  <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
                <input
                  data-testid="sql-table-search"
                  className={`input h-7 w-full py-0 pl-7 text-[11px] ${tableSearch ? 'pr-7' : ''}`}
                  placeholder="搜索表名 / 字段…"
                  value={tableSearch}
                  onChange={(e) => setTableSearch(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') setTableSearch('')
                  }}
                />
                {tableSearch && (
                  <button
                    type="button"
                    data-testid="sql-table-search-clear"
                    onClick={() => setTableSearch('')}
                    title="清空搜索"
                    aria-label="清空搜索"
                    className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-3)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)]"
                  >
                    <svg width="9" height="9" viewBox="0 0 9 9" fill="none">
                      <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                    </svg>
                  </button>
                )}
              </div>
              {filteredTables.length === 0 ? (
                <div
                  data-testid="sql-table-search-empty"
                  className="flex items-center justify-between gap-2 rounded-md border border-dashed border-[var(--border-strong)] px-2 py-1.5"
                >
                  <span className="text-[11px] text-[var(--text-3)]">无匹配表：表名 / 字段不含「{tableSearch.trim()}」</span>
                  <button
                    type="button"
                    onClick={() => setTableSearch('')}
                    className="shrink-0 rounded border border-[var(--border)] bg-[var(--bg-hover)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)] hover:text-[var(--text)]"
                  >
                    清空
                  </button>
                </div>
              ) : (
                <div className="max-h-52 space-y-0.5 overflow-y-auto pr-1">
                  {filteredTables.map((t) => (
                    <div key={t.name}>
                  <div className="flex items-center gap-1 rounded px-1 py-0.5 hover:bg-[var(--bg-hover)]">
                    <button
                      onClick={() => toggle(t.name)}
                      className="flex min-w-0 flex-1 items-center gap-1 text-left"
                      title="展开 / 收起字段"
                    >
                      <span className="text-[9px] text-[var(--text-3)]">{expanded.has(t.name) ? '▾' : '▸'}</span>
                      <span className="truncate font-mono text-[11px] text-[var(--text)]">{t.name}</span>
                      {t.row_count !== null && (
                        <span className="badge shrink-0 !px-1 !py-0 !text-[9px]">{t.row_count} 行</span>
                      )}
                    </button>
                    <button
                      onClick={() => insert(`SELECT * FROM ${t.name}`)}
                      className="shrink-0 rounded border border-[var(--accent)]/40 bg-[var(--accent)]/10 px-1.5 py-0.5 text-[10px] text-[var(--text-info)] hover:bg-[var(--accent)]/20"
                      title="生成 SELECT 模板（插入光标处）"
                    >
                      SELECT
                    </button>
                    <button
                      onClick={() => genInsertTemplate(t)}
                      data-testid={`sql-tpl-insert-${t.name}`}
                      className="shrink-0 rounded border border-[var(--accent)]/40 bg-[var(--accent)]/10 px-1.5 py-0.5 text-[10px] text-[var(--text-info)] hover:bg-[var(--accent)]/20"
                      title="生成 INSERT 模板（插入光标处）：INSERT INTO 表 (列…) VALUES ({{p1}}, …)"
                    >
                      INSERT
                    </button>
                    <button
                      onClick={() => genUpdateTemplate(t)}
                      data-testid={`sql-tpl-update-${t.name}`}
                      className="shrink-0 rounded border border-[var(--accent)]/40 bg-[var(--accent)]/10 px-1.5 py-0.5 text-[10px] text-[var(--text-info)] hover:bg-[var(--accent)]/20"
                      title="生成 UPDATE 模板（插入光标处）：UPDATE 表 SET … WHERE 主键 = {{pkey}}"
                    >
                      UPDATE
                    </button>
                  </div>
                  {expanded.has(t.name) && (
                    <div className="ml-3.5 space-y-0.5 border-l border-[var(--border)] pl-2">
                      {visibleCols(t).map((c) => (
                        <button
                          key={c.name}
                          onClick={() => insert(c.name)}
                          className="flex w-full items-baseline gap-1.5 rounded px-1 py-0.5 text-left hover:bg-[var(--bg-hover)]"
                          title={`${c.type}${c.primary_key ? ' · 主键' : ''}${c.nullable ? '' : ' · 非空'} — 点击插入`}
                        >
                          {c.primary_key && (
                            <span
                              className="shrink-0 text-[var(--text-warn)]"
                              title="主键"
                              aria-label="主键"
                            >
                              <svg width="10" height="10" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                                <circle cx="5.2" cy="5" r="2.6" />
                                <path d="M7.4 7.2 12 11.8M12 11.8l-2.4-2.4M10.6 13.2l-2-2" />
                              </svg>
                            </span>
                          )}
                          <span className="truncate font-mono text-[11px] text-[var(--text-info)]">{c.name}</span>
                          <span className="ml-auto shrink-0 truncate text-[9px] text-[var(--text-3)]">{c.type}</span>
                        </button>
                      ))}
                    </div>
                  )}
                  </div>
                ))}
                </div>
              )}
            </>
          )}
          {tplNote && (
            <div data-testid="sql-tpl-note" className="mt-1 text-[10px] leading-relaxed text-[var(--text-info)]">
              {tplNote}
            </div>
          )}
        </div>
      </Section>

      <Section title="SQL" accent="#22c55e">
        <Field label="SQL（只读查询）" hint={'{{参数名}} 为绑定参数（防注入）；参数值来自请求体或「开始」节点。'}>
          <SqlEditor
            value={cfg.sql ?? ''}
            onChange={(v) => patchCfg({ sql: v })}
            rows={8}
            placeholder={"SELECT * FROM orders WHERE status = '{{status}}'"}
            known={known}
            insertRef={insertRef}
            tables={tables}
            /* Run37-B：失焦提交 → 记录最近 SQL（去重置顶/上限 10/容量防膨胀）；{{param}} 模板原样保存 */
            onCommit={(v) => {
              pushRecentSql(v)
            }}
            toolbarExtra={
              <>
                <RecentSqlDropdown
                  onPick={(sql) => {
                    /* 一键回填：与手动输入同路径（patchCfg 自动刷新参数提取/补全，Run32-A/Run31-A 共存） */
                    patchCfg({ sql })
                  }}
                />
                {/* Run52-A：执行计划——EXPLAIN 只走优化器不执行查询；无内容/加载中禁用 */}
                <button
                  type="button"
                  data-testid="sql-explain-btn"
                  onClick={runExplain}
                  disabled={!explainEnabled || explainLoading}
                  title={
                    !explainEnabled
                      ? '先填写 SQL 再查看执行计划'
                      : '查看执行计划（EXPLAIN）：不执行查询，展示优化器计划'
                  }
                  className="flex items-center gap-1 rounded border border-[var(--accent)]/40 bg-[var(--accent)]/10 px-1.5 py-0.5 text-[10px] text-[var(--text-info)] transition-colors hover:bg-[var(--accent)]/20 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {explainLoading ? '执行计划中…' : '执行计划'}
                </button>
              </>
            }
          />
        </Field>
      </Section>

      {/* Run32-A：SQL 参数自动提取——{{name}} → 一键生成节点映射 / 流程级声明 */}
      <Section title="参数提取" accent="#eab308">
        <div className="mb-2 flex flex-wrap items-center gap-1.5">
          <button type="button" data-testid="extract-params-btn" onClick={extractParams} className="btn px-2 py-1 text-[11px]">
            提取参数
          </button>
          <button
            type="button"
            data-testid="sync-start-params-btn"
            onClick={syncStart}
            disabled={!syncEnabled}
            className="btn px-2 py-1 text-[11px]"
            title={
              !onSyncStartParams
                ? '画布中还没有「开始」节点，请先添加后再同步参数声明'
                : syncable.length === 0
                  ? 'SQL 用到的参数均已在「开始」节点声明'
                  : '把 SQL 用到但流程级未声明的参数补进「开始」节点'
            }
          >
            同步到流程参数
          </button>
          {extractNote && <span className="text-[11px] text-[var(--text-info)]">{extractNote}</span>}
        </div>
        {found.length === 0 ? (
          <div className="text-[13px] text-(--text-2)">未检测到 SQL 参数</div>
        ) : (
          <div className="space-y-1" data-testid="sql-param-list">
            {found.map((p) => (
              <div
                key={p.name}
                data-testid="sql-param-item"
                data-status={p.status}
                className="flex items-center gap-2 rounded-md border border-[var(--border)] bg-[var(--bg-card)] px-2 py-1"
              >
                <span className="shrink-0 font-mono text-[11px] text-[var(--text-info)]">{`{{${p.name}}}`}</span>
                {p.status === 'mapped' ? (
                  <span
                    data-testid={`sql-param-${p.name}-mapped`}
                    className="ml-auto shrink-0 rounded-full border border-[#22c55e]/40 bg-[#22c55e]/10 px-1.5 py-px text-[10px] text-[#4ade80]"
                  >
                    已接线
                  </span>
                ) : p.status === 'declared' ? (
                  <span className="ml-auto shrink-0 rounded-full border border-[#3b82f6]/40 bg-[#3b82f6]/10 px-1.5 py-px text-[10px] text-[#60a5fa]">
                    流程已声明
                  </span>
                ) : (
                  <span
                    data-testid={`sql-param-${p.name}-unmapped`}
                    className="ml-auto flex shrink-0 items-center gap-1 rounded-full border border-[var(--warn)]/40 bg-[var(--warn)]/10 px-1.5 py-px text-[10px] text-[var(--text-warn)]"
                  >
                    <span className="inline-block h-1.5 w-1.5 rounded-full bg-[var(--text-warn)]" aria-hidden />
                    未映射
                  </span>
                )}
              </div>
            ))}
          </div>
        )}
      </Section>

      <Section title="参数映射" accent="#f59e0b">
        <JsonArea
          label="参数映射（可选）"
          value={cfg.params ?? {}}
          onChange={(v) => patchCfg({ params: v })}
          rows={5}
          placeholder='{ "status": "input.status" }'
          hint={'键 = SQL 参数名，值 = 请求字段（"input.xxx"）或常量。留空则同名匹配请求字段。'}
        />
      </Section>

      <Section title="结果缓存" accent="#14b8a6">
        <Field label="结果缓存（秒）" hint="0 = 关闭。开启后相同参数组合在有效期内复用查询结果，定时任务/开放端口高频调用不再重复压库。">
          <Input
            value={cfg.cache_ttl ?? 0}
            onChange={(v) => patchCfg({ cache_ttl: v === '' ? 0 : Math.max(0, Math.floor(Number(v) || 0)) })}
            type="number"
          />
        </Field>
      </Section>

      <Section title="引擎护栏" accent="#ef4444">
        <div className="grid grid-cols-2 gap-2">
          <Field label="执行超时（秒）" hint="0 = 不限">
            <Input
              value={cfg.timeout ?? 30}
              onChange={(v) => patchCfg({ timeout: Math.max(0, Number(v) || 0) })}
              type="number"
            />
          </Field>
          <Field label="行数上限" hint="0 = 不限，超出截断并提示">
            <Input
              value={cfg.max_rows ?? 50000}
              onChange={(v) => patchCfg({ max_rows: Math.max(0, Number(v) || 0) })}
              type="number"
            />
          </Field>
        </div>
      </Section>

      <Section title="示例数据（mock）" accent="#a855f7">
        {/* W8：示例数据（mock）模式——无库环境跑通流程 */}
        <MockEditor cfg={cfg} patchCfg={patchCfg} />
      </Section>

      {/* Run52-A：执行计划弹窗——表格展示计划行（列宽自适应、detail 可换行、空结果空态） */}
      {explainOpen && explainPlan && (
        <Modal
          title={`执行计划 · #${dsId ?? ''}${datasources.find((d) => d.id === dsId)?.name ? ` ${datasources.find((d) => d.id === dsId)!.name}` : ''}`}
          width={720}
          onClose={() => setExplainOpen(false)}
        >
          {explainPlan.rows.length === 0 ? (
            <div data-testid="explain-empty" className="text-[13px] text-(--text-2)">
              该查询的执行计划为空（0 行）
            </div>
          ) : (
            <div className="overflow-x-auto rounded-md border border-[var(--border)]">
              <table
                data-testid="explain-dialog"
                className="w-full min-w-max border-collapse text-left font-mono text-[11px] leading-relaxed"
              >
                <thead>
                  <tr className="border-b border-[var(--border)] bg-[var(--bg-hover)]">
                    {explainPlan.columns.map((c) => (
                      <th
                        key={c}
                        className="whitespace-nowrap px-2.5 py-1.5 font-semibold text-[var(--text-2)]"
                      >
                        {c}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {explainPlan.rows.map((row, i) => (
                    <tr
                      key={i}
                      data-testid="explain-row"
                      className="border-b border-[var(--border)]/50 last:border-0 hover:bg-[var(--bg-hover)]/60"
                    >
                      {row.map((v, j) => (
                        <td
                          key={j}
                          className="whitespace-pre-wrap break-all px-2.5 py-1 align-top text-[var(--text)]"
                        >
                          {fmtCell(v)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="mt-2 text-[13px] text-(--text-2)">
            {`${explainPlan.rows.length} 行 · 仅展示优化器计划，未执行查询（sqlite: EXPLAIN QUERY PLAN）`}
          </div>
        </Modal>
      )}
    </>
  )
}

/* ---------- 主面板 ---------- */

export default function PropertyPanel({ nodes, node, edge, edges = [], onUpdateNode, onUpdateEdgeCondition, onDelete, fieldNotes, onOpenFieldNotes, upstreamFields = [], schemasByNode, flowId, flows: flowsProp, nodeError, ...review }: Props) {
  const [viewState, setViewState] = useState<{ id: string; view: 'params' | 'input' | 'output' } | null>(null)
  const data = node?.data as RFNodeData | undefined
  const cfg = useMemo(() => data?.config || {}, [data?.config])
  const [datasources, setDatasources] = useState<{ id: number; name: string; db_type: string; tags?: string[] }[]>([])
  const [datasourcesLoading, setDatasourcesLoading] = useState(true)

  useEffect(() => {
    let alive = true
    setDatasourcesLoading(true)
    dataSourceApi
      .list()
      .then((ds) => {
        if (alive) setDatasources(ds)
      })
      .catch(() => {
        if (alive) setDatasources([])
      })
      .finally(() => {
        if (alive) setDatasourcesLoading(false)
      })
    return () => {
      alive = false
    }
  }, [])

  const patchCfg = (patch: Record<string, any>) => {
    if (node) onUpdateNode(node.id, { config: { ...cfg, ...patch } })
  }

  // Run32-A：流程级「开始」节点声明的参数（SQL 参数提取：判断已声明/一键同步）
  const startNode = useMemo(
    () => nodes.find((n) => (n.data as RFNodeData | undefined)?.nodeType === 'start'),
    [nodes],
  )
  const startParams = useMemo<StartParam[]>(
    () => (startNode?.data as RFNodeData | undefined)?.config?.params ?? [],
    [startNode],
  )
  const syncStartParams = useCallback(
    (names: string[]) => {
      if (!startNode) return
      const data = startNode.data as RFNodeData | undefined
      const existing: StartParam[] = Array.isArray(data?.config?.params) ? data.config.params : []
      const have = new Set(existing.map((p) => p.name))
      const add = names.filter((n) => !have.has(n))
      if (!add.length) return
      onUpdateNode(startNode.id, {
        config: {
          ...(data?.config ?? {}),
          params: [
            ...existing,
            ...add.map((n) => ({ name: n, type: 'string', required: false, default: null, description: '由 SQL 参数一键提取' })),
          ],
        },
      })
    },
    [startNode, onUpdateNode],
  )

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
      <NodeDirectory nodes={nodes} onFocusNode={review.onFocusNode}
        result={review.resultChanged ? undefined : review.result} />
    )
  }

  if (edge) {
    return (
      <div className="flex h-full w-[300px] shrink-0 flex-col border-l border-[var(--border)] bg-[var(--bg-panel)]">
        <div className="ds-panel-head border-b border-transparent px-4 py-3">
          <div className="flex items-center gap-2">
            <span className="flex h-5 w-5 items-center justify-center rounded-md border border-[var(--border)] bg-[var(--bg2)] text-[var(--text-3)]">
              <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
                <path d="M2 6h8M8 3.5L10.5 6 8 8.5" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </span>
            <div className="text-[13px] font-semibold text-[var(--text)]">连线属性</div>
          </div>
          <div className="mt-1.5 truncate font-mono text-[11px] text-[var(--text-3)]">
            {edge.source} → {edge.target}
          </div>
        </div>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
          <Section title="分支条件" accent="#f59e0b">
            <Segmented
              value={edge.label === '是' ? 'true' : edge.label === '否' ? 'false' : 'none'}
              options={[
                { value: 'none', label: '无条件' },
                { value: 'true', label: '是' },
                { value: 'false', label: '否' },
              ]}
              onChange={(v) => onUpdateEdgeCondition(edge.id, v === 'true' ? true : v === 'false' ? false : undefined)}
            />
          </Section>
        </div>
        <div className="border-t border-[var(--border)] p-3">
          <button onClick={onDelete} className="btn btn-danger w-full justify-center">
            删除连线
          </button>
        </div>
      </div>
    )
  }

  if (!node || !data) return null
  const nodeType = data.nodeType
  const meta = NODE_META[nodeType]
  const view = nodeType !== 'note' && viewState?.id === node.id ? viewState.view : 'params'
  const copyId = async () => {
    try {
      await navigator.clipboard.writeText(node.id)
      toast.success('已复制节点 ID')
    } catch {
      toast.error('无法复制，请手动选择节点 ID。')
    }
  }

  return (
    <div className="flex h-full w-[300px] shrink-0 flex-col border-l border-[var(--border)] bg-[var(--bg-panel)]">
      <div className="ds-panel-head flex items-center gap-2 border-b border-transparent px-4 py-3">
        <NodeIcon type={nodeType} accent={nodeAccent(nodeType)} />
        <h2 className="min-w-0 flex-1 truncate text-sm font-semibold text-(--text)" title={data.label}>{data.label || meta.label}</h2>
        {data.label && data.label !== meta.label && <span className="badge shrink-0">{meta.label}</span>}
      </div>
      {nodeType !== 'note' && (
        <div className="mx-3 mb-1 flex shrink-0 gap-1 rounded-xl border border-(--border) bg-(--bg2) p-1" role="group" aria-label="节点视图">
          {([['params', '参数'], ['input', '输入'], ['output', '输出']] as const).map(([key, label]) => (
            <button type="button" key={key} aria-pressed={view === key} onClick={() => setViewState({ id: node.id, view: key })}
              className={`flex-1 rounded-lg px-2 py-1.5 text-[13px] font-medium transition-colors motion-reduce:transition-none ${
                view === key ? 'bg-(--bg1) text-(--text-info) shadow-sm' : 'text-(--text-2) hover:text-(--text)'
              }`}>{label}</button>
          ))}
        </div>
      )}
      {view !== 'params' && (
        <NodeDataPanel key={`${node.id}-${view}`} {...review} node={node} nodes={nodes} edges={edges} view={view} />
      )}
      {/* 切换节点时内容淡入（80ms；prefers-reduced-motion 下全局静默） */}
      <div
        key={node.id}
        hidden={view !== 'params'}
        className="ds-fade-in min-h-0 flex-1 space-y-4 overflow-y-auto p-4"
        style={{ animationDuration: '80ms' }}
      >
        {nodeError && review.onInspectNode && (
          <button type="button" onClick={() => review.onInspectNode?.(node.id)}
            className="flex w-full items-center justify-between rounded-lg border border-(--danger)/30 bg-(--danger-soft) px-3 py-2 text-[13px] font-medium text-(--text-danger)">
            <span>运行失败</span><span>查看错误 →</span>
          </button>
        )}
        <Section title="基本信息" accent="#3b82f6">
          <div className="flex items-center gap-2 text-[13px] text-(--text-2)">
            <span className="shrink-0">ID</span>
            <code className="min-w-0 flex-1 select-all truncate" title={node.id}>{node.id}</code>
            <button type="button" className="btn btn-ghost shrink-0" onClick={copyId} aria-label="复制节点 ID">复制</button>
          </div>
          <Input label="显示名称" value={data?.label} onChange={(v) => node && onUpdateNode(node.id, { label: v })} />
          {/* Run32-C：节点禁用开关（ON=已禁用；禁用 = 引擎跳过执行、输出空帧，下游照常运行） */}
          <Field label="禁用此节点" hint="开启后引擎跳过该节点，输出空帧（排查数据流时临时停用，不切断连线）">
            <Toggle checked={data?.disabled === true} onChange={(v) => node && onUpdateNode(node.id, { disabled: v })} />
          </Field>
        </Section>

        <Section title="节点配置" accent={meta.color}>
          {nodeType === 'start' && <StartEditor cfg={cfg} patchCfg={patchCfg} />}

          {nodeType === 'sql_source' && (
            <SqlSourceEditor
              cfg={cfg}
              patchCfg={patchCfg}
              datasources={datasources}
              datasourcesLoading={datasourcesLoading}
              startParams={startParams}
              // 无「开始」节点时不下发同步回调 → 按钮禁用（避免点了没效果）
              onSyncStartParams={startNode ? syncStartParams : undefined}
            />
          )}

          {nodeType === 'http_source' && <HttpSourceEditor cfg={cfg} patchCfg={patchCfg} />}

          {nodeType === 'csv_source' && <CsvSourceEditor cfg={cfg} patchCfg={patchCfg} />}

          {nodeType === 'excel_source' && node && <ExcelSourceEditor key={node.id} nodeId={node.id} cfg={cfg} patchCfg={patchCfg} />}

          {nodeType === 'form_source' && <FormSourceEditor cfg={cfg} patchCfg={patchCfg} />}

          {nodeType === 'note' && (
            <>
              <TextArea
                label="便签内容"
                value={cfg.text}
                onChange={(v) => patchCfg({ text: v })}
                rows={6}
                placeholder="写点备注：数据口径、待办、说明…（便签不参与数据流执行）"
              />
              <Field label="底色" hint="画布显示用样式，不影响流程执行">
                <div className="flex gap-1.5">
                  {Object.entries(NOTE_COLORS).map(([key, c]) => (
                    <button
                      key={key}
                      type="button"
                      data-note-color={key}
                      title={c.name}
                      onClick={() => patchCfg({ color: key })}
                      className={`h-7 w-7 rounded-md border transition-transform hover:scale-105 ${
                        (cfg.color || 'yellow') === key ? 'ring-2 ring-[#f59e0b] ring-offset-1 ring-offset-[#1c1c1f]' : ''
                      }`}
                      style={{ backgroundColor: c.bg, borderColor: c.border }}
                      aria-label={`底色：${c.name}`}
                    />
                  ))}
                </div>
              </Field>
              <SelectField
                label="字号"
                value={cfg.font_size || 'md'}
                options={Object.keys(NOTE_FONT_SIZES)}
                onChange={(v) => patchCfg({ font_size: v })}
                optionLabels={Object.fromEntries(Object.entries(NOTE_FONT_SIZES).map(([k, v]) => [k, v.name]))}
              />
              {/* M4：便签宽度可配（默认 224，范围 160-480），存 config.width 随 DSL 持久化 */}
              <Field label="宽度" hint="160–480 px，刷新后保持">
                <Input
                  value={cfg.width ?? NOTE_WIDTH_DEFAULT}
                  onChange={(v) => patchCfg({ width: clampNoteWidth(Number(v)) })}
                  type="number"
                />
              </Field>
              <Field label="图标" hint="便签左上角显示（点预设或自定义输入；再点已选中的预设可清除）">
                <div className="flex flex-wrap gap-1">
                  {NOTE_ICONS.map((it) => (
                    <button
                      key={it.emoji}
                      type="button"
                      data-note-icon={it.emoji}
                      title={it.name}
                      aria-label={`图标：${it.name}`}
                      onClick={() => patchCfg({ icon: cfg.icon === it.emoji ? '' : it.emoji })}
                      className={`flex h-7 w-7 items-center justify-center rounded-md border text-[15px] leading-none transition-transform hover:scale-105 ${
                        cfg.icon === it.emoji
                          ? 'border-[#f59e0b] ring-2 ring-[#f59e0b]/40'
                          : 'border-[var(--border)] bg-[var(--bg-card)] hover:border-[var(--text-3)]'
                      }`}
                    >
                      {it.emoji}
                    </button>
                  ))}
                </div>
                <div className="mt-2 flex items-center gap-1.5">
                  <input
                    data-testid="note-icon-input"
                    className="input h-8 flex-1 text-sm"
                    placeholder="自定义图标…"
                    value={cfg.icon ?? ''}
                    onChange={(e) => patchCfg({ icon: e.target.value })}
                  />
                  {cfg.icon ? (
                    <button
                      type="button"
                      onClick={() => patchCfg({ icon: '' })}
                      className="shrink-0 rounded-md border border-[var(--border)] bg-[var(--bg-card)] px-2 py-1 text-[11px] text-[var(--text-3)] transition-colors hover:text-[var(--text)]"
                    >
                      清除
                    </button>
                  ) : null}
                </div>
              </Field>
            </>
          )}

          {nodeType === 'join' && (
            <JoinEditor nodeId={node.id} cfg={cfg} patchCfg={patchCfg} nodes={nodes} edges={edges} datasources={datasources}
              fieldsFor={id => schemasByNode?.[id]?.length ? schemasByNode[id].map(col => col.name) : review.inferFields(id)} />
          )}

          {nodeType === 'transform' && (
            <TransformEditor cfg={cfg} patchCfg={patchCfg} nodeId={node!.id} edges={edges} schemasByNode={schemasByNode} aggregateFields={upstreamFields} />
          )}

          {nodeType === 'window' && (
            <WindowEditor cfg={cfg} patchCfg={patchCfg} upstreamFields={upstreamFields ?? []} />
          )}

          {nodeType === 'subflow' && (
            <SubflowEditor key={`${flowId}-${node.id}`} cfg={cfg} patchCfg={patchCfg} flows={flowsProp} flowId={flowId} />
          )}

          {nodeType === 'branch' && (
            <>
              <TextArea
                label="条件表达式（逐条记录求值）"
                value={cfg.condition}
                onChange={(v) => patchCfg({ condition: v })}
                rows={4}
                placeholder="输入 @ 引用字段"
                hint="可引用记录字段与「开始」节点参数；支持比较/算术/布尔运算。"
              />
              {['是', '否'].map(label => edges.some(e => e.source === node.id && e.label === label)
                ? null : <p key={label} className="text-[13px] text-(--text-warn)">缺少「{label}」分支连线</p>)}
            </>
          )}

          {nodeType === 'union' && <UnionEditor cfg={cfg} patchCfg={patchCfg} />}

          {nodeType === 'constant' && <ConstantEditor cfg={cfg} patchCfg={patchCfg} />}

          {nodeType === 'script' && <ScriptEditor cfg={cfg} patchCfg={patchCfg} nodeError={nodeError} />}

          {nodeType === 'validate' && (
            <ValidateEditor cfg={cfg} patchCfg={patchCfg} upstreamFields={upstreamFields} />
          )}

          {nodeType === 'output' && (
            <OutputEditor cfg={cfg} patchCfg={patchCfg} upstreamFields={upstreamFields} />
          )}

          {nodeType === 'chart' && (
            <ChartEditor cfg={cfg} patchCfg={patchCfg} nodes={nodes} edges={edges} nodeId={node!.id} />
          )}

          {nodeType === 'notify' && (
            <NotifyEditor cfg={cfg} patchCfg={patchCfg} upstreamFields={upstreamFields} />
          )}
        </Section>

        {/* 字段字典：本节点用到的字段的中文备注（问题9c：编辑时也能看懂字段含义） */}
        {relevantNotes.length > 0 && (
          <div className="rounded-md border border-[var(--border)] bg-[var(--bg-card)] p-3">
            <div className="label !mb-1.5">字段备注（中文名）</div>
            <div className="space-y-1">
              {relevantNotes.map(([f, note]) => (
                <div key={f} className="flex items-baseline gap-2 text-[11px]">
                  <span className="shrink-0 font-mono text-[var(--text-info)]">{f}</span>
                  <span className="truncate text-[var(--text-2)]" title={note}>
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
      <div hidden={view !== 'params'} className="border-t border-[var(--border)] bg-[color-mix(in_srgb,var(--bg2)_40%,transparent)] p-3">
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
      {params.map((p, i) => (
        <div key={i} className="rounded-md border border-[var(--border)] bg-[var(--bg-card)] p-2.5">
          <div className="mb-2 flex items-center gap-1.5">
            <input
              className={`input flex-1 font-mono text-xs ${!p.name.trim() ? 'input-danger' : ''}`}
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
            <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text-2)]">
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

/* ---------- SQL 节点：示例数据（mock）模式编辑器（W8：无库跑通流程） ---------- */

const MOCK_TYPES = ['string', 'number', 'date', 'bool']

function MockEditor({ cfg, patchCfg }: { cfg: Record<string, any>; patchCfg: (p: Record<string, any>) => void }) {
  const enabled = (cfg.mock_rows ?? 0) > 0
  const columns: { name: string; type: string }[] = cfg.mock_columns ?? []

  const updateCol = (i: number, patch: Partial<{ name: string; type: string }>) => {
    const next = columns.map((c, idx) => (idx === i ? { ...c, ...patch } : c))
    patchCfg({ mock_columns: next })
  }
  const removeCol = (i: number) => patchCfg({ mock_columns: columns.filter((_, idx) => idx !== i) })
  const addCol = () =>
    patchCfg({ mock_columns: [...columns, { name: `col${columns.length + 1}`, type: 'string' }] })

  return (
    <div className="rounded-md border border-[var(--border)] bg-[var(--bg2)] p-2.5">
      <div className="flex items-center justify-between">
        <span className="label !mb-0">试运行用示例数据</span>
        <span data-testid="mock-toggle">
          <Toggle checked={enabled} onChange={(v) => patchCfg({ mock_rows: v ? 10 : 0 })} title="开启后试运行/发布不连接数据库，按字段字典生成 N 行假数据" />
        </span>
      </div>
      {enabled && (
        <div className="mt-2 space-y-2">
          <Input
            label="行数"
            value={cfg.mock_rows}
            onChange={(v) => patchCfg({ mock_rows: Math.max(1, Math.floor(Number(v) || 1)) })}
            type="number"
            hint="不连数据库生成 N 行示例数据；同流程同节点每次结果一致（种子 = 流程+节点），可复现。"
          />
          <div className="flex items-center justify-between">
            <span className="label !mb-0">字段字典</span>
            <button onClick={addCol} className="btn px-2 py-1 text-[11px]">
              + 添加字段
            </button>
          </div>
          {columns.length === 0 && (
            <div className="text-[13px] text-(--text-2)">自动读取 SELECT 字段</div>
          )}
          {columns.map((c, i) => (
            <div key={i} className="flex items-center gap-1.5">
              <input
                className="input min-w-0 flex-1 font-mono text-xs"
                placeholder="字段名"
                value={c.name ?? ''}
                onChange={(e) => updateCol(i, { name: e.target.value })}
              />
              <Select value={c.type ?? 'string'} options={MOCK_TYPES} onChange={(v) => updateCol(i, { type: v })} mono />
              <button onClick={() => removeCol(i)} className="btn btn-danger px-2 py-1 text-[11px]" title="删除字段">
                删除
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

/* ---------- 连接节点：左右表选择 ---------- */

function JoinEditor({
  nodeId,
  fieldsFor,
  cfg,
  patchCfg,
  nodes,
  edges,
  datasources,
}: {
  nodeId: string
  fieldsFor: (id: string) => string[]
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  nodes: Node[]
  edges: Edge[]
  datasources: { id: number; name: string }[]
}) {
  const list = useId()
  const connected = new Set(edges.filter(e => e.target === nodeId).map(e => e.source))
  const nodeOptions = nodes
    .filter(n => n.id !== nodeId && n.data.nodeType !== 'note')
    .sort((a, b) => Number(connected.has(b.id)) - Number(connected.has(a.id)))
    .map((n) => {
      const d = n.data as RFNodeData
      // P1-1：选项显示「显示名（类型）」，内部 id 只做 value，不裸露给用户
      const label = d.label || NODE_META[d.nodeType]?.label || '未知节点'
      return { id: n.id, label: `${label}（${NODE_META[d.nodeType]?.label ?? '节点'}）${connected.has(n.id) ? '' : ' · 未连接'}` }
    })
  const nodeLabels = Object.fromEntries(nodeOptions.map((o) => [o.id, o.label]))

  // F5：左右两侧沿入边回溯「最终数据源」，识别跨库/跨源连接
  const byId = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes])
  const srcInfo = useMemo(() => {
    const left = traceUpstreamSource(cfg.left_node, byId, edges, datasources)
    const right = traceUpstreamSource(cfg.right_node, byId, edges, datasources)
    const resolvable = !!(cfg.left_node && cfg.right_node && left && right)
    // 两侧都解析到同一数据源 → 单库连接，零干扰不提示
    const sameSource =
      resolvable &&
      left!.kind === 'datasource' &&
      right!.kind === 'datasource' &&
      left!.id === right!.id
    return { left, right, resolvable, sameSource }
  }, [cfg.left_node, cfg.right_node, byId, edges, datasources])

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

      {cfg.left_node && !connected.has(cfg.left_node) && <p className="text-[13px] text-(--text-warn)">左表尚未连接</p>}
      {cfg.right_node && !connected.has(cfg.right_node) && <p className="text-[13px] text-(--text-warn)">右表尚未连接</p>}
      {cfg.left_node && cfg.left_node === cfg.right_node && <p className="text-[13px] text-(--text-warn)">左右表指向同一节点</p>}
      {srcInfo.resolvable && !srcInfo.sameSource && (
        <div
          data-testid="join-cross-source-warning"
          className="rounded-md border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-2.5 py-2"
        >
          <div className="text-[11px] leading-relaxed text-[var(--text-warn)]">
            ⚠ 跨库/跨源连接：字段名冲突与类型差异可能导致结果异常，建议先转换统一
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <span className="badge badge-blue" title="左表最终数据源">
              左 · {srcInfo.left!.name}
            </span>
            <span className="text-[10px] text-[var(--text-3)]">×</span>
            <span className="badge badge-amber" title="右表最终数据源">
              右 · {srcInfo.right!.name}
            </span>
          </div>
        </div>
      )}

      <SelectField
        label="连接类型"
        value={cfg.join_type}
        options={['inner', 'left', 'right', 'full', 'cross']}
        optionLabels={{
          inner: '内连接 INNER（只留匹配行）',
          left: '左连接 LEFT（保留左表全部）',
          right: '右连接 RIGHT（保留右表全部）',
          full: '全连接 FULL（左右未命中均保留）',
          cross: '笛卡尔积 CROSS（左行×右行）',
        }}
        onChange={(v) => patchCfg({ join_type: v })}
      />
      <div className="grid grid-cols-2 gap-2">
        {(['left', 'right'] as const).map(side => {
          const id = cfg[`${side}_node`]
          const key = `${side}_key`
          const label = side === 'left' ? '左表关联字段' : '右表关联字段'
          return (
            <Field key={side} label={label}>
              <input className="input w-full" aria-label={label} value={cfg[key] ?? ''} list={list + side}
                placeholder="选择字段" onChange={e => patchCfg({ [key]: e.target.value })} />
              <datalist id={list + side}>
                {id && fieldsFor(id).map(field => <option key={field} value={field} />)}
              </datalist>
            </Field>
          )
        })}
      </div>
      {cfg.join_type === 'cross' && (
        <Input
          label="行数上限"
          value={cfg.max_rows ?? 10000}
          onChange={(v) => patchCfg({ max_rows: Math.max(0, Number(v) || 0) })}
          type="number"
          mono
          hint="笛卡尔积结果行数上限（0 = 不限，默认 10000），超出截断并提示"
          testid="join-max-rows"
        />
      )}
      <Input label="右表字段前缀（可选）" value={cfg.right_prefix} onChange={(v) => patchCfg({ right_prefix: v })} mono placeholder="如 inv_" hint="留空时：与左表重名字段自动加 r_ 前缀，重命名后仍冲突追加 _2 序号；join key 列不输出。" />
    </>
  )
}

/* ---------- 转换节点 ---------- */

const OP_OPTIONS = ['filter', 'map', 'aggregate', 'dedup', 'compute', 'sort', 'limit', 'sample', 'pivot', 'unpivot', 'flatten', 'fill', 'conditional', 'split_rows', 'rolling', 'reindex']
const OP_LABELS: Record<string, string> = {
  filter: '过滤 filter',
  map: '字段映射 map',
  aggregate: '聚合 aggregate',
  dedup: '去重 dedup',
  compute: '字段计算 compute',
  sort: '排序 sort',
  limit: '分页 limit',
  sample: '随机抽样 sample',
  pivot: '行转列 pivot',
  unpivot: '列转行 unpivot',
  flatten: '展开嵌套 flatten',
  fill: '空值填充 fill',
  conditional: '条件赋值 conditional',
  split_rows: '分列展开 split_rows',
  rolling: '滑动窗口 rolling',
  reindex: '分组重编号 reindex',
}

/* Run60-A：聚合函数白名单（与 backend/app/engine/dsl.py Aggregation.func 对齐） */
const AGG_FUNCS = [
  'sum', 'avg', 'min', 'max', 'count', 'count_distinct',
  'median', 'percentile', 'string_agg', 'first', 'last', 'array_agg',
  'variance', 'stddev', 'mode', 'skew', 'kurtosis', 'product',
]
const AGG_FUNC_LABELS: Record<string, string> = {
  sum: '求和 sum',
  avg: '平均 avg',
  min: '最小 min',
  max: '最大 max',
  count: '计数 count（非空行数）',
  count_distinct: '去重计数 count_distinct',
  median: '中位数 median',
  percentile: '分位数 percentile（需 p 值）',
  string_agg: '拼接 string_agg（需分隔符）',
  first: '首值 first（配合排序）',
  last: '尾值 last（配合排序）',
  array_agg: '收集列表 array_agg',
  variance: '样本方差 variance（ddof=1）',
  stddev: '样本标准差 stddev（ddof=1）',
  mode: '众数 mode（最频繁值）',
  skew: '偏度 skew（< 0 左偏，> 0 右偏）',
  kurtosis: '峰度 kurtosis（Fisher，正态=0）',
  product: '连乘 product',
}

/* Run60-A：聚合节点表格式配置面板（字段 / 函数 / 别名 + 函数专属参数） */
function AggregatePanel({ cfg, patchCfg, fields, sample }: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  fields: string[]
  sample: { name: string; type: string }[]
}) {
  const listId = useId()
  const columns = [...new Set(fields.filter((name) => typeof name === 'string' && name.trim()))]
  const types = new Map(sample.map((c) => [c.name, c.type] as const))
  const groups: string[] = cfg.group_by ?? []
  const available = columns.filter((name) => name === name.trim() && !name.includes(',') && !groups.includes(name))
  // 输入中保留末尾的逗号，配置仍只保存非空分组字段。
  const [groupDraft, setGroupDraft] = useState<string | null>(null)
  const aggs = (cfg.aggregations ?? []) as Array<Record<string, any>>
  const setAgg = (i: number, p: Record<string, any>) => {
    const next = aggs.map((a, idx) => (idx === i ? { ...a, ...p } : a))
    patchCfg({ aggregations: next })
  }
  const addAgg = () => patchCfg({ aggregations: [...aggs, { field: '', func: 'sum', as: '' }] })
  const removeAgg = (i: number) => patchCfg({ aggregations: aggs.filter((_, idx) => idx !== i) })
  return (
    <div className="space-y-2">
      <datalist id={listId}>
        {columns.map((name) => (
          <option key={name} value={name} label={types.get(name) ? `${name} · ${types.get(name)}` : name} />
        ))}
      </datalist>
      <Field label="分组字段" hint="可用逗号分隔多个字段，留空汇总全表">
        <div className="flex items-center gap-1.5">
          <input
            aria-label="分组字段"
            className="input min-w-0 flex-1 font-mono text-xs"
            placeholder="全表汇总"
            value={groupDraft ?? groups.join(',')}
            onChange={(e) => {
              const raw = e.target.value
              setGroupDraft(raw)
              patchCfg({ group_by: raw.split(',').map((s) => s.trim()).filter(Boolean) })
            }}
            onBlur={() => setGroupDraft(null)}
          />
          {available.length > 0 && (
            <Select
              value=""
              options={available}
              placeholder="添加分组列"
              onChange={(name) => patchCfg({ group_by: [...groups, name] })}
            />
          )}
        </div>
      </Field>
      <div>
        <div className="mb-1.5 flex items-center justify-between">
          <span className="label !mb-0">聚合项</span>
          <button onClick={addAgg} className="btn px-2 py-1 text-[11px]">+ 添加聚合</button>
        </div>
        {aggs.length === 0 && <p className="text-[13px] text-(--text-warn)">缺少聚合项</p>}
        <div className="space-y-1.5">
          {aggs.map((a, i) => (
            <div key={i} className="rounded-md border border-[var(--border)] bg-[var(--bg-card)] p-2">
              <div className="flex items-center gap-1.5">
                <input
                  className="input min-w-0 flex-1 font-mono text-xs"
                  aria-label={`聚合字段 ${i + 1}`}
                  list={columns.length ? listId : undefined}
                  placeholder={columns.length ? '选择或输入字段' : '字段名'}
                  value={a.field ?? ''}
                  onChange={(e) => setAgg(i, { field: e.target.value })}
                />
                <Select
                  value={a.func ?? 'sum'}
                  options={AGG_FUNCS}
                  optionLabels={AGG_FUNC_LABELS}
                  onChange={(v) => setAgg(i, { func: v })}
                  mono
                />
                <button onClick={() => removeAgg(i)} className="btn btn-danger px-2 py-1 text-[11px]" title="删除聚合">删</button>
              </div>
              <input
                className="input mt-1.5 w-full text-xs"
                placeholder="输出别名（可选，默认 func_字段）"
                value={a.as ?? ''}
                onChange={(e) => setAgg(i, { as: e.target.value })}
              />
              {a.func === 'percentile' && (
                <div className="mt-1.5 grid grid-cols-2 items-center gap-1.5">
                  <span className="text-[13px] text-(--text-2)">分位点（0–100）</span>
                  <input
                    type="number"
                    min={0}
                    max={100}
                    className="input text-xs"
                    value={a.percentile_p ?? 50}
                    onChange={(e) => setAgg(i, { percentile_p: Number(e.target.value) })}
                  />
                </div>
              )}
              {a.func === 'string_agg' && (
                <div className="mt-1.5 grid grid-cols-2 items-center gap-1.5">
                  <span className="text-[13px] text-(--text-2)">分隔符</span>
                  <input
                    className="input text-xs"
                    value={a.separator ?? ','}
                    onChange={(e) => setAgg(i, { separator: e.target.value })}
                  />
                </div>
              )}
              {(a.func === 'first' || a.func === 'last') && (
                <div className="mt-1.5 space-y-1">
                  <div className="text-[13px] text-(--text-2)">组内排序</div>
                  {((a.order_by ?? []) as Array<Record<string, any>>).map((s: Record<string, any>, j: number) => (
                    <div key={j} className="flex items-center gap-1.5">
                      <input
                        className="input min-w-0 flex-1 font-mono text-xs"
                        list={columns.length ? listId : undefined}
                        placeholder="排序字段"
                        value={s.field ?? ''}
                        onChange={(e) => {
                          const next = [...((a.order_by ?? []) as Array<Record<string, any>>)]
                          next[j] = { ...s, field: e.target.value }
                          setAgg(i, { order_by: next })
                        }}
                      />
                      <Select
                        value={s.order ?? 'asc'}
                        options={['asc', 'desc']}
                        optionLabels={{ asc: '升序', desc: '降序' }}
                        onChange={(v) => {
                          const next = [...((a.order_by ?? []) as Array<Record<string, any>>)]
                          next[j] = { ...s, order: v }
                          setAgg(i, { order_by: next })
                        }}
                      />
                      <button
                        onClick={() => setAgg(i, { order_by: ((a.order_by ?? []) as Array<Record<string, any>>).filter((_: any, idx: number) => idx !== j) })}
                        className="btn btn-danger px-2 py-1 text-[11px]"
                      >
                        删
                      </button>
                    </div>
                  ))}
                  <button
                    onClick={() => setAgg(i, { order_by: [...((a.order_by ?? []) as Array<Record<string, any>>), { field: '', order: 'asc' }] })}
                    className="btn w-full justify-center"
                  >
                    + 添加排序字段
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

function TransformEditor({
  cfg,
  patchCfg,
  nodeId,
  edges,
  schemasByNode,
  aggregateFields,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  nodeId?: string
  edges?: Edge[]
  schemasByNode?: Record<string, { name: string; type: string }[]>
  aggregateFields: string[]
}) {
  const op = cfg.operation ?? 'filter'
  const ruleKey = op === 'filter' ? 'rules' : op === 'map' ? 'fields' : 'expressions'
  const sortFields = useId()

  // C6：上游节点试运行结果缓存的字段列表（含本节点输出，compute 后一条可引用前一条产出的字段）
  const upstreamFields = useMemo(() => {
    const out = [...aggregateFields]
    const collect = (nid: string) => {
      const schema = schemasByNode?.[nid]
      if (schema) for (const c of schema) if (!out.includes(c.name)) out.push(c.name)
    }
    if (nodeId) {
      for (const e of edges ?? []) if (e.target === nodeId) collect(e.source)
      collect(nodeId)
    }
    return out
  }, [aggregateFields, edges, nodeId, schemasByNode])

  const exprHelper = useMemo(
    () => ({ fields: upstreamFields, functions: EXPR_FUNCTIONS }),
    [upstreamFields]
  )

  return (
    <>
      <SelectField label="操作" value={op} options={OP_OPTIONS} optionLabels={OP_LABELS} onChange={(v) => patchCfg({ operation: v })} testid="transform-op-select" />

      {['filter', 'map', 'compute'].includes(op) && (
        <TransformRules
          key={op}
          operation={op}
          rows={cfg[ruleKey] ?? []}
          fields={aggregateFields}
          functions={EXPR_FUNCTIONS}
          onChange={rows => patchCfg({ [ruleKey]: rows })}
          renderJson={onValidity => (
            <JsonArea
              label={op === 'filter' ? '过滤规则' : op === 'map' ? '字段映射' : '计算表达式'}
              value={cfg[ruleKey] ?? []}
              onChange={rows => patchCfg({ [ruleKey]: rows })}
              onRulesValidity={onValidity}
              rows={7}
              placeholder={op === 'filter' ? '[{"expr":"stock < 20"}]'
                : op === 'map' ? '[{"field":"product_id","as":"productId","cast":"int"}]'
                : '[{"as":"stock_value","expr":"stock * cost_price"}]'}
              expr={op === 'map' ? undefined : exprHelper}
            />
          )}
        />
      )}

      {op === 'aggregate' && (
        <AggregatePanel
          key={nodeId}
          cfg={cfg}
          patchCfg={patchCfg}
          fields={aggregateFields}
          sample={(edges ?? []).filter((e) => e.target === nodeId).flatMap((e) => schemasByNode?.[e.source] ?? [])}
        />
      )}

      {op === 'dedup' && (
        <DedupEditor cfg={cfg} patchCfg={patchCfg} />
      )}

      {op === 'sort' && (
        <div className="space-y-2">
          <datalist id={sortFields}>{aggregateFields.map(f => <option key={f} value={f} />)}</datalist>
          {(cfg.sort_by ?? []).map((s: { field: string; order: string }, i: number) => (
            <div key={i} className="flex items-center gap-1.5">
              <input
                className="input min-w-0 flex-1"
                list={sortFields}
                aria-label={`排序字段 ${i + 1}`}
                placeholder="选择字段"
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
                className="btn btn-ghost px-2 py-1 text-(--text-danger)"
                aria-label={`删除排序字段 ${i + 1}`}
              >
                删除
              </button>
            </div>
          ))}
          <button onClick={() => patchCfg({ sort_by: [...(cfg.sort_by ?? []), { field: '', order: 'asc' }] })} className="btn w-full justify-center">
            + 添加排序字段
          </button>
        </div>
      )}

      {op === 'limit' && (
        <div className="grid grid-cols-2 gap-2">
          <Input label="条数 limit" value={cfg.limit} onChange={(v) => patchCfg({ limit: Number(v) || 0 })} type="number" />
          <Input label="跳过 offset" value={cfg.offset} onChange={(v) => patchCfg({ offset: Number(v) || 0 })} type="number" />
        </div>
      )}

      {op === 'sample' && (
        <SampleEditor cfg={cfg} patchCfg={patchCfg} />
      )}

      {op === 'pivot' && (
        <PivotEditor cfg={cfg} patchCfg={patchCfg} upstreamFields={upstreamFields} />
      )}

      {op === 'unpivot' && (
        <UnpivotEditor cfg={cfg} patchCfg={patchCfg} upstreamFields={upstreamFields} />
      )}
      {op === 'flatten' && (
        <FlattenEditor cfg={cfg} patchCfg={patchCfg} />
      )}
      {op === 'fill' && (
        <FillEditor cfg={cfg} patchCfg={patchCfg} upstreamFields={upstreamFields} />
      )}
      {op === 'conditional' && (
        <ConditionalEditor cfg={cfg} patchCfg={patchCfg} upstreamFields={upstreamFields} />
      )}
      {op === 'split_rows' && (
        <SplitRowsEditor cfg={cfg} patchCfg={patchCfg} upstreamFields={upstreamFields} />
      )}
      {op === 'rolling' && (
        <RollingPanel cfg={cfg} patchCfg={patchCfg} upstreamFields={upstreamFields} />
      )}
      {op === 'reindex' && (
        <ReindexEditor cfg={cfg} patchCfg={patchCfg} />
      )}
    </>
  )
}

/* ---------- Run63-A：滑动窗口 rolling 参数面板 ---------- */

const ROLLING_FUNC_OPTIONS = ['moving_avg', 'moving_sum', 'moving_count']
const ROLLING_FUNC_LABELS: Record<string, string> = {
  moving_avg: '移动平均 moving_avg',
  moving_sum: '移动求和 moving_sum',
  moving_count: '移动计数 moving_count',
}

function RollingPanel({
  cfg,
  patchCfg,
  upstreamFields,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  upstreamFields: string[]
}) {
  const rollingFunc = cfg.rolling_func ?? 'moving_avg'
  const rollingField = cfg.rolling_field ?? ''
  const rollingWindow = cfg.rolling_window ?? 7
  const rollingMinPeriods = cfg.rolling_min_periods ?? 1

  return (
    <div className='space-y-2'>
      <SelectField
        label='聚合函数'
        value={rollingFunc}
        options={ROLLING_FUNC_OPTIONS}
        optionLabels={ROLLING_FUNC_LABELS}
        onChange={(v) => patchCfg({ rolling_func: v })}
        testid='rolling-func'
      />
      <FieldPicker
        label='聚合字段'
        value={rollingField}
        onChange={(v) => patchCfg({ rolling_field: v })}
        options={upstreamFields}
        placeholder='如 amount'
        hint='数值字段，窗口内跳过 None'
      />
      <div className='grid grid-cols-2 gap-2'>
        <Input
          label='窗口大小 window'
          value={rollingWindow}
          onChange={(v) => patchCfg({ rolling_window: Math.max(1, Number(v) || 7) })}
          type='number'
          mono
          testid='rolling-window'
          hint='行数，含当前行，向前取 N 行'
        />
        <Input
          label='最少非空数 min_periods'
          value={rollingMinPeriods}
          onChange={(v) => patchCfg({ rolling_min_periods: Math.max(1, Number(v) || 1) })}
          type='number'
          mono
          testid='rolling-min-periods'
          hint='不足时输出 None'
        />
      </div>
    </div>
  )
}

/* ---------- Run60-D：dedup 保留策略编辑器 ---------- */

const DEDUP_STRATEGY_OPTIONS = ['first', 'last']
const DEDUP_STRATEGY_LABELS: Record<string, string> = {
  first: '保留首行 first',
  last: '保留尾行 last',
}

function DedupEditor({
  cfg,
  patchCfg,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
}) {
  const strategy = cfg.dedup_strategy ?? 'first'
  const orderBy: { field: string; order: string }[] = cfg.dedup_order_by ?? []
  return (
    <div className="space-y-2">
      <Input label="去重字段" hint="可用逗号分隔多个字段，留空按整行去重" value={(cfg.dedup_on || []).join(',')} onChange={(v) => patchCfg({ dedup_on: v.split(',').map((s: string) => s.trim()).filter(Boolean) })} mono />
      <SelectField
        label="保留策略"
        value={strategy}
        options={DEDUP_STRATEGY_OPTIONS}
        optionLabels={DEDUP_STRATEGY_LABELS}
        onChange={(v) => patchCfg({ dedup_strategy: v })}
        testid="dedup-strategy"
      />
      {strategy === 'last' && (
        <div className="space-y-2">
          <div className="text-[13px] font-medium text-(--text-2)">排序依据（可选）</div>
          {(orderBy as { field: string; order: string }[]).map((s: { field: string; order: string }, i: number) => (
            <div key={i} className="flex items-center gap-1.5">
              <input
                className="input flex-1 font-mono text-xs"
                placeholder="字段名"
                value={s.field}
                onChange={(e) => {
                  const next = [...orderBy]
                  next[i] = { ...s, field: e.target.value }
                  patchCfg({ dedup_order_by: next })
                }}
              />
              <Select
                value={s.order}
                options={['asc', 'desc']}
                onChange={(v) => {
                  const next = [...orderBy]
                  next[i] = { ...s, order: v }
                  patchCfg({ dedup_order_by: next })
                }}
                optionLabels={{ asc: '升序', desc: '降序' }}
              />
              <button
                onClick={() => patchCfg({ dedup_order_by: orderBy.filter((_: any, idx: number) => idx !== i) })}
                className="btn btn-danger px-2 py-1 text-[11px]"
              >
                删
              </button>
            </div>
          ))}
          <button onClick={() => patchCfg({ dedup_order_by: [...orderBy, { field: '', order: 'asc' }] })} className="btn w-full justify-center">
            + 添加排序字段
          </button>
        </div>
      )}
    </div>
  )
}

/* ---------- Run59-A：行转列 pivot / 列转行 unpivot 参数面板 ---------- */

const PIVOT_AGG_OPTIONS = ['sum', 'avg', 'count', 'min', 'max']
const PIVOT_AGG_LABELS: Record<string, string> = {
  sum: '求和 sum',
  avg: '平均 avg',
  count: '计数 count',
  min: '最小值 min',
  max: '最大值 max',
}

function PivotEditor({
  cfg,
  patchCfg,
  upstreamFields,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  upstreamFields: string[]
}) {
  let err: string | null = null
  if (!(cfg.pivot_field ?? '').trim()) err = '需要选择做列头的字段（pivot_field）'
  else if (!(cfg.value_field ?? '').trim()) err = '需要选择做值的字段（value_field）'
  return (
    <div className="space-y-2">
      <div className="grid grid-cols-2 gap-2">
        <Input
          label="分组字段（逗号分隔）"
          value={(cfg.group_by || []).join(',')}
          onChange={(v) => patchCfg({ group_by: v.split(',').map((s: string) => s.trim()).filter(Boolean) })}
          mono
          hint="保留列，可留空（全表单组）"
          testid="pivot-group-by"
        />
        <SelectField
          label="聚合方式"
          value={cfg.agg ?? 'sum'}
          options={PIVOT_AGG_OPTIONS}
          optionLabels={PIVOT_AGG_LABELS}
          onChange={(v) => patchCfg({ agg: v })}
          testid="pivot-agg"
        />
      </div>
      <FieldPicker
        label="做列头的字段"
        value={cfg.pivot_field ?? ''}
        onChange={(v) => patchCfg({ pivot_field: v })}
        options={upstreamFields}
        placeholder="如 month"
        hint="其唯一值成为新列名"
      />
      <FieldPicker
        label="做值的字段"
        value={cfg.value_field ?? ''}
        onChange={(v) => patchCfg({ value_field: v })}
        options={upstreamFields}
        placeholder="如 amount"
        hint="按聚合方式填充单元格"
      />
      {err && (
        <div className="flex items-center gap-1 text-[11px] text-[var(--text-danger)]" data-testid="pivot-error">
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none" className="shrink-0">
            <circle cx="5" cy="5" r="4" stroke="currentColor" strokeWidth="1.1" />
            <path d="M5 3v2.4" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" />
            <circle cx="5" cy="7" r="0.7" fill="currentColor" />
          </svg>
          {err}
        </div>
      )}
    </div>
  )
}

function UnpivotEditor({
  cfg,
  patchCfg,
  upstreamFields,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  upstreamFields: string[]
}) {
  const valueFields = cfg.value_fields ?? []
  const [draft, setDraft] = useState('')
  const commitDraft = () => {
    const parts = draft.split(',').map((s: string) => s.trim()).filter(Boolean)
    if (parts.length === 0) return
    const next = [...valueFields]
    for (const p of parts) if (!next.includes(p)) next.push(p)
    patchCfg({ value_fields: next })
    setDraft('')
  }
  let err: string | null = null
  if (valueFields.length === 0) err = '需要选择要展开的字段（value_fields）'
  return (
    <div className="space-y-2">
      <Input
        label="保留字段（逗号分隔，可留空）"
        value={(cfg.id_fields || []).join(',')}
        onChange={(v) => patchCfg({ id_fields: v.split(',').map((s: string) => s.trim()).filter(Boolean) })}
        mono
        hint="每行展开时原样透传"
        testid="unpivot-id-fields"
      />
      <div className="space-y-1">
        <div className="text-[11px] font-medium text-[var(--text-2)]">要展开的字段</div>
        {upstreamFields.length > 0 ? (
          <FieldPicker
            label="要展开的字段"
            value=""
            onChange={(v) => {
              if (!v) return
              const next = [...valueFields]
              if (!next.includes(v)) next.push(v)
              patchCfg({ value_fields: next })
            }}
            options={upstreamFields.filter((f) => !valueFields.includes(f))}
            placeholder="选择要展开的列…"
            hint="点击添加，每个字段展开为一行"
          />
        ) : (
          <input
            className="input font-mono text-xs"
            value={draft}
            placeholder="如 q1（回车添加，逗号分隔多个）"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                commitDraft()
              }
            }}
            onBlur={commitDraft}
          />
        )}
        {valueFields.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {valueFields.map((f: string) => (
              <span
                key={f}
                className="flex items-center gap-1 rounded-md border border-[var(--border)] bg-[var(--bg-card)] px-2 py-1 font-mono text-[11px]"
              >
                {f}
                <button
                  onClick={() => patchCfg({ value_fields: valueFields.filter((x: string) => x !== f) })}
                  className="text-[var(--text-3)] hover:text-[var(--text-danger)]"
                  aria-label={`移除 ${f}`}
                >
                  ✕
                </button>
              </span>
            ))}
          </div>
        )}
      </div>
      <div className="grid grid-cols-2 gap-2">
        <Input
          label="键列名"
          value={cfg.key_name ?? 'variable'}
          onChange={(v) => patchCfg({ key_name: v })}
          mono
          testid="unpivot-key-name"
        />
        <Input
          label="值列名"
          value={cfg.value_name ?? 'value'}
          onChange={(v) => patchCfg({ value_name: v })}
          mono
          testid="unpivot-value-name"
        />
      </div>
      {err && (
        <div className="flex items-center gap-1 text-[11px] text-[var(--text-danger)]" data-testid="unpivot-error">
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none" className="shrink-0">
            <circle cx="5" cy="5" r="4" stroke="currentColor" strokeWidth="1.1" />
            <path d="M5 3v2.4" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" />
            <circle cx="5" cy="7" r="0.7" fill="currentColor" />
          </svg>
          {err}
        </div>
      )}
    </div>
  )
}

/* ---------- 随机抽样参数面板（Run57-C） ----------
 * 实现自决：n（行数）与 pct（比例）两个输入并列填写，可二选一也可都填（n 优先，
 * pct 兜底）；前端实时校验「至少一个 / 非负整数 / pct≤100」，非法红框 + 提示。
 * seed 留空 = null（每次随机），填固定值可复现（引擎 random.Random(seed)）。
 */
function SampleEditor({
  cfg,
  patchCfg,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
}) {
  const hasN = cfg.n !== undefined && cfg.n !== null && cfg.n !== ''
  const hasP = cfg.pct !== undefined && cfg.pct !== null && cfg.pct !== ''
  let err: string | null = null
  if (!hasN && !hasP) err = '行数与比例至少填写一个（n 优先）'
  else if (hasN && (cfg.n < 0 || !Number.isInteger(Number(cfg.n)))) err = '行数 n 需要是非负整数'
  else if (hasP && (cfg.pct < 0 || cfg.pct > 100)) err = '比例 pct 需要在 0-100 之间'

  const setNum = (key: string) => (v: string) => {
    if (key === 'seed') {
      patchCfg({ seed: v === '' ? null : Number(v) })
    } else {
      patchCfg({ [key]: v === '' ? undefined : Number(v) })
    }
  }

  return (
    <div className="space-y-2">
      <div className="grid grid-cols-2 gap-2">
        <Input label="行数 n" value={cfg.n ?? ''} onChange={setNum('n')} type="number" mono testid="sample-n" />
        <Input label="比例 pct(%)" value={cfg.pct ?? ''} onChange={setNum('pct')} type="number" mono testid="sample-pct" />
      </div>
      <Input
        label="随机种子 seed"
        value={cfg.seed ?? ''}
        onChange={setNum('seed')}
        type="number"
        mono
        testid="sample-seed"
        hint="留空 = 每次随机；固定种子结果可复现（回归/测试场景）"
      />
      {err && (
        <div className="flex items-center gap-1 text-[11px] text-[var(--text-danger)]" data-testid="sample-error">
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none" className="shrink-0">
            <circle cx="5" cy="5" r="4" stroke="currentColor" strokeWidth="1.1" />
            <path d="M5 3v2.4" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" />
            <circle cx="5" cy="7" r="0.7" fill="currentColor" />
          </svg>
          {err}
        </div>
      )}
    </div>
  )
}

/* ---------- 展开嵌套 flatten 参数面板（Run59-C） ----------
 * separator：嵌套键分隔符（默认 .）；数组策略三选一：
 *   expand = 每个元素一行（笛卡尔展开，无数组字段复制到每行）
 *   json   = 数组保留为 JSON 字符串（如 "[1, 2]"）
 *   index  = 列名带下标（tags[0]/tags[1]）
 */
const FLATTEN_ARRAY_MODES = [
  { value: 'expand', label: 'expand 每元素一行' },
  { value: 'json', label: 'json 保留字符串' },
  { value: 'index', label: 'index 列带下标' },
]

function FlattenEditor({
  cfg,
  patchCfg,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
}) {
  const separator = cfg.flatten_separator ?? '.'
  const arraysMode = cfg.flatten_arrays ?? 'expand'
  const sepEmpty = separator.trim() === ''

  return (
    <div className="space-y-2">
      <Input
        label="分隔符 separator"
        value={separator}
        onChange={(v) => patchCfg({ flatten_separator: v })}
        mono
        testid="flatten-separator"
        error={sepEmpty ? '分隔符不能为空（默认 .）' : null}
        hint="嵌套键连接符，默认点号（user.name）；自定义如 __ 可防键名冲突"
      />
      <Field label="数组策略 arrays">
        <Segmented
          value={arraysMode}
          options={FLATTEN_ARRAY_MODES}
          onChange={(v) => patchCfg({ flatten_arrays: v })}
          testIdPrefix="flatten-arrays-mode"
        />
      </Field>
    </div>
  )
}

/* ---------- Run64-A：分列展开 split_rows 参数面板 ---------- */

function SplitRowsEditor({
  cfg,
  patchCfg,
  upstreamFields,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  upstreamFields?: string[]
}) {
  return (
    <div className="space-y-2">
      <FieldPicker
        label="展开字段 field"
        value={cfg.split_rows_field ?? ''}
        onChange={(v) => patchCfg({ split_rows_field: v })}
        options={upstreamFields ?? []}
        placeholder="选择要展开的字段…"
        hint='包含分隔符的字段，如 "Python,Go,Rust"'
      />
      <Input
        label="分隔符 separator"
        value={cfg.split_rows_separator ?? ','}
        onChange={(v) => patchCfg({ split_rows_separator: v })}
        mono
        placeholder=","
        hint="默认逗号；自定义如 | 或 ;"
      />
      <Input
        label="输出列名 output"
        value={cfg.split_rows_output ?? 'value'}
        onChange={(v) => patchCfg({ split_rows_output: v })}
        mono
        placeholder="value"
        hint="展开后每行的值写入此列名（默认 value）"
      />
    </div>
  )
}

/* ---------- 空值填充 fill 参数面板（Run60-B） ----------
 * 整列级空值填充，与 coalesce/ifnull 的表达式级单值不同维度：
 * 每列一条 { field, strategy, value }。
 *   value   用户指定常量（value 输入框；字符串/数字原样入 DSL，null/空 = 不填）
 *   ffill   前值填充（pad：沿用最近一个非空值，开头连续空保持空）
 *   bfill   后值填充（backfill：沿用之后最近一个非空值，结尾连续空保持空）
 *   mean    列均值（仅数值列，全空列保持空）
 *   median  列中位数（仅数值列，全空列保持空）
 */
const FILL_STRATEGIES = [
  { value: 'value', label: '常量 value' },
  { value: 'ffill', label: '前值 ffill' },
  { value: 'bfill', label: '后值 bfill' },
  { value: 'mean', label: '均值 mean' },
  { value: 'median', label: '中位数 median' },
]

function FillEditor({
  cfg,
  patchCfg,
  upstreamFields,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  upstreamFields: string[]
}) {
  const fillFields = cfg.fill_fields ?? []
  const update = (i: number, p: Record<string, any>) => {
    const next = [...fillFields]
    next[i] = { ...(next[i] ?? {}), ...p }
    patchCfg({ fill_fields: next })
  }
  const remove = (i: number) => {
    patchCfg({ fill_fields: fillFields.filter((_: any, idx: number) => idx !== i) })
  }
  const addRow = () => {
    patchCfg({ fill_fields: [...fillFields, { field: '', strategy: 'value', value: '' }] })
  }
  const err = fillFields.length === 0 ? '至少添加一个字段' : null

  return (
    <div className="space-y-2">
      {fillFields.map((s: { field?: string; strategy?: string; value?: any }, i: number) => {
        const strategy = s.strategy ?? 'value'
        const fieldEmpty = !String(s.field ?? '').trim()
        return (
          <div key={i} className="rounded-md border border-[var(--border)] bg-[var(--bg-card)] p-2 space-y-2">
            <div className="flex items-center gap-1.5">
              <FieldPicker
                label="字段"
                value={s.field ?? ''}
                onChange={(v) => update(i, { field: v })}
                options={upstreamFields}
                placeholder="如 amount"
              />
              <button
                onClick={() => remove(i)}
                className="btn btn-danger px-2 py-1 text-[11px] self-end"
                aria-label={`移除填充规则 ${i + 1}`}
              >
                删
              </button>
            </div>
            <Field label="策略 strategy">
              <Segmented
                value={strategy as any}
                options={FILL_STRATEGIES}
                onChange={(v) => update(i, { strategy: v })}
                testIdPrefix={`fill-strategy-${i}`}
              />
            </Field>
            {strategy === 'value' && (
              <Input
                label="填充常量 value"
                value={s.value ?? ''}
                onChange={(v) => update(i, { value: v })}
                mono
                testid={`fill-value-${i}`}
                placeholder="如 0 / 未知 / 2026-01-01"
                hint="留空 = 不填充；数字按数字类型写入"
              />
            )}
            {fieldEmpty && (
              <div className="flex items-center gap-1 text-[11px] text-[var(--text-danger)]" data-testid={`fill-error-${i}`}>
                <svg width="10" height="10" viewBox="0 0 10 10" fill="none" className="shrink-0">
                  <circle cx="5" cy="5" r="4" stroke="currentColor" strokeWidth="1.1" />
                  <path d="M5 3v2.4" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" />
                  <circle cx="5" cy="7" r="0.7" fill="currentColor" />
                </svg>
                字段名不能为空
              </div>
            )}
          </div>
        )
      })}
      <button onClick={addRow} className="btn w-full justify-center">
        + 添加填充字段
      </button>
      {err && (
        <div className="flex items-center gap-1 text-[11px] text-[var(--text-danger)]" data-testid="fill-error">
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none" className="shrink-0">
            <circle cx="5" cy="5" r="4" stroke="currentColor" strokeWidth="1.1" />
            <path d="M5 3v2.4" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" />
            <circle cx="5" cy="7" r="0.7" fill="currentColor" />
          </svg>
          {err}
        </div>
      )}
    </div>
  )
}

/* ---------- Run61-C：条件赋值 conditional 编辑器 ---------- */

function ConditionalEditor({
  cfg,
  patchCfg,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  upstreamFields: string[]
}) {
  const rules = (cfg.conditional_rules ?? []) as Array<Record<string, any>>
  const alias = (cfg.conditional_alias ?? 'condition') as string
  const setRule = (i: number, p: Record<string, any>) => {
    const next = rules.map((r, idx) => (idx === i ? { ...r, ...p } : r))
    patchCfg({ conditional_rules: next })
  }
  const addRule = () => patchCfg({ conditional_rules: [...rules, { when: '', then: '' }] })
  const removeRule = (i: number) => patchCfg({ conditional_rules: rules.filter((_: any, idx: number) => idx !== i) })
  const err = rules.length === 0 ? '至少添加一条条件规则' : null

  return (
    <div className="space-y-2">
      <Input
        label="输出列名 alias"
        value={alias}
        onChange={(v) => patchCfg({ conditional_alias: v || 'condition' })}
        mono
        testid="conditional-alias"
        placeholder="condition"
        hint="结果写入此列名，默认 condition"
      />
      {rules.map((r: { when?: string; then?: any; else?: any }, i: number) => {
        const whenEmpty = !String(r.when ?? '').trim()
        return (
          <div key={i} className="rounded-md border border-[var(--border)] bg-[var(--bg-card)] p-2 space-y-2">
            <div className="flex items-center gap-1.5">
              <span className="label !mb-0 shrink-0">when</span>
              <input
                className="input min-w-0 flex-1 font-mono text-xs"
                placeholder="如 amount > 1000"
                value={r.when ?? ''}
                onChange={(e) => setRule(i, { when: e.target.value })}
                data-testid={`conditional-when-${i}`}
              />
              <button
                onClick={() => removeRule(i)}
                className="btn btn-danger px-2 py-1 text-[11px] self-end"
                aria-label={`移除条件规则 ${i + 1}`}
              >
                删
              </button>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="label !mb-0 shrink-0">then</span>
              <input
                className="input min-w-0 flex-1 font-mono text-xs"
                placeholder={'如 "高" 或 3'}
                value={r.then ?? ''}
                onChange={(e) => setRule(i, { then: e.target.value })}
                data-testid={`conditional-then-${i}`}
              />
            </div>
            {i === rules.length - 1 && (
              <div className="flex items-center gap-1.5">
                <span className="label !mb-0 shrink-0">else</span>
                <input
                  className="input min-w-0 flex-1 font-mono text-xs"
                  placeholder="默认值（不填 = None）"
                  value={(r as any).else ?? ''}
                  onChange={(e) => setRule(i, { else: e.target.value })}
                  data-testid={`conditional-else-${i}`}
                />
              </div>
            )}
            {whenEmpty && (
              <div className="flex items-center gap-1 text-[11px] text-[var(--text-danger)]" data-testid={`conditional-error-${i}`}>
                <svg width="10" height="10" viewBox="0 0 10 10" fill="none" className="shrink-0">
                  <circle cx="5" cy="5" r="4" stroke="currentColor" strokeWidth="1.1" />
                  <path d="M5 3v2.4" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" />
                  <circle cx="5" cy="7" r="0.7" fill="currentColor" />
                </svg>
                when 条件不能为空
              </div>
            )}
          </div>
        )
      })}
      <button onClick={addRule} className="btn w-full justify-center" data-testid="conditional-add-rule">
        + 添加条件规则
      </button>
      {err && (
        <div className="flex items-center gap-1 text-[11px] text-[var(--text-danger)]" data-testid="conditional-error">
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none" className="shrink-0">
            <circle cx="5" cy="5" r="4" stroke="currentColor" strokeWidth="1.1" />
            <path d="M5 3v2.4" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" />
            <circle cx="5" cy="7" r="0.7" fill="currentColor" />
          </svg>
          {err}
        </div>
      )}
    </div>
  )
}

/* ---------- Run63-E：分组重编号 reindex 编辑器 ---------- */

function ReindexEditor({
  cfg,
  patchCfg,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
}) {
  const groupBy = (cfg.reindex_group_by ?? []) as string[]
  const orderBy = (cfg.reindex_order_by ?? []) as Array<{ field: string; order: string }>
  const start = (cfg.reindex_start ?? 1) as number
  const alias = (cfg.reindex_alias ?? 'row_index') as string

  const setOrderBy = (i: number, p: Record<string, any>) => {
    const next = orderBy.map((r, idx) => (idx === i ? { ...r, ...p } : r))
    patchCfg({ reindex_order_by: next })
  }

  return (
    <div className="space-y-2">
      <Input
        label="分组字段"
        value={groupBy.join(',')}
        onChange={(v) => patchCfg({ reindex_group_by: v.split(',').map((s: string) => s.trim()).filter(Boolean) })}
        mono
        testid="reindex-group-by"
        placeholder="如 category, region"
        hint="按这些字段分组编号；留空时全表连续编号"
      />
      <Input
        label="输出列名 alias"
        value={alias}
        onChange={(v) => patchCfg({ reindex_alias: v || 'row_index' })}
        mono
        testid="reindex-alias"
        placeholder="row_index"
        hint="结果写入此列名，默认 row_index"
      />
      <Input
        label="起始编号 start"
        value={start}
        onChange={(v) => patchCfg({ reindex_start: Number(v) || 1 })}
        type="number"
        testid="reindex-start"
        hint="每组从该值开始递增，默认 1"
      />
      <div>
        <div className="label mb-1">组内排序 order_by</div>
        {orderBy.map((s: { field: string; order: string }, i: number) => (
          <div key={i} className="flex items-center gap-1.5 mb-1">
            <input
              className="input flex-1 font-mono text-xs"
              placeholder="字段名"
              value={s.field}
              onChange={(e) => setOrderBy(i, { field: e.target.value })}
            />
            <Select
              value={s.order}
              options={['asc', 'desc']}
              onChange={(v) => setOrderBy(i, { order: v })}
              optionLabels={{ asc: '升序', desc: '降序' }}
            />
            <button
              onClick={() => patchCfg({ reindex_order_by: orderBy.filter((_: any, idx: number) => idx !== i) })}
              className="btn btn-danger px-2 py-1 text-[11px]"
            >
              删
            </button>
          </div>
        ))}
        <button
          onClick={() => patchCfg({ reindex_order_by: [...orderBy, { field: '', order: 'asc' }] })}
          className="btn w-full justify-center"
        >
          + 添加排序字段
        </button>
      </div>
    </div>
  )
}

/* ---------- 窗口函数节点（Run 16 E2） ---------- */

const WINDOW_FUNCTIONS = ['row_number', 'rank', 'dense_rank', 'lag', 'lead', 'running_sum', 'running_avg', 'running_count', 'ntile', 'first_value', 'last_value', 'percent_rank']
const WINDOW_FUNC_LABELS: Record<string, string> = {
  row_number: '编号 row_number（1,2,3…）',
  rank: '排名 rank（并列跳号）',
  dense_rank: '排名 dense_rank（并列不跳号）',
  lag: '前一行 lag（环比昨日）',
  lead: '后一行 lead',
  running_sum: '累计求和 running_sum',
  running_avg: '累计平均 running_avg',
  running_count: '累计计数 running_count',
  ntile: '等频分桶 ntile（1~N 桶号）',
  first_value: '窗口首值 first_value',
  last_value: '窗口尾值 last_value',
  percent_rank: '百分位排名 percent_rank（0~1）',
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

/* ---------- B5 子流程节点 ---------- */

function SubflowEditor({
  cfg,
  patchCfg,
  flows,
  flowId,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  flows: Props['flows']
  flowId: Props['flowId']
}) {
  const target = Number(cfg.target_flow_id) || null
  const pinned = cfg.target_version ? String(cfg.target_version) : undefined
  const [fallback, setFallback] = useState<Props['flows']>()
  const [excluded, setExcluded] = useState<Set<number>>()
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  const [pending, setPending] = useState<{ id: number; from: number | null; version?: string }>()
  const needsChoices = !flows?.length

  // 仅打开子流程参数时查依赖，编辑器已有候选时复用，避免额外下载完整流程。
  useEffect(() => {
    let alive = true
    setFailed(false)
    Promise.all([
      needsChoices ? flowApi.choices() : undefined,
      flowId ? flowApi.subflowExclude(flowId).catch(err => {
        // 未提供依赖查询的旧版服务仍由保存接口做最终防环校验。
        if (err instanceof ApiError && err.status === 404) return { excluded: [flowId] }
        throw err
      }) : { excluded: [] },
    ]).then(([choices, result]) => {
      if (!alive) return
      setFallback(choices)
      setExcluded(new Set(result.excluded))
    }).catch(() => {
      if (alive) setFailed(true)
    })
    return () => { alive = false }
  }, [flowId, needsChoices, retry])

  const choices = ((needsChoices ? fallback : flows) ?? []).filter(f => f.id !== flowId)
  const labels: Record<number, string> = {}
  for (const f of choices) labels[f.id] = f.name + (excluded?.has(f.id) ? ' · 仅固定版本' : '')
  // 撤销、恢复草稿等操作改变原始绑定后，过期的异步结果不能再提交到当前节点。
  const candidate = pending && pending.from === target && pending.version === pinned
    ? choices.find(f => f.id === pending.id) : undefined
  useEffect(() => {
    if (pending && !candidate) setPending(undefined)
  }, [pending, candidate])
  const selected = candidate?.id ?? target
  const loading = !excluded && !failed
  const bind = (id: number, version?: string) => {
    setPending(undefined)
    if (id !== target || pinned !== version) patchCfg({ target_flow_id: id, target_version: version })
  }

  return (
    <>
      <Field label="目标流程">
        <Select
          value={selected}
          options={choices.map(f => f.id)}
          optionLabels={labels}
          disabled={loading || failed || !choices.length}
          onChange={(id: number) => setPending(id === target ? undefined : { id, from: target, version: pinned })}
          placeholder={target ? `流程 #${target}`
            : loading ? '正在加载流程…' : choices.length ? '选择目标流程' : '无可用流程'}
        />
      </Field>
      {failed && (
        <button type="button" className="btn w-full" onClick={() => setRetry(n => n + 1)}>流程列表加载失败，重试</button>
      )}
      {candidate && (
        <div className="flex items-center gap-2 text-sm">
          <span className="min-w-0 flex-1 truncate">
            {target ? `当前 ${choices.find(f => f.id === target)?.name || `流程 #${target}`} · ${pinned || '跟随草稿'}` : '尚未绑定'}
          </span>
          <button type="button" className="btn btn-ghost" onClick={() => setPending(undefined)}>取消</button>
        </div>
      )}
      {selected && (selected === flowId ? (
        <div role="alert" className="text-sm text-[var(--text-warn)]">流程不能引用自身</div>
      ) : (
        <SubflowVersionField
          key={selected}
          target={selected}
          pending={!!candidate}
          pinned={candidate ? undefined : pinned}
          autoFollow={!!candidate && !pinned}
          allowDraft={excluded && !excluded.has(selected)}
          onChange={version => bind(selected, version)}
        />
      ))}
    </>
  )
}

function SubflowVersionField({ target, pending, pinned, autoFollow, allowDraft, onChange }: {
  target: number
  pending: boolean
  pinned?: string
  autoFollow: boolean
  allowDraft?: boolean
  onChange: (version?: string) => void
}) {
  const [options, setOptions] = useState<VersionOptions>()
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let alive = true
    flowApi.versionOptions(target).then(value => {
      if (alive) setOptions(value)
    }).catch(err => {
      if (alive) setError(err instanceof ApiError && [403, 404].includes(err.status)
        ? '流程不存在或无权访问' : '版本加载失败')
    })
    return () => { alive = false }
  }, [target, retry])

  // 旧服务没有 can_bind。保留原有配置，绝不把失效或无法核实的固定版本自动改成草稿。
  const versions = options?.can_bind === true ? options.versions : []
  const canFollow = allowDraft && options?.can_bind !== false
  // 普通选择延续直接跟随草稿的操作。草稿会成环或原来已固定时，须先明确选定新版本。
  useEffect(() => {
    if (autoFollow && options && canFollow) onChange(undefined)
  }, [autoFollow, options, canFollow, onChange])

  const choices = [...(canFollow ? ['draft'] : []), ...versions.map(v => v.version)]
  const labels: Record<string, string> = { draft: '跟随草稿' }
  for (const v of versions) {
    const latest = v.version === options?.current_version ? ' · 最新' : ''
    labels[v.version] = `固定 ${v.version}${latest}${v.note ? ` · ${v.note}` : ''}`
  }
  const value = pending ? null : pinned || 'draft'
  const current = pinned ? `固定 ${pinned}` : '跟随草稿'
  const status = options?.can_bind === false ? '无权引用该流程'
    : options && options.can_bind !== true ? '服务不支持固定版本'
    : options && pinned && !choices.includes(pinned) ? '版本已失效'
    : options && allowDraft === false && !pending && !pinned ? '跟随此草稿会形成循环引用'
    : options && !versions.length ? '暂无发布版本'
    : ''
  if (canFollow && !pinned && !versions.length && status) labels.draft += ` · ${status}`
  const loading = !options && !error
  return (
    <Field label="引用版本">
      <div className="flex items-center gap-1">
        <div className="min-w-0 flex-1">
          <Select
            value={value}
            options={choices}
            optionLabels={labels}
            disabled={!options || !choices.length || (choices.length === 1 && choices[0] === value)}
            placeholder={pending ? loading ? '正在读取版本…' : canFollow ? '选择引用版本' : '选择固定版本' : current}
            onChange={(version: string) => onChange(version === 'draft' ? undefined : version)}
          />
        </div>
        <button
          type="button" className="btn btn-ghost shrink-0" title="刷新发布版本" aria-label="刷新发布版本"
          disabled={loading}
          onClick={() => { setError(''); setOptions(undefined); setRetry(n => n + 1) }}
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className={loading ? 'motion-safe:animate-spin' : ''}>
            <path d="M20 11a8 8 0 1 0-2 6M20 4v7h-7" />
          </svg>
        </button>
      </div>
      {(error || (status && (pinned || allowDraft === false || options?.can_bind === false))) && (
        <div role="alert" className="mt-2 text-sm text-[var(--text-warn)]">{error || status}</div>
      )}
    </Field>
  )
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
  const isCumulative = fn === 'running_sum' || fn === 'running_avg' || fn === 'running_count'
  const isFvLv = fn === 'first_value' || fn === 'last_value'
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
          className="btn w-full justify-center"
        >
          + 添加排序字段
        </button>
      </div>

      <Input
        label="输出列名 alias（必填）"
        value={cfg.alias}
        onChange={(v) => patchCfg({ alias: v })}
        mono
        placeholder="如 rank_no / prev_sales"
        error={!String(cfg.alias ?? '').trim() ? '必填：输出列名，引擎按此列名输出结果字段' : null}
      />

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
      {(isCumulative || isFvLv) && (
        <FieldPicker
          label={isFvLv ? "取值字段（必填）" : "取值字段（必填）"}
          value={cfg.field ?? ''}
          onChange={(v) => patchCfg({ field: v })}
          options={upstreamFields}
          placeholder="要累计的数值字段"
        />
      )}
      {fn === 'ntile' && (
        <Input
          label="分桶数 n_buckets"
          value={cfg.n_buckets ?? 4}
          onChange={(v) => patchCfg({ n_buckets: Math.max(2, Number(v) || 4) })}
          type="number"
          hint="将数据等分为 N 桶（≥ 2），输出桶号 1~N"
        />
      )}
    </>
  )
}

/* ---------- 集合运算节点 ---------- */

const UNION_OPTIONS = ['union', 'intersect', 'except']
const UNION_LABELS: Record<string, string> = {
  union: '并集 union（合并不去重）',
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
      <Section title="分页抓取" accent="#8b5cf6" defaultOpen={false}>
        <SelectField
          label="分页模式"
          value={cfg.pagination ?? 'none'}
          options={['none', 'offset', 'cursor', 'next_url']}
          optionLabels={{
            none: '关闭（单次请求）',
            offset: '偏移 offset（offset + page_size）',
            cursor: '游标 cursor',
            next_url: '下一页 URL next_url',
          }}
          onChange={(v) => patchCfg({ pagination: v })}
        />
        {cfg.pagination && cfg.pagination !== 'none' && (
          <>
            {cfg.pagination === 'offset' && (
              <>
                <div className="grid grid-cols-2 gap-2">
                  <Input
                    label="页大小 page_size"
                    value={cfg.page_size ?? 0}
                    onChange={(v) => patchCfg({ page_size: Math.max(0, Number(v) || 0) })}
                    type="number"
                    hint="0 = 用接口默认页大小"
                  />
                  <Input
                    label="最大页数"
                    value={cfg.max_pages ?? 10}
                    onChange={(v) => patchCfg({ max_pages: Math.min(100, Math.max(1, Number(v) || 10)) })}
                    type="number"
                    hint="循环上限（1-100），防死循环"
                  />
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <Input
                    label="偏移参数名"
                    value={cfg.offset_param ?? 'offset'}
                    onChange={(v) => patchCfg({ offset_param: v })}
                    mono
                    hint="如 offset"
                  />
                  <Input
                    label="每页条数参数名"
                    value={cfg.page_size_param ?? 'limit'}
                    onChange={(v) => patchCfg({ page_size_param: v })}
                    mono
                    hint="limit / page_size"
                  />
                </div>
                <Input
                  label="页码参数名（可选）"
                  value={cfg.page_param ?? ''}
                  onChange={(v) => patchCfg({ page_param: v })}
                  mono
                  placeholder="page"
                  hint="填了按页码 1/2/3… 翻页（如 ?page=1）；留空按 offset 偏移翻页。"
                />
              </>
            )}
            {cfg.pagination === 'cursor' && (
              <div className="grid grid-cols-2 gap-2">
                <Input
                  label="游标参数名"
                  value={cfg.cursor_param ?? 'cursor'}
                  onChange={(v) => patchCfg({ cursor_param: v })}
                  mono
                  hint="如 cursor"
                />
                <Input
                  label="最大页数"
                  value={cfg.max_pages ?? 10}
                  onChange={(v) => patchCfg({ max_pages: Math.min(100, Math.max(1, Number(v) || 10)) })}
                  type="number"
                  hint="循环上限（1-100），防死循环"
                />
              </div>
            )}
            {cfg.pagination === 'next_url' && (
              <>
                <Input
                  label="下一页 URL 路径（可选）"
                  value={cfg.next_url_path ?? ''}
                  onChange={(v) => patchCfg({ next_url_path: v })}
                  mono
                  placeholder="data.next"
                  hint="点分路径；留空自动探测 next / next_url / links.next。"
                />
                <Input
                  label="最大页数"
                  value={cfg.max_pages ?? 10}
                  onChange={(v) => patchCfg({ max_pages: Math.min(100, Math.max(1, Number(v) || 10)) })}
                  type="number"
                  hint="循环上限（1-100），防死循环"
                />
              </>
            )}
            <div className="rounded-md border border-[#8b5cf6]/30 bg-[#8b5cf6]/10 px-3 py-2 text-[11px] leading-relaxed text-[var(--text-2)]">
              每页结果全部拼接；累计超 5 万行自动截断；游标/下一页 URL 为空即停止。
            </div>
          </>
        )}
      </Section>
      <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text-2)]">
        <Toggle checked={cfg.ssl_verify !== false} onChange={(v) => patchCfg({ ssl_verify: v })} />
        SSL 证书验证
      </label>
      {cfg.ssl_verify === false && (
        <div className="rounded-md border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-3 py-2 text-[11px] leading-relaxed text-[var(--text-warn)]">
          已关闭证书验证：仅限内网可信环境（自签证书 HTTPS API）；公网请求请保持开启。
        </div>
      )}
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

// Run 38-B：CSV 文件编码（Excel 另存的 CSV 常见 GBK，乱码时显式选 GBK）
const CSV_ENCODINGS = [
  { v: 'auto', label: '自动检测' },
  { v: 'utf-8', label: 'UTF-8' },
  { v: 'gbk', label: 'GBK' },
  { v: 'gb18030', label: 'GB18030' },
]

function EncodingSelect({ cfg, patchCfg, hint }: { cfg: Record<string, any>; patchCfg: (p: Record<string, any>) => void; hint: string }) {
  return (
    <Field label="编码" hint={hint}>
      <Select
        value={cfg.encoding ?? 'auto'}
        options={CSV_ENCODINGS.map((e) => e.v)}
        optionLabels={Object.fromEntries(CSV_ENCODINGS.map((e) => [e.v, e.label]))}
        onChange={(v) => patchCfg({ encoding: v })}
      />
    </Field>
  )
}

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
        <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text-2)]">
          <Toggle checked={!!cfg.has_header} onChange={(v) => patchCfg({ has_header: v })} />
          首行为列名
        </label>
      </div>
      <EncodingSelect
        cfg={cfg}
        patchCfg={patchCfg}
        hint="Excel 另存的 CSV 常见 GBK，乱码时选 GBK。（粘贴文本不受影响）"
      />
      <button onClick={fillSample} className="btn w-full justify-center !text-[11px]">
        填入示例数据
      </button>
    </>
  )
}

/* ---------- Excel/CSV 文件数据节点（Run 13） ---------- */

function ExcelSourceEditor({ nodeId, cfg, patchCfg }: { nodeId: string; cfg: Record<string, any>; patchCfg: (p: Record<string, any>) => void }) {
  const fileRef = useRef<HTMLInputElement>(null)
  const onReuse = useContext(ReuseFileContext)
  const [editingImport, setEditingImport] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [uploadErr, setUploadErr] = useState('')
  const [preview, setPreview] = useState<{ schema: { name: string; type: string }[]; records: any[]; total: number } | null>(null)
  const [previewErr, setPreviewErr] = useState('')

  const fileId = cfg.file_id ?? null
  const sheet = cfg.sheet ?? ''
  const reusable = onReuse && getReusableFileConfig({ id: nodeId, type: 'excel_source', config: cfg, label: '' })
  const reuseButton = onReuse && reusable && (
    <button type="button" className="btn w-full justify-center gap-2" disabled={uploading} onClick={() => onReuse(nodeId)}
      title="只更换此节点使用的表格，保留后续步骤，原文件不变">
      换表复用
    </button>
  )

  if (cfg.import_spec && Array.isArray(cfg.import_spec.columns)) {
    const config = cfg as ImportConfig
    const { columns, fixes } = config.import_spec
    return (
      <div className="space-y-4">
        <Field label="原始文件">
          <p className="break-all text-xs text-(--text)">{config.filename}</p>
          {sheet && <p className="mt-1 text-xs text-(--text-2)">{sheet}</p>}
        </Field>
        <Field label={`字段映射 · ${columns.length} 列`}>
          <div className="max-h-52 overflow-y-auto rounded-lg border border-(--border) bg-(--bg1)">
            {columns.map((column) => (
              <div key={column.index} className="grid grid-cols-[1fr_auto_1fr] items-center gap-2 border-b border-(--border) px-2.5 py-2 text-xs last:border-0">
                <span className="truncate text-(--text-2)" title={column.source}>{column.source || `第 ${column.index + 1} 列`}</span>
                <span aria-hidden="true" className="text-(--text-3)">→</span>
                <span className="truncate text-(--text-info)" title={column.target}>{column.target}</span>
              </div>
            ))}
          </div>
        </Field>
        <div className="flex flex-wrap items-center gap-2 [&>button]:flex-1 [&>button]:whitespace-nowrap">
          <button type="button" className="btn btn-primary justify-center" onClick={() => setEditingImport(true)}>
            调整映射与修正
          </button>
          {reuseButton}
        </div>
        {!!fixes?.length && <p className="text-[13px] text-(--text-ok)">已修正 {fixes.length} 个单元格</p>}
        {editingImport && (
          <ImportOverlay
            initialConfig={config}
            onClose={() => setEditingImport(false)}
            onApply={(next) => {
              patchCfg(next)
              toast.success('文件映射已更新，请重新试运行查看结果')
            }}
          />
        )}
      </div>
    )
  }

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
      loadPreview(r.id, r.sheet_names?.length ? r.sheet_names[0] : '', cfg.encoding ?? 'auto')
    } catch (err: any) {
      setUploadErr(err.message || '上传失败')
    } finally {
      setUploading(false)
    }
  }

  const loadPreview = async (fid: number, sh: string, enc: string) => {
    setPreviewErr('')
    setPreview(null)
    try {
      setPreview(await filesApi.preview(fid, sh, cfg.has_header ?? true, enc))
    } catch (err: any) {
      setPreviewErr(err.message || '预览失败')
    }
  }

  const switchSheet = (sh: string) => {
    patchCfg({ sheet: sh })
    if (fileId) loadPreview(fileId, sh, cfg.encoding ?? 'auto')
  }

  return (
    <>
      <Field label="Excel / CSV 文件" hint="支持 .xlsx、.xlsm、.csv">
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
          <button onClick={() => fileRef.current?.click()} disabled={uploading} className="btn flex-1 justify-center !text-[11px]"
            title={reusable ? '直接上传并使用新文件。若要先对照原表头，请选择下方的「换表复用」。' : undefined}>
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
        {uploadErr && <div className="mt-1 text-[11px] text-[var(--text-danger)]">{uploadErr}</div>}
        {cfg.filename && (
          <div className="mt-1.5 truncate font-mono text-[11px] text-[var(--text-ok)]" title={`文件 #${fileId}`}>
            {cfg.filename}
          </div>
        )}
        {reusable && (
          <div className="mt-2 space-y-1.5">
            {reuseButton}
          </div>
        )}
        <button type="button" className="btn mt-2 w-full justify-center" disabled={uploading} onClick={() => setEditingImport(true)}>
          选择文件并映射字段
        </button>
        {editingImport && (
          <ImportOverlay
            onClose={() => setEditingImport(false)}
            onApply={(next) => patchCfg(next)}
          />
        )}
      </Field>

      <EncodingSelect
        cfg={cfg}
        patchCfg={(p) => {
          patchCfg(p)
          // 切换编码后刷新预览，与运行期解析保持一致
          if (fileId) loadPreview(fileId, sheet, p.encoding ?? 'auto')
        }}
        hint="仅 .csv 生效；Excel 另存的 CSV 常见 GBK，乱码时选 GBK。"
      />

      {fileId && (
        <>
          <SelectField
            label="工作表（sheet）"
            value={sheet}
            options={cfg.sheet_names ?? []}
            onChange={switchSheet}
            placeholder="第一个 sheet"
          />
          <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text-2)]">
            <Toggle checked={!!cfg.has_header} onChange={(v) => patchCfg({ has_header: v })} />
            首行为列名
          </label>
          {preview && (
            <div>
              <span className="label">前 {preview.records.length} 行预览（共 {preview.total} 行）</span>
              <div className="overflow-x-auto rounded-md border border-[var(--border)]">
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
          {previewErr && <div className="text-[11px] text-[var(--text-danger)]">{previewErr}</div>}
        </>
      )}
    </>
  )
}

/* ---------- 表单数据源节点 ---------- */

function FormSourceEditor({ cfg, patchCfg }: { cfg: Record<string, any>; patchCfg: (p: Record<string, any>) => void }) {
  const [forms, setForms] = useState<{ id: number; name: string; title: string; status: string }[]>([])
  const [formsErr, setFormsErr] = useState('')
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    setLoading(true)
    setFormsErr('')
    fetch('/api/forms?status=published')
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`)
        return r.json()
      })
      .then((data) => setForms(Array.isArray(data) ? data : data.items ?? []))
      .catch((err) => setFormsErr(err.message || '加载表单列表失败'))
      .finally(() => setLoading(false))
  }, [])

  const formId = cfg.form_id ?? null
  const mode = cfg.mode ?? 'all'
  const limit = cfg.limit ?? 10000
  const fields: string[] = cfg.fields ?? []
  const includeMetadata = cfg.include_metadata !== false
  const filter = cfg.filter ?? ''
  const sinceTime = cfg.since_time ?? ''

  return (
    <>
      <Field label="表单">
        <select
          value={formId ?? ''}
          onChange={(e) => patchCfg({ form_id: e.target.value ? Number(e.target.value) : null })}
          className="select w-full"
        >
          <option value="">— 请选择表单 —</option>
          {forms.map((f) => (
            <option key={f.id} value={f.id}>
              {f.title || f.name}（{f.status}）
            </option>
          ))}
        </select>
        {loading && <div className="mt-1 text-[11px] text-[var(--text-3)]">加载中…</div>}
        {formsErr && <div className="mt-1 text-[11px] text-[var(--text-danger)]">{formsErr}</div>}
      </Field>

      <Field label="读取模式">
        <select
          value={mode}
          onChange={(e) => patchCfg({ mode: e.target.value })}
          className="select w-full"
        >
          <option value="all">全部回复</option>
          <option value="recent">最近 N 条</option>
          <option value="since">增量（指定时间后）</option>
        </select>
      </Field>

      {mode === 'recent' && (
        <Field label="条数上限">
          <input
            type="number"
            value={limit}
            min={0}
            max={100000}
            onChange={(e) => patchCfg({ limit: Number(e.target.value) || 10000 })}
            className="input w-full"
          />
        </Field>
      )}

      {mode === 'since' && (
        <Field label="起始时间">
          <input
            type="datetime-local"
            value={sinceTime ? sinceTime.slice(0, 16) : ''}
            onChange={(e) => patchCfg({ since_time: e.target.value ? new Date(e.target.value).toISOString() : '' })}
            className="input w-full"
          />
        </Field>
      )}

      <Field label="字段投影">
        <input
          type="text"
          value={fields.join(', ')}
          placeholder="留空=全部字段"
          onChange={(e) => patchCfg({ fields: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })}
          className="input w-full"
        />
      </Field>

      <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text-2)]">
        <Toggle checked={includeMetadata} onChange={(v) => patchCfg({ include_metadata: v })} />
        包含元数据列（_submitted_at / _response_id / _ip）
      </label>

      <Field label="过滤表达式">
        <input
          type="text"
          value={filter}
          placeholder="如 score > 80"
          onChange={(e) => patchCfg({ filter: e.target.value })}
          className="input w-full"
        />
      </Field>

      {/* Phase 9-5：部门过滤 */}
      <Field label="部门过滤" hint="仅读取指定部门的回复（留空=全部部门）">
        <input
          type="number"
          value={cfg.department_id ?? ''}
          placeholder="部门 ID（留空=全部）"
          onChange={(e) => patchCfg({ department_id: e.target.value ? Number(e.target.value) : null })}
          className="input w-full"
        />
      </Field>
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
      <div className="rounded-md border border-[var(--border)] bg-[var(--bg-card)] p-2.5">
        <div className="label !mb-1.5">粘贴 JSON 批量导入</div>
        <textarea
          className="input min-h-[72px] resize-y font-mono text-xs"
          placeholder='[{"id": 1, "name": "苹果", "qty": 5}]'
          value={jsonDraft}
          onChange={(e) => setJsonDraft(e.target.value)}
        />
        {importErr && <div className="mt-1 text-[11px] text-[var(--text-danger)]">{importErr}</div>}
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
        {rows.length === 0 && <div className="text-[13px] text-(--text-2)">暂无数据行</div>}
        <div className="space-y-1.5">
          {rows.map((r, i) => (
            <div key={i} className="rounded-md border border-[var(--border)] bg-[var(--bg-card)] p-2">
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
const AGG_OPTIONS = ['sum', 'avg', 'count', 'min', 'max', 'median']
const AGG_LABELS: Record<string, string> = {
  sum: '求和 sum',
  avg: '平均 avg',
  count: '计数 count（非空行数）',
  min: '最小 min',
  max: '最大 max',
  median: '中位数 median',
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

/* ---------- F5：join 跨库/跨源识别 ---------- */

/** join 一侧解析到的最终数据源信息。null = 沿入边回溯不到任何数据源节点（未选择/未连线）。 */
type JoinSourceInfo =
  | { kind: 'datasource'; id: number; name: string }
  | { kind: 'file'; name: string }
  | { kind: 'http'; name: string }
  | { kind: 'mixed'; name: string }
  | { kind: 'unknown'; name: string }
  | null

/** 沿入边回溯节点链，解析「最终数据源」：sql_source → 数据源 id/名称；
 * csv_source/excel_source → 文件类；http_source → 外部接口；constant/start → 合成数据（未知来源）。
 * 中间经过 transform/script 等处理节点时沿入边继续回溯；多路输入来源不一致 → mixed。
 * 与 collectUpstreamFields 同款守卫：seen 防环、note 无输出直接跳过。 */
function traceUpstreamSource(
  nodeId: string | undefined,
  byId: Map<string, Node>,
  edges: Edge[],
  datasources: { id: number; name: string }[],
  seen: Set<string> = new Set(),
): JoinSourceInfo {
  if (!nodeId || seen.has(nodeId)) return null
  seen.add(nodeId)
  const node = byId.get(nodeId)
  if (!node) return null
  const d = node.data as RFNodeData | undefined
  const cfg = d?.config || {}
  switch (d?.nodeType) {
    case 'sql_source': {
      const dsId = cfg.datasource_id
      if (dsId == null) return { kind: 'unknown', name: '未选数据源' }
      const ds = datasources.find((x) => x.id === dsId)
      return { kind: 'datasource', id: dsId, name: ds ? ds.name : `数据源 #${dsId}` }
    }
    case 'csv_source':
      return { kind: 'file', name: 'CSV 文本' }
    case 'excel_source':
      return { kind: 'file', name: cfg.filename || 'Excel 文件' }
    case 'form_source':
      return { kind: 'datasource', id: 0, name: cfg.form_id ? `表单 #${cfg.form_id}` : '表单数据' }
    case 'http_source':
      return { kind: 'http', name: cfg.url || 'HTTP 接口' }
    case 'constant':
      return { kind: 'unknown', name: '常量数据' }
    case 'start':
      return { kind: 'unknown', name: '开始参数' }
    case 'join':
      return { kind: 'unknown', name: '连接结果' }
    case 'note':
      return null
    default: {
      // transform / union / script / validate / window / chart / output / branch：沿入边继续回溯
      const inputs = edges.filter((e) => e.target === nodeId && e.source !== nodeId)
      if (inputs.length === 0) return null
      const found: NonNullable<JoinSourceInfo>[] = []
      for (const e of inputs) {
        const s = traceUpstreamSource(e.source, byId, edges, datasources, seen)
        if (s) found.push(s)
      }
      if (found.length === 0) return null
      const key = (s: NonNullable<JoinSourceInfo>) =>
        s.kind === 'datasource' ? `ds:${s.id}` : `${s.kind}:${s.name}`
      const uniq = [...new Map(found.map((s) => [key(s), s])).values()]
      if (uniq.length === 1) return uniq[0]
      return { kind: 'mixed', name: uniq.map((s) => s.name).join(' + ') }
    }
  }
}

/** 上游字段提示条：点击填充当前输入框 */
function FieldHints({ hints, onPick, empty }: { hints: string[]; onPick: (f: string) => void; empty: string }) {
  if (!hints.length) return <div className="text-[13px] text-(--text-2)">{empty}</div>
  return (
    <div className="flex flex-wrap gap-1">
      {hints.map((f) => (
        <button
          key={f}
          type="button"
          onClick={() => onPick(f)}
          className="rounded border border-[var(--border)] bg-[var(--bg-card)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-info)] transition-colors hover:border-[var(--accent)]/50 hover:bg-[var(--accent)]/10"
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
        {chartType === 'pie' && <div className="mb-1.5 text-[13px] text-(--text-warn)">饼图只用第一个系列。</div>}
        {series.length === 0 && <p className="text-[13px] text-(--text-warn)">缺少数值字段</p>}
        <div className="space-y-1.5">
          {series.map((s, i) => (
            <div key={i} className="rounded-md border border-[var(--border)] bg-[var(--bg-card)] p-2">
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
        </div>
      </div>
    </>
  )
}

/* ---------- 数据校验节点（E1） ---------- */

const VALIDATE_RULE_TYPES = ['not_null', 'type', 'range', 'enum', 'regex', 'unique', 'min_length', 'max_length', 'email', 'phone', 'url', 'positive', 'negative', 'date', 'ip_address', 'credit_card']
const VALIDATE_RULE_LABELS: Record<string, string> = {
  not_null: '非空 not_null',
  type: '类型 type',
  range: '范围 range',
  enum: '枚举 enum',
  regex: '正则 regex',
  unique: '唯一 unique',
  min_length: '最小长度 min_length',
  max_length: '最大长度 max_length',
  email: '邮箱格式 email',
  phone: '电话格式 phone',
  url: 'URL格式 url',
  positive: '严格正数 positive',
  negative: '严格负数 negative',
  date: '日期格式 date',
  ip_address: 'IP地址 ip_address',
  credit_card: '信用卡号 credit_card（Luhn）',
}
const VALIDATE_EXPECT_TYPES = ['integer', 'float', 'string', 'boolean']
const VALIDATE_EXPECT_LABELS: Record<string, string> = {
  integer: '整数 integer',
  float: '数字 float（含整数）',
  string: '字符串 string',
  boolean: '布尔 boolean',
}

// ---------- Run62-E 输出字段格式化编辑器 ----------

function OutputEditor({
  cfg,
  patchCfg,
  upstreamFields,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  upstreamFields: string[]
}) {
  const fields = (cfg.fields ?? []) as Array<{
    field: string; as_?: string; as?: string
    decimal_places?: number | null; date_format?: string | null; string_max_length?: number | null
  }>

  const update = (i: number, p: Record<string, any>) => {
    const next = fields.map((f, idx) => idx === i ? { ...f, ...p } : f)
    patchCfg({ fields: next })
  }
  const remove = (i: number) => {
    patchCfg({ fields: fields.filter((_: any, idx: number) => idx !== i) })
  }
  const addRow = () => {
    patchCfg({ fields: [...fields, { field: '', as: '' }] })
  }

  return (
    <div className="space-y-2">
      {fields.map((f, i) => (
        <div key={i} className="rounded-md border border-[var(--border)] bg-[var(--bg-card)] p-2 space-y-1.5">
          <div className="flex items-center gap-1.5">
            <FieldPicker
              label="字段"
              value={f.field}
              onChange={(v) => update(i, { field: v })}
              options={upstreamFields}
              placeholder="如 amount"
            />
            <Input
              label="输出名 as"
              value={f.as_ ?? (f as any).as ?? ''}
              onChange={(v) => update(i, { as: v })}
              mono
              placeholder="如 amount"
              testid={`output-as-${i}`}
            />
            <button
              onClick={() => remove(i)}
              className="btn btn-danger px-2 py-1 text-[11px] self-end"
              aria-label={`移除输出字段 ${i + 1}`}
            >删</button>
          </div>
          {/* 格式化参数 */}
          <div className="flex items-end gap-1.5 flex-wrap">
            <Input
              label="小数位数"
              value={f.decimal_places ?? ''}
              onChange={(v) => update(i, { decimal_places: v === '' ? null : Number(v) })}
              type="number"
              placeholder="如 2"
              testid={`output-decimal-places-${i}`}
              hint="留空=不格式化"
            />
            <Input
              label="日期格式"
              value={f.date_format ?? ''}
              onChange={(v) => update(i, { date_format: v || null })}
              mono
              placeholder="YYYY-MM-DD"
              testid={`output-date-format-${i}`}
              hint="留空=不格式化"
            />
            <Input
              label="最大长度"
              value={f.string_max_length ?? ''}
              onChange={(v) => update(i, { string_max_length: v === '' ? null : Number(v) })}
              type="number"
              placeholder="如 50"
              testid={`output-string-max-length-${i}`}
              hint="超出截断+…"
            />
          </div>
        </div>
      ))}
      <button onClick={addRow} className="btn w-full justify-center">
        + 添加输出字段
      </button>
    </div>
  )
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
        <Segmented
          value={mode === 'rows' ? 'rows' : 'report'}
          options={[
            { value: 'report', label: '校验报告' },
            { value: 'rows', label: '异常行' },
          ]}
          onChange={(v) => patchCfg({ mode: v })}
        />
      </Field>

      <div className="flex items-center justify-between">
        <span className="label !mb-0">校验规则</span>
        <button onClick={add} className="btn px-2 py-1 text-[11px]" data-testid="validate-add-rule">
          + 添加规则
        </button>
      </div>
      {rules.map((r, i) => (
        <div key={i} className="space-y-1.5 rounded-md border border-[var(--border)] bg-[var(--bg-card)] p-2.5">
          <div className="flex items-center gap-1.5">
            <span className="shrink-0 text-[10px] text-[var(--text-3)]">#{i + 1}</span>
            <RuleFieldPicker value={r.field ?? ''} upstreamFields={upstreamFields} onChange={(v) => update(i, { field: v })} />
            <button onClick={() => remove(i)} className="btn btn-danger shrink-0 px-2 py-1 text-[11px]" title="删除规则">
              删
            </button>
          </div>
          <Select
            value={r.type}
            options={VALIDATE_RULE_TYPES}
            optionLabels={VALIDATE_RULE_LABELS}
            onChange={(v) => update(i, { type: v, params: v === 'not_null' || v === 'unique' || v === 'email' || v === 'ip_address' || v === 'credit_card' ? {} : r.params ?? {} })}
            placeholder="规则类型"
            testid={`validate-rule-type-${i}`}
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
        placeholder="正则，如 ^[A-Z]{2}-\\d+$"
        value={params.pattern ?? ''}
        onChange={(e) => setParams({ pattern: e.target.value })}
      />
    )
  }
  if (rule.type === 'min_length') {
    return (
      <input
        className="input font-mono text-xs"
        placeholder="最小字符数（≥0）"
        type="number"
        min={0}
        data-testid={`validate-min-length-${index}`}
        value={params.min_length ?? ''}
        onChange={(e) => setParams({ min_length: e.target.value === '' ? undefined : Math.max(0, parseInt(e.target.value, 10) || 0) })}
      />
    )
  }
  if (rule.type === 'max_length') {
    return (
      <input
        className="input font-mono text-xs"
        placeholder="最大字符数（≥0）"
        type="number"
        min={0}
        data-testid={`validate-max-length-${index}`}
        value={params.max_length ?? ''}
        onChange={(e) => setParams({ max_length: e.target.value === '' ? undefined : Math.max(0, parseInt(e.target.value, 10) || 0) })}
      />
    )
  }
  if (rule.type === 'phone') {
    return (
      <Select
        value={params.country ?? 'international'}
        options={['international', 'cn']}
        optionLabels={{ international: '国际格式 international', cn: '中国格式 cn（手机号+座机）' }}
        onChange={(v) => setParams({ country: v })}
        placeholder="地区格式"
        testid={`validate-phone-country-${index}`}
      />
    )
  }
  if (rule.type === 'url') {
    const schemes: string[] = params.schemes ?? ['http', 'https']
    return (
      <input
        className="input font-mono text-xs"
        placeholder="允许 scheme（逗号分隔），默认 http,https"
        value={schemes.join(',')}
        onChange={(e) => setParams({ schemes: e.target.value.split(',').map((s: string) => s.trim()).filter(Boolean) })}
        data-testid={`validate-url-schemes-${index}`}
      />
    )
  }
  if (rule.type === 'date') {
    return (
      <input
        className="input font-mono text-xs"
        placeholder="日期格式（留空=自动检测），如 YYYY-MM-DD、DD/MM/YYYY"
        value={params.format ?? ''}
        onChange={(e) => setParams({ format: e.target.value || undefined })}
        data-testid={`validate-date-format-${index}`}
      />
    )
  }
  return null // not_null / unique / email / ip_address / credit_card 无参数
}

/* ---------- 消息推送节点（B4） ---------- */

const NOTIFY_CHANNELS = ['wecom', 'dingtalk', 'webhook']
const NOTIFY_CHANNEL_LABELS: Record<string, string> = {
  wecom: '企业微信机器人',
  dingtalk: '钉钉机器人',
  webhook: '通用 Webhook',
}

function NotifyEditor({
  cfg,
  patchCfg,
  upstreamFields,
}: {
  cfg: Record<string, any>
  patchCfg: (p: Record<string, any>) => void
  upstreamFields: string[]
}) {
  const channel = cfg.channel ?? 'wecom'
  const isWebhook = channel === 'webhook'
  // {{字段}} 提示条：点击把字段以 {{字段}} 语法追加进模板（复用 FieldHints 交互先例）
  const appendField = (f: string) => {
    const t = cfg.template ?? ''
    patchCfg({ template: t ? `${t} {{${f}}}` : `{{${f}}}` })
  }
  return (
    <>
      <SelectField
        label="推送通道"
        value={channel}
        options={NOTIFY_CHANNELS}
        optionLabels={NOTIFY_CHANNEL_LABELS}
        onChange={(v) => patchCfg({ channel: v })}
      />
      <Input
        label="Webhook URL"
        value={cfg.url}
        onChange={(v) => patchCfg({ url: v })}
        mono
        placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…"
        hint={
          isWebhook
            ? '任意可接收 JSON POST 的接口地址（节点级配置，直存流程）'
            : channel === 'wecom'
              ? '企业微信群机器人 Webhook（群设置 → 添加群机器人）'
              : '钉钉群机器人 Webhook（含 access_token 参数）'
        }
      />
      <TextArea
        label={isWebhook ? 'JSON 消息模板' : '消息模板'}
        value={cfg.template}
        onChange={(v) => patchCfg({ template: v })}
        rows={5}
        placeholder={
          isWebhook ? '{"sku": "{{sku}}", "qty": {{stock}}}' : '库存预警：{{name}}（{{sku}}）剩 {{stock}} 件'
        }
        hint={
          isWebhook
            ? '渲染后必须是合法 JSON 对象；{{字段}} 引用上游字段，点击下方字段名插入'
            : '支持 {{字段}} 引用上游字段；每行记录推送一条消息，点击下方字段名插入'
        }
      />
      <div className="mb-3">
        <div className="label !mb-1.5">上游字段（点击插入 {'{{字段}}'}）</div>
        <FieldHints
          hints={upstreamFields}
          onPick={appendField}
          empty="暂无可推断的上游字段，可在模板中手动输入 {{字段名}}（缺失字段的行会跳过推送）。"
        />
      </div>
      <Field label="单次推送上限（条）" hint="每行一条消息，超过上限只推送前 N 条（默认 20，防大帧刷爆）">
        <Input
          value={cfg.max_messages ?? 20}
          onChange={(v) => patchCfg({ max_messages: Math.max(1, Number(v) || 20) })}
          type="number"
        />
      </Field>
      <div className="rounded-md border border-[#eab308]/30 bg-[#eab308]/10 px-3 py-2 text-[11px] leading-relaxed text-[var(--text-warn)]">
        推送失败时流程仍会继续运行。
      </div>
    </>
  )
}
