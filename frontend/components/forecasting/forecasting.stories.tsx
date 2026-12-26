import type { ReactNode } from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import { MOCK_PENDING } from '../../.storybook/harness'
import { Text } from '@/components/ui'
import { DetailedAnalysisDrawer } from './detailed-analysis-drawer'
import { ForecastResultsView } from './forecast-results-view'
import { ExecutionLog } from './results/execution-log'
import { ForecastDataCard } from './results/forecast-data-card'
import { ForecastRunView } from './results/forecast-run-view'
import { normalizeForecastRows } from './results/run-data'
import { RunProgress } from './results/run-progress'
import { ForecastingOverview } from './forecasting-overview'
import { ForecastingWorkbench } from './forecasting-workbench'
import {
  cleanEdaProfile,
  edaProfile,
  failedForecastRun,
  forecastDataCrawl,
  forecastDrift,
  forecastRun,
  forecastRunResults,
  forecastTasks,
  legacyForecastRun,
  legacyRunResults,
  modelCatalog,
  queuedForecastRun,
  runningForecastRun,
  seriesDay,
  taskLeaderboard,
  taskRuns,
  workspaceDatasets,
} from './__fixtures__/forecasting'
import type { Experiment } from '@/lib/api/experiments'

const TOKEN = 'storybook-token'

/** A 40 h forecast issued at 09:00 on 14 Mar: 15 h of D−1 (not scored), then day D. */
const latestWindow = {
  day: '2024-03-15',
  issued_at: '2024-03-14T09:00:00',
  horizon_hours: 40,
  rows: Array.from({ length: 40 }, (_, h) => {
    const at = new Date(Date.UTC(2024, 2, 14, 9 + h))
    const load = 40 + 12 * Math.sin(((at.getUTCHours() - 6) / 24) * 2 * Math.PI)
    return { timestamp: at.toISOString().slice(0, 19), forecasted: load + 1.5, p10: load - 3, p90: load + 5, actual: load, scored: h >= 15 && h < 39 }
  }),
}

/** 12 tasks (6 scheduled) so both tables paginate at 5 rows. */
const manyTasks = Array.from({ length: 12 }, (_, i) => {
  const base = forecastTasks[i % forecastTasks.length]
  return { ...base, id: 100 + i, name: `${base.name} · ${i + 1}` }
})

const meta: Meta = {
  title: 'Features/Forecasting',
  parameters: {
    layout: 'fullscreen',
    // Keys are URL substrings, first match wins: `/7/runs` must precede `/7/run`.
    mockApi: {
      '/forecast-tasks/model-catalog': modelCatalog,
      '/forecast-tasks/7/runs': taskRuns,
      '/forecast-tasks/7/run': { experiment_id: 94, status: 'queued', name: 'Amsterdam-Noord community demand' },
      '/forecast-tasks/7/profile': edaProfile,
      '/forecast-tasks/7/series': seriesDay,
      '/forecast-tasks/7/forecast-data/crawl': forecastDataCrawl,
      '/forecast-tasks/7/schedule': { status: 204, body: null },
      '/forecast-tasks/': { status: 204, body: null },
      '/leaderboard': taskLeaderboard,
      '/champion-policy': taskLeaderboard.policy,
      '/evaluate-challengers': {
        promoted: false,
        reason: 'Current champion remains best within threshold.',
        promotion_event: null,
        leaderboard: taskLeaderboard,
      },
      '/promote': {
        promoted: true,
        reason: 'Promoted candidate to champion.',
        promotion_event: taskLeaderboard.promotion_history[0] ?? null,
        leaderboard: taskLeaderboard,
      },
      '/datasets': workspaceDatasets,
    },
  },
}

export default meta
type Story = StoryObj

function Section({ index, title, description, children }: { index: number; title: string; description: string; children: ReactNode }) {
  return (
    <section className="space-y-4">
      <div className="space-y-1">
        <Text variant="eyebrow">Section {index}</Text>
        <Text as="h2" variant="title" weight="semibold">
          {title}
        </Text>
        <Text size="xs" tone="muted">
          {description}
        </Text>
      </div>
      {children}
    </section>
  )
}

