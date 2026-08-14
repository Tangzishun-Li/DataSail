// 偏好设置（localStorage）：设置页读写，各页面消费（刷新不丢）。
// 与后端无关的纯前端偏好：列表每页条数、画布默认缩放档、画布背景、缩放控件自动收起。

export type PageSizePref = 10 | 20 | 50
export type CanvasZoomPref = 'default' | '50' | '100' | 'fit'
export type CanvasBackgroundPref = 'dots' | 'grid' | 'none'
/** Run27-C：流程列表视图——卡片网格 / 表格列表（datasail:flows_view 持久化） */
export type FlowsViewPref = 'card' | 'list'

export const PAGE_SIZE_OPTIONS: PageSizePref[] = [10, 20, 50]
export const CANVAS_ZOOM_OPTIONS: { value: CanvasZoomPref; label: string }[] = [
  { value: 'default', label: '记忆视口（默认）' },
  { value: '50', label: '50%' },
  { value: '100', label: '100%' },
  { value: 'fit', label: '适应画布' },
]
/* H4：画布背景三档（AFFiNE 点阵借鉴）——「网格」保留原有双层（64px 细线 + 16px 圆点）视觉 */
export const CANVAS_BG_OPTIONS: { value: CanvasBackgroundPref; label: string }[] = [
  { value: 'dots', label: '点阵' },
  { value: 'grid', label: '网格' },
  { value: 'none', label: '无' },
]

const PAGE_SIZE_KEY = 'datasail:pref:page_size'
const CANVAS_ZOOM_KEY = 'datasail:pref:canvas_zoom'
const CANVAS_BG_KEY = 'datasail:pref:canvas_bg'
const CONTROLS_COLLAPSE_KEY = 'datasail:pref:controls_auto_collapse'
const MAGNETIC_GUIDE_KEY = 'datasail:pref:magnetic_guide'

/** 流程列表每页条数（默认 20；非法值回退默认） */
export function getPageSize(): PageSizePref {
  try {
    const raw = localStorage.getItem(PAGE_SIZE_KEY)
    const n = Number(raw)
    if (PAGE_SIZE_OPTIONS.includes(n as PageSizePref)) return n as PageSizePref
  } catch {
    /* localStorage 不可用时静默 */
  }
  return 20
}

export function setPageSize(v: PageSizePref) {
  try {
    localStorage.setItem(PAGE_SIZE_KEY, String(v))
  } catch {
    /* ignore */
  }
}

/** 画布默认缩放档（'default' = 记忆视口 > 开始节点 1:1 居中 > 适应画布 的原有策略） */
export function getCanvasZoom(): CanvasZoomPref {
  try {
    const raw = localStorage.getItem(CANVAS_ZOOM_KEY)
    if (CANVAS_ZOOM_OPTIONS.some((o) => o.value === raw)) return raw as CanvasZoomPref
  } catch {
    /* ignore */
  }
  return 'default'
}

export function setCanvasZoom(v: CanvasZoomPref) {
  try {
    localStorage.setItem(CANVAS_ZOOM_KEY, v)
  } catch {
    /* ignore */
  }
}

/** 画布背景（'dots' 点阵（默认）/ 'grid' 网格（原双层）/ 'none' 无） */
export function getCanvasBackground(): CanvasBackgroundPref {
  try {
    const raw = localStorage.getItem(CANVAS_BG_KEY)
    if (CANVAS_BG_OPTIONS.some((o) => o.value === raw)) return raw as CanvasBackgroundPref
  } catch {
    /* ignore */
  }
  return 'dots'
}

export function setCanvasBackground(v: CanvasBackgroundPref) {
  try {
    localStorage.setItem(CANVAS_BG_KEY, v)
  } catch {
    /* ignore */
  }
}

/** 缩放控件自动收起（默认开：鼠标离开 2s 收成百分比圆钮，悬停展开） */
export function getControlsAutoCollapse(): boolean {
  try {
    const raw = localStorage.getItem(CONTROLS_COLLAPSE_KEY)
    if (raw === '0' || raw === 'false') return false
    if (raw === '1' || raw === 'true') return true
  } catch {
    /* ignore */
  }
  return true
}

export function setControlsAutoCollapse(v: boolean) {
  try {
    localStorage.setItem(CONTROLS_COLLAPSE_KEY, v ? '1' : '0')
  } catch {
    /* ignore */
  }
}

