import type { ReactNode } from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, userEvent, waitFor, within } from 'storybook/test'
import { MOCK_PENDING } from '../../.storybook/harness'
import { Text } from '@/components/ui'
import { resolveChartTheme } from '@/hooks/use-chart-theme'
import type { ExperimentResults } from '@/lib/api/experiments'
import { LiveOverlayChart } from './charts'
import { CompareView } from './screens/CompareView'
import { ExperimentsList } from './screens/ExperimentsList'
import { ResultsPage } from './screens/ResultsPage'
import { SetupPage } from './screens/SetupPage'
import { LocatorMap } from './shared/LocatorMap'
import { DemandIntensityCard, EnergyFlowCard } from './shared/result-charts'
import { InlineHelp } from './shared/ui'
import {
  demonstrationsMockApi,
  dispatchRows,
  experimentFixture,
  experimentRows,
  experimentsApi,
  fallbackRow,
  seedDemonstrationsStore,
} from './__fixtures__/demonstrations'

const TOKEN = 'storybook-token'

/* ── API ───────────────────────────────────────────────────────────────────
 * One mock serves every story. On the Overview, sections that need a
 * different experiments response pass a suffixed token (`…-pending`,
 * `…-error`, `…-empty`), so every state renders side by side. The mock also
 * returns forecasting runs: the list must never show them. */

function experimentsByToken(url: string, init?: RequestInit) {
  const auth = (init?.headers as Record<string, string> | undefined)?.Authorization ?? ''
  if (auth.endsWith('-pending')) return MOCK_PENDING
  if (auth.endsWith('-error')) return { status: 500, body: { detail: 'Worker offline' } }
  if (auth.endsWith('-empty')) return experimentsApi(experimentRows.filter((r) => r.service === 'forecasting'))(url)
  return experimentsApi()(url)
}

const mockApi = { ...demonstrationsMockApi(), '/api/v1/experiments': experimentsByToken }

function route(pathname: string, extra: Record<string, unknown> = {}) {
  return { appDirectory: true, navigation: { pathname, ...extra } }
}

function runRoute(runId: string) {
  return route(`/optimization/run/${runId}`, { segments: [['runId', runId]] })
}

const meta: Meta = {
  title: 'Features/Optimization Runs',
  parameters: { layout: 'fullscreen', mockApi, nextjs: route('/optimization') },
  beforeEach: seedDemonstrationsStore(),
}

export default meta
type Story = StoryObj

/* ── Page chrome ──────────────────────────────────────────────────────────── */

function Section({ index, title, description, children }: { index: number; title: string; description: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <Text variant="eyebrow">Section {index}</Text>
        <Text as="h2" variant="title" leading="snug">
          {title}
        </Text>
        <Text size="sm" tone="soft" leading="relaxed">
          {description}
        </Text>
      </div>
      {children}
    </section>
  )
}

function Frame({ label, children, padded = true }: { label: string; children: ReactNode; padded?: boolean }) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <Text size="xs" weight="medium" tone="muted">
        {label}
      </Text>
      <div className={padded ? 'rounded-lg border border-(--border-default) bg-(--surface-bg) p-5' : 'overflow-hidden rounded-lg border border-(--border-default) bg-(--page-bg)'}>
        {children}
      </div>
    </div>
  )
}

function Page({ children }: { children: ReactNode }) {
  return <div className="mx-auto flex max-w-7xl flex-col gap-12 p-6 lg:p-10">{children}</div>
}

/* ── Fixtures for the chart gallery ───────────────────────────────────────── */

const week = dispatchRows(168)
const { series } = resolveChartTheme()
const completedResults = experimentFixture(1041).results as ExperimentResults
/** A single 15-min day with no storage — the shape the real MetaLearn runs write. */
const quarterHourDay: ExperimentResults = {
  metrics: { grid_import_kwh: 97.8, pv_generation_kwh: 2.5, grid_export_kwh: 0 },
  chartData: Array.from({ length: 96 }, (_, i) => ({
    t: `${String(Math.floor(i / 4)).padStart(2, '0')}:${String((i % 4) * 15).padStart(2, '0')}`,
    netLoad: Math.round((8 + 6 * Math.sin(((i / 4 - 6) / 24) * 2 * Math.PI) + (i >= 68 && i <= 80 ? 4 : 0)) * 10) / 10,
  })),
  rawOutput: '',
}
const noData: ExperimentResults = { metrics: {}, chartData: [], rawOutput: '' }

/* ── Overview ─────────────────────────────────────────────────────────────── */