function Frame({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="space-y-2">
      <Text size="xs" weight="medium" tone="muted">
        {label}
      </Text>
      <div className="overflow-hidden rounded-lg border border-(--border-default) bg-(--page-bg) p-6">{children}</div>
    </div>
  )
}

function Page({ children }: { children: ReactNode }) {
  return <div className="mx-auto min-h-screen max-w-7xl bg-(--page-bg) p-6 lg:p-10">{children}</div>
}

/** Every forecasting surface: task list, run results and the workbench. */
export const Overview: Story = {
  render: () => (
    <div className="mx-auto min-h-screen max-w-7xl space-y-12 bg-(--page-bg) p-6 lg:p-10">
      <div className="space-y-1">
        <Text variant="eyebrow">Feature overview</Text>
        <Text as="h1" variant="display" weight="bold">
          Forecasting
        </Text>
        <Text tone="soft" size="sm">
          Typed forecasts for demand, PV, price and heat: list and schedules, the single-page workbench, run results and the
          data-profile drawer (separate stories below).
        </Text>
      </div>

      <Section index={1} title="Forecast list" description="KPI tiles, type filter, task table (freshness, latest run, eye = view results) and active schedules; both tables show 5 rows per page.">
        <Frame label="Default — 4 tasks, 2 schedules">
          <ForecastingOverview initialTasks={forecastTasks} token={TOKEN} />
        </Frame>
        <Frame label="Paginated — 12 tasks, 6 schedules">
          <ForecastingOverview initialTasks={manyTasks} token={TOKEN} />
        </Frame>
        <div className="grid gap-6 lg:grid-cols-2">
          <Frame label="Unscheduled only">
            <ForecastingOverview initialTasks={forecastTasks.filter((t) => t.schedule_policy?.mode !== 'schedule')} token={TOKEN} />
          </Frame>
          <Frame label="Empty">
            <ForecastingOverview initialTasks={[]} token={TOKEN} />
          </Frame>
        </div>
      </Section>

      <Section index={2} title="Run results" description="Result tab of a completed run: quality-coloured KPIs, forecast vs actual on the shared energy chart (Forecast / Error), dataset card with side sheet, drift, backtest and the run evidence bento. The full page with header and tabs is the RunPage story.">
        <Frame label="Completed run with drift and backtest">
          <ForecastResultsView experiment={forecastRun} results={forecastRunResults} drift={forecastDrift} unit="kW" />
        </Frame>
        <div className="grid gap-6 lg:grid-cols-2">
          <Frame label="Legacy run — one-day chart, no dataset rows">
            <ForecastResultsView experiment={legacyForecastRun} results={legacyRunResults} unit="kW" />
          </Frame>
          <Frame label="Forecasted data card (sheet opens on click)">
            <ForecastDataCard rows={normalizeForecastRows(forecastRunResults.forecastRows)} fileName="forecast-run-88" />
          </Frame>
        </div>
      </Section>

      <Section index={3} title="Workbench" description="Definition, configuration sections and sticky live run summary. Full-page states are the Workbench stories.">
        <Frame label="Editing a profiled, scheduled task">
          <ForecastingWorkbench initialTask={forecastTasks[0]} token={TOKEN} />
        </Frame>
      </Section>

      <Section index={4} title="Run progress" description="Queued / running / failed run: stage steps, elapsed time, progress bar, the error with recovery actions, and the terminal execution log.">
        <div className="grid gap-6 xl:grid-cols-2">
          <Frame label="Queued — waiting for a worker">
            <RunProgress experiment={queuedForecastRun} />
          </Frame>
          <Frame label="Running — training, log streaming">
            <RunProgress experiment={runningForecastRun} />
          </Frame>
        </div>
        <Frame label="Failed — error, retry and edit">
          <RunProgress experiment={failedForecastRun} />
        </Frame>
        <div className="grid gap-6 lg:grid-cols-2">
          <Frame label="Execution log — completed run">
            <ExecutionLog logs={forecastRun.logs} />
          </Frame>
          <Frame label="Execution log — no events recorded">
            <ExecutionLog logs={[]} />
          </Frame>
        </div>
      </Section>
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const [filterGroup] = canvas.getAllByRole('radiogroup', { name: 'Filter by type' })
    const pvFilter = within(filterGroup).getByRole('radio', { name: 'Solar PV' })
    await userEvent.click(pvFilter)
    await waitFor(() => expect(pvFilter).toHaveAttribute('aria-checked', 'true'))
    const [tasksTable] = canvas.getAllByRole('table')
    // Header row + the single PV task.
    await expect(within(tasksTable).getAllByRole('row')).toHaveLength(2)
    await expect(
      within(tasksTable).getByRole('link', { name: 'View results for Leuven campus PV 250 kWp' })
    ).toHaveAttribute('href', '/forecasting/8/result/91')
  },
}

