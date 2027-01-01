import { useState, type ReactNode } from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, screen, userEvent, within } from 'storybook/test'
import { Stack, Text } from '@/components/ui'
import { AgentProvider } from '@/components/agent/agent-provider'
import { SizingRecommendations } from '@/components/assets/sizing-recommendations'
import type { Asset } from '@/lib/api/environments'
import { cn } from '@/lib/utils'
import { MOCK_PENDING } from '../../.storybook/harness'
import { seedWorkspaceStore } from '../workspace/__fixtures__/workspaces'
import { ActivityClient } from './activity-client'
import { ActivityTimeline } from './activity-feed'
import { BuildingSimulationPanel, type SimulationScope } from './building-workspace'
import { CopyEnvironmentDialog } from './copy-environment-dialog'
import { CreateProjectEnvModal } from './create-project-env-modal'
import { codexModel } from '@/components/agent/__fixtures__/model'
import { AgentStore } from '@/lib/agent/store'
import { DashboardClient } from './dashboard-client'
import { DashboardCreateScenarioModal, DEFAULT_SIMULATION_DRAFT } from './dashboard-create-scenario-modal'
import { DashboardRunSimulationModal, type RunSimulationConfig } from './dashboard-run-simulation-modal'
import { ActivitySkeleton, DashboardSkeleton } from './dashboard-skeleton'
import {
  activityApiPage,
  activityFixture,
  environmentRunsFixture,
  environmentsFixture,
  experimentsApiFixture,
  optimisationResultsApiFixture,
  schedulesApiFixture,
  simulationRowsFixture,
} from './__fixtures__/dashboard'

// ── Fixtures ──────────────────────────────────────────────────────────────────

const dashboardApi = {
  // Honours `limit` like the API: the dashboard rail asks for 6 entries, the activity page for 25.
  '/activity': (url: string) => activityApiPage(activityFixture.slice(0, Number(/limit=(\d+)/.exec(url)?.[1] ?? 25)), activityFixture.length),
  '/environments': environmentsFixture,
  // Home reads the result of the run on show. First match wins: the solved run, then any other run (none stored), then the list.
  '/experiments/322/results': optimisationResultsApiFixture,
  '/results': { status: 404, body: { detail: 'No results' } },
  '/experiments': experimentsApiFixture,
  '/schedules': schedulesApiFixture,
}

const SIZING_RECOMMENDATIONS = {
  environment_id: 12,
  recommendations: [
    { asset_type: 'SOLAR_PV', recommended_capacity_kw: 450, unit: 'kWp', rationale: 'Targets 80% of 562,000 kWh/yr electricity demand, capped by 3,000 m² of roof.' },
    { asset_type: 'BATTERY', recommended_capacity_kw: 1000, unit: 'kWh', rationale: 'Larger of 2 h at the 480 kW electricity peak and 1.5× PV capacity for surplus buffering.' },
    { asset_type: 'HEAT_PUMP', recommended_capacity_kw: 320, unit: 'kW', rationale: '90% of the 356 kW heating design load; backup covers the remainder.' },
    { asset_type: 'EV_CHARGER', recommended_capacity_kw: 132, unit: 'kW', rationale: '12 × 11 kW AC points for 1,800 m² of floor area.' },
  ],
}

const SIZING_EXISTING_ASSETS: Asset[] = [
  { id: 1, name: 'Rooftop PV — Block A', asset_type: 'SOLAR_PV', capacity_kw: 180, storage_kwh: null, efficiency: 0.21, environment_id: 12, building_id: 3 },
  { id: 2, name: 'Air-source heat pump', asset_type: 'HEAT_PUMP', capacity_kw: 120, storage_kwh: null, efficiency: 3.4, environment_id: 12, building_id: 3 },
]

/**
 * One sizing instance per API outcome, told apart by environment id in the request URL
 * (`/environments/<id>/sizing/recommend`). Listed before `/environments`: first match wins.
 */
const SIZING_ENV = { empty: 11, recommendations: 12, loading: 13, noBuildings: 14, error: 15 } as const

const sizingApi = {
  [`/environments/${SIZING_ENV.recommendations}/sizing`]: SIZING_RECOMMENDATIONS,
  [`/environments/${SIZING_ENV.loading}/sizing`]: MOCK_PENDING,
  [`/environments/${SIZING_ENV.noBuildings}/sizing`]: {
    status: 422,
    body: { detail: 'Add at least one building to this environment before requesting sizing.' },
  },
  [`/environments/${SIZING_ENV.error}/sizing`]: { status: 500, body: { detail: 'Sizing engine unavailable' } },
}

