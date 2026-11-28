import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import type { EChartsOption } from 'echarts'
import { useState, type ReactNode } from 'react'
import { expect, fn, userEvent, within } from 'storybook/test'
import { HeaderStateProvider } from '@/components/layout/header-state'
import { Button, Text, ToggleGroup, ToggleGroupItem } from '@/components/ui'
import { ChartCard } from './chart-card'
import { ComparisonClient, ComparisonClientSkeleton } from './comparison-client'
import { ComparisonKpiTable, type ComparisonKpiRow } from './comparison-kpi-table'
import { EChartsBase } from './echarts-base'
import { EnergyTimeSeriesChart, type EnergyTimeSeriesSeries } from './energy-time-series-chart'
import { EnvironmentCompareClient } from './environment-compare-client'
import { EnvironmentVisualizationClient, VisualizationLoadingSkeleton } from './environment-visualization-client'
import { forecastSeries } from './forecast-series'
import { HourlyDispatchChart } from './hourly-dispatch-chart'
import { yearlyLoadKw, yearlyPriceEurMwh, yearlyPvKw } from './__fixtures__/series'
import {
  ENV_ID,
  PREVIEW_ENV_ID,
  comparisonDispatch,
  comparisonKpis,
  emptyEnvironmentMockApi,
  overviewMockApi,
} from './__fixtures__/visualization'

// ── Time-series fixtures ─────────────────────────────────────────────────────

const MIDSUMMER = 171 * 24 // 21 June
const WEEK = 24 * 7
const MIDSUMMER_DATE = new Date(2021, 5, 21)
const hourLabels = (hours: number) =>
  Array.from({ length: hours }, (_, h) => `${String(h % 24).padStart(2, '0')}:00`)

const week = (series: number[]) => series.slice(MIDSUMMER, MIDSUMMER + WEEK)
const load = week(yearlyLoadKw)
const pv = week(yearlyPvKw)
/** Net grid (+ import, − export) and net battery (+ charging, − discharging) from a simple self-consumption rule. */
const battery = load.map((l, i) => Math.max(-60, Math.min(60, +(pv[i] - l).toFixed(1))))
const grid = load.map((l, i) => +(l - pv[i] + battery[i]).toFixed(1))
const soc = battery.reduce<number[]>((acc, b) => [...acc, Math.max(10, Math.min(95, (acc.at(-1) ?? 50) + b / 5))], [])

const DISPATCH_SERIES: EnergyTimeSeriesSeries[] = [
  { id: 'pv', label: 'PV', unit: 'kW', axis: 'power', color: 'var(--series-pv)', values: pv },
  { id: 'load', label: 'Load', unit: 'kW', axis: 'power', color: 'var(--series-load)', values: load },
  { id: 'grid', label: 'Grid', unit: 'kW', axis: 'power', color: 'var(--series-grid)', values: grid },
  { id: 'battery', label: 'Battery', unit: 'kW', axis: 'power', color: 'var(--series-battery)', values: battery },
  { id: 'soc', label: 'SoC', unit: '%', axis: 'state', color: 'var(--series-soc)', values: soc },
]

const PRICE_SERIES: EnergyTimeSeriesSeries[] = [
  { id: 'price', label: 'Day-ahead price', unit: 'EUR/MWh', axis: 'state', color: 'var(--series-cat-7)', values: week(yearlyPriceEurMwh) },
]

const day = load.slice(0, 24)
const FORECAST_SERIES = forecastSeries({
  actual: day,
  forecast: day.map((v, h) => +(v * (1 + 0.06 * Math.sin(h / 2))).toFixed(1)),
  lower: day.map((v) => +(v * 0.88).toFixed(1)),
  upper: day.map((v) => +(v * 1.12).toFixed(1)),
})

// ── KPI table fixtures ───────────────────────────────────────────────────────

const ALGORITHMS = [
  { id: 'rule_based', label: 'Rule-based' },
  { id: 'milp', label: 'MILP' },
  { id: 'mpc', label: 'Rolling MPC' },
]

const KPI_ROWS: Array<Omit<ComparisonKpiRow, 'values'>> = [
  { key: 'import_kwh', label: 'Grid import', unit: 'kWh', better: 'lower' },
  { key: 'export_kwh', label: 'Grid export', unit: 'kWh', better: 'lower' },
  { key: 'peak_kw', label: 'Peak demand', unit: 'kW', better: 'lower' },
  { key: 'self_suff_pct', label: 'Self-sufficiency', unit: '%', better: 'higher' },
  { key: 'self_cons_pct', label: 'Self-consumption', unit: '%', better: 'higher' },
]