/** Task and schedule tables cap at 5 rows and page with DataPagination. */
export const ForecastListPaginated: Story = {
  render: () => (
    <Page>
      <ForecastingOverview initialTasks={manyTasks} token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const [tasksTable, schedulesTable] = canvas.getAllByRole('table')
    await expect(within(tasksTable).getAllByRole('row')).toHaveLength(6)
    await expect(within(schedulesTable).getAllByRole('row')).toHaveLength(6)
    const [tasksPager] = canvas.getAllByRole('navigation', { name: 'Pagination' })
    await userEvent.click(within(tasksPager).getByRole('button', { name: 'Page 3' }))
    await waitFor(() => expect(within(tasksTable).getAllByRole('row')).toHaveLength(3))
  },
}

/** New forecast: every section, the profile card waiting for a dataset, and an empty run comparison. */
export const WorkbenchNew: Story = {
  render: () => (
    <Page>
      <ForecastingWorkbench token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    // The name is edited from the title; the forecast type sits with the historical data.
    await expect(canvas.getByRole('button', { name: 'Rename forecast' })).toBeInTheDocument()
    await expect(canvas.getByRole('combobox', { name: /forecast type/i })).toHaveTextContent('Electric demand')
    // The target and the test range are picked in the profile card, which stays empty until a dataset is profiled.
    await expect(canvas.getByText('No profile yet')).toBeInTheDocument()
    await expect(canvas.queryByRole('combobox', { name: /target column/i })).toBeNull()
    await expect(canvas.getByText('Every run reports MAE, RMSE, sMAPE and WQL.')).toBeInTheDocument()
    await expect(canvas.getByRole('radiogroup', { name: 'Execution policy' })).toBeInTheDocument()
    await expect(canvas.getByRole('button', { name: /run forecast/i })).toBeInTheDocument()
    await expect(canvas.getByText(/the newest run shows here/i)).toBeInTheDocument()
  },
}

/** Profiling in progress: the matrix spinner under the button, the profile card waiting for it. */
export const WorkbenchAnalyzing: Story = {
  parameters: {
    mockApi: {
      '/forecast-tasks/7/profile': MOCK_PENDING,
      '/forecast-tasks': () => forecastTasks[0],
    },
  },
  render: () => (
    <Page>
      <ForecastingWorkbench token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const body = within(canvasElement.ownerDocument.body)
    await userEvent.click(canvas.getByRole('radio', { name: /upload csv/i }))
    await userEvent.click(canvas.getByRole('combobox', { name: /workspace dataset/i }))
    await userEvent.click(await body.findByRole('option', { name: (name) => name.startsWith(workspaceDatasets[0].name) }))
    await userEvent.click(canvas.getByRole('button', { name: /profile selected dataset/i }))
    await expect(await canvas.findByText(`Analyzing ${workspaceDatasets[0].name}…`)).toBeInTheDocument()
    await expect(canvas.getByText('Analyzing the dataset…')).toBeInTheDocument()
    await expect(canvas.getByRole('button', { name: /profile selected dataset/i })).toBeDisabled()
  },
}

