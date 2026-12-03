import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { expect, fn, userEvent, within } from 'storybook/test'
import { SimulationsClient } from './simulations-client'
import { SimulationsTable, type SimulationRecord } from './simulations-table'
import { SimulationsFormDialog } from './simulations-form-dialog'
import {
  ENV_ID,
  scenarios,
  simulationsMockApi,
} from './__fixtures__/simulations'
import { Card, CardContent, CardHeader, CardTitle, Text } from '@/components/ui'

const SAMPLE_RECORDS: SimulationRecord[] = [
  {
    id: 1001,
    name: 'NL — Amsterdam-Noord baseline',
    status: 'COMPLETED',
    algorithm: 'RULE_BASED',
    pvFactor: 1.0,
    bessFactor: 1.0,
    horizonHours: 168,
    selfConsumption: 0.712,
    selfSufficiency: 0.438,
    createdAt: '2026-06-03T09:00:00Z',
    completedAt: '2026-06-03T09:02:14Z',
    viewHref: `/environments/${ENV_ID}/visualization`,
  },
  {
    id: 1101,
    name: 'SE — Uppsala heat pumps + 1 MWh BESS',
    status: 'COMPLETED',
    algorithm: 'MILP',
    pvFactor: 1.0,
    bessFactor: 2.0,
    horizonHours: 168,
    selfConsumption: 0.853,
    selfSufficiency: 0.612,
    createdAt: '2026-06-08T09:00:00Z',
    completedAt: '2026-06-08T09:05:42Z',
    viewHref: `/environments/${ENV_ID}/visualization`,
  },
  {
    id: 1102,
    name: 'SE — Uppsala heat pumps + 1 MWh BESS',
    status: 'RUNNING',
    algorithm: 'MILP',
    pvFactor: 1.2,
    bessFactor: 2.0,
    horizonHours: 168,
    createdAt: '2026-06-14T09:00:00Z',
  },
  {
    id: 1201,
    name: 'BE — Gent-Zuid PV 450 kWp',
    status: 'FAILED',
    algorithm: 'MILP',
    pvFactor: 2.0,
    bessFactor: 0.5,
    horizonHours: 168,
    errorMessage: 'Solver infeasible: grid limit 630 kW violated at hour 18',
    createdAt: '2026-06-11T09:00:00Z',
  },
  {
    id: 1202,
    name: 'BE — Gent-Zuid PV 450 kWp',
    status: 'PENDING',
    algorithm: 'MILP',
    pvFactor: 1.5,
    bessFactor: 1.5,
    horizonHours: 168,
    createdAt: '2026-06-15T09:00:00Z',
  },
]

const meta: Meta<typeof SimulationsClient> = {
  title: 'Features/Simulations',
  component: SimulationsClient,
  args: { envId: ENV_ID },
  parameters: {
    layout: 'fullscreen',
    mockApi: simulationsMockApi,
  },
}

export default meta
type Story = StoryObj<typeof SimulationsClient>

export const Overview: Story = {
  render: () => (
    <div className="min-h-screen bg-(--surface-canvas) p-6 md:p-10 space-y-12 max-w-7xl mx-auto">
      <div>
        <Text variant="eyebrow" tone="brand">
          Features / Experiments
        </Text>
        <Text as="h1" variant="display" className="mt-2">
          Experiment Runs & Optimization Engine
        </Text>
        <Text tone="soft" className="mt-2 max-w-[70ch]">
          Scenario-driven simulation manager evaluating energy system KPIs (self-consumption,
          self-sufficiency), parametric PV/battery factors, and dispatch logs across European environments.
        </Text>
      </div>

      {/* ── 01. Complete Environment Simulations Shell ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow">01 / Simulations Client Page</Text>
          <Text size="sm" tone="soft" className="mt-0.5">
            Full dashboard route with PageHeader, status badge breakdown, and interactive table.
          </Text>
        </div>
        <Card className="p-6">
          <SimulationsClient envId={ENV_ID} />
        </Card>
      </section>

      {/* ── 02. Shared Table Component ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow">02 / Shared SimulationsTable Component</Text>
          <Text size="sm" tone="soft" className="mt-0.5">
            Standalone table component showing status badges, numeric KPI values, durations, and deep links.
          </Text>
        </div>
        <Card className="p-6">
          <SimulationsTable
            simulations={SAMPLE_RECORDS}
            onNewSimulation={fn()}
          />
        </Card>
      </section>

      {/* ── 03. Form Dialog Preview ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow">03 / Configuration Form Anatomy</Text>
          <Text size="sm" tone="soft" className="mt-0.5">
            Parametric inputs with numeric units (x factor, h horizon), scenario picker, and modal footer.
          </Text>
        </div>
        <Card className="p-6 max-w-xl">
          <CardHeader>
            <CardTitle className="text-base">New Experiment Parameter Structure</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4 text-sm text-(--text-soft)">
            <Text size="sm">
              The dialog allows configuring PV factor, battery capacity multiplier, horizon hours,
              and target evaluation year against any active environment scenario.
            </Text>
          </CardContent>
        </Card>
      </section>

      {/* ── 04. Edge & Empty States ── */}
      <section className="space-y-4">
        <div>
          <Text variant="eyebrow">04 / Empty & Loading States</Text>
          <Text size="sm" tone="soft" className="mt-0.5">
            Dashed empty state with quick-start action and skeleton table loading preset.
          </Text>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <Card className="p-6">
            <SimulationsTable
              simulations={[]}
              onNewSimulation={fn()}
              emptyTitle="No experiments yet"
              emptyDescription="Run an experiment to evaluate self-consumption and battery performance."
            />
          </Card>
          <Card className="p-6">
            <SimulationsTable
              simulations={SAMPLE_RECORDS}
              loading
            />
          </Card>
        </div>
      </section>
    </div>
  ),
}

export const CreateSimulationDialog: Story = {
  name: 'New Experiment Modal',
  render: () => (
    <SimulationsFormDialog
      envId={ENV_ID}
      scenarios={scenarios}
      token="storybook-token"
      onClose={fn()}
      onCreated={fn()}
    />
  ),
}

const submitDialog: NonNullable<Story['play']> = async ({ canvasElement }) => {
  const body = within(canvasElement.ownerDocument.body)
  await userEvent.click(await body.findByRole('button', { name: /run experiment/i }))
}

export const CreateSimulationQueuing: Story = {
  name: 'New Experiment: Queuing',
  parameters: { apiPending: true },
  render: CreateSimulationDialog.render,
  play: async (context) => {
    await submitDialog(context)
    const body = within(context.canvasElement.ownerDocument.body)
    await expect(await body.findByText('Queuing…')).toBeVisible()
  },
}

/** No scenarios yet: the dialog auto-creates a default scenario, then the strategy call fails. */
export const CreateSimulationServerError: Story = {
  name: 'New Experiment: Server Error',
  parameters: {
    mockApi: {
      '/strategies': { status: 500, body: { detail: 'Strategy service unavailable' } },
    },
  },
  render: () => (
    <SimulationsFormDialog
      envId={ENV_ID}
      scenarios={[]}
      token="storybook-token"
      onClose={fn()}
      onCreated={fn()}
    />
  ),
  play: async (context) => {
    await submitDialog(context)
    const body = within(context.canvasElement.ownerDocument.body)
    // The API's `detail` is shown as the reason.
    await expect(await body.findByRole('alert')).toHaveTextContent('Strategy service unavailable')
  },
}