const panelScope: SimulationScope = { kind: 'building', id: 1, name: 'Rooftop block A', buildingIds: [1] }
const panelCommunity: SimulationScope = { kind: 'community', id: 1, name: 'Rooftop LEC', buildingIds: [1, 2] }

/** Two building experiments and one community experiment, so the target column shows both kinds. */
const panelRows = simulationRowsFixture.map((row, index) =>
  index === 2
    ? { ...row, scopeKind: 'community', scopeId: panelCommunity.id, scopeName: panelCommunity.name }
    : { ...row, scopeKind: 'building', scopeId: panelScope.id, scopeName: panelScope.name },
)

const panelProps = {
  scope: panelScope,
  scopeOptions: [panelScope, panelCommunity],
  visualizationHref: '/environments/42/visualization',
  initialRows: panelRows,
  environmentRuns: environmentRunsFixture,
}

const RUN_CONFIG: RunSimulationConfig = { algorithm: 'Yearly MILP', selectedKpis: ['SC', 'SS', 'BESS', 'Cost'] }

// ── Page chrome ───────────────────────────────────────────────────────────────

function Section({ title, description, children }: { title: string; description: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-4">
      <Stack gap={1}>
        <Text variant="eyebrow">{title}</Text>
        <Text size="sm" tone="soft" leading="relaxed">
          {description}
        </Text>
      </Stack>
      {children}
    </section>
  )
}

