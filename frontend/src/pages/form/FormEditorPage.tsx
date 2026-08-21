// Run65-P2-1：表单拖拽编辑器
// 路由：/forms/:id/edit → FormEditorPage
// 功能：@dnd-kit 字段拖拽排序 + 属性面板 + 实时预览
import { useCallback, useEffect, useRef, useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import {
  DndContext,
  closestCenter,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragStartEvent,
  DragOverlay,
} from '@dnd-kit/core'
import {
  arrayMove,
  SortableContext,
  sortableKeyboardCoordinates,
  verticalListSortingStrategy,
  useSortable,
} from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { formsApi } from '../../api/client'
import { Modal } from '../../components/ui'
import { toast } from '../../lib/toast'
import FormPreview from '../../components/FormPreview'
import FormSyncConfigPanel from '../../components/FormSyncConfigPanel'

/* ── 字段类型定义 ── */

interface FieldOption {
  label: string
  value: string
}

interface FieldCondition {
  field_id: string
  operator: 'eq' | 'neq' | 'contains' | 'gt' | 'lt'
  value: any
}

interface FormField {
  id: string
  type: string
  label: string
  placeholder?: string
  required?: boolean
  order?: number
  config?: Record<string, any>
  visible?: boolean
  sensitive?: boolean
  description?: string
  conditions?: FieldCondition[]
  condition_logic?: 'and' | 'or'
}

interface FormI18nTranslation {
  fields?: Record<string, { label?: string; placeholder?: string; description?: string }>
  layout?: { submit_text?: string; success_message?: string }
}

interface FormI18n {
  supported_languages: string[]
  default_language: string
  translations: Record<string, FormI18nTranslation>
}

interface FormLayout {
  columns?: number
  submit_text?: string
  success_message?: string
  success_redirect?: string
}

interface FormDefinition {
  title: string
  description?: string
  fields: FormField[]
  layout: FormLayout
  i18n?: FormI18n
}

/* ── 字段类型元数据 ── */

interface FieldTypeMeta {
  label: string
  icon: string
  category: string
  defaultConfig: Record<string, any>
  description: string
}

const FIELD_TYPES: Record<string, FieldTypeMeta> = {
  text: {
    label: '单行文本',
    icon: 'Aa',
    category: '基础',
    defaultConfig: { max_length: 200 },
    description: '短文本输入',
  },
  textarea: {
    label: '多行文本',
    icon: '¶',
    category: '基础',
    defaultConfig: { rows: 4, max_length: 2000 },
    description: '长文本输入',
  },
  number: {
    label: '数字',
    icon: '#',
    category: '基础',
    defaultConfig: { step: 1 },
    description: '数字输入',
  },
  email: {
    label: '邮箱',
    icon: '@',
    category: '基础',
    defaultConfig: {},
    description: '邮箱地址',
  },
  phone: {
    label: '电话',
    icon: '📞',
    category: '基础',
    defaultConfig: {},
    description: '电话号码',
  },
  url: {
    label: '链接',
    icon: '🔗',
    category: '基础',
    defaultConfig: {},
    description: '网页链接',
  },
  date: {
    label: '日期',
    icon: '📅',
    category: '选择',
    defaultConfig: {},
    description: '日期选择',
  },
  select: {
    label: '下拉选择',
    icon: '▾',
    category: '选择',
    defaultConfig: { options: [{ label: '选项1', value: 'opt1' }, { label: '选项2', value: 'opt2' }] },
    description: '单选下拉',
  },
  multiselect: {
    label: '多选',
    icon: '☑',
    category: '选择',
    defaultConfig: { options: [{ label: '选项1', value: 'opt1' }, { label: '选项2', value: 'opt2' }] },
    description: '多选标签',
  },
  radio: {
    label: '单选',
    icon: '◉',
    category: '选择',
    defaultConfig: { options: [{ label: '选项1', value: 'opt1' }, { label: '选项2', value: 'opt2' }] },
    description: '单选按钮组',
  },
  checkbox: {
    label: '复选',
    icon: '☑',
    category: '选择',
    defaultConfig: { options: [{ label: '选项1', value: 'opt1' }, { label: '选项2', value: 'opt2' }] },
    description: '复选框组',
  },
  rating: {
    label: '评分',
    icon: '★',
    category: '高级',
    defaultConfig: { max_rating: 5 },
    description: '星级评分',
  },
  reference: {
    label: '引用',
    icon: '🔗',
    category: '高级',
    defaultConfig: { source_form_id: 0, source_field_id: '', display_field_id: '', multiple: false },
    description: '从其他表单拉取数据',
  },
  section: {
    label: '分页符',
    icon: '📄',
    category: '布局',
    defaultConfig: {},
    description: '分隔表单为多页',
  },
  formula: {
    label: '公式',
    icon: 'fx',
    category: '高级',
    defaultConfig: { expression: '', precision: 2, display: 'readonly' },
    description: '引用其他字段计算',
  },
}

const FIELD_CATEGORIES = ['基础', '选择', '高级', '布局']

function genId(): string {
  return 'f_' + Math.random().toString(36).slice(2, 10)
}

/* ── 左侧字段面板 ── */

function FieldPalette({ onAdd }: { onAdd: (type: string) => void }) {
  return (
    <div className="flex h-full flex-col gap-3 overflow-y-auto p-3">
      <div className="text-[12px] font-semibold text-[var(--text-2)]">字段类型</div>
      {FIELD_CATEGORIES.map((cat) => (
        <div key={cat}>
          <div className="mb-1.5 text-[11px] font-medium text-[var(--text-3)]">{cat}</div>
          <div className="flex flex-col gap-1">
            {Object.entries(FIELD_TYPES)
              .filter(([, m]) => m.category === cat)
              .map(([type, meta]) => (
                <button
                  key={type}
                  type="button"
                  onClick={() => onAdd(type)}
                  className="flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg-card)] px-3 py-2 text-left transition-colors hover:border-[var(--accent)]/50 hover:bg-[var(--bg-hover)] active:scale-[0.98]"
                >
                  <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-[var(--bg2)] text-[11px] font-bold text-[var(--text-2)]">
                    {meta.icon}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="text-[12px] font-medium text-[var(--text)]">{meta.label}</div>
                    <div className="text-[10px] text-[var(--text-3)]">{meta.description}</div>
                  </div>
                </button>
              ))}
          </div>
        </div>
      ))}
    </div>
  )
}

/* ── 可排序字段卡片 ── */

function SortableFieldCard({
  field,
  isSelected,
  onSelect,
  onDelete,
  onDuplicate,
}: {
  field: FormField
  isSelected: boolean
  onSelect: () => void
  onDelete: () => void
  onDuplicate: () => void
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: field.id,
  })

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.4 : 1,
  }

  const meta = FIELD_TYPES[field.type] || { label: field.type, icon: '?' }

  // section 类型显示为分页符样式
  if (field.type === 'section') {
    return (
      <div
        ref={setNodeRef}
        style={style}
        onClick={onSelect}
        className={`group relative flex items-center gap-3 rounded-xl border border-dashed px-3 py-2 transition-all duration-150 cursor-pointer ${
          isSelected
            ? 'border-[var(--accent)] bg-[var(--accent-soft)] shadow-[0_0_0_1px_var(--accent)]'
            : 'border-[var(--border-strong)] bg-[var(--bg2)]/50 hover:border-[var(--accent)]/50'
        } ${isDragging ? 'z-50 shadow-lg' : ''}`}
      >
        {/* 拖拽手柄 */}
        <div
          {...attributes}
          {...listeners}
          className="flex h-6 w-6 shrink-0 cursor-grab items-center justify-center rounded text-[var(--text-3)] hover:bg-[var(--bg2)] hover:text-[var(--text-2)] active:cursor-grabbing"
          title="拖拽排序"
        >
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
            <circle cx="4" cy="3" r="1" fill="currentColor" />
            <circle cx="8" cy="3" r="1" fill="currentColor" />
            <circle cx="4" cy="6" r="1" fill="currentColor" />
            <circle cx="8" cy="6" r="1" fill="currentColor" />
            <circle cx="4" cy="9" r="1" fill="currentColor" />
            <circle cx="8" cy="9" r="1" fill="currentColor" />
          </svg>
        </div>

        {/* 分页符标识 */}
        <div className="flex flex-1 items-center gap-2">
          <div className="h-px flex-1 bg-[var(--border)]" />
          <span className="shrink-0 text-[11px] font-medium text-[var(--text-3)]">
            {field.label || '--- 分页 ---'}
          </span>
          <div className="h-px flex-1 bg-[var(--border)]" />
        </div>

        {/* 操作按钮 */}
        <div className="flex shrink-0 items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100">
          <button
            type="button"
            onClick={(e) => { e.stopPropagation(); onDelete() }}
            className="flex h-6 w-6 items-center justify-center rounded text-[var(--text-3)] hover:bg-red-500/10 hover:text-red-400"
            title="删除字段"
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
              <path d="M2.5 3.5h7M4.5 3.5V2.5a1 1 0 0 1 1-1h1a1 1 0 0 1 1 1v1M5 5.5v3M7 5.5v3M3.5 3.5l.5 6.5a1 1 0 0 0 1 1h2a1 1 0 0 0 1-1l.5-6.5" />
            </svg>
          </button>
        </div>
      </div>
    )
  }

  return (
    <div
      ref={setNodeRef}
      style={style}
      onClick={onSelect}
      className={`group relative flex items-center gap-3 rounded-xl border px-3 py-2.5 transition-all duration-150 cursor-pointer ${
        isSelected
          ? 'border-[var(--accent)] bg-[var(--accent-soft)] shadow-[0_0_0_1px_var(--accent)]'
          : 'border-[var(--border)] bg-[var(--bg-card)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]'
      } ${isDragging ? 'z-50 shadow-lg' : ''}`}
    >
      {/* 拖拽手柄 */}
      <div
        {...attributes}
        {...listeners}
        className="flex h-6 w-6 shrink-0 cursor-grab items-center justify-center rounded text-[var(--text-3)] hover:bg-[var(--bg2)] hover:text-[var(--text-2)] active:cursor-grabbing"
        title="拖拽排序"
      >
        <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
          <circle cx="4" cy="3" r="1" fill="currentColor" />
          <circle cx="8" cy="3" r="1" fill="currentColor" />
          <circle cx="4" cy="6" r="1" fill="currentColor" />
          <circle cx="8" cy="6" r="1" fill="currentColor" />
          <circle cx="4" cy="9" r="1" fill="currentColor" />
          <circle cx="8" cy="9" r="1" fill="currentColor" />
        </svg>
      </div>

      {/* 类型标签 */}
      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[var(--bg2)] text-[12px] font-bold text-[var(--text-2)]">
        {meta.icon}
      </span>

      {/* 字段信息 */}
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5">
          <span className="truncate text-[13px] font-medium text-[var(--text)]">{field.label}</span>
          {field.required && (
            <span className="shrink-0 text-[11px] text-[var(--danger)]">*</span>
          )}
          {(field.conditions?.length ?? 0) > 0 && (
            <span className="shrink-0 rounded bg-[var(--accent-soft)] px-1 py-0.5 text-[9px] font-medium text-[var(--accent)]" title="有条件显示规则">
              条件
            </span>
          )}
        </div>
        <div className="text-[11px] text-[var(--text-3)]">{meta.label}</div>
      </div>

      {/* 操作按钮 */}
      <div className="flex shrink-0 items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100">
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); onDuplicate() }}
          className="flex h-6 w-6 items-center justify-center rounded text-[var(--text-3)] hover:bg-[var(--bg2)] hover:text-[var(--text-2)]"
          title="复制字段"
        >
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
            <rect x="3.5" y="3.5" width="7" height="7" rx="1.5" />
            <path d="M8.5 3.5V2.5a1 1 0 0 0-1-1h-5a1 1 0 0 0-1 1v5a1 1 0 0 0 1 1h1" />
          </svg>
        </button>
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); onDelete() }}
          className="flex h-6 w-6 items-center justify-center rounded text-[var(--text-3)] hover:bg-red-500/10 hover:text-red-400"
          title="删除字段"
        >
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
            <path d="M2.5 3.5h7M4.5 3.5V2.5a1 1 0 0 1 1-1h1a1 1 0 0 1 1 1v1M5 5.5v3M7 5.5v3M3.5 3.5l.5 6.5a1 1 0 0 0 1 1h2a1 1 0 0 0 1-1l.5-6.5" />
          </svg>
        </button>
      </div>
    </div>
  )
}

