'use client'

import { useMemo } from 'react'
import type { EChartsOption } from 'echarts'

import { EChartsBase } from '@/components/charts/echarts-base'
import { ChartCard, type LegendItem } from '@/components/ui'
import { useChartTheme, withAlpha } from '@/hooks/use-chart-theme'
import type { FlexibilityRegionSummary } from '@/lib/api/flexibility'

interface FlexibilityEnvelopeChartProps {
  region: FlexibilityRegionSummary | null
  loading?: boolean
  error?: string | null
  onRetry?: () => void
}

function formatStepLabel(stepIndex: number, dtHours: number): string {
  const totalMinutes = Math.round(stepIndex * dtHours * 60)
  const hours = Math.floor(totalMinutes / 60) % 24
  const minutes = totalMinutes % 60
  return `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}`
}

export function FlexibilityEnvelopeChart({
  region,
  loading = false,
  error = null,
  onRetry,
}: FlexibilityEnvelopeChartProps) {
  const theme = useChartTheme()

  const legendItems: LegendItem[] = useMemo(
    () => [
      { label: 'Conservative upward flex (+kW)', color: theme.status.emerald, shape: 'square' },
      { label: 'Conservative downward flex (−kW)', color: theme.status.indigo, shape: 'square' },
      { label: 'Nominal outer bound (kW)', color: theme.axisColor, shape: 'line' },
    ],
    [theme.status.emerald, theme.status.indigo, theme.axisColor],
  )

  const option: EChartsOption = useMemo(() => {
    if (!region || region.p_up_kw.length === 0) {
      return {}
    }

    const labels = region.p_up_kw.map((_, idx) => formatStepLabel(idx, region.dt_hours))
    const pUp = region.p_up_kw.map((v) => Number(v.toFixed(2)))
    const pDownNeg = region.p_down_kw.map((v) => Number((-v).toFixed(2)))
    const nomUp = region.nominal_p_up_kw.map((v) => Number(v.toFixed(2)))
    const nomDownNeg = region.nominal_p_down_kw.map((v) => Number((-v).toFixed(2)))

    return {
      animationDuration: 320,
      grid: {
        left: 60,
        right: 24,
        top: 20,
        bottom: 40,
      },
      tooltip: {
        trigger: 'axis',
        backgroundColor: theme.tooltipBg,
        borderColor: theme.tooltipBorder,
        textStyle: {
          color: theme.tooltipText,
          fontSize: 12,
        },
        axisPointer: {
          type: 'line',
          lineStyle: { color: theme.borderColor, type: 'dashed' },
        },
        formatter: (params: unknown) => {
          const items = Array.isArray(params)
            ? (params as { seriesName: string; value: number; color: string; axisValueLabel?: string }[])
            : []
          if (items.length === 0) return ''
          const header = items[0]?.axisValueLabel ?? ''
          const rows = items
            .map((item) => {
              const absVal = Math.abs(Number(item.value ?? 0)).toFixed(1)
              const sign = item.seriesName.includes('downward') || item.seriesName.includes('Nominal down') ? '−' : '+'
              return `<div style="display:flex;align-items:center;justify-content:space-between;gap:14px;margin-top:3px">
                <span style="display:inline-flex;align-items:center;gap:6px">
                  <span style="width:8px;height:8px;border-radius:2px;background:${item.color}"></span>
                  <span>${item.seriesName}</span>
                </span>
                <span style="font-family:${theme.monoFont};font-weight:600">${sign}${absVal} kW</span>
              </div>`
            })
            .join('')
          return `<div style="font-weight:600;margin-bottom:4px">Interval ${header}</div>${rows}`
        },
      },
      xAxis: {
        type: 'category',
        data: labels,
        boundaryGap: false,
        axisLine: { lineStyle: { color: theme.borderColor } },
        axisTick: { show: false },
        axisLabel: {
          color: theme.axisColor,
          fontFamily: theme.monoFont,
          fontSize: 11,
          interval: Math.max(0, Math.floor(labels.length / 8) - 1),
        },
      },
      yAxis: {
        type: 'value',
        name: 'Power (kW)',
        nameTextStyle: {
          color: theme.axisColor,
          fontSize: 11,
          padding: [0, 0, 0, 8],
        },
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: theme.gridColor } },
        axisLabel: {
          color: theme.axisColor,
          fontFamily: theme.monoFont,
          fontSize: 11,
          formatter: (val: number) => `${val > 0 ? '+' : ''}${val}`,
        },
      },
      series: [
        {
          id: 'conservative-up',
          name: 'Conservative upward flex',
          type: 'line',
          data: pUp,
          smooth: false,
          showSymbol: false,
          lineStyle: { width: 2, color: theme.status.emerald },
          itemStyle: { color: theme.status.emerald },
          areaStyle: {
            color: withAlpha(theme.status.emerald, theme.isDark ? 0.24 : 0.2),
            origin: 0,
          },
          z: 3,
        },
        {
          id: 'conservative-down',
          name: 'Conservative downward flex',
          type: 'line',
          data: pDownNeg,
          smooth: false,
          showSymbol: false,
          lineStyle: { width: 2, color: theme.status.indigo },
          itemStyle: { color: theme.status.indigo },
          areaStyle: {
            color: withAlpha(theme.status.indigo, theme.isDark ? 0.24 : 0.2),
            origin: 0,
          },
          z: 3,
        },
        {
          id: 'nominal-up',
          name: 'Nominal upward outer bound',
          type: 'line',
          data: nomUp,
          smooth: false,
          showSymbol: false,
          lineStyle: { width: 1.25, type: 'dashed', color: withAlpha(theme.status.emerald, 0.55) },
          itemStyle: { color: withAlpha(theme.status.emerald, 0.55) },
          z: 2,
        },
        {
          id: 'nominal-down',
          name: 'Nominal downward outer bound',
          type: 'line',
          data: nomDownNeg,
          smooth: false,
          showSymbol: false,
          lineStyle: { width: 1.25, type: 'dashed', color: withAlpha(theme.status.indigo, 0.55) },
          itemStyle: { color: withAlpha(theme.status.indigo, 0.55) },
          z: 2,
        },
      ],
    }
  }, [region, theme])

  const hasNoCapacity = region !== null && region.peak_up_kw === 0 && region.peak_down_kw === 0 && region.asset_count === 0
  const confidencePct = region ? Math.round(region.confidence_level * 100) : 90

  return (
    <ChartCard
      title="Conservative Flexibility Region Envelope"
      description={
        region
          ? `${confidencePct}% chance-constrained upward (+kW injection / load shed) and downward (−kW charge / curtailment) reserve headroom across ${region.horizon_steps} intervals (${Math.round(region.dt_hours * 60)}-min MTU).`
          : 'Shaded upward and downward power reserve envelope across the optimization horizon.'
      }
      legend={legendItems}
      height={340}
      loading={loading}
      error={error}
      onRetry={onRetry}
      empty={
        region === null
          ? 'No region computed yet'
          : hasNoCapacity && 'No flexible capacity configured in this environment'
      }
    >
      <EChartsBase option={option} height="100%" />
    </ChartCard>
  )
}