const kpiRows = (mpcDone: boolean): ComparisonKpiRow[] =>
  KPI_ROWS.map((row) => ({
    ...row,
    values: [
      comparisonKpis.ruleBased[row.key as keyof typeof comparisonKpis.ruleBased],
      comparisonKpis.milp[row.key as keyof typeof comparisonKpis.milp],
      mpcDone ? comparisonKpis.mpc[row.key as keyof typeof comparisonKpis.mpc] : null,
    ],
  }))

// ── Building blocks ──────────────────────────────────────────────────────────

function LoadVsPvCard() {
  const [range, setRange] = useState<'day' | 'week'>('day')
  const hours = range === 'day' ? 24 : WEEK
  return (
    <ChartCard
      title="Load vs PV — 21 June"
      description="Eemnes energy community · 480 kWp rooftop PV · 420 households"
      height={300}
      actions={
        <ToggleGroup type="single" size="sm" value={range} onValueChange={(value) => value && setRange(value as 'day' | 'week')} aria-label="Time range">
          <ToggleGroupItem value="day">24h</ToggleGroupItem>
          <ToggleGroupItem value="week">Week</ToggleGroupItem>
        </ToggleGroup>
      }
    >
      <EnergyTimeSeriesChart
        labels={hourLabels(hours)}
        series={DISPATCH_SERIES.slice(0, 2).map((item) => ({ ...item, values: item.values.slice(0, hours) }))}
        samplesPerDay={24}
        startDate={MIDSUMMER_DATE}
        className="h-full min-h-0 flex-1 rounded-token-lg border-0 bg-transparent p-0"
      />
    </ChartCard>
  )
}

/** Monthly energy per flow: categories, not a time series, so it stays on the bare EChartsBase canvas. */
function MonthlyBars() {
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
  const monthly = (series: number[]) =>
    months.map((_, m) => Math.round(series.slice(m * 730, (m + 1) * 730).reduce((a, b) => a + b, 0) / 1000))
  const option: EChartsOption = {
    grid: { top: 12, right: 12, bottom: 24, left: 48 },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: months },
    yAxis: { type: 'value', axisLabel: { formatter: '{value} MWh' } },
    series: [
      { type: 'bar', name: 'Load', data: monthly(yearlyLoadKw) },
      { type: 'bar', name: 'PV', data: monthly(yearlyPvKw) },
    ],
  }
  return <EChartsBase option={option} height={220} />
}

function Section({ title, description, children }: { title: string; description: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <Text as="h2" variant="eyebrow" tone="muted">{title}</Text>
        <Text size="sm" tone="soft" leading="relaxed">{description}</Text>
      </div>
      {children}
    </section>
  )
}

/** Labelled frame: a scaled-down app page or one chart state. */
function Frame({ label, height, children }: { label: string; height?: number; children: ReactNode }) {
  return (
    <div aria-label={label} role="group" className="flex min-w-0 flex-col gap-2">
      <Text variant="eyebrow" size="xs" tone="muted">{label}</Text>
      <div
        className="overflow-auto rounded-lg border border-(--border-default) bg-(--surface-canvas) p-4"
        style={height ? { height } : undefined}
      >
        {children}
      </div>
    </div>
  )
}

const meta: Meta = {
  title: 'Features/Charts & Visualization',
  parameters: { layout: 'fullscreen' },
  decorators: [
    (Story) => (
      <HeaderStateProvider>
        <Story />
      </HeaderStateProvider>
    ),
  ],
}

export default meta
type Story = StoryObj

