import type { EChartsOption, LineSeriesOption } from 'echarts'

type VisualizationDataPoint = number | null | [number, number | null]

export interface VisualizationSeriesSpec {
  id?: string
  name: string
  data: VisualizationDataPoint[]
  color: string
  unit?: string
  axis?: 'power' | 'state'
  yAxisIndex: 0 | 1
  dashed?: boolean
  /** Stroke width in px; defaults to 1.5. */
  lineWidth?: number
  areaOpacity?: number
  /** Area fill colour (e.g. a gradient); defaults to the line colour. */
  areaColor?: NonNullable<LineSeriesOption['areaStyle']>['color']
  symbol?: 'none' | 'circle'
  symbolSize?: number
  smooth?: boolean | number
  smoothMonotone?: 'x' | 'y'
  step?: 'start' | 'end' | 'middle'
}

interface BuildVisualizationChartOptionArgs {
  labels: string[]
  series: VisualizationSeriesSpec[]
  selected?: Record<string, boolean>
  zoomWindow?: { start: number; end: number }
  showDataZoom?: boolean
  showLegend?: boolean
  gridRight?: number
  zeroLineColor?: string
  axisColor?: string
  gridColor?: string
}

const LEFT_AXIS_NAME = 'Energy flow'
const RIGHT_AXIS_NAME = 'Battery SoC'
const UNSAFE_KEYS = new Set(['__proto__', 'constructor', 'prototype'])

function hasOwn(obj: object, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(obj, key)
}

