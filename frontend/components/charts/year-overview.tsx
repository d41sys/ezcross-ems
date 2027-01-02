'use client'

import { useMemo, useState } from 'react'
import type { EChartsOption } from 'echarts'

import { ChartCard } from '@/components/charts/chart-card'
import { EChartsBase } from '@/components/charts/echarts-base'
import { fadeFill, formatDayTitle } from '@/components/charts/energy-time-series-chart'
import { useEnergyTimeSeriesLink } from '@/components/charts/energy-time-series-link'
import { Button } from '@/components/ui/button'
import { ToggleGroup } from '@/components/ui/toggle-group'
import { colorRamp, useChartTheme } from '@/hooks/use-chart-theme'
import { formatNumber, formatPower } from '@/lib/formatters'
import {
  countLimitUse,
  durationCurve,
  findExtremes,
  HEAVY_USE_SHARE,
  HOURS_PER_DAY,
  hoursFrom,
  type HourValue,
} from '@/lib/year-overview'

const PLOT_HEIGHT = 284
/** A limit this many times the highest power would flatten the curve: it is then only told in words. */
const MAX_LIMIT_SCALE = 3

/** One quantity of the run in kW, hour by hour. `less` names what a value below zero is. */
export interface YearQuantity {
  id: 'grid' | 'load' | 'pv' | 'battery'
  label: string
  values: number[]
  more: string
  less?: string
}

/** The highest power of each quantity over all runs on the page, in either direction. */
export type YearScale = Partial<Record<YearQuantity['id'], number>>

export function yearScale(runs: YearQuantity[][]): YearScale {
  const scale: YearScale = {}
  for (const { id, values } of runs.flat()) {
    const extremes = findExtremes(values)
    if (extremes) scale[id] = Math.max(scale[id] ?? 0, extremes.highest.value, -extremes.lowest.value)
  }
  return scale
}

interface YearOverviewProps {
  /** Grid power comes first. */
  quantities: YearQuantity[]
  /** Runs side by side share it, so that one colour is one power. */
  scale: YearScale
  startDate: Date
  gridLimitKw: number | null
  /** The experiment, when the page shows more than one. */
  name?: string
  /** Element id of the line chart that a pressed day opens in. */
  chartId: string
}

const clock = (hour: number) => `${String(hour % HOURS_PER_DAY).padStart(2, '0')}:00`
const hours = (count: number) => `${formatNumber(count)} ${count === 1 ? 'hour' : 'hours'}`

function describeLimit(values: number[], limitKw: number | null): string {
  if (limitKw == null) return 'This run has no connection limit stored.'
  const { heavy, above } = countLimitUse(values, limitKw)
  const limit = `the ${formatPower(limitKw)} limit`
  const share = `${HEAVY_USE_SHARE * 100}%`
  if (heavy === 0) return `Always below ${share} of ${limit}.`
  if (above === 0) return `At ${share} or more of ${limit} for ${hours(heavy)}, never above it.`
  return `Above ${limit} for ${hours(above)}, and at ${share} or more of it for ${hours(heavy)}.`
}

export function YearOverview({ quantities, scale, startDate, gridLimitKw, name, chartId }: YearOverviewProps) {
  const grid = quantities.find((quantity) => quantity.id === 'grid')
  const suffix = name ? ` · ${name}` : ''
  return (
    <div className="grid shrink-0 gap-3 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
      <YearCard title={`Year at a glance${suffix}`} quantities={quantities} scale={scale} startDate={startDate} chartId={chartId} />
      {grid && <DurationCard title={`Hours at each level${suffix}`} values={grid.values} limitKw={gridLimitKw} />}
    </div>
  )
}

