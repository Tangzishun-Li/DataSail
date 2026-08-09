import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { ReactFlowProvider } from '@xyflow/react'
import FlowCanvas from '../../components/FlowCanvas'
import JsonEditor from '../../components/JsonEditor'
import ShareDialog from '../../components/ShareDialog'
import { CanvasSkeleton, LoadError, TableSkeleton } from '../../components/Skeleton'
import TemplatePickerModal from '../../components/TemplatePickerModal'
import type { TemplatePick } from '../../components/TemplatePickerModal'
import VersionHistoryModal from '../../components/VersionHistoryModal'
import { ConfirmDialog, Modal, Segmented, Select, Toggle } from '../../components/ui'
import { aiApi, ApiError, clearToken, dataSourceApi, flowApi, openApiUrl, runsApi, testcaseApi, webhookApi } from '../../api/client'
import { applyLayout, needsLayout } from '../../lib/layout'
import { toast } from '../../lib/toast'
import { checkFlowHealth } from '../../lib/healthcheck'
import type { HealthIssue } from '../../lib/healthcheck'
import { bindTemplateDatasource, getTemplate } from '../../lib/templates'
import { NODE_META } from '../../types'
import type { DebugResult, FlowDSL, FlowNode, FlowRun, RunDiff, RunDiffRow, StartParam } from '../../types'

// 按需加载 ECharts：只有试运行结果是图表节点时才拉取（避免全量打包爆体积）
const ChartView = lazy(() => import('../components/ChartView'))
frontend/src/pages/FlowEditorPage.tsx

type EditorMode = 'visual' | 'json'
/** Office 风格功能区标签页 */
type RibbonTab = 'file' | 'edit' | 'run' | 'view' | 'data'

/** B2：试运行参数 JSON 实时校验。返回错误信息；空串视为合法（等价 {}）。 */
function validateDebugJson(v: string): string | null {
  const t = v.trim()
  if (!t) return null
  try {
    JSON.parse(t)
    return null
  } catch (e: any) {
    return e?.message ?? 'JSON 语法错误'
  }
}

/* ---------- C7：试运行参数预设（localStorage，按 flow_id 隔离） ---------- */
type ParamsPreset = {
  name: string
  /** 已解析的参数对象（声明参数时 = debugParams；否则 = debugJson 解析结果） */
  params: Record<string, any>
  /** 未声明参数时的原始 JSON 文本（回填时原样恢复；声明参数时为空串） */
  json: string
  updated_at: number
}
const presetStorageKey = (flowId: number) => `ds_params_preset_${flowId}`