/**
 * Every optimization surface on one page: the runs overview, the new-run setup,
 * the results screen and its charts, the locator map and the shared bits.
 * Compare and per-screen states are the stories below.
 */
export const Overview: Story = {
  parameters: { nextjs: runRoute('1041') },
  render: () => (
    <Page>
      <div className="flex flex-col gap-1">
        <Text variant="eyebrow">Feature overview</Text>
        <Text as="h1" variant="display">
          Optimization
        </Text>
        <Text size="sm" tone="soft" leading="relaxed">
          Run the optimisation showcase on a workspace environment, review the results and compare runs.
        </Text>
      </div>

      <Section index={1} title="Runs overview" description="KPI row and the runs table, five rows per page. Forecasting runs returned by the API are never listed. Selection and paging are in the List stories.">
        <Frame label="Default — 7 optimisation runs (2 forecasting runs filtered out)" padded={false}>
          <ExperimentsList token={TOKEN} />
        </Frame>
        <div className="grid gap-6">
          <Frame label="Empty — only forecasting runs in the workspace" padded={false}>
            <ExperimentsList token={`${TOKEN}-empty`} />
          </Frame>
          <Frame label="Loading" padded={false}>
            <ExperimentsList token={`${TOKEN}-pending`} />
          </Frame>
          <Frame label="API error" padded={false}>
            <ExperimentsList token={`${TOKEN}-error`} />
          </Frame>
        </div>
      </Section>

      <Section index={2} title="New run" description="Environment picker under the title; structure card (environment → buildings → assets); gray configuration panel with the node's summary and editable configuration; run card with an empty expected impact until a run finishes. Assets, buildings, the solver, the in-place run and Edit & Rerun are the Setup stories.">
        <Frame label="Environment selected" padded={false}>
          <SetupPage token={TOKEN} />
        </Frame>
      </Section>

      <Section index={3} title="Run results" description="Completed run: KPIs, dispatch charts, energy flow, demand intensity and the run details with the execution log. Other run states are the Results stories.">
        <Frame label="Completed — EXP-1041" padded={false}>
          <ResultsPage token={TOKEN} />
        </Frame>
      </Section>

      <Section index={4} title="Energy flow and demand intensity" description="Built from the run's own totals and time series — a week of hourly data, a single 15-minute day, and a run that reported neither.">
        <div className="grid gap-6 xl:grid-cols-2">
          <EnergyFlowCard results={completedResults} />
          <DemandIntensityCard results={completedResults} />
          <EnergyFlowCard results={quarterHourDay} />
          <DemandIntensityCard results={quarterHourDay} />
          <EnergyFlowCard results={noData} />
          <DemandIntensityCard results={noData} />
        </div>
      </Section>

      <Section index={5} title="Locator map" description="Inline NL/BE/SE locator with the selected site pinned (world atlas from /public/experiments).">
        <div className="grid gap-6 md:grid-cols-3">
          {([
            ['Netherlands — Innova', 'innova'],
            ['Sweden — Befo', 'befo'],
            ['Sweden — Bengtsfors', 'bengt'],
          ] as const).map(([label, site]) => (
            <Frame key={site} label={label} padded={false}>
              <LocatorMap active={site} />
            </Frame>
          ))}
        </div>
      </Section>

      <Section index={6} title="Compare pieces" description="Load-profile overlay (compare screen), inline help (setup).">
        <div className="grid gap-6 lg:grid-cols-2">
          <Frame label="Live overlay — two runs">
            <LiveOverlayChart
              lines={[
                { name: 'MILP · EXP-1041', values: week.map((r) => r.substationImport), color: series[0] },
                { name: 'Rule-based · EXP-1042', values: dispatchRows(168, 0.82).map((r) => r.substationImport), color: series[1] },
              ]}
            />
          </Frame>
          <Frame label="Inline help">
            <div className="flex items-center gap-1.5">
              <Text size="xs">MIP gap</Text>
              <InlineHelp text="How close to the proven optimum before stopping. Smaller = more exact, slower." />
            </div>
          </Frame>
        </div>
      </Section>
    </Page>
  ),
}

/* ── Runs list ────────────────────────────────────────────────────────────── */

/* The list prunes selections that are not loaded completed runs on first
 * render, so selection is made through the row checkboxes. */
const selectRuns =
  (...names: RegExp[]): Story['play'] =>
  async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    for (const name of names) await userEvent.click(await canvas.findByRole('checkbox', { name }))
  }