function YearCard({ title, quantities, scale, startDate, chartId }: {
  title: string
  quantities: YearQuantity[]
  scale: YearScale
  startDate: Date
  chartId: string
}) {
  const theme = useChartTheme()
  const link = useEnergyTimeSeriesLink()
  const openDay = link?.[0].view === 'day' ? link[0].day : null
  const setTime = link?.[1]
  const [chosen, setChosen] = useState(quantities[0].id)
  const quantity = quantities.find((entry) => entry.id === chosen) ?? quantities[0]
  const { values, less, more } = quantity
  const extremes = useMemo(() => findExtremes(values), [values])
  // Both directions share one scale too.
  const end = scale[quantity.id] || 1

  const open = (day: number) => {
    setTime?.((time) => ({ ...time, day, view: 'day', cursor: null, zoom: null }))
    document.getElementById(chartId)?.scrollIntoView({ block: 'nearest' })
  }

  const option = useMemo<EChartsOption>(() => {
    const dayCount = Math.ceil(values.length / HOURS_PER_DAY)
    const dates = Array.from({ length: dayCount }, (_, day) => {
      const date = new Date(startDate)
      date.setDate(date.getDate() + day)
      return date
    })
    const color = theme.flow[quantity.id]
    const other = quantity.id === 'grid' ? theme.flow.pv : theme.flow.soc
    const axisLabel = { color: theme.axisColor, fontSize: 11, fontFamily: theme.monoFont }
    return {
      animation: false,
      tooltip: {
        confine: true,
        formatter: (params: unknown) => {
          const [day, hour, value] = (params as { data: [number, number, number] }).data
          const words = value < 0 && less ? less : more
          return `${formatDayTitle(day, startDate)} · ${clock(hour)}–${clock(hour + 1)}<br/>${words} <b>${formatPower(Math.abs(value))}</b>`
        },
      },
      grid: { top: 8, bottom: 68, left: 48, right: 8 },
      xAxis: {
        type: 'category',
        data: dates.map((date) => date.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })),
        axisLine: { show: false },
        axisTick: { show: false },
        splitArea: { show: false },
        axisLabel: {
          ...axisLabel,
          ...(dayCount > 62 && {
            interval: (index: number) => dates[index].getDate() === 1,
            formatter: (label: string) => label.split(' ')[1].slice(0, 3),
            align: 'left' as const,
            hideOverlap: true,
          }),
        },
      },
      yAxis: {
        type: 'category',
        data: Array.from({ length: HOURS_PER_DAY }, (_, hour) => clock(hour)),
        inverse: true,
        axisLine: { show: false },
        axisTick: { show: false },
        splitArea: { show: false },
        axisLabel: { ...axisLabel, interval: 5 },
      },
      visualMap: {
        type: 'continuous',
        min: less ? -end : 0,
        max: end,
        orient: 'horizontal',
        left: 'center',
        bottom: 0,
        itemWidth: 10,
        itemHeight: 100,
        padding: 0,
        hoverLink: false,
        calculable: false,
        text: less ? [`${more}\n${formatPower(end)}`, `${less}\n${formatPower(end)}`] : [formatPower(end), '0 kW'],
        textGap: 10,
        textStyle: { ...axisLabel, lineHeight: 14 },
        inRange: { color: less ? [other, ...colorRamp(theme.subtle, color, 2)] : colorRamp(theme.subtle, color, 2) },
      },
      series: [
        {
          // The same series after a day is pressed: ECharts fails on the pointer leaving a cell of a removed one.
          id: 'year',
          name: quantity.label,
          type: 'heatmap',
          progressive: 0,
          data: values.map((value, hour) => [Math.floor(hour / HOURS_PER_DAY), hour % HOURS_PER_DAY, value]),
          emphasis: { itemStyle: { borderColor: theme.textColor, borderWidth: 1 } },
          markLine: {
            silent: true,
            symbol: 'none',
            animation: false,
            label: { show: false },
            lineStyle: { color: theme.textColor, width: 1, type: 'solid' },
            data: openDay != null && openDay < dayCount ? [{ xAxis: openDay }] : [],
          },
        },
      ],
    }
  }, [end, less, more, openDay, quantity, startDate, theme, values])

  const marks: Array<HourValue & { words: string }> = []
  if (extremes && extremes.highest.value > 0) marks.push({ ...extremes.highest, words: more })
  if (extremes && less && extremes.lowest.value < 0) marks.push({ ...extremes.lowest, words: less })
  const describe = ({ hour, value, words }: (typeof marks)[number]) => {
    const date = new Date(startDate)
    date.setHours(hour)
    const day = date.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
    return `${words} peak ${formatPower(Math.abs(value))} · ${day}, ${clock(hour)}`
  }

  return (
    <ChartCard
      title={title}
      description="Days from left to right, hours from top to bottom. Press a day to open it above."
      height={PLOT_HEIGHT}
      actions={
        <ToggleGroup<YearQuantity['id']>
          size="sm"
          aria-label="Quantity of the year"
          value={quantity.id}
          onChange={setChosen}
          options={quantities.map(({ id, label }) => ({ value: id, label }))}
        />
      }
      legend={
        <div className="flex flex-wrap gap-2">
          {marks.map((mark) => (
            <Button
              key={mark.words}
              size="sm"
              variant="outline"
              className="tabular-nums"
              onClick={() => open(Math.floor(mark.hour / HOURS_PER_DAY))}
            >
              {describe(mark)}
            </Button>
          ))}
        </div>
      }
    >
      <div role="img" aria-label={[`${quantity.label} for every hour.`, ...marks.map((mark) => `${describe(mark)}.`)].join(' ')} className="h-full">
        <EChartsBase
          option={option}
          height="100%"
          onEvents={{ click: (params) => open((params as { data: [number, number, number] }).data[0]) }}
        />
      </div>
    </ChartCard>
  )
}