/** Profile finished: full-width series, first / last timestamp, Day view, target picker above the numbers. */
export const WorkbenchProfiled: Story = {
  parameters: { mockApi: { '/forecast-tasks': () => forecastTasks[0] } },
  render: () => (
    <Page>
      <ForecastingWorkbench token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const body = within(canvasElement.ownerDocument.body)
    await userEvent.click(canvas.getByRole('radio', { name: /upload csv/i }))
    await userEvent.click(canvas.getByRole('combobox', { name: /workspace dataset/i }))
    await userEvent.click(await body.findByRole('option', { name: (name) => name.startsWith(workspaceDatasets[0].name) }))
    await userEvent.click(canvas.getByRole('button', { name: /profile selected dataset/i }))
    await expect(await canvas.findByRole('combobox', { name: /target column/i })).toHaveTextContent('load_kw')
    const range = canvas.getByLabelText('Time range')
    await expect(range).toHaveTextContent('Mon, 01 Jan 2024')
    await expect(range).toHaveTextContent('Thu, 29 Feb 2024')
    // The test range is typed by hand and read back as dates (day-first), or picked on the calendar.
    const testRange = canvas.getByRole('textbox', { name: 'Test range' })
    await expect(testRange).toHaveValue('23 Feb 2024 – 29 Feb 2024')
    await userEvent.clear(testRange)
    await userEvent.type(testRange, '10/02/2024 to 16/02/2024{Enter}')
    await expect(testRange).toHaveValue('10 Feb 2024 – 16 Feb 2024')
    await expect(canvas.getByText(/test days/)).toHaveTextContent('7 test days · 40 days of history before it')
    await userEvent.clear(testRange)
    await userEvent.type(testRange, 'next week{Enter}')
    await expect(canvas.getByRole('alert')).toHaveTextContent('Type two dates')
    await userEvent.keyboard('{Escape}')
    await userEvent.click(canvas.getByRole('radio', { name: 'Day' }))
    await waitFor(() => expect(canvas.getByLabelText('Time range')).toHaveTextContent('Thu, 29 Feb 2024 · 23:45'))
    await expect(canvas.getByRole('button', { name: 'Next day' })).toBeDisabled()
  },
}

/** Editing a profiled task; the data-profile drawer opens from the preview. */
export const WorkbenchEditProfiled: Story = {
  render: () => (
    <Page>
      <ForecastingWorkbench initialTask={forecastTasks[0]} token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: /detailed analysis/i }))
    const drawer = within(await within(canvasElement.ownerDocument.body).findByRole('dialog'))
    await expect(drawer.getByText('Detailed data analysis')).toBeInTheDocument()
    await expect(drawer.getByText('temperature_c')).toBeInTheDocument()
  },
}