/** Every chart surface: the one time-series chart, ChartCard states, the canvas base, and the visualization pages. */
export const Overview: Story = {
  parameters: { mockApi: overviewMockApi },
  render: () => (
    <div className="flex flex-col gap-10 p-8">
      <Section
        title="EnergyTimeSeriesChart"
        description="The one time-series chart. Rounded steps, one hover rule with a time badge, legend items that toggle a series and roll to the hovered value; multi-day data pages day by day (Day / Year)."
      >
        <div className="grid gap-6 xl:grid-cols-2">
          <Frame label="Dispatch week · net grid and battery">
            <EnergyTimeSeriesChart
              title="Community dispatch"
              labels={hourLabels(WEEK)}
              series={DISPATCH_SERIES}
              samplesPerDay={24}
              startDate={MIDSUMMER_DATE}
              height={320}
            />
          </Frame>
          <Frame label="State axis with reference lines">
            <EnergyTimeSeriesChart
              title="Battery SoC"
              labels={hourLabels(24)}
              series={DISPATCH_SERIES.slice(4)}
              referenceLines={[
                { axis: 'state', value: 20, label: 'SoC min 20%' },
                { axis: 'state', value: 90, label: 'SoC max 90%' },
              ]}
              height={320}
            />
          </Frame>
          <Frame label="Forecast with P10 / P90 lines">
            <EnergyTimeSeriesChart title="Load forecast" labels={hourLabels(24)} series={FORECAST_SERIES} height={320} />
          </Frame>
          <Frame label="Prices on the state axis">
            <EnergyTimeSeriesChart title="Day-ahead price" labels={hourLabels(WEEK)} series={PRICE_SERIES} samplesPerDay={24} height={320} />
          </Frame>
          <Frame label="No data">
            <EnergyTimeSeriesChart title="Grid exchange" labels={[]} series={[]} height={320} />
          </Frame>
        </div>
      </Section>

      <Section
        title="ChartCard"
        description="The one chart container: title, description, actions and legend; loading, empty and error keep the plot height. In narrow cards the actions drop below the title."
      >
        <div className="grid gap-6 xl:grid-cols-2">
          <LoadVsPvCard />
          <ChartCard title="Load vs PV — 21 June" description="Fetching simulation results…" height={300} loading />
          <ChartCard title="Grid exchange" description="No run has finished for this environment yet" height={300} empty />
          <ChartCard
            title="Grid exchange"
            description="Latest run"
            height={300}
            error="Failed to load simulation results (HTTP 500)."
            onRetry={fn()}
          />
          <Frame label="Narrow card · actions wrap">
            <div className="w-80">
              <ChartCard
                title="Cohort heatmap"
                description="Weekday evenings, last 30 days"
                height={160}
                actions={<Button variant="outline" size="sm">Cohort selected</Button>}
                empty
              />
            </div>
          </Frame>
        </div>
      </Section>

      <Section
        title="EChartsBase"
        description="Canvas wrapper for categorical charts (bars, heatmaps, scatter, Sankey); follows the DS chart theme and resizes with its container."
      >
        <MonthlyBars />
      </Section>

      <Section
        title="KPI comparison table"
        description="Shared by Algorithm comparison and Compare runs: mono figures, best value per KPI in green, missing results as —."
      >
        <div className="grid gap-6 xl:grid-cols-2">
          <Frame label="Three algorithms">
            <ComparisonKpiTable columns={ALGORITHMS} rows={kpiRows(true)} />
          </Frame>
          <Frame label="MPC still running">
            <ComparisonKpiTable columns={ALGORITHMS} rows={kpiRows(false)} />
          </Frame>
        </div>
      </Section>

      <Section
        title="Hourly dispatch charts"
        description="Demand/PV, net grid and SoC band per algorithm; one shared day navigator (Day / All days) drives every panel, and each legend item toggles its series."
      >
        <Frame label="Two weeks · 200 kWh battery">
          <HourlyDispatchChart dispatch={comparisonDispatch} batteryCapacityKwh={200} socMinPct={20} socMaxPct={90} />
        </Frame>
        <Frame label="No dispatch data">
          <HourlyDispatchChart dispatch={{ ...comparisonDispatch, timestamps: [] }} batteryCapacityKwh={200} socMinPct={20} socMaxPct={90} />
        </Frame>
      </Section>

      <Section
        title="Visualization page"
        description="Simulation pickers, Compare toggle, export menu and Plot. A completed run loads its year of hourly samples with the run's own config — simulated year (hour 0 = 1 January), battery capacity and SoC band — and opens on day 1; both charts share one Day / Year view. Before the first run the page draws a monthly preview."
      >
        <div className="flex flex-col gap-6">
          <Frame label="Two simulations · hourly runs" height={820}>
            <EnvironmentVisualizationClient id={String(ENV_ID)} />
          </Frame>
          <Frame label="Single simulation · year view" height={560}>
            <EnvironmentVisualizationClient id={String(ENV_ID)} />
          </Frame>
          <Frame label="Before the first run · monthly preview" height={560}>
            <EnvironmentVisualizationClient id={String(PREVIEW_ENV_ID)} />
          </Frame>
        </div>
      </Section>

      <Section
        title="Compare runs page"
        description="Selectable run cards (max three) drive the KPI table and the monthly bar charts; colours carry through."
      >
        <Frame label="Three runs selected">
          <EnvironmentCompareClient envId={ENV_ID} />
        </Frame>
      </Section>

      <Section
        title="Algorithm comparison page"
        description="Rule-based vs MILP vs rolling MPC on a building's measured profiles: run form, profile uploads, KPI table and day-by-day dispatch."
      >
        <Frame label="Completed comparison">
          <ComparisonClient environmentId={ENV_ID} />
        </Frame>
      </Section>

      <Section title="Loading" description="Route-level skeletons, also rendered by the clients while data loads.">
        <div className="grid gap-6 xl:grid-cols-2">
          <Frame label="Visualization" height={480}>
            <VisualizationLoadingSkeleton />
          </Frame>
          <Frame label="Algorithm comparison" height={480}>
            <ComparisonClientSkeleton />
          </Frame>
        </div>
      </Section>
    </div>
  ),
  play: async ({ canvasElement, step }) => {
    const canvas = within(canvasElement)

    await step('Time-series legend toggles a series and pages days', async () => {
      const dispatch = within(canvas.getByRole('group', { name: 'Dispatch week · net grid and battery' }))
      const pvToggle = dispatch.getByRole('button', { name: 'Toggle PV visibility' })
      await userEvent.click(pvToggle)
      await expect(pvToggle).toHaveAttribute('aria-pressed', 'false')
      await userEvent.click(pvToggle)
      await expect(pvToggle).toHaveAttribute('aria-pressed', 'true')
      await userEvent.click(dispatch.getByRole('button', { name: 'Next day' }))
      await expect(dispatch.getByRole('button', { name: 'Previous day' })).toBeEnabled()
    })

    await step('Compare runs: pick three runs; the KPI table appears', async () => {
      const compare = within(canvas.getByRole('group', { name: 'Three runs selected' }))
      await userEvent.click(await compare.findByTestId('run-toggle-103'))
      await userEvent.click(compare.getByTestId('run-toggle-102'))
      await userEvent.click(compare.getByTestId('run-toggle-101'))
      await expect(await compare.findByTestId('kpi-table')).toBeInTheDocument()
    })

    await step('Visualization: hourly runs open on 1 January of the simulated year and page day by day', async () => {
      const hourly = within(canvas.getByRole('group', { name: 'Two simulations · hourly runs' }))
      await expect((await hourly.findAllByRole('button', { name: /Choose day, Wed, 01 Jan 2025/ })).length).toBe(2)
      await expect(hourly.getAllByText(/Hourly dispatch · 2025 · 200 kWh battery/)).toHaveLength(1)
      await userEvent.click(hourly.getAllByRole('button', { name: 'Next day' })[0])
      // One shared day: both charts move together.
      await expect(hourly.getAllByRole('button', { name: /Choose day, Thu, 02 Jan 2025/ })).toHaveLength(2)
    })

    await step('Visualization: turn comparison off and switch to the year view', async () => {
      const single = within(canvas.getByRole('group', { name: 'Single simulation · year view' }))
      await userEvent.click(await single.findByRole('button', { name: 'Compare' }))
      await expect(single.getByRole('button', { name: 'Compare' })).toHaveAttribute('aria-pressed', 'false')
      await userEvent.click(single.getByRole('radio', { name: 'Year' }))
      await expect(single.queryByRole('button', { name: 'Next day' })).not.toBeInTheDocument()
    })

    await step('Visualization: without a run the page shows the monthly preview (no day navigator)', async () => {
      const preview = within(canvas.getByRole('group', { name: 'Before the first run · monthly preview' }))
      await expect((await preview.findAllByText('Monthly preview — run Plot for hourly results')).length).toBe(2)
      await expect(preview.queryByRole('button', { name: 'Next day' })).not.toBeInTheDocument()
    })
  },
}

/** Full-screen visualization page with the export menu open (an overlay cannot share the Overview). */
export const ExportMenu: Story = {
  parameters: { mockApi: overviewMockApi },
  render: () => (
    <div className="h-screen">
      <EnvironmentVisualizationClient id={String(ENV_ID)} />
    </div>
  ),
  play: async ({ canvasElement }) => {
    await userEvent.click(await within(canvasElement).findByRole('button', { name: /Export/ }))
    await expect(await within(document.body).findByRole('menuitem', { name: 'Download PDF' })).toBeInTheDocument()
  },
}

/** A fresh environment (no simulations, runs or buildings): every page's empty state. Needs its own API fixtures. */
export const EmptyEnvironment: Story = {
  parameters: { mockApi: emptyEnvironmentMockApi },
  render: () => (
    <div className="flex flex-col gap-6 p-8">
      <Frame label="Visualization page" height={420}>
        <EnvironmentVisualizationClient id={String(ENV_ID)} />
      </Frame>
      <Frame label="Compare runs page">
        <EnvironmentCompareClient envId={ENV_ID} />
      </Frame>
      <Frame label="Algorithm comparison page">
        <ComparisonClient environmentId={ENV_ID} />
      </Frame>
    </div>
  ),
}
