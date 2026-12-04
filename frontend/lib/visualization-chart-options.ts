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
  const firstPowerSeriesIndex = series.findIndex((item) => item.axis === 'power' || item.yAxisIndex === 0)
  const powerAxisUnit = series.find((item) => item.yAxisIndex === 0)?.unit ?? 'kW'
  const stateAxisUnit = series.find((item) => item.yAxisIndex === 1)?.unit ?? '%'

  return {
    animationDuration: 240,
    animationEasing: 'cubicOut',
    animationDurationUpdate: 220,
    animationEasingUpdate: 'cubicOut',
    grid: {
      top: 16,
      right: gridRight,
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
      ...(selected != null ? { selected } : {}),
    },
    ...(showDataZoom ? {
      dataZoom: [
        {
          type: 'slider',
          bottom: 2,
          height: 25,
          start: zoomWindow?.start ?? 0,
          end: zoomWindow?.end ?? 100,
          borderRadius: 8,
          // Series data only covers the zoomed window (plus a sample each side), so a data-shadow
          // thumbnail would show that slice instead of the whole range.
          showDataShadow: false,
        },
        {
          type: 'inside',
          start: zoomWindow?.start ?? 0,
          end: zoomWindow?.end ?? 100,
        },
      ],
    } : {}),
    xAxis: series.some((s) => s.data.length > 0 && Array.isArray(s.data[0]))
      ? {
          type: 'value',
          min: 0,
          max: Math.max(0, labels.length - 1),
          axisLabel: { show: false },
          axisTick: { show: false },
          splitLine: { show: false },
        }
      : {
          type: 'category',
          data: labels,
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
    series: series.map((item, index) => {
      const selectedKey = item.id ?? item.name
      const isPowerSeries = item.axis === 'power' || item.yAxisIndex === 0
      const isSelected = selected == null
        ? true
        : selected[selectedKey] ?? selected[item.name] ?? true

      return {
        ...(item.id ? { id: item.id } : {}),
        name: item.name,
        type: 'line' as const,
        z: 10,
        yAxisIndex: item.yAxisIndex,
        data: isSelected
          ? item.data
          : item.data.map((p) => (Array.isArray(p) ? [p[0], null] : null)),
        lineStyle: {
          color: item.color,
          width: item.lineWidth ?? 1.5,
          type: item.dashed ? ('dashed' as const) : ('solid' as const),
          cap: 'round',
          join: 'round',
        },
        ...(item.areaOpacity != null ? {
          areaStyle: {
            color: item.areaColor ?? item.color,
            opacity: item.areaOpacity,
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
