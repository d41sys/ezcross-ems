import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import type { ReactNode } from 'react'
import { ReactFlowProvider } from '@xyflow/react'
import { expect, fireEvent, fn, userEvent, within } from 'storybook/test'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue, Text } from '@/components/ui'
import { MOCK_PENDING } from '../../.storybook/harness'
import { AIDecisionOverride, OverrideHistory } from './ai-decision-override'
import { AlgorithmComparisonDashboard } from './algorithm-comparison-dashboard'
import { AlgorithmFilterBar, FilterSection } from './algorithm-filter-bar'
import { ComparisonTable } from './comparison-table'
import { ComplianceDashboard } from './compliance-dashboard'
import { DispatchHeatmap } from './dispatch-heatmap'
import { ExplanationPanel } from './explanation-panel'
import { OverlaidTimeSeriesChart } from './overlaid-time-series-chart'
import { P2PTransactionGraph } from './p2p-transaction-graph'
import { ParameterDiffView } from './parameter-diff-view'
import { ParetoFrontierPlot } from './pareto-frontier-plot'
import { ShapChart } from './shap-chart'
import { ShapExplanationPanel } from './shap-explanation-panel'
import { SmartAlgorithmSelector } from './smart-algorithm-selector'
import { StrategyPanel } from './strategy-panel'
import { WhatIfPanel } from './what-if-panel'
import { ConfidenceIntervalDisclaimer, InlineXAIDisclaimer, XAIDisclaimerBanner } from './xai-disclaimer'
import {
  DISPATCH_ASSETS,
  HOURS_24,
  algorithmSeries,
  dispatchHeatmapData,
  p2pLecs,
  p2pTransactions,
  paretoPoints,
  shapFeatureImportance,
  shapTopFeatures,
} from './__fixtures__/charts'
import {
  AVAILABLE_ALGORITHMS,
  SIMULATION_ID,
  algorithmResults,
  comparisonResponse,
  complianceReport,
  hourExplanation,
  parameterComparisons,
  shapSummary,
} from './__fixtures__/panels'
import {
  SCENARIO_ID,
  buildings,
  counterfactualResult,
  createdStrategy,
  lecs,
  recommendation,
  whatIfBaseScenario,
} from './__fixtures__/strategy'

/** Simulation ids that map to failing / pending fixtures, so states can sit side by side. */
const PENDING_SIM = 44
const ERROR_SIM = 45

const mockApi = {
  [`/simulations/${PENDING_SIM}/`]: MOCK_PENDING,
  [`/simulations/${ERROR_SIM}/`]: { status: 500, body: { detail: 'Service unavailable — solver pool exhausted' } },
  [`/simulations/${SIMULATION_ID}/compare`]: comparisonResponse,
  [`/simulations/${SIMULATION_ID}/explain/18`]: hourExplanation(18, 0.92),
  '/recommendation': recommendation,
  '/compliance-report': complianceReport,
  '/compliance-checklist': complianceReport.compliance_checklist,
  '/explanations/summary': shapSummary,
  [`/scenarios/${SCENARIO_ID}/strategies`]: createdStrategy,
}

const OVERRIDE = {
  algorithmRecommendation: 'Discharge 1 MWh BESS at 250 kW (17:00–20:00)',
  rationale: 'Day-ahead price peaks at 162 €/MWh; discharging avoids 312 kWh of grid import.',
  simulationId: SIMULATION_ID,
}

function Section({ index, title, description, children }: { index: string; title: string; description: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <Text variant="eyebrow">
          {index} / {title}
        </Text>
        <Text size="sm" tone="soft" className="max-w-[70ch]">
          {description}
        </Text>
      </div>
      {children}
    </section>
  )
}

function Frame({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <Text as="span" variant="eyebrow" className="text-eyebrow-sm">
        {label}
      </Text>
      {children}
    </div>
  )
}

const meta: Meta = {
  title: 'Features/Optimization',
  parameters: { layout: 'fullscreen', mockApi },
}

export default meta
type Story = StoryObj