/** Playground: runs of the task side by side (best value bold), and the engine / model / parameters under Advanced. */
export const WorkbenchRunComparison: Story = {
  render: () => (
    <Page>
      <ForecastingWorkbench initialTask={{ ...forecastTasks[0], schedule_policy: { mode: 'run_now' } }} token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const body = within(canvasElement.ownerDocument.body)
    // The latest run (94, still running) heads the playground; the comparison opens in a bottom panel.
    await expect(await canvas.findByText(/Run #94 is running/)).toBeInTheDocument()
    await userEvent.click(canvas.getByRole('button', { name: 'Compare runs' }))
    const table = await body.findByRole('table', { name: 'Run comparison' })
    await waitFor(() => expect(within(table).getByRole('link', { name: '#92' })).toHaveAttribute('href', '/forecasting/7/result/92'))
    // Lower is better: run 91 has the lowest MAE and sMAPE, run 93 the only WQL; higher values stay plain.
    const maeRow = within(table).getByRole('row', { name: /^MAE/ })
    await expect(within(maeRow).getByText('1.20')).toHaveClass('font-bold')
    await expect(within(maeRow).getByText('3.84')).not.toHaveClass('font-bold')
    await expect(within(maeRow).getByText('5.21')).not.toHaveClass('font-bold')
    await expect(within(within(table).getByRole('row', { name: /^sMAPE/ })).getByText('3.10')).toHaveClass('font-bold')
    await expect(within(table).getByRole('row', { name: /^Skill vs Naive/ })).toBeInTheDocument()
    await expect(within(table).getAllByLabelText('Run 94 in progress')).toHaveLength(5)
    // The (i) names the model and its settings.
    await userEvent.hover(within(table).getByRole('button', { name: 'Run 92 details' }))
    await expect(await body.findByRole('tooltip', {}, { timeout: 3000 })).toHaveTextContent(/Seasonal naive/)
    // The price run is listed under its own type, with the load runs out of the way.
    await expect(within(table).queryByRole('link', { name: '#90' })).toBeNull()
    await userEvent.click(body.getByRole('combobox', { name: 'Compare runs of type' }))
    await userEvent.click(await body.findByRole('option', { name: 'Market price · 1' }))
    const priceTable = await body.findByRole('table', { name: 'Run comparison' })
    await expect(within(priceTable).getByRole('link', { name: '#90' })).toHaveAttribute('href', '/forecasting/7/result/90')
    await expect(within(priceTable).queryByRole('link', { name: '#92' })).toBeNull()
    await expect(body.getByRole('link', { name: /view full result/i })).toHaveAttribute('href', '/forecasting/7/result/90')
    await userEvent.keyboard('{Escape}')

    // Auto ranks by RMSE; which candidates run is a multi-select (the last one cannot be removed).
    const candidates = canvas.getByRole('button', { name: 'Candidates' })
    await expect(candidates).toHaveTextContent('All 2 models')
    await userEvent.click(candidates)
    await userEvent.click(await body.findByRole('menuitemcheckbox', { name: 'Seasonal naive' }))
    await expect(body.getByRole('menuitemcheckbox', { name: 'LightGBM quantile' })).toHaveAttribute('aria-disabled', 'true')
    await userEvent.keyboard('{Escape}')
    await expect(candidates).toHaveTextContent('LightGBM quantile')

    // Standard: the model; Advanced: that model's lookback and parameters.
    await userEvent.click(await canvas.findByRole('combobox', { name: 'Model' }))
    await expect(await body.findByRole('option', { name: /LSTM/ })).toHaveAttribute('aria-disabled', 'true')
    await userEvent.click(await body.findByRole('option', { name: /LightGBM quantile/ }))
    // The horizon is free; its hint says when each forecast is issued. Only TiDE takes a lookback.
    const horizon = canvas.getByLabelText('Forecast horizon')
    await expect(horizon).toHaveValue(24)
    await userEvent.clear(horizon)
    await userEvent.type(horizon, '40')
    await expect(horizon).toHaveValue(40)
    await expect(canvas.getByText(/Issued 09:00 D−1; the first 15 h are shown, not scored/)).toBeInTheDocument()
    await expect(canvas.queryByLabelText('Lookback')).toBeNull()
    await userEvent.click(canvas.getByRole('tab', { name: 'Advanced' }))
    await expect(await canvas.findByLabelText('Trees')).toHaveValue(200)
  },
}

/** Newest finished run: one issued forecast with a horizon badge; comparison and result rows share one panel. */
export const WorkbenchLatestResult: Story = {
  parameters: {
    mockApi: {
      '/forecast-tasks/7/runs': taskRuns
        .filter((run) => run.experiment_id !== 94)
        .map((run) => (run.experiment_id === 93 ? { ...run, horizon_hours: 40 } : run)),
      '/api/v1/experiments/93/results': {
        metrics: { mae: 3.84 },
        chartData: [],
        rawOutput: '',
        forecastRows: latestWindow.rows.filter((r) => r.scored).map(({ scored: _scored, ...row }) => row),
        forecastWindows: [latestWindow],
      },
    },
  },
  render: () => (
    <Page>
      <ForecastingWorkbench initialTask={{ ...forecastTasks[0], schedule_policy: { mode: 'run_now' } }} token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const body = within(canvasElement.ownerDocument.body)
    await expect(await canvas.findByText('40 h')).toBeInTheDocument()
    // One forecast is shown; there is no day stepper.
    await expect(canvas.queryByRole('button', { name: 'Previous day' })).toBeNull()
    // One panel: the comparison first, a run's rows on request.
    await userEvent.click(canvas.getByRole('button', { name: 'Compare runs' }))
    await expect(await body.findByRole('table', { name: 'Run comparison' })).toBeInTheDocument()
    await userEvent.click(body.getByRole('radio', { name: 'Result data' }))
    await expect(await body.findByRole('tab', { name: '#93' })).toHaveAttribute('aria-selected', 'true')
    await expect(await body.findByText('24 rows × 5 columns')).toBeInTheDocument()
    await waitFor(() => expect(body.queryByRole('table', { name: 'Run comparison' })).toBeNull())
  },
}

/** Covariates: crawl first (terminal log, folds to one line), then the feature table; seasonal features on request. */
export const WorkbenchCovariateCrawl: Story = {
  render: () => (
    <Page>
      <ForecastingWorkbench initialTask={{ ...forecastTasks[0], use_multivariate: true, selected_covariates: ['temperature', 'target_lag_24h'] }} token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    // Before a crawl only the provider, the weather model and the button are shown.
    await expect(canvas.getByRole('combobox', { name: 'Weather model' })).toHaveTextContent('KNMI Harmonie')
    await expect(canvas.queryByRole('list', { name: 'Crawl log' })).toBeNull()
    await expect(canvas.queryByRole('button', { name: /Feature pack for/ })).toBeNull()
    await userEvent.click(canvas.getByRole('button', { name: 'Crawl forecast data' }))
    const log = await canvas.findByRole('list', { name: 'Crawl log' })
    await expect(log).toHaveTextContent('Start crawling Open-Meteo · KNMI Harmonie')
    await expect(log).toHaveTextContent('Data: 48 hourly rows')
    await expect(log).toHaveTextContent('Summary: 7 features cover the 24 h horizon')
    // Finished: the card folds to its one-line summary.
    const header = canvas.getByRole('button', { name: /Crawled 7 features from KNMI Harmonie/ })
    await waitFor(() => expect(header).toHaveAttribute('aria-expanded', 'false'), { timeout: 4000 })
    // The feature pack appears collapsed, with the recommended pack already picked.
    const pack = canvas.getByRole('button', { name: /Feature pack for Electric demand/ })
    await expect(pack).toHaveAttribute('aria-expanded', 'false')
    await expect(pack).toHaveTextContent('7 selected')
    await userEvent.click(pack)
    await expect(canvas.getByLabelText(/^humidity/)).toBeChecked()
    await expect(canvas.getByLabelText(/^hour/)).toBeChecked()
    await expect(canvas.getByLabelText(/^diffuse_irradiance/)).not.toBeChecked()
    // Removing the seasonal group drops its features; the question comes back.
    await userEvent.click(canvas.getByRole('button', { name: 'Remove' }))
    await expect(canvas.queryByLabelText(/^hour/)).toBeNull()
    await expect(canvas.getByRole('button', { name: 'Calculate seasonal features?' })).toBeInTheDocument()
  },
}

/** Runs deleted in the WorkbenchDeleteRun story (the runs list mock leaves them out). */
const deletedRuns = new Set<number>()

/** A run can be deleted from its column after a confirmation. */
export const WorkbenchDeleteRun: Story = {
  parameters: {
    mockApi: {
      '/forecast-tasks/7/runs': () => taskRuns.filter((run) => !deletedRuns.has(run.experiment_id)),
      '/api/v1/experiments/': (url: string) => {
        deletedRuns.add(Number(url.split('/').pop()))
        return { status: 204, body: null }
      },
    },
  },
  beforeEach: () => {
    deletedRuns.clear()
  },
  render: () => (
    <Page>
      <ForecastingWorkbench initialTask={{ ...forecastTasks[0], schedule_policy: { mode: 'run_now' } }} token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const body = within(canvasElement.ownerDocument.body)
    await userEvent.click(await canvas.findByRole('button', { name: 'Compare runs' }))
    const table = await body.findByRole('table', { name: 'Run comparison' })
    await waitFor(() => expect(within(table).getByRole('link', { name: '#92' })).toBeInTheDocument())
    // A run still in progress cannot be deleted.
    await expect(within(table).queryByRole('button', { name: 'Delete run 94' })).toBeNull()
    await userEvent.click(within(table).getByRole('button', { name: 'Delete run 92' }))
    const dialog = within(await body.findByRole('dialog', { name: 'Delete run' }))
    await expect(dialog.getByText(/#92 · Seasonal naive/)).toBeInTheDocument()
    await userEvent.click(dialog.getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(within(body.getByRole('table', { name: 'Run comparison' })).queryByRole('link', { name: '#92' })).toBeNull())
  },
}

/** Scheduled recurring task: first run, timezone and cadence in the live run configuration rail. */
export const WorkbenchSchedule: Story = {
  render: () => (
    <Page>
      <ForecastingWorkbench initialTask={forecastTasks[0]} token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const body = within(canvasElement.ownerDocument.body)
    await expect(await canvas.findByRole('combobox', { name: 'Timezone' })).toHaveTextContent('Europe/Amsterdam')
    await expect(canvas.getByRole('combobox', { name: 'Cadence' })).toHaveTextContent('Every day')
    await expect(canvas.getByRole('button', { name: /save schedule/i })).toBeEnabled()
    // The saved schedule stays visible on the page: a countdown line with its cancel control under the button.
    await expect(canvas.getByRole('status', { name: 'Next scheduled run' })).toHaveTextContent(/Next run (in \d|due now)/)
    // It is also a column of its own in the comparison, counting down to the next run.
    await userEvent.click(canvas.getByRole('button', { name: 'Compare runs' }))
    let table = await body.findByRole('table', { name: 'Run comparison' })
    await expect(within(table).getByText('Next run')).toBeInTheDocument()
    await expect(within(table).getByText('Scheduled')).toBeInTheDocument()
    await expect(within(table).getByText(/^(in \d|due now)/)).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    // Cancelling a saved schedule asks first, even after its time was edited (it deletes the stored one),
    // then drops the column and returns to Run now.
    await userEvent.click(await canvas.findByRole('switch', { name: 'Repeat recurringly' }))
    await userEvent.click(canvas.getByRole('button', { name: 'Compare runs' }))
    table = await body.findByRole('table', { name: 'Run comparison' })
    await expect(within(table).getByText('Not saved')).toBeInTheDocument()
    await userEvent.click(within(table).getByRole('button', { name: 'Cancel run' }))
    const dialog = within(await body.findByRole('dialog', { name: 'Cancel scheduled run' }))
    await userEvent.click(dialog.getByRole('button', { name: 'Cancel run' }))
    await waitFor(() => expect(within(body.getByRole('table', { name: 'Run comparison' })).queryByText('Next run')).toBeNull())
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(canvas.getByRole('radio', { name: 'Run now' })).toHaveAttribute('aria-checked', 'true'))
  },
}

/** Run now ↔ Schedule: the schedule fields and the cadence grow in with a height animation (Collapse). */
export const WorkbenchScheduleReveal: Story = {
  render: () => (
    <Page>
      <ForecastingWorkbench token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const schedulePanel = () => canvasElement.querySelector('#first-run-date')?.closest('[data-slot=collapse]')
    await expect(schedulePanel()).toHaveAttribute('data-state', 'closed')
    await userEvent.click(canvas.getByRole('radio', { name: 'Schedule' }))
    await waitFor(() => expect(schedulePanel()).toHaveAttribute('data-state', 'open'))
    await expect(canvas.getByRole('button', { name: /save schedule/i })).toBeInTheDocument()
    await userEvent.click(canvas.getByRole('switch', { name: 'Repeat recurringly' }))
    await waitFor(() => expect(canvas.getByRole('combobox', { name: 'Cadence' })).toBeVisible())
  },
}

/** Running before the data is profiled keeps the user on the page with an inline error. */
export const WorkbenchValidationError: Story = {
  render: () => (
    <Page>
      <ForecastingWorkbench initialTask={{ ...forecastTasks[2], eda_profile: null }} token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: /run forecast/i }))
    await expect(await canvas.findByText(/Profile a dataset first/)).toBeInTheDocument()
  },
}

