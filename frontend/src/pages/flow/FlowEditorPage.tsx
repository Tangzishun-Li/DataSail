import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { lazy, Suspense } from 'react'
import type { ReactNode } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { Background, BackgroundVariant, MarkerType, ReactFlow, ReactFlowProvider } from '@xyflow/react'
import type { Edge as RFEdgeT, Node as RFNodeT, NodeProps } from '@xyflow/react'
import FlowCanvas, { nodeSearchActive } from '../../components/FlowCanvas'
import FlowNodeCard from '../../components/FlowNodeCard'
import { clearFlowContext, commandPaletteActive, registerFlowContext } from '../../components/CommandPalette'
import JsonEditor from '../../components/JsonEditor'
import ShareDialog from '../../components/ShareDialog'
import { CanvasSkeleton, LoadError, SkeletonBlock, TableSkeleton } from '../../components/Skeleton'
import TemplatePickerModal from '../../components/TemplatePickerModal'
import type { TemplatePick } from '../../components/TemplatePickerModal'
import VersionHistoryModal from '../../components/VersionHistoryModal'
import ReuseFileDialog, { ReuseFileContext, reusableFileNodes, type ReuseRequest } from '../../components/ReuseFileDialog'
import { HistoricalIssueDialog, NodeIssueDetails, type IssueReview } from '../../components/NodeIssueDetails'
import type { ImportConfig, SourceCell } from '../../lib/fileImport'
import { ConfirmDialog, Modal, Segmented, Select, Toggle } from '../../components/ui'
import { aiApi, ApiError, clearToken, dataSourceApi, downloadFileCompat, flowApi, openApiUrl, runsApi, scheduleApi, testcaseApi, webhookApi } from '../../api/client'
import type { WebhookInfo, TestCaseRun } from '../../api/client'
import RunDetailDrawer from '../../components/RunDetailDrawer'
import AiExplainDialog from '../../components/AiExplainDialog'
import ResultFullscreen, { resultFullscreenActive } from '../../components/ResultFullscreen'
import { applyLayout, needsLayout } from '../../lib/layout'
import { copyText } from '../../lib/clipboard'
import { fmtRelative, fmtTime } from '../../lib/time'
import { EXPORT_NODE_WARN, exportFlowImage } from '../../lib/canvasExport'
import { toast } from '../../lib/toast'
import { connectSse } from '../../lib/sse'
import { checkFlowHealth } from '../../lib/healthcheck'
import type { HealthIssue } from '../../lib/healthcheck'
import { bindTemplateDatasource, getTemplate } from '../../lib/templates'
import type { FlowTemplate } from '../../lib/templates'
import { MY_TEMPLATE_CATEGORY, MY_TEMPLATE_LIMIT, collectRequiresFromDsl, saveMyTemplate } from '../../lib/myTemplates'
import { NODE_META } from '../../types'
import type { DebugResult, FlowDSL, FlowNode, FlowRun, RunDiff, RunDiffRow, StartParam, WebhookDelivery, WebhookDeliveryDetail, WebhookStats } from '../../types'
import type { RFNodeData } from '../../lib/dsl'
import { useIsMobile } from '../../lib/mobile'
import GuideLink from '../../components/GuideLink'

// 按需加载 ECharts：只有试运行结果是图表节点时才拉取（避免全量打包爆体积）
const ChartView = lazy(() => import('../../components/ChartView'))
const NodeInspector = lazy(() => import('../../components/NodeInspector'))

// T3 动效库：Skeleton 骨架屏（运行结果面板加载态）、motionClasses 入场类
import { Skeleton } from '../../lib/motion'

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
  // 直接从另一条流程跳来时，不能把上一条草稿或尚未确认的文件选择带到新流程。
  return <FlowEditor key={id} flowId={Number(id)} />
}