function DurationCard({ title, values, limitKw }: { title: string; values: number[]; limitKw: number | null }) {
  const theme = useChartTheme()
  const curve = useMemo(() => durationCurve(values), [values])
  const words = useMemo(() => describeLimit(values, limitKw), [values, limitKw])

  const option = useMemo<EChartsOption>(() => {
    const highest = curve[0] ?? 0
    const lowest = curve[curve.length - 1] ?? 0
    const fits = (power: number) => limitKw != null && power > 0 && limitKw <= power * MAX_LIMIT_SCALE
    const limits = limitKw == null ? [] : [fits(highest) ? limitKw : null, fits(-lowest) ? -limitKw : null]
    const lines = limits.filter((limit) => limit != null)
    const axisLabel = { color: theme.axisColor, fontSize: 11, fontFamily: theme.monoFont }
    return {
      animation: false,
      tooltip: {
        trigger: 'axis',
        confine: true,
        formatter: (params: unknown) => {
          const [, value] = (params as Array<{ data: [number, number] }>)[0].data
          return `At or above <b>${formatPower(value)}</b><br/>for ${hours(hoursFrom(curve, value))}`
        },
      },
      grid: { top: 28, bottom: 44, left: 52, right: 16 },
      xAxis: {
        type: 'value',
        min: 0,
        max: curve.length,
        name: 'Hours',
        nameLocation: 'middle',
        nameGap: 26,
        nameTextStyle: { color: theme.axisColor },
        splitLine: { show: false },
        axisLabel: { ...axisLabel, hideOverlap: true },
      },
      yAxis: {
        type: 'value',
        name: 'kW',
        nameTextStyle: { color: theme.axisColor },
        splitLine: { lineStyle: { color: theme.gridColor } },
        axisLabel: { ...axisLabel, formatter: (value: number) => formatNumber(value) },
      },
      series: [
        {
          id: 'curve',
          name: 'Grid',
          type: 'line',
          showSymbol: false,
          data: curve.map((value, hour) => [hour, value]),
          lineStyle: { color: theme.flow.grid, width: 2 },
          itemStyle: { color: theme.flow.grid },
          areaStyle: { color: fadeFill(theme.flow.grid, curve, 0.35, 0) },
          markLine: {
            silent: true,
            symbol: 'none',
            animation: false,
            lineStyle: { color: theme.danger, width: 1, type: 'dashed' },
            label: {
              color: theme.softColor,
              formatter: ({ value }) => `${Number(value) < 0 ? 'Export' : 'Import'} limit ${formatPower(Math.abs(Number(value)))}`,
            },
            // Each label stands at the end where the curve is far from its limit.
            data: lines.map((limit) => ({ yAxis: limit, label: { position: limit > 0 ? 'insideEndTop' : 'insideStartTop' } })),
          },
        },
        // A mark line does not stretch its axis: these unseen points do, in round steps.
        { id: 'limits', type: 'line', silent: true, showSymbol: false, lineStyle: { opacity: 0 }, data: lines.map((limit) => [0, limit]) },
      ],
    }
  }, [curve, limitKw, theme])

  return (
    <ChartCard title={title} description={`Grid power, highest hour first; below zero is export. ${words}`} height="fill">
      <div role="img" aria-label={`Hours at each level of grid power. ${words}`} className="h-full">
        <EChartsBase option={option} height="100%" />
      </div>
    </ChartCard>
  )
}