export default function FlowEditorPage() {
  const { id } = useParams<{ id: string }>()
  const flowId = Number(id)
  const navigate = useNavigate()

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [dsl, setDsl] = useState<FlowDSL | null>(null)
  const [version, setVersion] = useState('')
  const [versions, setVersions] = useState<{ version: string; created_at: string | null }[]>([])
  const [mode, setMode] = useState<EditorMode>('visual')
  const [jsonText, setJsonText] = useState('')
  const [jsonError, setJsonError] = useState('')
  const [debug, setDebug] = useState<DebugResult | null>(null)
  const [running, setRunning] = useState(false)
  /** A4：发布 busy 态——双击发布不再产生两个版本 */
  const [publishing, setPublishing] = useState(false)
  const [publishInfo, setPublishInfo] = useState<{ version: string; url: string } | null>(null)
  const [debugParams, setDebugParams] = useState<Record<string, any>>({})
  const [paramErrors, setParamErrors] = useState<string[]>([])
  const [debugJson, setDebugJson] = useState('{}')
  /* B2：试运行参数 JSON 实时校验（无开始节点参数时的裸 JSON 输入框） */
  const [debugJsonError, setDebugJsonError] = useState<string | null>(null)
  const [leavePending, setLeavePending] = useState<{ target: string } | null>(null)
  /** B4：保存并离开进行中（防止重复点击） */
  const [leaveSaving, setLeaveSaving] = useState(false)
  /** D2：编辑器加载失败态（画布区显示重试） */
  const [loadError, setLoadError] = useState('')
  const [layoutEpoch, setLayoutEpoch] = useState(0)
  /** P0-3：视口策略触发计数（打开流程 / JSON 应用时 +1） */
  const [focusEpoch, setFocusEpoch] = useState(0)
  /** P1-1：数据源列表（画布卡片显示数据源名称） */
  const [datasources, setDatasources] = useState<{ id: number; name: string }[]>([])
  const [runsOpen, setRunsOpen] = useState(false)
  const [runs, setRuns] = useState<FlowRun[] | null>(null)
  const [runsError, setRunsError] = useState('')
  /* ---------- D2 运行结果对比 ---------- */
  const [diffFor, setDiffFor] = useState<FlowRun | null>(null)
  const [diff, setDiff] = useState<RunDiff | null>(null)
  const [diffError, setDiffError] = useState('')
  const [diffLoading, setDiffLoading] = useState(false)
  const [diffOnlyChanged, setDiffOnlyChanged] = useState(true)

  /* ---------- Run 10 新增状态：功能区 / 字段字典 / 备注弹窗 / 撤销重做 / 归档删除 ---------- */
  const [ribbonTab, setRibbonTab] = useState<RibbonTab>('run')
  /** P2：试运行参数栏折叠（默认：声明了参数才展开） */
  const [paramsOpen, setParamsOpen] = useState(false)
  const [fieldNotes, setFieldNotes] = useState<Record<string, string>>({})
  const [fieldNotesOpen, setFieldNotesOpen] = useState(false)
  const [noteOpen, setNoteOpen] = useState(false)
  const [canUndo, setCanUndo] = useState(false)
  const [canRedo, setCanRedo] = useState(false)
  const [uiState, setUiState] = useState({ paletteOpen: true, panelOpen: true, minimapOn: true })
  const [confirmAction, setConfirmAction] = useState<null | 'archive' | 'delete'>(null)
  /* ---------- C5：对齐菜单开关 ---------- */
  const [alignOpen, setAlignOpen] = useState(false)
  /* ---------- C7：试运行参数预设 UI 状态 ---------- */
  const [presets, setPresets] = useState<ParamsPreset[]>([])
  const [presetSaveOpen, setPresetSaveOpen] = useState(false)
  const [presetNameDraft, setPresetNameDraft] = useState('')
  /** 重名覆盖确认（保存时发现同名） */
  const [presetOverwriteName, setPresetOverwriteName] = useState<string | null>(null)
  const [presetManageOpen, setPresetManageOpen] = useState(false)
  /** 待删除预设名（管理弹窗 → 确认框） */
  const [presetToDelete, setPresetToDelete] = useState<string | null>(null)
  /* ---------- C2：分享弹窗 / 导入文件选择 ---------- */
  const [shareOpen, setShareOpen] = useState(false)
  const importFileRef = useRef<HTMLInputElement>(null)
  /* ---------- B1：发布/试运行前「体检」面板 ---------- */
  const [healthIssues, setHealthIssues] = useState<HealthIssue[] | null>(null)
  const [healthAction, setHealthAction] = useState<'run' | 'publish' | null>(null)
  /* ---------- C4：版本历史弹窗（对比 diff / 预览旧 DSL / 一键回滚为新草稿） ---------- */
  const [versionsOpen, setVersionsOpen] = useState(false)
  const [rollbackConfirm, setRollbackConfirm] = useState<string | null>(null)
  const fieldNotesRef = useRef(fieldNotes)
  fieldNotesRef.current = fieldNotes
  /* ---------- Run 13：测试用例集 / Webhook / 运行详情 ---------- */
  const [testcasesOpen, setTestcasesOpen] = useState(false)
  const [webhookOpen, setWebhookOpen] = useState(false)
  const [runDetail, setRunDetail] = useState<FlowRun | null>(null)
  const [runDetailLoading, setRunDetailLoading] = useState(false)
  const [runDetailError, setRunDetailError] = useState('')
  /* ---------- E4：AI 辅助生成（自然语言 → DSL 预览 → 上画布） ---------- */
  /** null=探测中/失败（按钮照常显示，点击时报错）；false=未配置（隐藏按钮 + toast 原因） */
  const [aiEnabled, setAiEnabled] = useState<boolean | null>(null)
  const [aiOpen, setAiOpen] = useState(false)
  /** 上画布前有未保存修改 → 先确认再替换 */
  const [aiApplyPending, setAiApplyPending] = useState(false)
  const [aiDraft, setAiDraft] = useState<FlowDSL | null>(null)

  // 未保存状态追踪：name/description/dsl 任一变化即 dirty
  const savedRef = useRef('')
  const dirtyRef = useRef(false)
  const lastHashRef = useRef(window.location.hash)

  const snapshot = useCallback(
    () => JSON.stringify({ name, description, dsl, fieldNotes }),
    [name, description, dsl, fieldNotes]
  )
  const dirty = dsl !== null && snapshot() !== savedRef.current

  useEffect(() => {
    dirtyRef.current = dirty
  }, [dirty])

  /** 保存完成时 +1：强制重渲染刷新「未保存」标记（savedRef 是 ref，不会自行触发渲染） */
  const [saveEpoch, setSaveEpoch] = useState(0)
  void saveEpoch // 仅作渲染触发信号（值本身无意义）

  const flash = (ok: boolean, text: string) => (ok ? toast.success(text) : toast.error(text))

  const load = useCallback(async () => {
    setLoadError('')
    try {
      const flow = await flowApi.get(flowId)
      setName(flow.name)
      setDescription(flow.description)
      setVersion(flow.current_version)
      let d = await flowApi.getDsl(flowId)
      // 自动化生成/JSON 导入的流程可能没有位置或全部叠放 → 自动布局（不重叠、有条理）
      if (needsLayout(d)) {
        d = applyLayout(d)
        setLayoutEpoch((e) => e + 1) // 触发画布按实际节点尺寸自愈
      }
      // 字段字典：从 DSL 顶层键恢复（applyLayout 会保留多余键）
      const notes = d.field_notes ?? {}
      setFieldNotes(notes)
      d = { ...d, field_notes: notes }
      setDsl(d)
      setFocusEpoch((e) => e + 1) // P0-3：触发视口策略（记忆视口 > 开始节点 1:1 居中）
      savedRef.current = JSON.stringify({ name: flow.name, description: flow.description, dsl: d, fieldNotes: notes })
      dirtyRef.current = false
      const vs = await flowApi.versions(flowId)
      setVersions(vs ?? [])
      // 数据源列表（节点卡片显示名称用）
      dataSourceApi
        .list()
        .then((list) => setDatasources((list ?? []).map((ds: any) => ({ id: ds.id, name: ds.name }))))
        .catch(() => setDatasources([]))
    } catch (err: any) {
      toast.error(err.message)
      setLoadError(err.message)
      if (err instanceof ApiError && err.status === 401) {
        clearToken()
        navigate('/login')
      }
    }
  }, [flowId])

  useEffect(() => {
    load()
  }, [load])

  /* P1-1：数据源列表（画布卡片上把「数据源 #5」换成数据源名称） */
  useEffect(() => {
    dataSourceApi
      .list()
      .then((list) => setDatasources((list ?? []).map((ds: any) => ({ id: ds.id, name: ds.name }))))
      .catch(() => setDatasources([]))
  }, [])


/* ============ 试运行侧栏 ============ */

function DebugParamInput({
  param,
  value,
  invalid,
  onChange,
}: {
  param: StartParam
  value: any
  invalid?: boolean
  onChange: (v: any) => void
}) {
  const cls = `input !w-40 font-mono text-xs ${invalid ? '!border-[#ef4444]' : ''}`
  if (param.type === 'boolean') {
    return (
      <label className={`flex cursor-pointer items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs ${invalid ? '!border-[#ef4444]' : 'border-[#333338] bg-[#232327]'} ${value ? 'text-[#86efac]' : 'text-[#6f6f78]'}`} title={param.description}>
        <Toggle checked={!!value} onChange={onChange} />
        {param.name}
        {param.required && <span className="text-[#ef4444]">*</span>}
      </label>
    )
  }
  return (
    <div className="flex items-center gap-1" title={param.description}>
      <span className="text-[11px] text-[#a1a1aa]">
        {param.name}
        {param.required && <span className="ml-0.5 text-[#ef4444]">*</span>}
      </span>
      <input
        className={cls}
        type={param.type === 'integer' || param.type === 'float' ? 'number' : 'text'}
        value={value ?? ''}
        placeholder={param.default !== null && param.default !== undefined ? `默认 ${param.default}` : param.type}
        onChange={(e) => onChange(param.type === 'integer' || param.type === 'float' ? (e.target.value === '' ? undefined : Number(e.target.value)) : e.target.value)}
      />
    </div>
  )
}

/* ---------- C7：参数预设控件（下拉一键回填 + 保存 + 管理） ---------- */
function PresetControls({
  presets,
  onApply,
  onOpenSave,
  onOpenManage,
}: {
  presets: ParamsPreset[]
  onApply: (name: string) => void
  onOpenSave: () => void
  onOpenManage: () => void
}) {
  return (
    <div className="flex items-center gap-1.5">
      <div className="w-40">
        <Select
          value=""
          options={presets.map((p) => p.name)}
          optionLabels={Object.fromEntries(presets.map((p) => [p.name, `${p.name} · ${new Date(p.updated_at).toLocaleString()}`]))}
          placeholder={presets.length ? '参数预设' : '无预设'}
          searchable={false}
          disabled={presets.length === 0}
          onChange={(v) => {
            if (v) onApply(String(v))
          }}
        />
      </div>
      <button type="button" onClick={onOpenSave} className="btn px-2 py-1 text-[11px]" title="把当前试运行参数保存为预设，之后在下拉选择即可一键回填并自动重跑">
        保存为预设
      </button>
      <button type="button" onClick={onOpenManage} disabled={presets.length === 0} className="btn btn-ghost px-2 py-1 text-[11px]" title="管理参数预设（查看 / 删除）">
        管理
      </button>
    </div>
  )
}

function DebugPanel({
  debug,
  onClose,
  fieldNotes,
  nodes,
  onSelectNode,
}: {
  debug: DebugResult
  onClose: () => void
  fieldNotes?: Record<string, string>
  /** P1-2：画布节点（把中间输出的裸 id 换成显示名 + 类型色点） */
  nodes: FlowNode[]
  /** P1-2：点击节点输出 → 画布选中并居中该节点 */
  onSelectNode: (id: string) => void
}) {
  // 稳定引用：debug 不变时 records 数组引用不变（否则 useMemo 每次渲染都会重算）
  const output = useMemo(() => debug.output?.records ?? [], [debug])
  // P1-2：nodeId → { 显示名, 类型 }；缺失的节点回退「未知节点」，绝不把内部 id 摆到可见文本
  const nodeMeta = useMemo(() => {
    const m: Record<string, { label: string; type: string }> = {}
    for (const n of nodes) m[n.id] = { label: n.label || NODE_META[n.type]?.label || '未知节点', type: n.type }
    return m
  }, [nodes])
  // 全部列：跨所有记录取并集（不只从前 20 行采样，避免遗漏后续行才出现的字段）
  const allCols = useMemo(() => {
    const names = new Set<string>()
    for (const r of output) for (const k of Object.keys(r)) names.add(k)
    return [...names]
  }, [output])
  // A3：默认仅展示 8 列 × 20 行；「查看全部」展开为全列 + 分段加载（200 行/段）
  const [expanded, setExpanded] = useState(false)
  const [rowLimit, setRowLimit] = useState(20)
  useEffect(() => {
    // 新的试运行结果到达时复位，避免旧结果的展开/分页残留
    setExpanded(false)
    setRowLimit(20)
  }, [debug])
  const truncated = allCols.length > 8 || output.length > 20
  const cols = expanded ? allCols : allCols.slice(0, 8)
  const visibleRows = expanded ? output.slice(0, rowLimit) : output.slice(0, 20)

  /* Run 13：输出 CSV 下载（前端生成，含 BOM 方便 Excel 打开中文） */
  const downloadCsv = () => {
    if (!output.length) return
    const names = new Set<string>()
    for (const r of output) for (const k of Object.keys(r)) names.add(k)
    const header = [...names]
    const lines = [header.join(',')]
    for (const r of output) {
      lines.push(header.map((h) => `"${String(r[h] ?? '').replace(/"/g, '""')}"`).join(','))
    }
    const blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `datasail-output-${Date.now()}.csv`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="flex w-[380px] shrink-0 flex-col border-l border-[#333338] bg-[#1c1c1f]">
      <div className="flex items-center justify-between border-b border-[#333338] px-4 py-2.5">
        <span className="text-[13px] font-semibold text-[#e4e4e7]">试运行结果</span>
        <div className="flex items-center gap-1.5">
          {output.length > 0 && (
            <button onClick={downloadCsv} className="btn px-2 py-1 text-[11px]" title="下载当前输出为 CSV（Excel 可直接打开）">
              下载 CSV
            </button>
          )}
          <button onClick={onClose} className="btn btn-ghost px-2 py-1 text-[11px]">
            关闭
          </button>
        </div>
      </div>
      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        <div className="text-[11px] text-[#6f6f78]">
          耗时 {debug.duration_ms} ms · 输出 {debug.output?.count ?? debug.output?.records.length ?? 0} 条
          {debug.output?.chart ? ' · 图表节点输出' : ''}
        </div>

        {/* B2：图表节点试运行直接出图（引擎侧聚合结果渲染） */}
        {debug.output?.chart && (
          <div>
            <div className="label mb-1.5">图表预览</div>
            <div className="rounded-md border border-[#333338] bg-[#151517] p-2">
              <Suspense fallback={<div className="h-[260px] animate-pulse bg-[#1c1c1f]" />}>
                <ChartView chart={debug.output.chart} />
              </Suspense>
            </div>
            <div className="mt-1.5 hint">
              发布后开放端口 ?format=chart 返回同样的图表配置 JSON，前端可直接复用渲染。
            </div>
          </div>
        )}

        <div>
          <div className="label mb-1.5">最终输出</div>
          {output.length === 0 ? (
            <div className="rounded-md border border-dashed border-[#333338] p-4 text-center text-xs text-[#6f6f78]">无记录</div>
          ) : (
            <>
              {/* A3：截断提示 + 查看全部 / 导出（导出不受截断限制，导出完整数据） */}
              <div className="mb-1.5 flex items-center justify-between gap-2">
                <span className="text-[10px] leading-tight text-[#6f6f78]">
                  {truncated
                    ? expanded
                      ? `已展开全部 ${allCols.length} 列 · 已加载 ${visibleRows.length} / ${output.length} 行`
                      : `仅显示前 8 列 · 前 20 行（共 ${output.length} 行 ${allCols.length} 列）`
                    : `共 ${output.length} 行 ${allCols.length} 列`}
                </span>
                <span className="flex shrink-0 gap-1">
                  {truncated && (
                    <button
                      onClick={() => {
                        if (expanded) {
                          setExpanded(false)
                          setRowLimit(20)
                        } else {
                          setExpanded(true)
                          setRowLimit(200)
                        }
                      }}
                      className="btn btn-ghost px-1.5 py-0.5 text-[10px]"
                      title={expanded ? '收起，回到 8 列 × 20 行预览' : '展开全部列，全部行分段加载'}
                    >
                      {expanded ? '收起' : '查看全部'}
                    </button>
                  )}
                  <button
                    onClick={() => exportCsv(output, allCols, `试运行输出_${stamp()}.csv`)}
                    className="btn btn-ghost px-1.5 py-0.5 text-[10px]"
                    title={`导出全部 ${output.length} 行 × ${allCols.length} 列（不受截断限制）`}
                  >
                    导出 CSV
                  </button>
                  <button
                    onClick={() => exportJson(output, `试运行输出_${stamp()}.json`)}
                    className="btn btn-ghost px-1.5 py-0.5 text-[10px]"
                    title={`导出全部 ${output.length} 行 × ${allCols.length} 列（不受截断限制）`}
                  >
                    导出 JSON
                  </button>
                </span>
              </div>
              <div className="overflow-x-auto rounded-md border border-[#333338]">
                <table className="tbl !text-xs">
                  <thead>
                    <tr>
                      {cols.map((c) => (
                        <th key={c} title={`字段名：${c}`}>
                          {/* 问题9：表头显示字段中文备注（字段字典），原文小字在下 */}
                          {fieldNotes?.[c] ? (
                            <span className="block leading-tight">{fieldNotes[c]}</span>
                          ) : null}
                          <span className={`${fieldNotes?.[c] ? 'block font-mono text-[9px] font-normal text-[#6f6f78]' : 'font-mono'}`}>
                            {c}
                          </span>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {visibleRows.map((r, i) => (
                      <tr key={i}>
                        {cols.map((c) => (
                          <td key={c} className="max-w-[140px] truncate font-mono text-[11px]" title={cellText(r[c])}>
                            {/* 问题6：数值浮点噪声 → 千分位 + 最多 6 位小数；title 悬浮显示完整原值 */}
                            {formatCell(r[c])}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {expanded && output.length > rowLimit && (
                <button
                  onClick={() => setRowLimit((l) => l + 200)}
                  className="mt-1.5 w-full rounded-md border border-[#333338] bg-[#232327] px-2 py-1.5 text-[11px] text-[#a1a1aa] hover:text-[#e4e4e7]"
                >
                  加载更多（已显示 {rowLimit} / {output.length} 行）
                </button>
              )}
            </>
          )}
        </div>

        <div>
          <div className="label mb-1.5">各节点中间输出（点击定位画布节点）</div>
          <div className="space-y-2">
            {Object.entries(debug.node_outputs || {}).map(([nid, df]) => {
              const meta = nodeMeta[nid]
              return (
                <details key={nid} className="group rounded-md border border-[#333338] bg-[#232327]">
                  {/* P1-2：显示名 + 类型色点 + 「N 行 · M 字段」分隔；点击选中画布对应节点 */}
                  <summary
                    onClick={() => onSelectNode(nid)}
                    className="flex cursor-pointer items-center gap-2 px-3 py-2 text-xs text-[#a1a1aa] hover:bg-[#2b2b30] hover:text-[#e4e4e7]"
                    title={`点击在画布中定位该节点${meta ? `（${meta.label}）` : ''}`}
                  >
                    <span
                      className="inline-block h-2 w-2 shrink-0 rounded-full"
                      style={{ background: meta ? NODE_META[meta.type as keyof typeof NODE_META]?.color ?? '#6f6f78' : '#6f6f78' }}
                    />
                    <span className="truncate">{meta?.label ?? '未知节点'}</span>
                    {/* E3：该节点本次命中结果缓存 → 绿色小标签 */}
                    {df.cached && (
                      <span
                        className="shrink-0 rounded bg-[#16a34a]/20 px-1.5 py-0.5 text-[10px] font-medium leading-none text-[#86efac]"
                        title="本次运行命中结果缓存：相同参数组合在 TTL 内复用查询结果，未重复访问数据库"
                      >
                        缓存命中
                      </span>
                    )}
                    <span className="ml-auto shrink-0 whitespace-nowrap text-[#6f6f78]">
                      {df.records.length} 行 · {df.schema.length} 字段
                    </span>
                    <button
                      onClick={(e) => {
                        e.preventDefault()
                        e.stopPropagation()
                        onSelectNode(nid)
                      }}
                      className="shrink-0 rounded border border-[#333338] bg-[#2b2b30] px-1.5 py-0.5 text-[10px] text-[#a1a1aa] hover:text-[#e4e4e7]"
                      title="定位到画布对应节点"
                    >
                      定位
                    </button>
                  </summary>
                  <pre className="max-h-48 overflow-auto border-t border-[#333338] p-2 font-mono text-[10px] leading-relaxed text-[#a1a1aa]">
                    {JSON.stringify(df.records.slice(0, 15).map((r) => cleanNumbers(r)), null, 1)}
                  </pre>
                  {df.records.length > 15 && (
                    <div className="border-t border-[#333338] px-2 py-1 text-[9px] text-[#6f6f78]">
                      仅预览前 15 条（共 {df.records.length} 条）
                    </div>
                  )}
                </details>
              )
            })}
          </div>
        </div>
      </div>
    </div>
  )
}

/* ---------- 数值格式化（问题6：浮点噪声 → 千分位 + 最多 6 位小数） ---------- */
function formatCell(v: any): string {
  if (typeof v === 'number' && Number.isFinite(v)) {
    if (Number.isInteger(v) && Math.abs(v) < 1e15) return v.toLocaleString('zh-CN')
    const rounded = Number(v.toFixed(6))
    return rounded.toLocaleString('zh-CN', { maximumFractionDigits: 6 })
  }
  return cellText(v)
}

/* ---------- A3：单元格完整文本 / 导出 CSV / JSON ---------- */

/** 单元格的完整原值文本：对象/数组 JSON 序列化，其余直接转字符串（悬浮 title / 导出用） */
function cellText(v: any): string {
  if (v === null || v === undefined) return ''
  if (typeof v === 'object') {
    try {
      return JSON.stringify(v)
    } catch {
      return String(v)
    }
  }
  return String(v)
}

/** 当前时间戳（导出文件名用），如 20260809_143000 */
function stamp(): string {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`
}

/** 触发浏览器下载（Blob + 临时 <a>） */
function downloadFile(name: string, mime: string, content: BlobPart) {
  const url = URL.createObjectURL(new Blob([content], { type: mime }))
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 2000)
}

/** 导出 CSV：BOM 让 Excel 正确识别 UTF-8 中文；含逗号/引号/换行的字段按 RFC4180 转义 */
function exportCsv(rows: any[], cols: string[], filename: string) {
  const esc = (v: any) => {
    const s = cellText(v)
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
  }
  const lines = [cols.map((c) => esc(c)).join(',')]
  for (const r of rows) lines.push(cols.map((c) => esc(r[c])).join(','))
  downloadFile(filename, 'text/csv;charset=utf-8', '\uFEFF' + lines.join('\r\n'))
}

/** 导出 JSON：完整原始记录（不受截断限制，保留浮点原值） */
function exportJson(rows: any[], filename: string) {
  downloadFile(filename, 'application/json;charset=utf-8', JSON.stringify(rows, null, 2))
}

/** 递归清理记录里的浮点噪声（JSON 预览用） */
function cleanNumbers(v: any): any {
  if (typeof v === 'number' && Number.isFinite(v) && !Number.isInteger(v)) return Number(v.toFixed(6))
  if (Array.isArray(v)) return v.map(cleanNumbers)
  if (v && typeof v === 'object') {
    const out: Record<string, any> = {}
    for (const [k, val] of Object.entries(v)) out[k] = cleanNumbers(val)
    return out
  }
  return v
}

/* ============ Office/WPS 风格功能区（问题12） ============ */

const RIB_TABS = [
  { key: 'file', label: '文件' },
  { key: 'edit', label: '编辑' },
  { key: 'run', label: '运行' },
  { key: 'view', label: '视图' },
  { key: 'data', label: '数据' },
]

/** 功能区工具按钮：图标 + 小标签 + 可选快捷键提示，像 Office 一样成组摆放 */
function RibbonTool({
  icon,
  label,
  onClick,
  hint,
  disabled,
  danger,
  primary,
  active,
}: {
  icon: ReactNode
  label: string
  onClick: () => void
  hint?: string
  disabled?: boolean
  danger?: boolean
  primary?: boolean
  /** P2：开关态（如「参数」栏折叠开关） */
  active?: boolean
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      title={hint ? `${label}（${hint}）` : label}
      className={`flex min-w-[44px] flex-col items-center gap-0.5 rounded-md border px-1.5 py-1 transition-colors disabled:cursor-not-allowed disabled:opacity-35 ${
        active
          ? 'border-[#3b82f6]/50 bg-[#3b82f6]/15 text-[#93c5fd] hover:bg-[#3b82f6]/25'
          : primary
            ? 'border-[#3b82f6]/50 bg-[#3b82f6]/15 text-[#93c5fd] hover:bg-[#3b82f6]/25'
            : danger
              ? 'border-transparent text-[#f87171] hover:border-[#ef4444]/40 hover:bg-[#ef4444]/10 active:bg-[#ef4444]/15'
              : 'border-transparent text-[#c9c9d1] hover:border-[#3a3a41] hover:bg-[#232327] active:bg-[#2b2b30]'
      }`}
    >
      <span className={`text-[#a1a1aa] ${active || primary ? '!text-[#93c5fd]' : danger ? '!text-[#f87171]' : ''}`}>{icon}</span>
      <span className="whitespace-nowrap text-[10px] leading-none">{label}</span>
      {hint && <span className="whitespace-nowrap text-[8px] leading-none text-[#6f6f78]">{hint}</span>}
    </button>
  )
}

/** 功能区分组：竖分隔线（Office 的「组」概念，不写字避免竖排文字） */
function RibbonGroup({ children }: { children: ReactNode }) {
  return <div className="flex h-full items-center gap-1.5 border-r border-[#2a2a30] pr-3 last:border-r-0">{children}</div>
}

/* 功能区图标（12px 线性图标，无 emoji） */
const RI = ({ d, extra }: { d: string; extra?: string }) => (
  <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden>
    <path d={d} stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" {...(extra ? { opacity: extra } : {})} />
  </svg>
)

const RIBBON_ICONS: Record<string, ReactNode> = {
  save: <RI d="M3 2h8l2 2v10H3z M11 2v4H5V2 M5 14v-4h6v4" />,
  copy: <RI d="M5 5h9v9H5z M2 11V2h9" />,
  export: <RI d="M8 2v8 M5 7l3 3 3-3 M2 13h12" />,
  import: <RI d="M8 2v8 M5 7l3-3 3 3 M2 13h12" />,
  share: <RI d="M6 5h7v7 M13 5L5 13 M11 9a2 2 0 11-3 3" />,
  archive: <RI d="M2 4h12v9H2z M2 4l1-2h10l1 2 M6 8h4" />,
  trash: <RI d="M2 4h12 M6 4V2h4v2 M4 4l1 10h6l1-10 M6.5 7v4 M9.5 7v4" />,
  undo: <RI d="M6 3L2 7l4 4 M2 7h7a5 5 0 015 5" />,
  redo: <RI d="M10 3l4 4-4 4 M14 7H7a5 5 0 00-5 5" />,
  layout: <RI d="M2 2h5v5H2z M9 2h5v5H9z M2 9h5v5H2z M9 9h5v5H9z" />,
  delete: <RI d="M8 1v7 M8 8l4-4 M8 8L4 4 M8 8l4 4 M8 8L4 12" />,
  play: <RI d="M4 2l10 6-10 6z" />,
  publish: <RI d="M8 2v9 M5 5l3-3 3 3 M2 14h12" />,
  runs: <RI d="M8 1a7 7 0 110 14A7 7 0 018 1 M8 4v4l3 2" />,
  clock: <RI d="M8 1a7 7 0 110 14A7 7 0 018 1 M8 4v4l3 2" />,
  sliders: <RI d="M2 5h12M2 11h12 M6 3v4 M10 9v4" />,
  palette: <RI d="M2 4h12v8H2z M5 9h.01 M8 9h.01 M11 9h.01 M6 12h4" />,
  panel: <RI d="M2 2h12v12H2z M6 2v12" />,
  minimap: <RI d="M2 4a2 2 0 012-2h8a2 2 0 012 2v8a2 2 0 01-2 2H4a2 2 0 01-2-2z M2 6h12" />,
  book: <RI d="M2 2h4a3 3 0 013 3v9a3 3 0 00-3-3H2z M14 2h-4a3 3 0 00-3 3v9a3 3 0 013-3h4z" />,
  db: <RI d="M2 4c0-1.1 2.7-2 6-2s6 .9 6 2-2.7 2-6 2-6-.9-6-2z M2 4v8c0 1.1 2.7 2 6 2s6-.9 6-2V4 M2 8c0 1.1 2.7 2 6 2s6-.9 6-2" />,
  // Run 13：测试用例（烧瓶）/ Webhook（节点与钩子）
  vial: <RI d="M6 2h4 M7 2v5L3 13a2 2 0 002 2h6a2 2 0 002-2L9 7V2 M5 11h6" />,
  webhook: <RI d="M8 13a3 3 0 100-6 3 3 0 000 6z M8 13v3 M5.5 11L3 13 M11 9l4-4 M13 5h2v2" />,
  group: <RI d="M3 3h10v10H3z M6 6h4v4H6z M2 14h2 M14 14h-2" />,
  align: <RI d="M2 8h12 M8 2l4 6-4 6" />,
  sublayout: <RI d="M3 3h4v4H3z M9 3h4v4H9z M3 9h4v4H3z M9 9h4v4H9z M13 13l2 2M15 13l-2 2" />,
  // E4：AI 生成（四角星）
  sparkles: <RI d="M8 1.5L9.8 6.2 14.5 8 9.8 9.8 8 14.5 6.2 9.8 1.5 8z M13 1.5l.9 2.1 2.1.9-2.1.9-.9 2.1-.9-2.1-2.1-.9 2.1-.9z" />,
}
/* ============ 空画布模板（问题7：一键生成骨架） ============ */

/* ============ Run 13：测试用例集弹窗（保存参数集 + 期望输出，一键回归） ============ */

type TestCaseItem = { id: number; name: string; params: Record<string, any>; expected: any; created_at: string | null }

function TestCasesDialog({
  flowId,
  currentParams,
  currentOutput,
  onClose,
  flash,
}: {
  flowId: number
  currentParams: Record<string, any>
  currentOutput: any
  onClose: () => void
  flash: (ok: boolean, text: string) => void
}) {
  const [cases, setCases] = useState<TestCaseItem[] | null>(null)
  const [name, setName] = useState('')
  const [saving, setSaving] = useState(false)
  const [regressing, setRegressing] = useState(false)
  const [result, setResult] = useState<{ total: number; passed: number; failed: number; results: any[] } | null>(null)
  const [err, setErr] = useState('')

  const load = async () => {
    setErr('')
    try {
      setCases(await testcaseApi.list(flowId))
    } catch (e: any) {
      setErr(e.message || '加载失败')
    }
  }
  useEffect(() => {
    load()
  }, [flowId])

  const saveCurrent = async () => {
    const n = name.trim()
    if (!n) {
      setErr('请输入用例名称')
      return
    }
    setSaving(true)
    setErr('')
    try {
      await testcaseApi.create(flowId, { name: n, params: currentParams, expected: currentOutput ?? undefined })
      setName('')
      flash(true, `已保存测试用例「${n}」（含当前参数与期望输出）`)
      await load()
    } catch (e: any) {
      setErr(e.message || '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const runAll = async () => {
    setRegressing(true)
    setErr('')
    try {
      const r = await testcaseApi.runAll(flowId)
      setResult(r)
      flash(true, `回归完成：${r.passed}/${r.total} 通过`)
    } catch (e: any) {
      setErr(e.message || '回归失败')
    } finally {
      setRegressing(false)
    }
  }

  const runOne = async (id: number) => {
    setErr('')
    try {
      const r = await testcaseApi.run(id)
      const label = r.pass ? '通过' : `失败：${r.detail || r.error || ''}`
      flash(r.pass, `用例「${r.name}」${label}`)
    } catch (e: any) {
      setErr(e.message || '运行失败')
    }
  }

  const removeCase = async (id: number) => {
    try {
      await testcaseApi.remove(id)
      await load()
    } catch (e: any) {
      setErr(e.message || '删除失败')
    }
  }

  return (
    <Modal title="测试用例集（保存参数 + 期望输出，一键回归）" width={760} onClose={onClose}>
      <div className="space-y-3">
        <p className="text-xs text-[#6f6f78]">
          把当前试运行参数和输出保存为「用例」；流程改动后用「一键回归」对比，任何行为变化立即暴露。
        </p>
        {err && <div className="rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fca5a5]">{err}</div>}

        {/* 保存当前试运行 */}
        <div className="flex gap-2 rounded-md border border-[#333338] bg-[#232327] p-3">
          <input
            className="input min-w-0 flex-1 text-xs"
            placeholder="用例名称（如：默认参数、北上广过滤）"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <button onClick={saveCurrent} disabled={saving} className="btn btn-primary shrink-0 text-[11px]">
            {saving ? '保存中…' : '保存当前参数+输出'}
          </button>
        </div>
        <div className="flex items-center gap-2 text-[11px] text-[#6f6f78]">
          <span>当前参数：{Object.keys(currentParams).length ? Object.keys(currentParams).join(', ') : '（无）'}</span>
          <span>·</span>
          <span>当前输出：{currentOutput?.count ?? 0} 条（保存后作为期望值）</span>
        </div>

        <div className="flex items-center gap-2">
          <button onClick={runAll} disabled={regressing || !cases?.length} className="btn btn-primary text-[11px]">
            {regressing ? '回归中…' : `一键回归（${cases?.length ?? 0} 个用例）`}
          </button>
          {result && (
            <span className="text-[11px]">
              <span className="text-[#86efac]">{result.passed} 通过</span>
              <span className="mx-1 text-[#6f6f78]">/</span>
              <span className="text-[#fca5a5]">{result.failed} 失败</span>
              <span className="ml-1 text-[#6f6f78]">共 {result.total} 个</span>
            </span>
          )}
        </div>

        {/* 用例列表 */}
        {cases === null &&
          (err ? <LoadError compact message={`用例加载失败：${err}`} onRetry={load} /> : <TableSkeleton rows={4} cols={3} />)}
        {cases !== null && cases.length === 0 && (
          <div className="rounded-md border border-dashed border-[#333338] p-6 text-center text-xs text-[#6f6f78]">
            还没有用例。先点「试运行」，再用上方输入框保存当前参数与输出。
          </div>
        )}
        {cases !== null && cases.length > 0 && (
          <div className="max-h-[40vh] overflow-y-auto rounded-md border border-[#333338]">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-[#333338] bg-[#232327] text-[10px] uppercase tracking-wider text-[#6f6f78]">
                  <th className="px-3 py-2 font-medium">用例</th>
                  <th className="px-3 py-2 font-medium">参数</th>
                  <th className="px-3 py-2 font-medium">期望行数</th>
                  <th className="px-3 py-2 font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {cases.map((c) => (
                  <tr key={c.id} className="border-b border-[#26262b] last:border-0">
                    <td className="max-w-[160px] truncate px-3 py-2" title={c.name}>
                      {c.name}
                    </td>
                    <td className="max-w-[200px] truncate px-3 py-2 font-mono text-[10px] text-[#a1a1aa]" title={JSON.stringify(c.params)}>
                      {Object.keys(c.params || {}).join(', ') || '—'}
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px] text-[#a1a1aa]">
                      {Array.isArray(c.expected) ? c.expected.length : c.expected?.count ?? '—'}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2">
                      <button onClick={() => runOne(c.id)} className="btn px-2 py-1 text-[10px]">
                        运行
                      </button>
                      <button onClick={() => removeCase(c.id)} className="btn btn-ghost px-2 py-1 text-[10px] text-[#f87171]">
                        删除
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {/* 回归结果明细 */}
        {result && result.results.length > 0 && (
          <div className="rounded-md border border-[#333338] bg-[#232327] p-3">
            <div className="label !mb-1.5">回归明细</div>
            <div className="space-y-1">
              {result.results.map((r) => (
                <div key={r.id} className="flex items-baseline gap-2 text-[11px]">
                  <span className={r.pass ? 'text-[#86efac]' : 'text-[#fca5a5]'}>{r.pass ? '✓' : '✗'}</span>
                  <span className="shrink-0 text-[#d4d4d8]">{r.name}</span>
                  {r.error ? (
                    <span className="truncate text-[#fca5a5]" title={r.error}>{r.error}</span>
                  ) : (
                    <span className="truncate text-[#a1a1aa]" title={r.detail}>{r.detail}</span>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </Modal>
  )
}

/* ============ Run 13：Webhook 触发链接弹窗 ============ */

function WebhookDialog({ flowId, onClose, flash }: { flowId: number; onClose: () => void; flash: (ok: boolean, text: string) => void }) {
  const [info, setInfo] = useState<{ token_prefix: string; enabled: boolean; url: string; created_at: string | null } | null>(null)
  const [token, setToken] = useState<string | null>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  const load = async () => {
    setErr('')
    try {
      setInfo(await webhookApi.info(flowId))
    } catch {
      setInfo(null) // 404 = 尚未生成
    }
  }
  useEffect(() => {
    load()
  }, [flowId])

  const create = async () => {
    setBusy(true)
    setErr('')
    try {
      const r = await webhookApi.create(flowId)
      setToken(r.token)
      setInfo({ token_prefix: r.token.slice(0, 8), enabled: true, url: r.url, created_at: null })
      flash(true, 'Webhook 已生成（旧链接已失效）')
    } catch (e: any) {
      setErr(e.message || '生成失败')
    } finally {
      setBusy(false)
    }
  }

  const revoke = async () => {
    setBusy(true)
    setErr('')
    try {
      await webhookApi.revoke(flowId)
      setInfo(null)
      setToken(null)
      flash(true, 'Webhook 已撤销，旧链接立即失效')
    } catch (e: any) {
      setErr(e.message || '撤销失败')
    } finally {
      setBusy(false)
    }
  }

  const fullUrl = token ? `${window.location.origin}${token}` : null

  return (
    <Modal title="Webhook 触发运行" width={600} onClose={onClose}>
      <div className="space-y-3">
        <p className="text-xs text-[#6f6f78]">
          生成一个无需鉴权的 URL：任何系统 <strong className="text-[#a1a1aa]">POST</strong> 该地址即可触发本流程
          「最新已发布版本」运行，请求体即流程参数。适合对接第三方系统、脚本、低代码平台。
        </p>
        {err && <div className="rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fca5a5]">{err}</div>}

        {token && (
          <div className="rounded-md border border-[#22c55e]/30 bg-[#22c55e]/10 p-3">
            <div className="label !mb-1 !text-[#86efac]">完整触发地址（仅显示这一次，请妥善保存）</div>
            <div className="flex gap-1.5">
              <code className="min-w-0 flex-1 break-all rounded bg-[#232327] px-2 py-1.5 font-mono text-[11px] text-[#86efac]">
                {fullUrl}
              </code>
              <button
                onClick={() => {
                  navigator.clipboard?.writeText(fullUrl ?? '')
                  flash(true, '已复制 Webhook 地址')
                }}
                className="btn shrink-0 px-2 py-1 text-[11px]"
              >
                复制
              </button>
            </div>
            <div className="mt-2 text-[11px] text-[#6f6f78]">
              调用示例：curl -X POST {fullUrl} -H "Content-Type: application/json" -d {'{"city": "Beijing"}'}
            </div>
          </div>
        )}

        {!token && info && (
          <div className="rounded-md border border-[#333338] bg-[#232327] p-3 text-[11px] text-[#a1a1aa]">
            已有一个 Webhook（前缀 {info.token_prefix}，{info.enabled ? '启用中' : '已停用'}）。重新生成会替换旧链接。
          </div>
        )}

        <div className="flex gap-2">
          <button onClick={create} disabled={busy} className="btn btn-primary text-[11px]">
            {token ? '重新生成（旧链接失效）' : info ? '重新生成' : '生成 Webhook'}
          </button>
          {info && (
            <button onClick={revoke} disabled={busy} className="btn btn-danger text-[11px]">
              撤销
            </button>
          )}
        </div>
        <div className="hint">Webhook 只运行「已发布」的最新版本；未发布流程请先发布。运行记录可在「调用记录」中查看（来源：Webhook）。</div>
      </div>
    </Modal>
  )
}

const fmtCell = (v: any): string =>
  v === null || v === undefined ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v)

const cellTitle = (row: RunDiffRow, col: string): string => {
  const oldV = fmtCell(row.old?.[col])
  const newV = fmtCell(row.new?.[col])
  return row.state === 'modified' ? `旧值 ${oldV} → 新值 ${newV}` : row.state === 'removed' ? `删除行：${oldV}` : `新增行：${newV}`
}

function RunDetailDialog({
  run,
  loading,
  error,
  onRetry,
  onClose,
}: {
  run: FlowRun
  loading: boolean
  error: string
  onRetry: () => void
  onClose: () => void
}) {
  const output = run.output
  const records = Array.isArray(output) ? output : (output as any)?.records ?? []
  const durations = run.node_durations ?? {}
  const entries = Object.entries(durations).sort((a, b) => b[1] - a[1])
  const maxMs = Math.max(1, ...entries.map(([, ms]) => ms))
  const params = run.params ?? {}

  return (
    <Modal title={`运行详情 #${run.id}`} width={820} onClose={onClose}>
      {loading ? (
        <TableSkeleton rows={6} cols={4} />
      ) : (
        <div className="space-y-4">
          {error && <LoadError compact message={`详情加载失败：${error}`} onRetry={onRetry} />}
          {/* 概览 */}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border border-[#333338] bg-[#232327] px-3 py-2 text-[11px] text-[#a1a1aa]">
            <span>
              状态：
              {run.status === 'ok' ? <span className="text-[#86efac]">成功</span> : run.status === 'error' ? <span className="text-[#fca5a5]">失败</span> : <span className="text-[#fcd34d]">限流</span>}
            </span>
            <span>来源：{run.source === 'debug' ? '试运行' : run.source === 'schedule' ? '定时任务' : run.source === 'webhook' ? 'Webhook' : '开放端口'}</span>
            <span>版本：{run.version || 'draft'}</span>
            <span>耗时：{run.duration_ms}ms</span>
            <span>输出行数：{run.row_count}</span>
            <span>时间：{run.created_at ? new Date(run.created_at).toLocaleString() : '—'}</span>
          </div>
          {run.error && (
            <div className="rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fca5a5]">
              错误：{run.error}
            </div>
          )}

          {/* 完整入参 */}
          <div>
            <div className="label mb-1.5">完整入参</div>
            {Object.keys(params).length === 0 ? (
              <div className="rounded-md border border-dashed border-[#333338] p-3 text-center text-[11px] text-[#6f6f78]">无参数</div>
            ) : (
              <div className="overflow-x-auto rounded-md border border-[#333338]">
                <table className="w-full text-left text-xs">
                  <tbody>
                    {Object.entries(params).map(([k, v]) => (
                      <tr key={k} className="border-b border-[#26262b] last:border-0">
                        <td className="w-40 px-3 py-1.5 font-mono text-[11px] text-[#93c5fd]">{k}</td>
                        <td className="px-3 py-1.5 font-mono text-[11px] text-[#d4d4d8]">
                          {typeof v === 'object' ? JSON.stringify(v) : String(v ?? '')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* 节点耗时瀑布 */}
          <div>
            <div className="label mb-1.5">节点耗时瀑布（共 {entries.length} 个节点）</div>
            {entries.length === 0 ? (
              <div className="rounded-md border border-dashed border-[#333338] p-3 text-center text-[11px] text-[#6f6f78]">无节点耗时数据（仅试运行/定时任务/Webhook 记录）</div>
            ) : (
              <div className="space-y-1 rounded-md border border-[#333338] bg-[#232327] p-3">
                {entries.map(([nid, ms]) => (
                  <div key={nid} className="flex items-center gap-2 text-[11px]">
                    <span className="w-10 shrink-0 font-mono text-[10px] text-[#6f6f78]">{ms}ms</span>
                    <div className="h-3.5 min-w-0 flex-1 overflow-hidden rounded bg-[#2b2b31]">
                      <div
                        className="h-full rounded bg-gradient-to-r from-[#3b82f6]/70 to-[#22c55e]/70"
                        style={{ width: `${Math.max(4, (ms / maxMs) * 100)}%` }}
                      />
                    </div>
                    <span className="w-32 shrink-0 truncate text-right text-[#a1a1aa]">{nid}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 出参（最终输出） */}
          <div>
            <div className="label mb-1.5">出参（最终输出 · {records.length} 条）</div>
            {records.length === 0 ? (
              <div className="rounded-md border border-dashed border-[#333338] p-3 text-center text-[11px] text-[#6f6f78]">无输出记录</div>
            ) : (
              <div className="max-h-64 overflow-auto rounded-md border border-[#333338]">
                <pre className="p-3 font-mono text-[10px] leading-relaxed text-[#a1a1aa]">
                  {JSON.stringify(records.slice(0, 50), null, 1)}
                </pre>
              </div>
            )}
          </div>
        </div>
      )}
    </Modal>
  )

}

/* C5 对齐菜单项 */
const ALIGN_ITEMS: { key: string; label: string; icon: string }[] = [
  { key: 'left', label: '左对齐', icon: 'M2 8h12 M5 4l-3 4 3 4 M14 4l-3 4 3 4' },
  { key: 'right', label: '右对齐', icon: 'M2 8h12 M5 4l-3 4 3 4 M14 4l-3 4 3 4' },
  { key: 'top', label: '顶对齐', icon: 'M8 2v12 M4 5l4-3 4 3 M4 14l4-3 4 3' },
  { key: 'bottom', label: '底对齐', icon: 'M8 2v12 M4 5l4-3 4 3 M4 14l4-3 4 3' },
  { key: 'centerH', label: '水平居中', icon: 'M2 8h12 M8 2l4 6-4 6' },
  { key: 'centerV', label: '垂直居中', icon: 'M8 2v12 M2 8l6 4 6-4' },
]

/* ============ E4：AI 辅助生成弹窗（自然语言 → DSL 预览 → 上画布） ============ */

type AiGenerateResult = {
  flow_dsl: FlowDSL
  nodes_summary: { name: string; type: string; label: string }[]
  edges_count: number
  warnings?: string[] | null
}

function AiGenerateDialog({
  flowName,
  onClose,
  onApply,
  onUnavailable,
  flash,
}: {
  flowName: string
  onClose: () => void
  onApply: (dsl: FlowDSL) => void
  /** 后端 501（未配置 AI）：父级隐藏按钮并 toast 原因 */
  onUnavailable: (reason: string) => void
  flash: (ok: boolean, text: string) => void
}) {
  const [prompt, setPrompt] = useState('')
  const [generating, setGenerating] = useState(false)
  const [result, setResult] = useState<AiGenerateResult | null>(null)
  const [err, setErr] = useState('')

  const generate = async () => {
    const p = prompt.trim()
    if (!p || generating) return
    setGenerating(true)
    setErr('')
    setResult(null)
    try {
      const r = await aiApi.generateFlow(p, flowName.trim() || undefined)
      setResult(r)
      flash(true, `AI 已生成 ${r.nodes_summary.length} 个节点、${r.edges_count} 条连线`)
    } catch (e: any) {
      if (e instanceof ApiError && e.status === 501) {
        onUnavailable(e.message || 'AI 未配置')
        onClose()
        return
      }
      setErr(e.message || '生成失败，请稍后重试')
    } finally {
      setGenerating(false)
    }
  }

  return (
    <Modal
      title="AI 生成流程（自然语言 → 可运行流程）"
      width={640}
      onClose={onClose}
      footer={
        <>
          <button
            onClick={onClose}
            className="rounded-lg border border-[#333338] bg-[#232327] px-3 py-1.5 text-[13px] text-[#d4d4d8] transition-colors hover:bg-[#2b2b30]"
          >
            取消
          </button>
          <button
            onClick={() => result && onApply(result.flow_dsl)}
            disabled={!result}
            className="rounded-lg bg-[#3b82f6] px-3 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-[#2563eb] disabled:cursor-not-allowed disabled:opacity-40"
          >
            上画布
          </button>
        </>
      }
    >
      <div className="space-y-3">
        <p className="text-xs text-[#6f6f78]">
          用一句话描述你要的数据流程，AI 会生成节点与连线；可先预览再上画布，之后照常编辑、保存、试运行。
        </p>
        <textarea
          autoFocus
          className="input min-h-[88px] w-full resize-y text-[13px]"
          rows={4}
          value={prompt}
          disabled={generating}
          placeholder="例：统计每个商品的月销量，按销量从高到低排序，输出商品名和月销量两列"
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={(e) => {
            if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
              e.preventDefault()
              generate()
            }
          }}
        />
        <div className="flex items-center gap-2">
          <button onClick={generate} disabled={!prompt.trim() || generating} className="btn btn-primary text-[12px]">
            {generating ? '生成中…（最长 30 秒）' : '生成'}
          </button>
          <span className="text-[10px] text-[#6f6f78]">⌘/Ctrl+Enter 快捷生成</span>
          {result && (
            <span className="ml-auto rounded-md border border-[#3b82f6]/30 bg-[#3b82f6]/10 px-2 py-0.5 text-[11px] text-[#93c5fd]">
              {result.nodes_summary.length} 节点 · {result.edges_count} 连线 · 已通过校验
            </span>
          )}
        </div>

        {err && (
          <div className="max-h-48 overflow-y-auto whitespace-pre-wrap rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-2 text-xs leading-relaxed text-[#fca5a5]">
            {err}
          </div>
        )}

        {result && (
          <div className="rounded-md border border-[#333338] bg-[#232327]">
            <div className="border-b border-[#333338] px-3 py-2 text-[11px] font-medium text-[#a1a1aa]">生成结果预览</div>
            <div className="max-h-56 space-y-1 overflow-y-auto p-3">
              {result.nodes_summary.map((n, i) => {
                const meta = NODE_META[n.type as keyof typeof NODE_META]
                return (
                  <div key={n.name} className="flex items-center gap-2 text-[12px]">
                    <span className="w-5 shrink-0 text-right font-mono text-[10px] text-[#6f6f78]">{i + 1}</span>
                    <span
                      className="inline-block h-2 w-2 shrink-0 rounded-full"
                      style={{ background: meta?.color ?? '#71717a' }}
                      title={meta?.label ?? n.type}
                    />
                    <span className="shrink-0 text-[#e4e4e7]">{n.label}</span>
                    <span className="rounded bg-[#2b2b31] px-1.5 py-0.5 font-mono text-[10px] text-[#6f6f78]">{n.type}</span>
                  </div>
                )
              })}
            </div>
            {result.warnings && result.warnings.length > 0 && (
              <div className="space-y-1 border-t border-[#333338] px-3 py-2">
                {result.warnings.map((w, i) => (
                  <div key={i} className="flex items-start gap-1.5 text-[11px] text-[#fcd34d]">
                    <span className="mt-px shrink-0">⚠</span>
                    <span>{w}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </Modal>
  )
}
frontend/src/pages/FlowEditorPage.tsx