function FlowEditor({ flowId }: { flowId: number }) {
  const navigate = useNavigate()
  // 手机与桌面共享一份草稿。手机画布保持只读，换表仍通过独立向导显式确认。
  const isMobile = useIsMobile()

  /** Run56-E：URL ?focus= 画布定位参数（运行详情「定位」按钮跳转而来） */
  const [searchParams, setSearchParams] = useSearchParams()

  const dismissImportOrigin = () => {
    const next = new URLSearchParams(searchParams)
    next.delete('from')
    setSearchParams(next, { replace: true })
  }
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  /** Run31-D：流程标签（chips 编辑：回车/逗号添加、× 删除、去重/trim/空过滤），随保存落库 */
  const [tags, setTags] = useState<string[]>([])
  const [tagInput, setTagInput] = useState('')
  const [dsl, setDsl] = useState<FlowDSL | null>(null)
  const [reuseRequest, setReuseRequest] = useState<ReuseRequest | null>(null)
  const [historical, setHistorical] = useState<{ runId: number; nodeId: string } | null>(null)
  const fileNodes = useMemo(() => reusableFileNodes(dsl?.nodes ?? []), [dsl])
  const [version, setVersion] = useState('')
  const [versions, setVersions] = useState<{ version: string; created_at: string | null }[]>([])
  const [mode, setMode] = useState<EditorMode>('visual')
  const [jsonText, setJsonText] = useState('')
  const [jsonError, setJsonError] = useState('')
  // 保存发起运行时的画布，后续编辑不能把旧结果接到新的上游节点上。
  const [debug, setDebug] = useState<(DebugResult & { graph: FlowDSL }) | null>(null)
  const [resultsFolded, setResultsFolded] = useState(false)
  const [inspectId, setInspectId] = useState<string | null>(null)
  const debugChanged = useMemo(() => {
    if (!debug || !dsl || debug.graph === dsl) return false
    // 只比较计算逻辑。平移、布局和编辑字段说明不用重新运行。
    const logic = (flow: FlowDSL) => JSON.stringify([
      flow.nodes.map(n => [n.id, n.type, n.config, !!n.disabled || n.enabled === false]),
      flow.edges.map(e => [e.source, e.target, e.condition]),
    ])
    return logic(dsl) !== logic(debug.graph)
  }, [debug, dsl])
  useEffect(() => setInspectId(null), [debug])
  const [running, setRunning] = useState(false)
  /* ---------- Run33-E：试运行执行中画布反馈 ----------
   * running 期间经 SSE（/api/events）接收引擎逐节点进度：
   * liveNodeStatus = 已成功/失败/跳过的节点即时着色（沿用结果回填同款着色规则）；
   * liveCurrentNode = 当前执行节点呼吸高亮（ds-node-running，柔和 1.6s 循环）。
   * 无事件源/SSE 未连上时自动降级为「运行中」整体态（画布遮罩 + 顶部进度条）。 */
  const [liveNodeStatus, setLiveNodeStatus] = useState<Record<string, 'ok' | 'error' | 'skipped'>>({})
  const [liveCurrentNode, setLiveCurrentNode] = useState<string | null>(null)
  /** running 的 ref 镜像（SSE 回调闭包读最新值，不重建订阅） */
  const runningRef = useRef(false)
  /** 本次运行的 SSE 断开函数（卸载/结束清理） */
  const sseStopRef = useRef<(() => void) | null>(null)
  useEffect(() => () => {
    sseStopRef.current?.()
    sseStopRef.current = null
  }, [])
  /** A4：发布中按钮禁用态（防止重复发布） */
  const [publishing, setPublishing] = useState(false)
  const [publishInfo, setPublishInfo] = useState<{ version: string; url: string } | null>(null)
  /** Run49-C：另存为副本——携带项弹窗（默认全不勾选 = 旧版行为） */
  const [dupOpen, setDupOpen] = useState(false)
  const [dupOpts, setDupOpts] = useState<{ include_testcases: boolean; include_webhook: boolean; include_schedules: boolean }>({
    include_testcases: false,
    include_webhook: false,
    include_schedules: false,
  })
  /** Run57-A：导出流程包——携带配套资产弹窗（默认勾选 = 与复制语义一致的完整备份） */
  const [exportOpen, setExportOpen] = useState(false)
  const [exportIncludeAssets, setExportIncludeAssets] = useState(true)
  // Run27-E：开放端口下架开关（flow 级）——下架后开放端口触发 409，调度/Webhook 不受影响
  const [openDisabled, setOpenDisabled] = useState(false)
  const [openDisableConfirm, setOpenDisableConfirm] = useState(false)
  const [openToggling, setOpenToggling] = useState(false)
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
  /** B5：流程列表（子流程节点卡片显示引用流程名 + 属性面板下拉候选） */
  const [flows, setFlows] = useState<{ id: number; name: string }[]>([])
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
  const [uiState, setUiState] = useState({ paletteOpen: true, panelOpen: true, minimapOn: true, runResultOn: true, branchLabelsOn: true })
  const [confirmAction, setConfirmAction] = useState<null | 'archive' | 'delete'>(null)
  /* ---------- C5：对齐菜单开关 ---------- */
  const [alignOpen, setAlignOpen] = useState(false)
  /* Run22-C：分布下拉（水平/垂直等距分布，复用对齐事件总线 datasail:distribute） */
  const [distributeOpen, setDistributeOpen] = useState(false)
  /* ---------- Run25-B：全屏编辑（大画布沉浸——隐藏标题栏/功能区/节点库/属性面板/试运行结果面板，
     Esc 或悬浮「退出全屏」按钮退出；所有编辑器状态保留，退出后原样恢复） ---------- */
  const [fullscreen, setFullscreen] = useState(false)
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
  /* ---------- Run38-E：存为模板（当前画布 DSL 快照 → 我的模板库） ---------- */
  const [saveTplOpen, setSaveTplOpen] = useState(false)
  const [tplNameDraft, setTplNameDraft] = useState('')
  const [tplDescDraft, setTplDescDraft] = useState('')
  /* ---------- B1：发布/试运行前「体检」面板 ---------- */
  const [healthIssues, setHealthIssues] = useState<HealthIssue[] | null>(null)
  const [healthAction, setHealthAction] = useState<'run' | 'publish' | null>(null)
  /** F1：手动体检通过（未发现问题 ✓）弹窗 */
  const [healthPass, setHealthPass] = useState(false)
  /* ---------- 版本历史：对比、预览、仅恢复草稿或回滚并发布 ---------- */
  const [versionsOpen, setVersionsOpen] = useState(false)
  const [rollbackConfirm, setRollbackConfirm] = useState<string | null>(null)
  const [versionWriting, setVersionWriting] = useState(false)
  const versionWriteRef = useRef(false)
  const pendingSaves = useRef(0)
  /* ---------- Run42-C：发布/回滚确认弹窗（版本说明可选，落 FlowVersion.note） ---------- */
  const [publishConfirm, setPublishConfirm] = useState(false)
  const [publishNote, setPublishNote] = useState('')
  const [rollbackNote, setRollbackNote] = useState('')
  const fieldNotesRef = useRef(fieldNotes)
  fieldNotesRef.current = fieldNotes
  /* ---------- Run 13：测试用例集 / Webhook / 运行详情 ---------- */
  const [testcasesOpen, setTestcasesOpen] = useState(false)
  const [webhookOpen, setWebhookOpen] = useState(false)
  const [runDetail, setRunDetail] = useState<FlowRun | null>(null)
  const [runDetailLoading, setRunDetailLoading] = useState(false)
  const [runDetailError, setRunDetailError] = useState('')
  /* ---------- E4：AI 辅助生成（自然语言 → DSL 预览 → 上画布） ---------- */
  /** null=探测中/失败（按钮照常显示，点击时报错），false=未配置（隐藏入口） */
  const [aiEnabled, setAiEnabled] = useState<boolean | null>(null)
  const [aiOpen, setAiOpen] = useState(false)
  /** 上画布前有未保存修改 → 先确认再替换 */
  const [aiApplyPending, setAiApplyPending] = useState(false)
  const [aiDraft, setAiDraft] = useState<FlowDSL | null>(null)
  /* ---------- K2：试运行失败一键归因（节点失败态入口 → AI 分析弹窗） ---------- */
  const [aiExplain, setAiExplain] = useState<{ nodeId?: string; error: string } | null>(null)

  // 未保存状态追踪：name/description/tags/dsl 任一变化即 dirty
  const savedRef = useRef('')
  const revision = useRef<string | undefined>(undefined)
  const [canWrite, setCanWrite] = useState(false)
  const [conflict, setConflict] = useState(false)
  const handleDraftWriteError = useCallback((err: unknown) => {
    if (!(err instanceof ApiError)) return
    if (err.status === 409) setConflict(true)
    if (err.status === 403) setCanWrite(false)
  }, [])
  const dirtyRef = useRef(false)
  /** 保存完成时 +1：强制重渲染刷新「未保存」标记（savedRef 是 ref，不会自行触发渲染） */
  const [saveEpoch, setSaveEpoch] = useState(0)
  /** T7：最近一次成功保存/加载的时间戳（顶部「已保存 HH:MM」状态徽章） */
  const [lastSavedAt, setLastSavedAt] = useState<number | null>(null)
  /** M13：保存请求进行中（AFFiNE 式「保存中…」瞬态反馈；请求发出→成功/失败回调之间为 true，纯展示层） */
  const [saving, setSaving] = useState(false)
  const lastHashRef = useRef(window.location.hash)

  const snapshot = useCallback(
    () => JSON.stringify({ name, description, dsl, fieldNotes, tags }),
    [name, description, dsl, fieldNotes, tags]
  )
  const dirty = dsl !== null && snapshot() !== savedRef.current

  useEffect(() => {
    // 保存请求返回时可能已经有新的改动，即使 dirty 一直为 true 也要重新同步。
    dirtyRef.current = dirty
  }, [dirty, saveEpoch])

  const flash = (ok: boolean, text: string) => (ok ? toast.success(text) : toast.error(text))

  const load = useCallback(async () => {
    setLoadError('')
    setDebug(null)
    try {
      const { flow, dsl: loaded, versions: summaries, draft_revision, can_write } = await flowApi.editor(flowId)
      revision.current = draft_revision
      setCanWrite(can_write !== false)
      setConflict(false)
      setName(flow.name)
      setDescription(flow.description)
      setTags(flow.tags ?? [])
      setVersion(flow.current_version)
      setOpenDisabled(!!flow.open_disabled)
      let d = loaded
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
      savedRef.current = JSON.stringify({ name: flow.name, description: flow.description, dsl: d, fieldNotes: notes, tags: flow.tags ?? [] })
      dirtyRef.current = false
      setLastSavedAt(Date.now()) // T7：加载成功视为与服务器同步，状态徽章显示「已保存」
      setVersions(summaries)
      // B5：流程列表（子流程节点卡片显示引用流程名 + 属性面板下拉候选）
      flowApi
        .choices()
        .then(setFlows)
        .catch(() => setFlows([]))
    } catch (err: any) {
      toast.error(err.message)
      setLoadError(err.message)
      if (err instanceof ApiError && err.status === 401) {
        clearToken()
        navigate('/login')
      }
    }
  }, [flowId, navigate])

  useEffect(() => {
    load()
  }, [load])

  /* ---------- Run56-E：URL ?focus= 画布定位（运行详情「定位」按钮跳转而来） ----------
   * dsl 就绪后读取 focus 参数：命中节点 → dispatch datasail:focus-node（FlowCanvas
   * focusNodeById 选中+居中+闪烁），并 toast 短暂提示；未命中 → toast 降级（不白屏）。
   * 处理完清掉 URL 参数（replace 不留历史），刷新不再重复触发。
   * dispatch 延迟 300ms：dsl → FlowCanvas 挂载有异步时序（lazy/Suspense + 节点渲染），
   * 延迟到画布就绪再派发，避免事件无人监听而丢失。 */
  useEffect(() => {
    const focusId = searchParams.get('focus')
    if (!focusId || !dsl) return
    const node = dsl.nodes?.find((n) => n.id === focusId)
    // dispatch 延迟 300ms：等画布就绪再派发；清 URL 必须在 timeout 回调里做——
    // 若同步清，searchParams 变化会触发本 effect 重跑 → cleanup clearTimeout 取消 dispatch。
    const t = window.setTimeout(() => {
      if (node) {
        window.dispatchEvent(new CustomEvent('datasail:focus-node', { detail: { id: focusId } }))
        const raw = searchParams.get('run_id')
        if (raw && /^[1-9]\d*$/.test(raw) && Number.isSafeInteger(Number(raw))) {
          setHistorical({ runId: Number(raw), nodeId: focusId })
        } else {
          toast.success(`已定位节点「${node.label || focusId}」`)
        }
      } else {
        toast.info(`画布中不存在节点「${focusId}」，已忽略定位`)
      }
      // 处理完清掉 URL 参数（replace 不留历史记录），刷新不再重复触发
      const next = new URLSearchParams(searchParams)
      next.delete('focus')
      next.delete('run_id')
      setSearchParams(next, { replace: true })
    }, 300)
    return () => window.clearTimeout(t)
  }, [dsl, searchParams, setSearchParams])

  /* ---------- Run58-B：URL ?testcases=1 —— 运行详情「打开用例集」跳转而来（与
   * Run56-E ?focus= 同款跨页约定）：自动打开测试用例对话框；处理完清参（replace
   * 不留历史），刷新不重复触发。无需等 dsl——对话框按 flowId 自己拉取。 */
  useEffect(() => {
    if (searchParams.get('testcases') !== '1') return
    setTestcasesOpen(true)
    const next = new URLSearchParams(searchParams)
    next.delete('testcases')
    setSearchParams(next, { replace: true })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams, setSearchParams])

  // 地址只提出换表请求。等草稿准备好再打开向导，文件与节点都必须经用户确认。
  useEffect(() => {
    if (!dsl || searchParams.get('reuse') !== 'file' || searchParams.get('testcases') === '1') return
    const raw = searchParams.get('asset')
    const source = searchParams.get('source')
    const assetId = raw && /^[1-9]\d*$/.test(raw) && Number.isSafeInteger(Number(raw)) ? Number(raw) : undefined
    const next = new URLSearchParams(searchParams)
    next.delete('reuse')
    next.delete('asset')
    next.delete('source')
    setSearchParams(next, { replace: true })
    if (mode !== 'visual') {
      toast.info('请先将 JSON 应用回画布，再选择「换表复用」。')
      return
    }
    if (raw != null && !assetId) toast.info('文件编号无效，请手动选择表格。')
    const matches = source ? fileNodes.filter(({ config }) => String(config.file_id) === source) : []
    if (source && !matches.length) {
      toast.info('该草稿已不再使用所选文件。请先核对当前节点，再选择换表。')
      return
    }
    setReuseRequest({ assetId, sourceId: matches[0]?.config.file_id })
  }, [dsl, mode, searchParams, setSearchParams, fileNodes])

  /* P1-1：数据源列表（画布卡片上把「数据源 #5」换成数据源名称） */
  useEffect(() => {
    dataSourceApi
      .list()
      .then((list) => setDatasources((list ?? []).map((ds: any) => ({ id: ds.id, name: ds.name }))))
      .catch(() => setDatasources([]))
  }, [])

  /* AI 是可选项，打开画布时只根据配置决定是否显示入口。 */
  useEffect(() => {
    let alive = true
    aiApi
      .status()
      .then((s) => {
        if (!alive) return
        setAiEnabled(s.enabled)
      })
      .catch(() => {
        if (alive) setAiEnabled(null) // 探测失败：按钮照常显示，点击时由请求给出真实错误
      })
    return () => {
      alive = false
    }
  }, [])

  /* ---------- E4：AI 生成结果上画布 ---------- */

  const applyAiDsl = useCallback(
    (dsl: FlowDSL) => {
      setDsl({ ...applyLayout(dsl), field_notes: {} })
      setLayoutEpoch((e) => e + 1) // 触发画布按实际节点尺寸自愈
      setFocusEpoch((e) => e + 1) // 新内容重新走视口策略
      setMode('visual')
      setAiOpen(false)
      flash(true, 'AI 结果已上画布（记得保存）')
    },
    [flash]
  )

  /** 上画布：当前草稿未保存时先走未保存确认（复用既有确认弹窗模式） */
  const handleAiApply = useCallback(
    (dsl: FlowDSL) => {
      if (dirtyRef.current) {
        setAiDraft(dsl)
        setAiApplyPending(true)
      } else {
        applyAiDsl(dsl)
      }
    },
    [applyAiDsl]
  )

  /* K2：失败节点「AI 分析」入口（FlowNodeCard 回调 → 弹窗展示原因分析 + 修复建议） */
  const handleExplainNode = useCallback((nodeId: string, error: string) => {
    setAiExplain({ nodeId, error })
  }, [])

  const confirmAiApply = () => {
    if (aiDraft) applyAiDsl(aiDraft)
    setAiDraft(null)
    setAiApplyPending(false)
  }

  /* 画布广播的消息条（如模板生成提示） */
  useEffect(() => {
    const onToast = (e: Event) => {
      const detail = (e as CustomEvent).detail as { ok?: boolean; text?: string; type?: string }
      // 形状守卫：新版 toast 事件（{type,text}）由 ToastHost 直接渲染；
      // FEP 只转发画布遗留的 {ok,text} 广播 —— 否则 show→dispatch→listener→flash→show 无限递归（Maximum call stack）
      if (detail && typeof detail.ok === 'boolean' && typeof detail.text === 'string') {
        flash(detail.ok, detail.text)
      }
    }
    window.addEventListener('datasail:toast', onToast)
    return () => window.removeEventListener('datasail:toast', onToast)
  }, [])

  /* ---------- 未保存离开提醒（返回按钮 / 浏览器前进后退 / 关闭窗口） ---------- */

  /** 真正执行离开：清 dirty 标记后跳转（放弃修改与保存成功后共用） */
  const doLeave = (target: string) => {
    dirtyRef.current = false
    savedRef.current = snapshot()
    setLeavePending(null)
    if (target === 'back') navigate('/flows')
    // M7：空画布胶囊行「查看示例」等路径目标（HashRouter 下 navigate 自动处理 # 片段）
    else if (target.startsWith('/')) navigate(target)
    else window.location.hash = target
  }
  // C5 对齐菜单：点击任意处关闭
  useEffect(() => {
    if (!alignOpen) return
    const close = () => setAlignOpen(false)
    window.addEventListener('click', close)
    return () => window.removeEventListener('click', close)
  }, [alignOpen])
  // Run22-C：分布菜单：点击任意处关闭
  useEffect(() => {
    if (!distributeOpen) return
    const close = () => setDistributeOpen(false)
    window.addEventListener('click', close)
    return () => window.removeEventListener('click', close)
  }, [distributeOpen])

  const confirmLeave = () => {
    if (leavePending) doLeave(leavePending.target)
  }

  /** B4：保存并离开——先落库，成功后走离开逻辑；失败则弹窗保持打开 */
  const saveAndLeave = async () => {
    if (!leavePending || leaveSaving) return
    const target = leavePending.target
    setLeaveSaving(true)
    try {
      await save({ silent: true })
      doLeave(target)
    } catch {
      // save() 内部已 flash 失败原因；弹窗保持打开，用户可重试或改选放弃
    } finally {
      setLeaveSaving(false)
    }
  }

  const backToFlows = () => {
    if (dirtyRef.current) setLeavePending({ target: 'back' })
    else navigate('/flows')
  }

  /* ---------- Run38-E：存为模板（当前画布 DSL 快照 → 我的模板库） ----------
   * 只读当前 state（name/description/dsl/fieldNotes），不触发自动保存/落库；
   * 未保存草稿也可存；流程名空则默认「未命名流程模板」。 */
  const openSaveTemplate = useCallback(() => {
    setTplNameDraft(name)
    setTplDescDraft(description)
    setSaveTplOpen(true)
  }, [name, description])

  const confirmSaveTemplate = useCallback(() => {
    if (!dsl) return
    const tpl: FlowTemplate = {
      key: '', // key 由 saveMyTemplate 内部生成（前缀 + 时间戳，保证唯一）
      name: tplNameDraft.trim() || '未命名流程模板',
      description: tplDescDraft.trim(),
      category: MY_TEMPLATE_CATEGORY,
      demo: false,
      requires: collectRequiresFromDsl(dsl),
      field_notes: { ...fieldNotes },
      dsl: JSON.parse(JSON.stringify(dsl)), // 当前画布 DSL 深拷贝快照
    }
    const r = saveMyTemplate(tpl)
    if (r.ok) {
      toast.success('已保存到我的模板')
      setSaveTplOpen(false)
    } else if (r.reason === 'limit') {
      toast.error(`我的模板已达上限（${MY_TEMPLATE_LIMIT} 个），请先删除不用的模板`)
    } else {
      toast.error('保存失败：浏览器本地存储不可用')
    }
  }, [dsl, tplNameDraft, tplDescDraft, fieldNotes])

  // 浏览器后退/前进（hash 变化）：有未保存内容时先还原并弹确认，不直接离开
  useEffect(() => {
    const onHashChange = () => {
      const current = window.location.hash
      if (dirtyRef.current && current !== lastHashRef.current) {
        // replaceState 还原 URL（不触发 hashchange），等用户确认后再跳转
        lastHashRef.current = current
        history.replaceState(null, '', current)
        setLeavePending({ target: current })
      } else {
        lastHashRef.current = current
      }
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])

  // 关闭窗口 / 刷新（桌面 App 退出）
  useEffect(() => {
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      if (dirtyRef.current) {
        e.preventDefault()
        e.returnValue = ''
      }
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [])

  /* ---------- 保存 / 发布 / 试运行 ---------- */

  const save = useCallback(
    async (opts?: { silent?: boolean; nextDsl?: FlowDSL }) => {
      if (!dsl || versionWriteRef.current) return
      if (!canWrite) throw new Error('当前账号只有此流程的查看权限')
      if (pendingSaves.current) throw new Error('正在保存，请稍后再试')
      pendingSaves.current += 1
      setSaving(true) // M13：请求发出瞬间亮「保存中…」（成功/失败回调后熄灭）
      try {
        const draft = opts?.nextDsl ?? dsl
        const stored = await flowApi.update(flowId, {
          name, description, tags, dsl: { ...draft, field_notes: fieldNotes }, expected_revision: revision.current,
        })
        revision.current = stored.draft_revision
        setConflict(false)
        savedRef.current = opts?.nextDsl
          ? JSON.stringify({ name, description, dsl: draft, fieldNotes, tags })
          : snapshot()
        dirtyRef.current = false
        setSaveEpoch((e) => e + 1) // 强制重渲染刷新「未保存」标记
        setLastSavedAt(Date.now()) // T7：刷新「已保存 HH:MM」徽章时间
        if (!opts?.silent) flash(true, '已保存')
      } catch (err: any) {
        // 换表向导会在预览页显示保存错误，保留已选文件与字段映射。
        handleDraftWriteError(err)
        if (!opts?.nextDsl) flash(false, `保存失败：${err.message}`)
        throw err
      } finally {
        pendingSaves.current -= 1
        setSaving(pendingSaves.current > 0)
      }
    },
    [dsl, flowId, name, description, tags, fieldNotes, snapshot, canWrite, handleDraftWriteError]
  )

  /** 运行/发布前自动保存（用户要求：运行前提前保存）——有未保存修改时先落库再执行 */
  const ensureSaved = useCallback(async () => {
    if (dirtyRef.current) {
      await save({ silent: true })
      flash(true, '已自动保存，开始运行')
    }
  }, [save])

  /* ---------- Run31-D：标签 chips 编辑（回车/逗号添加、× 删除、去重/trim/空过滤） ---------- */
  const commitTagInput = useCallback(() => {
    const raw = tagInput
    setTagInput('')
    const parts = raw
      .split(/[,，]/) // 兼容中英文逗号（粘贴 "a,b" 一次加两个）
      .map((s) => s.trim())
      .filter(Boolean)
    if (!parts.length) return
    setTags((prev) => {
      const seen = new Set(prev)
      const next = [...prev]
      for (const p of parts) {
        if (!seen.has(p)) {
          seen.add(p)
          next.push(p)
        }
      }
      return next
    })
  }, [tagInput])

  const removeTag = useCallback((t: string) => {
    setTags((prev) => prev.filter((x) => x !== t))
  }, [])

  /* ---------- F3：编辑防抖自动保存（dirty 后 9s 不动自动落库；静默成功，失败 toast + 保持 dirty） ---------- */
  const AUTO_SAVE_DELAY = 9000
  /** 自动保存失败后的重试间隔（失败时 dirty 保持，定时重试直至成功或用户手动保存） */
  const AUTO_SAVE_RETRY_DELAY = 10000
  const autoSaveTimerRef = useRef<number | null>(null)
  /** 自动保存请求进行中：慢网络期间不重复触发（避免 PATCH/PUT 堆积） */
  const autoSaveBusyRef = useRef(false)

  /** 取消未触发的自动保存定时器（保存成功 / 组件卸载时由 effect 清理调用） */
  const clearAutoSaveTimer = useCallback(() => {
    if (autoSaveTimerRef.current !== null) {
      window.clearTimeout(autoSaveTimerRef.current)
      autoSaveTimerRef.current = null
    }
  }, [])

  /** F3：静默落库当前草稿。失败由 save() toast 报错且不吞（dirty 保持，稍后自动重试） */
  const autoSave = useCallback(async () => {
    if (autoSaveBusyRef.current) return
    autoSaveBusyRef.current = true
    try {
      await save({ silent: true })
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 403)) return
      // save() 已 flash「保存失败」；dirty 保持。若当前没有别的定时器在排（用户编辑会由 effect 重排），
      // 10s 后自动重试，避免失败后改动被静默搁置
      if (dirtyRef.current && autoSaveTimerRef.current === null) {
        autoSaveTimerRef.current = window.setTimeout(() => {
          autoSaveTimerRef.current = null
          void autoSave()
        }, AUTO_SAVE_RETRY_DELAY)
      }
    } finally {
      autoSaveBusyRef.current = false
    }
  }, [save])

  // F3：dirty 期间每次内容变化都重置 9s 定时器（停止编辑后才真正落库，中文输入法 composition 天然不打断）；
  // 手动/自动保存成功后 dirty=false → key 置空 → 清理未触发的定时器；组件卸载同理，不会在离开后落库
  // 比较期间固定已保存草稿。取消或失败后关闭版本历史，原本的未保存改动会继续自动保存。
  const autoSaveKey = canWrite && !conflict && dirty && !versionsOpen && !reuseRequest ? snapshot() : ''
  useEffect(() => {
    if (!autoSaveKey) return
    clearAutoSaveTimer()
    const fire = () => {
      autoSaveTimerRef.current = null
      if (!dirtyRef.current) return // 定时器等待期间已被手动保存清掉，无需再存
      if (autoSaveBusyRef.current) {
        // 上一轮仍在飞行（慢网络 + 期间继续编辑）：1s 后重试，不丢最新改动
        autoSaveTimerRef.current = window.setTimeout(fire, 1000)
        return
      }
      void autoSave()
    }
    autoSaveTimerRef.current = window.setTimeout(fire, AUTO_SAVE_DELAY)
    return clearAutoSaveTimer
  }, [autoSaveKey, autoSave, clearAutoSaveTimer])

  /* H1：向全局 ⌘K 命令面板注册当前流程上下文（节点搜索数据源；卸载/换流程即注销，
     clearFlowContext 按 flowId 校验避免快速切换时误清新流程注册） */
  useEffect(() => {
    if (!dsl || !flowId) return
    registerFlowContext({
      flowId,
      name,
      nodes: dsl.nodes.map((n) => ({ id: n.id, label: n.label ?? '', type: n.type })),
    })
    return () => clearFlowContext(flowId)
  }, [dsl, flowId, name])

  /* Ctrl/Cmd+S 保存（Shift 留给「发布 Ctrl/Cmd+Shift+S」，见下方快捷键组）；
     F2：节点搜索浮层开启期间让位（Ctrl+F 内不触发保存）；
     H1：⌘K 命令面板开启期间同样让位（面板输入框内 Ctrl+S 不触发保存） */
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (nodeSearchActive.current || commandPaletteActive.current || resultFullscreenActive.current) return
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's' && !e.shiftKey) {
        e.preventDefault()
        if (!versionsOpen && canWrite && !pendingSaves.current) void save().catch(() => {})
      }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [save, versionsOpen, canWrite])

  /* Run25-B：全屏模式 Esc 退出。让位约定与既有快捷键一致——节点搜索/命令面板开启时先关浮层（再按一次才退出）；
     Run27-D：结果全屏浮层开启时由浮层自身处理 Esc，此处同样让位；
     输入框/内容可编辑区域（如分组命名）内不劫持，避免打断正在进行的输入 */
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || !fullscreen) return
      if (nodeSearchActive.current || commandPaletteActive.current || resultFullscreenActive.current) return
      const t = e.target as HTMLElement | null
      const tag = t?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || t?.isContentEditable) return
      setFullscreen(false)
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [fullscreen])

  const doPublish = async () => {
    setPublishing(true)
    try {
      // 运行前自动保存（用户要求：运行前提前保存）
      await ensureSaved()
      const r = await flowApi.publish(flowId, publishNote.trim() || undefined, revision.current)
      setVersion(r.version)
      setPublishInfo(r)
      const vs = await flowApi.versions(flowId)
      setVersions(vs ?? [])
      flash(true, `已发布 ${r.version}（不影响旧版本 URL）`)
      // N5：发布后检查是否有定时任务仍绑定旧版本 → 提示可到定时任务页更新
      try {
        const scheds = await scheduleApi.list()
        const stale = scheds.filter((s) => s.flow_id === flowId && s.version !== r.version).length
        if (stale > 0) toast.info(`仍有 ${stale} 个定时任务使用旧版本，可到定时任务页更新`)
      } catch {
        // 提示非关键，失败静默
      }
    } catch (err: any) {
      handleDraftWriteError(err)
      flash(false, `发布失败：${err.message}`)
    } finally {
      setPublishing(false)
    }
  }

  /** Run27-E：开放端口下架/恢复。下架 = 触发路径 409 急停（数据源故障/参数错误/临时维护）；
     恢复 = 原 URL（各历史版本）立即可用，无需重新发布。仅影响开放端口，调度/Webhook 照常。 */
  const setOpenPort = async (disabled: boolean) => {
    setOpenToggling(true)
    try {
      const flow = disabled ? await flowApi.openDisable(flowId) : await flowApi.openEnable(flowId)
      setOpenDisabled(!!flow.open_disabled)
      flash(true, disabled ? '开放端口已下架：外部调用将返回 409' : '开放端口已恢复：原调用地址立即可用')
    } catch (err: any) {
      flash(false, `${disabled ? '下架' : '恢复'}失败：${err.message}`)
    } finally {
      setOpenToggling(false)
      setOpenDisableConfirm(false)
    }
  }

  /** B1 体检：有错误 → 弹「体检结果」面板并中断；仅警告 → toast 提示不阻断；无问题 → 直接放行 */
  const checkOrProceed = (action: 'run' | 'publish', proceed: () => void) => {
    if (!dsl || versionsOpen || versionWriteRef.current) return
    const issues = checkFlowHealth(dsl, new Set(datasources.map((ds) => ds.id)))
    const errors = issues.filter((i) => i.severity === 'error')
    if (errors.length) {
      setHealthIssues(issues)
      setHealthAction(action)
      return
    }
    const warns = issues.length - errors.length
    if (warns > 0) {
      toast.info(`体检：${warns} 个警告（不影响${action === 'publish' ? '发布' : '试运行'}）`)
    }
    proceed()
  }

  /** F1：顶部工具栏「体检」——手动体检；无问题显示「未发现问题 ✓」 */
  const openHealthPanel = () => {
    if (!dsl) return
    const issues = checkFlowHealth(dsl, new Set(datasources.map((ds) => ds.id)))
    if (issues.length) {
      setHealthIssues(issues)
      setHealthAction(null) // 手动模式：仅查看/定位，无待放行动作
    } else {
      setHealthPass(true)
    }
  }

  const closeHealthPanel = () => {
    setHealthIssues(null)
    setHealthAction(null)
  }

  /** Run42-C：发布前先弹确认框（版本说明可选）；体检有错误仍先拦截 */
  const publish = () => {
    if (!canWrite || conflict || publishing || versionWriteRef.current) return
    checkOrProceed('publish', () => setPublishConfirm(true))
  }

  /** 体检面板「忽略并继续」：按用户意图强制放行 */
  const continueHealthCheck = () => {
    const action = healthAction
    setHealthIssues(null)
    setHealthAction(null)
    if (action === 'run') doRunDebug()
    else if (action === 'publish') setPublishConfirm(true)
  }

  /* ---------- 版本历史 ---------- */

  const openVersions = () => {
    if (pendingSaves.current || runningRef.current || publishing || versionWriteRef.current) {
      toast.info('请等保存、试运行或发布完成后再打开版本历史')
      return
    }
    clearAutoSaveTimer()
    setVersionsOpen(true)
  }

  const draftWarning = versionsOpen && (dirty || (mode === 'json' && jsonText !== JSON.stringify(dsl, null, 2)))
    ? '版本对比只读取已保存草稿。恢复或回滚会替换未保存的流程改动和未应用的 JSON。'
    : undefined

  const beginVersionWrite = () => {
    if (!canWrite) throw new Error('当前账号只有此流程的查看权限')
    if (pendingSaves.current || runningRef.current || publishing || versionWriteRef.current) {
      throw new Error('当前有操作正在进行，请稍后重试')
    }
    clearAutoSaveTimer()
    versionWriteRef.current = true
    setVersionWriting(true)
  }

  const endVersionWrite = () => {
    versionWriteRef.current = false
    setVersionWriting(false)
  }

  const prepareVersion = (raw: FlowDSL) => {
    if (!Array.isArray(raw?.nodes) || !Array.isArray(raw?.edges)) throw new Error('历史版本的流程定义不完整')
    const layoutApplied = needsLayout(raw)
    const d = layoutApplied ? applyLayout(raw) : raw
    return { dsl: { ...d, field_notes: d.field_notes ?? {} }, layoutApplied }
  }

  // 只在服务器确认写入后切换画布。旧版缺少字段字典时，不能把当前草稿的备注混入历史版本。
  const applyVersion = (prepared: ReturnType<typeof prepareVersion>, saved = true) => {
    const d = prepared.dsl
    const notes = d.field_notes
    savedRef.current = saved ? JSON.stringify({ name, description, dsl: d, fieldNotes: notes, tags }) : ''
    dirtyRef.current = !saved
    if (saved) setLastSavedAt(Date.now())
    setFieldNotes(notes)
    setDsl(d)
    setMode('visual')
    setJsonText('')
    setJsonError('')
    setPublishInfo(null)
    setDebug(null)
    setParamErrors([])
    if (prepared.layoutApplied) setLayoutEpoch((e) => e + 1)
    setFocusEpoch((e) => e + 1)
    setVersionsOpen(false)
  }

  const restoreDraft = async (v: string) => {
    beginVersionWrite()
    try {
      const prepared = prepareVersion(await flowApi.versionDsl(flowId, v))
      const flow = await flowApi.update(flowId, { name, description, tags, dsl: prepared.dsl, expected_revision: revision.current })
      revision.current = flow.draft_revision
      setConflict(false)
      applyVersion(prepared)
      setVersion(flow.current_version)
      flash(true, `已将 ${v} 恢复到草稿，未发布新版本`)
    } catch (err) {
      handleDraftWriteError(err)
      throw err
    } finally {
      endVersionWrite()
    }
  }

  /** 回滚同时替换当前草稿并生成新的已发布版本。 */
  const doRollback = async () => {
    const v = rollbackConfirm
    setRollbackConfirm(null)
    if (!v) return
    try {
      beginVersionWrite()
    } catch (err: any) {
      flash(false, err.message)
      return
    }
    try {
      const r = await flowApi.rollback(flowId, v, rollbackNote.trim() || undefined, revision.current)
      revision.current = r.draft_revision
      setConflict(false)
      const prepared = prepareVersion(r.dsl)
      setVersion(r.version)
      void flowApi.versions(flowId).then((vs) => setVersions(vs ?? [])).catch(() => {
        toast.error('版本列表未能刷新，重新打开流程即可查看')
      })
      if (prepared.layoutApplied || dirty) {
        // 回滚接口已发布原始历史版本。后续只保存编辑器补齐的布局及本地流程元数据。
        try {
          const stored = await flowApi.update(flowId, { name, description, tags, dsl: prepared.dsl, expected_revision: revision.current })
          revision.current = stored.draft_revision
        } catch (err: any) {
          handleDraftWriteError(err)
          applyVersion(prepared, false)
          flash(false, `已发布 ${r.version}，但草稿的布局或基本信息尚未保存：${err.message}`)
          return
        }
      }
      applyVersion(prepared)
      flash(true, `已恢复 ${v} 的内容，并发布为 ${r.version}。`)
    } catch (err: any) {
      handleDraftWriteError(err)
      flash(false, `回滚失败：${err.message}`)
    } finally {
      endVersionWrite()
    }
  }

  const openRuns = async () => {
    setRunsOpen(true)
    setRuns(null)
    setRunsError('')
    try {
      const data = await runsApi.list({ flowId, limit: 50 })
      setRuns(data.items ?? [])
    } catch (err: any) {
      setRunsError(err.message || '加载失败')
    }
  }

  /** Run 13：打开单次运行详情（拉取完整入参/出参/节点耗时） */
  const openRunDetail = async (r: FlowRun) => {
    setRunDetailLoading(true)
    setRunDetailError('')
    setRunDetail(r) // 先显示列表里的摘要，再补充详情
    try {
      const full = await runsApi.get(r.id)
      setRunDetail(full)
    } catch (err: any) {
      setRunDetailError(err.message || '加载失败')
      flash(false, `加载运行详情失败：${err.message}`)
    } finally {
      setRunDetailLoading(false)
    }
  }

  /** 与上一次运行对比（D2）：runs 按 id 倒序，找当前行之后最近一条有结果快照的记录 */
  const openDiff = async (run: FlowRun) => {
    const prev = runs?.find((r) => r.id < run.id && r.has_snapshot)
    if (!prev) {
      flash(false, '没有更早的、带有结果快照的运行可对比')
      return
    }
    setDiffFor(run)
    setDiff(null)
    setDiffError('')
    setDiffLoading(true)
    try {
      const d = await runsApi.diff(run.id, prev.id)
      setDiff(d)
    } catch (err: any) {
      setDiffError(err.message || '对比失败')
    } finally {
      setDiffLoading(false)
    }
  }

  /** C7：override 供「预设一键回填后立即运行」使用——直接以预设参数运行，不依赖尚未生效的 setState */
  const doRunDebug = async (override?: Record<string, any>) => {
    if (!dsl) return
    let params: Record<string, any>
    if (override !== undefined) {
      params = override
    } else if (startParams.length) {
      params = debugParams
    } else {
      const err = validateDebugJson(debugJson)
      if (err) {
        flash(false, `试运行参数 JSON 格式错误：${err}`)
        return
      }
      params = JSON.parse(debugJson || '{}')
    }
    const errors = startParams.filter((p) => p.required && (params[p.name] === undefined || params[p.name] === null || params[p.name] === ''))
    setParamErrors(errors.map((p) => p.name))
    if (errors.length) {
      // P2：参数栏折叠时自动展开，让用户看到缺了什么；A4：聚焦第一个错误字段
      setParamsOpen(true)
      flash(false, `缺少必填参数：${errors.map((p) => p.name).join('、')}`)
      requestAnimationFrame(() => {
        const el = document.querySelector<HTMLInputElement>('[data-invalid="true"]')
        el?.focus()
      })
      return
    }
    if (startParams.length && !paramsOpen) {
      setParamsOpen(true)
      flash(false, '请先填写试运行参数，再点「试运行」')
      return
    }
    setRunning(true)
    runningRef.current = true
    /* Run33-E：运行前订阅 SSE 节点级进度——run.started 学习本次 run_id（时间戳门控
     * 忽略旧 run 重放），之后 node 事件即时上色 + 当前节点呼吸高亮。
     * SSE 未连上/无事件（快速流程）时自动降级为整体运行态（遮罩 + 进度条），不阻塞。 */
    const sseOpenedAt = Date.now()
    let myRunId: number | null = null
    sseStopRef.current?.()
    sseStopRef.current = connectSse((e) => {
      if (!runningRef.current) return
      const d = (e.data ?? {}) as { run_id?: number; flow_id?: number; node_id?: string; status?: string }
      if (d.flow_id !== flowId) return
      if (e.type === 'run.started') {
        if (Number.isNaN(Date.parse(e.created_at)) || Date.parse(e.created_at) < sseOpenedAt - 2000) return
        myRunId = d.run_id ?? null
        setLiveNodeStatus({})
        setLiveCurrentNode(null)
        return
      }
      if (myRunId === null || d.run_id !== myRunId) return
      if (e.type === 'run.node_started') {
        setLiveCurrentNode(d.node_id ?? null)
      } else if (e.type === 'run.node_done' && d.node_id) {
        setLiveCurrentNode((cur) => (cur === d.node_id ? null : cur))
        if (d.status === 'ok' || d.status === 'error' || d.status === 'skipped') {
          setLiveNodeStatus((prev) => ({ ...prev, [d.node_id as string]: d.status as 'ok' | 'error' | 'skipped' }))
        }
      }
    })
    try {
      // 运行前自动保存（用户要求：运行前提前保存）——试运行跑的是落库后的 DSL
      await ensureSaved()
      const r = await flowApi.debugRun(flowId, params, revision.current)
      // K2：执行失败不再抛 400——200 返回 error 原文 + 节点级状态；仍 toast 失败
      //（保留既有「试运行失败」反馈），同时把 debug 上画布：失败节点着色 + 「AI 分析」入口
      if (r?.error) flash(false, `试运行失败：${r.error}`)
      setDebug({ ...r, graph: dsl })
      setResultsFolded(false)
      if (searchParams.get('from') === 'import') dismissImportOrigin()
    } catch (err: any) {
      if (err instanceof ApiError && err.status === 412) setConflict(true)
      flash(false, `试运行失败：${err.message}`)
    } finally {
      runningRef.current = false
      setRunning(false)
      sseStopRef.current?.()
      sseStopRef.current = null
      // 运行结束：清空实时进度，结果回填着色（node_status）接管
      setLiveNodeStatus({})
      setLiveCurrentNode(null)
    }
  }

  const runDebug = (override?: Record<string, any>) => checkOrProceed('run', () => doRunDebug(override))

  /* 快捷键：Ctrl/Cmd+Enter 试运行、Ctrl/Cmd+Shift+S 发布、Ctrl/Cmd+Shift+L 自动整理（输入框内不劫持）
     runDebug/publish 每次渲染都是新函数，用 ref 持有最新版，避免 effect 反复重挂 */
  const runDebugRef = useRef(runDebug)
  runDebugRef.current = runDebug
  const publishRef = useRef(publish)
  publishRef.current = publish
  /* H1：⌘K 命令面板「发布当前流程」动作（publish 经 ref 取最新版，避免 effect 反复重挂） */
  useEffect(() => {
    const onPublish = () => publishRef.current()
    window.addEventListener('datasail:publish', onPublish)
    return () => window.removeEventListener('datasail:publish', onPublish)
  }, [])
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // F2：节点搜索浮层开启期间其他快捷键让位；H1：⌘K 命令面板开启期间同样让位；
      // Run27-D：结果全屏浮层开启期间同样让位（浮层内 Esc/加载更多自管）
      if (nodeSearchActive.current || commandPaletteActive.current || resultFullscreenActive.current) return
      const t = e.target as HTMLElement | null
      const tag = t?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || t?.isContentEditable) return
      const mod = e.metaKey || e.ctrlKey
      if (!mod) return
      const k = e.key.toLowerCase()
      if (k === 'enter') {
        e.preventDefault()
        runDebugRef.current()
      } else if (k === 's' && e.shiftKey) {
        e.preventDefault()
        publishRef.current()
      } else if (k === 'l' && e.shiftKey) {
        e.preventDefault()
        window.dispatchEvent(new Event('datasail:auto-layout'))
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  /* ---------- JSON 双轨（专业模式） ---------- */

  const switchMode = (m: EditorMode) => {
    if (m === 'json' && dsl) {
      setJsonText(JSON.stringify(dsl, null, 2))
      setJsonError('')
    }
    setMode(m)
  }

  const applyJson = () => {
    try {
      const parsed = JSON.parse(jsonText)
      if (!Array.isArray(parsed.nodes) || !Array.isArray(parsed.edges)) {
        setJsonError('DSL 必须是 { nodes: [...], edges: [...] } 结构')
        return
      }
      // 字段字典跟随 JSON 顶层键（可选）
      const notes = parsed.field_notes ?? {}
      setFieldNotes(notes)
      setDsl({ ...applyLayout(parsed), field_notes: notes }) // 自动布局：防止节点叠放
      setLayoutEpoch((e) => e + 1) // 触发画布按实际节点尺寸自愈
      setFocusEpoch((e) => e + 1) // P0-3：新内容重新走视口策略
      setMode('visual')
      flash(true, 'JSON 已应用并自动整理布局（记得保存）')
    } catch (err: any) {
      setJsonError(`JSON 格式错误：${err.message}`)
    }
  }

  const formatJson = () => {
    try {
      setJsonText(JSON.stringify(JSON.parse(jsonText), null, 2))
      setJsonError('')
    } catch {
      /* 不打断输入 */
    }
  }

  /* C5：JSON 编辑器实时校验（CodeMirror 输入经 onChange 回传，逻辑与旧 textarea 一致） */
  const handleJsonChange = (text: string) => {
    setJsonText(text)
    try {
      JSON.parse(text)
      setJsonError('')
    } catch (err: any) {
      setJsonError(`JSON 格式错误：${err.message}`)
    }
  }

  /* ---------- Run 10：画布联动（字段字典合并 / 功能区事件） ---------- */

  // 画布 emit 的 DSL 不含 field_notes（rfToDsl 只序列化 nodes/edges），这里补回去
  const handleCanvasChange = useCallback((d: FlowDSL) => {
    setDsl({ ...d, field_notes: fieldNotesRef.current })
  }, [])

  /* ---------- 空画布模板（问题7：一键生成骨架 + C3：场景模板库） ---------- */
  const onTemplateRef = useRef<(e: Event) => void>(() => {})
  const [pickerOpen, setPickerOpen] = useState(false)
  const dslHolderRef = useRef<FlowDSL | null>(null)
  dslHolderRef.current = dsl
  useEffect(() => {
    onTemplateRef.current = (e: Event) => {
      const key = (e as CustomEvent).detail as string
      const tpl = getTemplate(key)
      if (!tpl || !dslHolderRef.current) return
      // P1-4：画布非空时忽略模板应用（防双击按钮/重复事件把已有内容冲掉）
      const current = dslHolderRef.current
      if (!current || current.nodes.length > 0) {
        flash(false, `画布已有 ${current?.nodes.length ?? 0} 个节点，请先清空再应用模板`)
        return
      }
      applyTemplateToCanvas(tpl, null)
    }
  }, [])

  /** 把模板应用到画布：深拷贝 + 绑定数据源 + 合并字段字典 + 自动布局 */
  const applyTemplateToCanvas = (tpl: TemplatePick['tpl'], dsId: number | null) => {
    const next = bindTemplateDatasource(tpl, dsId)
    next.field_notes = { ...fieldNotesRef.current, ...tpl.field_notes }
    setDsl(applyLayout(next))
    setLayoutEpoch((e) => e + 1)
    // P1-4：模板生成后视口 fitView（FlowCanvas 侧监听 datasail:fit-view 延时执行，等节点渲染完成）
    window.dispatchEvent(new Event('datasail:fit-view'))
    flash(true, `已应用模板「${tpl.name}」，调整后记得保存`)
  }

  // 事件监听只注册一次，处理器走 ref（拿到最新 dsl）
  useEffect(() => {
    const fn = (e: Event) => onTemplateRef.current(e)
    const openPicker = () => setPickerOpen(true)
    // M7：空画布胶囊行事件——导入 .flow.json（复用功能区导入 handler）/ 查看示例（文档深链）
    const importFlow = () => importFileRef.current?.click()
    const openExamples = () => {
      if (dirtyRef.current) setLeavePending({ target: '/docs#sec-benchmark' })
      else navigate('/docs#sec-benchmark')
    }
    window.addEventListener('datasail:apply-template', fn)
    window.addEventListener('datasail:open-template-picker', openPicker)
    window.addEventListener('datasail:import-flow', importFlow)
    window.addEventListener('datasail:open-examples', openExamples)
    return () => {
      window.removeEventListener('datasail:apply-template', fn)
      window.removeEventListener('datasail:open-template-picker', openPicker)
      window.removeEventListener('datasail:import-flow', importFlow)
      window.removeEventListener('datasail:open-examples', openExamples)
    }
  }, [])

  // 撤销/重做可用性 + 节点库/属性面板/小地图开关状态（画布通过事件上报）
  useEffect(() => {
    const onHistory = (e: Event) => {
      const detail = (e as CustomEvent).detail as { canUndo: boolean; canRedo: boolean }
      setCanUndo(detail.canUndo)
      setCanRedo(detail.canRedo)
    }
    const onUiState = (e: Event) => {
      const detail = (e as CustomEvent).detail as { paletteOpen: boolean; panelOpen: boolean; minimapOn: boolean; runResultOn: boolean; branchLabelsOn: boolean }
      setUiState(detail)
    }
    window.addEventListener('datasail:history', onHistory)
    window.addEventListener('datasail:ui-state', onUiState)
    return () => {
      window.removeEventListener('datasail:history', onHistory)
      window.removeEventListener('datasail:ui-state', onUiState)
    }
  }, [])

  const canvasCmd = useCallback((name: string) => () => window.dispatchEvent(new Event(`datasail:${name}`)), [])

  /* 文件类操作：另存为副本 / 导出（后端打包）/ 导入 / 分享 / 归档 / 删除 */
  /** Run49-C：另存为副本先弹携带项选择框（测试用例/Webhook/定时任务，默认不勾选） */
  const duplicateFlow = async () => {
    setDupOpts({ include_testcases: false, include_webhook: false, include_schedules: false })
    setDupOpen(true)
  }

  const doDuplicate = async () => {
    setDupOpen(false)
    try {
      const copy = await flowApi.duplicate(flowId, dupOpts)
      const carried = [dupOpts.include_testcases && '测试用例', dupOpts.include_webhook && 'Webhook', dupOpts.include_schedules && '定时任务'].filter(Boolean)
      flash(true, `已创建副本（${carried.length ? `携带 ${carried.join('、')}` : '未携带配套资产'}），正在打开…`)
      navigate(`/flows/${copy.id}`)
    } catch (err: any) {
      flash(false, `复制失败：${err.message}`)
    }
  }

  /** Run57-A：导出完整流程包（.flow.json）——先弹「包含配套资产」勾选（默认携带，
   *  与复制语义一致；token/签名 secret 不随包，导入时重新生成） */
  const exportFlow = () => {
    setExportIncludeAssets(true)
    setExportOpen(true)
  }

  const doExportFlow = async () => {
    setExportOpen(false)
    try {
      await ensureSaved() // 先把未保存的修改落库，导出的才是最新内容
      await flowApi.download(flowId, name, exportIncludeAssets)
      flash(
        true,
        exportIncludeAssets
          ? '已导出 .flow.json（含字段字典/备注/版本说明 + 测试用例/Webhook/调度）'
          : '已导出 .flow.json（含字段字典/备注/版本说明）',
      )
    } catch (err: any) {
      flash(false, `导出失败：${err.message}`)
    }
  }

  /** M3：导出图片（SVG + PNG）——纯前端读取当前画布 DSL 序列化，不改画布、不请求后端 */
  const [exportImgConfirm, setExportImgConfirm] = useState(false)
  const doExportImage = async () => {
    if (!dsl || dsl.nodes.length === 0) return
    const safeName = (name || '流程').replace(/[\\/:*?"<>|]/g, '_')
    try {
      const r = await exportFlowImage(dsl, { title: name || '未命名流程', version, filename: `${safeName}_流程图` })
      if (!r.svg) {
        flash(false, '画布为空，无法导出图片')
      } else if (r.png) {
        flash(true, `已导出 ${safeName}_流程图.svg + .png（${dsl.nodes.length} 个节点）`)
      } else {
        flash(true, `已导出 ${safeName}_流程图.svg（PNG 转换失败，已降级为仅 SVG）`)
      }
    } catch (err: any) {
      flash(false, `导出图片失败：${err.message}`)
    }
  }
  const exportImage = () => {
    if (!dsl || dsl.nodes.length === 0) return
    if (dsl.nodes.length > EXPORT_NODE_WARN) {
      setExportImgConfirm(true) // 节点过多：提示仍允许
      return
    }
    void doExportImage()
  }

  /** 导入流程包：创建新流程后跳转过去（warnings 在跳转前提示）；Run57-A：toast 汇总已恢复配套资产 */
  const importFlowFile = async (file: File) => {
    try {
      const r = await flowApi.import(file)
      const warns = r.warnings?.length ? `，${r.warnings.length} 项需注意（${r.warnings[0].message}）` : ''
      const a = r.assets as { testcases?: number; webhook?: boolean; schedules?: number } | undefined
      const parts: string[] = []
      if (a && (a.testcases || a.webhook || a.schedules)) {
        if (a.testcases) parts.push(`${a.testcases} 条用例`)
        if (a.webhook) parts.push('1 条 Webhook')
        if (a.schedules) parts.push(`${a.schedules} 条调度`)
      }
      const assetsTxt = parts.length ? `，已恢复 ${parts.join(' / ')}` : ''
      flash(true, `导入成功：${r.flow.name}${assetsTxt}${warns}`)
      setTimeout(() => navigate(`/flows/${r.flow.id}`), 1200)
    } catch (err: any) {
      flash(false, `导入失败：${err.message}`)
    } finally {
      if (importFileRef.current) importFileRef.current.value = ''
    }
  }

  const doConfirmAction = async () => {
    const action = confirmAction
    setConfirmAction(null)
    if (!action) return
    try {
      if (action === 'archive') {
        await flowApi.patch(flowId, { archived: true })
        flash(true, '已归档')
      } else {
        await flowApi.remove(flowId)
        // C7：流程删除后其参数预设 localStorage 条目立即清理，不留垃圾
        try {
          localStorage.removeItem(presetStorageKey(flowId))
        } catch {
          /* 忽略清理失败 */
        }
        flash(true, '已删除')
      }
      navigate('/flows')
    } catch (err: any) {
      flash(false, `${action === 'archive' ? '归档' : '删除'}失败：${err.message}`)
    }
  }

  /* 备注弹窗（问题7：点击展开多行编辑） */
  const [noteDraft, setNoteDraft] = useState('')
  const openNote = () => {
    setNoteDraft(description)
    setNoteOpen(true)
  }
  const saveNote = () => {
    setDescription(noteDraft)
    setNoteOpen(false)
  }

  /* 字段字典弹窗（问题9：字段名 → 中文名/业务备注） */
  const [notesDraft, setNotesDraft] = useState<Record<string, string>>({})
  const openFieldNotes = () => {
    setNotesDraft({ ...fieldNotes })
    setFieldNotesOpen(true)
  }
  const saveFieldNotes = () => {
    const cleaned: Record<string, string> = {}
    for (const [k, v] of Object.entries(notesDraft)) {
      const key = k.trim()
      if (key) cleaned[key] = v.trim()
    }
    setFieldNotes(cleaned)
    setFieldNotesOpen(false)
    flash(true, '字段字典已更新（记得保存）')
  }

  /* Run 13：字段字典自动提取——从 SQL/表达式/输出字段正则扫描，补全缺失条目 */
  const extractFieldsAuto = async () => {
    try {
      const r = await flowApi.extractFields(flowId)
      const existing = new Set(Object.keys(notesDraft).map((k) => k.trim()).filter(Boolean))
      const missing = r.fields.filter((f) => !existing.has(f.name))
      if (!missing.length) {
        flash(true, '没有新的可提取字段（都已登记）')
        return
      }
      const next = { ...notesDraft }
      for (const f of missing) next[f.name] = ''
      setNotesDraft(next)
      flash(true, `已提取 ${missing.length} 个字段，补充中文名后保存`)
    } catch (err: any) {
      flash(false, `提取失败：${err.message}`)
    }
  }

  /* 开始节点声明的参数 → 试运行表单 */
  const startParams = useMemo<StartParam[]>(() => {
    const start = dsl?.nodes.find((n) => n.type === 'start')
    return start?.config?.params ?? []
  }, [dsl])

  useEffect(() => {
    if (!startParams.length) return
    setParamsOpen(true) // P2：声明了参数 → 参数栏默认展开
    setDebugParams((prev) => {
      const next: Record<string, any> = { ...prev }
      for (const p of startParams) {
        if (next[p.name] === undefined && p.default !== null && p.default !== undefined) {
          next[p.name] = p.default
        }
      }
      return next
    })
  }, [startParams])

  /* B2：试运行参数栏「去开始节点添加参数」——定位 start 节点并展开属性面板；无 start 节点时提示先添加 */
  const hasStartNode = useMemo(() => !!dsl?.nodes.find((n) => n.type === 'start'), [dsl])
  const goToStartNode = () => {
    const start = dsl?.nodes.find((n) => n.type === 'start')
    if (!start) {
      flash(false, '画布中还没有「开始」节点，请先从节点库添加')
      if (!uiState.paletteOpen) canvasCmd('toggle-palette')()
      return
    }
    window.dispatchEvent(new CustomEvent('datasail:focus-node', { detail: start.id }))
  }

  /* ---------- C7：试运行参数预设（localStorage，key 按 flow_id 隔离；全部容错 try/catch） ---------- */
  useEffect(() => {
    try {
      const raw = localStorage.getItem(presetStorageKey(flowId))
      const list: ParamsPreset[] = raw ? JSON.parse(raw) : []
      // 结构容错：损坏/非数组数据一律按空处理，不抛错
      setPresets(Array.isArray(list) ? list.filter((p) => p && typeof p.name === 'string') : [])
    } catch {
      setPresets([])
    }
  }, [flowId])

  const persistPresets = (next: ParamsPreset[]) => {
    setPresets(next)
    try {
      localStorage.setItem(presetStorageKey(flowId), JSON.stringify(next))
    } catch {
      // 存储不可用（隐私模式/配额满）时仅内存生效，不打断交互
    }
  }

  /** 当前参数对象（声明参数 → debugParams；否则 → debugJson 解析） */
  const currentParamsObject = () =>
    startParams.length
      ? debugParams
      : (() => {
          try {
            return JSON.parse(debugJson || '{}')
          } catch {
            return {}
          }
        })()

  /** 默认命名「预设 N」：从 1 起找第一个未占用的编号 */
  const nextDefaultPresetName = () => {
    const names = new Set(presets.map((p) => p.name))
    let n = 1
    while (names.has(`预设 ${n}`)) n++
    return `预设 ${n}`
  }

  const openPresetSave = () => {
    setPresetNameDraft(nextDefaultPresetName())
    setPresetSaveOpen(true)
  }

  /** 落盘一个预设（同名覆盖时由调用方先确认） */
  const commitPreset = (name: string) => {
    const params = currentParamsObject()
    const json = startParams.length ? '' : debugJson
    persistPresets([...presets.filter((p) => p.name !== name), { name, params, json, updated_at: Date.now() }])
    flash(true, `已保存预设「${name}」`)
  }

  /** 保存弹窗确认：重名 → 弹覆盖确认；否则直接落盘 */
  const trySavePreset = () => {
    const name = presetNameDraft.trim() || nextDefaultPresetName()
    if (presets.some((p) => p.name === name)) {
      setPresetSaveOpen(false)
      setPresetOverwriteName(name)
      return
    }
    commitPreset(name)
    setPresetSaveOpen(false)
  }

  /** 预设下拉选择：一键回填参数并自动运行 */
  const applyPreset = (name: string) => {
    const p = presets.find((x) => x.name === name)
    if (!p) return
    setParamsOpen(true)
    if (startParams.length) {
      setDebugParams({ ...(p.params ?? {}) })
    } else {
      setDebugJson(p.json && p.json.trim() ? p.json : JSON.stringify(p.params ?? {}, null, 2))
    }
    flash(true, `已填入预设「${name}」，开始运行`)
    // 直接传参运行，避免 setState 未生效读到旧值
    runDebug(p.params ?? {})
  }

  const hasDsl = dsl !== null
  const openReuse = (nodeId?: string, focusCell?: SourceCell) => {
    if (mode !== 'visual') {
      toast.info('请先将 JSON 应用回画布，再选择「换表复用」。')
      return
    }
    if (versionsOpen || versionWriting || publishing || running) {
      toast.info('请先结束版本操作或试运行，再换表。')
      return
    }
    setInspectId(null)
    setHistorical(null)
    setReuseRequest({ nodeId, focusCell })
  }

  const review: IssueReview = {
    current: dsl,
    changed: conflict,
    onOpen: cell => openReuse(cell.source_node_id, cell),
  }
  const debugReview = { ...review, changed: conflict || debugChanged }
  const selectDebugNode = (id: string) => {
    if (!dsl?.nodes.some(n => n.id === id)) {
      toast.error('当前草稿已没有这个节点，仍可查看上次运行的结果。')
    } else if (mode === 'json') {
      toast.info('请先切回可视化编辑，再定位到画布。')
    } else {
      window.dispatchEvent(new CustomEvent('datasail:select-node', { detail: { id } }))
    }
  }

  const applyReplacement = async (node: FlowNode, config: ImportConfig) => {
    if (!canWrite) throw new Error('当前账号只有此流程的查看权限')
    if (!dsl || !dsl.nodes.includes(node) || mode !== 'visual') {
      throw new Error('草稿已改变，请返回画布重新选择要换表的节点。')
    }
    if (pendingSaves.current || runningRef.current || publishing || versionsOpen || versionWriteRef.current) {
      throw new Error('请等保存、试运行或版本操作结束，再应用新表。')
    }
    // 只替换一个节点的文件与映射。连线、分组、锁定状态及其他配置保持原样。
    const next = {
      ...dsl, field_notes: fieldNotes,
      nodes: dsl.nodes.map(n => n.id === node.id ? { ...n, config: { ...n.config, ...config } } : n),
    }
    await save({ silent: true, nextDsl: next })
    setDsl(next)
    setRibbonTab('run')
    toast.success(reuseRequest?.focusCell ? '已将修正保存到草稿，已发布版本不变。' : '新表已保存到草稿，已发布版本不变。请试运行查看结果。')
  }
  const historicalDialog = historical && !reuseRequest && dsl && (
    <HistoricalIssueDialog key={`${historical.runId}-${historical.nodeId}`} {...historical} flowId={flowId}
      review={review} onClose={() => setHistorical(null)} />
  )
  const reuseDialog = reuseRequest && dsl && (
    <ReuseFileDialog files={reuseRequest.sourceId
      ? fileNodes.filter(({ config }) => config.file_id === reuseRequest.sourceId)
      : fileNodes} request={reuseRequest}
      readOnly={!canWrite} onApply={applyReplacement} onClose={() => setReuseRequest(null)} />
  )
  const reuseTool = (
    <RibbonTool icon={RIBBON_ICONS.reuse} label="换表复用" hint="保留后续处理步骤"
      disabled={running || publishing || versionWriting} onClick={() => openReuse()} />
  )

  /* 手机只开放换表向导与受限手动预览，画布仍然只读。 */
  if (isMobile) {
    return (
      <>
      <MobileFlowViewer
        flowId={flowId}
        revision={revision.current}
        name={name}
        version={version}
        dsl={dsl}
        loading={!dsl && !loadError}
        error={dsl ? '' : loadError}
        onRetry={load}
        onReuse={fileNodes.length ? () => openReuse() : undefined}
        review={review}
        draftPending={dirty || saving}
      />
      {reuseDialog}
      {historicalDialog}
      </>
    )
  }

  return (
    // 问题1：页面不再随侧栏高度滚动——编辑器内部各面板自己滚动，画布高度决定视口
    // Run25-B：全屏编辑时整页浮层盖住应用顶栏（fixed inset-0 z-50），退出后恢复常规文档流布局
    <div
      className={`${fullscreen ? 'fixed inset-0 z-50 ' : ''}flex h-full flex-col overflow-hidden bg-[var(--bg0)]`}
    >
      {reuseDialog}
      {historicalDialog}
      {/* 标题栏（问题10：沉浸式编辑——不再有跳转用的顶部 TAB，只保留返回/名称/版本）——Run25-B：全屏时隐藏 */}
      {!fullscreen && (
      <div className="ds-panel-head flex h-11 shrink-0 items-center gap-2 overflow-x-auto whitespace-nowrap border-b border-transparent bg-[var(--bg1)] px-3">
        <button onClick={backToFlows} className="btn btn-ghost -ml-1 shrink-0 px-2" title="返回流程列表">
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
            <path d="M10 3L5 8l5 5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          返回
        </button>
        <input
          className="w-56 min-w-28 rounded-md border border-transparent bg-transparent px-2 py-1 text-[14px] font-semibold text-[var(--text)] transition-colors hover:border-[var(--border)] focus:border-[var(--accent)] focus:outline-none"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="流程名称"
          readOnly={!canWrite}
          title="点击修改流程名称"
        />
        {/* 版本标签：自然迭代（v1 → v2 …），再次发布即迭代新版本 */}
        {version ? (
          <div className="flex items-center gap-1.5">
            <span className="badge badge-green" title="画布编辑的是草稿。发布后生成新版本，旧版本的调用地址保留。">
              最新发布 · {version}
            </span>
            {versions.length > 0 && (
              <button
                onClick={openVersions}
                className="flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--bg2)] px-2.5 py-1 text-xs text-[var(--text-2)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text)]"
                title="对比版本、恢复到草稿或回滚并发布"
              >
                <svg width="11" height="11" viewBox="0 0 16 16" fill="none">
                  <path
                    d="M8 3.5V8l3 1.8M8 14A6 6 0 108 2a6 6 0 000 12z"
                    stroke="currentColor"
                    strokeWidth="1.4"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
                版本历史 ({versions.length})
              </button>
            )}
            {/* 复制调用地址：独立按钮，复制当前版本开放 API 地址（桌面端用运行时 API base，Web 用同源） */}
            <button
              onClick={() => {
                navigator.clipboard?.writeText(openApiUrl(flowId, version))
                flash(true, `已复制 ${version} 调用地址（POST /api/open/${flowId}/${version}）`)
              }}
              className="shrink-0 rounded-md border border-[var(--border)] bg-[var(--bg2)] px-2 py-1 text-xs text-[var(--text)] transition-colors hover:border-[var(--accent)]/50 hover:text-[var(--text-info)]"
              title="复制当前版本开放 API 调用地址"
            >
              复制调用地址
            </button>
          </div>
        ) : (
          <span className="badge" title="尚未发布；发布后生成开放 API 端口">
            草稿
          </span>
        )}
        {conflict ? (
          <a className="badge badge-yellow" href={`#/flows/${flowId}`} rel="noopener noreferrer" target="_blank"
            title="在新标签页打开最新草稿，当前修改尚未保存">草稿已变更 · 查看最新 ↗</a>
        ) : !canWrite ? (
          <span className="badge">只读</span>
        ) : saving ? (
          <span
            className="ml-1 inline-flex items-center gap-1.5 rounded-md border border-[#71717a]/40 bg-[#71717a]/15 px-2 py-0.5 text-xs font-medium text-[#a1a1aa]"
            title="正在保存修改…"
          >
            <i className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#a1a1aa]" />
            草稿保存中…
          </span>
        ) : dirty ? (
          <span className="ml-1 inline-flex items-center gap-1.5 rounded-md border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-2 py-0.5 text-xs font-medium text-[var(--text-warn)]" title="有未保存的修改">
            <i className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--warn)]" />
            草稿未保存
          </span>
        ) : lastSavedAt ? (
          <span
            className="ml-1 inline-flex items-center gap-1.5 rounded-md border border-[var(--ok)]/30 bg-[var(--ok)]/10 px-2 py-0.5 text-xs font-medium text-[var(--text-ok)]"
            title="草稿已保存。发布后才会生成新版本。"
          >
            <i className="ds-pulse-dot !h-1.5 !w-1.5" />
            草稿已保存{' '}
            {new Date(lastSavedAt).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })}
          </span>
        ) : null}
        {/* P2：备注并入标题栏（悬停看全文，点击弹出多行编辑），不再占一整行 */}
        <button
          onClick={openNote}
          className={`relative flex h-6 items-center gap-1 rounded-md border px-2 text-xs transition-colors ${
            description
              ? 'border-[var(--accent)]/30 bg-[var(--accent)]/10 text-[var(--text-info)] hover:bg-[var(--accent)]/20'
              : 'border-[var(--border)] bg-transparent text-[var(--text-3)] hover:bg-[var(--bg2)] hover:text-[var(--text)]'
          }`}
          title={description ? `备注：${description}` : '添加流程备注（数据口径、上游依赖、注意事项…）'}
        >
          <svg width="10" height="10" viewBox="0 0 16 16" fill="none">
            <path d="M2 12L6 3l4 9M3.4 9.4h5.2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          备注
        </button>
        {/* 功能区标签（问题12：Office/WPS 风格分类工具） */}
        <div className="ml-auto flex h-full shrink-0 items-end gap-0.5">
          {(RIB_TABS as { key: RibbonTab; label: string }[]).map((t) => (
            <button
              key={t.key}
              onClick={() => setRibbonTab(t.key)}
              aria-pressed={ribbonTab === t.key}
              data-testid={`ribbon-tab-${t.key}`}
              className={`relative flex h-full items-center rounded-t-[10px] px-3 text-[12px] font-medium transition-all duration-150 motion-reduce:transition-none ${
                ribbonTab === t.key
                  ? 'bg-[var(--accent-soft)] text-[var(--text-info)] after:absolute after:inset-x-1.5 after:bottom-0 after:h-[2px] after:rounded-full after:bg-[var(--accent)]'
                  : 'text-[var(--text-3)] hover:bg-[rgba(255,255,255,0.03)] hover:text-[var(--text)]'
              }`}
            >
              {t.label}
            </button>
          ))}
          {/* H4：快捷键速查入口（? 键 / Ctrl+/ 同入口；仅在画布模式可用时显示，避免死按钮） */}
          {hasDsl && mode === 'visual' && (
            <button
              onClick={() => window.dispatchEvent(new Event('datasail:shortcuts-toggle'))}
              className="mb-1 flex h-6 items-center gap-1 rounded-md border border-[var(--border)] bg-transparent px-2 text-xs text-[var(--text-3)] transition-colors hover:bg-[var(--bg2)] hover:text-[var(--text)]"
              title="快捷键 (?)"
              aria-label="快捷键速查"
            >
              <svg width="10" height="10" viewBox="0 0 16 16" fill="none">
                <circle cx="8" cy="8" r="6.5" stroke="currentColor" strokeWidth="1.4" />
                <path d="M6.2 6a1.9 1.9 0 113.4 1.3c-.7.7-1.6 1-1.6 2.2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                <path d="M8 12.3h.01" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
              </svg>
              快捷键
            </button>
          )}
        </div>
      </div>
      )}

      {/* 功能区工具组（随标签切换，Office 风格分组）——Run25-B：全屏时隐藏 */}
      {hasDsl && !fullscreen && (
        <div className="glass flex h-12 shrink-0 items-center gap-2 overflow-x-auto border-b border-[var(--border)] border-x-0 border-t-0 px-3 shadow-[0_1px_0_rgba(255,255,255,0.03)_inset]">
          {ribbonTab === 'file' && (
            <>
              <RibbonGroup>
                <RibbonTool icon={RIBBON_ICONS.save} label="保存" hint="Ctrl/Cmd+S" primary disabled={!canWrite || saving} onClick={() => { void save().catch(() => {}) }} testid="ribbon-save" />
                <RibbonTool icon={RIBBON_ICONS.copy} label="另存为副本" onClick={duplicateFlow} />
                <RibbonTool icon={RIBBON_ICONS.export} label="导出" hint=".flow.json" onClick={exportFlow} testid="ribbon-export" />
                <RibbonTool
                  icon={RIBBON_ICONS.image}
                  label="导出图片"
                  hint="SVG/PNG"
                  onClick={exportImage}
                  disabled={!dsl || dsl.nodes.length === 0}
                />
                <RibbonTool icon={RIBBON_ICONS.import} label="导入" onClick={() => importFileRef.current?.click()} testid="ribbon-import" />
                <RibbonTool
                  icon={RIBBON_ICONS.template}
                  label="存为模板"
                  title="把当前流程保存为我的模板"
                  testid="ribbon-save-template"
                  onClick={openSaveTemplate}
                />
              </RibbonGroup>
              <RibbonGroup>
                <RibbonTool icon={RIBBON_ICONS.share} label="分享链接管理" onClick={() => setShareOpen(true)} />
                <RibbonTool icon={RIBBON_ICONS.archive} label="归档" onClick={() => setConfirmAction('archive')} />
                <RibbonTool icon={RIBBON_ICONS.trash} label="删除" danger onClick={() => setConfirmAction('delete')} />
              </RibbonGroup>
              {/* Run31-D：流程标签编辑——chips 输入（回车/逗号添加、× 删除、去重/trim/空过滤），随保存落库 */}
              <RibbonGroup>
                <div className="flex items-center gap-1.5" data-testid="editor-tags">
                  <span className="flex items-center gap-1 text-xs text-[var(--text-3)]" title="流程标签：主题归类（报表/订单/日志…），列表顶部可按标签筛选">
                    <svg width="11" height="11" viewBox="0 0 16 16" fill="none">
                      <path d="M2 2h5l7 7-5 5-7-7V2z M6 5h.01" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                    </svg>
                    标签
                  </span>
                  <div className="flex max-w-80 items-center gap-1 overflow-x-auto py-1">
                    {tags.map((t) => (
                      <span
                        key={t}
                        data-testid={`editor-tag-${t}`}
                        className="flex shrink-0 items-center gap-0.5 rounded-full border border-[var(--border)] bg-[var(--bg2)] py-px pl-2 pr-0.5 text-xs text-[var(--text-2)]"
                      >
                        {t}
                        <button
                          type="button"
                          onClick={() => removeTag(t)}
                          aria-label={`删除标签 ${t}`}
                          title="删除标签"
                          className="rounded-full p-0.5 leading-none text-[var(--text-3)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--danger)]"
                        >
                          <svg width="8" height="8" viewBox="0 0 9 9" fill="none">
                            <path d="M2 2L7 7M7 2L2 7" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                          </svg>
                        </button>
                      </span>
                    ))}
                    <input
                      value={tagInput}
                      onChange={(e) => setTagInput(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ',') {
                          e.preventDefault()
                          commitTagInput()
                        } else if (e.key === 'Backspace' && !tagInput && tags.length) {
                          removeTag(tags[tags.length - 1])
                        }
                      }}
                      onBlur={commitTagInput}
                      placeholder={tags.length ? '' : '回车/逗号添加'}
                      title="输入标签后回车或逗号添加；× 删除；重复/空白自动忽略"
                      data-testid="editor-tag-input"
                      className="h-5 w-24 shrink-0 rounded-full border border-dashed border-[var(--border)] bg-transparent px-2 text-xs text-[var(--text)] placeholder:text-[var(--text-3)] focus:border-[var(--accent)] focus:outline-none"
                    />
                  </div>
                </div>
              </RibbonGroup>
            </>
          )}
          {ribbonTab === 'edit' && (
            <>
              <RibbonGroup>
                <RibbonTool icon={RIBBON_ICONS.undo} label="撤销" hint="Ctrl+Z" disabled={!canUndo} onClick={canvasCmd('undo')} />
                <RibbonTool icon={RIBBON_ICONS.redo} label="重做" hint="Ctrl+Shift+Z" disabled={!canRedo} onClick={canvasCmd('redo')} />
              </RibbonGroup>
              <RibbonGroup>
                <RibbonTool icon={RIBBON_ICONS.layout} label="自动整理" hint="Ctrl/⌘+Shift+L" onClick={canvasCmd('auto-layout')} />
                <RibbonTool icon={RIBBON_ICONS.delete} label="删除选中" hint="Delete" onClick={canvasCmd('delete-selected')} />
              </RibbonGroup>
              {/* C5：分组 + 批量操作 */}
              <RibbonGroup>
                <RibbonTool icon={RIBBON_ICONS.group} label="创建分组" onClick={canvasCmd('create-group')} />
                <span className="relative" onClick={(e) => e.stopPropagation()}>
                  <RibbonTool icon={RIBBON_ICONS.align} label="对齐" onClick={() => setAlignOpen((v) => !v)} />
                  {alignOpen && (
                    <div className="absolute left-0 top-full z-50 mt-1 w-36 overflow-hidden rounded-lg border border-[var(--border)] bg-[var(--bg2)] py-1 shadow-xl">
                      {ALIGN_ITEMS.map((a) => (
                        <button
                          key={a.key}
                          className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-[var(--text)] hover:bg-[var(--bg3)]"
                          onClick={() => {
                            setAlignOpen(false)
                            window.dispatchEvent(new CustomEvent('datasail:align', { detail: a.key }))
                          }}
                        >
                          <svg width="11" height="11" viewBox="0 0 16 16" fill="none">
                            <path d={a.icon} stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                          </svg>
                          {a.label}
                        </button>
                      ))}
                    </div>
                  )}
                </span>
                {/* Run22-C：分布下拉（水平/垂直等距分布；与对齐共用事件总线，作用于整个选区） */}
                <span className="relative" onClick={(e) => e.stopPropagation()}>
                  <RibbonTool icon={RIBBON_ICONS.distribute} label="分布" onClick={() => setDistributeOpen((v) => !v)} />
                  {distributeOpen && (
                    <div className="absolute left-0 top-full z-50 mt-1 w-40 overflow-hidden rounded-lg border border-[var(--border)] bg-[var(--bg2)] py-1 shadow-xl">
                      {DISTRIBUTE_ITEMS.map((d) => (
                        <button
                          key={d.key}
                          data-testid={`ribbon-distribute-${d.key}`}
                          className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-[var(--text)] hover:bg-[var(--bg3)]"
                          onClick={() => {
                            setDistributeOpen(false)
                            window.dispatchEvent(new CustomEvent('datasail:distribute', { detail: d.key }))
                          }}
                        >
                          <svg width="11" height="11" viewBox="0 0 16 16" fill="none">
                            <path d={d.icon} stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                          </svg>
                          {d.label}
                        </button>
                      ))}
                    </div>
                  )}
                </span>
                <RibbonTool icon={RIBBON_ICONS.sublayout} label="组内整理" onClick={canvasCmd('layout-selection')} />
              </RibbonGroup>
              {/* E4：AI 辅助生成（旗舰体验：中文描述 → 可运行流程）；未配置 Key 时隐藏 */}
              {aiEnabled !== false && (
                <RibbonGroup>
                  <RibbonTool
                    icon={RIBBON_ICONS.sparkles}
                    label="AI 生成"
                    hint="自然语言描述需求"
                    primary
                    onClick={() => setAiOpen(true)}
                  />
                </RibbonGroup>
              )}
            </>
          )}
          {ribbonTab === 'run' && (
            <>
              <RibbonGroup>
                <RibbonTool icon={RIBBON_ICONS.play} label={running ? '运行中…' : '试运行'} hint="Ctrl/⌘+Enter" disabled={running} primary onClick={() => runDebug()} testid="run-debug" />
                {debug && resultsFolded && (
                  <RibbonTool icon={RIBBON_ICONS.eye} label={debugChanged ? '上次结果' : '查看结果'} onClick={() => setResultsFolded(false)} />
                )}
                {fileNodes.length > 0 && reuseTool}
                <RibbonTool icon={RIBBON_ICONS.publish} label={publishing ? '发布中…' : '发布'} hint="Ctrl/⌘+Shift+S" disabled={publishing || !canWrite || conflict} onClick={publish} testid="publish" />
                {/* F1：手动体检入口（试运行/发布前也会自动体检） */}
                <RibbonTool icon={RIBBON_ICONS.health} label="体检" hint="发布前检查：孤立节点/缺配置/未连线/引用失效" onClick={openHealthPanel} />
              </RibbonGroup>
              <RibbonGroup>
                {/* P2：试运行参数栏折叠开关（默认声明了参数才展开） */}
                <RibbonTool
                  icon={RIBBON_ICONS.sliders}
                  label="试运行参数"
                  active={paramsOpen}
                  onClick={() => setParamsOpen((v) => !v)}
                />
                <RibbonTool icon={RIBBON_ICONS.runs} label="调用记录" onClick={openRuns} />
                <RibbonTool icon={RIBBON_ICONS.clock} label="定时任务" onClick={() => navigate('/schedules')} />
              </RibbonGroup>
              <RibbonGroup>
                {/* Run 13：测试用例集（一键回归）；Run45-C：导出/导入 JSON */}
                <RibbonTool icon={RIBBON_ICONS.vial} label="测试用例" testid="ribbon-testcases" onClick={() => setTestcasesOpen(true)} />
                {/* Run 13：Webhook 触发 */}
                <RibbonTool icon={RIBBON_ICONS.webhook} label="Webhook" testid="ribbon-webhook" onClick={() => setWebhookOpen(true)} />
              </RibbonGroup>
            </>
          )}
          {ribbonTab === 'view' && (
            <>
              <RibbonGroup>
                <Segmented<EditorMode>
                  value={mode}
                  onChange={switchMode}
                  options={[
                    { value: 'visual', label: '可视化' },
                    { value: 'json', label: 'JSON' },
                  ]}
                />
              </RibbonGroup>
              <RibbonGroup>
                <RibbonTool icon={RIBBON_ICONS.palette} label={`节点库 ${uiState.paletteOpen ? '开' : '关'}`} onClick={canvasCmd('toggle-palette')} />
                <RibbonTool icon={RIBBON_ICONS.panel} label={`属性 ${uiState.panelOpen ? '开' : '关'}`} onClick={canvasCmd('toggle-panel')} />
                <RibbonTool icon={RIBBON_ICONS.minimap} label={`小地图 ${uiState.minimapOn ? '开' : '关'}`} onClick={canvasCmd('toggle-minimap')} />
                {/* 用户反馈：试运行结果画布叠加（节点着色/连线动画/悬浮预览/节点图表）可开关——关掉后画布回到纯编辑态，右侧结果面板不受影响 */}
                <RibbonTool icon={RIBBON_ICONS.eye} label={`试运行结果 ${uiState.runResultOn ? '开' : '关'}`} onClick={canvasCmd('toggle-run-result')} />
                {/* Run25-A：分支「是/否」连线标签全局开关（视图层隐藏，condition 数据不受影响） */}
                <RibbonTool icon={RIBBON_ICONS.tag} label={`分支标签 ${uiState.branchLabelsOn ? '开' : '关'}`} onClick={canvasCmd('toggle-branch-labels')} />
              </RibbonGroup>
              {/* Run25-B：全屏编辑（大画布沉浸——隐藏标题栏/功能区/节点库/属性面板，Esc 或悬浮按钮退出） */}
              <RibbonGroup>
                <RibbonTool
                  icon={RIBBON_ICONS.fullscreen}
                  label="全屏编辑"
                  hint="Esc 退出"
                  testid="ribbon-fullscreen"
                  onClick={() => setFullscreen(true)}
                />
              </RibbonGroup>
            </>
          )}
          {ribbonTab === 'data' && (
            <>
              <RibbonGroup>
                {reuseTool}
                <RibbonTool icon={RIBBON_ICONS.book} label="字段字典" hint={`${Object.keys(fieldNotes).length} 条`} onClick={openFieldNotes} />
                <RibbonTool icon={RIBBON_ICONS.db} label="数据源管理" onClick={() => navigate('/datasources')} />
              </RibbonGroup>
            </>
          )}
        </div>
      )}

      {/* 导入文件选择（隐藏 input；M7：提升到功能区之外常驻挂载，空画布「导入 .flow.json」胶囊与
          功能区「导入」按钮共用同一 ref——ribbonTab 非 file 时也必须可点） */}
      <input
        ref={importFileRef}
        type="file"
        accept=".json,application/json"
        className="hidden"
        data-testid="ribbon-import-input"
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) importFlowFile(f)
        }}
      />

      {/* P2：备注已并入标题栏（图标按钮 + 悬停全文 + 点击弹窗），不再单独占行 */}

      {/* 试运行参数栏（P2：可折叠，声明了参数时默认展开；「参数」按钮可开关）——Run25-B：全屏时隐藏（参数值保留） */}
      {/* T7：展开/收起用 grid-rows 0fr→1fr 过渡（200ms；prefers-reduced-motion 下直接瞬切） */}
      {hasDsl && mode === 'visual' && !fullscreen && (
        <div
          className={`grid transition-[grid-template-rows] duration-200 ease-[var(--ease)] motion-reduce:transition-none ${
            paramsOpen ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]'
          }`}
        >
          <div className="min-h-0 overflow-hidden">
            <div className="mx-4 my-2 flex flex-wrap items-center gap-2 rounded-[14px] border border-[var(--border)] bg-[var(--bg1)] px-4 py-2 shadow-[var(--shadow-low)]">
              {/* 运行参数与选中节点的配置独立。 */}
              <span className="text-[13px] font-medium text-(--text-2)">{startParams.length ? '试运行参数' : '参数 JSON'}</span>
              {startParams.length > 0 ? (
                <>
                  {startParams.map((p) => (
                    <DebugParamInput
                      key={p.name}
                      param={p}
                      value={debugParams[p.name]}
                      invalid={paramErrors.includes(p.name)}
                      onChange={(v) => setDebugParams({ ...debugParams, [p.name]: v })}
                    />
                  ))}
                  <div className="ml-auto flex items-center gap-1.5">
                    <PresetControls presets={presets} onApply={applyPreset} onOpenSave={openPresetSave} onOpenManage={() => setPresetManageOpen(true)} />
                  </div>
                </>
              ) : (
                <>
                  {/* B2：裸 JSON 输入框实时校验——合法打绿勾 / 非法红框 + 错误信息 */}
                  <div className="relative">
                    <input
                      className={`input w-72 pr-7 font-mono text-xs ${debugJsonError ? 'input-danger focus:input-danger' : ''}`}
                      placeholder='{"status": "PAID", "page": 1}'
                      value={debugJson}
                      onChange={(e) => {
                        const v = e.target.value
                        setDebugJson(v)
                        setDebugJsonError(validateDebugJson(v))
                      }}
                    />
                    {debugJsonError ? (
                      <span
                        className="absolute right-2 top-1/2 -translate-y-1/2 text-xs text-[var(--danger)]"
                        title={debugJsonError}
                      >
                        ✕
                      </span>
                    ) : debugJson.trim() ? (
                      <span
                        className="absolute right-2 top-1/2 -translate-y-1/2 text-xs text-[var(--ok)]"
                        title="JSON 格式正确"
                      >
                        ✓
                      </span>
                    ) : null}
                  </div>
                  {debugJsonError && (
                    <span className="max-w-[260px] truncate text-xs text-[var(--danger)]" title={debugJsonError}>
                      JSON 错误：{debugJsonError}
                    </span>
                  )}
                  {/* B2：直达「开始」节点声明参数的入口 */}
                  <button
                    onClick={goToStartNode}
                    className="text-xs text-[var(--accent)] transition-colors hover:text-[var(--accent-hover)] hover:underline"
                    title={hasStartNode ? '定位「开始」节点并展开属性面板，声明试运行参数' : '画布中还没有「开始」节点，请先添加'}
                  >
                    声明参数 →
                  </button>
                  <div className="ml-auto flex items-center gap-1.5">
                    <PresetControls presets={presets} onApply={applyPreset} onOpenSave={openPresetSave} onOpenManage={() => setPresetManageOpen(true)} />
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}

      <div className="relative flex min-h-0 flex-1">
        {/* Run25-B：全屏模式悬浮「退出全屏」按钮（Esc 同效；画布左上角，不遮挡节点） */}
        {fullscreen && (
          <button
            data-testid="ds-fullscreen-exit"
            onClick={() => setFullscreen(false)}
            className="ds-pop absolute left-3 top-3 z-30 flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[color-mix(in_srgb,var(--bg-panel)_94%,transparent)] px-3 py-1.5 text-[11px] font-medium text-[var(--text-2)] shadow-[0_10px_32px_rgba(0,0,0,0.5),0_2px_8px_rgba(0,0,0,0.35),inset_0_1px_0_rgba(255,255,255,0.06)] backdrop-blur-xl transition-colors hover:bg-[color-mix(in_srgb,var(--bg-panel)_88%,transparent)] hover:text-[var(--text)]"
            title="退出全屏编辑 (Esc)"
          >
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden>
              <path
                d="M2 6V2h4 M14 6V2h-4 M2 10v4h4 M14 10v4h-4"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinecap="round"
              />
            </svg>
            退出全屏
            <kbd className="rounded border border-[var(--border-strong)] bg-[var(--bg3)] px-1 text-[9px] leading-[14px] text-[var(--text-3)]">
              Esc
            </kbd>
          </button>
        )}
        <div className="min-w-0 flex-1">
          {hasDsl ? (
            mode === 'visual' ? (
              <ReuseFileContext.Provider value={openReuse}>
              <ReactFlowProvider>
                <FlowCanvas
                  dsl={dsl}
                  onChange={handleCanvasChange}
                  onValidationError={(m) => flash(false, m)}
                  layoutEpoch={layoutEpoch}
                  fieldNotes={fieldNotes}
                  onOpenFieldNotes={openFieldNotes}
                  datasources={datasources}
                  flows={flows}
                  flowId={flowId}
                  runResult={debug}
                  resultPanelVisible={!resultsFolded}
                  resultChanged={debugChanged}
                  onInspectNode={debug ? setInspectId : undefined}
                  onRun={running ? undefined : () => runDebug()}
                  nodeLabelById={dsl ? Object.fromEntries(dsl.nodes.map((n) => [n.id, n.label || NODE_META[n.type].label])) : undefined}
                  focusEpoch={focusEpoch}
                  debugOutputs={debug?.node_outputs}
                  onExplainError={aiEnabled !== false ? handleExplainNode : undefined}
                  immersive={fullscreen}
                  runActive={running}
                  liveNodeStatus={liveNodeStatus}
                  liveCurrentNode={liveCurrentNode}
                />
              </ReactFlowProvider>
              </ReuseFileContext.Provider>
            ) : (
              /* JSON 双轨：专业模式直接编辑 DSL */
              <div className="m-3 flex min-h-0 flex-1 flex-col overflow-hidden rounded-[14px] border border-[var(--border)] bg-[var(--bg1)] shadow-[var(--shadow-md)]">
                <div className="flex items-center gap-2 border-b border-[var(--border)] bg-[rgba(255,255,255,0.02)] px-4 py-2">
                  <span className="text-[13px] font-medium text-(--text-2)">流程 DSL（JSON）</span>
                  <div className="ml-auto flex items-center gap-1.5">
                    <button onClick={formatJson} className="btn px-2 py-1 text-[11px]">
                      格式化
                    </button>
                    <button onClick={applyJson} className="btn btn-primary px-2 py-1 text-[11px]">
                      应用并回到画布
                    </button>
                  </div>
                </div>
                {jsonError && (
                  <div className="border-b border-[var(--danger)]/30 bg-[var(--danger)]/10 px-4 py-1 text-xs text-[var(--text-danger)]">{jsonError}</div>
                )}
                <JsonEditor value={jsonText} onChange={handleJsonChange} />
              </div>
            )
          ) : loadError ? (
            <LoadError message={`流程加载失败：${loadError}`} onRetry={load} />
          ) : (
            <CanvasSkeleton />
          )}
        </div>

        {!fullscreen && running && !debug && <DebugPanelSkeleton />}
        {!fullscreen && debug && !resultsFolded && (
          <DebugPanel
            debug={debug}
            onClose={() => setDebug(null)}
            onFold={() => setResultsFolded(true)}
            fieldNotes={fieldNotes}
            dsl={debug.graph}
            review={debugReview}
            onInspect={setInspectId}
            onRerun={running ? undefined : () => runDebug()}
            openDisabled={openDisabled}
            onSelectNode={selectDebugNode}
          />
        )}
        {debug && inspectId && (
          <Suspense fallback={<div className="fixed bottom-6 right-6 z-50 rounded-lg bg-[var(--bg2)] px-4 py-2 text-xs" role="status">正在打开节点对照…</div>}>
            <NodeInspector
              debug={debug}
              dsl={debug.graph}
              review={debugReview}
              nodeId={inspectId}
              onSelectNode={id => { setInspectId(id); selectDebugNode(id) }}
              onClose={() => setInspectId(null)}
            />
          </Suspense>
        )}
      </div>

      {/* 发布信息（A6：展示完整 URL 一个 code 块 + 一键复制，去掉 replace 拆段）——Run25-B：全屏时隐藏（数据保留）
          Run27-E：下架后横幅变灰显示「已下架」+ 恢复开放按钮；仅影响开放端口，调度/Webhook 不受影响 */}
      {!fullscreen && publishInfo && (
        <div className={`border-t border-[var(--border)] px-4 py-2.5 ${openDisabled ? 'bg-[var(--bg0)] opacity-90' : 'bg-[var(--bg1)]'}`}>
          <div className="flex items-center gap-3 text-xs">
            {openDisabled ? (
              <>
                <span className="badge shrink-0" title="开放端口已下架：外部调用将返回 409（409 非 404：端口仍存在，恢复后原地址立即可用）">
                  已下架
                </span>
                <span className="shrink-0 text-[var(--text-2)]">开放接口调用地址（已停用）：</span>
                <code
                  className="min-w-0 flex-1 break-all rounded bg-[var(--bg2)] px-2 py-1 font-mono text-[11px] text-[var(--text-3)]"
                  title={openApiUrl(flowId, publishInfo.version)}
                >
                  {openApiUrl(flowId, publishInfo.version)}
                </code>
                <button
                  onClick={() => {
                    navigator.clipboard?.writeText(openApiUrl(flowId, publishInfo.version))
                    flash(true, '已复制调用地址')
                  }}
                  className="btn shrink-0 px-2 py-1 text-[11px]"
                >
                  复制
                </button>
                <span className="shrink-0 text-[var(--text-3)]">下架期间外部调用返回 409；定时任务 / Webhook / 试运行不受影响</span>
                <button
                  onClick={() => setOpenPort(false)}
                  disabled={openToggling}
                  className="btn btn-primary shrink-0 px-2 py-1 text-[11px]"
                  title="恢复开放：原调用地址（各历史版本）立即可用，无需重新发布"
                >
                  恢复开放
                </button>
                <button onClick={() => setPublishInfo(null)} className="btn btn-ghost ml-auto shrink-0 px-2 text-[11px]">
                  关闭
                </button>
              </>
            ) : (
              <>
                <span className="badge badge-green shrink-0">已发布 {publishInfo.version}</span>
                <span className="shrink-0 text-[var(--text-2)]">开放接口调用地址：</span>
                <code
                  className="min-w-0 flex-1 break-all rounded bg-[var(--bg2)] px-2 py-1 font-mono text-[11px] text-[var(--text-ok)]"
                  title={openApiUrl(flowId, publishInfo.version)}
                >
                  {openApiUrl(flowId, publishInfo.version)}
                </code>
                <button
                  onClick={() => {
                    navigator.clipboard?.writeText(openApiUrl(flowId, publishInfo.version))
                    flash(true, '已复制调用地址')
                  }}
                  className="btn shrink-0 px-2 py-1 text-[11px]"
                >
                  复制
                </button>
                <span className="shrink-0 text-[var(--text-3)]">支持 GET · 分页(?page&page_size) · 大结果用 stream=1（超 1 万行截断，配合 CSV 导出全量） · CSV 导出(Accept: text/csv) · 图表(?format=chart)，详见「文档」</span>
                <button
                  onClick={() => setOpenDisableConfirm(true)}
                  disabled={openToggling}
                  className="btn shrink-0 px-2 py-1 text-[11px]"
                  title="临时停用开放端口：外部调用立即返回 409，不再消耗 Key 额度；可随时「恢复开放」"
                >
                  下架开放端口
                </button>
                <button onClick={() => setPublishInfo(null)} className="btn btn-ghost ml-auto shrink-0 px-2 text-[11px]">
                  关闭
                </button>
              </>
            )}
          </div>
        </div>
      )}

      {/* Run27-E：下架确认（可逆操作——恢复开放后原地址立即可用，无需重新发布） */}
      {openDisableConfirm && (
        <ConfirmDialog
          title="下架开放端口？"
          message={`将临时停用「${name}」的开放端口：所有已发布版本（含 ${publishInfo?.version}）的外部调用立即返回 409，不再消耗 API Key 额度、不写运行历史。定时任务 / Webhook / 试运行不受影响。可随时「恢复开放」，原调用地址立即可用。`}
          confirmText="下架"
          onConfirm={() => setOpenPort(true)}
          onClose={() => setOpenDisableConfirm(false)}
        />
      )}

      {/* Run49-C：另存为副本——携带项选择（测试用例 / Webhook / 定时任务，默认不勾选） */}
      {dupOpen && (
        <Modal title="另存为副本" width={460} onClose={() => setDupOpen(false)}>
          <div className="space-y-2 px-4 py-4">
            <p className="pb-1 text-[12.5px] text-[var(--text-3)]">
              将复制「{name}」为独立草稿（节点 id 全部重生成）。可勾选携带以下配套资产，默认不携带：
            </p>
            {([
              { key: 'include_testcases', label: '复制测试用例', desc: '用例参数与期望输出一并复制（副本未运行过，结果记录重置）' },
              { key: 'include_webhook', label: '复制 Webhook', desc: '触发链接与签名密钥重新生成，旧链接不受影响' },
              { key: 'include_schedules', label: '复制定时任务', desc: '副本为草稿无已发布版本，调度暂不触发；发布后编辑/启用即生效' },
            ] as const).map((opt) => (
              <label
                key={opt.key}
                className="flex cursor-pointer items-start gap-3 rounded-md border border-[var(--border)] bg-[var(--bg2)]/40 p-3 transition-colors hover:border-[var(--primary)]/40 hover:bg-[var(--bg-hover)]"
              >
                <input
                  type="checkbox"
                  checked={dupOpts[opt.key]}
                  onChange={(e) => setDupOpts((p) => ({ ...p, [opt.key]: e.target.checked }))}
                  className="accent-[var(--primary)] mt-0.5"
                />
                <span className="min-w-0">
                  <span className="block text-[13px] font-medium text-[var(--text)]">{opt.label}</span>
                  <span className="block text-[12px] text-[var(--text-3)]">{opt.desc}</span>
                </span>
              </label>
            ))}
          </div>
          <div className="flex justify-end gap-2 border-t border-[var(--border)] px-4 py-3">
            <button className="btn btn-ghost px-3 py-1.5 text-[13px]" onClick={() => setDupOpen(false)}>
              取消
            </button>
            <button className="btn px-3 py-1.5 text-[13px]" onClick={doDuplicate}>
              创建副本
            </button>
          </div>
        </Modal>
      )}

      {/* Run57-A：导出流程包——携带配套资产勾选（默认勾选 = 完整备份；token/签名
          secret 不随包，导入时重新生成，与复制语义一致） */}
      {exportOpen && (
        <Modal title="导出流程包" width={460} onClose={() => setExportOpen(false)}>
          <div className="space-y-2 px-4 py-4">
            <p className="pb-1 text-[12.5px] text-[var(--text-3)]">
              将导出「{name}」为 .flow.json（含 DSL / 字段字典 / 备注 / 版本说明）。可勾选携带以下配套资产，默认携带：
            </p>
            <label className="flex cursor-pointer items-start gap-3 rounded-md border border-[var(--border)] bg-[var(--bg2)]/40 p-3 transition-colors hover:border-[var(--primary)]/40 hover:bg-[var(--bg-hover)]">
              <input
                type="checkbox"
                checked={exportIncludeAssets}
                onChange={(e) => setExportIncludeAssets(e.target.checked)}
                className="accent-[var(--primary)] mt-0.5"
              />
              <span className="min-w-0">
                <span className="block text-[13px] font-medium text-[var(--text)]">包含配套资产（测试用例 / Webhook / 调度）</span>
                <span className="block text-[12px] text-[var(--text-3)]">
                  用例参数与期望、Webhook 配置（触发链接与签名密钥导入时重新生成）、调度配置随包迁移，备份更完整
                </span>
              </span>
            </label>
          </div>
          <div className="flex justify-end gap-2 border-t border-[var(--border)] px-4 py-3">
            <button className="btn btn-ghost px-3 py-1.5 text-[13px]" onClick={() => setExportOpen(false)}>
              取消
            </button>
            <button className="btn px-3 py-1.5 text-[13px]" onClick={doExportFlow} data-testid="export-confirm-btn">
              导出
            </button>
          </div>
        </Modal>
      )}

      {/* B1/F1 体检结果面板：发布/试运行前发现问题时弹出，点击「定位」直达画布节点；手动「体检」也可查看 */}
      {healthIssues && (() => {
        const errs = healthIssues.filter((i) => i.severity === 'error').length
        const warns = healthIssues.length - errs
        return (
          <Modal
            title={`体检结果 · 发现 ${healthIssues.length} 个问题（${errs} 错误 / ${warns} 警告）`}
            width={640}
            onClose={closeHealthPanel}
            footer={
              healthAction ? (
                <>
                  <span className="mr-auto self-center text-[11px] text-[var(--text-3)]">
                    仍有 {errs} 个问题未处理，确定继续{healthAction === 'publish' ? '发布' : '试运行'}？点击「定位」可在画布上直接修改
                  </span>
                  <button
                    onClick={closeHealthPanel}
                    className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] transition-colors hover:bg-[var(--bg3)]"
                  >
                    取消
                  </button>
                  <button
                    onClick={continueHealthCheck}
                    className="rounded-lg bg-[var(--accent)] px-3 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-[var(--accent-active)]"
                  >
                    忽略并继续{healthAction === 'publish' ? '发布' : '试运行'}
                  </button>
                </>
              ) : (
                <>
                  <span className="mr-auto self-center text-[11px] text-[var(--text-3)]">
                    {errs} 个错误会阻断{healthAction === 'publish' ? '发布' : '试运行'}；{warns} 个警告仅提示不影响运行
                  </span>
                  <button
                    onClick={closeHealthPanel}
                    className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] transition-colors hover:bg-[var(--bg3)]"
                  >
                    关闭
                  </button>
                </>
              )
            }
          >
            <div className="mb-2 text-xs text-[var(--text-2)]">
              {healthAction ? `${healthAction === 'publish' ? '发布' : '试运行'}前检查发现以下问题，建议先处理（点击「定位」直达问题节点）：` : '当前画布静态检查发现以下问题（点击「定位」直达问题节点）：'}
            </div>
            <div className="max-h-[46vh] space-y-1.5 overflow-y-auto pr-1">
              {healthIssues.map((issue, i) => {
                const meta = issue.nodeId
                  ? dsl?.nodes.find((n) => n.id === issue.nodeId)
                  : undefined
                const color = meta ? NODE_META[meta.type]?.color : '#6f6f78'
                return (
                  <div key={i} className="flex items-start gap-2 rounded-md border border-[var(--border)] bg-[var(--bg2)] px-3 py-2">
                    <span
                      className={
                        issue.severity === 'error'
                          ? 'mt-[2px] shrink-0 rounded border border-[var(--danger)]/30 bg-[var(--danger)]/10 px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-danger)]'
                          : 'mt-[2px] shrink-0 rounded border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-warn)]'
                      }
                    >
                      {issue.severity === 'error' ? '错误' : '警告'}
                    </span>
                    <span
                      className="mt-[5px] inline-block h-2 w-2 shrink-0 rounded-full"
                      style={{ background: color }}
                      title={meta ? NODE_META[meta.type]?.label : '流程级'}
                    />
                    <span className="min-w-0 flex-1 text-xs leading-relaxed text-[var(--text)]">{issue.message}</span>
                    {issue.nodeId && (
                      <button
                        onClick={() =>
                          window.dispatchEvent(new CustomEvent('datasail:focus-node', { detail: issue.nodeId }))
                        }
                        className="shrink-0 rounded border border-[var(--border)] bg-[var(--bg3)] px-2 py-0.5 text-[11px] text-[var(--text-2)] transition-colors hover:text-[var(--text)]"
                        title={`定位画布节点 ${issue.nodeId}`}
                      >
                        定位
                      </button>
                    )}
                  </div>
                )
              })}
            </div>
          </Modal>
        )
      })()}

      {/* F1：手动体检通过（未发现问题 ✓） */}
      {healthPass && (
        <Modal
          title="体检结果"
          width={420}
          onClose={() => setHealthPass(false)}
          footer={
            <button
              onClick={() => setHealthPass(false)}
              className="rounded-lg bg-[var(--accent)] px-3 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-[var(--accent-active)]"
            >
              确定
            </button>
          }
        >
          <div className="flex items-center gap-3 py-2">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[var(--ok)]/15 text-lg font-bold text-[var(--text-ok)]">
              ✓
            </span>
            <div>
              <div className="text-sm font-medium text-[var(--text)]">未发现问题</div>
              <div className="mt-0.5 text-[11px] text-[var(--text-3)]">当前画布通过体检，可以放心试运行或发布。</div>
            </div>
          </div>
        </Modal>
      )}

      {/* 对比、预览及两种恢复方式共享同一个版本入口 */}
      {versionsOpen && (
        <VersionHistoryModal
          key={flowId}
          flowId={flowId}
          flowName={name}
          versions={versions}
          currentVersion={version}
          openDisabled={openDisabled}
          draftWarning={draftWarning}
          readOnly={!canWrite || conflict}
          writeBlocked={versionWriting ? '正在更新版本，请稍候…' : undefined}
          onRestoreDraft={restoreDraft}
          onClose={() => {
            if (!rollbackConfirm && !versionWriteRef.current) setVersionsOpen(false)
          }}
          onRollback={(v) => setRollbackConfirm(v)}
        />
      )}

      {/* Run42-C：发布确认（版本说明可选，落 FlowVersion.note → 版本历史可读） */}
      {publishConfirm && (
        <ConfirmDialog
          title="发布新版本？"
          message={
            <div className="space-y-2">
              <p>
                发布后可通过新版本地址调用。版本保存流程定义，引用的文件和数据库内容仍会随数据源更新。
              </p>
              <input
                autoFocus
                data-testid="run42c-publish-note"
                className="input w-full"
                placeholder="版本说明（可选），如：新增城市筛选规则"
                maxLength={500}
                value={publishNote}
                onChange={(e) => setPublishNote(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    setPublishConfirm(false)
                    doPublish()
                  }
                }}
              />
            </div>
          }
          confirmText="发布"
          onConfirm={() => {
            setPublishConfirm(false)
            doPublish()
          }}
          onClose={() => {
            setPublishConfirm(false)
            setPublishNote('')
          }}
        />
      )}

      {/* C4：回滚确认（回滚并立即发布；Run42-C 起版本说明可选，缺省服务端自动「回滚至 vX」） */}
      {rollbackConfirm && (
        <ConfirmDialog
          title="回滚并立即发布？"
          message={
            <div className="space-y-2">
              <p>
                将用 {rollbackConfirm} 的流程定义覆盖当前草稿，并立即发布为新版本。尚未发布的流程改动和未应用的 JSON 会被替换。
              </p>
              <p className="text-xs text-[var(--text-3)]">只想先编辑时，请取消并选择「恢复到草稿」。</p>
              <input
                data-testid="run42c-rollback-note"
                className="input w-full"
                placeholder="版本说明（可选），不填默认「回滚至 vX」"
                maxLength={500}
                value={rollbackNote}
                onChange={(e) => setRollbackNote(e.target.value)}
              />
            </div>
          }
          confirmText="回滚并发布"
          onConfirm={() => {
            setRollbackConfirm(null)
            doRollback()
          }}
          onClose={() => {
            setRollbackConfirm(null)
            setRollbackNote('')
          }}
        />
      )}

      {/* 调用记录弹窗 */}
      {runsOpen && (
        <Modal title="调用记录" width={720} onClose={() => setRunsOpen(false)}>
          <div className="space-y-2">
            <p className="text-xs text-[var(--text-3)]">
              最近 50 次：开放端口调用（open）与试运行（debug）都会记录在这里。点击行查看单次详情：脱敏参数与响应预览（敏感键只显示 ******）。
            </p>
            {runsError ? (
              <LoadError compact message={`调用记录加载失败：${runsError}`} onRetry={openRuns} />
            ) : runs === null ? (
              <TableSkeleton rows={5} cols={6} />
            ) : runs.length === 0 ? (
              <div className="py-6 text-center text-xs text-[var(--text-3)]">
                暂无调用记录。发布流程后用 API Key 调用开放端口，或点「试运行」，记录会出现在这里。
              </div>
            ) : (
              <div className="overflow-x-auto rounded-md border border-[var(--border)]">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-[var(--border)] bg-[var(--bg2)] text-[10px] uppercase tracking-wider text-[var(--text-3)]">
                      <th className="px-3 py-2 font-medium">时间</th>
                      <th className="px-3 py-2 font-medium">来源</th>
                      <th className="px-3 py-2 font-medium">版本</th>
                      <th className="px-3 py-2 font-medium">状态</th>
                      <th className="px-3 py-2 font-medium">耗时</th>
                      <th className="px-3 py-2 font-medium">行数</th>
                      <th className="px-3 py-2 font-medium">参数</th>
                      <th className="px-3 py-2 font-medium">错误</th>
                      <th className="px-3 py-2 font-medium">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {runs.map((r) => (
                      <tr
                        key={r.id}
                        className="cursor-pointer border-b border-[var(--border)] transition-colors even:bg-[rgba(255,255,255,0.015)] last:border-0 hover:bg-[var(--bg2)]"
                        onClick={() => openRunDetail(r)}
                        title="点击查看运行详情（入参/出参/节点耗时瀑布）"
                      >
                        <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-[var(--text-2)]">
                          {fmtTime(r.created_at)}
                        </td>
                        <td className="px-3 py-2">
                          <span className={`badge ${r.source === 'debug' ? '' : r.source === 'schedule' ? 'badge-violet' : r.source === 'webhook' ? 'badge-amber' : 'badge-blue'}`}>
                            {r.source === 'debug' ? '试运行' : r.source === 'schedule' ? '定时任务' : r.source === 'webhook' ? 'Webhook' : '开放端口'}
                          </span>
                        </td>
                        <td className="px-3 py-2 font-mono text-[11px] text-[var(--text-2)]">{r.version || '—'}</td>
                        <td className="px-3 py-2">
                          {r.status === 'ok' && <span className="text-[var(--text-ok)]">成功</span>}
                          {r.status === 'error' && <span className="text-[var(--text-danger)]">失败</span>}
                          {r.status === 'rate_limited' && <span className="text-[var(--text-warn)]">限流</span>}
                          {/* L2：运行中 / 已取消状态（区别于失败） */}
                          {r.status === 'running' && <span className="text-[var(--text-info)]">运行中</span>}
                          {r.status === 'cancelled' && <span className="text-[#c4b5fd]">已取消</span>}
                        </td>
                        <td className="px-3 py-2 font-mono text-[11px] text-[var(--text-2)]">{r.duration_ms}ms</td>
                        <td className="px-3 py-2 font-mono text-[11px] text-[var(--text-2)]">{r.row_count}</td>
                        <td className="max-w-[120px] truncate px-3 py-2 font-mono text-[11px] text-[var(--text-2)]" title={r.params_keys.join(', ')}>
                          {r.params_keys.join(', ') || '—'}
                        </td>
                        <td className="max-w-[180px] truncate px-3 py-2 text-[var(--text-danger)]" title={r.error}>
                          {r.error || '—'}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2">
                          {r.has_snapshot ? (
                            <button
                              onClick={() => openDiff(r)}
                              className="btn btn-ghost px-2 py-0.5 text-[11px]"
                              title="与上一次有快照的运行结果对比（新增/删除/修改）"
                            >
                              与上次对比
                            </button>
                          ) : (
                            <span className="text-[10px] text-[var(--text-2)]" title="失败/限流或无结果输出的运行没有结果快照，无法对比">
                              无快照
                            </span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </Modal>
      )}

      {/* 运行结果对比弹窗（D2） */}
      {diffFor && (
        <Modal title={`结果对比 · 运行 #${diffFor.id} 与上一次`} width={960} onClose={() => setDiffFor(null)}>
          <div className="space-y-3">
            {diffError && <div className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--text-danger)]">{diffError}</div>}
            {diffLoading && <div className="py-8 text-center text-xs text-[var(--text-3)]">对比中…</div>}
            {diff && (
              <>
                {/* 顶部汇总：+N / -N / 改 N */}
                <div className="flex flex-wrap items-center gap-2">
                  {diff.summary.full ? (
                    <>
                      <span className="rounded-md bg-[var(--ok)]/15 px-2.5 py-1 font-mono text-[13px] font-bold text-[var(--text-ok)]">
                        +{diff.summary.added}
                      </span>
                      <span className="rounded-md bg-[var(--danger)]/15 px-2.5 py-1 font-mono text-[13px] font-bold text-[var(--text-danger)]">
                        -{diff.summary.removed}
                      </span>
                      <span className="rounded-md bg-[var(--warn)]/15 px-2.5 py-1 font-mono text-[13px] font-bold text-[var(--text-warn)]">
                        改 {diff.summary.modified}
                      </span>
                      <span className="rounded-md bg-[var(--bg2)] px-2.5 py-1 font-mono text-[13px] text-[var(--text-2)]">
                        {diff.summary.unchanged} 行未变
                      </span>
                    </>
                  ) : (
                    <span className="rounded-md bg-[var(--bg2)] px-2.5 py-1 font-mono text-[13px] text-[var(--text-2)]">
                      行数 {diff.summary.old_row_count} → {diff.summary.new_row_count}
                      {diff.summary.col_changed.length > 0 && (
                        <span className="ml-2 text-[var(--text-warn)]">列变化：{diff.summary.col_changed.join('、')}</span>
                      )}
                    </span>
                  )}
                  <span className="text-[11px] text-[var(--text-3)]">
                    运行 #{diff.against_id} → #{diff.run_id}（{diff.summary.old_row_count} 行 → {diff.summary.new_row_count} 行）
                    {diff.summary.full && (
                      <span className="ml-1.5">
                        · {diff.summary.key ? `按主键 ${diff.summary.key} 配对` : '按整行值配对（无唯一键）'}
                      </span>
                    )}
                  </span>
                </div>
                {diff.note && (
                  <div className="rounded-md border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-3 py-2 text-xs text-[var(--text-warn)]">{diff.note}</div>
                )}
                {/* 图例 + 显示选项 */}
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-3 text-[10px] text-[var(--text-3)]">
                    <span className="flex items-center gap-1">
                      <i className="inline-block h-2.5 w-2.5 rounded-[2px] bg-[var(--ok)]/30" />
                      新增
                    </span>
                    <span className="flex items-center gap-1">
                      <i className="inline-block h-2.5 w-2.5 rounded-[2px] bg-[var(--danger)]/30" />
                      删除
                    </span>
                    <span className="flex items-center gap-1">
                      <i className="inline-block h-2.5 w-2.5 rounded-[2px] bg-[var(--warn)]/30" />
                      修改（旧值 → 新值）
                    </span>
                  </div>
                  <label className="flex cursor-pointer items-center gap-2 text-[11px] text-[var(--text-2)]">
                    仅显示变化行
                    <Toggle checked={diffOnlyChanged} onChange={setDiffOnlyChanged} />
                  </label>
                </div>
                {/* 差异表 */}
                {diff.rows.length === 0 && diff.summary.full && (
                  <div className="rounded-md border border-dashed border-[var(--border)] p-6 text-center text-xs text-[var(--text-3)]">
                    两次运行结果完全一致，没有差异行。
                  </div>
                )}
                {diff.summary.columns.length === 0 && diff.summary.full && diff.rows.length === 0 && (
                  <div className="rounded-md border border-dashed border-[var(--border)] p-6 text-center text-xs text-[var(--text-3)]">
                    两次运行结果均为空（0 行），无差异。
                  </div>
                )}
                {diff.summary.columns.length > 0 && (
                  <div className="max-h-[46vh] overflow-auto rounded-md border border-[var(--border)]">
                    <table className="w-full text-left text-xs">
                      <thead className="sticky top-0 z-10">
                        <tr className="border-b border-[var(--border)] bg-[var(--bg2)] text-[10px] uppercase tracking-wider text-[var(--text-3)]">
                          <th className="w-16 px-3 py-2 font-medium">变化</th>
                          {diff.summary.columns.map((c) => (
                            <th key={c} className="whitespace-nowrap px-3 py-2 font-mono font-medium">
                              {c}
                              {diff.summary.col_changed.includes(c) && <span className="ml-1 text-[var(--text-warn)]">*</span>}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {diff.rows
                          .filter((row) => !diffOnlyChanged || row.state !== 'unchanged')
                          .map((row, i) => (
                            <tr
                              key={i}
                              className={`border-b border-[var(--border)] last:border-0 ${
                                row.state === 'added'
                                  ? 'bg-[var(--ok)]/10'
                                  : row.state === 'removed'
                                    ? 'bg-[var(--danger)]/10'
                                    : row.state === 'modified'
                                      ? 'bg-[var(--warn)]/10'
                                      : 'opacity-45'
                              }`}
                            >
                              <td className="px-3 py-1.5">
                                <span
                                  className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                                    row.state === 'added'
                                      ? 'bg-[var(--ok)]/20 text-[var(--text-ok)]'
                                      : row.state === 'removed'
                                        ? 'bg-[var(--danger)]/20 text-[var(--text-danger)]'
                                        : row.state === 'modified'
                                          ? 'bg-[var(--warn)]/20 text-[var(--text-warn)]'
                                          : 'bg-[var(--bg2)] text-[var(--text-3)]'
                                  }`}
                                >
                                  {row.state === 'added' ? '新增' : row.state === 'removed' ? '删除' : row.state === 'modified' ? '修改' : '未变'}
                                </span>
                              </td>
                              {diff.summary.columns.map((c) => (
                                <td key={c} className="max-w-[240px] truncate px-3 py-1.5 font-mono text-[11px]" title={cellTitle(row, c)}>
                                  {row.state === 'modified' ? (
                                    <>
                                      <span className="text-[var(--text-danger)] line-through">{fmtCell(row.old?.[c])}</span>
                                      <span className="mx-1 text-[var(--text-2)]">→</span>
                                      <span className="text-[var(--text-warn)]">{fmtCell(row.new?.[c])}</span>
                                    </>
                                  ) : row.state === 'removed' ? (
                                    <span className="text-[var(--text-danger)]/90">{fmtCell(row.old?.[c])}</span>
                                  ) : (
                                    <span className="text-[var(--text)]">{fmtCell(row.new?.[c])}</span>
                                  )}
                                </td>
                              ))}
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            )}
          </div>
        </Modal>
      )}

      {/* 备注编辑弹窗（问题7：多行备注，不占用画布） */}
      {noteOpen && (
        <Modal title="流程备注" width={560} onClose={() => setNoteOpen(false)}
          footer={
            <>
              <button onClick={() => setNoteOpen(false)} className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] transition-colors hover:bg-[var(--bg3)]">
                取消
              </button>
              <button onClick={saveNote} className="rounded-lg bg-[var(--accent)] px-3 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-[var(--accent-active)]">
                保存备注
              </button>
            </>
          }
        >
          <textarea
            autoFocus
            className="input min-h-[160px] w-full"
            rows={8}
            value={noteDraft}
            placeholder="可写任意长度的备注：数据口径、上游依赖、注意事项…（悬停在备注栏上也可查看全文）"
            onChange={(e) => setNoteDraft(e.target.value)}
          />
        </Modal>
      )}

      {/* 字段字典弹窗（问题9：字段名 → 中文名/业务备注的「备份表」） */}
      {fieldNotesOpen && (
        <Modal title="字段字典（字段名 → 中文名/业务备注）" width={620} onClose={() => setFieldNotesOpen(false)}
          footer={
            <>
              <button onClick={extractFieldsAuto} className="rounded-lg border border-[var(--accent)]/40 bg-[var(--accent)]/10 px-3 py-1.5 text-[13px] text-[var(--text-info)] transition-colors hover:bg-[var(--accent)]/20" title="从 SQL / 表达式 / 输出字段正则扫描，自动补全缺失条目">
                自动提取
              </button>
              <button onClick={() => setFieldNotesOpen(false)} className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] transition-colors hover:bg-[var(--bg3)]">
                关闭
              </button>
              <button onClick={saveFieldNotes} className="rounded-lg bg-[var(--accent)] px-3 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-[var(--accent-active)]">
                保存字典
              </button>
            </>
          }
        >
          <div className="space-y-2">
            <p className="text-xs text-[var(--text-3)]">
              给每个字段登记中文名/含义，之后在<strong className="text-[var(--text-2)]">试运行结果表头</strong>、
              <strong className="text-[var(--text-2)]">画布属性面板</strong>和<strong className="text-[var(--text-2)]">节点编辑</strong>处都能看到，防止字段一多就糊涂。
            </p>
            <div className="max-h-[46vh] space-y-1.5 overflow-y-auto pr-1">
              {Object.entries(notesDraft).map(([k, v]) => (
                <div key={k} className="flex items-center gap-2">
                  <input
                    className="input w-44 shrink-0 font-mono text-xs"
                    value={k}
                    placeholder="字段名（如 order_id）"
                    onChange={(e) => {
                      const next: Record<string, string> = {}
                      for (const [ok, ov] of Object.entries(notesDraft)) next[ok === k ? e.target.value : ok] = ov
                      setNotesDraft(next)
                    }}
                  />
                  <input
                    className="input min-w-0 flex-1 text-xs"
                    value={v}
                    placeholder="中文名 / 业务含义（如：订单ID）"
                    onChange={(e) => setNotesDraft({ ...notesDraft, [k]: e.target.value })}
                  />
                  <button
                    onClick={() => {
                      const next = { ...notesDraft }
                      delete next[k]
                      setNotesDraft(next)
                    }}
                    className="btn btn-ghost shrink-0 px-2 py-1 text-[11px]"
                    title="删除此行"
                  >
                    删
                  </button>
                </div>
              ))}
              {Object.keys(notesDraft).length === 0 && (
                <div className="rounded-md border border-dashed border-[var(--border)] p-4 text-center text-xs text-[var(--text-3)]">
                  还没有字段备注。点击下方「添加一行」开始登记。
                </div>
              )}
            </div>
            <button
              onClick={() => setNotesDraft({ ...notesDraft, ['']: '' })}
              className="btn w-full justify-center text-[12px]"
            >
              + 添加一行
            </button>
          </div>
        </Modal>
      )}

      {/* C3：场景模板库（空画布引导浮层联动，应用到画布） */}
      <TemplatePickerModal
        open={pickerOpen}
        mode="apply"
        onClose={() => setPickerOpen(false)}
        onPick={(pick) => {
          setPickerOpen(false)
          applyTemplateToCanvas(pick.tpl, pick.dsId)
        }}
      />

      {/* 归档 / 删除确认 */}
      {confirmAction && (
        <ConfirmDialog
          title={confirmAction === 'archive' ? '归档流程' : '删除流程'}
          message={
            confirmAction === 'archive'
              ? '归档后流程从列表隐藏（可在「归档」视图中恢复）。确定归档吗？'
              : '删除后流程、版本、调用记录与绑定的 API Key 将一并删除，且不可恢复。确定删除吗？'
          }
          confirmText={confirmAction === 'archive' ? '归档' : '删除'}
          danger={confirmAction === 'delete'}
          onConfirm={doConfirmAction}
          onClose={() => setConfirmAction(null)}
        />
      )}

      {/* M3：导出图片节点过多确认（提示仍允许） */}
      {exportImgConfirm && dsl && (
        <ConfirmDialog
          title="导出大流程图？"
          message={`当前画布有 ${dsl.nodes.length} 个节点，导出的图片可能较大（文件体积与节点数成正比）。仍要导出吗？`}
          confirmText="继续导出"
          onConfirm={() => {
            setExportImgConfirm(false)
            void doExportImage()
          }}
          onClose={() => setExportImgConfirm(false)}
        />
      )}

      {/* 未保存离开确认（B4：三选一——保存并离开 / 放弃修改并离开 / 取消） */}
      {leavePending && (
        <ConfirmDialog
          title="有未保存的修改"
          message={conflict ? '草稿已在其他位置更新。本页未保存的修改会丢失。'
            : !canWrite ? '当前账号只有查看权限。离开后，本页的修改会丢失。'
            : '离开前要保存当前流程吗？'}
          extraText={canWrite && !conflict ? '保存并离开' : undefined}
          onExtra={saveAndLeave}
          confirmText="放弃修改并离开"
          danger
          onConfirm={confirmLeave}
          onClose={() => setLeavePending(null)}
        />
      )}

      {/* C7：保存为参数预设（命名，默认「预设 N」） */}
      {presetSaveOpen && (
        <Modal
          title="保存为参数预设"
          width={440}
          onClose={() => setPresetSaveOpen(false)}
          footer={
            <>
              <button onClick={() => setPresetSaveOpen(false)} className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] transition-colors hover:bg-[var(--bg3)]">
                取消
              </button>
              <button onClick={trySavePreset} className="rounded-lg bg-[var(--accent)] px-3 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-[var(--accent-active)]">
                保存
              </button>
            </>
          }
        >
          <div className="space-y-2">
            <p className="text-xs text-[var(--text-3)]">
              把当前试运行参数保存为预设；之后在参数栏预设下拉选择即可<strong className="text-[var(--text-2)]">一键回填并自动运行</strong>。预设保存在本浏览器，按流程隔离、刷新不丢。
            </p>
            <input
              autoFocus
              className="input w-full"
              value={presetNameDraft}
              placeholder="预设名称（默认「预设 N」）"
              onChange={(e) => setPresetNameDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') trySavePreset()
              }}
            />
            <div className="max-h-40 overflow-auto rounded-md border border-[var(--border)] bg-[var(--bg0)] p-2 font-mono text-[11px] text-[var(--text-2)]">
              {JSON.stringify(currentParamsObject(), null, 2)}
            </div>
          </div>
        </Modal>
      )}

      {/* C7：重名覆盖确认 */}
      {presetOverwriteName && (
        <ConfirmDialog
          title="覆盖预设"
          message={`已存在同名预设「${presetOverwriteName}」。覆盖为当前参数？`}
          confirmText="覆盖"
          danger
          onConfirm={() => {
            commitPreset(presetOverwriteName)
            setPresetOverwriteName(null)
          }}
          onClose={() => setPresetOverwriteName(null)}
        />
      )}

      {/* C7：管理参数预设（列表 + 删除） */}
      {presetManageOpen && (
        <Modal title="管理参数预设" width={480} onClose={() => setPresetManageOpen(false)}>
          <div className="space-y-1.5">
            <p className="text-xs text-[var(--text-3)]">预设保存在本浏览器（localStorage），按流程隔离；删除流程时自动清理。</p>
            {presets.length === 0 && (
              <div className="rounded-md border border-dashed border-[var(--border)] p-4 text-center text-xs text-[var(--text-3)]">
                还没有预设。在参数栏点「保存为预设」即可把当前参数存下来。
              </div>
            )}
            {presets.map((p) => (
              <div key={p.name} className="flex items-center gap-2 rounded-md border border-[var(--border)] bg-[var(--bg0)] px-2.5 py-2">
                <span className="min-w-0 flex-1 truncate text-[13px] text-[var(--text)]" title={JSON.stringify(p.params)}>
                  {p.name}
                </span>
                <span className="shrink-0 text-[10px] text-[var(--text-3)]">{new Date(p.updated_at).toLocaleString()}</span>
                <button
                  onClick={() => setPresetToDelete(p.name)}
                  className="rounded-md px-2 py-1 text-[11px] text-[var(--text-danger)] transition-colors hover:bg-[var(--danger)]/10"
                  title="删除此预设"
                >
                  删除
                </button>
              </div>
            ))}
          </div>
        </Modal>
      )}

      {/* C7：删除预设确认 */}
      {presetToDelete && (
        <ConfirmDialog
          title="删除预设"
          message={`确定删除预设「${presetToDelete}」？删除后不可恢复。`}
          confirmText="删除"
          danger
          onConfirm={() => {
            persistPresets(presets.filter((p) => p.name !== presetToDelete))
            flash(true, `已删除预设「${presetToDelete}」`)
            setPresetToDelete(null)
          }}
          onClose={() => setPresetToDelete(null)}
        />
      )}

      {/* E4：AI 辅助生成弹窗（自然语言 → DSL 预览 → 上画布） */}
      {aiOpen && (
        <AiGenerateDialog
          flowName={name}
          onClose={() => setAiOpen(false)}
          onApply={handleAiApply}
          onUnavailable={(reason) => {
            setAiEnabled(false)
            flash(false, reason)
          }}
          flash={flash}
        />
      )}

      {/* E4：AI 结果替换画布前的未保存确认（丢弃当前草稿或取消）——后挂载保证盖在 AI 弹窗之上 */}
      {aiApplyPending && (
        <ConfirmDialog
          title="替换画布？"
          message="当前画布有未保存的修改，AI 生成结果将替换全部节点与连线，这些修改会被丢弃。"
          confirmText="替换画布"
          onConfirm={confirmAiApply}
          onClose={() => {
            setAiDraft(null)
            setAiApplyPending(false)
          }}
        />
      )}

      {/* Run 13：测试用例集（保存参数集 + 期望输出，一键回归） */}
      {testcasesOpen && (
        <TestCasesDialog
          flowId={flowId}
          currentParams={currentParamsObject()}
          currentOutput={debug?.output ?? null}
          onClose={() => setTestcasesOpen(false)}
          flash={flash}
        />
      )}

      {/* Run 13：Webhook 触发链接 */}
      {webhookOpen && (
        <WebhookDialog
          flowId={flowId}
          onClose={() => setWebhookOpen(false)}
          flash={flash}
          currentParams={currentParamsObject()}
        />
      )}

      {/* S2：运行详情抽屉（单次调用请求/响应/耗时；历史数据优雅降级） */}
      {runDetail && (
        <RunDetailDrawer
          run={runDetail}
          loading={runDetailLoading}
          error={runDetailError}
          onRetry={() => runDetail && openRunDetail(runDetail)}
          onClose={() => setRunDetail(null)}
          flowDsl={dsl}
        />
      )}

      {/* K2：失败节点「AI 分析」弹窗（画布节点失败态入口；DSL 用画布实时状态） */}
      {aiExplain && (
        <AiExplainDialog
          error={aiExplain.error}
          nodeId={aiExplain.nodeId}
          flowDsl={dsl}
          onClose={() => setAiExplain(null)}
        />
      )}

      {/* 只读分享链接（C2） */}
      {shareOpen && (
        <ShareDialog flowId={flowId} flowName={name} onClose={() => setShareOpen(false)} onChanged={(m) => flash(true, m)} />
      )}

      {/* Run38-E：存为模板（当前画布 DSL 快照 → 我的模板库；不触发自动保存） */}
      {saveTplOpen && (
        <Modal
          title="存为模板"
          width={460}
          onClose={() => setSaveTplOpen(false)}
          footer={
            <>
              <button
                onClick={() => setSaveTplOpen(false)}
                className="rounded-md border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] hover:bg-[var(--bg3)]"
              >
                取消
              </button>
              <button
                onClick={confirmSaveTemplate}
                data-testid="save-template-confirm"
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
                data-testid="save-template-name"
                className="input w-full"
                value={tplNameDraft}
                onChange={(e) => setTplNameDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') confirmSaveTemplate()
                }}
                placeholder="未命名流程模板"
                autoFocus
              />
            </div>
            <div>
              <div className="mb-1.5 text-[11px] text-[var(--text-2)]">描述</div>
              <input
                data-testid="save-template-desc"
                className="input w-full"
                value={tplDescDraft}
                onChange={(e) => setTplDescDraft(e.target.value)}
                placeholder="流程说明（可选）"
              />
            </div>
            <div className="text-[11px] leading-relaxed text-[var(--text-3)]">
              保存当前画布 DSL 快照到「我的模板」（浏览器本地，最多 {MY_TEMPLATE_LIMIT} 个），可在流程列表「从模板新建」中一键复用。未保存的草稿也可以保存。
            </div>
          </div>
        </Modal>
      )}
    </div>
  )
}

/* 手机沿用只读画布和详情抽屉，独立向导仅可换表，其他编辑及发布操作保留在电脑端。 */
function MobileFlowViewer({ flowId, name, version, dsl, revision, loading, error, onRetry, onReuse, review, draftPending }: MobileFlowViewerProps) {
  const [result, setResult] = useState<DebugResult | null>(null)
  const [running, setRunning] = useState(false)
  const [runError, setRunError] = useState('')
  const [failed, setFailed] = useState<DebugResult | null>(null)
  const [stale, setStale] = useState(false)
  useEffect(() => {
    setStale(false)
    setResult(null)
    setRunError('')
    setFailed(null)
  }, [dsl])
  // 仅对向导生成的表格流程开放手动运行，不触发其他类型的节点。
  const canPreview = dsl?.nodes.some(n => n.type === 'excel_source' && n.config?.import_spec)
    && dsl.nodes.every(n => n.type === 'excel_source' || n.type === 'output' || n.type === 'transform')
  async function previewTable() {
    if (!canPreview || running || draftPending) return
    setRunning(true)
    setRunError('')
    setFailed(null)
    try {
      const next = await flowApi.debugRun(flowId, {}, revision)
      if (next.error || next.status === 'error') {
        setRunError(next.error || '试运行失败')
        setFailed(next)
      } else setResult(next)
    } catch (e) {
      if (e instanceof ApiError && e.status === 412) setStale(true)
      setRunError(e instanceof Error ? e.message : '暂时无法读取数据')
    } finally {
      setRunning(false)
    }
  }
  const navigate = useNavigate()
  const backToFlows = () => navigate('/flows')

  return (
    <div className="flex h-full flex-col overflow-hidden bg-[var(--bg0)]">
      {/* 顶部：返回 + 流程名 + 版本徽标（只读，无任何编辑入口） */}
      <div className="flex h-11 shrink-0 items-center gap-2 border-b border-[var(--border)] bg-[var(--bg1)] px-2">
        <button onClick={backToFlows} className="btn btn-ghost -ml-1 shrink-0 px-2" title="返回流程列表">
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
            <path d="M10 3L5 8l5 5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          返回
        </button>
        <span className="min-w-0 flex-1 truncate text-[14px] font-semibold text-[var(--text)]">{name || '流程'}</span>
        <GuideLink topic="editor-mobile" className="btn btn-ghost shrink-0" title="手机画布指南">指南</GuideLink>
        {version ? (
          <span className="badge shrink-0 badge-green">v{version.replace(/^v/, '')}</span>
        ) : (
          <span className="badge shrink-0">草稿</span>
        )}
      </div>

      {(canPreview || onReuse) && !loading && !error && (
        <div className="max-h-[50dvh] shrink-0 overflow-auto border-b border-(--border) bg-(--bg1) p-3 text-[13px]">
          <div className="flex flex-wrap items-center gap-2">
            {draftPending && <span className="mr-auto text-(--text-2)">{review.changed ? '有未保存的修改' : '草稿尚未保存'}</span>}
            {onReuse && (
              <button type="button" className="btn shrink-0 py-2" disabled={running || draftPending || stale || review.changed} onClick={onReuse}>换表复用</button>
            )}
            {stale || review.changed ? (
              draftPending
                ? <a className="btn shrink-0 py-2" href={`#/flows/${flowId}`} rel="noopener noreferrer" target="_blank">查看最新 ↗</a>
                : <button type="button" className="btn btn-primary shrink-0 py-2" onClick={onRetry}>重新加载草稿</button>
            ) : canPreview && (
              <button type="button" className="btn btn-primary shrink-0 py-2" disabled={running || draftPending} onClick={previewTable}>
                {running ? '正在运行…' : '试运行'}
              </button>
            )}
          </div>
          {runError && <p role="alert" className="mt-2 break-words leading-relaxed text-(--text-danger)">{runError}</p>}
          {failed && dsl?.nodes.map(node => {
            const frame = failed.node_outputs?.[node.id]
            return frame?.status === 'error' && frame.issue
              ? <NodeIssueDetails key={node.id} nodeId={node.id} issue={frame.issue} review={review} />
              : null
          })}
        </div>
      )}
      {result && <ResultFullscreen debug={result} onClose={() => setResult(null)} onExportCsv={exportDebugCsv} />}
      {loading ? (
        <CanvasSkeleton />
      ) : error ? (
        <LoadError message={`流程加载失败：${error}`} onRetry={onRetry} />
      ) : !dsl ? (
        <LoadError message="流程内容为空" onRetry={onRetry} />
      ) : (
        <ReactFlowProvider>
          <MobileFlowCanvas dsl={dsl} />
        </ReactFlowProvider>
      )}
    </div>
  )
}

/** MobileFlowViewer 的 props（flowId 保留给详情抽屉的上下文展示） */
type MobileFlowViewerProps = {
  flowId: number
  revision?: string
  name: string
  version: string
  dsl: FlowDSL | null
  loading: boolean
  error: string
  onRetry: () => void
  onReuse?: () => void
  review: IssueReview
  draftPending: boolean
}

/**
 * 只读画布：@xyflow/react v12 触控双指缩放/平移为原生能力，交互 props 全关即成阅览器。
 * 节点点击 → MobileNodeSheet 只读详情；无任何拖拽/连线/选中/删除入口。
 */
function MobileFlowCanvas({ dsl }: { dsl: FlowDSL }) {
  const [sheetNodeId, setSheetNodeId] = useState<string | null>(null)

  /* DSL → React Flow 数据：mobileNodesFromDsl 与桌面 dslToRf 同款卡片呈现；只读视图不做位置记忆/写回 */
  const nodes = useMemo(() => mobileNodesFromDsl(dsl), [dsl])
  const edges = useMemo<RFEdgeT[]>(
    () =>
      dsl.edges.map((e) => ({
        id: e.id,
        source: e.source,
        target: e.target,
        ...(e.condition !== undefined
          ? {
              label: e.condition ? '是' : '否',
              style: { stroke: e.condition ? '#10b981' : '#ef4444' },
              labelStyle: { fill: '#ffffff', fontSize: 11, fontWeight: 600 } as const,
              labelBgStyle: { fill: e.condition ? '#10b981' : '#ef4444' } as const,
              labelBgPadding: [4, 7] as [number, number],
              labelBgBorderRadius: 5,
            }
          : {}),
        markerEnd: { type: MarkerType.ArrowClosed },
      })),
    [dsl],
  )
  useEffect(() => {
    setSheetNodeId(null)
  }, [dsl])

  const sheetDslNode = sheetNodeId ? dsl.nodes.find((n) => n.id === sheetNodeId) ?? null : null

  return (
    <div className="relative min-w-0 flex-1">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        onNodeClick={(_, node) => setSheetNodeId(node.id)}
        /* 编辑交互全关（红线6）：不可拖动 / 不可连线 / 不可选中 */
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable={false}
        edgesReconnectable={false}
        deleteKeyCode={null}
        /* 触控阅览保留：双指缩放 + 单指平移 + 初始适应画布 */
        panOnDrag
        zoomOnPinch
        zoomOnScroll={false}
        zoomOnDoubleClick={false}
        fitView
        fitViewOptions={{ padding: 0.15, minZoom: 0.2, maxZoom: 1.5 }}
        minZoom={0.2}
        maxZoom={2.5}
        nodeTypes={MOBILE_NODE_TYPES}
        proOptions={{ hideAttribution: true }}
      >
        <Background id="ds-bg-mobile" variant={BackgroundVariant.Dots} gap={16} size={1} color="var(--canvas-dot)" />
      </ReactFlow>

      {/* 节点只读详情抽屉（贴底，字段列表展示，无编辑入口） */}
      {sheetDslNode && <MobileNodeSheet dslNode={sheetDslNode} onClose={() => setSheetNodeId(null)} />}
    </div>
  )
}

/** 只读画布节点渲染：与桌面同一张 FlowNodeCard（只读展示，无编辑回调） */
const MOBILE_NODE_TYPES = {
  flowNode: (props: NodeProps) => <FlowNodeCard id={props.id} data={props.data as RFNodeData} selected={false} />,
}

/* DSL → React Flow 只读视图数据（与 lib/dsl.ts dslToRf 同款呈现；不携带交互态） */
function mobileNodesFromDsl(dsl: FlowDSL): RFNodeT[] {
  return dsl.nodes.map((n, i) => ({
    id: n.id,
    type: 'flowNode',
    position: n.position ?? { x: 120 + (i % 4) * 60, y: 80 + Math.floor(i / 4) * 60 },
    draggable: false,
    data: {
      label: n.label || NODE_META[n.type].label,
      nodeType: n.type,
      config: n.config,
      locked: undefined,
      disabled: n.disabled === true || n.enabled === false ? true : undefined,
      nodeNames: {},
      datasourceName: undefined,
      flowName: undefined,
    } as RFNodeData,
  }))
}

/* ---------- 只读节点详情抽屉：字段列表展示，无编辑入口 ---------- */
function MobileNodeSheet({ dslNode, onClose }: { dslNode: FlowNode; onClose: () => void }) {
  const meta = NODE_META[dslNode.type]

  /* 展示字段：label 之外的可序列化配置，跳过空值与内部键 */
  const fields = useMemo(() => {
    const skip = new Set(['id', 'type', 'label', 'position', 'selected', 'dragging'])
    const rows: { key: string; value: string }[] = []
    const fmt = (v: unknown): string => {
      if (v === null || v === undefined || v === '') return ''
      if (typeof v === 'string') return v
      if (typeof v === 'number' || typeof v === 'boolean') return String(v)
      try {
        return JSON.stringify(v, null, 1)
      } catch {
        return String(v)
      }
    }
    for (const [k, v] of Object.entries(dslNode.config ?? {})) {
      if (skip.has(k)) continue
      const s = fmt(v)
      if (!s.trim()) continue
      rows.push({ key: k, value: s })
    }
    for (const [k, v] of Object.entries(dslNode)) {
      if (skip.has(k) || k === 'config') continue
      if (typeof v === 'object' && v !== null) continue // position 等结构字段不重复展示
      const s = fmt(v)
      if (!s.trim()) continue
      rows.push({ key: k, value: s })
    }
    return rows
  }, [dslNode])

  return (
    <>
      {/* 遮罩：点按关闭 */}
      <div className="fixed inset-0 z-40 bg-black/40" onClick={onClose} aria-hidden />
      <div
        className="fixed inset-x-0 bottom-0 z-50 max-h-[70vh] overflow-y-auto rounded-t-2xl border-t border-[var(--border)] bg-[var(--bg1)] pb-[max(env(safe-area-inset-bottom),12px)] shadow-2xl"
        role="dialog"
        aria-label={`节点详情：${dslNode.label}`}
      >
        <div className="sticky top-0 flex items-center gap-2 border-b border-[var(--border)] bg-[var(--bg1)] px-4 py-3">
          <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: meta?.color ?? '#71717a' }} />
          <span className="min-w-0 flex-1 truncate text-[14px] font-semibold text-[var(--text)]">{dslNode.label}</span>
          <span className="shrink-0 rounded bg-[var(--bg-input)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-3)]">{meta?.label ?? dslNode.type}</span>
          <button onClick={onClose} className="-mr-2 flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-[var(--text-3)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)]" aria-label="关闭">
            <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </button>
        </div>
        <dl className="divide-y divide-[var(--border)] px-4">
          {fields.length === 0 ? (
            <div className="py-4 text-center text-[12px] text-[var(--text-3)]">该节点无可展示配置</div>
          ) : (
            fields.map((f) => (
              <div key={f.key} className="flex items-start gap-3 py-2.5">
                <dt className="w-24 shrink-0 pt-px text-[11px] font-medium text-[var(--text-3)]">{f.key}</dt>
                <dd className="min-w-0 flex-1 whitespace-pre-wrap break-all font-mono text-[11px] leading-relaxed text-[var(--text)]">{f.value}</dd>
              </div>
            ))
          )}
        </dl>
      </div>
    </>
  )
}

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
  const cls = `input !w-40 font-mono text-xs ${invalid ? 'input-danger' : ''}`
  if (param.type === 'boolean') {
    return (
      <label className={`flex cursor-pointer items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs ${invalid ? '!border-[var(--danger)]' : 'border-[var(--border)] bg-[var(--bg2)]'} ${value ? 'text-[var(--text-ok)]' : 'text-[var(--text-3)]'}`} title={param.description}>
        <Toggle checked={!!value} onChange={onChange} />
        {param.name}
        {param.required && <span className="text-[var(--danger)]">*</span>}
      </label>
    )
  }
  return (
    <div className="flex items-center gap-1" title={param.description}>
      <span className="text-[11px] text-[var(--text-2)]">
        {param.name}
        {param.required && <span className="ml-0.5 text-[var(--danger)]">*</span>}
      </span>
      <input
        className={cls}
        data-invalid={invalid ? 'true' : undefined}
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
  onFold,
  fieldNotes,
  dsl,
  review,
  onInspect,
  onRerun,
  openDisabled,
  onSelectNode,
}: {
  debug: DebugResult
  onClose: () => void
  onFold: () => void
  fieldNotes?: Record<string, string>
  dsl: FlowDSL
  review: IssueReview
  onInspect: (nodeId: string) => void
  onRerun?: () => void
  /** Run27-E：开放端口已下架时调试台提示（试运行本身不受影响） */
  openDisabled?: boolean
  /** P1-2：点击节点输出 → 画布选中并居中该节点 */
  onSelectNode: (id: string) => void
}) {
  // Run27-D：结果全屏浮层开关（浮层 portal 到 body，复用 ResultTable；Esc/右上「退出」关闭）
  const [fsOpen, setFsOpen] = useState(false)
  const { current, changed } = review
  const nodes = dsl.nodes
  // 稳定引用：debug 不变时 records 数组引用不变（否则 useMemo 每次渲染都会重算）
  const output = useMemo(() => debug.output?.records ?? [], [debug])
  // T7：节点级失败数（node_status 标记 error 的节点）——面板头部状态着色
  const failedNodes = nodes.filter(n => debug.node_status?.[n.id] === 'error' || debug.node_outputs?.[n.id]?.status === 'error')
  const nodeErrors = failedNodes.length
  const available = nodes.filter(n => debug.node_outputs?.[n.id] && !debug.node_outputs[n.id].skipped)
  const preferred = failedNodes[0] ??
    available.find(n => n.type === 'transform' && n.config?.operation === 'aggregate') ??
    available.find(n => n.type === 'transform') ?? available[available.length - 1]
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
  // Run40-E：输出层脱敏列（后端 output._masked_columns 透传），列头 🔒 提示
  const maskedCols = useMemo(() => new Set(debug.output?._masked_columns ?? []), [debug])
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

  const downloadCsv = () => exportDebugCsv(output, allCols)

  return (
    <>
    <div
      data-testid="debug-panel"
      className="ds-slide-up m-3 flex w-[380px] shrink-0 flex-col overflow-hidden rounded-[14px] border border-[var(--border)] bg-[var(--bg1)] shadow-[var(--shadow-high)]"
    >
      <div className="flex items-center justify-between border-b border-[var(--border)] bg-[rgba(255,255,255,0.02)] px-4 py-2.5">
        <span className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text)]">
          试运行结果
          {debug.status === 'cancelled' ? (
            <span className="badge">已取消</span>
          ) : debug.error || nodeErrors > 0 ? (
            <span
              className="inline-flex items-center gap-1 rounded-md border border-[var(--danger)]/30 bg-[var(--danger-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-danger)]"
              title={debug.error || `${nodeErrors} 个节点执行失败，详见各节点中间输出`}
            >
              <i className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--danger)]" />
              {nodeErrors > 0 ? `${nodeErrors} 个节点失败` : '运行失败'}
            </span>
          ) : (
            <span
              className="inline-flex items-center gap-1 rounded-md border border-[var(--ok)]/30 bg-[var(--ok-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-ok)]"
              title="本次试运行成功完成"
            >
              <i className="ds-pulse-dot !h-1.5 !w-1.5" />
              成功
            </span>
          )}
        </span>
        <div className="flex items-center gap-1.5">
          {output.length > 0 && (
            <button onClick={downloadCsv} className="btn px-2 py-1 text-[11px]" title="下载当前输出为 CSV（Excel 可直接打开）">
              下载 CSV
            </button>
          )}
          {/* Run27-D：全屏查看——大结果集沉浸浏览（复用 ResultTable：吸顶表头/列宽拖拽/右键复制/单元格 title） */}
          <button
            onClick={() => setFsOpen(true)}
            className="btn px-2 py-1 text-[11px]"
            title="全屏查看结果（Esc 退出）"
            data-testid="debug-fullscreen-open"
          >
            全屏
          </button>
          <button onClick={onFold} aria-label="收起试运行结果" title="收起，保留节点结果" className="btn btn-ghost px-1.5 py-1">
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <path d="M2 8h12" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
            </svg>
          </button>
          <button onClick={onClose} className="btn btn-ghost px-1.5 py-1" aria-label="关闭" title="关闭并清除当前试运行结果">
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <path d="m3 3 10 10M3 13 13 3" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
            </svg>
          </button>
        </div>
      </div>
      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-3)]">
          <span>
            耗时 {debug.duration_ms} ms · 输出 {debug.output?.count ?? debug.output?.records.length ?? 0} 条
            {debug.output?.chart ? ' · 图表节点输出' : ''}
          </span>
          {preferred && (
            <button className="btn btn-primary gap-1.5 px-2.5 py-1 text-xs" onClick={() => onInspect(preferred.id)}
              title="并排查看上游数据和当前节点的结果">
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.35" aria-hidden>
                <rect x="1.5" y="2" width="13" height="12" rx="2" />
                <path d="M8 2v12M2 5.5h12" />
              </svg>
              节点对照
            </button>
          )}
        </div>
        {changed && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-(--border) bg-(--bg2) px-3 py-2 text-[13px] text-(--text-2)">
            <span>草稿已修改，当前为上次结果</span>
            <button type="button" className="btn btn-primary" disabled={!onRerun} onClick={onRerun}>重新试运行</button>
          </div>
        )}

        {/* Run27-E：开放端口已下架 → 调试台提示（试运行是站内调试路径，不受下架影响） */}
        {openDisabled && (
          <div className="rounded-md border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-3 py-2 text-[11px] leading-relaxed text-[var(--text-warn)]">
            ⚠ 开放端口已下架：外部调用 /api/open/… 将返回 409（定时任务 / Webhook / 试运行不受影响）。如需对外恢复，点击下方横幅「恢复开放」。
          </div>
        )}

        {/* K2：试运行执行失败 → 面板内错误原文（失败节点旁另有「AI 分析」入口） */}
        {(debug.error || nodeErrors > 0) && (
          <div
            className="break-words rounded-xl border border-(--danger)/40 bg-(--danger-soft) px-3 py-3 text-sm leading-relaxed text-(--text-danger)"
            data-testid="debug-panel-error"
          >
            {debug.error && <div>{debug.error}</div>}
            {failedNodes.map(n => {
              const frame = debug.node_outputs?.[n.id]
              const error = debug.node_errors?.[n.id] || frame?.error || frame?.issue?.message
              const file = !changed && n.type === 'excel_source' && n.config?.import_spec
              return (
                <div key={n.id} className="mt-2">
                  <strong>{nodeMeta[n.id].label}</strong>
                  {error && !debug.error?.includes(error) && <div>{error}</div>}
                  {frame?.issue && <NodeIssueDetails nodeId={n.id} issue={frame.issue} review={review} />}
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button className="btn text-xs" onClick={() => {
                      if (file && current?.nodes.some(node => node.id === n.id)) onClose()
                      onSelectNode(n.id)
                    }}>{file ? '调整映射' : '定位到画布'}</button>
                    <button className="btn text-xs" onClick={() => onInspect(n.id)}>查看节点输入</button>
                  </div>
                </div>
              )
            })}
          </div>
        )}

        {/* B2：图表节点试运行直接出图（引擎侧聚合结果渲染） */}
        {debug.output?.chart && (
          <div>
            <div className="label mb-1.5">图表预览</div>
            <div className="rounded-md border border-[var(--border)] bg-[var(--bg0)] p-2">
              <Suspense fallback={<div className="h-[260px] animate-pulse bg-[var(--bg1)]" />}>
                <ChartView chart={debug.output.chart} />
              </Suspense>
            </div>
          </div>
        )}

        {(!debug.error && !nodeErrors || output.length > 0) && <div>
          <div className="label mb-1.5">最终输出</div>
          {/* W1：SQL 结果超过行数上限被截断 → 明确提示（_truncated + warning 来自后端） */}
          {debug.output?._truncated && (
            <div className="mb-1.5 rounded-md border border-[var(--warn)]/30 bg-[var(--warn)]/10 px-3 py-2 text-[11px] leading-relaxed text-[var(--text-warn)]">
              ⚠ {debug.output.warning || '结果行数超限已被截断'}
            </div>
          )}
          {output.length === 0 ? (
            <div className="rounded-md border border-dashed border-[var(--border)] p-4 text-center text-xs text-[var(--text-3)]">无记录</div>
          ) : (
            <>
              {/* A3：截断提示 + 查看全部 / 导出（导出不受截断限制，导出完整数据） */}
              <div className="mb-1.5 flex items-center justify-between gap-2">
                <span className="text-[10px] leading-tight text-[var(--text-3)]">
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
              <div className="overflow-x-auto rounded-[10px] border border-[var(--border)] shadow-[var(--shadow-low)]">
                <table className="tbl !text-xs [&_th]:bg-[var(--bg2)]">
                  <thead>
                    <tr>
                      {cols.map((c) => (
                        <th key={c} title={`字段名：${c}`}>
                          {/* 问题9：表头显示字段中文备注（字段字典），原文小字在下 */}
                          {fieldNotes?.[c] ? (
                            <span className="block leading-tight">{fieldNotes[c]}</span>
                          ) : null}
                          <span className={`${fieldNotes?.[c] ? 'block font-mono text-[9px] font-normal text-[var(--text-3)]' : 'font-mono'}`}>
                            {/* Run40-E：脱敏列锁图标 + tooltip「已脱敏」（输出层打码结果） */}
                            {maskedCols.has(c) && (
                              <span className="mr-0.5 inline-flex align-middle text-[var(--text-warn)]" title="已脱敏（数据源 mask_fields 配置，输出层打码）">
                                <svg width="10" height="10" viewBox="0 0 16 16" fill="none" aria-hidden>
                                  <rect x="3" y="7" width="10" height="7" rx="1.5" stroke="currentColor" strokeWidth="1.4" />
                                  <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" stroke="currentColor" strokeWidth="1.4" />
                                </svg>
                              </span>
                            )}
                            {c}
                          </span>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {visibleRows.map((r, i) => (
                      <tr key={i} className="even:bg-[rgba(255,255,255,0.025)]">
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
                  className="mt-1.5 w-full rounded-md border border-[var(--border)] bg-[var(--bg2)] px-2 py-1.5 text-[11px] text-[var(--text-2)] hover:text-[var(--text)]"
                >
                  加载更多（已显示 {rowLimit} / {output.length} 行）
                </button>
              )}
            </>
          )}
        </div>}

        <div>
          <div className="mb-2 text-sm font-semibold">节点结果</div>
          <div className="space-y-2">
            {Object.entries(debug.node_outputs || {}).map(([nid, df]) => {
              const meta = nodeMeta[nid]
              return (
                <details key={nid} className="group rounded-md border border-[var(--border)] bg-[var(--bg2)]">
                  {/* P1-2：显示名 + 类型色点 + 「N 行 · M 字段」分隔；点击选中画布对应节点 */}
                  <summary
                    onClick={() => onSelectNode(nid)}
                    className="flex cursor-pointer items-center gap-2 px-3 py-2 text-xs text-[var(--text-2)] hover:bg-[var(--bg3)] hover:text-[var(--text)]"
                    title={`点击在画布中定位该节点${meta ? `（${meta.label}）` : ''}`}
                  >
                    <span
                      className="inline-block h-2 w-2 shrink-0 rounded-full"
                      style={{ background: debug.node_status?.[nid] === 'error' ? '#ef4444' : meta ? NODE_META[meta.type as keyof typeof NODE_META]?.color ?? '#6f6f78' : '#6f6f78' }}
                      title={debug.node_errors?.[nid] ? `执行失败：${debug.node_errors[nid]}` : undefined}
                    />
                    <span className="truncate">{meta?.label ?? '未知节点'}</span>
                    {/* E3：该节点本次命中结果缓存 → 绿色小标签 */}
                    {df.cached && (
                      <span
                        className="shrink-0 rounded bg-[var(--ok-dim)]/20 px-1.5 py-0.5 text-[10px] font-medium leading-none text-[var(--text-ok)]"
                        title="本次运行命中结果缓存：相同参数组合在 TTL 内复用查询结果，未重复访问数据库"
                      >
                        缓存命中
                      </span>
                    )}
                    {/* W8：该节点本次使用示例数据（mock）→ 蓝色小徽标（与 E3 缓存徽标同风格） */}
                    {df.mocked && (
                      <span
                        className="shrink-0 rounded bg-[#0ea5e9]/20 px-1.5 py-0.5 text-[10px] font-medium leading-none text-[var(--text-info)]"
                        title="该节点本次试运行使用示例数据（mock），未连接数据库"
                      >
                        示例数据
                      </span>
                    )}
                    {/* Run32-C：禁用节点跳过执行（空帧）→ 灰色「已跳过」徽标 */}
                    {df.skipped && (
                      <span
                        className="shrink-0 rounded bg-[#71717a]/20 px-1.5 py-0.5 text-[10px] font-medium leading-none text-[var(--text-3)]"
                        title="该节点被禁用，本次试运行跳过执行，输出空帧"
                      >
                        已跳过
                      </span>
                    )}
                    <span className="ml-auto shrink-0 whitespace-nowrap text-[var(--text-3)]">
                      {df.records.length} 行 · {df.schema.length} 字段
                    </span>
                    {meta && (
                      <button
                        className="shrink-0 rounded border border-[var(--border)] bg-[var(--bg3)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)] hover:text-[var(--text)]"
                        title={`对照「${meta.label}」的输入和输出`}
                        onClick={e => { e.preventDefault(); e.stopPropagation(); onInspect(nid) }}
                      >
                        对照
                      </button>
                    )}
                    <button
                      onClick={(e) => {
                        e.preventDefault()
                        e.stopPropagation()
                        onSelectNode(nid)
                      }}
                      className="shrink-0 rounded border border-[var(--border)] bg-[var(--bg3)] px-1.5 py-0.5 text-[10px] text-[var(--text-2)] hover:text-[var(--text)]"
                      title="定位到画布对应节点"
                    >
                      定位
                    </button>
                  </summary>
                  {/* W1：SQL 结果超过行数上限被截断 → 明确提示（_truncated + warning 来自后端） */}
                  {df._truncated && (
                    <div className="border-t border-[var(--warn)]/30 bg-[var(--warn)]/10 px-2 py-1 text-[10px] leading-relaxed text-[var(--text-warn)]">
                      ⚠ {df.warning || '结果行数超限已被截断'}
                    </div>
                  )}
                  <pre className="max-h-48 overflow-auto border-t border-[var(--border)] p-2 font-mono text-[10px] leading-relaxed text-[var(--text-2)]">
                    {JSON.stringify(df.records.slice(0, 15).map((r) => cleanNumbers(r)), null, 1)}
                  </pre>
                  {df.records.length > 15 && (
                    <div className="border-t border-[var(--border)] px-2 py-1 text-[9px] text-[var(--text-3)]">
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
      {/* Run27-D：全屏查看浮层（portal 到 body，fixed inset-0 z-50；数据沿用面板同一 debug 对象，不重新拉取） */}
      {fsOpen && <ResultFullscreen debug={debug} onExportCsv={exportDebugCsv} fieldNotes={fieldNotes} onClose={() => setFsOpen(false)} />}
    </>
  )
}

/* ---------- T7：试运行中骨架屏（结果面板位置占位，运行完成自动替换为真实面板） ---------- */
function DebugPanelSkeleton() {
  return (
    <div
      data-testid="debug-panel"
      className="ds-fade-in m-3 flex w-[380px] shrink-0 flex-col overflow-hidden rounded-[14px] border border-[var(--border)] bg-[var(--bg1)] shadow-[var(--shadow-high)]"
    >
      <div className="flex items-center justify-between border-b border-[var(--border)] bg-[rgba(255,255,255,0.02)] px-4 py-2.5">
        <span className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text)]">
          试运行结果
          <span className="inline-flex items-center gap-1 rounded-md border border-[var(--accent)]/30 bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-info)]">
            <i className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--accent-hover)]" />
            运行中…
          </span>
        </span>
      </div>
      <div className="flex-1 space-y-4 p-4">
        <Skeleton w="42%" h={10} r={4} />
        <div className="space-y-1.5">
          <Skeleton w="32%" h={12} r={4} />
          <Skeleton w="100%" h={9} r={4} />
          <Skeleton w="100%" h={9} r={4} />
          <Skeleton w="94%" h={9} r={4} />
          <Skeleton w="100%" h={9} r={4} />
          <Skeleton w="86%" h={9} r={4} />
        </div>
        <div className="space-y-1.5">
          <Skeleton w="46%" h={12} r={4} />
          <Skeleton w="100%" h={9} r={4} />
          <Skeleton w="90%" h={9} r={4} />
          <Skeleton w="100%" h={9} r={4} />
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

function exportDebugCsv(rows: any[], columns: string[]) {
  exportCsv(rows, columns, `试运行输出_${stamp()}.csv`)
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

/** 功能区工具按钮。快捷键和扩展说明放在悬停标题。 */
function RibbonTool({
  icon,
  label,
  onClick,
  hint,
  disabled,
  danger,
  primary,
  active,
  testid,
  title,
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
  /** E2E 冒烟定位用 */
  testid?: string
  /** 自定义 title 提示（默认：label（hint）或 label） */
  title?: string
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      data-testid={testid}
      aria-pressed={active}
      title={title ?? (hint ? `${label}（${hint}）` : label)}
      className={`inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border px-2.5 text-[13px] font-medium transition-colors duration-150 motion-reduce:transition-none active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-35 disabled:active:scale-100 ${
        active
          ? 'border-[var(--border-accent)] bg-[var(--accent-soft)] text-[var(--text-info)] hover:bg-[color-mix(in_srgb,var(--accent)_18%,transparent)]'
          : primary
            ? 'btn-primary border-transparent text-white'
            : danger
              ? 'border-transparent text-[var(--text-danger)] hover:border-[var(--danger)]/40 hover:bg-[var(--danger-soft)] active:bg-[var(--danger)]/15'
              : 'border-transparent text-[var(--text-2)] hover:border-[var(--border-strong)] hover:bg-[var(--bg3)] active:bg-[var(--border)]'
      }`}
    >
      <span className={`text-[var(--text-2)] ${active ? '!text-[var(--text-info)]' : primary ? '!text-white/95' : danger ? '!text-[var(--text-danger)]' : ''}`}>{icon}</span>
      <span className="whitespace-nowrap leading-none">{label}</span>
    </button>
  )
}

/** 功能区分组：竖分隔线（Office 的「组」概念，不写字避免竖排文字） */
function RibbonGroup({ children }: { children: ReactNode }) {
  return <div className="flex h-8 shrink-0 items-center gap-1 border-r border-(--border) pr-2 last:border-r-0">{children}</div>
}

/* 功能区图标（14px 线性图标，无 emoji） */
const RI = ({ d, extra }: { d: string; extra?: string }) => (
  <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden>
    <path d={d} stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" {...(extra ? { opacity: extra } : {})} />
  </svg>
)

const RIBBON_ICONS: Record<string, ReactNode> = {
  save: <RI d="M3 2h8l2 2v10H3z M11 2v4H5V2 M5 14v-4h6v4" />,
  copy: <RI d="M5 5h9v9H5z M2 11V2h9" />,
  export: <RI d="M8 2v8 M5 7l3 3 3-3 M2 13h12" />,
  import: <RI d="M8 2v8 M5 7l3-3 3 3 M2 13h12" />,
  reuse: <RI d="M2 3h9l-2-2m2 2L9 5 M14 13H5l2 2m-2-2 2-2 M2 6v6h1 M14 10V4h-1" />,
  image: <RI d="M2 3h12v10H2z M4.5 10.5l2.5-3 2.5 3 M10.5 10.5l-1-1.5-1.5 1.5 M11 6.5h.01" />,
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
  eye: <RI d="M1.5 8s2.5-5 6.5-5 6.5 5 6.5 5-2.5 5-6.5 5S1.5 8 1.5 8z M8 10a2 2 0 100-4 2 2 0 000 4z" />,
  /* Run25-A：分支「是/否」连线标签（小标签图标） */
  tag: <RI d="M2 2h7l7 7-7 7-7-7z M6.5 6.5h.01" />,
  book: <RI d="M2 2h4a3 3 0 013 3v9a3 3 0 00-3-3H2z M14 2h-4a3 3 0 00-3 3v9a3 3 0 013-3h4z" />,
  db: <RI d="M2 4c0-1.1 2.7-2 6-2s6 .9 6 2-2.7 2-6 2-6-.9-6-2z M2 4v8c0 1.1 2.7 2 6 2s6-.9 6-2V4 M2 8c0 1.1 2.7 2 6 2s6-.9 6-2" />,
  // Run 13：测试用例（烧瓶）/ Webhook（节点与钩子）
  vial: <RI d="M6 2h4 M7 2v5L3 13a2 2 0 002 2h6a2 2 0 002-2L9 7V2 M5 11h6" />,
  webhook: <RI d="M8 13a3 3 0 100-6 3 3 0 000 6z M8 13v3 M5.5 11L3 13 M11 9l4-4 M13 5h2v2" />,
  group: <RI d="M3 3h10v10H3z M6 6h4v4H6z M2 14h2 M14 14h-2" />,
  align: <RI d="M2 8h12 M8 2l4 6-4 6" />,
  // Run22-C：等距分布（双向箭头向两端展开）
  distribute: <RI d="M2 5h12 M2 11h12 M5 3L2 5l3 2 M11 9l3 2-3 2" />,
  sublayout: <RI d="M3 3h4v4H3z M9 3h4v4H9z M3 9h4v4H3z M9 9h4v4H9z M13 13l2 2M15 13l-2 2" />,
  // E4：AI 生成（四角星）
  sparkles: <RI d="M8 1.5L9.8 6.2 14.5 8 9.8 9.8 8 14.5 6.2 9.8 1.5 8z M13 1.5l.9 2.1 2.1.9-2.1.9-.9 2.1-.9-2.1-2.1-.9 2.1-.9z" />,
  // F1：体检（心电图脉冲）
  health: <RI d="M1.5 12h3l1.5-6 3 9 1.5-5h3.5" />,
  // Run25-B：全屏编辑（四角向外扩张箭头）
  fullscreen: <RI d="M3 6V3h3 M13 3h3v3 M3 10v3h3 M13 13h3v-3" />,
  // Run38-E：存为模板（文档 + 加号）
  template: <RI d="M3 2h7l3 3v9H3z M10 2v3h3 M7 9v4 M5 11h4" />,
}
/* ============ 空画布模板（问题7：一键生成骨架） ============ */

/* ============ Run 13：测试用例集弹窗（保存参数集 + 期望输出，一键回归） ============ */

/** Run49-D：运行历史入口图标（时钟回卷，同 lucide history；DataSourcesPage 同款） */
const IconHistory = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
    <path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" />
    <path d="M3 3v5h5" />
    <path d="M12 7v5l4 2" />
  </svg>
)

/** Run50-D：复制用例入口图标（双层方块，同 lucide copy；与「历史」图标同区域） */
const IconCopy = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
    <rect width="14" height="14" x="8" y="8" rx="2" ry="2" />
    <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" />
  </svg>
)

/** Run54-B：编辑用例入口图标（铅笔，同 lucide pencil；与历史/复制图标同区域） */
const IconEdit = ({ className = '' }: { className?: string }) => (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
    <path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z" />
    <path d="m15 5 4 4" />
  </svg>
)

type TestCaseItem = {
  id: number
  name: string
  params: Record<string, any>
  expected: any
  created_at: string | null
  /** W3：最近一次运行结果（null = 从未跑过；false = 上次失败） */
  last_pass: boolean | null
  last_run_at: string | null
}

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
  /* ---------- Run45-C：用例集导出 / 导入（跨实例迁移 JSON） ---------- */
  const [importing, setImporting] = useState(false)
  const importFileRef = useRef<HTMLInputElement>(null)
  /* ---------- Run47-E：批量管理（多选/全选/批量删除/清空，二次确认） ---------- */
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [confirmBatch, setConfirmBatch] = useState(false)
  const [confirmClear, setConfirmClear] = useState(false)
  const [bulking, setBulking] = useState(false)
  const selectAllRef = useRef<HTMLInputElement>(null)
  /* ---------- Run49-D：运行历史（单用例「历史」按钮 / 回归汇总条点开聚合历史） ---------- */
  const [historyCase, setHistoryCase] = useState<TestCaseItem | null>(null) // 单用例历史弹窗目标（null = 未打开）
  const [historyRuns, setHistoryRuns] = useState<TestCaseRun[] | null>(null) // null = 加载中
  const [historyErr, setHistoryErr] = useState('')
  const [flowHistoryOpen, setFlowHistoryOpen] = useState(false) // 回归汇总条 → 按流程聚合历史
  const [flowHistoryRuns, setFlowHistoryRuns] = useState<(TestCaseRun & { case_name: string })[] | null>(null)
  const [flowHistoryErr, setFlowHistoryErr] = useState('')
  /* ---------- Run50-D：复制用例（单条足够；复制中禁用该行按钮防重复点击） ---------- */
  const [duping, setDuping] = useState<number | null>(null)
  /* ---------- Run54-B：编辑用例（改名/改参数/改期望，PATCH /api/testcases/{id}） ---------- */
  const [editCase, setEditCase] = useState<TestCaseItem | null>(null) // 编辑目标（null = 未打开）
  const [editName, setEditName] = useState('')
  const [editParamsText, setEditParamsText] = useState('')
  const [editExpectedText, setEditExpectedText] = useState('')
  const [editErr, setEditErr] = useState('')
  const [editSaving, setEditSaving] = useState(false)
  /* ---------- Run53-A：采纳实际输出为期望——单用例运行结果展示区 + 内联确认态 ---------- */
  const [lastRun, setLastRun] = useState<{ id: number; name: string; pass: boolean; detail?: string; error?: string; actual?: any } | null>(null)
  /** 内联确认武装：null=未武装；'single'=单用例结果区的按钮；{row: id}=回归明细某行 */
  const [acceptArm, setAcceptArm] = useState<null | 'single' | { row: number }>(null)
  /** 已采纳过的用例 id 集合（采纳后该行按钮隐藏，避免重复覆盖提示） */
  const [acceptedIds, setAcceptedIds] = useState<Set<number>>(new Set())
  /* ---------- Run54-A：用例列表搜索 + 结果筛选（纯前端过滤，零后端改动） ---------- */
  /** 搜索框即时值（防抖生效前先展示）；debouncedSearch 为 300ms 防抖后的生效词 */
  const [search, setSearch] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  /** 结果筛选 tab：全部 / 通过 / 失败 / 从未跑过（last_pass: true=通过, false=失败, null=从未跑过） */
  const [resultFilter, setResultFilter] = useState<'all' | 'passed' | 'failed' | 'never'>('all')
  const searchInputRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  /* ---------- Run54-D：回归失败项一键重跑（汇总条「重跑失败 N 项」逐条重跑） ---------- */
  const [rerunning, setRerunning] = useState(false)
  const [rerunDone, setRerunDone] = useState(0) // 重跑进度（已尝试项数，成功失败都计入）
  /* ---------- Run56-D：执行选中（N）——勾选部分用例逐条执行（想跑哪个跑哪个，无需全量回归） ---------- */
  const [executing, setExecuting] = useState(false)
  const [execDone, setExecDone] = useState(0) // 执行进度（已尝试项数，成功失败都计入）
  const [execTotal, setExecTotal] = useState(0) // 本次执行批次总数（进度分母，不随执行中勾选变化）

  const load = async () => {
    setErr('')
    try {
      setCases(await testcaseApi.list(flowId))
      setSelected(new Set()) // 列表刷新后清空选中（被删行不再存在）
    } catch (e: any) {
      setErr(e.message || '加载失败')
    }
  }
  useEffect(() => {
    load()
  }, [flowId])

  /* ---------- Run54-A：搜索防抖 300ms（≥1 字生效；清空即时恢复不等防抖） ---------- */
  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search), 300)
    return () => clearTimeout(t)
  }, [search])

  /** 筛选态标记：搜索词非空 或 非「全部」tab（空态「清除搜索与筛选」按钮判断依据） */
  const filtering = search.trim() !== '' || resultFilter !== 'all'
  /** 生效搜索词（trim + 小写，空串 = 全量） */
  const searchTerm = debouncedSearch.trim().toLowerCase()
  /** 过滤链：名称子串（大小写不敏感）→ 结果状态，AND 叠加 */
  const filteredCases = useMemo(() => {
    const rows = cases ?? []
    return rows.filter((c) => {
      if (searchTerm && !c.name.toLowerCase().includes(searchTerm)) return false
      if (resultFilter === 'passed' && c.last_pass !== true) return false
      if (resultFilter === 'failed' && c.last_pass !== false) return false
      if (resultFilter === 'never' && c.last_pass !== null && c.last_pass !== undefined) return false
      return true
    })
  }, [cases, searchTerm, resultFilter])

  /** Run54-A：搜索/筛选变化时选中集只保留可见行（批量删除在筛选态下只删可见选中行） */
  useEffect(() => {
    setSelected((prev) => {
      const visible = new Set(filteredCases.map((c) => c.id))
      const next = new Set([...prev].filter((id) => visible.has(id)))
      return next.size === prev.size ? prev : next
    })
  }, [filteredCases])

  /** Run54-A：切换筛选/搜索后列表回第一屏 */
  useEffect(() => {
    listRef.current?.scrollTo({ top: 0 })
  }, [resultFilter, debouncedSearch])

  /** Run54-A：清空搜索（Esc / × 用；即时生效不等防抖） */
  const clearSearch = () => {
    setSearch('')
    setDebouncedSearch('')
  }
  /** Run54-A：清空搜索与筛选（无命中空态按钮用，恢复全量） */
  const clearSearchAndFilter = () => {
    clearSearch()
    setResultFilter('all')
  }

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
      // Run53-A：带 includeActual —— 失败行带实际输出，「更新期望」可一键采纳
      const r = await testcaseApi.runAll(flowId, true)
      setResult(r)
      flash(true, `回归完成：${r.passed}/${r.total} 通过`)
      await load() // W3：结果已落库，刷新列表让「上次结果」徽标即时更新
    } catch (e: any) {
      setErr(e.message || '回归失败')
    } finally {
      setRegressing(false)
    }
  }

  const runOne = async (id: number) => {
    setErr('')
    try {
      // Run53-A：带 includeActual —— 失败且非执行错误时展示「更新期望」按钮
      const r = await testcaseApi.run(id, true)
      setLastRun(r)
      const label = r.pass ? '通过' : `失败：${r.detail || r.error || ''}`
      flash(r.pass, `用例「${r.name}」${label}`)
      await load() // W3：结果已落库，刷新列表让「上次结果」徽标即时更新
    } catch (e: any) {
      setErr(e.message || '运行失败')
    }
  }

  /* ---------- Run54-D：回归失败项一键重跑（逐条调 run 接口，单条失败不中断） ---------- */
  const rerunFailed = async () => {
    if (rerunning || !result) return
    // 失败项来源 = 最近一次 runAll/runOne 的 result.results 中 pass=false 的行（含 case id）
    const failedIds = result.results.filter((r) => !r.pass).map((r) => r.id)
    if (failedIds.length === 0) return
    setRerunning(true)
    setRerunDone(0)
    setErr('')
    try {
      const merged = [...result.results]
      let pass = 0
      let last: any = null
      for (const id of failedIds) {
        try {
          // Run53-A：带 includeActual —— 重跑后失败行仍可「更新期望」
          const r = await testcaseApi.run(id, true)
          last = r
          const idx = merged.findIndex((x) => x.id === id)
          if (idx >= 0) merged[idx] = r
          if (r.pass) pass++
        } catch (e: any) {
          // 单条失败不中断后续：保留原失败结果，收集错误继续重跑
          setErr((prev) => prev || `重跑部分失败：${(e as any).message || '未知错误'}`)
        } finally {
          setRerunDone((n) => n + 1)
        }
      }
      // 汇总条按逐项结果合并更新（重新 runAll 太重；total 不变，passed/failed 重算）
      setResult({
        total: merged.length,
        passed: merged.filter((r) => r.pass).length,
        failed: merged.filter((r) => !r.pass).length,
        results: merged,
      })
      if (last) setLastRun(last) // 运行结果区同步最后一项结果（与单用例运行一致）
      flash(pass === failedIds.length, `重跑完成：${pass}/${failedIds.length} 失败项已通过`)
      await load() // W3：结果已落库，刷新列表让「上次结果」徽标即时更新
    } catch (e: any) {
      setErr(e.message || '重跑失败')
    } finally {
      setRerunning(false)
    }
  }

  /* ---------- Run56-D：执行选中（N）——仅执行勾选的用例（逐条调 run 接口，单条失败不中断） ---------- */
  const runSelected = async () => {
    if (executing || regressing || rerunning || selected.size === 0) return
    // Run54-A 语义：选中集 ⊆ 可见行（搜索/筛选态下只执行可见选中行）
    const ids = [...selected]
    const total = ids.length
    setExecuting(true)
    setExecDone(0)
    setExecTotal(total)
    setErr('')
    try {
      const merged: any[] = []
      let pass = 0
      let last: any = null
      for (const id of ids) {
        try {
          // Run53-A：带 includeActual —— 失败行带实际输出，可「更新期望」一键闭环
          const r = await testcaseApi.run(id, true)
          last = r
          merged.push(r)
          if (r.pass) pass++
        } catch (e: any) {
          // 单条失败不中断后续：以执行错误行占位（未产生 run 记录），收集错误继续执行
          const c = (cases ?? []).find((x) => x.id === id)
          merged.push({ id, name: c?.name ?? `用例 #${id}`, pass: false, error: (e as any).message || '未知错误' })
          setErr((prev) => prev || `执行部分失败：${(e as any).message || '未知错误'}`)
        } finally {
          setExecDone((n) => n + 1)
        }
      }
      // 汇总条按本次执行批次重建（同 runAll 语义：汇总 = 最近一次执行批次）
      setResult({
        total: merged.length,
        passed: merged.filter((r) => r.pass).length,
        failed: merged.filter((r) => !r.pass).length,
        results: merged,
      })
      if (last) setLastRun(last) // 运行结果区同步最后一项结果（与单用例运行一致）
      flash(pass === total, `执行完成：${pass}/${total} 选中用例已通过`)
      await load() // W3：结果已落库，刷新列表让「上次结果」徽标即时更新（并清空选中）
    } catch (e: any) {
      setErr(e.message || '执行失败')
    } finally {
      setExecuting(false)
    }
  }

  /* ---------- Run53-A：采纳本次实际输出为期望（回归失败一键闭环） ---------- */
  /** 内联确认：第一次点击「更新期望」武装（按钮变「确认覆盖？」），第二次执行；点其他行自动解除 */
  const acceptActual = async (caseId: number, name: string) => {
    setAcceptArm(null)
    try {
      const r = await testcaseApi.acceptActual(caseId)
      const rows = Array.isArray(r.expected?.records) ? r.expected.records.length : r.expected?.count ?? 0
      setAcceptedIds((prev) => new Set(prev).add(caseId))
      flash(true, `已用本次实际输出更新「${name}」的期望（${rows} 行），下次回归将以新期望对比`)
      await load() // 期望摘要（期望行数列）即时更新
    } catch (e: any) {
      setErr(e.message || '更新期望失败')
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

  /* ---------- Run50-D：复制用例——复制为「{原名} 副本」，params/expected 深拷贝 ---------- */
  const duplicateCase = async (c: TestCaseItem) => {
    setDuping(c.id)
    setErr('')
    try {
      const row = await testcaseApi.duplicate(flowId, c.id)
      flash(true, `已复制用例「${row.name}」，可基于副本调整参数/期望派生新断言`)
      await load() // 新副本行立即出现（独立行，可运行/删除/继续复制）
    } catch (e: any) {
      setErr(e.message || '复制失败')
    } finally {
      setDuping(null)
    }
  }

  /* ---------- Run54-B：编辑用例——改名/改参数/改期望（PATCH /api/testcases/{id}） ---------- */
  const openEdit = (c: TestCaseItem) => {
    setEditCase(c)
    setEditName(c.name)
    setEditParamsText(JSON.stringify(c.params || {}, null, 2))
    // 期望 null = 无期望：显示为空；保存时留空即清空期望
    setEditExpectedText(c.expected == null ? '' : JSON.stringify(c.expected, null, 2))
    setEditErr('')
  }

  const saveEdit = async () => {
    if (!editCase) return
    const n = editName.trim()
    if (!n) {
      setEditErr('请输入用例名称')
      return
    }
    // 参数 JSON 解析（同创建用例口径：必须为 JSON 对象；空/空对象允许）
    let params: Record<string, any> = {}
    const paramsText = editParamsText.trim()
    if (paramsText) {
      try {
        const parsed = JSON.parse(paramsText)
        if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
          setEditErr('参数必须是 JSON 对象（如 {"a": 1}），数组/标量不允许')
          return
        }
        params = parsed
      } catch (e: any) {
        setEditErr(`参数 JSON 解析失败：${e.message}`)
        return
      }
    }
    // 期望 JSON：留空 = 清空期望（expected=null 落库）；否则须为合法 JSON
    let expected: any = null
    const expectedText = editExpectedText.trim()
    if (expectedText) {
      try {
        expected = JSON.parse(expectedText)
      } catch (e: any) {
        setEditErr(`期望 JSON 解析失败：${e.message}`)
        return
      }
    }
    setEditSaving(true)
    setEditErr('')
    try {
      await testcaseApi.patch(editCase.id, { name: n, params, expected })
      flash(true, `已更新用例「${n}」`)
      setEditCase(null) // 保存成功即关闭弹窗（取消/关闭不落库）
      await load() // 刷新列表：新名称/参数/期望行数即时可见
    } catch (e: any) {
      flash(false, `保存失败：${e.message}`) // 透出后端 detail（如「用例名称不能为空」）
    } finally {
      setEditSaving(false)
    }
  }

  /* ---------- Run47-E：批量管理（多选/全选/批量删除/清空） ---------- */
  const toggleCase = (id: number) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  /** Run54-A：全选只作用于当前可见行（筛选态下不勾选被过滤行；选中集始终 ⊆ 可见行） */
  const toggleAll = () => {
    setSelected((prev) => {
      if (prev.size === filteredCases.length && prev.size > 0) return new Set()
      return new Set(filteredCases.map((c) => c.id))
    })
  }

  // 全选 checkbox 的 indeterminate 态（部分选中时显示横杠；筛选态基于可见行）
  useEffect(() => {
    const el = selectAllRef.current
    if (!el) return
    el.indeterminate = selected.size > 0 && selected.size < filteredCases.length
  }, [selected, filteredCases])

  const batchDelete = async () => {
    setBulking(true)
    setErr('')
    try {
      const ids = [...selected]
      const r = await testcaseApi.batchDelete(flowId, ids)
      const skipped = r.skipped.length
      if (skipped > 0) {
        const reasons = [...new Set(r.skipped.map((s) => (s.reason === 'not_found' ? '不存在' : '越权')))]
        flash(true, `批量删除：已删除 ${r.deleted} 个，跳过 ${skipped} 个（${reasons.join('、')}）`)
      } else {
        flash(true, `已批量删除 ${r.deleted} 个用例`)
      }
      await load() // 删除后刷新列表 + 清空选中
    } catch (e: any) {
      setErr(e.message || '批量删除失败')
    } finally {
      setBulking(false)
      setConfirmBatch(false)
    }
  }

  const clearAll = async () => {
    setBulking(true)
    setErr('')
    try {
      const r = await testcaseApi.clearAll(flowId)
      flash(true, `已清空全部测试用例（${r.deleted} 个），可重新导入/重建`)
      await load()
    } catch (e: any) {
      setErr(e.message || '清空失败')
    } finally {
      setBulking(false)
      setConfirmClear(false)
    }
  }

  /* ---------- Run49-D：运行历史（单用例 / 按流程聚合） ---------- */
  const openCaseHistory = async (c: TestCaseItem) => {
    setHistoryCase(c)
    setHistoryRuns(null)
    setHistoryErr('')
    try {
      setHistoryRuns(await testcaseApi.runs(c.id))
    } catch (e: any) {
      setHistoryErr(e.message || '历史加载失败')
    }
  }

  const openFlowHistory = async () => {
    setFlowHistoryOpen(true)
    setFlowHistoryRuns(null)
    setFlowHistoryErr('')
    try {
      const r = await testcaseApi.flowRuns(flowId)
      setFlowHistoryRuns(r.runs)
    } catch (e: any) {
      setFlowHistoryErr(e.message || '历史加载失败')
    }
  }

  /** 历史行渲染（单用例弹窗 / 聚合弹窗共用）：成败色点 + 行数/耗时 + 错误摘要 */
  const renderRunRow = (h: TestCaseRun & { case_name?: string }) => (
    <div
      key={h.id}
      data-testid={`tc-run-${h.id}`}
      data-state={h.pass ? 'ok' : 'fail'}
      className={`rounded-md border px-2.5 py-2 ${
        h.pass
          ? 'border-[var(--border)] bg-[var(--bg-card)]'
          : 'border-[rgba(239,68,68,0.35)] bg-[rgba(239,68,68,0.06)]'
      }`}
    >
      <div className="flex items-center gap-2">
        <span className={`h-2 w-2 shrink-0 rounded-full ${h.pass ? 'bg-[var(--ok)]' : 'bg-[var(--danger)]'}`} />
        <span className={`text-[11px] font-medium ${h.pass ? 'text-[var(--text-ok)]' : 'text-[var(--text-danger)]'}`}>
          {h.pass ? '通过' : '失败'}
        </span>
        {h.case_name && <span className="min-w-0 truncate text-[11px] text-[var(--text-2)]">{h.case_name}</span>}
        <span className="ml-auto shrink-0 text-[11px] text-[var(--text-2)]">{h.created_at ? fmtTime(h.created_at) : '—'}</span>
      </div>
      <div className="mt-1 flex items-center gap-2 text-[10px] text-[var(--text-3)]">
        <span>{h.row_count} 行</span>
        <span>·</span>
        <span>{h.duration_ms} ms</span>
        <span>·</span>
        <span className="truncate" title={`参数：${JSON.stringify(h.params || {})}`}>
          参数：{Object.keys(h.params || {}).join(', ') || '（无）'}
        </span>
      </div>
      {h.error && (
        <div className="mt-1 break-all font-mono text-[11px] leading-relaxed text-[var(--text-danger)]">{h.error}</div>
      )}
    </div>
  )

  /* ---------- Run45-C：导出 JSON（blob 下载，文件名 {flow}_{ts}_testcases.json） ---------- */
  const exportJson = async () => {
    setErr('')
    try {
      const data = await testcaseApi.exportJson(flowId)
      const safeName = (data.flow_name || `flow${flowId}`).replace(/[\\/:*?"<>|]/g, '_')
      const ts = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${safeName}_${ts}_testcases.json`
      a.click()
      URL.revokeObjectURL(url)
      flash(true, `已导出 ${data.cases.length} 个用例（${a.download}），可在其他实例导入恢复`)
    } catch (e: any) {
      setErr(e.message || '导出失败')
    }
  }

  /* ---------- Run45-C：导入 JSON（文件选择 → 解析校验 → 结果提示 → 刷新列表） ---------- */
  const onImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = '' // 允许重复选择同一文件
    if (!file) return
    setErr('')
    setImporting(true)
    try {
      const text = await file.text()
      let payload: any
      try {
        payload = JSON.parse(text)
      } catch (parseErr: any) {
        setErr(`导入失败：JSON 解析错误（${parseErr.message}）`)
        return
      }
      if (!payload || typeof payload !== 'object' || !Array.isArray(payload.cases)) {
        setErr('导入失败：文件格式不正确，缺少 cases 数组（请使用「导出 JSON」生成的文件）')
        return
      }
      const r = await testcaseApi.importCases(flowId, { cases: payload.cases })
      await load() // 先刷新列表（load 会清 err，结果提示放最后渲染）
      const summary = `导入完成：成功 ${r.imported} / 跳过 ${r.skipped} / 失败 ${r.errors.length}`
      if (r.errors.length > 0) {
        setErr(`${summary}（${r.errors.map((x) => `${x.name || '(未命名)'}：${x.reason}`).join('；')}）`)
      } else {
        flash(true, summary)
      }
    } catch (e: any) {
      setErr(e.message || '导入失败')
    } finally {
      setImporting(false)
    }
  }

  return (
    <Modal title="测试用例集（保存参数 + 期望输出，一键回归）" width={760} onClose={onClose}>
      <div className="space-y-3">
        <p className="text-xs text-[var(--text-3)]">
          把当前试运行参数和输出保存为「用例」；流程改动后用「一键回归」对比，任何行为变化立即暴露。
        </p>
        {err && <div className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--text-danger)]">{err}</div>}

        {/* 保存当前试运行 */}
        <div className="flex gap-2 rounded-md border border-[var(--border)] bg-[var(--bg2)] p-3">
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
        <div className="flex items-center gap-2 text-[11px] text-[var(--text-3)]">
          <span>当前参数：{Object.keys(currentParams).length ? Object.keys(currentParams).join(', ') : '（无）'}</span>
          <span>·</span>
          <span>当前输出：{currentOutput?.count ?? 0} 条（保存后作为期望值）</span>
        </div>

        <div className="flex items-center gap-2">
          <button onClick={runAll} disabled={regressing || rerunning || executing || !cases?.length} className="btn btn-primary text-[11px]" data-testid="testcases-runall-btn">
            {regressing ? '回归中…' : `一键回归（${cases?.length ?? 0} 个用例）`}
          </button>
          {/* Run56-D：执行选中（N）——仅选中数>0 显示；逐条调 run 接口（Run54-A 语义：只跑可见选中行） */}
          {selected.size > 0 && (
            <button
              onClick={runSelected}
              disabled={executing || regressing || rerunning}
              className="btn px-2 py-1 text-[11px]"
              data-testid="testcases-run-selected"
              title={`逐条执行选中的 ${selected.size} 个用例（搜索/筛选态下仅执行可见选中行），失败行可「更新期望」`}
            >
              {executing ? `执行中…（${execDone}/${execTotal}）` : `执行选中（${selected.size}）`}
            </button>
          )}
          {/* Run47-E：批量管理——选中后批量删除（二次确认）；清空全部（二次确认） */}
          <button
            onClick={() => setConfirmBatch(true)}
            disabled={bulking || executing || selected.size === 0}
            className="btn px-2 py-1 text-[11px] text-[var(--text-danger)]"
            data-testid="testcases-batch-delete-btn"
            title={selected.size === 0 ? '先在列表勾选用例' : `删除选中的 ${selected.size} 个用例`}
          >
            批量删除{selected.size > 0 ? `（${selected.size}）` : ''}
          </button>
          <button
            onClick={() => setConfirmClear(true)}
            disabled={bulking || executing || !cases?.length}
            className="btn btn-ghost px-2 py-1 text-[11px] text-[var(--text-danger)]"
            data-testid="testcases-clear-all-btn"
            title="清空当前流程全部用例（导入重建前清理，二次确认）"
          >
            清空全部
          </button>
          {/* Run45-C：用例集导出/导入（跨实例迁移 JSON，回归资产可携带） */}
          <button onClick={exportJson} className="btn text-[11px]" data-testid="testcases-export-btn" title="导出全部用例为 JSON，可在其他实例导入恢复">
            导出 JSON
          </button>
          <button onClick={() => importFileRef.current?.click()} disabled={importing} className="btn text-[11px]" data-testid="testcases-import-btn" title="从导出的 JSON 文件批量导入（同名覆盖更新）">
            {importing ? '导入中…' : '导入 JSON'}
          </button>
          <input ref={importFileRef} type="file" accept=".json,application/json" className="hidden" data-testid="testcases-import-input" onChange={onImportFile} />
          {/* Run49-D：回归汇总条——可点开该流程聚合运行历史（最近 N 次，含各用例） */}
          {result && (
            <>
              <button
                onClick={openFlowHistory}
                className="shrink-0 rounded px-1.5 py-0.5 text-[11px] transition-colors hover:bg-[var(--bg-hover)]"
                data-testid="testcases-runall-summary"
                title="点击查看该流程最近运行历史"
              >
                <span className="text-[var(--text-ok)]">{result.passed} 通过</span>
                <span className="mx-1 text-[var(--text-3)]">/</span>
                <span className="text-[var(--text-danger)]">{result.failed} 失败</span>
                <span className="ml-1 text-[var(--text-3)]">共 {result.total} 个</span>
              </button>
              {/* Run54-D：回归失败项一键重跑——仅 result.failed > 0 时显示；逐条调 run 接口 */}
              {result.failed > 0 && (
                <button
                  onClick={rerunFailed}
                  disabled={rerunning || regressing || executing}
                  className="btn btn-ghost shrink-0 px-1.5 py-0.5 text-[11px] text-[var(--text-warn)]"
                  data-testid="testcases-rerun-failed"
                  title="按回归明细逐条重跑失败用例（单条失败不中断），完成后刷新列表与汇总"
                >
                  {rerunning ? `重跑中…（${rerunDone}/${result.failed}）` : `重跑失败 ${result.failed} 项`}
                </button>
              )}
            </>
          )}
        </div>

        {/* Run54-A：用例列表搜索 + 结果筛选（搜索 ≥1 字防抖 300ms；筛选与搜索 AND 叠加；纯前端零后端改动） */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-0 flex-1">
            <svg
              className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-[var(--text-3)]"
              width="12"
              height="12"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              aria-hidden
            >
              <circle cx="11" cy="11" r="7" />
              <path d="M21 21l-4.3-4.3" />
            </svg>
            <input
              ref={searchInputRef}
              data-testid="testcases-search"
              className={`input h-8 w-full pl-7 text-xs ${search ? 'pr-7' : ''}`}
              placeholder="搜索用例名称…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  if (search) e.stopPropagation() // Run54-A：输入中 Esc 只清搜索，不触发弹窗关闭
                  clearSearch()
                }
              }}
            />
            {search && (
              <button
                type="button"
                data-testid="testcases-search-clear"
                onClick={clearSearch}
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
          <Segmented
            value={resultFilter}
            onChange={setResultFilter}
            testIdPrefix="testcases-filter"
            options={[
              { value: 'all', label: '全部' },
              { value: 'passed', label: '通过' },
              { value: 'failed', label: '失败' },
              { value: 'never', label: '从未跑过' },
            ]}
          />
        </div>
        {/* Run54-A：筛选计数（仅筛选态显示） */}
        {filtering && (
          <div data-testid="testcases-filter-count" className="text-[10px] text-[var(--text-3)]">
            筛选出 {filteredCases.length} / 共 {cases?.length ?? 0} 个
          </div>
        )}

        {/* 用例列表 */}
        {cases === null &&
          (err ? <LoadError compact message={`用例加载失败：${err}`} onRetry={load} /> : <TableSkeleton rows={4} cols={3} />)}
        {cases !== null && cases.length === 0 && (
          <div className="rounded-md border border-dashed border-[var(--border)] p-6 text-center text-xs text-[var(--text-3)]">
            还没有用例。先点「试运行」，再用上方输入框保存当前参数与输出。
          </div>
        )}
        {/* Run54-A：搜索/筛选无命中空态——「清除搜索与筛选」一键恢复全量（仿 UsersPage Run24-E） */}
        {cases !== null && cases.length > 0 && filtering && filteredCases.length === 0 && (
          <div
            data-testid="testcases-search-empty"
            className="rounded-md border border-dashed border-[var(--border)] p-6 text-center text-xs text-[var(--text-3)]"
          >
            <div>
              没有匹配的用例{search.trim() && <>（名称不含「{search.trim()}」）</>}，试试其他关键词或筛选。
            </div>
            <button
              type="button"
              data-testid="testcases-search-clear-all"
              onClick={clearSearchAndFilter}
              className="mt-2 rounded border border-[var(--border)] bg-[var(--bg-hover)] px-2 py-1 text-[11px] text-[var(--text-2)] transition-colors hover:text-[var(--text)]"
            >
              清除搜索与筛选
            </button>
          </div>
        )}
        {cases !== null && cases.length > 0 && filteredCases.length > 0 && (
          <div ref={listRef} className="max-h-[40vh] overflow-y-auto rounded-md border border-[var(--border)]">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--border)] bg-[var(--bg2)] text-[10px] uppercase tracking-wider text-[var(--text-3)]">
                  <th className="w-8 px-2 py-2">
                    {/* Run47-E：全选（部分选中显示 indeterminate 横杠）；Run54-A：仅作用于可见行 */}
                    <input
                      ref={selectAllRef}
                      type="checkbox"
                      checked={filteredCases.length > 0 && selected.size === filteredCases.length}
                      onChange={toggleAll}
                      data-testid="testcases-select-all"
                      className="accent-[var(--primary)]"
                      title="全选/取消全选（当前筛选可见行）"
                    />
                  </th>
                  <th className="px-3 py-2 font-medium">用例</th>
                  <th className="px-3 py-2 font-medium">参数</th>
                  <th className="px-3 py-2 font-medium">期望行数</th>
                  <th className="px-3 py-2 font-medium">上次结果</th>
                  <th className="px-3 py-2 font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {filteredCases.map((c) => (
                  <tr key={c.id} className={`border-b border-[var(--border)] last:border-0 ${selected.has(c.id) ? 'bg-[var(--primary)]/5' : ''}`}>
                    <td className="px-2 py-2">
                      <input
                        type="checkbox"
                        checked={selected.has(c.id)}
                        onChange={() => toggleCase(c.id)}
                        data-testid={`testcases-check-${c.id}`}
                        className="accent-[var(--primary)]"
                      />
                    </td>
                    <td className="max-w-[160px] truncate px-3 py-2" title={c.name}>
                      {c.name}
                    </td>
                    <td className="max-w-[200px] truncate px-3 py-2 font-mono text-[10px] text-[var(--text-2)]" title={JSON.stringify(c.params)}>
                      {Object.keys(c.params || {}).join(', ') || '—'}
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px] text-[var(--text-2)]">
                      {Array.isArray(c.expected) ? c.expected.length : c.expected?.count ?? '—'}
                    </td>
                    {/* W3：上次结果徽标 —— 通过绿 / 失败红 / 从未跑过灰（复用 MonitorPage 状态徽标样式） */}
                    <td className="whitespace-nowrap px-3 py-2">
                      {c.last_pass === null || c.last_pass === undefined ? (
                        <span className="badge">从未跑过</span>
                      ) : (
                        <>
                          <span className={`badge ${c.last_pass ? 'badge-green' : 'badge-red'}`}>
                            {c.last_pass ? '通过' : '失败'}
                          </span>
                          <span className="ml-1.5 text-[10px] text-[var(--text-3)]" title={c.last_run_at ?? undefined}>
                            {fmtRelative(c.last_run_at, '')}
                          </span>
                        </>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2">
                      <button onClick={() => runOne(c.id)} className="btn px-2 py-1 text-[10px]" data-testid={`testcases-run-${c.id}`}>
                        运行
                      </button>
                      {/* Run54-B：编辑用例——改名/改参数/改期望（PATCH；后端不动 last_pass/last_run_at） */}
                      <button
                        onClick={() => openEdit(c)}
                        className="btn btn-ghost px-1.5 py-1 text-[10px]"
                        data-testid={`testcases-edit-${c.id}`}
                        title="编辑用例：改名 / 改参数 / 改期望"
                        aria-label={`编辑用例「${c.name}」`}
                      >
                        <IconEdit className="!h-3 !w-3" />
                      </button>
                      {/* Run49-D：运行历史（最近 20 次，倒序；成败/行数/耗时/错误摘要） */}
                      <button
                        onClick={() => openCaseHistory(c)}
                        className="btn btn-ghost px-1.5 py-1 text-[10px]"
                        data-testid={`testcases-history-${c.id}`}
                        title="查看该用例最近运行历史"
                        aria-label={`查看用例「${c.name}」运行历史`}
                      >
                        <IconHistory className="!h-3 !w-3" />
                      </button>
                      {/* Run50-D：复制用例——「{原名} 副本」快速派生相似断言（重名允许） */}
                      <button
                        onClick={() => duplicateCase(c)}
                        disabled={duping === c.id}
                        className="btn btn-ghost px-1.5 py-1 text-[10px]"
                        data-testid={`testcases-dup-${c.id}`}
                        title="复制该用例为「{原名} 副本」（参数/期望深拷贝），快速派生相似断言"
                        aria-label={`复制用例「${c.name}」`}
                      >
                        <IconCopy className="!h-3 !w-3" />
                      </button>
                      <button onClick={() => removeCase(c.id)} className="btn btn-ghost px-2 py-1 text-[10px] text-[var(--text-danger)]">
                        删除
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {/* Run53-A：单用例运行结果展示区——失败（非执行错误）且有实际输出时，
            提供「更新期望（采用本次实际输出）」二次确认按钮（一键闭环） */}
        {lastRun && (
          <div className="rounded-md border border-[var(--border)] bg-[var(--bg2)] p-3" data-testid="testcases-lastrun-result">
            <div className="label !mb-1.5">运行结果</div>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px]">
              <span className={lastRun.pass ? 'text-[var(--text-ok)]' : 'text-[var(--text-danger)]'}>{lastRun.pass ? '✓' : '✗'}</span>
              <span className="shrink-0 text-[var(--text)]">{lastRun.name}</span>
              {lastRun.error ? (
                <span className="truncate text-[var(--text-danger)]" title={lastRun.error}>{lastRun.error}</span>
              ) : (
                <span className="truncate text-[var(--text-2)]" title={lastRun.detail}>{lastRun.detail}</span>
              )}
              {/* 仅失败且非执行错误（actual 非空）时显示；执行错误隐藏 */}
              {!lastRun.pass && !lastRun.error && lastRun.actual != null && !acceptedIds.has(lastRun.id) && (
                acceptArm === 'single' ? (
                  <>
                    <span className="text-[10px] text-[var(--text-warn)]">将覆盖现有期望，再次点击确认</span>
                    <button
                      onClick={() => acceptActual(lastRun.id, lastRun.name)}
                      className="btn btn-danger px-2 py-0.5 text-[10px]"
                      data-testid="testcases-accept-confirm"
                    >
                      确认覆盖期望
                    </button>
                  </>
                ) : (
                  <button
                    onClick={() => setAcceptArm('single')}
                    className="btn px-2 py-0.5 text-[10px] text-[var(--text-warn)]"
                    data-testid="testcases-accept-single"
                    title="采用本次实际输出作为新期望（覆盖现有期望）"
                  >
                    更新期望（采用本次实际输出）
                  </button>
                )
              )}
            </div>
          </div>
        )}

        {/* 回归结果明细 */}
        {result && result.results.length > 0 && (
          <div className="rounded-md border border-[var(--border)] bg-[var(--bg2)] p-3">
            <div className="label !mb-1.5">回归明细</div>
            <div className="space-y-1">
              {result.results.map((r) => (
                <div key={r.id} className="flex items-baseline gap-2 text-[11px]">
                  <span className={r.pass ? 'text-[var(--text-ok)]' : 'text-[var(--text-danger)]'}>{r.pass ? '✓' : '✗'}</span>
                  <span className="shrink-0 text-[var(--text)]">{r.name}</span>
                  {r.error ? (
                    <span className="truncate text-[var(--text-danger)]" title={r.error}>{r.error}</span>
                  ) : (
                    <span className="truncate text-[var(--text-2)]" title={r.detail}>{r.detail}</span>
                  )}
                  {/* Run53-A：失败行「更新期望」内联按钮（二次点击确认；执行错误隐藏） */}
                  {!r.pass && !r.error && r.actual != null && !acceptedIds.has(r.id) && (
                    acceptArm !== 'single' && acceptArm?.row === r.id ? (
                      <button
                        onClick={() => acceptActual(r.id, r.name)}
                        className="btn btn-danger shrink-0 px-1.5 py-0.5 text-[10px]"
                        data-testid={`testcases-accept-row-${r.id}`}
                        title="将覆盖现有期望，再次点击确认"
                      >
                        确认覆盖期望
                      </button>
                    ) : (
                      <button
                        onClick={() => setAcceptArm({ row: r.id })}
                        className="btn shrink-0 px-1.5 py-0.5 text-[10px] text-[var(--text-warn)]"
                        data-testid={`testcases-accept-${r.id}`}
                        title="采用本次实际输出作为新期望（覆盖现有期望）"
                      >
                        更新期望
                      </button>
                    )
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Run47-E：批量删除 / 清空全部 二次确认弹窗 */}
        {confirmBatch && (
          <ConfirmDialog
            title="批量删除测试用例"
            message={
              <>
                确定删除选中的 <b>{selected.size}</b> 个测试用例？删除后不可恢复。
                越权 / 不存在的用例会被自动跳过。
              </>
            }
            confirmText="删除"
            danger
            onConfirm={batchDelete}
            onClose={() => setConfirmBatch(false)}
          />
        )}
        {confirmClear && (
          <ConfirmDialog
            title="清空全部测试用例"
            message={
              <>
                确定清空该流程全部 <b>{cases?.length ?? 0}</b> 个测试用例？此操作不可恢复，
                建议先「导出 JSON」备份（Run45-C 导入可恢复重建）。
              </>
            }
            confirmText="清空"
            danger
            onConfirm={clearAll}
            onClose={() => setConfirmClear(false)}
          />
        )}

        {/* Run49-D：单用例运行历史弹窗（同 DataSourcesPage 测试历史弹窗交互） */}
        {historyCase && (
          <Modal title={`运行历史：${historyCase.name}`} width={560} onClose={() => setHistoryCase(null)}>
            {historyErr ? (
              <div
                data-testid="tc-history-error"
                className="flex items-start gap-2 rounded-md border border-[rgba(239,68,68,0.35)] bg-[rgba(239,68,68,0.08)] px-3 py-2.5"
              >
                <div className="min-w-0">
                  <div className="text-[12px] font-medium text-[var(--text-danger)]">运行历史加载失败</div>
                  <div className="mt-0.5 break-all font-mono text-[11px] leading-relaxed text-[var(--text-danger)]">{historyErr}</div>
                </div>
              </div>
            ) : historyRuns === null ? (
              <TableSkeleton rows={4} cols={3} />
            ) : historyRuns.length === 0 ? (
              <div
                data-testid="tc-history-empty"
                className="rounded-md border border-dashed border-[var(--border)] p-6 text-center text-xs text-[var(--text-3)]"
              >
                还没有运行记录。点击「运行」或「一键回归」后，每次成功 / 失败都会记录在这里。
              </div>
            ) : (
              <div data-testid="tc-history-list" className="space-y-1.5">
                {historyRuns.map(renderRunRow)}
                <div className="pt-1 text-center text-[10px] text-[var(--text-3)]">
                  最近 {historyRuns.length} 次 · 历史只增不删，随用例删除一并清理
                </div>
              </div>
            )}
          </Modal>
        )}

        {/* Run49-D：按流程聚合的运行历史弹窗（回归汇总条点开；各用例最近运行混排倒序） */}
        {flowHistoryOpen && (
          <Modal title="运行历史（全部用例）" width={640} onClose={() => setFlowHistoryOpen(false)}>
            {flowHistoryErr ? (
              <div
                data-testid="tc-flow-history-error"
                className="flex items-start gap-2 rounded-md border border-[rgba(239,68,68,0.35)] bg-[rgba(239,68,68,0.08)] px-3 py-2.5"
              >
                <div className="min-w-0">
                  <div className="text-[12px] font-medium text-[var(--text-danger)]">运行历史加载失败</div>
                  <div className="mt-0.5 break-all font-mono text-[11px] leading-relaxed text-[var(--text-danger)]">{flowHistoryErr}</div>
                </div>
              </div>
            ) : flowHistoryRuns === null ? (
              <TableSkeleton rows={4} cols={3} />
            ) : flowHistoryRuns.length === 0 ? (
              <div
                data-testid="tc-flow-history-empty"
                className="rounded-md border border-dashed border-[var(--border)] p-6 text-center text-xs text-[var(--text-3)]"
              >
                还没有运行记录。点击「一键回归」后，每次各用例结果都会记录在这里。
              </div>
            ) : (
              <div data-testid="tc-flow-history-list" className="space-y-1.5">
                {flowHistoryRuns.map(renderRunRow)}
                <div className="pt-1 text-center text-[10px] text-[var(--text-3)]">
                  最近 {flowHistoryRuns.length} 次 · 历史只增不删，随用例删除一并清理
                </div>
              </div>
            )}
          </Modal>
        )}

        {/* Run54-B：编辑用例弹窗——改名/改参数/改期望（PATCH；取消/关闭不落库） */}
        {editCase && (
          <Modal
            title={`编辑用例：${editCase.name}`}
            width={560}
            stopKeyPropagation
            onClose={() => {
              if (!editSaving) setEditCase(null) // 保存中禁止关闭，防半途丢状态
            }}
          >
            <div className="space-y-3">
              <p className="text-xs text-[var(--text-3)]">
                修改后保存即生效；不影响上次运行结果（last_pass / last_run_at 保留，后端 PATCH 不动结果字段）。
              </p>
              {editErr && (
                <div className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--text-danger)]" data-testid="testcases-edit-err">
                  {editErr}
                </div>
              )}
              <div>
                <div className="label !mb-1.5">用例名称（必填）</div>
                <input
                  className="input w-full text-xs"
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  data-testid="testcases-edit-name"
                  placeholder="用例名称（如：默认参数、北上广过滤）"
                />
              </div>
              <div>
                <div className="label !mb-1.5">参数 JSON</div>
                <textarea
                  className="input min-h-[72px] w-full resize-y font-mono text-[11px]"
                  rows={4}
                  value={editParamsText}
                  onChange={(e) => setEditParamsText(e.target.value)}
                  data-testid="testcases-edit-params"
                  placeholder='{"city": "广州"}'
                />
                <div className="mt-1 text-[10px] text-[var(--text-3)]">
                  留空 = 空对象；须为合法 JSON 对象（数组/标量不允许，同创建用例口径）
                </div>
              </div>
              <div>
                <div className="label !mb-1.5">期望值 JSON</div>
                <textarea
                  className="input min-h-[72px] w-full resize-y font-mono text-[11px]"
                  rows={4}
                  value={editExpectedText}
                  onChange={(e) => setEditExpectedText(e.target.value)}
                  data-testid="testcases-edit-expected"
                  placeholder='与输出节点形状一致：{"records": [...], "count": N} 或裸列表；留空 = 清空期望'
                />
                <div className="mt-1 text-[10px] text-[var(--text-3)]">
                  原期望为空（null）时此处显示为空；留空保存即清空期望（下次回归无对比基线）
                </div>
              </div>
              <div className="flex justify-end gap-2 pt-1">
                <button
                  onClick={() => {
                    if (!editSaving) setEditCase(null)
                  }}
                  className="btn text-[11px]"
                  data-testid="testcases-edit-cancel"
                >
                  取消
                </button>
                <button onClick={saveEdit} disabled={editSaving} className="btn btn-primary text-[11px]" data-testid="testcases-edit-save">
                  {editSaving ? '保存中…' : '保存'}
                </button>
              </div>
            </div>
          </Modal>
        )}
      </div>
    </Modal>
  )
}

/* ============ Run 13：Webhook 触发链接弹窗 ============ */

/* Run58-C：Webhook 投递按天趋势迷你柱状图——每日 attempts 柱（失败红色底段 +
 * 成功绿色顶段堆叠），悬停 title 显示日期/次数/成功率/平均耗时；SVG 自绘零第三方
 * 依赖，风格对齐监控页 TrendBarChart（成功 #22c55e / 失败 #ef4444 同色板）。
 * daily 由后端按上海自然日分桶补零（无投递日 attempts=0 占位），柱位天然连续。 */
const TREND_OK = '#22c55e'
const TREND_FAIL = '#ef4444'

function WebhookTrendChart({ daily }: { daily: WebhookStats['daily'] }) {
  const total = daily.reduce((s, d) => s + d.attempts, 0)
  if (total === 0) {
    return (
      <div
        className="py-6 text-center text-[11px] text-[var(--text-3)]"
        data-testid="webhook-trend-empty"
      >
        该窗口内还没有投递记录，触发一次 Webhook 后趋势会出现在这里。
      </div>
    )
  }
  const W = 560
  const H = 96
  const padTop = 6
  const padBottom = 16
  const plotH = H - padTop - padBottom
  const max = Math.max(1, ...daily.map((d) => d.attempts))
  const slot = W / daily.length
  const barW = Math.min(26, slot * 0.62)
  const labelStep = daily.length > 14 ? 5 : 1
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className="h-24 w-full"
      role="img"
      aria-label="Webhook 投递按天趋势柱状图"
      data-testid="webhook-trend-chart"
    >
      {/* 水平参考线 50%（不另画 25/75，卡片紧凑） */}
      <line
        x1={0}
        x2={W}
        y1={padTop + plotH * 0.5}
        y2={padTop + plotH * 0.5}
        stroke="var(--border)"
        strokeWidth={1}
        strokeDasharray="2 3"
        opacity={0.45}
      />
      {daily.map((d, i) => {
        const x = i * slot + (slot - barW) / 2
        const h = d.attempts === 0 ? 0 : Math.max(3, (d.attempts / max) * plotH)
        const okH = d.attempts === 0 ? 0 : (d.success / d.attempts) * h
        const failH = d.attempts === 0 ? 0 : h - okH
        const rate = d.attempts ? (d.success / d.attempts) * 100 : 0
        return (
          <g
            key={d.date}
            data-testid={`webhook-trend-bar-${d.date}`}
            data-attempts={d.attempts}
            data-success={d.success}
            data-failed={d.failed}
          >
            {/* 悬停详情：日期/次数/成功率/平均耗时 */}
            <title>{`${d.date}\n投递 ${d.attempts} 次 · 成功 ${d.success} · 失败 ${d.failed}\n成功率 ${rate.toFixed(1)}% · 平均 ${d.avg_latency_ms} ms`}</title>
            {/* 空日占位轨道 */}
            {d.attempts === 0 && (
              <rect x={x} y={padTop} width={barW} height={plotH} rx={2} fill="var(--bg2)" opacity={0.55} />
            )}
            {/* 堆叠：失败(底) → 成功(顶)；段高 <1px 时舍弃（避免亚像素色条） */}
            {failH >= 1 && <rect x={x} y={padTop + plotH - failH} width={barW} height={failH} rx={1} fill={TREND_FAIL} />}
            {okH >= 1 && <rect x={x} y={padTop + plotH - failH - okH} width={barW} height={okH} rx={2} fill={TREND_OK} />}
            {i % labelStep === 0 && (
              <text x={x + barW / 2} y={H - 4} textAnchor="middle" fontSize={9} className="fill-[var(--text-3)]">
                {d.date.slice(5)}
              </text>
            )}
          </g>
        )
      })}
    </svg>
  )
}

function WebhookDialog({
  flowId,
  onClose,
  flash,
  currentParams,
}: {
  flowId: number
  onClose: () => void
  flash: (ok: boolean, text: string) => void
  /** M2：测试触发用的当前画布参数（打开弹窗时快照；画布被弹窗遮挡，期间不会变更） */
  currentParams: Record<string, unknown>
}) {
  const navigate = useNavigate()
  const [info, setInfo] = useState<WebhookInfo | null>(null)
  const [token, setToken] = useState<string | null>(null)
  /** L1：签名密钥明文（仅创建/轮换时显示一次） */
  const [secret, setSecret] = useState<string | null>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  /** M2：测试触发（轻量操作，无二次确认；busy 防连点） */
  const [triggering, setTriggering] = useState(false)
  const [triggerResult, setTriggerResult] = useState<{ ok: boolean; text: string } | null>(null)
  /** A4：破坏性操作（重新生成/撤销/轮换/撤销密钥/清除校验头）需二次确认 */
  const [confirm, setConfirm] = useState<'regenerate' | 'revoke' | 'rotate-secret' | 'revoke-secret' | 'clear-header' | null>(null)
  /* ---------- Run48-D：可选自定义校验请求头（URL token 防滥用加固） ---------- */
  const [hdrName, setHdrName] = useState('') // 校验头名称输入
  const [hdrValue, setHdrValue] = useState('') // 校验头值输入（留空 = 不修改，沿用原值）
  const [hdrEditing, setHdrEditing] = useState(false) // 已配置时展开编辑态
  const [hdrBusy, setHdrBusy] = useState(false)
  /* ---------- Run50-A：出站自定义请求头（目标系统鉴权：Authorization/Bearer 等） ---------- */
  const [chRows, setChRows] = useState<Array<[string, string]>>([]) // 编辑中的键值对行
  const [chEditing, setChEditing] = useState(false)
  const [chBusy, setChBusy] = useState(false)
  /* ---------- O2：投递记录（I3 后端 GET /webhook/deliveries 已就绪；Run26-B 分页加载更早） ---------- */
  const [deliveries, setDeliveries] = useState<WebhookDelivery[] | null>(null) // null = 未加载
  const [delivErr, setDelivErr] = useState('')
  const [delivBusy, setDelivBusy] = useState(false)
  /** Run26-B：投递总条数（hasMore = deliveries.length < delivTotal）+ 加载更早中标记 */
  const [delivTotal, setDelivTotal] = useState(0)
  const [delivLoadingMore, setDelivLoadingMore] = useState(false)
  const [expandedDelivId, setExpandedDelivId] = useState<number | null>(null)
  /** Run32-E：投递状态筛选 tab（all / success / failed），切换时重载第一页 */
  const [delivFilter, setDelivFilter] = useState<'all' | 'success' | 'failed'>('all')
  /** Run36-B：失败投递手动重试——确认弹窗目标 + 重试中按钮 loading 态（单条） */
  const [confirmRetryDelivId, setConfirmRetryDelivId] = useState<number | null>(null)
  const [retryingDelivId, setRetryingDelivId] = useState<number | null>(null)
  /* ---------- Run37-C：投递详情弹窗（条目可点击 → 请求体快照 + 响应片段原文） ---------- */
  const [detailDelivId, setDetailDelivId] = useState<number | null>(null)
  const [detail, setDetail] = useState<WebhookDeliveryDetail | null>(null) // null = 加载中
  const [detailErr, setDetailErr] = useState('')
  /* ---------- Run49-E：投递统计（健康度总览：成功率/耗时/24h 小计/熔断预警） ---------- */
  const [stats, setStats] = useState<WebhookStats | null>(null) // null = 未生成/加载失败
  /* ---------- Run58-C：按天趋势窗口（近 7/30 天；独立 Segmented，不联动监控页各卡） ---------- */
  const [trendDays, setTrendDays] = useState<'7' | '30'>('7')
  /** Run55-C：投递记录导出 CSV——导出中标记（防连点） */
  const [delivExporting, setDelivExporting] = useState(false)
  /** Run56-A：失败投递批量重试——多选（failed tab 可勾选失败未重试行）+ 工具栏
   * 「重试选中（N）」+ 二次确认；完成后刷新列表并清空选中 */
  const [selDelivIds, setSelDelivIds] = useState<Set<number>>(new Set())
  const [batchRetrying, setBatchRetrying] = useState(false)
  const [confirmBatchRetry, setConfirmBatchRetry] = useState(false)
  const delivSelectAllRef = useRef<HTMLInputElement>(null)

  const load = async () => {
    setErr('')
    try {
      setInfo(await webhookApi.info(flowId))
      void loadDeliveries()
      void loadStats()
    } catch {
      setInfo(null) // 404 = 尚未生成
      setDeliveries(null)
      setStats(null)
    }
  }
  useEffect(() => {
    load()
  }, [flowId])

  /** O2：投递日志分页（Run26-B）——offset=0 拉最新一页替换列表；offset>0 追加更早一页。
   *  Run32-E：filter 传入 status 筛选（'all' 不带参），切换 tab 时重载第一页。 */
  const loadDeliveries = async (offset = 0, filter: 'all' | 'success' | 'failed' = delivFilter) => {
    setDelivErr('')
    if (offset === 0) setDelivBusy(true)
    else setDelivLoadingMore(true)
    try {
      const r = await webhookApi.deliveries(flowId, {
        offset,
        limit: 20,
        status: filter === 'all' ? undefined : filter,
      })
      setDeliveries((prev) => (offset === 0 ? r.items : [...(prev ?? []), ...r.items]))
      setDelivTotal(r.total)
    } catch (e: any) {
      setDelivErr(e.message || '投递记录加载失败')
      if (offset === 0) setDeliveries([])
    } finally {
      setDelivBusy(false)
      setDelivLoadingMore(false)
    }
  }

  /** Run32-E：切换状态筛选 tab——重置展开项并重载第一页（Run56-A：离开 failed
   * tab 时清空批量选择，避免残留选中带进其它视图） */
  const switchDelivFilter = (f: 'all' | 'success' | 'failed') => {
    if (f === delivFilter) return
    setDelivFilter(f)
    setExpandedDelivId(null)
    setSelDelivIds(new Set())
    void loadDeliveries(0, f)
  }

  /** Run49-E：投递统计（成功率/耗时/24h 小计/熔断计数）——静默刷新，失败置空
   * （未生成 Webhook 时后端 404，统计条整体隐藏）。Run58-C：按 trendDays 窗口拉 daily。 */
  const loadStats = async () => {
    try {
      setStats(await webhookApi.stats(flowId, trendDays))
    } catch {
      setStats(null)
    }
  }
  /** Run58-C：7|30 天窗口切换 → 重拉统计（Segmented 独立窗口；initial 加载由 load()
   * 负责，此处只在窗口变化后补拉，避免打开弹窗时重复请求） */
  useEffect(() => {
    if (info) void loadStats()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [trendDays])

  /** Run56-A：可勾选的投递行——failed tab 下仅「失败且未重试」可选（成功/已重试不可选） */
  const selectableDelivRows = useMemo(
    () => (deliveries ?? []).filter((d) => d.status === 'failed' && !d.retried_at),
    [deliveries]
  )
  const allDelivSelected = selectableDelivRows.length > 0 && selDelivIds.size === selectableDelivRows.length
  /** Run56-A：全选 checkbox 的 indeterminate 态（部分选中时显示横杠，同 Run47-E 用例区） */
  useEffect(() => {
    if (delivSelectAllRef.current) {
      delivSelectAllRef.current.indeterminate = selDelivIds.size > 0 && selDelivIds.size < selectableDelivRows.length
    }
  }, [selDelivIds, selectableDelivRows])
  const toggleDelivSelect = (id: number) => {
    setSelDelivIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }
  const toggleAllDelivSelect = () => {
    setSelDelivIds(allDelivSelected ? new Set() : new Set(selectableDelivRows.map((d) => d.id)))
  }

  /** Run55-C：投递记录导出 CSV（归档/交接核对用）——调 export 端点拿 blob 触发
   * 浏览器下载（webhook_deliveries_{flow_id}.csv）；loading 防连点；成功 toast
   * 含行数（X-DataSail-Export-Rows 响应头，超 limit 截断时后端另带
   * X-DataSail-Export-Truncated=true，提示以「（截断）」区分）。 */
  const exportDeliveries = async () => {
    if (delivExporting) return
    setDelivExporting(true)
    try {
      const res = await webhookApi.exportCsv(flowId)
      const rows = Number(res.headers.get('x-datasail-export-rows') ?? 0)
      const truncated = res.headers.get('x-datasail-export-truncated') === 'true'
      await downloadFileCompat(await res.blob(), `webhook_deliveries_${flowId}.csv`)
      toast.success(truncated ? `已导出 ${rows} 条投递记录（超出上限已截断）` : `已导出 ${rows} 条投递记录`)
    } catch (e: any) {
      toast.error(e.message || '导出失败，请稍后再试')
    } finally {
      setDelivExporting(false)
    }
  }

  /** Run36-B：失败投递手动重试——确认后调端点，成功刷新第一页 + toast；
   * 失败（含 409 已重试/404）同样刷新列表，让「已重试」标记与按钮回到真实状态。 */
  const retryDelivery = async (deliveryId: number) => {
    setConfirmRetryDelivId(null)
    setRetryingDelivId(deliveryId)
    try {
      await webhookApi.retryDelivery(flowId, deliveryId)
      // Run56-A：单条重试成功后该行不再可选，从批量选中移除
      setSelDelivIds((prev) => {
        const next = new Set(prev)
        next.delete(deliveryId)
        return next
      })
      toast.success('重试成功，投递已重新执行')
    } catch (e: any) {
      toast.error(e.message || '重试失败，请稍后再试')
    } finally {
      setRetryingDelivId(null)
      await loadDeliveries(0)
      void loadStats() // Run49-E：重试成功会新增一条投递，统计同步刷新
    }
  }

  /** Run56-A：批量重试选中失败投递——二次确认后调批量端点；toast 报 retried/skipped；
   * 完成后刷新第一页（已重试标记/新增记录回到真实状态）+ 清空选中；失败同样刷新。 */
  const batchRetryDeliveries = async () => {
    setConfirmBatchRetry(false)
    const ids = [...selDelivIds]
    if (ids.length === 0) return
    setBatchRetrying(true)
    try {
      const r = await webhookApi.batchRetryDeliveries(flowId, ids)
      // Run56-A：toast 同时报告 retried/skipped（验收口径：正确报告两类计数）
      toast.success(`已重试 ${r.retried} 条投递，跳过 ${r.skipped.length} 条`)
    } catch (e: any) {
      toast.error(e.message || '批量重试失败，请稍后再试')
    } finally {
      setBatchRetrying(false)
      setSelDelivIds(new Set())
      await loadDeliveries(0)
      void loadStats() // Run49-E：批量重试会新增投递记录，统计同步刷新
    }
  }

  /** Run37-C：打开投递详情——拉取单条完整记录（请求体快照 + 响应片段原文）；
   * 失败展示错误并可重试（详情弹窗按需拉取，列表端点保持轻量）。 */
  const openDeliveryDetail = async (deliveryId: number) => {
    setDetailDelivId(deliveryId)
    setDetail(null)
    setDetailErr('')
    try {
      setDetail(await webhookApi.deliveryDetail(flowId, deliveryId))
    } catch (e: any) {
      setDetailErr(e.message || '投递详情加载失败')
    }
  }

  const create = async () => {
    setBusy(true)
    setErr('')
    try {
      // Run48-D：名称+值成对填写时随生成一并配置校验头（未填则不传，沿用旧配置）
      const name = hdrName.trim()
      // Run50-A：编辑区有非空键值对时随生成一并配置出站请求头（空值行剔除）
      const ch: Record<string, string> = {}
      for (const [k, v] of chRows) {
        const key = k.trim()
        const val = v.trim()
        if (key && val) ch[key] = val
      }
      const r = await webhookApi.create(flowId, {
        ...(name && hdrValue ? { require_header_name: name, require_header_value: hdrValue } : {}),
        ...(Object.keys(ch).length > 0 ? { custom_headers: ch } : {}),
      })
      setToken(r.token)
      setSecret(r.secret)
      setInfo({ token_prefix: r.token.slice(0, 8), enabled: true, consecutive_failures: 0, url: r.url, created_at: null, secret_configured: !!r.secret, secret_prefix: r.secret_prefix, secret_created_at: null, signature_algorithm: r.secret ? 'HMAC-SHA256' : null, require_header_configured: !!r.require_header_configured, require_header_name: r.require_header_name ?? null, require_header_value_masked: r.require_header_configured ? '••••••' : null, custom_headers: r.custom_headers ?? {} })
      void loadDeliveries() // O2：新 Webhook 无历史投递，刷新为空态
      void loadStats() // Run49-E：新 Webhook 统计全零
      flash(true, 'Webhook 已生成（旧链接已失效）')
    } catch (e: any) {
      setErr(e.message || '生成失败')
    } finally {
      setBusy(false)
    }
  }

  const rotateSecret = async () => {
    setBusy(true)
    setErr('')
    try {
      const r = await webhookApi.rotateSecret(flowId)
      setSecret(r.secret)
      setInfo((prev) => (prev ? { ...prev, secret_configured: true, secret_prefix: r.secret_prefix, secret_created_at: new Date().toISOString() } : prev))
      flash(true, '签名密钥已轮换（旧密钥立即失效）')
    } catch (e: any) {
      setErr(e.message || '轮换失败')
    } finally {
      setBusy(false)
    }
  }

  const revokeSecret = async () => {
    setBusy(true)
    setErr('')
    try {
      await webhookApi.revokeSecret(flowId)
      setSecret(null)
      setInfo((prev) => (prev ? { ...prev, secret_configured: false, secret_prefix: null, secret_created_at: null, signature_algorithm: null } : prev))
      flash(true, '签名密钥已撤销，投递恢复为无签名')
    } catch (e: any) {
      setErr(e.message || '撤销失败')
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
      setSecret(null)
      setDeliveries(null) // O2：Webhook 已撤销，投递记录随之隐藏
      flash(true, 'Webhook 已撤销，旧链接立即失效')
    } catch (e: any) {
      setErr(e.message || '撤销失败')
    } finally {
      setBusy(false)
    }
  }

  /** Run48-D：保存/更新自定义校验头（值留空 = 不修改，改名沿用原值；未配置时值必填） */
  const saveRequireHeader = async () => {
    const name = hdrName.trim()
    if (!name) {
      flash(false, '请填写校验头名称')
      return
    }
    setHdrBusy(true)
    setErr('')
    try {
      let r: WebhookInfo
      if (hdrValue) {
        r = await webhookApi.updateRequireHeader(flowId, { require_header_name: name, require_header_value: hdrValue })
      } else if (info?.require_header_configured) {
        r = await webhookApi.updateRequireHeader(flowId, { require_header_name: name }) // 值留空 = 不修改
      } else {
        flash(false, '校验头需名称与值成对提供')
        return
      }
      setInfo(r)
      setHdrName('')
      setHdrValue('')
      setHdrEditing(false)
      flash(true, r.require_header_configured ? '校验头已保存：触发请求需携带该头且值匹配' : '校验头已清除')
    } catch (e: any) {
      setErr(e.message || '保存失败')
    } finally {
      setHdrBusy(false)
    }
  }

  /** Run48-D：清除校验头（关闭校验，恢复仅凭 URL 触发） */
  const clearRequireHeader = async () => {
    setConfirm(null)
    setHdrBusy(true)
    setErr('')
    try {
      const r = await webhookApi.updateRequireHeader(flowId, { require_header_name: null })
      setInfo(r)
      setHdrName('')
      setHdrValue('')
      setHdrEditing(false)
      flash(true, '已清除校验头，触发恢复为仅凭 URL')
    } catch (e: any) {
      setErr(e.message || '清除失败')
    } finally {
      setHdrBusy(false)
    }
  }

  /** Run50-A：编辑行跟随服务端状态（打开/创建/保存/撤销后回填；编辑中 info 不变不打断） */
  useEffect(() => {
    setChRows(Object.entries(info?.custom_headers ?? {}))
  }, [info])

  /** Run50-A：保存出站自定义请求头——键 trim、空值行删除、整体替换（全空 = null 清除） */
  const saveCustomHeaders = async () => {
    const ch: Record<string, string> = {}
    for (const [k, v] of chRows) {
      const key = k.trim()
      const val = v.trim()
      if (!key) continue // 空键行忽略
      if (!val) continue // 空值行删除
      ch[key] = val
    }
    setChBusy(true)
    setErr('')
    try {
      const r = await webhookApi.updateCustomHeaders(flowId, Object.keys(ch).length > 0 ? ch : null)
      setInfo(r)
      setChEditing(false)
      flash(true, Object.keys(ch).length > 0 ? `自定义请求头已保存（${Object.keys(ch).length} 条）` : '自定义请求头已清除')
    } catch (e: any) {
      setErr(e.message || '保存失败')
    } finally {
      setChBusy(false)
    }
  }

  /**
   * 完整触发地址。仅生成后可用：token 只回显这一次，info.url 即后端返回的相对路径
   * /api/webhook/{token}（重新打开弹窗时后端只回前缀，此时无 token，不展示地址）。
   */
  const fullUrl = token && info ? `${window.location.origin}${info.url}` : null

  /** M2：测试触发——POST 完整 webhook URL，成功展示运行 id/耗时/输出行数，可跳调用记录；失败展示错误详情 */
  const testTrigger = async () => {
    if (!token || !info || triggering || busy) return
    setTriggering(true)
    setTriggerResult(null)
    // Run48-D：已配置校验头时测试触发需携带——明文仅配置时返回一次，需在输入框重新填入值
    const name = hdrName.trim()
    const hdr = name && hdrValue ? { [name]: hdrValue } : undefined
    if (info.require_header_configured && !hdr) {
      setTriggerResult({ ok: false, text: '已配置自定义校验头：请先在下方输入框填写校验头值再测试（值明文仅配置时返回一次）' })
      setTriggering(false)
      return
    }
    try {
      const r = await webhookApi.trigger(info.url, currentParams, hdr)
      const out = r.output as { count?: number } | unknown[] | null | undefined
      const outRows = Array.isArray(out)
        ? out.length
        : out && typeof out === 'object' && typeof (out as { count?: number }).count === 'number'
          ? (out as { count?: number }).count
          : undefined
      const text = `已触发，运行 #${r.run_id} 成功${typeof r.duration_ms === 'number' ? `，耗时 ${r.duration_ms}ms` : ''}${outRows !== undefined ? `，输出 ${outRows} 行` : ''}`
      setTriggerResult({ ok: true, text })
      flash(true, `Webhook 已触发，运行 #${r.run_id}`)
    } catch (e: any) {
      setTriggerResult({ ok: false, text: e.message || '触发失败，请检查后端服务' })
    } finally {
      setTriggering(false)
      void loadStats() // Run49-E：触发产生新投递，统计条即时刷新
    }
  }

  /** M2：查看调用记录——跳 MonitorPage 并预置 flow_id + source=webhook 过滤 */
  const gotoMonitor = () => navigate(`/monitor?flow_id=${flowId}&source=webhook`)

  return (
    <Modal title="Webhook 触发运行" width={640} onClose={onClose}>
      <div className="space-y-3">
        <p className="text-xs text-[var(--text-3)]">
          生成一个无需鉴权的 URL：任何系统 <strong className="text-[var(--text-2)]">POST</strong> 该地址即可触发本流程
          「最新已发布版本」运行，请求体即流程参数。适合对接第三方系统、脚本、低代码平台。
        </p>
        {err && <div className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--text-danger)]">{err}</div>}

        {token && (
          <div className="rounded-md border border-[var(--ok)]/30 bg-[var(--ok)]/10 p-3">
            <div className="label !mb-1 !text-[var(--text-ok)]">完整触发地址（仅显示这一次，请妥善保存）</div>
            <div className="flex gap-1.5">
              <code className="min-w-0 flex-1 break-all rounded bg-[var(--bg2)] px-2 py-1.5 font-mono text-[11px] text-[var(--text-ok)]">
                {fullUrl}
              </code>
              <button
                onClick={() => {
                  void copyText(fullUrl ?? '')
                  flash(true, '已复制 Webhook 地址')
                }}
                className="btn shrink-0 px-2 py-1 text-[11px]"
              >
                复制
              </button>
            </div>
            <div className="mt-2 text-[11px] text-[var(--text-3)]">
              调用示例：curl -X POST {fullUrl} -H "Content-Type: application/json"
              {info?.require_header_configured && ` -H "${info.require_header_name}: ${hdrValue || '<值>'}"`}
              {' '}-d {'{"city": "Beijing"}'}
            </div>
          </div>
        )}

        {/* L1：签名密钥明文（创建/轮换后仅显示这一次） */}
        {secret && (
          <div className="rounded-md border border-[#22c55e]/30 bg-[#22c55e]/10 p-3">
            <div className="label !mb-1 !text-[#86efac]">投递签名密钥（仅显示这一次，请复制给调用方）</div>
            <div className="flex gap-1.5">
              <code className="min-w-0 flex-1 break-all rounded bg-[#232327] px-2 py-1.5 font-mono text-[11px] text-[#86efac]">
                {secret}
              </code>
              <button
                onClick={() => {
                  void copyText(secret)
                  flash(true, '已复制签名密钥')
                }}
                className="btn shrink-0 px-2 py-1 text-[11px]"
              >
                复制
              </button>
            </div>
            <div className="mt-2 text-[11px] text-[#6f6f78]">
              配置后每次成功投递的响应带 <code>X-DataSail-Signature</code> 与 <code>X-DataSail-Timestamp</code> 头，
              调用方可据此校验响应确来自 DataSail 且未被篡改（验签示例见「文档 · Webhook 触发与验签」）。
            </div>
          </div>
        )}

        {!token && info && (
          <div className="rounded-md border border-[var(--border)] bg-[var(--bg2)] p-3 text-[11px] text-[var(--text-2)]">
            已有一个 Webhook（前缀 {info.token_prefix}，
            {info.enabled ? (
              <span>启用中</span>
            ) : (info.consecutive_failures ?? 0) > 0 ? (
              /* Run39-B：连续失败达阈值自动停用（熔断）——tooltip 说明原因与恢复方式 */
              <span
                data-testid="webhook-auto-disabled"
                title={`连续失败 ${info.consecutive_failures} 次已达阈值，已自动停用（熔断）。请检查流程或上游调用方后「重新生成」恢复`}
                className="badge badge-red cursor-help"
              >
                已停用 · 连续失败自动停用（达 {info.consecutive_failures} 次）
              </span>
            ) : (
              <span>已停用</span>
            )}
            。重新生成会替换旧链接。
          </div>
        )}

        {/* L1：签名密钥状态（仅前缀，无明文） */}
        {!secret && info && (
          <div className="rounded-md border border-[#333338] bg-[#232327] p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] text-[#a1a1aa]">
                投递签名：
                {info.secret_configured ? (
                  <span className="text-[#86efac]">已配置（密钥前缀 {info.secret_prefix}）</span>
                ) : (
                  <span className="text-[#fca5a5]">未配置（响应不带签名头）</span>
                )}
              </span>
              {info.secret_configured && (
                <div className="flex gap-1.5">
                  <button onClick={() => setConfirm('rotate-secret')} disabled={busy} className="btn px-2 py-1 text-[11px]">
                    轮换
                  </button>
                  <button onClick={() => setConfirm('revoke-secret')} disabled={busy} className="btn btn-danger px-2 py-1 text-[11px]">
                    撤销
                  </button>
                </div>
              )}
            </div>
            {info.signature_algorithm && (
              <div className="mt-1.5 text-[10px] leading-relaxed text-[#6f6f78]">算法：{info.signature_algorithm}</div>
            )}
          </div>
        )}

        {/* Run48-D：可选自定义校验请求头（URL token 防滥用加固）——名称+值成对配置，
            已配置显示掩码 + 修改/清除；值明文仅配置时返回一次，库中加密存储 */}
        <div className="rounded-md border border-[#333338] bg-[#232327] p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] text-[#a1a1aa]">
              自定义校验请求头（可选）：
              {info?.require_header_configured ? (
                <span className="text-[#86efac]">
                  已配置 <code className="font-mono">{info.require_header_name}</code>
                  （值已加密，掩码 {info.require_header_value_masked ?? '••••••'}）
                </span>
              ) : (
                <span className="text-[#6f6f78]">未配置（任何持有 URL 者均可触发）</span>
              )}
            </span>
            {info?.require_header_configured && !hdrEditing && (
              <div className="flex gap-1.5">
                <button
                  data-testid="webhook-hdr-edit"
                  onClick={() => {
                    setHdrName(info.require_header_name ?? '')
                    setHdrValue('')
                    setHdrEditing(true)
                  }}
                  disabled={busy || hdrBusy}
                  className="btn px-2 py-1 text-[11px]"
                >
                  修改
                </button>
                <button
                  data-testid="webhook-hdr-clear"
                  onClick={() => setConfirm('clear-header')}
                  disabled={busy || hdrBusy}
                  className="btn btn-danger px-2 py-1 text-[11px]"
                >
                  清除
                </button>
              </div>
            )}
          </div>
          {(!info?.require_header_configured || hdrEditing) && (
            <div className="mt-2 space-y-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <input
                  data-testid="webhook-hdr-name"
                  value={hdrName}
                  onChange={(e) => setHdrName(e.target.value)}
                  placeholder="请求头名称，如 X-Hook-Token"
                  className="min-w-0 flex-1 rounded border border-[#333338] bg-[#1c1c20] px-2 py-1.5 font-mono text-[11px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
                />
                <input
                  data-testid="webhook-hdr-value"
                  value={hdrValue}
                  onChange={(e) => setHdrValue(e.target.value)}
                  placeholder={info?.require_header_configured ? '值（留空 = 不修改，沿用原值）' : '值'}
                  className="min-w-0 flex-1 rounded border border-[#333338] bg-[#1c1c20] px-2 py-1.5 font-mono text-[11px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
                />
                <button
                  data-testid="webhook-hdr-save"
                  onClick={() => void saveRequireHeader()}
                  disabled={hdrBusy || busy}
                  className="btn btn-primary shrink-0 px-2 py-1 text-[11px]"
                >
                  {hdrBusy ? '保存中…' : '保存'}
                </button>
                {info?.require_header_configured && (
                  <button
                    onClick={() => {
                      setHdrEditing(false)
                      setHdrName('')
                      setHdrValue('')
                    }}
                    disabled={hdrBusy}
                    className="btn shrink-0 px-2 py-1 text-[11px]"
                  >
                    取消
                  </button>
                )}
              </div>
              <div className="text-[10px] leading-relaxed text-[#6f6f78]">
                配置后，触发请求必须携带该请求头且值匹配，否则 401 拒绝（不产生运行/投递记录）；
                防止 Webhook URL 泄露（日志/浏览器历史/转发）后被任意触发。头值加密存储，明文仅保存时返回一次。
              </div>
            </div>
          )}
        </div>

        {/* Run50-A：出站自定义请求头（目标系统鉴权：Authorization/Bearer 等）——键值对
            列表增删改；投递运行期间流程内 http_source 出站请求合并携带，供目标系统鉴权 */}
        <div className="rounded-md border border-[#333338] bg-[#232327] p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] text-[#a1a1aa]">
              自定义请求头（出站，可选）：
              {info && Object.keys(info.custom_headers ?? {}).length > 0 ? (
                <span className="text-[#86efac]">
                  {Object.keys(info.custom_headers ?? {}).length} 条已配置
                  <span className="ml-1 font-mono">{Object.keys(info.custom_headers ?? {}).slice(0, 2).join(', ')}{Object.keys(info.custom_headers ?? {}).length > 2 ? '…' : ''}</span>
                </span>
              ) : (
                <span className="text-[#6f6f78]">未配置（投递出站请求不带额外头）</span>
              )}
            </span>
            {!chEditing && (
              <div className="flex gap-1.5">
                {info && Object.keys(info.custom_headers ?? {}).length > 0 && (
                  <button
                    data-testid="webhook-ch-edit"
                    onClick={() => {
                      setChRows(Object.entries(info?.custom_headers ?? {}))
                      setChEditing(true)
                    }}
                    disabled={busy || chBusy}
                    className="btn px-2 py-1 text-[11px]"
                  >
                    修改
                  </button>
                )}
                {!(info && Object.keys(info.custom_headers ?? {}).length > 0) && (
                  <button
                    data-testid="webhook-ch-add"
                    onClick={() => {
                      setChRows([['', '']])
                      setChEditing(true)
                    }}
                    disabled={busy || chBusy}
                    className="btn px-2 py-1 text-[11px]"
                  >
                    添加
                  </button>
                )}
              </div>
            )}
          </div>
          {chEditing && (
            <div className="mt-2 space-y-2">
              {chRows.map(([k, v], i) => (
                <div key={i} className="flex flex-wrap items-center gap-1.5">
                  <input
                    data-testid={`webhook-ch-key-${i}`}
                    value={k}
                    onChange={(e) => setChRows((rows) => rows.map((r, j) => (j === i ? [e.target.value, r[1]] : r)))}
                    placeholder="请求头名称，如 Authorization"
                    className="min-w-0 flex-1 rounded border border-[#333338] bg-[#1c1c20] px-2 py-1.5 font-mono text-[11px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
                  />
                  <input
                    data-testid={`webhook-ch-value-${i}`}
                    value={v}
                    onChange={(e) => setChRows((rows) => rows.map((r, j) => (j === i ? [r[0], e.target.value] : r)))}
                    placeholder="值，如 Bearer xxx（空值行保存时删除）"
                    className="min-w-0 flex-1 rounded border border-[#333338] bg-[#1c1c20] px-2 py-1.5 font-mono text-[11px] text-[var(--text)] outline-none focus:border-[var(--accent)]"
                  />
                  <button
                    data-testid={`webhook-ch-del-${i}`}
                    onClick={() => setChRows((rows) => rows.filter((_, j) => j !== i))}
                    disabled={chBusy}
                    className="btn btn-danger shrink-0 px-2 py-1 text-[11px]"
                  >
                    删除
                  </button>
                </div>
              ))}
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  data-testid="webhook-ch-add-row"
                  onClick={() => setChRows((rows) => [...rows, ['', '']])}
                  disabled={chBusy}
                  className="btn px-2 py-1 text-[11px]"
                >
                  + 添加一行
                </button>
                <button
                  data-testid="webhook-ch-save"
                  onClick={() => void saveCustomHeaders()}
                  disabled={chBusy || busy}
                  className="btn btn-primary px-2 py-1 text-[11px]"
                >
                  {chBusy ? '保存中…' : '保存'}
                </button>
                <button
                  onClick={() => {
                    setChEditing(false)
                    setChRows(Object.entries(info?.custom_headers ?? {}))
                  }}
                  disabled={chBusy}
                  className="btn px-2 py-1 text-[11px]"
                >
                  取消
                </button>
              </div>
              <div className="text-[10px] leading-relaxed text-[#6f6f78]">
                投递运行期间，流程内 HTTP 数据源节点的出站请求将合并携带这些头（同名时此处配置覆盖节点配置），
                适用于目标系统要求 Authorization/Bearer 等鉴权头的场景；仅 Webhook 投递生效，调试/调度/开放端口运行不携带。
              </div>
            </div>
          )}
        </div>

        {/* M2：已生成状态下提供测试触发 + 调用记录直达（未生成时整组不可见） */}
        {(token || info) && (
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={testTrigger}
              disabled={!token || triggering || busy}
              title={!token ? '触发地址（token）仅生成时显示一次，重新生成后可测试触发' : undefined}
              className="btn text-[11px]"
            >
              {triggering ? '触发中…' : '测试触发'}
            </button>
            <button onClick={gotoMonitor} className="btn text-[11px]">
              查看调用记录
            </button>
            {!token && (
              <span className="text-[10px] text-[#6f6f78]">重新生成后可测试触发（触发地址仅生成时显示一次）</span>
            )}
          </div>
        )}

        {triggerResult && (
          <div
            className={
              triggerResult.ok
                ? 'rounded-md border border-[#22c55e]/30 bg-[#22c55e]/10 px-3 py-2 text-xs text-[#86efac]'
                : 'rounded-md border border-[#ef4444]/40 bg-[#ef4444]/10 px-3 py-2 text-xs text-[#fca5a5]'
            }
          >
            {triggerResult.ok ? (
              <div className="flex flex-wrap items-center gap-2">
                <span>{triggerResult.text}</span>
                <button
                  onClick={gotoMonitor}
                  className="rounded border border-[#22c55e]/40 px-2 py-0.5 text-[11px] hover:bg-[#22c55e]/10"
                >
                  查看调用记录 →
                </button>
              </div>
            ) : (
              triggerResult.text
            )}
          </div>
        )}

        <div className="flex gap-2">
          <button
            onClick={() => (token || info ? setConfirm('regenerate') : void create())}
            disabled={busy || triggering}
            className="btn btn-primary text-[11px]"
          >
            {token ? '重新生成（旧链接失效）' : info ? '重新生成' : '生成 Webhook'}
          </button>
          {info && (
            <button
              onClick={() => setConfirm('revoke')}
              disabled={busy || triggering}
              className="btn btn-danger text-[11px]"
            >
              撤销
            </button>
          )}
        </div>
        <div className="hint">
          Webhook 只运行「已发布」的最新版本；未发布流程请先发布。运行记录可在
          <button onClick={gotoMonitor} className="mx-1 text-[#93c5fd] underline underline-offset-2 hover:text-[#bfdbfe]">
            「调用记录」
          </button>
          中查看（来源：Webhook）。
        </div>


        {/* O2：投递记录（I3 后端 GET /webhook/deliveries 已就绪；Run26-B 分页加载更早；Run32-E 状态筛选 tab + 失败详情展开） */}
        {(info || token) && (
          <div className="rounded-md border border-[#333338] bg-[#1c1c20]">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#333338] px-3 py-1.5">
              <span className="text-[11px] font-medium text-[#a1a1aa]">
                投递记录{deliveries !== null ? `（共 ${delivTotal} 条）` : ''}
              </span>
              <div className="flex items-center gap-2">
                {/* Run32-E：状态筛选 tab——全部 / 成功 / 失败 */}
                <div className="flex items-center gap-1" data-testid="delivery-filter-tabs">
                  {([
                    { value: 'all' as const, label: '全部' },
                    { value: 'success' as const, label: '成功' },
                    { value: 'failed' as const, label: '失败' },
                  ]).map((t) => (
                    <button
                      key={t.value}
                      type="button"
                      data-testid={`delivery-tab-${t.value}`}
                      onClick={() => switchDelivFilter(t.value)}
                      aria-pressed={delivFilter === t.value}
                      className={`rounded-full border px-2 py-0.5 text-[10px] transition-colors ${
                        delivFilter === t.value
                          ? 'border-[var(--accent)] bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] text-[var(--accent)]'
                          : 'border-[#333338] bg-transparent text-[#6f6f78] hover:border-[var(--text-3)] hover:text-[var(--text)]'
                      }`}
                    >
                      {t.label}
                    </button>
                  ))}
                </div>
                {/* Run56-A：批量重试选中失败投递——仅 failed tab；loading 防连点；
                    选中 0 条禁用；点击先二次确认（对齐 Run47-E 用例多选交互） */}
                {delivFilter === 'failed' && (
                  <button
                    onClick={() => setConfirmBatchRetry(true)}
                    disabled={batchRetrying || selDelivIds.size === 0}
                    data-testid="delivery-batch-retry-btn"
                    title={selDelivIds.size === 0 ? '先勾选失败投递' : `重试选中的 ${selDelivIds.size} 条失败投递`}
                    className="rounded-full border border-[#fca5a5]/60 px-2 py-0.5 text-[10px] text-[#fca5a5] transition-colors hover:bg-[#fca5a5]/10 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {batchRetrying ? '重试中…' : `重试选中（${selDelivIds.size}）`}
                  </button>
                )}
                <button
                  onClick={() => void loadDeliveries()}
                  disabled={delivBusy || delivLoadingMore}
                  className="btn px-2 py-0.5 text-[10px]"
                >
                  {delivBusy ? '加载中…' : '刷新'}
                </button>
                {/* Run55-C：导出 CSV（归档/交接核对用）——全量不分页，blob 下载，
                    loading 防连点；成功 toast 含行数 */}
                <button
                  onClick={() => void exportDeliveries()}
                  disabled={delivExporting}
                  data-testid="webhook-deliveries-export"
                  title="导出全部投递记录为 CSV（UTF-8 BOM，Excel 可直接打开）"
                  className="btn px-2 py-0.5 text-[10px]"
                >
                  {delivExporting ? '导出中…' : '导出 CSV'}
                </button>
              </div>
            </div>
            {stats && (
              <div className="border-b border-[#333338]">
                {/* Run49-E 统计条：成功率 / 总次数·成功·失败 / 平均耗时 / 最近 24h 小计 +
                    连续失败熔断预警（consecutive_failures>0 红色提示；阈值 10 与后端
                    WEBHOOK_AUTO_DISABLE_THRESHOLD 一致）。样式仿 FilesPage 统计条同款。 */}
                <div
                  className="flex flex-wrap items-center gap-x-5 gap-y-1.5 px-3 py-2"
                  data-testid="webhook-stats-bar"
                >
                <div className="flex items-baseline gap-1.5">
                  <span data-testid="webhook-stats-success-rate" className="tnum text-[16px] font-bold leading-none text-[var(--text)]">
                    {(stats.success_rate * 100).toFixed(1)}%
                  </span>
                  <span className="text-[10px] text-[#6f6f78]">成功率</span>
                </div>
                <div className="flex items-baseline gap-1.5">
                  <span data-testid="webhook-stats-total" className="tnum text-[16px] font-bold leading-none text-[var(--text)]">
                    {stats.total}
                  </span>
                  <span className="text-[10px] text-[#6f6f78]">
                    次投递 · 成功 <span data-testid="webhook-stats-success" className="tnum text-[#86efac]">{stats.success}</span>
                    {' · 失败 '}
                    <span
                      data-testid="webhook-stats-failed"
                      className={'tnum ' + (stats.failed > 0 ? 'text-[#fca5a5]' : 'text-[#6f6f78]')}
                    >
                      {stats.failed}
                    </span>
                  </span>
                </div>
                <div className="flex items-baseline gap-1.5">
                  <span data-testid="webhook-stats-latency" className="tnum text-[16px] font-bold leading-none text-[var(--text)]">
                    {stats.avg_latency_ms}
                  </span>
                  <span className="text-[10px] text-[#6f6f78]">ms 平均耗时</span>
                </div>
                <div className="flex items-baseline gap-1.5">
                  <span data-testid="webhook-stats-24h" className="tnum text-[16px] font-bold leading-none text-[var(--text)]">
                    {stats.last_24h.total}
                  </span>
                  <span className="text-[10px] text-[#6f6f78]">
                    最近 24h · 成功 <span className="tnum text-[#86efac]">{stats.last_24h.success}</span>
                    {' · 失败 '}
                    <span className={'tnum ' + (stats.last_24h.failed > 0 ? 'text-[#fca5a5]' : 'text-[#6f6f78]')}>
                      {stats.last_24h.failed}
                    </span>
                  </span>
                </div>
                {stats.consecutive_failures > 0 && (
                  <span
                    data-testid="webhook-stats-breaker-warn"
                    className={
                      'ml-auto rounded-full border px-2 py-0.5 text-[10px] font-medium ' +
                      (stats.consecutive_failures >= 10
                        ? 'border-[#ef4444]/60 bg-[#ef4444]/20 text-[#f87171]'
                        : 'border-[#ef4444]/40 bg-[#ef4444]/10 text-[#fca5a5]')
                    }
                  >
                    {stats.consecutive_failures >= 10
                      ? `连续失败 ${stats.consecutive_failures} 次，已达熔断阈值，已自动停用`
                      : `连续失败 ${stats.consecutive_failures} 次，接近熔断阈值（10）`}
                  </span>
                )}
                </div>
                {/* Run58-C：按天趋势（迷你柱状图 + 独立 7/30 天 Segmented，不联动监控页各卡；
                    daily 由 stats 一次带回，切窗口重拉）。空窗口走图表组件内空态。 */}
                <div className="px-3 pb-2" data-testid="webhook-trend-section">
                  <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-3 text-[10px] text-[#6f6f78]">
                      <span className="flex items-center gap-1">
                        <i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: TREND_OK }} />
                        成功
                      </span>
                      <span className="flex items-center gap-1">
                        <i className="inline-block h-2 w-2 rounded-[2px]" style={{ background: TREND_FAIL }} />
                        失败
                      </span>
                      <span>按天投递量</span>
                    </div>
                    <Segmented
                      value={trendDays}
                      options={[
                        { value: '7', label: '近 7 天' },
                        { value: '30', label: '近 30 天' },
                      ]}
                      onChange={setTrendDays}
                      testIdPrefix="webhook-trend-days"
                    />
                  </div>
                  <WebhookTrendChart daily={stats.daily ?? []} />
                </div>
              </div>
            )}
            {delivErr && <div className="border-b border-[#333338] px-3 py-1.5 text-[11px] text-[#fca5a5]">{delivErr}</div>}
            {deliveries === null ? (
              <div className="space-y-1.5 px-3 py-2.5" data-testid="skeleton" role="status" aria-busy="true" aria-label="加载中">
                {Array.from({ length: 3 }).map((_, i) => (
                  <SkeletonBlock key={i} className="h-3 w-full" />
                ))}
              </div>
            ) : deliveries.length === 0 ? (
              delivFilter === 'failed' ? (
                /* Run32-E：筛选「失败」无结果 → 全部成功提示 */
                <div className="px-3 py-2.5 text-[11px] text-[#6f6f78]" data-testid="delivery-empty-all-success">
                  全部成功，没有失败投递 🎉
                </div>
              ) : delivFilter === 'success' ? (
                <div className="px-3 py-2.5 text-[11px] text-[#6f6f78]">暂无成功投递</div>
              ) : (
                <div className="px-3 py-2.5 text-[11px] text-[#6f6f78]">暂无投递记录，触发一次 Webhook 后可见</div>
              )
            ) : (
              <>
                {/* Run56-A：failed tab 多选条——全选可重试项（indeterminate 支持）+ 已选计数 */}
                {delivFilter === 'failed' && selectableDelivRows.length > 0 && (
                  <div
                    className="flex items-center gap-3 border-b border-[#2a2a2e] px-3 py-1.5"
                    data-testid="delivery-select-all-row"
                  >
                    <label className="flex cursor-pointer items-center gap-1.5 text-[10px] text-[#a1a1aa]">
                      <input
                        type="checkbox"
                        ref={delivSelectAllRef}
                        checked={allDelivSelected}
                        onChange={toggleAllDelivSelect}
                        data-testid="delivery-select-all"
                        className="h-3 w-3 accent-[var(--accent)]"
                      />
                      全选可重试项
                    </label>
                    <span className="text-[10px] text-[#6f6f78]" data-testid="delivery-selected-count">
                      已选 <span className="tnum text-[#a1a1aa]">{selDelivIds.size}</span> 条
                    </span>
                  </div>
                )}
                <ul className="max-h-56 divide-y divide-[#2a2a2e] overflow-y-auto">
                {deliveries.map((d) => (
                  <li key={d.id} className="px-3 py-2">
                    <div className="flex items-center gap-2 text-[11px]">
                      {/* Run56-A：failed tab 下失败未重试行可勾选（成功/已重试不可选） */}
                      {delivFilter === 'failed' && !d.retried_at && (
                        <input
                          type="checkbox"
                          checked={selDelivIds.has(d.id)}
                          onChange={() => toggleDelivSelect(d.id)}
                          data-testid={`delivery-check-${d.id}`}
                          className="h-3 w-3 shrink-0 accent-[var(--accent)]"
                        />
                      )}
                      {d.status === 'success' ? (
                        <span className="badge badge-green">成功</span>
                      ) : (
                        <span className="badge badge-red">失败</span>
                      )}
                      <span className="font-mono text-[#a1a1aa]">
                        {d.response_status != null ? `HTTP ${d.response_status}` : '—'}
                      </span>
                      <span className="text-[#6f6f78]">第 {d.attempts} 次尝试</span>
                      {d.latency_ms > 0 && <span className="text-[#6f6f78]">{d.latency_ms} ms</span>}
                      {/* Run36-B：失败未重试行 →「重试」按钮（确认弹窗）；已重试 → 标记 + 隐藏按钮 */}
                      {d.status === 'failed' &&
                        (d.retried_at ? (
                          <span className="badge badge-amber" data-testid={`delivery-retried-${d.id}`}>
                            已重试
                          </span>
                        ) : (
                          <button
                            onClick={() => setConfirmRetryDelivId(d.id)}
                            disabled={retryingDelivId !== null}
                            className="rounded-full border border-[var(--accent)] px-2 py-0.5 text-[10px] text-[var(--accent)] transition-colors hover:bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] disabled:cursor-wait disabled:opacity-60"
                            data-testid={`delivery-retry-${d.id}`}
                          >
                            {retryingDelivId === d.id ? '重试中…' : '重试'}
                          </button>
                        ))}
                      <span className="ml-auto shrink-0 text-[10px] text-[#6f6f78]">{fmtTime(d.created_at)}</span>
                      {/* Run37-C：条目「详情」→ 详情弹窗（请求体快照 + 响应片段原文，成功/失败都可看） */}
                      <button
                        onClick={() => void openDeliveryDetail(d.id)}
                        className="shrink-0 rounded-full border border-[#3f3f46] px-2 py-0.5 text-[10px] text-[#a1a1aa] transition-colors hover:border-[var(--text-3)] hover:text-[var(--text)]"
                        data-testid={`delivery-detail-${d.id}`}
                      >
                        详情
                      </button>
                    </div>
                    {/* Run32-E：失败项可展开——响应状态码 + 失败原因片段（代码块样式）；成功项仅行内状态码 */}
                    {d.status === 'failed' && (
                      <>
                        <button
                          onClick={() => setExpandedDelivId(expandedDelivId === d.id ? null : d.id)}
                          className="mt-1 text-[11px] text-[#fca5a5] hover:text-[#f87171]"
                          data-testid={`delivery-expand-${d.id}`}
                        >
                          {expandedDelivId === d.id ? '收起失败详情 ▴' : '查看失败详情 ▾'}
                        </button>
                        {expandedDelivId === d.id && (
                          <div
                            className="mt-1.5 rounded-md border border-[#3f3f46] bg-[#16161a] p-2 font-mono text-[11px] leading-relaxed"
                            data-testid={`delivery-detail-${d.id}`}
                          >
                            <div className="text-[#a1a1aa]">
                              响应状态：<span className="text-[#fca5a5]">{d.response_status != null ? `HTTP ${d.response_status}` : '—'}</span>
                            </div>
                            {d.response_snippet && (
                              <div className="mt-1 whitespace-pre-wrap break-all text-[#f87171]">{d.response_snippet}</div>
                            )}
                          </div>
                        )}
                      </>
                    )}
                  </li>
                ))}
                </ul>
              </>
            )}
            {/* Run26-B：分页——有更多时「加载更早」追加，到底显示「已加载全部」（仿 NotificationCenter） */}
            {deliveries !== null && deliveries.length > 0 &&
              (deliveries.length < delivTotal ? (
                <button
                  onClick={() => void loadDeliveries(deliveries.length)}
                  disabled={delivLoadingMore}
                  className="m-3 w-[calc(100%-24px)] rounded-md border border-[var(--border)] bg-[var(--bg-hover)] py-1.5 text-[11px] text-[var(--text-2)] transition-colors hover:bg-[var(--bg3)] hover:text-[var(--text)] disabled:cursor-wait disabled:opacity-60"
                  data-testid="delivery-load-more"
                >
                  {delivLoadingMore ? '加载中…' : '加载更早'}
                </button>
              ) : (
                <div
                  className="px-4 py-2.5 text-center text-[10px] text-[var(--text-3)]"
                  data-testid="delivery-end"
                >
                  已加载全部
                </div>
              ))}
          </div>
        )}
        <div className="hint">Webhook 只运行「已发布」的最新版本；未发布流程请先发布。运行记录可在「调用记录」中查看（来源：Webhook）。</div>
      </div>

      {/* A4：重新生成 / 撤销 / 轮换密钥 / 撤销密钥 / 清除校验头 二次确认 */}
      {confirm && (
        <Modal
          title={
            confirm === 'regenerate' ? '重新生成 Webhook'
              : confirm === 'revoke' ? '撤销 Webhook'
              : confirm === 'rotate-secret' ? '轮换签名密钥'
              : confirm === 'clear-header' ? '清除校验请求头'
              : '撤销签名密钥'
          }
          onClose={() => setConfirm(null)}
        >
          <div className="p-4">
            <p className="text-[13px] leading-relaxed text-[var(--text)]">
              {confirm === 'regenerate' && '重新生成后，旧链接将立即失效。确定要重新生成 Webhook 吗？'}
              {confirm === 'revoke' && '撤销后，当前 Webhook 链接将立即失效。确定要撤销吗？'}
              {confirm === 'rotate-secret' && '轮换后旧密钥立即失效，调用方必须改用新密钥验签。确定要轮换吗？'}
              {confirm === 'revoke-secret' && '撤销后投递响应将不再携带签名头，调用方无法再校验来源。确定要撤销吗？'}
              {confirm === 'clear-header' && '清除后触发请求不再要求校验头，恢复为仅凭 URL 即可触发（防滥用保护降级）。确定要清除吗？'}
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button onClick={() => setConfirm(null)} className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] hover:bg-[var(--bg3)]">
                取消
              </button>
              <button
                onClick={() => {
                  setConfirm(null)
                  if (confirm === 'regenerate') void create()
                  else if (confirm === 'revoke') void revoke()
                  else if (confirm === 'rotate-secret') void rotateSecret()
                  else if (confirm === 'clear-header') void clearRequireHeader()
                  else void revokeSecret()
                }}
                className="rounded-lg bg-[var(--accent)] px-4 py-1.5 text-[13px] font-medium text-white hover:bg-[var(--accent-active)]"
              >
                确认
              </button>
            </div>
          </div>
        </Modal>
      )}
      {/* Run36-B：失败投递手动重试 二次确认 */}
      {confirmRetryDelivId !== null && (
        <Modal title="重试投递" onClose={() => setConfirmRetryDelivId(null)}>
          <div className="p-4" data-testid="delivery-retry-confirm">
            <p className="text-[13px] leading-relaxed text-[var(--text)]">
              将使用原入参与版本重新执行该次投递（仅重发，不重新触发流程），
              成功后生成一条新的投递记录，原失败记录保留可追溯。确定重试吗？
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button onClick={() => setConfirmRetryDelivId(null)} className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] hover:bg-[var(--bg3)]">
                取消
              </button>
              <button
                onClick={() => void retryDelivery(confirmRetryDelivId)}
                disabled={retryingDelivId !== null}
                className="rounded-lg bg-[var(--accent)] px-4 py-1.5 text-[13px] font-medium text-white hover:bg-[var(--accent-active)] disabled:cursor-wait disabled:opacity-60"
                data-testid="delivery-retry-confirm-ok"
              >
                {retryingDelivId !== null ? '重试中…' : '确认重试'}
              </button>
            </div>
          </div>
        </Modal>
      )}
      {/* Run56-A：失败投递批量重试 二次确认 */}
      {confirmBatchRetry && (
        <Modal title="批量重试投递" onClose={() => setConfirmBatchRetry(false)}>
          <div className="p-4" data-testid="delivery-batch-retry-confirm">
            <p className="text-[13px] leading-relaxed text-[var(--text)]">
              将对选中的 <b>{selDelivIds.size}</b> 条失败投递逐条执行重试
              （复用原入参与版本仅重发，不重新触发流程），成功后各生成一条新的投递记录，
              原失败记录保留可追溯。确定重试吗？
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                onClick={() => setConfirmBatchRetry(false)}
                className="rounded-lg border border-[var(--border)] bg-[var(--bg2)] px-3 py-1.5 text-[13px] text-[var(--text)] hover:bg-[var(--bg3)]"
              >
                取消
              </button>
              <button
                onClick={() => void batchRetryDeliveries()}
                disabled={batchRetrying}
                className="rounded-lg bg-[var(--accent)] px-4 py-1.5 text-[13px] font-medium text-white hover:bg-[var(--accent-active)] disabled:cursor-wait disabled:opacity-60"
                data-testid="delivery-batch-retry-confirm-ok"
              >
                {batchRetrying ? '重试中…' : '确认重试'}
              </button>
            </div>
          </div>
        </Modal>
      )}
      {/* Run37-C：投递详情弹窗——时间/IP/状态码/响应片段原文/请求体（JSON 格式化 + 一键复制） */}
      {detailDelivId !== null && (
        <Modal title={`投递详情 #${detailDelivId}`} width={720} onClose={() => setDetailDelivId(null)}>
          <div className="p-4" data-testid="delivery-detail-modal">
            {detailErr ? (
              <div className="rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--text-danger)]">
                {detailErr}
                <button onClick={() => void openDeliveryDetail(detailDelivId)} className="ml-2 underline">
                  重试
                </button>
              </div>
            ) : !detail ? (
              <div className="space-y-1.5" data-testid="skeleton" role="status" aria-busy="true" aria-label="加载中">
                {Array.from({ length: 3 }).map((_, i) => (
                  <SkeletonBlock key={i} className="h-3 w-full" />
                ))}
              </div>
            ) : (
              <div className="space-y-3">
                {/* 元信息：时间 / IP / 状态 / 状态码 / 尝试 / 延迟 / 运行 / 重试标记 */}
                <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-[11px]">
                  <div className="flex gap-2">
                    <span className="shrink-0 text-[var(--text-3)]">投递时间</span>
                    <span className="text-[var(--text)]" data-testid="delivery-detail-time">{fmtTime(detail.created_at)}</span>
                  </div>
                  <div className="flex gap-2">
                    <span className="shrink-0 text-[var(--text-3)]">调用方 IP</span>
                    <span className="font-mono text-[var(--text)]" data-testid="delivery-detail-ip">{detail.ip || '—'}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="shrink-0 text-[var(--text-3)]">状态</span>
                    {detail.status === 'success' ? (
                      <span className="badge badge-green">成功</span>
                    ) : (
                      <span className="badge badge-red">失败</span>
                    )}
                    <span className="font-mono text-[var(--text-2)]">
                      {detail.response_status != null ? `HTTP ${detail.response_status}` : '—'}
                    </span>
                  </div>
                  <div className="flex gap-2">
                    <span className="shrink-0 text-[var(--text-3)]">尝试</span>
                    <span className="text-[var(--text)]">第 {detail.attempts} 次</span>
                    {detail.latency_ms > 0 && <span className="text-[var(--text-2)]">{detail.latency_ms} ms</span>}
                  </div>
                  {detail.run_id != null && (
                    <div className="flex gap-2">
                      <span className="shrink-0 text-[var(--text-3)]">运行</span>
                      <span className="font-mono text-[var(--text)]">#{detail.run_id}</span>
                    </div>
                  )}
                  {detail.retried_at && (
                    <div className="flex gap-2">
                      <span className="shrink-0 text-[var(--text-3)]">重试</span>
                      <span className="text-[var(--text-amber)]">已于 {fmtTime(detail.retried_at)} 手动重试</span>
                    </div>
                  )}
                </div>
                {/* 响应片段（原文展示，不截断渲染） */}
                <div>
                  <div className="label !mb-1">响应片段（原文）</div>
                  <pre
                    className="max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-md border border-[#3f3f46] bg-[#16161a] p-2 font-mono text-[11px] leading-relaxed text-[#a1a1aa]"
                    data-testid="delivery-detail-snippet"
                  >
                    {detail.response_snippet || '（成功投递无响应片段）'}
                  </pre>
                </div>
                {/* 请求体：JSON 格式化 + 一键复制（复用 lib/clipboard.copyText） */}
                <div>
                  <div className="mb-1 flex items-center justify-between gap-2">
                    <span className="label !mb-0">请求体（JSON 格式化）</span>
                    <button
                      onClick={() => {
                        void copyText(fmtJson(detail.request_body))
                        flash(true, '已复制请求体')
                      }}
                      className="btn px-2 py-0.5 text-[10px]"
                      data-testid="delivery-detail-copy-body"
                    >
                      复制请求体
                    </button>
                  </div>
                  <pre
                    className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-md border border-[#3f3f46] bg-[#16161a] p-2 font-mono text-[11px] leading-relaxed text-[var(--text)]"
                    data-testid="delivery-detail-body"
                  >
                    {fmtJson(detail.request_body)}
                  </pre>
                </div>
              </div>
            )}
          </div>
        </Modal>
      )}
    </Modal>
  )
}

const fmtCell = (v: any): string =>
  v === null || v === undefined ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v)