/* ── 拖拽覆盖层 ── */

function DragOverlayCard({ field }: { field: FormField }) {
  const meta = FIELD_TYPES[field.type] || { label: field.type, icon: '?' }
  return (
    <div className="flex items-center gap-3 rounded-xl border border-[var(--accent)] bg-[var(--bg-card)] px-3 py-2.5 shadow-lg">
      <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-[var(--bg2)] text-[11px] font-bold text-[var(--text-2)]">
        {meta.icon}
      </span>
      <span className="text-[13px] font-medium text-[var(--text)]">{field.label}</span>
    </div>
  )
}

/* ── 引用字段配置编辑器 ── */

function ReferenceConfigEditor({
  config,
  currentFormId,
  onChange,
}: {
  config: Record<string, any>
  currentFormId: number
  onChange: (patch: Record<string, any>) => void
}) {
  const [forms, setForms] = useState<{ id: number; name: string; title: string; status: string }[]>([])
  const [sourceFields, setSourceFields] = useState<{ id: string; label: string; type: string }[]>([])
  const [loadingForms, setLoadingForms] = useState(false)
  const [loadingFields, setLoadingFields] = useState(false)

  // 加载表单列表
  useEffect(() => {
    setLoadingForms(true)
    formsApi.list({ status: 'published', page_size: 100 })
      .then((res) => setForms(res.items.filter((f) => f.id !== currentFormId)))
      .catch(() => {})
      .finally(() => setLoadingForms(false))
  }, [currentFormId])

  // 当 source_form_id 变化时，加载来源表单的字段
  useEffect(() => {
    const srcId = config.source_form_id
    if (!srcId) { setSourceFields([]); return }
    setLoadingFields(true)
    formsApi.get(srcId)
      .then((f) => {
        const def = (f.definition || {}) as Record<string, any>
        const fields = (def.fields || [])
          .filter((fld: any) => fld.type !== 'section' && fld.type !== 'divider')
          .map((fld: any) => ({ id: fld.id, label: fld.label, type: fld.type }))
        setSourceFields(fields)
      })
      .catch(() => setSourceFields([]))
      .finally(() => setLoadingFields(false))
  }, [config.source_form_id])

  return (
    <div className="flex flex-col gap-3">
      <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-3)]">引用配置</div>

      <label className="flex flex-col gap-1">
        <span className="text-[11px] text-[var(--text-2)]">来源表单</span>
        <select
          value={config.source_form_id || ''}
          onChange={(e) => {
            const id = Number(e.target.value)
            onChange({ source_form_id: id, source_field_id: '', display_field_id: '' })
          }}
          className="input h-8 text-[12px]"
          disabled={loadingForms}
        >
          <option value="">请选择来源表单</option>
          {forms.map((f) => (
            <option key={f.id} value={f.id}>{f.title || f.name}</option>
          ))}
        </select>
      </label>

      {config.source_form_id > 0 && (
        <>
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-[var(--text-2)]">值字段（作为选项值）</span>
            <select
              value={config.source_field_id || ''}
              onChange={(e) => onChange({ source_field_id: e.target.value })}
              className="input h-8 text-[12px]"
              disabled={loadingFields}
            >
              <option value="">请选择值字段</option>
              {sourceFields.map((f) => (
                <option key={f.id} value={f.id}>{f.label}</option>
              ))}
            </select>
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-[var(--text-2)]">显示字段（作为选项标签）</span>
            <select
              value={config.display_field_id || ''}
              onChange={(e) => onChange({ display_field_id: e.target.value })}
              className="input h-8 text-[12px]"
              disabled={loadingFields}
            >
              <option value="">请选择显示字段</option>
              {sourceFields.map((f) => (
                <option key={f.id} value={f.id}>{f.label}</option>
              ))}
            </select>
          </label>

          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={config.multiple || false}
              onChange={(e) => onChange({ multiple: e.target.checked })}
              className="h-3.5 w-3.5 rounded border-[var(--border)] accent-[var(--accent)]"
            />
            <span className="text-[12px] text-[var(--text-2)]">允许多选</span>
          </label>
        </>
      )}
    </div>
  )
}

