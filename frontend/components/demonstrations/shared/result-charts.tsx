'use client'

/**
 * Optimization results — energy flow and demand intensity cards.
 *
 * Both are built from the run's own data (no illustrative fallback), draw with the
 * resolved DS chart palette so light and dark follow the tokens, and fill their grid
 * row (`height="fill"` with a shared minimum) so the pair always lines up:
 *   - EnergyFlowCard: three-column Sankey — supply (grid import, solar PV,
 *     battery discharge) → substation → use (building demand, battery charge,
 *     grid export), labelled with energy totals, a carrier legend and the PV share.
 *   - DemandIntensityCard: day × hour heatmap of the run's demand (net load when the run has no gross demand) on the
 *     sequential DS ramp, with hour labels on top, a low→high scale and the peak slot called out.
 */

import { useMemo } from 'react'
import type { EChartsOption } from 'echarts'

import { ChartCard, Text, type LegendItem } from '@/components/ui'
import { EChartsBase } from '@/components/charts/echarts-base'
import { sequentialRamp, useChartTheme, withAlpha, type ChartTheme } from '@/hooks/use-chart-theme'
import { formatEnergy, formatNumber, formatPercent, formatPower } from '@/lib/formatters'
import type { ExperimentResults } from '@/lib/api/experiments'

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)

/** Both cards fill their grid row and share this minimum, so side by side they always match. */
const CARD_CLASS = 'min-h-100'

/** Eyebrow + mono value + muted note, right-aligned in the card header. */
function HeaderFigure({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <div className="flex flex-col items-end gap-0.5">
      <Text variant="eyebrow" className="text-eyebrow-sm">
        {label}
      </Text>
      <Text mono size="xs" weight="semibold" tone="default" className="whitespace-nowrap">
        {value}
      </Text>
      <Text mono size="2xs" tone="muted" className="whitespace-nowrap">
        {note}
      </Text>
    </div>
  )
}

/* ── Energy flow ─────────────────────────────────────────────────────────── */

type FlowNodeId = 'grid' | 'pv' | 'discharge' | 'substation' | 'demand' | 'charge' | 'export'

interface FlowNodeMeta {
  label: string
  /** CSS token for the legend swatch. */
  token: string
  /** Resolved canvas colour. */
  color: (t: ChartTheme) => string
  column: 0 | 1 | 2
}

const FLOW_NODES: Record<FlowNodeId, FlowNodeMeta> = {
  grid: { label: 'Grid import', token: '--node-grid', color: (t) => t.node.grid, column: 0 },
  pv: { label: 'Solar PV', token: '--node-pv', color: (t) => t.node.pv, column: 0 },
  discharge: { label: 'Battery discharge', token: '--node-bess', color: (t) => t.node.bess, column: 0 },
  substation: { label: 'Substation', token: '--interactive-primary-bg', color: (t) => t.accent, column: 1 },
  demand: { label: 'Building demand', token: '--node-elec-demand', color: (t) => t.node.elecDemand, column: 2 },
  charge: { label: 'Battery charge', token: '--node-bess', color: (t) => t.node.bess, column: 2 },
  export: { label: 'Grid export', token: '--node-grid', color: (t) => t.node.grid, column: 2 },
}

export interface EnergyFlow {
  /** kWh per node that carries energy this run. */
  totals: Partial<Record<FlowNodeId, number>>
  edges: { source: FlowNodeId; target: FlowNodeId; value: number }[]
}

/** Supply → substation → use, from the run's energy totals. Null when the run reports no supply. */
function buildEnergyFlow(results: ExperimentResults | null): EnergyFlow | null {
  const m = results?.metrics ?? {}
  const grid = Math.max(num(m.grid_import_kwh) ?? 0, 0)
  const pv = Math.max(num(m.pv_generation_kwh) ?? 0, 0)
  const discharge = Math.max(num(m.bess_discharge_kwh) ?? 0, 0)
  const charge = Math.max(num(m.bess_charge_kwh) ?? 0, 0)
  const exported = Math.max(num(m.grid_export_kwh) ?? 0, 0)
  const supply = grid + pv + discharge
  if (supply <= 0) return null

  const demand = Math.max(supply - charge - exported, 0)
  const totals: EnergyFlow['totals'] = {}
  const edges: EnergyFlow['edges'] = []
  const add = (id: FlowNodeId, value: number, dir: 'in' | 'out') => {
    if (value <= 0) return
    totals[id] = value
    edges.push(dir === 'in' ? { source: id, target: 'substation', value } : { source: 'substation', target: id, value })
  }
  add('grid', grid, 'in')
  add('pv', pv, 'in')
  add('discharge', discharge, 'in')
  totals.substation = supply
  add('demand', demand, 'out')
  add('charge', charge, 'out')
  add('export', exported, 'out')
  return { totals, edges }
}

/** Legend by carrier: import/export share the grid colour, charge/discharge the battery colour. */
const FLOW_CARRIERS: { label: string; token: string; nodes: FlowNodeId[] }[] = [
  { label: 'Grid', token: '--node-grid', nodes: ['grid', 'export'] },
  { label: 'Solar PV', token: '--node-pv', nodes: ['pv'] },
  { label: 'Battery', token: '--node-bess', nodes: ['discharge', 'charge'] },
  { label: 'Building demand', token: '--node-elec-demand', nodes: ['demand'] },
]