/** One labelled state; the label doubles as the group's accessible name so plays can scope to it. */
function State({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  return (
    <div role="group" aria-label={label} className="flex min-w-0 flex-col gap-2">
      <Text size="xs" mono tone="muted">
        {label}
      </Text>
      <div className={className}>{children}</div>
    </div>
  )
}

const FRAME = 'overflow-hidden rounded-lg border border-(--border-default) bg-(--surface-bg)'

async function expandPanelRow(canvasElement: HTMLElement) {
  const group = within(within(canvasElement).getByRole('group', { name: 'Experiment panel · row expanded' }))
  await userEvent.click(group.getAllByRole('button', { name: /select experiment leidsche rijn · pv 1\.0/i })[0])
  await userEvent.click(group.getAllByRole('button', { name: /toggle details for leidsche rijn · pv 1\.0/i })[0])
}

async function fetchSizing(canvasElement: HTMLElement, label: string) {
  const group = within(within(canvasElement).getByRole('group', { name: label }))
  await userEvent.click(group.getByRole('button', { name: /get sizing recommendations/i }))
  return group
}

// ── Meta ──────────────────────────────────────────────────────────────────────

const meta: Meta<typeof DashboardClient> = {
  title: 'Features/Dashboard',
  component: DashboardClient,
  tags: ['autodocs'],
  beforeEach: () => seedWorkspaceStore(),
  // Home's AI bar shares its draft with the agent pane.
  decorators: [(Story) => <AgentProvider><Story /></AgentProvider>],
  parameters: {
    layout: 'fullscreen',
    nextjs: { appDirectory: true, navigation: { pathname: '/dashboard' } },
    mockApi: { ...sizingApi, ...dashboardApi },
  },
}

export default meta
type Story = StoryObj<typeof DashboardClient>

/**
 * Every dashboard component: the dashboard page and its loading state, the activity page and
 * its timeline, the building simulation panel and asset sizing. Dialogs are the stories below.
 */
export const Overview: Story = {
  render: () => (
    <div className="mx-auto flex max-w-[1440px] flex-col gap-12 p-8">
      <Section
        title="Home"
        description="The AI bar on top; the recent environments and the chosen run's configuration in a 264px rail beside its dispatch chart and figures. Empty and error states are separate stories (they need different API responses)."
      >
        <div className="grid gap-6">
          <State label="Dashboard · loaded" className={cn(FRAME, 'flex h-[760px] flex-col')}>
            <DashboardClient />
          </State>
          <State label="Dashboard · loading" className={cn(FRAME, 'flex h-[760px] flex-col')}>
            <DashboardSkeleton />
          </State>
        </div>
      </Section>

      <Section
        title="Activity"
        description="/dashboard/activity: the change log (environments, simulations, forecasts, optimisations, schedules, datasets) grouped by day, with search, type and environment filters and pagination. The dashboard rail shows the compact feed."
      >
        <div className="grid gap-6">
          <State label="Activity page · loaded" className={cn(FRAME, 'flex h-[900px] flex-col')}>
            <ActivityClient />
          </State>
          <div className="grid gap-6 xl:grid-cols-2">
            <State label="Activity timeline · page (clock time, status, ref, context)">
              <ActivityTimeline items={activityFixture.slice(0, 5)} />
            </State>
            <State label="Activity timeline · compact (dashboard rail)" className="max-w-[360px]">
              <ActivityTimeline items={activityFixture.slice(0, 5)} compact />
            </State>
          </div>
          <State label="Activity page · loading" className={cn(FRAME, 'flex h-[560px] flex-col')}>
            <ActivitySkeleton />
          </State>
        </div>
      </Section>

      <Section
        title="Experiment panel"
        description="Building and community experiments: every saved run is a row with its target, status and KPIs; configurations that never ran stay listed."
      >
        <div className="grid gap-6">
          <State label="Experiment panel · rows with runs">
            <BuildingSimulationPanel {...panelProps} />
          </State>
          <State label="Experiment panel · row expanded">
            <BuildingSimulationPanel {...panelProps} />
          </State>
          <State label="Experiment panel · empty">
            <BuildingSimulationPanel visualizationHref="/environments/42/visualization" onClose={() => {}} />
          </State>
        </div>
      </Section>

      <Section
        title="Asset sizing recommendations"
        description="Suggested PV, storage, heat pump and EV capacities from building demand; existing assets mark a type Covered. API errors show inline, not as a toast."
      >
        <div className="grid gap-6 xl:grid-cols-2">
          <State label="Sizing · not run yet">
            <SizingRecommendations token="storybook-token" environmentId={SIZING_ENV.empty} existingAssets={SIZING_EXISTING_ASSETS} />
          </State>
          <State label="Sizing · loading">
            <SizingRecommendations token="storybook-token" environmentId={SIZING_ENV.loading} existingAssets={SIZING_EXISTING_ASSETS} />
          </State>
          <State label="Sizing · no buildings (422)">
            <SizingRecommendations token="storybook-token" environmentId={SIZING_ENV.noBuildings} existingAssets={SIZING_EXISTING_ASSETS} />
          </State>
          <State label="Sizing · API error (500)">
            <SizingRecommendations token="storybook-token" environmentId={SIZING_ENV.error} existingAssets={SIZING_EXISTING_ASSETS} />
          </State>
        </div>
        <State label="Sizing · with recommendations">
          <SizingRecommendations token="storybook-token" environmentId={SIZING_ENV.recommendations} existingAssets={SIZING_EXISTING_ASSETS} />
        </State>
      </Section>
    </div>
  ),
  play: async ({ canvasElement, step }) => {
    await step('Home: the newest solved run with its result and link', async () => {
      const group = within(within(canvasElement).getByRole('group', { name: 'Dashboard · loaded' }))
      await expect(await group.findByRole('heading', { level: 2, name: 'Community dispatch · Leidsche Rijn' })).toBeInTheDocument()
      // The link reads "Open run" until the result has loaded.
      await expect(await group.findByRole('link', { name: 'Open result' })).toHaveAttribute('href', '/optimization/run/322')
      await expect(group.getByText('Aggregator margin')).toBeInTheDocument()
    })
    await step('Activity page: entries grouped by day link into their own flows', async () => {
      const group = within(within(canvasElement).getByRole('group', { name: 'Activity page · loaded' }))
      // Day names depend on the clock (just after midnight nothing is "Today"), so count the groups.
      await expect((await group.findAllByRole('region')).length).toBeGreaterThan(1)
      await expect(group.getAllByRole('link', { name: 'PV day-ahead forecast · Leidsche Rijn' })[0]).toHaveAttribute(
        'href',
        '/forecasting/12/result/318',
      )
    })
    await step('Experiment panel: select a row and expand its details', () => expandPanelRow(canvasElement))
    await step('Sizing: recommendations table', async () => {
      const group = await fetchSizing(canvasElement, 'Sizing · with recommendations')
      await expect(await group.findByRole('table')).toBeInTheDocument()
    })
    await step('Sizing: request pending', async () => {
      await fetchSizing(canvasElement, 'Sizing · loading')
    })
    await step('Sizing: 422 detail shown inline', async () => {
      const group = await fetchSizing(canvasElement, 'Sizing · no buildings (422)')
      await expect(await group.findByText(/add at least one building/i)).toBeInTheDocument()
    })
    await step('Sizing: 500 shown inline', async () => {
      const group = await fetchSizing(canvasElement, 'Sizing · API error (500)')
      await expect(await group.findByText(/sizing engine unavailable/i)).toBeInTheDocument()
    })
  },
}

/** Overview forced to the light theme (the toolbar default is dark). */
export const OverviewLight: Story = { ...Overview, globals: { theme: 'light' } }

// ── Dashboard API states ──────────────────────────────────────────────────────

function DashboardPage({ children }: { children: ReactNode }) {
  return <div className="flex h-[900px] flex-col overflow-y-auto bg-(--surface-bg)">{children}</div>
}

/** Home's AI prompt with a long multi-line message: the field grows to a bound and scrolls, the bar keeps its width. */
export const HomePromptLongText: Story = {
  render: () => (
    <DashboardPage>
      <DashboardClient />
    </DashboardPage>
  ),
  play: async ({ canvasElement }) => {
    const input = await within(canvasElement).findByRole('textbox', { name: 'Ask the AI agent' })
    const bar = input.closest('form')!
    const rest = bar.getBoundingClientRect()
    await userEvent.type(input, Array.from({ length: 12 }, (_, i) => `Line ${i + 1} of a long question`).join('{Shift>}{Enter}{/Shift}'))
    const grown = bar.getBoundingClientRect()
    await expect(grown.height).toBeGreaterThan(rest.height)
    // Bounded: twelve lines do not make a twelve-line bar.
    await expect(grown.height).toBeLessThan(rest.height + 160)
    await expect(grown.width).toBe(rest.width)
  },
}

const modelStore = new AgentStore()
modelStore.applyFrameForTest({ t: 'ems', kind: 'model', model: codexModel })

/** Home's model picker lists what the connected agent offers. */
export const HomeModelPicker: Story = {
  render: () => (
    <AgentProvider store={modelStore}>
      <DashboardPage>
        <DashboardClient />
      </DashboardPage>
    </AgentProvider>
  ),
  play: async ({ canvasElement }) => {
    await userEvent.click(await within(canvasElement).findByRole('button', { name: 'Model: 6 Sol' }))
    await expect(await within(document.body).findByRole('menuitemradio', { name: /6 Sol/ })).toHaveAttribute('aria-checked', 'true')
  },
}

/** First run: no environments or runs. */
export const DashboardEmpty: Story = {
  parameters: { mockApi: { '/environments': [], '/experiments': [] } },
  render: () => (
    <DashboardPage>
      <DashboardClient />
    </DashboardPage>
  ),
}

/** Environments fail (502): Home says so and offers Retry. */
export const DashboardEnvironmentsError: Story = {
  parameters: {
    mockApi: {
      '/environments': { status: 502, body: { detail: 'Bad gateway' } },
      '/experiments': experimentsApiFixture,
    },
  },
  render: () => (
    <DashboardPage>
      <DashboardClient />
    </DashboardPage>
  ),
}

/** Activity page with an empty change log (a fresh workspace). */
export const ActivityEmpty: Story = {
  parameters: { mockApi: { '/activity': activityApiPage([]), '/environments': [] } },
  render: () => (
    <DashboardPage>
      <ActivityClient />
    </DashboardPage>
  ),
}

// ── Copy environment dialog ───────────────────────────────────────────────────

const copyEnvironmentDialog = <CopyEnvironmentDialog environment={environmentsFixture[0]} token="storybook-token" onClose={() => {}} />

export const CopyEnvironment: Story = {
  parameters: { mockApi: { '/environments': environmentsFixture[1] } },
  render: () => copyEnvironmentDialog,
}

/** The server refuses: the name stays and the reason is shown. */
export const CopyEnvironmentRefused: Story = {
  parameters: { mockApi: { '/environments': { status: 404, body: { detail: 'Environment not found' } } } },
  render: () => copyEnvironmentDialog,
  play: async () => {
    await userEvent.click(await screen.findByRole('button', { name: 'Make a copy' }))
    await screen.findByText('Environment not found')
  },
}

// ── New environment dialog ────────────────────────────────────────────────────

const createEnvironment = <CreateProjectEnvModal onClose={() => {}} token="storybook-token" />
const createEnvironmentApi = { '/environments': environmentsFixture[0] }

export const CreateEnvironment: Story = {
  parameters: { mockApi: createEnvironmentApi },
  render: () => createEnvironment,
}

export const CreateEnvironmentFilled: Story = {
  parameters: { mockApi: createEnvironmentApi },
  render: () => createEnvironment,
  play: async () => {
    await userEvent.type(await screen.findByLabelText('Environment name'), 'Amersfoort Vathorst LEC')
    await userEvent.type(
      screen.getByLabelText('Environment description'),
      '320 households, 900 kWp PV on school roofs, community battery of 1 MWh.',
    )
  },
}

/** Submitting without a name shows the inline validation error. */
export const CreateEnvironmentValidationError: Story = {
  parameters: { mockApi: createEnvironmentApi },
  render: () => createEnvironment,
  play: async () => {
    await userEvent.click(await screen.findByRole('button', { name: /create environment/i }))
  },
}

/** Backend rejects the request: error banner with status + detail. */
export const CreateEnvironmentSubmitError: Story = {
  parameters: {
    mockApi: { '/environments': { status: 409, body: { detail: 'An environment named "Leidsche Rijn LEC" already exists.' } } },
  },
  render: () => createEnvironment,
  play: async () => {
    await userEvent.type(await screen.findByLabelText('Environment name'), 'Leidsche Rijn LEC')
    await userEvent.click(screen.getByRole('button', { name: /create environment/i }))
    await screen.findByText(/already exists/i)
  },
}

// ── Create simulation dialog ──────────────────────────────────────────────────

/** Default draft: scenario and battery fields, advanced options collapsed. */
export const CreateScenario: Story = {
  render: () => <DashboardCreateScenarioModal open onClose={() => {}} onCreate={() => {}} />,
}

/** Editing an existing simulation row. */
export const CreateScenarioEditExisting: Story = {
  render: () => (
    <DashboardCreateScenarioModal
      open
      onClose={() => {}}
      onCreate={() => {}}
      initialDraft={{
        ...DEFAULT_SIMULATION_DRAFT,
        description: 'Leidsche Rijn · PV 1.5 · BESS 400',
        year: '2025',
        pvFactor: '1.50',
        batteryCapacity: '400.00',
        batteryRate: '200.00',
        powerContract: '300.00',
      }}
    />
  ),
}

/** Advanced options disclosure expanded. */
export const CreateScenarioAdvanced: Story = {
  render: CreateScenario.render,
  play: async () => {
    await userEvent.click(await screen.findByRole('button', { name: /advanced options/i }))
  },
}

/** Retrofit package picked from the toggle group: the chosen package becomes the checked item. */
export const CreateScenarioRetrofitOpen: Story = {
  render: CreateScenario.render,
  play: async () => {
    const group = await screen.findByRole('radiogroup', { name: 'Retrofit package' })
    const advanced = within(group).getByRole('radio', { name: 'Advanced' })
    await userEvent.click(advanced)
    await expect(advanced).toHaveAttribute('aria-checked', 'true')
    await expect(within(group).getByRole('radio', { name: 'Basecase' })).toHaveAttribute('aria-checked', 'false')
  },
}

// ── Run simulation dialog ─────────────────────────────────────────────────────

/** Keeps `config` controlled like the building panel does. */
function RunSimulation({
  selectedCount = 2,
  config = RUN_CONFIG,
  isRunning = false,
  progress = 0,
}: {
  selectedCount?: number
  config?: RunSimulationConfig
  isRunning?: boolean
  progress?: number
}) {
  const [value, setValue] = useState(config)
  return (
    <DashboardRunSimulationModal
      open
      selectedCount={selectedCount}
      config={value}
      onChange={setValue}
      progress={progress}
      isRunning={isRunning}
      onClose={() => {}}
      onRun={() => {}}
      onStop={() => {}}
    />
  )
}

export const RunSimulationConfigure: Story = { render: () => <RunSimulation /> }

export const RunSimulationSingle: Story = { render: () => <RunSimulation selectedCount={1} /> }

/** Run disabled: no KPI selected. */
export const RunSimulationNoKpis: Story = {
  render: () => <RunSimulation config={{ algorithm: 'Rule-Based', selectedKpis: [] }} />,
}

/** Runner in progress: status banner, progress and Stop action. */
export const RunSimulationRunning: Story = { render: () => <RunSimulation isRunning progress={64} /> }

export const RunSimulationJustStarted: Story = { render: () => <RunSimulation isRunning progress={2} /> }