/* ── 属性面板 ── */

function FieldPropertyPanel({
  field,
  allFields,
  formId,
  onUpdate,
  onDelete,
  onClose,
  editLocale,
  i18n,
  onTranslationUpdate,
  formSettings,
  onSettingsChange,
}: {
  field: FormField | null
  allFields: FormField[]
  formId: number
  onUpdate: (patch: Partial<FormField>) => void
  onDelete: () => void
  onClose: () => void
  editLocale?: string
  i18n?: FormI18n
  onTranslationUpdate?: (fieldId: string, patch: { label?: string; placeholder?: string; description?: string }) => void
  formSettings?: Record<string, any>
  onSettingsChange?: (patch: Record<string, any>) => void
}) {
  if (!field) {
    return (
      <div className="flex h-full flex-col gap-4 p-4">
        <div className="text-[13px] font-semibold text-[var(--text)]">表单设置</div>

        {/* 数据保留天数（P6-2） */}
        <label className="flex flex-col gap-1">
          <span className="text-[12px] font-medium text-[var(--text)]">数据保留天数</span>
          <input
            type="number"
            value={formSettings?.retention_days ?? 0}
            onChange={(e) => {
              onSettingsChange?.({ retention_days: Math.max(0, Number(e.target.value)) })
            }}
            className="input h-8 text-[12px]"
            min={0}
            placeholder="0"
          />
          <span className="text-[10px] text-[var(--text-3)]">
            0 = 永久保留，&gt;0 = N 天后自动清理过期回复
          </span>
        </label>

        {/* 填写频率限制（P6-3） */}
        <label className="flex flex-col gap-1">
          <span className="text-[12px] font-medium text-[var(--text)]">填写频率限制</span>
          <input
            type="number"
            value={formSettings?.rate_limit_per_ip ?? 0}
            onChange={(e) => {
              onSettingsChange?.({ rate_limit_per_ip: Math.max(0, Number(e.target.value)) })
            }}
            className="input h-8 text-[12px]"
            min={0}
            placeholder="0"
          />
          <span className="text-[10px] text-[var(--text-3)]">
            每个 IP 每分钟最多提交次数，0 = 不限制
          </span>
        </label>

        {/* 启用验证码（P6-3） */}
        <label className="flex items-center justify-between rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2.5">
          <div className="flex flex-col gap-0.5">
            <span className="text-[12px] font-medium text-[var(--text)]">启用验证码</span>
            <span className="text-[11px] text-[var(--text-3)]">开启后填写时需输入图形验证码</span>
          </div>
          <input
            type="checkbox"
            checked={!!formSettings?.require_captcha}
            onChange={(e) => {
              onSettingsChange?.({ require_captcha: e.target.checked })
            }}
            className="h-4 w-4 rounded border-[var(--border)] accent-[var(--accent)]"
          />
        </label>

        {/* 匿名模式开关 */}
        <label className="flex items-center justify-between rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-2.5">
          <div className="flex flex-col gap-0.5">
            <span className="text-[12px] font-medium text-[var(--text)]">匿名模式</span>
            <span className="text-[11px] text-[var(--text-3)]">开启后不收集 IP/UA/用户信息</span>
          </div>
          <input
            type="checkbox"
            checked={!!formSettings?.anonymous_mode}
            onChange={(e) => {
              onSettingsChange?.({ anonymous_mode: e.target.checked })
            }}
            className="h-4 w-4 rounded border-[var(--border)] accent-[var(--accent)]"
          />
        </label>
      </div>
    )
  }

  const meta = FIELD_TYPES[field.type] || { label: field.type, icon: '?' }
  const config = field.config || {}
  const hasOptions = ['select', 'multiselect', 'radio', 'checkbox'].includes(field.type)

  return (
    <div className="flex h-full flex-col overflow-y-auto">
      {/* 标题栏 */}
      <div className="flex items-center justify-between border-b border-[var(--border)] px-3 py-2.5">
        <div className="flex items-center gap-2">
          <span className="flex h-6 w-6 items-center justify-center rounded-md bg-[var(--bg2)] text-[11px] font-bold text-[var(--text-2)]">
            {meta.icon}
          </span>
          <span className="text-[13px] font-semibold text-[var(--text)]">{meta.label}</span>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="flex h-6 w-6 items-center justify-center rounded text-[var(--text-3)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
        >
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5">
            <path d="M3 3l6 6M9 3l-6 6" />
          </svg>
        </button>
      </div>

      <div className="flex flex-col gap-4 p-3">
        {/* 基本属性 */}
        <div className="flex flex-col gap-3">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-3)]">基本属性</div>

          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-[var(--text-2)]">
              {field.type === 'section' ? '分页标题' : '标签'}
            </span>
            <input
              type="text"
              value={field.label}
              onChange={(e) => onUpdate({ label: e.target.value })}
              className="input h-8 text-[12px]"
              placeholder={field.type === 'section' ? '第N页' : `请输入${field.label}`}
            />
          </label>

          {/* section/formula 类型隐藏占位文本、描述、必填 */}
          {field.type !== 'section' && field.type !== 'formula' && (
            <>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">占位文本</span>
                <input
                  type="text"
                  value={field.placeholder || ''}
                  onChange={(e) => onUpdate({ placeholder: e.target.value })}
                  className="input h-8 text-[12px]"
                  placeholder={`请输入${field.label}`}
                />
              </label>

              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">描述</span>
                <input
                  type="text"
                  value={field.description || ''}
                  onChange={(e) => onUpdate({ description: e.target.value })}
                  className="input h-8 text-[12px]"
                  placeholder="可选的字段说明"
                />
              </label>

              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={field.required || false}
                  onChange={(e) => onUpdate({ required: e.target.checked })}
                  className="h-3.5 w-3.5 rounded border-[var(--border)] accent-[var(--accent)]"
                />
                <span className="text-[12px] text-[var(--text-2)]">必填</span>
              </label>

              {/* 敏感数据开关（Run65 P6-4）：仅 text/email/phone/id_card 类型 */}
              {['text', 'email', 'phone', 'id_card'].includes(field.type) && (
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={config.sensitive || false}
                    onChange={(e) => onUpdate({ config: { ...config, sensitive: e.target.checked } })}
                    className="h-3.5 w-3.5 rounded border-[var(--border)] accent-[var(--accent)]"
                  />
                  <span className="text-[12px] text-[var(--text-2)]">敏感数据</span>
                </label>
              )}
            </>
          )}
        </div>

        {/* 翻译编辑（仅非默认语言时显示） */}
        {editLocale && editLocale !== 'zh' && field.type !== 'section' && onTranslationUpdate && (
          <div className="flex flex-col gap-3">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--accent)]">
              {editLocale === 'en' ? 'English 翻译' : `${editLocale} 翻译`}
            </div>

            <label className="flex flex-col gap-1">
              <span className="text-[11px] text-[var(--text-2)]">
                翻译 Label
                <span className="ml-1 text-[var(--text-3)]">（原文: {field.label}）</span>
              </span>
              <input
                type="text"
                value={i18n?.translations?.[editLocale]?.fields?.[field.id]?.label || ''}
                onChange={(e) => onTranslationUpdate(field.id, { label: e.target.value })}
                className="input h-8 text-[12px]"
                placeholder={`翻译: ${field.label}`}
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="text-[11px] text-[var(--text-2)]">
                翻译 Placeholder
                <span className="ml-1 text-[var(--text-3)]">（原文: {field.placeholder || '无'}）</span>
              </span>
              <input
                type="text"
                value={i18n?.translations?.[editLocale]?.fields?.[field.id]?.placeholder || ''}
                onChange={(e) => onTranslationUpdate(field.id, { placeholder: e.target.value })}
                className="input h-8 text-[12px]"
                placeholder={`翻译: ${field.placeholder || ''}`}
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="text-[11px] text-[var(--text-2)]">
                翻译 Description
                <span className="ml-1 text-[var(--text-3)]">（原文: {field.description || '无'}）</span>
              </span>
              <input
                type="text"
                value={i18n?.translations?.[editLocale]?.fields?.[field.id]?.description || ''}
                onChange={(e) => onTranslationUpdate(field.id, { description: e.target.value })}
                className="input h-8 text-[12px]"
                placeholder={`翻译: ${field.description || ''}`}
              />
            </label>
          </div>
        )}

        {/* 类型特定配置 */}
        <div className="flex flex-col gap-3">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-3)]">类型配置</div>

          {field.type === 'text' && (
            <label className="flex flex-col gap-1">
              <span className="text-[11px] text-[var(--text-2)]">最大长度</span>
              <input
                type="number"
                value={config.max_length ?? 200}
                onChange={(e) => onUpdate({ config: { ...config, max_length: Number(e.target.value) } })}
                className="input h-8 text-[12px]"
                min={1}
              />
            </label>
          )}

          {field.type === 'textarea' && (
            <>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">行数</span>
                <input
                  type="number"
                  value={config.rows ?? 4}
                  onChange={(e) => onUpdate({ config: { ...config, rows: Number(e.target.value) } })}
                  className="input h-8 text-[12px]"
                  min={2}
                  max={20}
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">最大长度</span>
                <input
                  type="number"
                  value={config.max_length ?? 2000}
                  onChange={(e) => onUpdate({ config: { ...config, max_length: Number(e.target.value) } })}
                  className="input h-8 text-[12px]"
                  min={1}
                />
              </label>
            </>
          )}

          {field.type === 'number' && (
            <>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">最小值</span>
                <input
                  type="number"
                  value={config.min ?? ''}
                  onChange={(e) => onUpdate({ config: { ...config, min: e.target.value ? Number(e.target.value) : undefined } })}
                  className="input h-8 text-[12px]"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">最大值</span>
                <input
                  type="number"
                  value={config.max ?? ''}
                  onChange={(e) => onUpdate({ config: { ...config, max: e.target.value ? Number(e.target.value) : undefined } })}
                  className="input h-8 text-[12px]"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">步长</span>
                <input
                  type="number"
                  value={config.step ?? 1}
                  onChange={(e) => onUpdate({ config: { ...config, step: Number(e.target.value) } })}
                  className="input h-8 text-[12px]"
                  min={0.01}
                />
              </label>
            </>
          )}

          {field.type === 'rating' && (
            <label className="flex flex-col gap-1">
              <span className="text-[11px] text-[var(--text-2)]">最大评分</span>
              <input
                type="number"
                value={config.max_rating ?? 5}
                onChange={(e) => onUpdate({ config: { ...config, max_rating: Number(e.target.value) } })}
                className="input h-8 text-[12px]"
                min={3}
                max={10}
              />
            </label>
          )}

          {hasOptions && (
            <OptionsEditor
              options={config.options || []}
              onChange={(options) => onUpdate({ config: { ...config, options } })}
            />
          )}

          {field.type === 'formula' && (
            <>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">公式表达式</span>
                <input
                  type="text"
                  value={config.expression || ''}
                  onChange={(e) => onUpdate({ config: { ...config, expression: e.target.value } })}
                  className="input h-8 text-[12px] font-mono"
                  placeholder="{f_qty} * {f_price}"
                />
                <span className="text-[10px] text-[var(--text-3)]">用 {'{field_id}'} 引用其他字段，支持 + - * / % 和括号</span>
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">精度（小数位）</span>
                <input
                  type="number"
                  value={config.precision ?? 2}
                  onChange={(e) => onUpdate({ config: { ...config, precision: Number(e.target.value) } })}
                  className="input h-8 text-[12px]"
                  min={0}
                  max={10}
                />
              </label>
              <div className="rounded-lg border border-[var(--border)] bg-[var(--bg0)] p-2">
                <div className="text-[11px] text-[var(--text-3)] mb-1">可用字段（仅 number 类型）</div>
                <div className="flex flex-wrap gap-1">
                  {allFields
                    .filter((f) => f.type === 'number' && f.id !== field.id)
                    .map((f) => (
                      <span
                        key={f.id}
                        className="inline-flex items-center gap-1 rounded bg-[var(--bg2)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)] font-mono cursor-pointer hover:bg-[var(--accent-soft)] hover:text-[var(--accent)]"
                        onClick={() => {
                          const expr = config.expression || ''
                          const newExpr = expr ? `${expr} {${f.id}}` : `{${f.id}}`
                          onUpdate({ config: { ...config, expression: newExpr } })
                        }}
                        title={`点击插入 {${f.id}}`}
                      >
                        {f.label} ({f.id})
                      </span>
                    ))}
                  {allFields.filter((f) => f.type === 'number' && f.id !== field.id).length === 0 && (
                    <span className="text-[10px] text-[var(--text-3)]">暂无数字字段</span>
                  )}
                </div>
              </div>
            </>
          )}
          {field.type === 'reference' && (
            <ReferenceConfigEditor
              config={config}
              currentFormId={formId}
              onChange={(patch) => onUpdate({ config: { ...config, ...patch } })}
            />

          )}
        </div>

        {/* 条件显示配置 */}
        <div className="flex flex-col gap-3">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-3)]">条件显示</div>
          <ConditionsEditor
            conditions={field.conditions || []}
            logic={field.condition_logic || 'and'}
            allFields={allFields}
            currentFieldId={field.id}
            onChange={(conditions, logic) => onUpdate({ conditions, condition_logic: logic })}
          />
        </div>

        {/* 删除按钮 */}
        <button
          type="button"
          onClick={onDelete}
          className="mt-2 flex items-center justify-center gap-1.5 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-[12px] text-red-400 transition-colors hover:bg-red-500/20"
        >
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
            <path d="M2.5 3.5h7M4.5 3.5V2.5a1 1 0 0 1 1-1h1a1 1 0 0 1 1 1v1M5 5.5v3M7 5.5v3M3.5 3.5l.5 6.5a1 1 0 0 0 1 1h2a1 1 0 0 0 1-1l.5-6.5" />
          </svg>
          删除此字段
        </button>
      </div>
    </div>
  )
}