/** Run37-C：投递请求体展示——合法 JSON 格式化（2 空格缩进，方便对接方核对），
 * 否则原样（老记录为 null / 非 JSON 快照）。 */
const fmtJson = (s: string | null): string => {
  if (!s) return '（无请求体快照）'
  try {
    return JSON.stringify(JSON.parse(s), null, 2)
  } catch {
    return s
  }
}

const cellTitle = (row: RunDiffRow, col: string): string => {
  const oldV = fmtCell(row.old?.[col])
  const newV = fmtCell(row.new?.[col])
  return row.state === 'modified' ? `旧值 ${oldV} → 新值 ${newV}` : row.state === 'removed' ? `删除行：${oldV}` : `新增行：${newV}`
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

/* Run22-C：等距分布菜单项（水平/垂直） */
const DISTRIBUTE_ITEMS: { key: string; label: string; icon: string }[] = [
  { key: 'distH', label: '水平等距分布', icon: 'M2 5h12 M2 11h12 M5 3L2 5l3 2 M11 9l3 2-3 2' },
  { key: 'distV', label: '垂直等距分布', icon: 'M5 2v12 M11 2v12 M3 5l2-3 2 3 M9 11l2 3 2-3' },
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
          <button onClick={onClose} className="btn-dialog">
            取消
          </button>
          <button
            onClick={() => result && onApply(result.flow_dsl)}
            disabled={!result}
            className="btn-dialog btn-dialog-primary"
          >
            上画布
          </button>
        </>
      }
    >
      <div className="space-y-3">
        <p className="text-xs text-[var(--text-3)]">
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
          <button onClick={generate} disabled={!prompt.trim() || generating} className="btn btn-primary" title="Ctrl / ⌘ + Enter">
            {generating ? '生成中…（最长 30 秒）' : '生成'}
          </button>
          {result && (
            <span className="ml-auto rounded-md border border-[var(--accent)]/30 bg-[var(--accent)]/10 px-2 py-0.5 text-[11px] text-[var(--text-info)]">
              {result.nodes_summary.length} 节点 · {result.edges_count} 连线 · 已通过校验
            </span>
          )}
        </div>

        {err && (
          <div className="max-h-48 overflow-y-auto whitespace-pre-wrap rounded-md border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs leading-relaxed text-[var(--text-danger)]">
            {err}
          </div>
        )}

        {result && (
          <div className="rounded-md border border-[var(--border)] bg-[var(--bg2)]">
            <div className="border-b border-[var(--border)] px-3 py-2 text-[11px] font-medium text-[var(--text-2)]">生成结果预览</div>
            <div className="max-h-56 space-y-1 overflow-y-auto p-3">
              {result.nodes_summary.map((n, i) => {
                const meta = NODE_META[n.type as keyof typeof NODE_META]
                return (
                  <div key={n.name} className="flex items-center gap-2 text-[12px]">
                    <span className="w-5 shrink-0 text-right font-mono text-[10px] text-[var(--text-3)]">{i + 1}</span>
                    <span
                      className="inline-block h-2 w-2 shrink-0 rounded-full"
                      style={{ background: meta?.color ?? '#71717a' }}
                      title={meta?.label ?? n.type}
                    />
                    <span className="shrink-0 text-[var(--text)]">{n.label}</span>
                    <span className="rounded bg-[var(--bg-input)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-3)]">{n.type}</span>
                  </div>
                )
              })}
            </div>
            {result.warnings && result.warnings.length > 0 && (
              <div className="space-y-1 border-t border-[var(--border)] px-3 py-2">
                {result.warnings.map((w, i) => (
                  <div key={i} className="flex items-start gap-1.5 text-[11px] text-[var(--text-warn)]">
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