/** Two completed runs selected: the banner offers "Compare selected (2)". */
export const ListCompareSelection: Story = {
  render: () => <ExperimentsList token={TOKEN} />,
  play: async (context) => {
    await selectRuns(/select amsterdam-noord lec — milp/i, /select amsterdam-noord lec — rule-based/i)?.(context)
    await expect(await within(context.canvasElement).findByRole('link', { name: /compare selected \(2\)/i })).toBeVisible()
  },
}

/** One run selected: the banner asks for a second run. */
export const ListSingleSelection: Story = {
  render: () => <ExperimentsList token={TOKEN} />,
  play: async (context) => {
    await selectRuns(/select uppsala solby — peak/i)?.(context)
    await expect(await within(context.canvasElement).findByText('Select at least 2 completed runs to compare')).toBeVisible()
  },
}

/** Five rows per page, forecasting runs never listed; the selection survives paging. */
export const ListPagination: Story = {
  render: () => <ExperimentsList token={TOKEN} />,
  play: async (context) => {
    const canvas = within(context.canvasElement)
    await selectRuns(/select amsterdam-noord lec — milp/i)?.(context)
    await expect(canvas.getAllByRole('row')).toHaveLength(6)
    await expect(canvas.queryByText(/forecast/i)).toBeNull()
    await userEvent.click(canvas.getByRole('button', { name: 'Next' }))
    await selectRuns(/select gent energiehaven — co₂-first/i)?.(context)
    await expect(canvas.getAllByRole('row')).toHaveLength(3)
    await expect(await canvas.findByRole('link', { name: /compare selected \(2\)/i })).toBeVisible()
  },
}

/* ── Setup ───────────────────────────────────────────────────────────────── */

const setupRoute = route('/optimization/new')
const renderSetup = () => <SetupPage token={TOKEN} />

/** Picking an asset in the structure tree opens its operating limits in the configuration column. */
export const SetupAssetExpanded: Story = {
  parameters: { nextjs: setupRoute },
  render: renderSetup,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const row = await canvas.findByRole('button', { name: /^community bess/i })
    await userEvent.click(row)
    await waitFor(() => expect(row).toHaveAttribute('aria-current', 'true'))
    await expect(await canvas.findByText('Battery storage (BESS)')).toBeVisible()
    await expect(canvas.getByLabelText('Energy capacity')).toHaveValue('500 kWh')
  },
}

/** Run card: a peak objective, then Advanced — the engine, the MIP gap (typed value is kept) and the horizon. */
export const SetupCustomiseSolver: Story = {
  parameters: { nextjs: setupRoute },
  render: renderSetup,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('radio', { name: 'Peak' }))
    await expect(canvas.getByRole('radio', { name: 'Peak' })).toHaveAttribute('aria-checked', 'true')

    const advanced = canvas.getByRole('button', { name: /^advanced/i })
    await userEvent.click(advanced)
    await expect(advanced).toHaveAttribute('aria-expanded', 'true')
    await expect(await canvas.findByRole('combobox', { name: 'Solver' })).toBeVisible()
    const gap = canvas.getByLabelText('MIP gap')
    await userEvent.clear(gap)
    await userEvent.type(gap, '1 %')
    await expect(gap).toHaveValue('1 %')
    await userEvent.click(canvas.getByRole('radio', { name: 'Intraday' }))
    await expect(advanced).toHaveTextContent('Intraday · Hourly · 1 %')
  },
}

/** Before any run the card shows no numbers; Run creates the run in place and shows its real KPIs. */
export const SetupRunInPlace: Story = {
  parameters: {
    nextjs: setupRoute,
    mockApi: {
      ...mockApi,
      '/api/v1/experiments': (url: string, init?: RequestInit) =>
        init?.method === 'POST' ? experimentRows.find((r) => r.id === 1041) : experimentsApi()(url),
    },
  },
  render: renderSetup,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const impact = within(await canvas.findByRole('region', { name: 'Expected impact' }))
    await expect(impact.getByText('No results yet')).toBeVisible()

    await userEvent.click(await canvas.findByRole('button', { name: /run optimisation/i }))
    await expect(await impact.findByText('Energy cost')).toBeVisible()
    await expect(impact.getByText('EXP-1041')).toBeVisible()
    await expect(canvas.getByRole('link', { name: /view details/i })).toHaveAttribute('href', '/optimization/run/1041')
    await expect(canvas.getByRole('button', { name: /run again/i })).toBeEnabled()
  },
}

