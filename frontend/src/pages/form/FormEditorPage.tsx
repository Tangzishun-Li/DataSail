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
  type DragOverEvent,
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
import { toast } from '../../lib/toast'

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
  description?: string
  conditions?: FieldCondition[]
  condition_logic?: 'and' | 'or'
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
    defaultConfig: { format: 'cn' },
    description: '电话号码',
  },
  url: {
    label: '链接',
    icon: '🔗',
    category: '基础',
    defaultConfig: { schemes: ['http', 'https'] },
    description: '网页链接',
  },
  id_card: {
    label: '身份证',
    icon: '🪪',
    category: '高级',
    defaultConfig: { country: 'cn' },
    description: '身份证号码',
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
  signature: {
    label: '签名',
    icon: '✍',
    category: '高级',
    defaultConfig: { width: 300, height: 150, pen_color: '#000000', pen_width: 2 },
    description: '手写签名',
  money: {
    label: '金额',
    icon: '💰',
    category: '高级',
    defaultConfig: { currency: 'CNY', min: 0, max: null, precision: 2, symbol: true },
    description: '货币金额',
  },
  section: {
    label: '分页符',
    icon: '📄',
    category: '布局',
    defaultConfig: {},
    description: '分隔表单为多页',
  },
  address: {
    label: '地址',
    icon: '📍',
    category: '高级',
    defaultConfig: { levels: ['province', 'city', 'district', 'street'] },
    description: '省市区街道级联选择',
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
        id={`field-${field.id}`}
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

  return (
    <div
      id={`field-${field.id}`}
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

/* ── 确认弹窗 ── */

function ConfirmDialog({
  open,
  title,
  message,
  onConfirm,
  onCancel,
}: {
  open: boolean
  title: string
  message: string
  onConfirm: () => void
  onCancel: () => void
}) {
  if (!open) return null
  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/40" onClick={onCancel}>
      <div
        className="w-[320px] rounded-xl border border-[var(--border)] bg-[var(--bg-card)] p-4 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-2 text-[14px] font-semibold text-[var(--text)]">{title}</div>
        <div className="mb-4 text-[12px] text-[var(--text-2)]">{message}</div>
        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={onCancel}
            className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[12px] text-[var(--text-2)] hover:bg-[var(--bg-hover)]"
          >
            取消
          </button>
          <button
            type="button"
            onClick={onConfirm}
            className="rounded-lg bg-red-500 px-3 py-1.5 text-[12px] font-medium text-white hover:bg-red-600"
          >
            确认删除
          </button>
        </div>
      </div>
    </div>
  )
}

/* ── 属性面板 ── */

function FieldPropertyPanel({
  field,
  allFields,
  onUpdate,
  onDelete,
  onClose,
}: {
  field: FormField | null
  allFields: FormField[]
  onUpdate: (patch: Partial<FormField>) => void
  onDelete: () => void
  onClose: () => void
}) {
  if (!field) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-4 text-center">
        <div className="text-[13px] text-[var(--text-3)]">选择一个字段来编辑属性</div>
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

          {/* section 类型隐藏占位文本、描述、必填 */}
          {field.type !== 'section' && (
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
            </>
          )}
        </div>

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

          {field.type === 'phone' && (
            <label className="flex flex-col gap-1">
              <span className="text-[11px] text-[var(--text-2)]">格式</span>
              <select
                value={config.format ?? 'cn'}
                onChange={(e) => onUpdate({ config: { ...config, format: e.target.value } })}
                className="input h-8 text-[12px]"
              >
                <option value="cn">中国手机号</option>
                <option value="intl">国际电话</option>
              </select>
            </label>
          )}

          {field.type === 'url' && (
            <label className="flex flex-col gap-1">
              <span className="text-[11px] text-[var(--text-2)]">允许协议</span>
              <div className="flex gap-3">
                {['http', 'https'].map((s) => (
                  <label key={s} className="flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={(config.schemes ?? ['http', 'https']).includes(s)}
                      onChange={(e) => {
                        const cur = config.schemes ?? ['http', 'https']
                        const next = e.target.checked ? [...cur, s] : cur.filter((x: string) => x !== s)
                        onUpdate({ config: { ...config, schemes: next } })
                      }}
                      className="h-3.5 w-3.5 rounded border-[var(--border)] accent-[var(--accent)]"
                    />
                    <span className="text-[12px] text-[var(--text-2)]">{s}</span>
                  </label>
                ))}
              </div>
            </label>
          )}

          {field.type === 'id_card' && (
            <label className="flex flex-col gap-1">
              <span className="text-[11px] text-[var(--text-2)]">国家</span>
              <select
                value={config.country ?? 'cn'}
                onChange={(e) => onUpdate({ config: { ...config, country: e.target.value } })}
                className="input h-8 text-[12px]"
              >
                <option value="cn">中国（18位）</option>
              </select>
            </label>
          {field.type === 'address' && (
            <div className="flex flex-col gap-2">
              <span className="text-[11px] text-[var(--text-2)]">启用级别</span>
              {[
                { key: 'province', label: '省/市' },
                { key: 'city', label: '市/区' },
                { key: 'district', label: '区/县' },
                { key: 'street', label: '街道（自由输入）' },
              ].map(({ key, label }) => {
                const levels: string[] = config.levels || ['province', 'city', 'district', 'street']
                const checked = levels.includes(key)
                return (
                  <label key={key} className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(e) => {
                        const next = e.target.checked
                          ? [...levels, key]
                          : levels.filter((l: string) => l !== key)
                        onUpdate({ config: { ...config, levels: next } })
                      }}
                      className="h-3.5 w-3.5 rounded border-[var(--border)] accent-[var(--accent)]"
                    />
                    <span className="text-[12px] text-[var(--text-2)]">{label}</span>
                  </label>
                )
              })}
            </div>
          {field.type === 'signature' && (
            <>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">画布宽度</span>
                <input
                  type="number"
                  value={config.width ?? 300}
                  onChange={(e) => onUpdate({ config: { ...config, width: Number(e.target.value) } })}
                  className="input h-8 text-[12px]"
                  min={100}
                  max={800}
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">画布高度</span>
                <input
                  type="number"
                  value={config.height ?? 150}
                  onChange={(e) => onUpdate({ config: { ...config, height: Number(e.target.value) } })}
                  className="input h-8 text-[12px]"
                  min={50}
                  max={400}
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">笔颜色</span>
                <input
                  type="color"
                  value={config.pen_color ?? '#000000'}
                  onChange={(e) => onUpdate({ config: { ...config, pen_color: e.target.value } })}
                  className="h-8 w-full rounded border border-[var(--border)]"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">笔粗细</span>
                <input
                  type="number"
                  value={config.pen_width ?? 2}
                  onChange={(e) => onUpdate({ config: { ...config, pen_width: Number(e.target.value) } })}
                  className="input h-8 text-[12px]"
                  min={1}
                  max={10}
                />
              </label>
          {field.type === 'money' && (
            <>
              <label className="flex flex-col gap-1">
                <span className="text-[11px] text-[var(--text-2)]">货币</span>
                <select
                  value={config.currency ?? 'CNY'}
                  onChange={(e) => onUpdate({ config: { ...config, currency: e.target.value } })}
                  className="input h-8 text-[12px]"
                >
                  <option value="CNY">CNY (¥ 人民币)</option>
                  <option value="USD">USD ($ 美元)</option>
                  <option value="EUR">EUR (€ 欧元)</option>
                  <option value="GBP">GBP (£ 英镑)</option>
                  <option value="JPY">JPY (¥ 日元)</option>
                </select>
              </label>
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
                <span className="text-[11px] text-[var(--text-2)]">小数位数</span>
                <input
                  type="number"
                  value={config.precision ?? 2}
                  onChange={(e) => onUpdate({ config: { ...config, precision: Number(e.target.value) } })}
                  className="input h-8 text-[12px]"
                  min={0}
                  max={6}
                />
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={config.symbol !== false}
                  onChange={(e) => onUpdate({ config: { ...config, symbol: e.target.checked } })}
                  className="h-3.5 w-3.5 rounded border-[var(--border)] accent-[var(--accent)]"
                />
                <span className="text-[12px] text-[var(--text-2)]">显示货币符号</span>
              </label>
            </>
          )}

          {hasOptions && (
            <OptionsEditor
              options={config.options || []}
              onChange={(options) => onUpdate({ config: { ...config, options } })}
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

/* ── 实时预览 ── */

function FormPreview({ definition }: { definition: FormDefinition }) {
  return (
    <div className="flex h-full flex-col overflow-y-auto bg-[var(--bg0)] p-6">
      <div className="mx-auto w-full max-w-lg">
        {/* 表单标题 */}
        <div className="mb-6 text-center">
          <h2 className="text-[20px] font-bold text-[var(--text)]">{definition.title || '未命名表单'}</h2>
          {definition.description && (
            <p className="mt-1 text-[13px] text-[var(--text-3)]">{definition.description}</p>
          )}
        </div>

        {/* 字段列表 */}
        <div className="flex flex-col gap-5">
          {definition.fields.length === 0 ? (
            <div className="rounded-xl border border-dashed border-[var(--border)] py-12 text-center text-[13px] text-[var(--text-3)]">
              添加字段来构建你的表单
            </div>
          ) : (
            definition.fields.map((field) => (
              <PreviewField key={field.id} field={field} />
            ))
          )}
        </div>

        {/* 提交按钮 */}
        {definition.fields.length > 0 && (
          <button
            type="button"
            className="mt-6 w-full rounded-xl bg-[var(--accent)] py-2.5 text-[14px] font-medium text-white shadow-sm transition-colors hover:opacity-90"
          >
            {definition.layout?.submit_text || '提交'}
          </button>
        )}
      </div>
    </div>
  )
}

function PreviewField({ field }: { field: FormField }) {
  const config = field.config || {}
  const options: FieldOption[] = config.options || []

  // section 类型显示为分页符
  if (field.type === 'section') {
    return (
      <div className="my-2 flex items-center gap-3">
        <div className="h-px flex-1 bg-[var(--border)]" />
        <span className="shrink-0 text-[12px] font-medium text-[var(--text-3)]">
          {field.label || '--- 分页 ---'}
        </span>
        <div className="h-px flex-1 bg-[var(--border)]" />
      </div>
    )
  }

  return (
    <div>
      <label className="mb-1.5 block text-[13px] font-medium text-[var(--text)]">
        {field.label}
        {field.required && <span className="ml-0.5 text-[var(--danger)]">*</span>}
      </label>
      {field.description && (
        <p className="mb-1.5 text-[11px] text-[var(--text-3)]">{field.description}</p>
      )}

      {field.type === 'text' && (
        <input type="text" disabled placeholder={field.placeholder || `请输入${field.label}`} className="input text-[13px] opacity-60" />
      )}

      {field.type === 'textarea' && (
        <textarea disabled rows={config.rows || 4} placeholder={field.placeholder || `请输入${field.label}`} className="input text-[13px] opacity-60" />
      )}

      {field.type === 'number' && (
        <input type="number" disabled placeholder={field.placeholder || `请输入${field.label}`} className="input text-[13px] opacity-60" />
      )}

      {field.type === 'email' && (
        <input type="email" disabled placeholder={field.placeholder || '请输入邮箱'} className="input text-[13px] opacity-60" />
      )}

      {field.type === 'phone' && (
        <div className="flex gap-2">
          {(config.format ?? 'cn') === 'cn' && (
            <span className="flex items-center rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-2 text-[12px] text-[var(--text-3)] opacity-60">+86</span>
          )}
          <input type="tel" disabled placeholder={field.placeholder || '请输入电话'} className="input flex-1 text-[13px] opacity-60" />
        </div>
      )}

      {field.type === 'url' && (
        <input type="url" disabled placeholder={field.placeholder || 'https://example.com'} className="input text-[13px] opacity-60" />
      )}

      {field.type === 'id_card' && (
        <input type="text" disabled placeholder="XXXXXXXX-XXXXXXXX-XX" className="input text-[13px] opacity-60" />
      )}

      {field.type === 'date' && (
        <input type="date" disabled className="input text-[13px] opacity-60" />
      )}

      {field.type === 'select' && (
        <select disabled className="input text-[13px] opacity-60">
          <option>请选择</option>
          {options.map((o) => <option key={o.value}>{o.label}</option>)}
        </select>
      )}

      {field.type === 'multiselect' && (
        <div className="flex flex-wrap gap-2">
          {options.map((o) => (
            <span key={o.value} className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[12px] text-[var(--text-3)]">
              {o.label}
            </span>
          ))}
        </div>
      )}

      {field.type === 'radio' && (
        <div className="flex flex-col gap-2">
          {options.map((o) => (
            <label key={o.value} className="flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg-input)] px-3 py-2 opacity-60">
              <span className="h-4 w-4 rounded-full border-2 border-[var(--border-strong)]" />
              <span className="text-[13px] text-[var(--text)]">{o.label}</span>
            </label>
          ))}
        </div>
      )}

      {field.type === 'checkbox' && (
        <div className="flex flex-col gap-2">
          {options.map((o) => (
            <label key={o.value} className="flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg-input)] px-3 py-2 opacity-60">
              <span className="h-4 w-4 rounded border-2 border-[var(--border-strong)]" />
              <span className="text-[13px] text-[var(--text)]">{o.label}</span>
            </label>
          ))}
        </div>
      )}

      {field.type === 'rating' && (
        <div className="flex gap-1">
          {Array.from({ length: config.max_rating || 5 }).map((_, i) => (
            <span key={i} className="text-[20px] text-[var(--text-3)] opacity-40">★</span>
          ))}
        </div>
      )}

      {field.type === 'address' && (
        <div className="flex gap-2 opacity-60">
          {(config.levels || ['province', 'city', 'district', 'street']).includes('province') && (
            <select disabled className="input flex-1 text-[12px]">
              <option>省/市</option>
            </select>
          )}
          {(config.levels || ['province', 'city', 'district', 'street']).includes('city') && (
            <select disabled className="input flex-1 text-[12px]">
              <option>市/区</option>
            </select>
          )}
          {(config.levels || ['province', 'city', 'district', 'street']).includes('district') && (
            <select disabled className="input flex-1 text-[12px]">
              <option>区/县</option>
            </select>
          )}
          {(config.levels || ['province', 'city', 'district', 'street']).includes('street') && (
            <input type="text" disabled placeholder="街道地址" className="input flex-1 text-[12px]" />
          )}
      {field.type === 'signature' && (
        <div className="flex items-center justify-center rounded-[10px] border border-dashed border-[var(--border)] bg-[var(--bg2)]/50 py-8 text-[13px] text-[var(--text-3)]">
          ✍ 签名区域（{config.width || 300} × {config.height || 150}）
        </div>
      {field.type === 'money' && (
        <input type="text" disabled placeholder="0.00" className="input text-[13px] opacity-60" />
      )}
    </div>
  )
}

/* ── 主编辑器页面 ── */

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
  const [activeId, setActiveId] = useState<string | null>(null)
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const [hasUnsaved, setHasUnsaved] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<string | null>(null)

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
        })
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
        await formsApi.update(formId, { definition })
        setHasUnsaved(false)
      } catch (e: any) {
        toast.error(e?.message || '保存失败')
      } finally {
        setSaving(false)
      }
    }, 1500)
  }, [formId, definition])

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
      const fields = [...prev.fields, { ...newField, order: prev.fields.length }]
      return { ...prev, fields }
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
    setDeleteTarget(fieldId)
  }, [])

  const confirmDelete = useCallback(() => {
    if (!deleteTarget) return
    setDefinition((prev) => ({
      ...prev,
      fields: prev.fields.filter((f) => f.id !== deleteTarget),
    }))
    setSelectedFieldId((prev) => (prev === deleteTarget ? null : prev))
    setDeleteTarget(null)
    setTimeout(scheduleSave, 0)
  }, [deleteTarget, scheduleSave])

  const duplicateField = useCallback((fieldId: string) => {
    let newId: string | null = null
    setDefinition((prev) => {
      const idx = prev.fields.findIndex((f) => f.id === fieldId)
      if (idx < 0) return prev
      const orig = prev.fields[idx]
      const copy: FormField = {
        ...orig,
        id: genId(),
        label: orig.label + ' (副本)',
        config: { ...orig.config },
        conditions: orig.conditions ? orig.conditions.map((c) => ({ ...c })) : [],
      }
      newId = copy.id
      const fields = [...prev.fields]
      fields.splice(idx + 1, 0, copy)
      return {
        ...prev,
        fields: fields.map((f, i) => ({ ...f, order: i })),
      }
    })
    // auto-select the new copy and scroll into view
    if (newId) {
      setSelectedFieldId(newId)
      setTimeout(() => {
        document.getElementById('field-' + newId)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
      }, 50)
    }
    setTimeout(scheduleSave, 0)
  }, [scheduleSave])

  // 拖拽排序
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  )

  const handleDragStart = useCallback((event: DragStartEvent) => {
    setActiveId(event.active.id as string)
  }, [])

  const handleDragOver = useCallback((event: DragOverEvent) => {
    const { active, over } = event
    if (!over || active.id === over.id) return

    setDefinition((prev) => {
      const activeIdx = prev.fields.findIndex((f) => f.id === active.id)
      const overIdx = prev.fields.findIndex((f) => f.id === over.id)
      if (activeIdx < 0 || overIdx < 0 || activeIdx === overIdx) return prev
      const moved = arrayMove(prev.fields, activeIdx, overIdx)
      return {
        ...prev,
        fields: moved.map((f, i) => ({ ...f, order: i })),
      }
    })
  }, [])

  const handleDragEnd = useCallback((event: DragEndEvent) => {
    const { active, over } = event
    setActiveId(null)
    if (!over || active.id === over.id) return

    setDefinition((prev) => {
      const oldIndex = prev.fields.findIndex((f) => f.id === active.id)
      const newIndex = prev.fields.findIndex((f) => f.id === over.id)
      if (oldIndex < 0 || newIndex < 0) return prev
      const moved = arrayMove(prev.fields, oldIndex, newIndex)
      return {
        ...prev,
        fields: moved.map((f, i) => ({ ...f, order: i })),
      }
    })
    setTimeout(scheduleSave, 0)
  }, [scheduleSave])

  // 手动保存
  const handleSave = useCallback(async () => {
    if (!formId) return
    setSaving(true)
    try {
      await formsApi.update(formId, { definition })
      setHasUnsaved(false)
      toast.success('已保存')
    } catch (e: any) {
      toast.error(e?.message || '保存失败')
    } finally {
      setSaving(false)
    }
  }, [formId, definition])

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

        <div className="flex items-center gap-2">
          {/* 保存状态 */}
          {saving && (
            <span className="text-[11px] text-[var(--text-3)]">保存中...</span>
          )}
          {hasUnsaved && !saving && (
            <span className="text-[11px] text-[var(--text-warn)]">未保存</span>
          )}

          {/* 预览切换 */}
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
                  onDragOver={handleDragOver}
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

            {/* 右侧：属性面板 */}
            <div className="w-[280px] shrink-0 border-l border-[var(--border)] bg-[var(--bg-card)]">
              <FieldPropertyPanel
                field={selectedField}
                allFields={definition.fields}
                onUpdate={(patch) => selectedField && updateField(selectedField.id, patch)}
                onDelete={() => selectedField && deleteField(selectedField.id)}
                onClose={() => setSelectedFieldId(null)}
              />
            </div>
          </>
        ) : (
          /* 预览模式 */
          <FormPreview definition={definition} />
        )}
      </div>

      {/* 删除确认弹窗 */}
      <ConfirmDialog
        open={deleteTarget !== null}
        title="删除字段"
        message={deleteTarget ? `确定删除「${definition.fields.find((f) => f.id === deleteTarget)?.label || '未知字段'}」？此操作不可撤销。` : ''}
        onConfirm={confirmDelete}
        onCancel={() => setDeleteTarget(null)}
      />
    </div>
  )
}
