import * as echarts from 'echarts/core'
import { withAlpha, type ChartTheme } from '@/hooks/use-chart-theme'

/** ECharts theme derived from resolved DS tokens (see `useChartTheme`). */
export function buildDigiresTheme(theme: ChartTheme) {
  const monoLabel = { fontSize: 11, color: theme.axisColor, fontFamily: theme.monoFont }
  const axis = {
    axisLine: { show: false, lineStyle: { color: theme.borderColor } },
    axisTick: { show: false, lineStyle: { color: theme.borderColor } },
    axisLabel: monoLabel,
    nameTextStyle: { fontSize: 11, color: theme.axisColor },
    splitLine: { lineStyle: { color: theme.gridColor, type: 'dashed' as const } },
    splitArea: { areaStyle: { color: ['transparent', theme.subtle] } },
  }
  return {
    color: [...theme.series],
    backgroundColor: 'transparent',
    textStyle: {
      fontFamily: 'Be Vietnam Pro, -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif',
      fontSize: 12,
      color: theme.axisColor,
    },
    title: {
      textStyle: { fontSize: 15, fontWeight: '500', color: theme.textColor },
      subtextStyle: { color: theme.axisColor },
    },
    legend: {
      textStyle: { fontSize: 12, color: theme.softColor },
      inactiveColor: theme.gridColor,
      itemGap: 16,
    },
    tooltip: {
      backgroundColor: theme.tooltipBg,
      borderColor: theme.tooltipBorder,
      borderWidth: 1,
      padding: [8, 10],
      textStyle: { fontSize: 12, color: theme.tooltipText, fontFamily: theme.monoFont },
      extraCssText: 'border-radius:8px; box-shadow:none;',
      axisPointer: {
        lineStyle: { color: theme.borderColor },
        crossStyle: { color: theme.borderColor },
        // ECharts draws the shadow pointer above the series: it must stay translucent or it hides the bars.
        shadowStyle: { color: withAlpha(theme.textColor, 0.06) },
        label: {
          backgroundColor: theme.tooltipBg,
          borderColor: theme.tooltipBorder,
          borderWidth: 1,
          color: theme.tooltipText,
          fontFamily: theme.monoFont,
        },
      },
    },
    categoryAxis: axis,
    valueAxis: axis,
    logAxis: axis,
    timeAxis: axis,
    visualMap: { textStyle: monoLabel },
    dataZoom: {
      borderColor: theme.gridColor,
      fillerColor: theme.subtle,
      textStyle: monoLabel,
      dataBackground: {
        lineStyle: { color: theme.borderColor },
        areaStyle: { color: theme.subtle },
      },
    },
    line: { lineStyle: { width: 1.5 }, symbolSize: 6, smooth: false },
    bar: {
      barMaxWidth: 40,
      itemStyle: { borderRadius: [4, 4, 0, 0] },
      label: { color: theme.softColor, textBorderWidth: 0, textBorderColor: 'transparent' },
    },
  }
}

/** Theme name for the current mode; registers (or refreshes) it with resolved tokens. */
export function registerDigiresTheme(theme: ChartTheme): string {
  const name = theme.isDark ? 'digires-dark' : 'digires-light'
  echarts.registerTheme(name, buildDigiresTheme(theme))
  return name
}
