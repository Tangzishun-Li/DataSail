// 模板选择弹窗（C3）：分类 + 卡片 + 预览描述 + 数据源绑定。
// mode='create'：流程列表页「从模板新建」，需填流程名。
// mode='apply'：空画布引导浮层联动，应用到当前画布。
import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { dataSourceApi } from '../api/client'
import type { DataSource } from '../types'
import { FLOW_TEMPLATES, TEMPLATE_CATEGORIES } from '../lib/templates'
import type { FlowTemplate } from '../lib/templates'
import { Modal, Select } from './ui'

export interface TemplatePick {
  tpl: FlowTemplate
  /** 用户选择的数据源 id；SQL 模板未选（或选择跳过）时为 null */
  dsId: number | null
  /** create 模式的流程名 */
  name: string
}

export default function TemplatePickerModal({
  open,
  mode,
  defaultName = '',
  busy = false,
  onClose,
  onPick,
}: {
  open: boolean
  mode: 'create' | 'apply'
  defaultName?: string
  busy?: boolean
  onClose: () => void
  onPick: (pick: TemplatePick) => void
}) {
  const [cat, setCat] = useState<string>(TEMPLATE_CATEGORIES[0])
  const [selected, setSelected] = useState<string>(FLOW_TEMPLATES[0].key)
  const [name, setName] = useState(defaultName)
  const [dsId, setDsId] = useState<number | ''>('')
  const [skipDs, setSkipDs] = useState(false)
  const [datasources, setDatasources] = useState<DataSource[]>([])
  const [dsError, setDsError] = useState('')

  // 打开时刷新数据源列表（创建/应用前总能看到最新数据源）
  useEffect(() => {
    if (!open) return
    setDsError('')
    dataSourceApi
      .list()
      .then((list) => setDatasources(list))
      .catch((err: any) => setDsError(`数据源加载失败：${err.message}`))
  }, [open])

  // 切换模板时重置数据源选择
  useEffect(() => {
    setDsId('')
    setSkipDs(false)
  }, [selected])

  const tpl = useMemo(() => FLOW_TEMPLATES.find((t) => t.key === selected) ?? FLOW_TEMPLATES[0], [selected])
  const needsDs = !tpl.demo && tpl.requires.length > 0
  const dsBound = dsId !== ''
  const nameOk = mode === 'apply' || name.trim().length > 0
  const canCreate = nameOk && (!needsDs || dsBound || skipDs)

  const submit = () => {
    if (!canCreate || !tpl) return
    onPick({ tpl, dsId: needsDs && !skipDs ? (dsId === '' ? null : Number(dsId)) : null, name: name.trim() })
  }

  const visible = FLOW_TEMPLATES.filter((t) => t.category === cat)

  if (!open) return null

  return (
    <Modal
      title={mode === 'create' ? '从模板新建流程' : '选择场景模板'}
      width={760}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className="rounded-md border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] hover:bg-[var(--bg3)]">
            取消
          </button>
          <button
            onClick={submit}
            disabled={!canCreate || busy}
            className="rounded-md bg-[var(--accent)] px-3 py-1.5 text-[13px] font-medium text-white hover:bg-[var(--accent-active)] disabled:opacity-50"
          >
            {busy ? '创建中…' : mode === 'create' ? '创建并打开' : '应用到画布'}
          </button>
        </>
      }
    >
      <div className="flex gap-4">
        {/* 左：分类 */}
        <div className="w-28 shrink-0 space-y-1">
          {TEMPLATE_CATEGORIES.map((c) => {
            const count = FLOW_TEMPLATES.filter((t) => t.category === c).length
            return (
              <button
                key={c}
                onClick={() => setCat(c)}
                className={`flex w-full items-center justify-between rounded-md px-2.5 py-1.5 text-left text-[12.5px] transition-colors ${
                  cat === c ? 'bg-[var(--accent)]/15 font-medium text-[var(--text-info)]' : 'text-[var(--text-2)] hover:bg-[var(--bg3)] hover:text-[var(--text)]'
                }`}
              >
                <span>{c}</span>
                <span className="text-[10px] text-[var(--text-3)]">{count}</span>
              </button>
            )
          })}
        </div>

        {/* 右：模板卡片 */}
        <div className="min-w-0 flex-1">
          <div className="grid grid-cols-2 gap-2">
            {visible.map((t) => (
              <button
                key={t.key}
                onClick={() => setSelected(t.key)}
                className={`rounded-lg border p-3 text-left transition-all ${
                  selected === t.key
                    ? 'border-[var(--accent)]/70 bg-[var(--accent)]/10 shadow-[0_0_0_1px_rgba(59,130,246,.4)]'
                    : 'border-[var(--border)] bg-[var(--bg2)] hover:border-[var(--border-strong)] hover:bg-[var(--bg3)]'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="truncate text-[13px] font-medium text-[var(--text)]">{t.name}</div>
                  {t.demo ? (
                    <span className="shrink-0 rounded bg-[#0ea5e9]/15 px-1.5 py-0.5 text-[10px] text-[var(--text-info)]">演示</span>
                  ) : (
                    <span className="shrink-0 rounded bg-[var(--accent)]/15 px-1.5 py-0.5 text-[10px] text-[var(--accent-hover)]">需数据源</span>
                  )}
                </div>
                <div className="mt-1 line-clamp-2 min-h-[2.2em] text-[11px] leading-snug text-[var(--text-3)]">{t.description}</div>
                <div className="mt-1.5 text-[10px] text-[var(--text-2)]">
                  {t.requires.length > 0 ? `依赖表：${t.requires.join('、')}` : t.demo ? '无需数据源，可立即试运行' : '无固定表依赖'}
                </div>
              </button>
            ))}
          </div>

          {/* 底部：选中模板详情 + 数据源绑定 + 流程名 */}
          <div className="mt-3 rounded-lg border border-[var(--border)] bg-[var(--bg1)] p-3">
            <div className="flex items-center justify-between gap-2">
              <div className="text-[13px] font-medium text-[var(--text)]">{tpl.name}</div>
              <div className="text-[11px] text-[var(--text-3)]">{tpl.description}</div>
            </div>

            {/* 字段字典/备注 */}
            {Object.keys(tpl.field_notes).length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1">
                {Object.entries(tpl.field_notes).map(([k, v]) => (
                  <span key={k} className="rounded border border-[var(--border)] bg-[var(--bg2)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)]" title={v}>
                    <span className="font-mono text-[var(--text-info)]">{k}</span> = {v}
                  </span>
                ))}
              </div>
            )}

            {/* 数据源绑定（SQL 模板） */}
            {needsDs && (
              <div className="mt-2.5">
                <div className="mb-1.5 text-[11px] text-[var(--text-2)]">
                  选择数据源：模板 SQL 依赖 <span className="font-mono text-[var(--text-info)]">{tpl.requires.join('、')}</span>
                  表；若你的表名/字段不同，创建后请在 SQL 节点中修改。
                </div>
                {datasources.length === 0 ? (
                  <div className="rounded-md border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-3 py-2 text-[11.5px] leading-relaxed text-[var(--text-warn)]">
                    还没有数据源。请先到
                    <Link to="/datasources" onClick={onClose} className="mx-1 text-[var(--text-info)] underline underline-offset-2 hover:text-[var(--text-info)]">
                      数据源管理
                    </Link>
                    创建（支持 SQLite / MySQL / PostgreSQL），再回来使用该模板；或先勾选「暂不绑定」创建后手动配置。
                  </div>
                ) : (
                  <Select
                    value={dsId}
                    options={datasources.map((d) => d.id)}
                    optionLabels={Object.fromEntries(datasources.map((d) => [d.id, `${d.name}（${d.db_type}）`]))}
                    placeholder="选择数据源…"
                    onChange={(v) => setDsId(v as number)}
                  />
                )}
                {dsError && <div className="mt-1.5 text-[11px] text-[var(--text-danger)]">{dsError}</div>}
                {datasources.length > 0 && (
                  <label className="mt-2 flex cursor-pointer items-center gap-1.5 text-[11px] text-[var(--text-2)] hover:text-[var(--text)]">
                    <input
                      type="checkbox"
                      checked={skipDs}
                      onChange={(e) => setSkipDs(e.target.checked)}
                      className="h-3 w-3 accent-[#3b82f6]"
                    />
                    暂不绑定数据源，创建后手动配置
                  </label>
                )}
              </div>
            )}

            {/* 流程名（create 模式） */}
            {mode === 'create' && (
              <div className="mt-2.5">
                <div className="mb-1.5 text-[11px] text-[var(--text-2)]">流程名称</div>
                <input
                  className="input w-full"
                  placeholder={`如：${tpl.name}`}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') submit()
                  }}
                  autoFocus
                />
              </div>
            )}
          </div>
        </div>
      </div>
    </Modal>
  )
}