export const Overview: Story = {
  render: () => (
    <div className="mx-auto flex max-w-7xl flex-col gap-12 bg-(--surface-canvas) p-6 md:p-10">
      <div className="flex flex-col gap-2">
        <Text variant="eyebrow" tone="brand">
          Features / Optimization
        </Text>
        <Text as="h1" variant="display">
          Algorithm selection, comparison & explainability
        </Text>
        <Text tone="soft" className="max-w-[70ch]">
          Strategy setup, solver comparison, XAI evidence and EU AI Act oversight. Interactive states (runs, dialogs,
          recommendations) are the stories below the overview.
        </Text>
      </div>

      <Section index="01" title="Comparison" description="Run several solvers on one simulation and rank the results.">
        <AlgorithmComparisonDashboard simulationId={SIMULATION_ID} availableAlgorithms={AVAILABLE_ALGORITHMS} />
        <div className="grid gap-6 lg:grid-cols-2">
          <Frame label="Table · selectable">
            <ComparisonTable results={algorithmResults} onSelectAlgorithm={fn()} selectedAlgorithms={new Set(['milp'])} />
          </Frame>
          <Frame label="Table · empty">
            <ComparisonTable results={[]} />
          </Frame>
        </div>
        <Frame label="Filter bar (Toolbar)">
          <AlgorithmFilterBar
            onClearAll={fn()}
            filters={[
              { id: 'country', label: 'Country', value: 'NL', onRemove: fn() },
              { id: 'type', label: 'Type', value: 'MILP', onRemove: fn() },
            ]}
          >
            <FilterSection label="Algorithm family">
              <Select defaultValue="all">
                <SelectTrigger className="w-48" aria-label="Algorithm family">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All families</SelectItem>
                  <SelectItem value="milp">Mathematical programming</SelectItem>
                  <SelectItem value="rl">Reinforcement learning</SelectItem>
                </SelectContent>
              </Select>
            </FilterSection>
          </AlgorithmFilterBar>
        </Frame>
        <div className="grid gap-6 lg:grid-cols-2">
          <ParameterDiffView parameters={parameterComparisons} algorithms={['milp', 'sac', 'ppo']} />
          <ParameterDiffView
            title="Shared scenario parameters"
            algorithms={['milp', 'sac']}
            parameters={parameterComparisons.filter((p) => p.parameter === 'grid_limit_kw' || p.parameter === 'heat_pump_cop')}
          />
        </div>
      </Section>

      <Section index="02" title="Setup" description="Choose an algorithm, define a strategy, and probe counterfactuals.">
        <div className="grid gap-6 lg:grid-cols-2">
          <Frame label="Recommendation · initial">
            <SmartAlgorithmSelector simulationId={SIMULATION_ID} onSelect={fn()} />
          </Frame>
          <Frame label="What-if">
            <WhatIfPanel simulationId={SIMULATION_ID} baseScenario={whatIfBaseScenario} onGenerateCounterfactual={fn(async () => counterfactualResult)} />
          </Frame>
          <Frame label="Strategy">
            <StrategyPanel scenarioId={SCENARIO_ID} token="storybook-token" buildings={buildings} lecs={lecs} onSuccess={fn()} />
          </Frame>
          <Frame label="Strategy · no buildings or communities">
            <StrategyPanel scenarioId={SCENARIO_ID} token="storybook-token" buildings={[]} lecs={[]} onSuccess={fn()} />
          </Frame>
        </div>
      </Section>

      <Section index="03" title="Charts" description="Every chart sits in ChartCard with a DS Legend, including loading, error and empty states.">
        <div className="grid gap-6 lg:grid-cols-2">
          <ParetoFrontierPlot points={paretoPoints} />
          <ParetoFrontierPlot points={[]} title="Pareto Frontier — no completed runs" />
          <DispatchHeatmap data={dispatchHeatmapData} assets={DISPATCH_ASSETS.slice(0, 2)} title="Dispatch schedule" />
          <DispatchHeatmap data={[]} title="Dispatch schedule — no run selected" />
          <OverlaidTimeSeriesChart algorithms={algorithmSeries.slice(0, 3)} hours={HOURS_24} title="Grid import — baseline vs optimized" yAxisLabel="Power (kW)" showConfidenceIntervals />
          <OverlaidTimeSeriesChart algorithms={[]} hours={HOURS_24} title="No algorithms selected" />
        </div>
        <ReactFlowProvider>
          <P2PTransactionGraph lecs={p2pLecs} transactions={p2pTransactions} onLecClick={fn()} />
        </ReactFlowProvider>
      </Section>

      <Section index="04" title="Explainability" description="SHAP drivers, hourly explanations and the correlation-not-causation notices.">
        <div className="grid gap-6 lg:grid-cols-2">
          <ShapChart featureImportance={shapFeatureImportance} topFeatures={shapTopFeatures} algorithm="MILP" computationTime={3.42} />
          <div className="flex flex-col gap-6">
            <ShapChart featureImportance={{}} topFeatures={[]} algorithm="MILP" loading />
            <ShapChart featureImportance={{}} topFeatures={[]} algorithm="MILP" error="SHAP computation timed out after 120 s" />
          </div>
          <ShapExplanationPanel simulationId={SIMULATION_ID} algorithm="MILP" token="storybook-token" />
          <div className="flex flex-col gap-6">
            <ShapExplanationPanel simulationId={PENDING_SIM} algorithm="MILP" token="storybook-token" />
            <ShapExplanationPanel simulationId={ERROR_SIM} algorithm="MILP" token="storybook-token" />
          </div>
          <ExplanationPanel simulationId={SIMULATION_ID} currentHour={18} dispatchData={dispatchHeatmapData} />
          <div className="flex flex-col gap-4">
            <XAIDisclaimerBanner />
            <XAIDisclaimerBanner variant="compact" />
            <ConfidenceIntervalDisclaimer algorithmName="SAC" runCount={5} />
            <div className="flex items-center gap-3">
              <Text as="span" size="sm" weight="medium">
                Feature importance (SHAP)
              </Text>
              <InlineXAIDisclaimer />
            </div>
          </div>
        </div>
      </Section>

      <Section index="05" title="Oversight" description="Human override (EU AI Act Art. 14) and the compliance report with loading and error states.">
        <div className="grid gap-6 lg:grid-cols-2">
          <div className="flex flex-col gap-4">
            <AIDecisionOverride {...OVERRIDE} onOverride={fn(async () => {})} />
            <AIDecisionOverride {...OVERRIDE} rationale={undefined} onOverride={fn(async () => {})} />
          </div>
          <OverrideHistory
            overrides={[
              { id: 1, timestamp: '2026-06-14T17:05:00Z', userName: 'Jana De Vos', originalRecommendation: 'Discharge BESS 250 kW', reason: 'Reserve capacity for evening frequency containment bid' },
              { id: 2, timestamp: '2026-06-15T06:40:00Z', userName: 'Anders Lindqvist', originalRecommendation: 'Heat pump setpoint 45 °C', reason: 'School occupancy earlier than forecast' },
            ]}
          />
        </div>
        <ComplianceDashboard simulationId={SIMULATION_ID} />
        <div className="grid gap-6 lg:grid-cols-2">
          <ComplianceDashboard simulationId={PENDING_SIM} />
          <ComplianceDashboard simulationId={ERROR_SIM} />
        </div>
      </Section>
    </div>
  ),
}

