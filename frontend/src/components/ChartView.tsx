import { useEffect, useRef } from 'react'
import * as echarts from 'echarts/core'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { LegacyGridContainLabel } from 'echarts/features'
import { CanvasRenderer } from 'echarts/renderers'
import type { ComposeOption } from 'echarts/core'
import type { BarSeriesOption, LineSeriesOption, PieSeriesOption } from 'echarts/charts'
import type { GridComponentOption, LegendComponentOption, TooltipComponentOption } from 'echarts/components'
import { THEME_CHANGE_EVENT } from '../lib/theme'

// 按需注册（勿全量引入 echarts，避免打包体积爆炸）
echarts.use([
  BarChart,
  LineChart,
  PieChart,
  GridComponent,
  LegendComponent,
  TooltipComponent,
  LegacyGridContainLabel, // grid.containLabel 兼容（ECharts 6 起需显式启用）
  CanvasRenderer,
])

/** 后端 execute_chart 返回的 chart 配置（开放端口 ?format=chart 同构） */
export interface ChartSeriesSpec {
  field: string
  label: string
  values: (number | null)[]
}

export interface ChartSpec {
  type: 'bar' | 'line' | 'pie'
  x: string
  x_values: (string | number)[]
  series: ChartSeriesSpec[]
}

type Option = ComposeOption<
  BarSeriesOption | LineSeriesOption | PieSeriesOption | GridComponentOption | LegendComponentOption | TooltipComponentOption
>

// 主题感知：从 CSS 变量取文字/分割线/底色（亮暗切换后经 datasail:themechange 重建）
function readCssVar(name: string, fallback: string): string {
  try {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
    return v || fallback
  } catch {
    return fallback
  }
}

const PALETTE = ['#3b82f6', '#22c55e', '#f59e0b', '#a78bfa', '#ec4899', '#06b6d4', '#84cc16', '#f97316']

function buildOption(chart: ChartSpec, compact: boolean): Option {
  const AXIS_COLOR = readCssVar('--text-3', '#6f6f78')
  const SPLIT_COLOR = readCssVar('--border', '#2a2a30')
  const BG0 = readCssVar('--bg0', '#151517')
  const labels = chart.x_values.map((v) => String(v))
  const base = {
    textStyle: { color: AXIS_COLOR, fontSize: compact ? 10 : 12 },
    animationDuration: 300,
  }
  if (chart.type === 'pie') {
    const s = chart.series[0]
    const data = labels.map((name, i) => ({
      name,
      value: s?.values[i] ?? 0,
    }))
    return {
      ...base,
      color: PALETTE,
      tooltip: { trigger: 'item', textStyle: { fontSize: compact ? 10 : 12 } },
      legend: {
        type: 'scroll',
        bottom: 0,
        textStyle: { color: AXIS_COLOR, fontSize: compact ? 9 : 11 },
        itemWidth: compact ? 10 : 14,
        itemHeight: compact ? 8 : 12,
      },
      series: [
        {
          name: s?.label ?? chart.x,
          type: 'pie',
          radius: compact ? ['28%', '62%'] : ['38%', '68%'],
          center: ['50%', compact ? '46%' : '50%'],
          avoidLabelOverlap: true,
          itemStyle: { borderRadius: 4, borderColor: BG0, borderWidth: 1.5 },
          label: { show: !compact, color: AXIS_COLOR, fontSize: 10 },
          data,
        },
      ],
    }
  }
  // bar / line 共用的轴配置
  const series: (BarSeriesOption | LineSeriesOption)[] = chart.series.map((s, i) => ({
    name: s.label,
    type: chart.type === 'line' ? 'line' : 'bar',
    smooth: chart.type === 'line',
    symbolSize: compact ? 4 : 6,
    barMaxWidth: compact ? 18 : 36,
    data: s.values,
    itemStyle: i === 0 ? { borderRadius: [3, 3, 0, 0] } : undefined,
  }))
  return {
    ...base,
    color: PALETTE,
    tooltip: { trigger: 'axis', textStyle: { fontSize: compact ? 10 : 12 } },
    legend: {
      type: 'scroll',
      bottom: 0,
      textStyle: { color: AXIS_COLOR, fontSize: compact ? 9 : 11 },
      itemWidth: compact ? 10 : 14,
      itemHeight: compact ? 8 : 12,
    },
    grid: {
      left: compact ? 6 : 12,
      right: compact ? 6 : 16,
      top: compact ? 4 : 14,
      bottom: compact ? 22 : 34,
      containLabel: true,
    },
    xAxis: {
      type: 'category',
      data: labels,
      axisLine: { lineStyle: { color: SPLIT_COLOR } },
      axisLabel: { color: AXIS_COLOR, fontSize: compact ? 9 : 11, interval: 0, rotate: labels.length > 6 ? 30 : 0 },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      splitLine: { lineStyle: { color: SPLIT_COLOR } },
      axisLabel: { color: AXIS_COLOR, fontSize: compact ? 9 : 11 },
    },
    series,
  }
}

/**
 * 通用图表渲染组件：输入后端 chart 配置 JSON，输出 ECharts 图。
 * compact 模式用于节点卡片小图；完整模式用于试运行面板。
 */
export default function ChartView({ chart, compact = false, height }: { chart: ChartSpec; compact?: boolean; height?: number }) {
  const ref = useRef<HTMLDivElement>(null)
  const instRef = useRef<echarts.ECharts | null>(null)
  const chartRef = useRef(chart)
  chartRef.current = chart

  useEffect(() => {
    const el = ref.current
    if (!el) return
    const inst = echarts.init(el)
    instRef.current = inst
    inst.setOption(buildOption(chartRef.current, compact))
    const ro = new ResizeObserver(() => inst.resize())
    ro.observe(el)
    // 主题切换（datasail:themechange）时用新 CSS 变量重建 option
    const onTheme = () => inst.setOption(buildOption(chartRef.current, compact), true)
    window.addEventListener(THEME_CHANGE_EVENT, onTheme)
    return () => {
      ro.disconnect()
      window.removeEventListener(THEME_CHANGE_EVENT, onTheme)
      inst.dispose()
      instRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    instRef.current?.setOption(buildOption(chart, compact), true)
  }, [chart, compact])

  return <div ref={ref} style={{ width: '100%', height: height ?? (compact ? 96 : 260) }} />
}