/** A building's configuration: the Heat carrier reveals heat demand; the Forecast tab lists demand forecasts. */
export const SetupBuildingDataSource: Story = {
  parameters: { nextjs: setupRoute },
  render: renderSetup,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const row = await canvas.findByRole('button', { name: /^residential block a/i })
    await userEvent.click(row)
    await waitFor(() => expect(row).toHaveAttribute('aria-current', 'true'))
    await userEvent.click(await canvas.findByRole('button', { name: 'Heat', pressed: false }))
    await expect(await canvas.findByLabelText('Annual heat demand')).toBeVisible()
    await userEvent.click(await canvas.findByRole('tab', { name: 'Forecast' }))
    await expect(await canvas.findByRole('combobox', { name: 'Electric demand forecast' })).toBeVisible()
  },
}

export const SetupEditAndRerun: Story = {
  parameters: { nextjs: route('/optimization/new', { query: { clone: '1041' } }) },
  render: renderSetup,
}

export const SetupNoEnvironments: Story = {
  parameters: { nextjs: setupRoute, mockApi: { ...mockApi, '/api/v1/environments': [] } },
  render: renderSetup,
}

export const SetupLoadError: Story = {
  parameters: {
    nextjs: setupRoute,
    mockApi: { '/api/v1/experiments': [], '/api/v1/environments': { status: 500, body: { detail: 'boom' } } },
  },
  render: renderSetup,
}

export const SetupLoading: Story = {
  parameters: { nextjs: setupRoute, apiPending: true },
  render: renderSetup,
}

/* ── Results ─────────────────────────────────────────────────────────────── */

const renderResults = () => <ResultsPage token={TOKEN} />

export const ResultsExplainability: Story = {
  parameters: { nextjs: runRoute('1041') },
  beforeEach: seedDemonstrationsStore({ resTab: 'xai' }),
  render: renderResults,
}

const fallbackApi = { ...mockApi, '/api/v1/experiments': experimentsApi([fallbackRow, experimentRows[1]]) }

/** The chosen algorithm did not finish: the page names the one that ran. */
export const ResultsFromAnotherAlgorithm: Story = {
  parameters: { nextjs: runRoute('1041'), mockApi: fallbackApi },
  render: renderResults,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByText(/^qmix did not finish, so its results are from district_milp/)).toBeVisible()
  },
}

/** Queued/running runs poll every 3 s; the live execution log stands in for the charts. */
export const ResultsRunning: Story = { parameters: { nextjs: runRoute('1046') }, render: renderResults }

export const ResultsFailed: Story = { parameters: { nextjs: runRoute('1047') }, render: renderResults }

export const ResultsNotFound: Story = { parameters: { nextjs: runRoute('9999') }, render: renderResults }

export const ResultsLoading: Story = { parameters: { nextjs: runRoute('1041'), apiPending: true }, render: renderResults }

/* ── Compare ─────────────────────────────────────────────────────────────── */

const compareRoute = route('/optimization/compare')
const renderCompare = () => <CompareView token={TOKEN} />

export const CompareThreeRuns: Story = {
  parameters: { nextjs: compareRoute },
  beforeEach: seedDemonstrationsStore({ compareSel: [1041, 1042, 1043] }),
  render: renderCompare,
}

export const CompareTwoRuns: Story = {
  parameters: { nextjs: compareRoute },
  beforeEach: seedDemonstrationsStore({ compareSel: [1041, 1042] }),
  render: renderCompare,
}

/** One of the runs is not from the algorithm that was chosen for it. */
export const CompareWithAnotherAlgorithm: Story = {
  parameters: { nextjs: compareRoute, mockApi: fallbackApi },
  beforeEach: seedDemonstrationsStore({ compareSel: [1041, 1042] }),
  render: renderCompare,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByText('EXP-1041: qmix did not finish, so its results are from district_milp.')).toBeVisible()
  },
}

/** A single run shows the table and overlay, with nothing to compare. */
export const CompareSingleRun: Story = {
  parameters: { nextjs: compareRoute },
  beforeEach: seedDemonstrationsStore({ compareSel: [1043] }),
  render: renderCompare,
}

export const CompareNoCompletedRuns: Story = {
  parameters: { nextjs: compareRoute, mockApi: demonstrationsMockApi(experimentRows.filter((r) => r.status !== 'completed')) },
  render: renderCompare,
}

export const CompareLoading: Story = {
  parameters: { nextjs: compareRoute, apiPending: true },
  beforeEach: seedDemonstrationsStore({ compareSel: [1041, 1042, 1043] }),
  render: renderCompare,
}