const page = (children: ReactNode) => <div className="mx-auto max-w-5xl p-8">{children}</div>

const click = (name: RegExp): NonNullable<Story['play']> => async ({ canvasElement }) => {
  await userEvent.click(await within(canvasElement).findByRole('button', { name }))
}

/* ── Comparison dashboard ── */
const dashboard = (simulationId: number) => () =>
  page(<AlgorithmComparisonDashboard simulationId={simulationId} availableAlgorithms={AVAILABLE_ALGORITHMS} />)

export const ComparisonResults: Story = {
  name: 'Comparison: Results',
  render: dashboard(SIMULATION_ID),
  play: async (ctx) => {
    await click(/run comparison/i)(ctx)
    await expect(await within(ctx.canvasElement).findByRole('table', { name: /algorithm comparison results/i })).toBeVisible()
  },
}
export const ComparisonRunning: Story = { name: 'Comparison: Running', render: dashboard(PENDING_SIM), play: click(/run comparison/i) }
export const ComparisonError: Story = { name: 'Comparison: Error', render: dashboard(ERROR_SIM), play: click(/run comparison/i) }
export const ComparisonSignedOut: Story = {
  name: 'Comparison: Signed Out',
  render: dashboard(SIMULATION_ID),
  parameters: { session: { expires: '2099-01-01T00:00:00.000Z', user: { name: 'Guest' } } },
}

