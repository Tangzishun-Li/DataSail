// 模板选择弹窗（C3）：分类 + 卡片 + 预览描述 + 数据源绑定。
// mode='create'：流程列表页「从模板新建」，需填流程名。
// mode='apply'：空画布引导浮层联动，应用到当前画布。
// Run38-E：内置分类后追加「我的模板」（localStorage 用户沉淀模板，卡片带删除按钮 + 空态提示）。
// Run45-E：底部加「导出模板/导入模板」——JSON 备份、跨浏览器迁移、发给同事导入。
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { dataSourceApi } from '../api/client'
import type { DataSource } from '../types'
import { FLOW_TEMPLATES, TEMPLATE_CATEGORIES } from '../lib/templates'
import type { FlowTemplate } from '../lib/templates'
import {
  MY_TEMPLATE_CATEGORY,
  MY_TEMPLATE_LIMIT,
  deleteMyTemplate,
  exportMyTemplates,
  getAllTemplates,
  importMyTemplates,
  listMyTemplates,
  updateMyTemplate,
} from '../lib/myTemplates'
import { toast } from '../lib/toast'
import { bumpTemplateUsage, sortByUsage } from '../lib/templateUsage'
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
  onImport,
}: {
  open: boolean
  mode: 'create' | 'apply'
  defaultName?: string
  busy?: boolean
  onClose: () => void
  onPick: (pick: TemplatePick) => void
  onImport?: (mode: 'sales' | 'inventory') => void
}) {
  const CATS = [...TEMPLATE_CATEGORIES, MY_TEMPLATE_CATEGORY]
  const [cat, setCat] = useState<string>(TEMPLATE_CATEGORIES[0])
  const [selected, setSelected] = useState<string>(() => getAllTemplates()[0]?.key ?? '')
  const [name, setName] = useState(defaultName)
  const [dsId, setDsId] = useState<number | ''>('')
  const [skipDs, setSkipDs] = useState(false)
  const [datasources, setDatasources] = useState<DataSource[]>([])
  const [dsError, setDsError] = useState('')
  /** Run38-E：我的模板删除后 +1 强制刷新列表（localStorage 读取无响应式） */
  const [myEpoch, setMyEpoch] = useState(0)
  /** 删除二次确认（点击 × → 变「确认删除」→ 再点执行；2.5s 未点自动复位） */
  const [confirmDel, setConfirmDel] = useState<string | null>(null)
  /** Run45-E：导入模板的隐藏 file input（按钮触发，避免样式约束） */
  const importFileRef = useRef<HTMLInputElement>(null)
  /** Run52-D：模板名搜索（≥1 字即过滤，Esc/清空即时复原；搜索时忽略分类分组平铺命中） */
  const [query, setQuery] = useState('')
  /** Run55-B：我的模板编辑弹窗（editing 非空 = 打开；草稿 + 行内校验错误） */
  const [editing, setEditing] = useState<FlowTemplate | null>(null)
  const [editName, setEditName] = useState('')
  const [editDesc, setEditDesc] = useState('')
  const [editErr, setEditErr] = useState('')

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

  // myEpoch（删除后强制刷新）/ open（重开时刷新）均为有意依赖：getAllTemplates 读 localStorage 无响应式
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const all = useMemo(() => getAllTemplates(), [myEpoch, open])
  const tpl = useMemo(() => all.find((t) => t.key === selected) ?? all[0], [all, selected])
  const needsDs = !tpl?.demo && (tpl?.requires.length ?? 0) > 0
  const dsBound = dsId !== ''
  const nameOk = mode === 'apply' || name.trim().length > 0
  const canCreate = nameOk && (!needsDs || dsBound || skipDs)

  const submit = () => {
    if (busy || !canCreate || !tpl) return
    // Run52-D：真正使用模板时使用次数 +1（驱动「常用优先」排序）
    bumpTemplateUsage(tpl.key)
    onPick({ tpl, dsId: needsDs && !skipDs ? (dsId === '' ? null : Number(dsId)) : null, name: name.trim() })
  }

  /** Run38-E：删除我的模板（二次确认；若删的是当前选中项则回退到首个模板） */
  const onDeleteClick = (key: string) => {
    if (confirmDel !== key) {
      setConfirmDel(key)
      window.setTimeout(() => setConfirmDel((k) => (k === key ? null : k)), 2500)
      return
    }
    deleteMyTemplate(key)
    setConfirmDel(null)
    setMyEpoch((e) => e + 1)
    if (selected === key) {
      const rest = listMyTemplates().filter((t) => t.key !== key)
      setSelected(rest.length ? rest[0].key : FLOW_TEMPLATES[0].key)
    }
  }

  /** Run55-B：打开我的模板编辑弹窗（预填当前名称/描述，校验错误清空） */
  const openEdit = (t: FlowTemplate) => {
    setEditing(t)
    setEditName(t.name)
    setEditDesc(t.description)
    setEditErr('')
  }

  /**
   * Run55-B：保存编辑——名称必填（trim 非空，同「存为模板」的落库约束），
   * 描述可空；updateMyTemplate 原地写回（key/DSL/分类/依赖表不变，不新增模板），
   * 保存成功 toast + 列表刷新（localStorage 无响应式，myEpoch +1 强制重读）。
   */
  const confirmEdit = () => {
    if (!editing) return
    const name = editName.trim()
    if (!name) {
      setEditErr('模板名称不能为空')
      return
    }
    const r = updateMyTemplate(editing.key, { name, description: editDesc.trim() })
    if (r.ok) {
      toast.success('模板已更新')
      setEditing(null)
      setMyEpoch((e) => e + 1)
    } else if (r.reason === 'not_found') {
      toast.error('模板不存在，可能已被删除')
      setEditing(null)
      setMyEpoch((e) => e + 1)
    } else {
      toast.error('保存失败：浏览器本地存储不可用')
    }
  }

  // Run52-D：搜索（≥1 字过滤模板名，大小写不敏感子串）时忽略分类分组直接平铺命中项；
  // 分类浏览与搜索平铺视图统一套用「常用优先」排序（使用过的排前，次数降序，未使用保持原序）
  const q = query.trim().toLowerCase()
  const visible = sortByUsage(q ? all.filter((t) => t.name.toLowerCase().includes(q)) : all.filter((t) => t.category === cat))

  /** Run45-E：导出我的模板（全量 → JSON 文件下载，文件名 datasail_templates_{ts}.json） */
  const onExport = () => {
    const payload = exportMyTemplates()
    if (payload.templates.length === 0) {
      toast.info('暂无我的模板可导出')
      return
    }
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `datasail_templates_${Date.now()}.json`
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 2000)
  }

  /**
   * Run45-E：导入模板（选 JSON → 解析 → 逐条入库 → toast 成功 N/跳过 M + 原因 → 刷新列表）。
   * 解析失败（非 JSON / 结构不符）toast 明确错误，绝不抛出。
   */
  const onImportFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = '' // 允许连续导入同一文件
    if (!file) return
    const reader = new FileReader()
    reader.onload = () => {
      let parsed: unknown
      try {
        parsed = JSON.parse(String(reader.result ?? ''))
      } catch {
        toast.error('导入失败：文件不是有效的 JSON', 4000)
        return
      }
      // 兼容两种结构：exportMyTemplates 的 schema_version:1 包裹，或裸模板数组
      let list: unknown
      if (Array.isArray(parsed)) {
        list = parsed
      } else if (parsed && typeof parsed === 'object' && Array.isArray((parsed as { templates?: unknown }).templates)) {
        list = (parsed as { templates: unknown[] }).templates
      } else {
        toast.error('导入失败：文件结构不符（缺少 templates 数组）', 4000)
        return
      }
      const result = importMyTemplates(list as FlowTemplate[])
      if (result.imported === 0 && result.skipped === 0) {
        toast.info('文件中没有可导入的模板')
      } else if (result.imported === 0) {
        toast.error(`导入失败：${result.skipped} 个模板被跳过`, 4000)
      } else if (result.skipped === 0) {
        toast.success(`导入成功：${result.imported} 个模板`, 4000)
      } else {
        toast.success(`导入成功 ${result.imported} 个，跳过 ${result.skipped} 个（上限 ${MY_TEMPLATE_LIMIT}）`, 4000)
      }
      if (result.reasons.length > 0) {
        toast.error(result.reasons.map((r) => `${r.name}：${r.reason}`).join('；'), 6000)
      }
      setMyEpoch((x) => x + 1) // 导入后强制刷新列表
    }
    reader.readAsText(file)
  }

  if (!open) return null

  return (
    <>
      <Modal
        title={mode === 'create' ? '从模板新建流程' : '选择场景模板'}
        width={760}
        onClose={onClose}
        footer={
        <>
          {/* Run45-E：模板资产导出/导入（备份 + 跨浏览器迁移 + 分享给同事） */}
          <div className="mr-auto flex items-center gap-2">
            <button
              onClick={onExport}
              data-testid="tpl-export-btn"
              title="导出我的模板为 JSON 文件"
              className="rounded-md border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] hover:bg-[var(--bg3)]"
            >
              导出模板
            </button>
            <button
              onClick={() => importFileRef.current?.click()}
              data-testid="tpl-import-btn"
              title="从 JSON 文件导入我的模板"
              className="rounded-md border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] hover:bg-[var(--bg3)]"
            >
              导入模板
            </button>
            <input
              ref={importFileRef}
              type="file"
              accept=".json,application/json"
              data-testid="tpl-import-file"
              className="hidden"
              onChange={onImportFile}
            />
          </div>
          <button onClick={onClose} className="rounded-md border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] hover:bg-[var(--bg3)]">
            取消
          </button>
          <button
            onClick={submit}
            disabled={!canCreate || busy}
            data-testid="tpl-create-btn"
            className="rounded-md bg-[var(--accent)] px-3 py-1.5 text-[13px] font-medium text-white hover:bg-[var(--accent-active)] disabled:opacity-50"
          >
            {busy ? '创建中…' : mode === 'create' ? '创建并打开' : '应用到画布'}
          </button>
        </>
      }
    >
      {/* Run52-D：模板搜索（≥1 字过滤模板名，Esc/清空即时复原；搜索时忽略分类分组平铺命中） */}
      <div className="relative mb-3">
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
          data-testid="template-search"
          className={`input w-full pl-7 ${query ? 'pr-7' : ''}`}
          placeholder="搜索模板名…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            // Esc 只清空搜索（stopPropagation 拦截 Modal 的全局 Esc 关闭）
            if (e.key === 'Escape') {
              e.stopPropagation()
              setQuery('')
            }
          }}
        />
        {query && (
          <button
            type="button"
            data-testid="template-search-clear"
            onClick={() => setQuery('')}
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

      {mode === 'create' && onImport && (
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <span className="mr-1 text-sm font-medium">Excel / CSV</span>
          <button className="btn" type="button" disabled={busy} onClick={() => onImport('sales')}>销售汇总</button>
          <button className="btn" type="button" disabled={busy} onClick={() => onImport('inventory')}>库存预警</button>
        </div>
      )}
      <div className="flex gap-4">
        {/* 左：分类 */}
        <div className="w-28 shrink-0 space-y-1">
          {CATS.map((c) => {
            const count = all.filter((t) => t.category === c).length
            return (
              <button
                key={c}
                onClick={() => setCat(c)}
                data-testid={`tpl-cat-${c}`}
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
          <div className="grid grid-cols-2 gap-2" data-testid="tpl-grid">
            {visible.map((t) => {
              const card = (
                <div className="flex items-center justify-between gap-2">
                  <div className="truncate text-[13px] font-medium text-[var(--text)]">{t.name}</div>
                  {t.demo ? (
                    <span className="shrink-0 rounded bg-[#0ea5e9]/15 px-1.5 py-0.5 text-[10px] text-[var(--text-info)]">演示</span>
                  ) : t.requires.length > 0 ? (
                    <span className="shrink-0 rounded bg-[var(--accent)]/15 px-1.5 py-0.5 text-[10px] text-[var(--accent-hover)]">需数据源</span>
                  ) : (
                    <span className="shrink-0 rounded bg-[var(--bg3)] px-1.5 py-0.5 text-[10px] text-[var(--text-3)]">我的模板</span>
                  )}
                </div>
              )
              const isMy = t.category === MY_TEMPLATE_CATEGORY
              const body = (
                <>
                  {card}
                  <div className="mt-1 line-clamp-2 min-h-[2.2em] text-[11px] leading-snug text-[var(--text-3)]">{t.description}</div>
                  <div className="mt-1.5 text-[10px] text-[var(--text-2)]">
                    {t.requires.length > 0 ? `依赖表：${t.requires.join('、')}` : t.demo ? '无需数据源，可立即试运行' : '无固定表依赖'}
                  </div>
                </>
              )
              const cardCls = `w-full rounded-lg border p-3 text-left transition-all ${
                selected === t.key
                  ? 'border-[var(--accent)]/70 bg-[var(--accent)]/10 shadow-[0_0_0_1px_rgba(59,130,246,.4)]'
                  : 'border-[var(--border)] bg-[var(--bg2)] hover:border-[var(--border-strong)] hover:bg-[var(--bg3)]'
              }`
              return isMy ? (
                <div key={t.key} className="relative" data-testid={`my-template-card-${t.key}`}>
                  <button onClick={() => setSelected(t.key)} className={cardCls} data-testid={`tpl-card-${t.key}`}>
                    {body}
                  </button>
                  {/* 删除按钮：与卡片按钮平级（避免 button 嵌套），右上角悬浮 */}
                  <button
                    data-testid={`my-template-del-${t.key}`}
                    onClick={() => onDeleteClick(t.key)}
                    title={confirmDel === t.key ? '再次点击确认删除' : '删除此模板'}
                    className={
                      confirmDel === t.key
                        ? 'absolute right-1.5 top-1.5 rounded bg-[var(--danger)] px-1.5 py-0.5 text-[10px] font-medium text-white'
                        : 'absolute right-1.5 top-1.5 rounded p-1 text-[var(--text-3)] opacity-70 transition-colors hover:bg-[var(--danger-soft)] hover:text-[var(--danger)] hover:opacity-100'
                    }
                  >
                    {confirmDel === t.key ? (
                      '确认删除'
                    ) : (
                      <svg width="10" height="10" viewBox="0 0 16 16" fill="none" aria-hidden>
                        <path d="M2 4h12 M6 4V2h4v2 M4 4l1 10h6l1-10 M6.5 7v4 M9.5 7v4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                      </svg>
                    )}
                  </button>
                  {/* Run55-B：编辑按钮（删除按钮下方竖排；点开编辑弹窗改名称/描述） */}
                  <button
                    data-testid={`template-edit-${t.key}`}
                    onClick={() => openEdit(t)}
                    title="编辑名称/描述"
                    className="absolute right-1.5 top-9 rounded p-1 text-[var(--text-3)] opacity-70 transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text)] hover:opacity-100"
                  >
                    <svg width="10" height="10" viewBox="0 0 16 16" fill="none" aria-hidden>
                      <path d="M11.2 1.8l3 3L5.7 13.3 2.2 14.2l.9-3.5L11.2 1.8zM8.6 4.4l3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </button>
                </div>
              ) : (
                <button key={t.key} onClick={() => setSelected(t.key)} className={cardCls} data-testid={`tpl-card-${t.key}`}>
                  {body}
                </button>
              )
            })}
          </div>

          {/* Run52-D：搜索无结果空态（优先于分类空态） */}
          {q && visible.length === 0 && (
            <div
              data-testid="template-search-empty"
              className="rounded-lg border border-dashed border-[var(--border)] px-6 py-10 text-center text-[12px] leading-relaxed text-[var(--text-3)]"
            >
              没有找到名称包含「{query.trim()}」的模板，换个关键词试试。
              <div className="mt-3">
                <button type="button" className="btn" onClick={() => setQuery('')}>
                  清除搜索
                </button>
              </div>
            </div>
          )}

          {/* Run38-E：我的模板空态（非搜索态下） */}
          {!q && cat === MY_TEMPLATE_CATEGORY && visible.length === 0 && (
            <div
              data-testid="my-template-empty"
              className="rounded-lg border border-dashed border-[var(--border)] px-6 py-10 text-center text-[12px] leading-relaxed text-[var(--text-3)]"
            >
              还没有我的模板——在流程编辑器中点「存为模板」沉淀常用流程
            </div>
          )}

          {/* 底部：选中模板详情 + 数据源绑定 + 流程名 */}
          {tpl && (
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
                </div>
              )}
              {dsError && <div className="mt-1.5 text-[11px] text-[var(--text-danger)]">{dsError}</div>}
              {needsDs && (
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

              {/* 流程名（create 模式） */}
              {mode === 'create' && (
                <div className="mt-2.5">
                  <div className="mb-1.5 text-[11px] text-[var(--text-2)]">流程名称</div>
                  <input
                    className="input w-full"
                    placeholder={`如：${tpl.name}`}
                    value={name}
                    data-testid="tpl-flow-name"
                    onChange={(e) => setName(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') submit()
                    }}
                    autoFocus
                  />
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </Modal>

    {/* Run55-B：我的模板编辑弹窗（嵌套于选择器之上；名称必填非空，描述可空多行；取消不落库） */}
    {editing && (
      <Modal
        title="编辑模板"
        width={440}
        stopKeyPropagation
        onClose={() => setEditing(null)}
        footer={
          <>
            <button
              onClick={() => setEditing(null)}
              data-testid="template-edit-cancel"
              className="rounded-md border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] hover:bg-[var(--bg3)]"
            >
              取消
            </button>
            <button
              onClick={confirmEdit}
              data-testid="template-edit-save"
              className="rounded-md bg-[var(--accent)] px-3 py-1.5 text-[13px] font-medium text-white hover:bg-[var(--accent-active)]"
            >
              保存
            </button>
          </>
        }
      >
        <div className="space-y-3">
          <div>
            <div className="mb-1.5 text-[11px] text-[var(--text-2)]">模板名称</div>
            <input
              data-testid="template-edit-name"
              className="input w-full"
              value={editName}
              onChange={(e) => {
                setEditName(e.target.value)
                if (editErr) setEditErr('')
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') confirmEdit()
              }}
              placeholder="模板名称"
              autoFocus
            />
            {editErr && (
              <div data-testid="template-edit-err" className="mt-1 text-[11px] text-[var(--text-danger)]">
                {editErr}
              </div>
            )}
          </div>
          <div>
            <div className="mb-1.5 text-[11px] text-[var(--text-2)]">描述</div>
            <textarea
              data-testid="template-edit-desc"
              rows={3}
              className="input w-full resize-y"
              value={editDesc}
              onChange={(e) => setEditDesc(e.target.value)}
              placeholder="模板说明（可选）"
            />
          </div>
          <div className="text-[11px] leading-relaxed text-[var(--text-3)]">
            修改仅影响名称与描述，DSL / 分类 / 依赖表保持不变；编辑不会新增模板，常用排序计数不受影响。
          </div>
        </div>
      </Modal>
    )}
    </>
  )
}