function sanitizeAxisUnit(unit: unknown, fallback: string): string {
  if (typeof unit !== 'string') return fallback
  // Strip HTML tags, ECharts rich-text/template delimiters, and control characters.
  const cleaned = unit
    .replace(/<[^>]*>/g, '')
    .replace(/[<>{}|\u0000-\u001F\u007F]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
  return cleaned.length > 0 ? cleaned : fallback
}

function sanitizeZoomWindow(
  zoomWindow?: { start: number; end: number },
): { start: number; end: number } {
  const clamp = (value: unknown, fallback: number): number =>
    typeof value === 'number' && Number.isFinite(value)
      ? Math.min(100, Math.max(0, value))
      : fallback

  const start = clamp(zoomWindow?.start, 0)
  const end = clamp(zoomWindow?.end, 100)
  return start <= end ? { start, end } : { start: end, end: start }
}

function getSelectionFlag(
  selected: Record<string, boolean> | undefined,
  primaryKey: string,
  fallbackKey: string,
): boolean {
  if (selected == null || typeof selected !== 'object') return true
  if (hasOwn(selected, primaryKey) && typeof selected[primaryKey] === 'boolean') {
    return selected[primaryKey]
  }
  if (hasOwn(selected, fallbackKey) && typeof selected[fallbackKey] === 'boolean') {
    return selected[fallbackKey]
  }
  return true
}

function sanitizeSelectedMap(
  selected: Record<string, boolean> | undefined,
): Record<string, boolean> | undefined {
  if (selected == null || typeof selected !== 'object') return undefined
  const safe: Record<string, boolean> = {}
  for (const [key, value] of Object.entries(selected)) {
    if (UNSAFE_KEYS.has(key) || typeof value !== 'boolean') continue
    safe[key] = value
  }
  return safe
}

function sanitizeSeriesData(
  data: unknown,
  isSelected: boolean,
): VisualizationDataPoint[] {
  if (!Array.isArray(data)) return []
  const cleaned: VisualizationDataPoint[] = []
  for (const point of data) {
    if (Array.isArray(point)) {
      const [x, y] = point as [unknown, unknown]
      if (typeof x !== 'number' || !Number.isFinite(x)) continue
      const safeY = isSelected && typeof y === 'number' && Number.isFinite(y) ? y : null
      cleaned.push([x, safeY])
    } else if (isSelected && typeof point === 'number' && Number.isFinite(point)) {
      cleaned.push(point)
    } else {
      cleaned.push(null)
    }
  }
  return cleaned
}

export function buildVisualizationChartOption({
  labels,
  series,
  selected,
  zoomWindow,
  showDataZoom = false,
  showLegend = true,
  gridRight = 48,
  zeroLineColor = '#cfcfcf',
  axisColor = '#5d5d5d',
  gridColor = '#cfcfcf',
}: BuildVisualizationChartOptionArgs): EChartsOption {
  const safeLabels = Array.isArray(labels) ? labels : []
  const safeSeries = Array.isArray(series)
    ? series.filter((item): item is VisualizationSeriesSpec => item != null && typeof item === 'object')
    : []
  const safeSelected = sanitizeSelectedMap(selected)
  const safeGridRight =
    typeof gridRight === 'number' && Number.isFinite(gridRight) && gridRight >= 0
      ? gridRight
      : 48
  const safeZoom = sanitizeZoomWindow(zoomWindow)

  const selectedFlags = safeSeries.map((item) => {
    const selectedKey = item.id ?? item.name
    return getSelectionFlag(safeSelected, selectedKey, item.name)
  })
  const firstPowerSeriesIndex = safeSeries.findIndex(
    (item, index) => (item.axis === 'power' || item.yAxisIndex === 0) && selectedFlags[index],
  )
  const powerAxisUnit = sanitizeAxisUnit(
    safeSeries.find((item) => item.yAxisIndex === 0)?.unit,
    'kW',
  )
  const stateAxisUnit = sanitizeAxisUnit(
    safeSeries.find((item) => item.yAxisIndex === 1)?.unit,
    '%',
  )

  const sanitizedSeriesData = safeSeries.map((item, index) =>
    sanitizeSeriesData(item.data, selectedFlags[index]),
  )
  const hasTupleSeries = sanitizedSeriesData.some((points) =>
    points.some((point) => Array.isArray(point)),
  )

  let valueAxisMax = Math.max(0, safeLabels.length - 1)
  if (safeLabels.length === 0 && hasTupleSeries) {
    let maxTupleX = 0
    for (const points of sanitizedSeriesData) {
      for (const point of points) {
        if (Array.isArray(point) && point[0] > maxTupleX) {
          maxTupleX = point[0]
        }
      }
    }
    valueAxisMax = maxTupleX
  }

  return {
    animationDuration: 240,
    animationEasing: 'cubicOut',
    animationDurationUpdate: 220,
    animationEasingUpdate: 'cubicOut',
    grid: {
      top: 16,
      right: safeGridRight,
      bottom: showDataZoom ? (showLegend ? 72 : 56) : showLegend ? 40 : 48,
      left: 56,
      containLabel: true,
    },
    legend: {
      show: showLegend,
      bottom: showDataZoom ? 24 : 4,
      left: 'center',
      itemWidth: 12,
      itemHeight: 8,
      textStyle: { fontSize: 11, color: axisColor },
      ...(safeSelected != null ? { selected: safeSelected } : {}),
    },
    ...(showDataZoom ? {
      dataZoom: [
        {
          type: 'slider',
          bottom: 2,
          height: 25,
          start: safeZoom.start,
          end: safeZoom.end,
          borderRadius: 8,
          // Series data only covers the zoomed window (plus a sample each side), so a data-shadow
          // thumbnail would show that slice instead of the whole range.
          showDataShadow: false,
        },
        {
          type: 'inside',
          start: safeZoom.start,
          end: safeZoom.end,
        },
      ],
    } : {}),
    xAxis: hasTupleSeries
      ? {
          type: 'value',
          min: 0,
          max: valueAxisMax,
          axisLabel: { show: false },
          axisTick: { show: false },
          splitLine: { show: false },
        }
      : {
          type: 'category',
          data: safeLabels,
          axisLabel: { fontSize: 11, color: axisColor },
          axisLine: { show: false },
          axisTick: { show: false },
        },
    yAxis: [
      {
        type: 'value',
        name: LEFT_AXIS_NAME,
        position: 'left',
        nameGap: 18,
        nameTextStyle: { fontSize: 11, color: axisColor, padding: [0, 0, 8, 0] },
        axisLabel: { fontSize: 11, color: axisColor, formatter: `{value} ${powerAxisUnit}` },
        splitLine: { lineStyle: { color: gridColor, type: 'dashed' } },
      },
      {
        type: 'value',
        name: RIGHT_AXIS_NAME,
        position: 'right',
        ...(stateAxisUnit === '%' ? { min: 0, max: 100 } : {}),
        nameGap: 18,
        nameTextStyle: { fontSize: 11, color: axisColor, padding: [0, 0, 8, 0] },
        axisLabel: { fontSize: 11, color: axisColor, formatter: `{value} ${stateAxisUnit}` },
        splitLine: { show: false },
      },
    ],
    tooltip: {
      trigger: 'axis',
      showContent: false,
      axisPointer: { type: 'none' },
    },
    series: safeSeries.map((item, index) => {
      const isPowerSeries = item.axis === 'power' || item.yAxisIndex === 0
      const isSelected = selectedFlags[index]
      const safeLineWidth =
        typeof item.lineWidth === 'number' && Number.isFinite(item.lineWidth) && item.lineWidth >= 0
          ? item.lineWidth
          : 1.5
      const safeAreaOpacity =
        typeof item.areaOpacity === 'number' && Number.isFinite(item.areaOpacity)
          ? Math.min(1, Math.max(0, item.areaOpacity))
          : null

      return {
        ...(item.id ? { id: item.id } : {}),
        name: item.name,
        type: 'line' as const,
        z: 10,
        yAxisIndex: item.yAxisIndex === 1 ? 1 : 0,
        data: sanitizedSeriesData[index],
        lineStyle: {
          color: item.color,
          width: safeLineWidth,
          type: item.dashed ? ('dashed' as const) : ('solid' as const),
          cap: 'round',
          join: 'round',
        },
        ...(safeAreaOpacity != null ? {
          areaStyle: {
            color: item.areaColor ?? item.color,
            opacity: safeAreaOpacity,
          },
        } : {}),
        itemStyle: { color: item.color },
        symbol: 'none',
        showSymbol: false,
        smooth: item.smooth ?? false,
        smoothMonotone: item.smoothMonotone ?? 'x',
        ...(item.step != null ? { step: item.step } : {}),
        ...(index === firstPowerSeriesIndex && isPowerSeries && isSelected ? {
          markLine: {
            z: 0,
            zlevel: 0,
            silent: true,
            symbol: 'none',
            label: { show: false },
            data: [{ yAxis: 0 }],
            lineStyle: { color: zeroLineColor, type: 'solid', width: 1 },
          },
        } : {}),
      }
    }),
  }
}