/* ── 选项编辑器 ── */

function OptionsEditor({
  options,
  onChange,
}: {
  options: FieldOption[]
  onChange: (options: FieldOption[]) => void
}) {
  const addOption = () => {
    const idx = options.length + 1
    onChange([...options, { label: `选项${idx}`, value: `opt${idx}` }])
  }

  const updateOption = (i: number, patch: Partial<FieldOption>) => {
    const next = options.map((o, j) => (j === i ? { ...o, ...patch } : o))
    onChange(next)
  }

  const removeOption = (i: number) => {
    onChange(options.filter((_, j) => j !== i))
  }

  const moveOption = (i: number, dir: -1 | 1) => {
    const j = i + dir
    if (j < 0 || j >= options.length) return
    const next = [...options]
    ;[next[i], next[j]] = [next[j], next[i]]
    onChange(next)
  }

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between">
        <span className="text-[11px] text-[var(--text-2)]">选项列表</span>
        <button
          type="button"
          onClick={addOption}
          className="text-[11px] text-[var(--accent)] hover:underline"
        >
          + 添加
        </button>
      </div>
      {options.map((opt, i) => (
        <div key={i} className="flex items-center gap-1">
          <input
            type="text"
            value={opt.label}
            onChange={(e) => updateOption(i, { label: e.target.value })}
            className="input h-7 flex-1 text-[11px]"
            placeholder="显示文本"
          />
          <input
            type="text"
            value={opt.value}
            onChange={(e) => updateOption(i, { value: e.target.value })}
            className="input h-7 w-20 font-mono text-[11px]"
            placeholder="值"
          />
          <button
            type="button"
            onClick={() => moveOption(i, -1)}
            disabled={i === 0}
            className="flex h-5 w-5 items-center justify-center rounded text-[var(--text-3)] hover:bg-[var(--bg2)] disabled:opacity-30"
          >
            <svg width="8" height="8" viewBox="0 0 8 8" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M1 5l3-3 3 3" /></svg>
          </button>
          <button
            type="button"
            onClick={() => moveOption(i, 1)}
            disabled={i === options.length - 1}
            className="flex h-5 w-5 items-center justify-center rounded text-[var(--text-3)] hover:bg-[var(--bg2)] disabled:opacity-30"
          >
            <svg width="8" height="8" viewBox="0 0 8 8" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M1 3l3 3 3-3" /></svg>
          </button>
          <button
            type="button"
            onClick={() => removeOption(i)}
            className="flex h-5 w-5 items-center justify-center rounded text-[var(--text-3)] hover:bg-red-500/10 hover:text-red-400"
          >
            <svg width="8" height="8" viewBox="0 0 8 8" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M2 2l4 4M6 2l-4 4" /></svg>
          </button>
        </div>
      ))}
    </div>
  )
}