/** Changing the forecast type resets metrics, feature pack and target, with a notice. */
export const WorkbenchTypeChange: Story = {
  render: () => (
    <Page>
      <ForecastingWorkbench initialTask={forecastTasks[2]} token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('combobox', { name: /forecast type/i }))
    await userEvent.click(await within(canvasElement.ownerDocument.body).findByRole('option', { name: 'Heat demand' }))
    await expect(await canvas.findByText(/forecast type changed to heat demand/i)).toBeInTheDocument()
  },
}

/** Upload source when the datasets endpoint fails: says so, and does not claim there are none. */
export const WorkbenchDatasetsUnavailable: Story = {
  parameters: { mockApi: { '/datasets': { status: 500, body: { detail: 'boom' } } } },
  render: () => (
    <Page>
      <ForecastingWorkbench token={TOKEN} />
    </Page>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('radio', { name: /upload csv/i }))
    await expect(await canvas.findByText(/the datasets could not be loaded/i)).toBeInTheDocument()
    await expect(canvas.queryByText(/no datasets in this workspace yet/i)).toBeNull()
    await expect(canvas.getByRole('button', { name: /profile selected dataset/i })).toBeDisabled()
  },
}

/** Data-profile drawer on its own: quality findings, and a clean profile without correlations. */
export const DetailedAnalysis: StoryObj<{ clean: boolean }> = {
  args: { clean: false },
  argTypes: { clean: { control: 'boolean', description: 'Clean profile without correlations' } },
  render: (args) => (
    <DetailedAnalysisDrawer
      open
      onOpenChange={fn()}
      profile={args.clean ? cleanEdaProfile : edaProfile}
      targetColumn="load_kw"
    />
  ),
  play: async ({ canvasElement }) => {
    const drawer = within(await within(canvasElement.ownerDocument.body).findByRole('dialog'))
    await expect(drawer.getAllByText('Review')).toHaveLength(2)
    await expect(drawer.getByText('Tolerated')).toBeInTheDocument()
  },
}