export function EnergyFlowCard({ results }: { results: ExperimentResults | null }) {
  const theme = useChartTheme()
  const flow = useMemo(() => buildEnergyFlow(results), [results])

  const option = useMemo<EChartsOption | null>(() => {
    if (!flow) return null
    const ids = Object.keys(flow.totals) as FlowNodeId[]
    return {
      animationDuration: 500,
      tooltip: {
        trigger: 'item',
        confine: true,
        formatter: (params: unknown) => {
          const p = params as { dataType: string; value: number; data: { source?: FlowNodeId; target?: FlowNodeId; id?: FlowNodeId } }
          if (p.dataType === 'edge' && p.data.source && p.data.target) {
            return `${FLOW_NODES[p.data.source].label} → ${FLOW_NODES[p.data.target].label}<br/><b>${formatEnergy(p.value)}</b>`
          }
          const id = p.data.id as FlowNodeId
          return `${FLOW_NODES[id].label}<br/><b>${formatEnergy(flow.totals[id])}</b>`
        },
      },
      series: [
        {
          type: 'sankey',
          left: 132,
          right: 148,
          top: 40,
          bottom: 16,
          nodeWidth: 12,
          nodeGap: 20,
          draggable: false,
          layoutIterations: 0,
          emphasis: { focus: 'adjacency' },
          data: ids.map((id) => {
            const meta = FLOW_NODES[id]
            return {
              id,
              name: id,
              depth: meta.column,
              value: flow.totals[id],
              itemStyle: { color: meta.color(theme), borderWidth: 0, borderRadius: 2 },
              label: { position: meta.column === 0 ? 'left' : meta.column === 2 ? 'right' : 'top' },
            }
          }),
          links: flow.edges.map((e) => ({ ...e, lineStyle: { color: withAlpha(FLOW_NODES[e.source === 'substation' ? e.target : e.source].color(theme), 0.5) } })),
          lineStyle: { curveness: 0.5 },
          label: {
            distance: 8,
            formatter: (params: unknown) => {
              const p = params as { data: { id: FlowNodeId } }
              return `{name|${FLOW_NODES[p.data.id].label}}\n{value|${formatEnergy(flow.totals[p.data.id])}}`
            },
            rich: {
              name: { color: theme.textColor, fontSize: 12, fontWeight: 500, lineHeight: 16 },
              value: { color: theme.axisColor, fontSize: 11, fontFamily: theme.monoFont, lineHeight: 15 },
            },
          },
        },
      ],
    }
  }, [flow, theme])

  const legend: LegendItem[] = flow
    ? FLOW_CARRIERS.filter((c) => c.nodes.some((id) => flow.totals[id] != null)).map((c) => ({
        label: c.label,
        color: c.token,
        shape: 'square' as const,
      }))
    : []
  const supply = flow?.totals.substation ?? 0

  return (
    <ChartCard
      title="Energy flow"
      description="Where the run's energy came from and where it went"
      height="fill"
      className={CARD_CLASS}
      legend={legend}
      empty={flow ? false : 'This run reported no grid or PV energy totals'}
      actions={
        flow ? (
          <HeaderFigure
            label="PV share"
            value={formatPercent(((flow.totals.pv ?? 0) / supply) * 100)}
            note={`of ${formatEnergy(supply)} supplied`}
          />
        ) : undefined
      }
    >
      {option && (
        <div role="img" aria-label="Energy flow from supply through the substation to demand" className="h-full">
          <EChartsBase option={option} height="100%" />
        </div>
      )}
    </ChartCard>
  )
}

/* ── Demand intensity ────────────────────────────────────────────────────── */

type Row = Record<string, number | string>

export interface DemandMatrix {
  /** Row labels, one per day of the horizon. */
  days: string[]
  /** days × 24 mean demand (kW); null where the run has no sample. */
  values: (number | null)[][]
  peak: { day: number; hour: number; value: number }
  mean: number
}

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

/** Parse a row time: full timestamps keep their date, "HH:MM" rolls over to the next day when the hour drops. */
function rowSlot(t: unknown): { date: Date | null; hour: number } | null {
  if (typeof t !== 'string') return null
  if (/^\d{1,2}:\d{2}/.test(t)) return { date: null, hour: Number.parseInt(t, 10) }
  const d = new Date(t)
  return Number.isNaN(d.getTime()) ? null : { date: d, hour: d.getHours() }
}