/* ── Hourly explanation ── */
const explanation = () => page(<ExplanationPanel simulationId={SIMULATION_ID} currentHour={18} dispatchData={dispatchHeatmapData} />)

export const ExplanationExplained: Story = { name: 'Explanation: Explained', render: explanation, play: click(/explain hour/i) }
export const ExplanationLowConfidence: Story = {
  name: 'Explanation: Low Confidence',
  render: explanation,
  parameters: { mockApi: { ...mockApi, [`/simulations/${SIMULATION_ID}/explain/18`]: hourExplanation(18, 0.64) } },
  play: click(/explain hour/i),
}
export const ExplanationLoading: Story = { name: 'Explanation: Loading', render: explanation, parameters: { apiPending: true }, play: click(/explain hour/i) }

/* ── Smart recommendation ── */
const selector = (selectedAlgorithm?: string) => () =>
  page(<SmartAlgorithmSelector simulationId={SIMULATION_ID} onSelect={fn()} selectedAlgorithm={selectedAlgorithm} />)

export const RecommendationShown: Story = { name: 'Recommendation: Shown', render: selector(), play: click(/get smart recommendation/i) }
export const RecommendationRationale: Story = {
  name: 'Recommendation: Rationale Expanded',
  render: selector('sac'),
  play: async (ctx) => {
    await click(/get smart recommendation/i)(ctx)
    await click(/show rationale/i)(ctx)
  },
}
export const RecommendationAnalyzing: Story = {
  name: 'Recommendation: Analyzing',
  render: selector(),
  parameters: { apiPending: true },
  play: click(/get smart recommendation/i),
}

/* ── Strategy, what-if, override ── */
export const StrategyValidationError: Story = {
  name: 'Strategy: Validation Error',
  render: () => page(<StrategyPanel scenarioId={SCENARIO_ID} token="storybook-token" buildings={buildings} lecs={lecs} onSuccess={fn()} />),
  play: click(/add strategy/i),
}

export const WhatIfResults: Story = {
  name: 'What-If: Results',
  render: () => page(<WhatIfPanel simulationId={SIMULATION_ID} baseScenario={whatIfBaseScenario} onGenerateCounterfactual={fn(async () => counterfactualResult)} />),
  play: async ({ canvasElement }) => {
    const battery = canvasElement.querySelector<HTMLInputElement>('input[type="range"][aria-labelledby="battery-capacity-label"]')
    if (!battery) throw new Error('battery slider not found')
    fireEvent.change(battery, { target: { value: '20' } })
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: /generate counterfactual/i }))
    await expect(await canvas.findByRole('region', { name: /counterfactual results/i })).toBeVisible()
  },
}

export const OverrideDialog: Story = {
  name: 'Override: Dialog Open',
  render: () => page(<AIDecisionOverride {...OVERRIDE} onOverride={fn(async () => {})} />),
  play: async ({ canvasElement }) => {
    await userEvent.click(await within(canvasElement).findByRole('button', { name: /override decision/i }))
    const body = within(canvasElement.ownerDocument.body)
    await userEvent.type(await body.findByLabelText(/reason for override/i), 'Reserve BESS capacity for the evening FCR-D bid.')
  },
}