/** Snake-cased `/api/v1/experiments/:id` row, as the backend sends it. */
function experimentRow(exp: Experiment) {
  return {
    id: exp.id,
    name: exp.name,
    workspace_id: 1,
    environment_id: exp.environmentId,
    engine_id: exp.engineId,
    service: exp.service,
    dataset_id: exp.datasetId,
    target_column: exp.targetColumn,
    covariate_columns: exp.covariateColumns,
    forecast_type: exp.forecastType,
    algorithm_ids: exp.algorithmIds,
    kpi_ids: exp.kpiIds,
    forecast_horizon_days: exp.forecastHorizonDays,
    validation_window_days: exp.validationWindowDays,
    weather_source: exp.weatherSource,
    status: exp.status,
    progress_pct: exp.progressPct,
    logs: exp.logs,
    results: exp.results,
    error_message: exp.errorMessage,
    forecast_source_experiment_id: null,
    forecast_task_id: exp.forecastTaskId,
    task_id: null,
    created_at: exp.createdAt,
    started_at: exp.createdAt,
    completed_at: exp.completedAt,
    duration_sec: exp.durationSec,
  }
}

const runPageApi = (exp: Experiment) => ({
  [`/api/v1/experiments/${exp.id}/results`]: exp.results,
  [`/api/v1/experiments/${exp.id}/drift`]: forecastDrift,
  [`/api/v1/experiments/${exp.id}/explanations`]: [],
  [`/api/v1/experiments/${exp.id}`]: experimentRow(exp),
  // Same key as the meta 204 fixture so it wins at that position (keys match by substring, first wins);
  // a function, because Storybook deep-merges object parameters into the meta's `{ status: 204 }`.
  '/forecast-tasks/': () => forecastTasks[0],
})

