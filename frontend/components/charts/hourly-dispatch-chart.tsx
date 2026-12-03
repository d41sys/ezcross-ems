'use client'

import { useMemo, useState } from 'react'
import {
  DayNavigator,
  EnergyTimeSeriesChart,
  formatDayTitle,
  type EnergyTimeSeriesReferenceLine,
  type EnergyTimeSeriesSeries,
} from '@/components/charts/energy-time-series-chart'
import type { EnergyTimeSeriesView } from '@/components/charts/energy-time-series-link'
import type { ComparisonDispatch } from '@/lib/api'

interface HourlyDispatchChartProps {
  dispatch: ComparisonDispatch
  /** Battery capacity of the run; dispatch `soc` is stored in kWh. */
  batteryCapacityKwh: number
  socMinPct: number
  socMaxPct: number
}

const HOURS_PER_DAY = 24

function formatTick(timestamp: string): string {
  const date = new Date(timestamp)
  const wd = date.toLocaleDateString('en-US', { weekday: 'short' })
  const hh = String(date.getHours()).padStart(2, '0')
  return `${wd} ${hh}:00`
}

/** Dispatch SoC is energy in kWh (all three algorithms); plot it as % of the battery capacity. */
function socPercent(valuesKwh: number[], capacityKwh: number): number[] {
  if (!(capacityKwh > 0)) return valuesKwh.map(() => Number.NaN)
  return valuesKwh.map((kwh) => (Number.isFinite(kwh) ? +((kwh / capacityKwh) * 100).toFixed(1) : kwh))
}

interface PanelConfig {
  title: string
  series: EnergyTimeSeriesSeries[]
  referenceLines?: EnergyTimeSeriesReferenceLine[]
}

export function HourlyDispatchChart({
  dispatch,
  batteryCapacityKwh,
  socMinPct,
  socMaxPct,
}: HourlyDispatchChartProps) {
  // One navigator drives all four panels so they always compare the same day.
  const [day, setDay] = useState(0)
  const [view, setView] = useState<EnergyTimeSeriesView>('day')
  const timestamps = useMemo(() => dispatch.timestamps ?? [], [dispatch.timestamps])
  const dayCount = Math.ceil(timestamps.length / HOURS_PER_DAY)
  const startDate = useMemo(() => {
    const first = timestamps[0] ? new Date(timestamps[0]) : null
    return first && !Number.isNaN(first.getTime()) ? new Date(first.getFullYear(), first.getMonth(), first.getDate()) : undefined
  }, [timestamps])

  const valuesOf = (arr: number[] | undefined) => arr ?? []
  const netOf = (imports: number[] | undefined, exports: number[] | undefined) =>
    (imports ?? []).map((value, index) => value - (exports?.[index] ?? 0))
  const labels = useMemo(() => timestamps.map(formatTick), [timestamps])

  const panels: PanelConfig[] = useMemo(
    () => [
      {
        title: 'Demand and PV',
        series: [
          {
            id: 'demand',
            label: 'Demand',
            unit: 'kW',
            axis: 'power',
            values: valuesOf(dispatch.rule_based?.demand),
            color: 'var(--series-load)',
          },
          {
            id: 'pv',
            label: 'PV',
            unit: 'kW',
            axis: 'power',
            values: valuesOf(dispatch.rule_based?.pv),
            color: 'var(--series-pv)',
          },
        ],
      },
      {
        // Net grid power per algorithm: + import, − export.
        title: 'Grid',
        series: [
          {
            id: 'rule-based',
            label: 'Rule-based',
            unit: 'kW',
            axis: 'power',
            values: netOf(dispatch.rule_based?.grid_import, dispatch.rule_based?.grid_export),
            color: 'var(--series-cat-1)',
            fillOpacity: 0,
          },
          {
            id: 'milp',
            label: 'MILP',
            unit: 'kW',
            axis: 'power',
            values: netOf(dispatch.milp?.grid_import, dispatch.milp?.grid_export),
            color: 'var(--series-cat-2)',
            dashed: true,
            fillOpacity: 0,
          },
          {
            id: 'mpc',
            label: 'MPC',
            unit: 'kW',
            axis: 'power',
            values: netOf(dispatch.mpc?.grid_import, dispatch.mpc?.grid_export),
            color: 'var(--series-cat-3)',
            fillOpacity: 0,
          },
        ],
      },
      {
        title: 'Battery SoC',
        series: [
          {
            id: 'rule-based',
            label: 'Rule-based',
            unit: '%',
            axis: 'state',
            values: socPercent(valuesOf(dispatch.rule_based?.soc), batteryCapacityKwh),
            color: 'var(--series-cat-1)',
            fillOpacity: 0,
          },
          {
            id: 'milp',
            label: 'MILP',
            unit: '%',
            axis: 'state',
            values: socPercent(valuesOf(dispatch.milp?.soc), batteryCapacityKwh),
            color: 'var(--series-cat-2)',
            dashed: true,
            fillOpacity: 0,
          },
          {
            id: 'mpc',
            label: 'MPC',
            unit: '%',
            axis: 'state',
            values: socPercent(valuesOf(dispatch.mpc?.soc), batteryCapacityKwh),
            color: 'var(--series-cat-3)',
            fillOpacity: 0,
          },
        ],
        referenceLines: [
          { axis: 'state', value: socMinPct, label: `SoC min ${socMinPct}%` },
          { axis: 'state', value: socMaxPct, label: `SoC max ${socMaxPct}%` },
        ],
      },
    ],
    [dispatch, batteryCapacityKwh, socMinPct, socMaxPct],
  )

  return (
    <div className="grid gap-4">
      {dayCount > 1 ? (
        <div className="flex justify-end">
          <DayNavigator
            day={day}
            dayCount={dayCount}
            onDayChange={setDay}
            view={view}
            onViewChange={setView}
            dayTitle={formatDayTitle(day, startDate, labels[day * HOURS_PER_DAY])}
            startDate={startDate}
          />
        </div>
      ) : null}
      {panels.map((panel) => (
        <EnergyTimeSeriesChart
          key={panel.title}
          title={panel.title}
          labels={labels}
          series={panel.series}
          height={208}
          referenceLines={panel.referenceLines}
          samplesPerDay={HOURS_PER_DAY}
          startDate={startDate}
          day={day}
          onDayChange={setDay}
          view={view}
          onViewChange={setView}
          showDayControls={false}
        />
      ))}
    </div>
  )
}