/** Day × hour matrix of mean demand from the run's time series (up to 7 days). */
function buildDemandMatrix(chart: Row[]): DemandMatrix | null {
  const sums: number[][] = []
  const counts: number[][] = []
  const days: string[] = []
  let day = -1
  let lastHour = Infinity
  let lastKey = ''
  for (const r of chart) {
    const slot = rowSlot(r.t ?? r.timestamp)
    const v = num(r.demand) ?? num(r.netLoad) ?? num(r.gridImport) ?? num(r.substationImport)
    if (!slot || v == null) continue
    const key = slot.date ? slot.date.toDateString() : ''
    const newDay = slot.date ? key !== lastKey : slot.hour < lastHour
    if (newDay || day < 0) {
      if (days.length === 7) break
      day += 1
      days.push(slot.date ? `${WEEKDAYS[slot.date.getDay()]} ${slot.date.getDate()}` : `Day ${day + 1}`)
      sums.push(Array<number>(24).fill(0))
      counts.push(Array<number>(24).fill(0))
    }
    lastHour = slot.hour
    lastKey = key
    sums[day][slot.hour] += v
    counts[day][slot.hour] += 1
  }
  if (days.length === 0) return null

  const values = sums.map((row, d) => row.map((s, h) => (counts[d][h] > 0 ? s / counts[d][h] : null)))
  let peak = { day: 0, hour: 0, value: -Infinity }
  let total = 0
  let n = 0
  values.forEach((row, d) =>
    row.forEach((v, h) => {
      if (v == null) return
      total += v
      n += 1
      if (v > peak.value) peak = { day: d, hour: h, value: v }
    }),
  )
  return n === 0 ? null : { days, values, peak, mean: total / n }
}

/** A single day reads as one bold strip, a week as compact rows. */
const demandRowHeight = (days: number) => (days === 1 ? 88 : days <= 3 ? 48 : 30)

const hourLabel = (h: number) => `${String(h).padStart(2, '0')}:00`

export function DemandIntensityCard({ results }: { results: ExperimentResults | null }) {
  const theme = useChartTheme()
  const matrix = useMemo(() => buildDemandMatrix((results?.chartData ?? []) as Row[]), [results])

  const option = useMemo<EChartsOption | null>(() => {
    if (!matrix) return null
    const data: [number, number, number | '-'][] = []
    matrix.values.forEach((row, d) => row.forEach((v, h) => data.push([h, d, v == null ? '-' : Math.round(v * 10) / 10])))
    const finite = matrix.values.flat().filter((v): v is number => v != null)
    const min = Math.min(...finite)
    const max = Math.max(...finite)
    const days = matrix.days.length
    const rowHeight = demandRowHeight(days)
    const axisLabel = { color: theme.axisColor, fontSize: 11, fontFamily: theme.monoFont }
    return {
      animationDuration: 400,
      tooltip: {
        position: 'top',
        confine: true,
        formatter: (params: unknown) => {
          const [h, d, v] = (params as { data: [number, number, number | '-'] }).data
          return `${matrix.days[d]} · ${hourLabel(h)}–${hourLabel((h + 1) % 24)}<br/><b>${v === '-' ? 'No data' : formatPower(v)}</b>`
        },
      },
      // Rows keep a fixed height and sit centred; hour labels ride on top so the scale below never collides.
      grid: { top: 'middle', height: days * rowHeight, left: 56, right: 8 },
      xAxis: {
        type: 'category',
        position: 'top',
        data: Array.from({ length: 24 }, (_, h) => hourLabel(h)),
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { ...axisLabel, interval: 2, hideOverlap: true },
        splitArea: { show: false },
      },
      yAxis: {
        type: 'category',
        data: matrix.days,
        inverse: true,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel,
      },
      visualMap: {
        type: 'continuous',
        min,
        max,
        orient: 'horizontal',
        left: 'center',
        bottom: 0,
        itemWidth: 10,
        itemHeight: 100,
        calculable: false,
        text: [formatPower(max), formatPower(min)],
        textGap: 10,
        textStyle: axisLabel,
        inRange: { color: sequentialRamp(theme, 6) },
      },
      series: [
        {
          name: 'Demand',
          type: 'heatmap',
          data,
          itemStyle: { borderColor: theme.surface, borderWidth: 2, borderRadius: 3 },
          emphasis: { itemStyle: { borderColor: theme.textColor, borderWidth: 1 } },
        },
      ],
    }
  }, [matrix, theme])

  const dayCount = matrix?.days.length ?? 0
  // Room for the hour labels above the rows and the colour scale under them.
  const plotHeight = dayCount * demandRowHeight(dayCount) + 72

  return (
    <ChartCard
      title="Demand intensity"
      description={`Mean demand per hour of day${dayCount > 0 ? ` · ${dayCount} day${dayCount === 1 ? '' : 's'}` : ''}`}
      height="fill"
      className={CARD_CLASS}
      empty={matrix ? false : 'This run has no demand time series'}
      actions={
        matrix ? (
          <HeaderFigure
            label="Peak"
            value={`${matrix.days[matrix.peak.day]} ${hourLabel(matrix.peak.hour)} · ${formatPower(matrix.peak.value)}`}
            note={`mean ${formatNumber(matrix.mean, 1)} kW`}
          />
        ) : undefined
      }
    >
      {option && (
        <div role="img" aria-label="Demand intensity by day and hour" className="h-full" style={{ minHeight: plotHeight }}>
          <EChartsBase option={option} height="100%" />
        </div>
      )}
    </ChartCard>
  )
}
