import * as echarts from 'echarts/core'
import { withAlpha, type ChartTheme } from '@/hooks/use-chart-theme'

/** Primary DigiRES brand emerald preserved in fallback palettes. */
export const DIGIRES_BRAND_PRIMARY = '#0B6E3B'

const FALLBACK_SERIES: readonly string[] = [
  DIGIRES_BRAND_PRIMARY,
  '#4e79a7',
  '#e0a912',
  '#e15759',
  '#59a14f',
  '#b07aa1',
]

const LIGHT_FALLBACK = {
  textColor: 'rgb(20, 20, 22)',
  softColor: 'rgb(85, 85, 93)',
  axisColor: 'rgb(115, 115, 124)',
  gridColor: 'rgb(239, 239, 242)',
  borderColor: 'rgb(230, 230, 234)',
  tooltipBg: 'rgb(255, 255, 255)',
  tooltipBorder: 'rgb(230, 230, 234)',
  tooltipText: 'rgb(20, 20, 22)',
  subtle: 'rgb(243, 243, 245)',
  shadowFallback: 'rgba(20, 20, 22, 0.06)',
  monoFont: 'ui-monospace, monospace',
} as const

const DARK_FALLBACK = {
  textColor: 'rgb(244, 244, 245)',
  softColor: 'rgb(184, 184, 194)',
  axisColor: 'rgb(142, 142, 152)',
  gridColor: 'rgb(39, 39, 46)',
  borderColor: 'rgb(52, 52, 60)',
  tooltipBg: 'rgb(24, 24, 28)',
  tooltipBorder: 'rgb(52, 52, 60)',
  tooltipText: 'rgb(244, 244, 245)',
  subtle: 'rgb(32, 32, 38)',
  shadowFallback: 'rgba(244, 244, 245, 0.06)',
  monoFont: 'ui-monospace, monospace',
} as const

const CONTROL_CHARS = /[\u0000-\u001f\u007f]/

function safeColor(value: unknown, fallback: string): string {
  if (typeof value !== 'string') return fallback
  const trimmed = value.trim()
  if (trimmed.length === 0 || CONTROL_CHARS.test(trimmed)) return fallback
  return trimmed
}

function safeFont(value: unknown, fallback: string): string {
  if (typeof value !== 'string') return fallback
  const trimmed = value.trim()
  if (trimmed.length === 0 || CONTROL_CHARS.test(trimmed)) return fallback
  return trimmed
}

function resolveSeriesPalette(series: unknown): string[] {
  if (!Array.isArray(series)) return [...FALLBACK_SERIES]
  const valid = series
    .filter((entry): entry is string => typeof entry === 'string')
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0 && !CONTROL_CHARS.test(entry))
  return valid.length > 0 ? valid : [...FALLBACK_SERIES]
}

function resolveShadowPointerColor(textColor: string, fallback: string): string {
  const translucent = withAlpha(textColor, 0.06)
  const match = /^rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*([\d.]+)\s*\)$/.exec(translucent)
  const alpha = match ? Number(match[1]) : NaN
  return Number.isFinite(alpha) && alpha > 0 && alpha < 0.5 ? translucent : fallback
}

/** ECharts theme derived from resolved DS tokens (see `useChartTheme`). */
export function buildDigiresTheme(theme?: Partial<ChartTheme> | null) {
  const isDark = theme?.isDark === true
  const defaults = isDark ? DARK_FALLBACK : LIGHT_FALLBACK

  const textColor = safeColor(theme?.textColor, defaults.textColor)
  const softColor = safeColor(theme?.softColor, defaults.softColor)
  const axisColor = safeColor(theme?.axisColor, defaults.axisColor)
  const gridColor = safeColor(theme?.gridColor, defaults.gridColor)
  const borderColor = safeColor(theme?.borderColor, defaults.borderColor)
  const tooltipBg = safeColor(theme?.tooltipBg, defaults.tooltipBg)
  const tooltipBorder = safeColor(theme?.tooltipBorder, defaults.tooltipBorder)
  const tooltipText = safeColor(theme?.tooltipText, defaults.tooltipText)
  const subtle = safeColor(theme?.subtle, defaults.subtle)
  const monoFont = safeFont(theme?.monoFont, defaults.monoFont)
  const color = resolveSeriesPalette(theme?.series)

  const monoLabel = { fontSize: 11, color: axisColor, fontFamily: monoFont }
  const axis = {
    axisLine: { show: false, lineStyle: { color: borderColor } },
    axisTick: { show: false, lineStyle: { color: borderColor } },
    axisLabel: monoLabel,
    nameTextStyle: { fontSize: 11, color: axisColor },
    splitLine: { lineStyle: { color: gridColor, type: 'dashed' as const } },
    splitArea: { areaStyle: { color: ['transparent', subtle] } },
  }
  return {
    color,
    backgroundColor: 'transparent',
    textStyle: {
      fontFamily: 'Be Vietnam Pro, -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif',
      fontSize: 12,
      color: axisColor,
    },
    title: {
      textStyle: { fontSize: 15, fontWeight: '500', color: textColor },
      subtextStyle: { color: axisColor },
    },
    legend: {
      textStyle: { fontSize: 12, color: softColor },
      inactiveColor: gridColor,
      itemGap: 16,
      pageIconColor: softColor,
      pageIconInactiveColor: gridColor,
      pageIconSize: 10,
      pageTextStyle: monoLabel,
    },
    tooltip: {
      backgroundColor: tooltipBg,
      borderColor: tooltipBorder,
      borderWidth: 1,
      padding: [8, 10],
      textStyle: { fontSize: 12, color: tooltipText, fontFamily: monoFont },
      extraCssText: 'border-radius:8px; box-shadow:none;',
      axisPointer: {
        lineStyle: { color: borderColor },
        crossStyle: { color: borderColor },
        // ECharts draws the shadow pointer above the series: it must stay translucent or it hides the bars.
        shadowStyle: { color: resolveShadowPointerColor(textColor, defaults.shadowFallback) },
        label: {
          backgroundColor: tooltipBg,
          borderColor: tooltipBorder,
          borderWidth: 1,
          color: tooltipText,
          fontFamily: monoFont,
        },
      },
    },
    categoryAxis: axis,
    valueAxis: axis,
    logAxis: axis,
    timeAxis: axis,
    visualMap: { textStyle: monoLabel },
    dataZoom: {
      borderColor: gridColor,
      fillerColor: subtle,
      textStyle: monoLabel,
      dataBackground: {
        lineStyle: { color: borderColor },
        areaStyle: { color: subtle },
      },
    },
    line: { lineStyle: { width: 1.5 }, symbolSize: 6, smooth: false },
    bar: {
      barMaxWidth: 40,
      itemStyle: { borderRadius: [4, 4, 0, 0] },
      label: { color: softColor, textBorderWidth: 0, textBorderColor: 'transparent' },
    },
  }
}

/** Theme name for the current mode; registers (or refreshes) it with resolved tokens. */
export function registerDigiresTheme(theme?: Partial<ChartTheme> | null): string {
  const name = theme?.isDark === true ? 'digires-dark' : 'digires-light'
  echarts.registerTheme(name, buildDigiresTheme(theme))
  return name
}
