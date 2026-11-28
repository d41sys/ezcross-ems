'use client'

import { useMemo } from 'react'
import {
  EnergyTimeSeriesChart,
  type EnergyTimeSeriesSeries,
} from '@/components/charts/energy-time-series-chart'

export interface DispatchPoint {
  t: string
  demand: number
  pv: number
  gridImport: number
  battery: number
}

interface DispatchChartProps {
  data: DispatchPoint[]
  height?: number
}

// 24h dispatch profile using shared EnergyTimeSeriesChart (static EChartsBase import for Turbopack).
export function DispatchChart({ data, height = 260 }: DispatchChartProps) {
  const hours = useMemo(() => data.map((d) => d.t), [data])

  const series = useMemo<EnergyTimeSeriesSeries[]>(() => {
    return [
      {
        id: 'load',
        label: 'Demand',
        unit: 'kW',
        axis: 'power',
        color: 'var(--series-load)',
        values: data.map((d) => d.demand),
      },
      {
        id: 'pv',
        label: 'PV',
        unit: 'kW',
        axis: 'power',
        color: 'var(--series-pv)',
        values: data.map((d) => d.pv),
      },
      {
        // These points carry grid import only (no export), so this is not a net grid line.
        id: 'grid-import',
        label: 'Grid import',
        unit: 'kW',
        axis: 'power',
        color: 'var(--series-grid)',
        values: data.map((d) => d.gridImport),
      },
      {
        // `battery` is + discharging; plot net battery power as + charging, − discharging like every other chart.
        id: 'battery',
        label: 'Battery',
        unit: 'kW',
        axis: 'power',
        color: 'var(--series-battery)',
        values: data.map((d) => -d.battery),
      },
    ]
  }, [data])

  return (
    <EnergyTimeSeriesChart
      labels={hours}
      series={series}
      height={height}
      className="rounded-token-lg border-0 bg-transparent p-0"
    />
  )
}