/* ── 条件显示编辑器 ── */

const OPERATORS: { value: FieldCondition['operator']; label: string }[] = [
  { value: 'eq', label: '等于' },
  { value: 'neq', label: '不等于' },
  { value: 'contains', label: '包含' },
  { value: 'gt', label: '大于' },
  { value: 'lt', label: '小于' },
]

function ConditionsEditor({
  conditions,
  logic,
  allFields,
  currentFieldId,
  onChange,
}: {
  conditions: FieldCondition[]
  logic: 'and' | 'or'
  allFields: FormField[]
  currentFieldId: string
  onChange: (conditions: FieldCondition[], logic: 'and' | 'or') => void
}) {
  // 排除当前字段自身，避免循环引用
  const availableFields = allFields.filter((f) => f.id !== currentFieldId)

  const addCondition = () => {
    if (availableFields.length === 0) return
    onChange(
      [...conditions, { field_id: availableFields[0].id, operator: 'eq', value: '' }],
      logic,
    )
  }

  const updateCondition = (i: number, patch: Partial<FieldCondition>) => {
    const next = conditions.map((c, j) => (j === i ? { ...c, ...patch } : c))
    onChange(next, logic)
  }

  const removeCondition = (i: number) => {
    onChange(conditions.filter((_, j) => j !== i), logic)
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <span className="text-[11px] text-[var(--text-2)]">条件显示规则</span>
        <button
          type="button"
          onClick={addCondition}
          disabled={availableFields.length === 0}
          className="text-[11px] text-[var(--accent)] hover:underline disabled:opacity-40"
        >
          + 添加条件
        </button>
      </div>

      {conditions.length === 0 && (
        <div className="rounded-lg border border-dashed border-[var(--border)] py-4 text-center text-[11px] text-[var(--text-3)]">
          无条件限制，始终显示
        </div>
      )}

      {conditions.length > 1 && (
        <div className="flex items-center gap-2">
          <span className="text-[11px] text-[var(--text-3)]">满足</span>
          <select
            value={logic}
            onChange={(e) => onChange(conditions, e.target.value as 'and' | 'or')}
            className="input h-6 flex-1 text-[11px]"
          >
            <option value="and">全部条件 (AND)</option>
            <option value="or">任一条件 (OR)</option>
          </select>
          <span className="text-[11px] text-[var(--text-3)]">时显示</span>
        </div>
      )}

      {conditions.map((cond, i) => (
        <div key={i} className="flex flex-col gap-1 rounded-lg border border-[var(--border)] bg-[var(--bg0)] p-2">
          <div className="flex items-center gap-1">
            <span className="shrink-0 text-[10px] text-[var(--text-3)]">当</span>
            <select
              value={cond.field_id}
              onChange={(e) => updateCondition(i, { field_id: e.target.value })}
              className="input h-6 flex-1 text-[11px]"
            >
              {availableFields.map((f) => (
                <option key={f.id} value={f.id}>{f.label}</option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => removeCondition(i)}
              className="flex h-5 w-5 shrink-0 items-center justify-center rounded text-[var(--text-3)] hover:bg-red-500/10 hover:text-red-400"
            >
              <svg width="8" height="8" viewBox="0 0 8 8" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M2 2l4 4M6 2l-4 4" /></svg>
            </button>
          </div>
          <div className="flex items-center gap-1">
            <select
              value={cond.operator}
              onChange={(e) => updateCondition(i, { operator: e.target.value as FieldCondition['operator'] })}
              className="input h-6 w-20 text-[11px]"
            >
              {OPERATORS.map((op) => (
                <option key={op.value} value={op.value}>{op.label}</option>
              ))}
            </select>
            <input
              type="text"
              value={cond.value ?? ''}
              onChange={(e) => updateCondition(i, { value: e.target.value })}
              className="input h-6 flex-1 text-[11px]"
              placeholder="值"
            />
          </div>
        </div>
      ))}
    </div>
  )
}

/* ── 主编辑器页面 ── */

/* ── P6-3: 表单设置面板（频率限制 + 验证码） ── */

function FormSettingsPanel({
  settings,
  onSave,
  onClose,
}: {
  settings: Record<string, any>
  onSave: (s: Record<string, any>) => void
  onClose: () => void
}) {
  const [rateLimit, setRateLimit] = useState<number>(settings.rate_limit_per_ip ?? 0)
  const [requireCaptcha, setRequireCaptcha] = useState<boolean>(settings.require_captcha ?? false)

  const handleSave = () => {
    onSave({ ...settings, rate_limit_per_ip: rateLimit, require_captcha: requireCaptcha })
  }

  return (
    <div className="flex h-full flex-col">
      {/* 标题栏 */}
      <div className="flex items-center justify-between border-b border-[var(--border)] px-3 py-2">
        <span className="text-[13px] font-semibold text-[var(--text)]">表单设置</span>
        <button
          type="button"
          onClick={onClose}
          className="flex h-6 w-6 items-center justify-center rounded text-[var(--text-3)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
        >
          ✕
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-3">
        {/* 频率限制 */}
        <div className="mb-5">
          <label className="mb-1 block text-[12px] font-medium text-[var(--text)]">频率限制</label>
          <p className="mb-2 text-[11px] text-[var(--text-3)]">
            限制每个 IP 在指定时间窗口内的提交次数。设置为 0 表示不限制。
          </p>
          <div className="flex items-center gap-2">
            <input
              type="number"
              min={0}
              max={1000}
              value={rateLimit}
              onChange={(e) => setRateLimit(Math.max(0, Number(e.target.value)))}
              className="input w-20 text-[13px]"
            />
            <span className="text-[12px] text-[var(--text-3)]">次/分钟</span>
          </div>
          {rateLimit > 0 && (
            <p className="mt-1 text-[11px] text-[var(--ok)]">
              ✓ 已启用：每 IP 每分钟最多 {rateLimit} 次提交，超出返回 429
            </p>
          )}
        </div>

        {/* 验证码 */}
        <div className="mb-5">
          <label className="mb-1 block text-[12px] font-medium text-[var(--text)]">验证码</label>
          <p className="mb-2 text-[11px] text-[var(--text-3)]">
            启用后，填写人需要输入图形验证码才能提交表单。
          </p>
          <button
            type="button"
            onClick={() => setRequireCaptcha(!requireCaptcha)}
            className={`flex h-8 items-center gap-2 rounded-lg px-3 text-[12px] font-medium transition-colors ${
              requireCaptcha
                ? 'bg-[var(--accent)] text-white'
                : 'border border-[var(--border)] text-[var(--text-2)] hover:bg-[var(--bg2)]'
            }`}
          >
            <div className={`h-4 w-7 rounded-full transition-colors ${requireCaptcha ? 'bg-white/30' : 'bg-[var(--bg2)]'}`}>
              <div className={`h-4 w-4 rounded-full bg-white shadow transition-transform ${requireCaptcha ? 'translate-x-3' : 'translate-x-0'}`} />
            </div>
            {requireCaptcha ? '已启用' : '未启用'}
          </button>
          {requireCaptcha && (
            <p className="mt-1 text-[11px] text-[var(--ok)]">
              ✓ 已启用：填写页将显示 4 位数字图形验证码
            </p>
          )}
        </div>
      </div>

      {/* 保存按钮 */}
      <div className="border-t border-[var(--border)] p-3">
        <button
          type="button"
          onClick={handleSave}
          className="btn btn-primary h-8 w-full text-[12px]"
        >
          保存设置
        </button>
      </div>
    </div>
  )
}

export default function FormEditorPage() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const formId = Number(id)

  const [definition, setDefinition] = useState<FormDefinition>({ title: '', description: '', fields: [], layout: {} })
  const [selectedFieldId, setSelectedFieldId] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [previewMode, setPreviewMode] = useState(false)
  const [editLocale, setEditLocale] = useState<string>('zh')
  const [activeId, setActiveId] = useState<string | null>(null)
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const [hasUnsaved, setHasUnsaved] = useState(false)
  // P6-3: 表单设置（rate_limit_per_ip / require_captcha）
  const [formSettings, setFormSettings] = useState<Record<string, any>>({})
  const [showSettings, setShowSettings] = useState(false)

  // ── 表单设置（匿名模式等） ──
  const [formSettings, setFormSettings] = useState<Record<string, any>>({})

  // ── 保存为模板（P4-2） ──
  const [tplDialogOpen, setTplDialogOpen] = useState(false)
  const [tplName, setTplName] = useState('')
  const [tplDesc, setTplDesc] = useState('')
  const [tplSaving, setTplSaving] = useState(false)

  // 加载表单
  useEffect(() => {
    if (!formId) return
    setLoading(true)
    formsApi
      .get(formId)
      .then((f) => {
        const def = (f.definition || {}) as Record<string, any>
        setDefinition({
          title: def.title || f.title || f.name,
          description: def.description || '',
          fields: (def.fields || []).map((field: FormField, i: number) => ({
            ...field,
            order: field.order ?? i,
          })),
          layout: def.layout || {},
          i18n: def.i18n || undefined,
        })
        // P6-3: 加载表单设置
        setFormSettings(f.settings || {})
      })
      .catch((e) => setError(e?.message || '加载失败'))
      .finally(() => setLoading(false))
  }, [formId])

  // 自动保存（防抖 1.5s）
  const scheduleSave = useCallback(() => {
    setHasUnsaved(true)
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current)
    saveTimerRef.current = setTimeout(async () => {
      if (!formId) return
      setSaving(true)
      try {
        await formsApi.update(formId, { definition, settings: formSettings })
        setHasUnsaved(false)
      } catch (e: any) {
        toast.error(e?.message || '保存失败')
      } finally {
        setSaving(false)
      }
    }, 1500)
  }, [formId, definition, formSettings])

  // 字段操作
  const addField = useCallback((type: string) => {
    const meta = FIELD_TYPES[type]
    if (!meta) return
    const newField: FormField = {
      id: genId(),
      type,
      label: meta.label,
      placeholder: '',
      required: false,
      config: { ...meta.defaultConfig },
      visible: true,
    }
    setDefinition((prev) => {
      const next = { ...prev, fields: [...prev.fields, newField] }
      return next
    })
    setSelectedFieldId(newField.id)
    setTimeout(scheduleSave, 0)
  }, [scheduleSave])

  const updateField = useCallback((fieldId: string, patch: Partial<FormField>) => {
    setDefinition((prev) => ({
      ...prev,
      fields: prev.fields.map((f) => (f.id === fieldId ? { ...f, ...patch } : f)),
    }))
    setTimeout(scheduleSave, 0)
  }, [scheduleSave])

  const deleteField = useCallback((fieldId: string) => {
    setDefinition((prev) => ({
      ...prev,
      fields: prev.fields.filter((f) => f.id !== fieldId),
    }))
    setSelectedFieldId((prev) => (prev === fieldId ? null : prev))
    setTimeout(scheduleSave, 0)
  }, [scheduleSave])

  const duplicateField = useCallback((fieldId: string) => {
    setDefinition((prev) => {
      const idx = prev.fields.findIndex((f) => f.id === fieldId)
      if (idx < 0) return prev
      const orig = prev.fields[idx]
      const copy: FormField = {
        ...orig,
        id: genId(),
        label: orig.label + ' (副本)',
        config: { ...orig.config },
      }
      const fields = [...prev.fields]
      fields.splice(idx + 1, 0, copy)
      return { ...prev, fields }
    })
    setTimeout(scheduleSave, 0)
  }, [scheduleSave])

  // ── i18n 多语言操作 ──

  const addLanguage = useCallback((lang: string) => {
    setDefinition((prev) => {
      const i18n = prev.i18n || {
        supported_languages: ['zh'],
        default_language: 'zh',
        translations: {},
      }
      if (i18n.supported_languages.includes(lang)) return prev
      return {
        ...prev,
        i18n: {
          ...i18n,
          supported_languages: [...i18n.supported_languages, lang],
          translations: {
            ...i18n.translations,
            [lang]: { fields: {}, layout: {} },
          },
        },
      }
    })
    setEditLocale(lang)
    setTimeout(scheduleSave, 0)
  }, [scheduleSave])

  const updateFieldTranslation = useCallback(
    (fieldId: string, patch: { label?: string; placeholder?: string; description?: string }) => {
      setDefinition((prev) => {
        if (!prev.i18n) return prev
        const langTrans = prev.i18n.translations[editLocale] || { fields: {}, layout: {} }
        const fieldTrans = langTrans.fields?.[fieldId] || {}
        return {
          ...prev,
          i18n: {
            ...prev.i18n,
            translations: {
              ...prev.i18n.translations,
              [editLocale]: {
                ...langTrans,
                fields: {
                  ...langTrans.fields,
                  [fieldId]: { ...fieldTrans, ...patch },
                },
              },
            },
          },
        }
      })
      setTimeout(scheduleSave, 0)
    },
    [editLocale, scheduleSave],
  )
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  )

  const handleDragStart = useCallback((event: DragStartEvent) => {
    setActiveId(event.active.id as string)
  }, [])

  const handleDragEnd = useCallback((event: DragEndEvent) => {
    const { active, over } = event
    setActiveId(null)
    if (!over || active.id === over.id) return

    setDefinition((prev) => {
      const oldIndex = prev.fields.findIndex((f) => f.id === active.id)
      const newIndex = prev.fields.findIndex((f) => f.id === over.id)
      if (oldIndex < 0 || newIndex < 0) return prev
      return { ...prev, fields: arrayMove(prev.fields, oldIndex, newIndex) }
    })
    setTimeout(scheduleSave, 0)
  }, [scheduleSave])

  // 手动保存
  const handleSave = useCallback(async () => {
    if (!formId) return
    setSaving(true)
    try {
      await formsApi.update(formId, { definition, settings: formSettings })
      setHasUnsaved(false)
      toast.success('已保存')
    } catch (e: any) {
      toast.error(e?.message || '保存失败')
    } finally {
      setSaving(false)
    }
  }, [formId, definition, formSettings])

  // P6-3: 保存表单设置（rate_limit_per_ip / require_captcha）
  const saveFormSettings = useCallback(async (newSettings: Record<string, any>) => {
    if (!formId) return
    setFormSettings(newSettings)
    setSaving(true)
    try {
      await formsApi.update(formId, { settings: newSettings })
      toast.success('设置已保存')
    } catch (e: any) {
      toast.error(e?.message || '保存设置失败')
    } finally {
      setSaving(false)
    }
  }, [formId])

  // 保存为模板
  const handleSaveAsTemplate = useCallback(async () => {
    if (!formId || !tplName.trim()) return
    setTplSaving(true)
    try {
      await formsApi.saveAsTemplate(formId, {
        name: tplName.trim(),
        description: tplDesc.trim(),
      })
      toast.success('已保存为模板')
      setTplDialogOpen(false)
      setTplName('')
      setTplDesc('')
    } catch (e: any) {
      toast.error(e?.message || '保存失败')
    } finally {
      setTplSaving(false)
    }
  }, [formId, tplName, tplDesc])

  const selectedField = definition.fields.find((f) => f.id === selectedFieldId) || null
  const activeField = definition.fields.find((f) => f.id === activeId) || null

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center">
        <span className="inline-block h-5 w-5 animate-spin rounded-full border-2 border-[#3a3a41] border-t-[#3b82f6]" />
      </div>
    )
  }

  if (error) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4">
        <div className="text-[14px] text-red-400">{error}</div>
        <button onClick={() => navigate('/forms')} className="btn btn-ghost text-[12px]">
          返回表单列表
        </button>
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col">
      {/* 顶栏 */}
      <div className="ds-glass flex h-[44px] shrink-0 items-center gap-3 border-b border-[var(--border)] px-4">
        <button
          type="button"
          onClick={() => navigate('/forms')}
          className="flex h-7 items-center gap-1 rounded-lg px-2 text-[12px] text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
        >
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5">
            <path d="M7.5 2.5l-4 4 4 4" />
          </svg>
          返回
        </button>

        <div className="h-4 w-px bg-[var(--border)]" />

        <input
          type="text"
          value={definition.title}
          onChange={(e) => { setDefinition((p) => ({ ...p, title: e.target.value })); setTimeout(scheduleSave, 0) }}
          className="h-7 flex-1 bg-transparent text-[14px] font-semibold text-[var(--text)] outline-none placeholder:text-[var(--text-3)]"
          placeholder="表单标题"
        />

        {/* 语言切换 Tab */}
        {!previewMode && (
          <div className="flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--bg2)] p-0.5">
            <button
              type="button"
              onClick={() => setEditLocale('zh')}
              className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
                editLocale === 'zh'
                  ? 'bg-[var(--accent)] text-white shadow-sm'
                  : 'text-[var(--text-2)] hover:text-[var(--text)]'
              }`}
            >
              中文
            </button>
            {definition.i18n?.supported_languages
              .filter((l) => l !== 'zh')
              .map((lang) => (
                <button
                  key={lang}
                  type="button"
                  onClick={() => setEditLocale(lang)}
                  className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
                    editLocale === lang
                      ? 'bg-[var(--accent)] text-white shadow-sm'
                      : 'text-[var(--text-2)] hover:text-[var(--text)]'
                  }`}
                >
                  {lang === 'en' ? 'English' : lang}
                </button>
              ))}
            <button
              type="button"
              onClick={() => addLanguage('en')}
              className="rounded-md px-2 py-1 text-[11px] text-[var(--accent)] hover:bg-[var(--accent-soft)]"
              title="添加 English 语言"
            >
              + 语言
            </button>
          </div>
        )}

        <div className="flex items-center gap-2">
          {/* 保存状态 */}
          {saving && (
            <span className="text-[11px] text-[var(--text-3)]">保存中...</span>
          )}
          {hasUnsaved && !saving && (
            <span className="text-[11px] text-[var(--text-warn)]">未保存</span>
          )}

          {/* 预览切换 */}
          {!showSettings && (
          <button
            type="button"
            onClick={() => setPreviewMode(!previewMode)}
            className={`flex h-7 items-center gap-1.5 rounded-lg px-3 text-[12px] font-medium transition-colors ${
              previewMode
                ? 'bg-[var(--accent)] text-white'
                : 'text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]'
            }`}
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
              {previewMode ? (
                <path d="M1.5 6s2-3.5 4.5-3.5S10.5 6 10.5 6s-2 3.5-4.5 3.5S1.5 6 1.5 6z" />
              ) : (
                <>
                  <circle cx="6" cy="6" r="1.5" />
                  <path d="M1 6c1.5-2.5 3.5-3.5 5-3.5s3.5 1 5 3.5c-1.5 2.5-3.5 3.5-5 3.5s-3.5-1-5-3.5z" />
                </>
              )}
            </svg>
            {previewMode ? '编辑' : '预览'}
          </button>
          )}

          {/* P6-3: 表单设置 */}
          <button
            type="button"
            onClick={() => { setShowSettings(!showSettings); setSelectedFieldId(null); setPreviewMode(false) }}
            className={`flex h-7 items-center gap-1.5 rounded-lg px-3 text-[12px] font-medium transition-colors ${
              showSettings
                ? 'bg-[var(--accent)] text-white'
                : 'text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]'
            }`}
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
              <circle cx="6" cy="6" r="1.5" />
              <path d="M6 1v1.5M6 9.5V11M1 6h1.5M9.5 6H11M2.4 2.4l1 1M8.6 8.6l1 1M2.4 9.6l1-1M8.6 3.4l1-1" />
            </svg>
            设置
          </button>

          {/* 外部集成（P7-2：第三方表单 Webhook 接收） */}
          <button
            type="button"
            onClick={() => navigate('/forms/external-mappings')}
            className="flex h-7 items-center gap-1.5 rounded-lg px-3 text-[12px] font-medium text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
            title="外部表单集成（Typeform / JotForm / Tally Webhook 接收）"
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
              <path d="M4.5 7.5l3-3M5 3.5 6.2 2.3a2 2 0 0 1 2.8 2.8L7.8 6.3M7 8.5 5.8 9.7a2 2 0 0 1-2.8-2.8L4.2 5.7" />
            </svg>
            外部集成
          </button>

          {/* 嵌入代码（P7-3） */}
          <button
            type="button"
            onClick={() => navigate(`/forms/${formId}/embed`)}
            className="flex h-7 items-center gap-1.5 rounded-lg px-3 text-[12px] font-medium text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
            title="获取嵌入代码（iframe / JS SDK）"
            data-testid="editor-embed-button"
          >
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.2">
              <path d="M5 4 1.5 8 5 12M11 4l3.5 4-3.5 4" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            嵌入
          </button>

          {/* 保存为模板 */}
          <button
            type="button"
            onClick={() => {
              setTplName(definition.title || '我的模板')
              setTplDesc('')
              setTplDialogOpen(true)
            }}
            className="flex h-7 items-center gap-1.5 rounded-lg px-3 text-[12px] font-medium text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
            title="保存为模板"
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
              <rect x="1.5" y="1.5" width="9" height="9" rx="1.5" />
              <path d="M4 1.5V4h4V1.5" />
              <path d="M1.5 7.5h9" />
            </svg>
            保存为模板
          </button>

          {/* 数据归档 */}
          <button
            type="button"
            onClick={() => navigate(`/forms/${formId}/archive`)}
            className="flex h-7 items-center gap-1.5 rounded-lg px-3 text-[12px] font-medium text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
            title="数据归档"
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
              <rect x="1.5" y="1.5" width="9" height="9" rx="1.5" />
              <path d="M1.5 4.5h9" />
              <path d="M4 7h4" />
            </svg>
            数据归档
          </button>

          {/* P5-5：开放 API */}
          <button
            type="button"
            onClick={() => navigate(`/forms/${formId}/apikeys`)}
            className="flex h-7 items-center gap-1.5 rounded-lg px-3 text-[12px] font-medium text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
            title="配置表单数据开放 API"
          >
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4" />
            </svg>
            开放 API
          </button>

          {/* P5-4: Webhook 配置入口 */}
          <button
            type="button"
            onClick={() => navigate(`/forms/${formId}/webhooks`)}
            className="flex h-7 items-center gap-1.5 rounded-lg px-3 text-[12px] font-medium text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
            title="Webhook 回调配置"
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
              <path d="M2 6h8M6 2v8M3 3l6 6M9 3l-6 6" />
            </svg>
            Webhook
          </button>

          {/* P7-1: OpenAPI 文档入口 */}
          <button
            type="button"
            onClick={() => navigate(`/forms/${formId}/openapi`)}
            className="flex h-7 items-center gap-1.5 rounded-lg px-3 text-[12px] font-medium text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
            title="OpenAPI 文档"
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
              <circle cx="6" cy="6" r="4.5" />
              <path d="M6 3.5V6l1.8 1.8" />
            </svg>
            OpenAPI
          </button>

          {/* 审计日志入口 */}
          <button
            type="button"
            onClick={() => navigate(`/forms/${id}/audit-logs`)}
            className="flex h-7 items-center gap-1.5 rounded-lg px-3 text-[12px] font-medium text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
            title="查看审计日志"
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
              <rect x="1.5" y="2" width="9" height="8" rx="1" />
              <path d="M4 5h4M4 7h2.5" />
              <path d="M3.5 2V1" />
            </svg>
            审计日志

          {/* P7-4 QR 码 */}
          <button
            type="button"
            onClick={() => navigate('/forms/qrcode')}
            className="flex h-7 items-center gap-1.5 rounded-lg px-3 text-[12px] font-medium text-[var(--text-2)] hover:bg-[var(--bg2)] hover:text-[var(--text)]"
            title="二维码管理"
          >
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.2">
              <rect x="1" y="1" width="4" height="4" rx="0.5" />
              <rect x="7" y="1" width="4" height="4" rx="0.5" />
              <rect x="1" y="7" width="4" height="4" rx="0.5" />
              <rect x="7" y="7" width="1" height="1" />
              <rect x="9" y="7" width="1" height="1" />
              <rect x="7" y="9" width="1" height="1" />
              <rect x="9" y="9" width="2" height="1" />
              <rect x="11" y="7" width="1" height="2" />
            </svg>
            QR 码
          </button>

          {/* 保存 */}
          <button
            type="button"
            onClick={handleSave}
            disabled={saving}
            className="btn btn-primary h-7 px-4 text-[12px]"
          >
            保存
          </button>
        </div>
      </div>

      {/* 主体 */}
      <div className="flex min-h-0 flex-1">
        {!previewMode ? (
          <>
            {/* 左侧：字段面板 */}
            <div className="w-[220px] shrink-0 border-r border-[var(--border)] bg-[var(--bg-card)]">
              <FieldPalette onAdd={addField} />
            </div>

            {/* 中间：字段列表 */}
            <div className="flex min-w-0 flex-1 flex-col overflow-y-auto bg-[var(--bg0)] p-4">
              {definition.fields.length === 0 ? (
                <div className="flex flex-1 flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed border-[var(--border)] py-16">
                  <div className="text-[14px] text-[var(--text-3)]">从左侧拖入字段来构建表单</div>
                  <div className="text-[12px] text-[var(--text-3)]">或点击字段类型直接添加</div>
                </div>
              ) : (
                <DndContext
                  sensors={sensors}
                  collisionDetection={closestCenter}
                  onDragStart={handleDragStart}
                  onDragEnd={handleDragEnd}
                >
                  <SortableContext
                    items={definition.fields.map((f) => f.id)}
                    strategy={verticalListSortingStrategy}
                  >
                    <div className="flex flex-col gap-2">
                      {definition.fields.map((field) => (
                        <SortableFieldCard
                          key={field.id}
                          field={field}
                          isSelected={selectedFieldId === field.id}
                          onSelect={() => setSelectedFieldId(field.id)}
                          onDelete={() => deleteField(field.id)}
                          onDuplicate={() => duplicateField(field.id)}
                        />
                      ))}
                    </div>
                  </SortableContext>
                  <DragOverlay>
                    {activeField ? <DragOverlayCard field={activeField} /> : null}
                  </DragOverlay>
                </DndContext>
              )}
            </div>

            {/* 右侧：属性面板（无选中字段时显示表单设置）+ 数据同步 */}
            <div className="flex w-[280px] shrink-0 flex-col border-l border-[var(--border)] bg-[var(--bg-card)]">
              <div className="min-h-0 flex-1 overflow-y-auto">
                <FieldPropertyPanel
                  field={selectedField}
                  allFields={definition.fields}
                  formId={formId}
                  onUpdate={(patch) => selectedField && updateField(selectedField.id, patch)}
                  onDelete={() => selectedField && deleteField(selectedField.id)}
                  onClose={() => setSelectedFieldId(null)}
                  editLocale={editLocale}
                  i18n={definition.i18n}
                  onTranslationUpdate={updateFieldTranslation}
                  formSettings={formSettings}
                  onSettingsChange={(patch) => {
                    setFormSettings((prev) => ({ ...prev, ...patch }))
                    setTimeout(scheduleSave, 0)
                  }}
                />
              </div>
              <FormSyncConfigPanel formId={formId} fields={definition.fields} />
            </div>
          </>
        ) : (
          /* 预览模式 */
          <FormPreview definition={definition} />
        )}
      </div>

      {/* 保存为模板弹窗 */}
      {tplDialogOpen && (
        <Modal title="保存为模板" onClose={() => setTplDialogOpen(false)}>
          <div className="flex flex-col gap-4 p-5">
            <div>
              <label className="mb-1 block text-[12px] text-[var(--text-2)]">模板名称</label>
              <input
                type="text"
                value={tplName}
                onChange={(e) => setTplName(e.target.value)}
                className="input w-full text-[13px]"
                placeholder="如 我的满意度调查"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] text-[var(--text-2)]">模板描述（选填）</label>
              <input
                type="text"
                value={tplDesc}
                onChange={(e) => setTplDesc(e.target.value)}
                className="input w-full text-[13px]"
                placeholder="简要描述模板用途"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button onClick={() => setTplDialogOpen(false)} className="btn btn-ghost text-[12px]">
                取消
              </button>
              <button
                onClick={handleSaveAsTemplate}
                disabled={tplSaving || !tplName.trim()}
                className="btn btn-primary text-[12px]"
              >
                {tplSaving ? '保存中...' : '保存'}
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  )
}