/** 画布拖动对齐辅助线（默认开：节点与其它节点边缘/中心线 ≤6px 时吸附并显示贯穿参考线） */
export function getMagneticGuide(): boolean {
  try {
    const raw = localStorage.getItem(MAGNETIC_GUIDE_KEY)
    if (raw === '0' || raw === 'false') return false
    if (raw === '1' || raw === 'true') return true
  } catch {
    /* ignore */
  }
  return true
}

export function setMagneticGuide(v: boolean) {
  try {
    localStorage.setItem(MAGNETIC_GUIDE_KEY, v ? '1' : '0')
  } catch {
    /* ignore */
  }
}

/** Run33-A：画布小地图可拖拽重定位——位置持久化（画布容器内 left/top 坐标；无值 = 默认右下角）。 */
export interface MinimapPos {
  left: number
  top: number
}
const MINIMAP_POS_KEY = 'datasail:pref:minimap_pos'

export function getMinimapPos(): MinimapPos | null {
  try {
    const raw = localStorage.getItem(MINIMAP_POS_KEY)
    if (!raw) return null
    const v = JSON.parse(raw) as Partial<MinimapPos>
    if (
      typeof v?.left === 'number' &&
      typeof v?.top === 'number' &&
      Number.isFinite(v.left) &&
      Number.isFinite(v.top)
    ) {
      return { left: v.left, top: v.top }
    }
  } catch {
    /* ignore */
  }
  return null
}

export function setMinimapPos(v: MinimapPos | null) {
  try {
    if (v === null) localStorage.removeItem(MINIMAP_POS_KEY)
    else localStorage.setItem(MINIMAP_POS_KEY, JSON.stringify({ left: v.left, top: v.top }))
  } catch {
    /* ignore */
  }
}

const FLOWS_VIEW_KEY = 'datasail:flows_view'

/** 流程列表视图（卡片网格 / 表格列表，默认卡片；非法值回退默认） */
export function getFlowsView(): FlowsViewPref {
  try {
    const raw = localStorage.getItem(FLOWS_VIEW_KEY)
    if (raw === 'card' || raw === 'list') return raw
  } catch {
    /* ignore */
  }
  return 'card'
}

export function setFlowsView(v: FlowsViewPref) {
  try {
    localStorage.setItem(FLOWS_VIEW_KEY, v)
  } catch {
    /* ignore */
  }
}

/* ---------- Run43-E：调度页视图（列表 / 日历），localStorage 持久化，刷新保持 ---------- */
export type SchedulesViewPref = 'list' | 'calendar'

const SCHEDULES_VIEW_KEY = 'datasail:schedules_view'

/** 调度页视图（列表 / 日历，默认列表；非法值回退默认） */
export function getSchedulesView(): SchedulesViewPref {
  try {
    const raw = localStorage.getItem(SCHEDULES_VIEW_KEY)
    if (raw === 'list' || raw === 'calendar') return raw
  } catch {
    /* ignore */
  }
  return 'list'
}

export function setSchedulesView(v: SchedulesViewPref) {
  try {
    localStorage.setItem(SCHEDULES_VIEW_KEY, v)
  } catch {
    /* ignore */
  }
}

/* ---------- Run56-C：调度列表排序（名称 / 下次运行 / 上次运行），localStorage 持久化，刷新保持 ---------- */
export type SchedulesSortKey = 'name' | 'next_run_at' | 'last_run_at'
export type SchedulesSortDir = 'asc' | 'desc'
export type SchedulesSortPref = { key: SchedulesSortKey; dir: SchedulesSortDir } | null

const SCHEDULES_SORT_KEY = 'datasail:schedules_sort'

const SCHEDULES_SORT_KEYS: SchedulesSortKey[] = ['name', 'next_run_at', 'last_run_at']

/** 调度列表排序（null = 未排序；非法值回退 null） */
export function getSchedulesSort(): SchedulesSortPref {
  try {
    const raw = localStorage.getItem(SCHEDULES_SORT_KEY)
    if (!raw) return null
    const v = JSON.parse(raw) as Partial<SchedulesSortPref>
    if (
      v &&
      (v.key === null || (SCHEDULES_SORT_KEYS.includes(v.key as SchedulesSortKey) && (v.dir === 'asc' || v.dir === 'desc')))
    ) {
      return v as SchedulesSortPref
    }
  } catch {
    /* ignore */
  }
  return null
}

export function setSchedulesSort(v: SchedulesSortPref) {
  try {
    if (v === null) localStorage.removeItem(SCHEDULES_SORT_KEY)
    else localStorage.setItem(SCHEDULES_SORT_KEY, JSON.stringify(v))
  } catch {
    /* ignore */
  }
}