/** Full run page: back header (← Run #id), actions, Result / Explanation Lab tabs; every forecasted row opens in a dialog. */
export const RunPage: Story = {
  parameters: { mockApi: runPageApi(forecastRun) },
  render: () => <ForecastRunView runId={forecastRun.id} forecastTaskId={7} />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByRole('link', { name: new RegExp(forecastTasks[0].name) })).toHaveAttribute('href', '/forecasting/7')
    await expect(canvas.getByRole('tab', { name: /Overview/ })).toBeInTheDocument()
    await userEvent.click(await canvas.findByRole('button', { name: 'View all rows' }))
    const dialog = within(await within(canvasElement.ownerDocument.body).findByRole('dialog'))
    await expect(dialog.getByRole('columnheader', { name: 'temperature_2m' })).toBeInTheDocument()
  },
}

/** Failed run page: stage it stopped in, the worker error and Retry / Edit task. */
export const RunPageFailed: Story = {
  parameters: { mockApi: runPageApi(failedForecastRun) },
  render: () => <ForecastRunView runId={failedForecastRun.id} forecastTaskId={7} />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByText(/Dataset file not found/)).toBeInTheDocument()
    await expect(canvas.getByRole('button', { name: /Retry run/ })).toBeInTheDocument()
    await expect(canvas.getByRole('link', { name: /Edit task/ })).toHaveAttribute('href', '/forecasting/7')
  },
}
