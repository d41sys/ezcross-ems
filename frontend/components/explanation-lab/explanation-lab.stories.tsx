'use client'

import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { useState } from 'react'
import { expect, fn, userEvent, within } from 'storybook/test'
import type { ExplanationSelection } from '@/types/explanation-artifact'
import { Card, Text } from '@/components/ui'
import { ExplanationLab } from './explanation-lab'
import { GuidedAnswer } from './guided-answer'
import { GuidedToolbar } from './guided-toolbar'
import { CohortFilter } from './cohort-filter'
import { EvidencePanel } from './evidence-panel'
import { EvidenceAgentThread } from './evidence-agent-thread'
import { DriverRanking } from './driver-ranking'
import { FeatureTimeHeatmap } from './feature-time-heatmap'
import { LinkedTimeSeries } from './linked-time-series'
import { OptimisationEvidence } from './optimisation-evidence'
import { ExplanationDataTable } from './explanation-data-table'
import { QualityPanel } from './quality-panel'
import { CounterfactualReview } from './counterfactual-review'
import { DispatchChart } from './dispatch-chart'
import {
  FORECAST_EXPERIMENT_ID,
  OPTIMISATION_EXPERIMENT_ID,
  dispatchDay,
  driftOptimisationArtifact,
  emptyForecastArtifact,
  emptyOptimisationArtifact,
  errorForecastArtifact,
  errorOptimisationArtifact,
  failAll,
  failedArtifact,
  forecastArtifact,
  forecastBlocks,
  forecastMockApi,
  forecastSelection,
  guidedSelection,
  loadingForecastArtifact,
  loadingOptimisationArtifact,
  noBaselineForecastArtifact,
  optimisationArtifact,
  optimisationBlocks,
  optimisationMockApi,
  queuedArtifact,
  residualsBlock,
  stateMockApi,
  undatedResidualsBlock,
} from './__fixtures__/explanation'

function Section({ title, description, children }: { title: string; description: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-0.5">
        <Text variant="eyebrow" tone="muted">{title}</Text>
        <Text size="sm" tone="soft">{description}</Text>
      </div>
      {children}
    </div>
  )
}

function State({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col">
      <Text variant="eyebrow" tone="muted" className="mb-2 block">{label}</Text>
      {children}
    </div>
  )
}

const sampleProposal = {
  id: 1,
  parameter_changes: { solar_capacity_kw: 600, bess_kwh: 350 },
  held_fixed: { grid_import_limit_kw: 250 },
  constraints: { max_curtailment_pct: 5 },
  state: 'proposed',
  content_hash: 'abc123hash',
  version: 2,
}

const optimisationSelection: ExplanationSelection = { ...forecastSelection, target: 'total_cost_eur' }

function InteractiveCohortFilter() {
  const [selected, setSelected] = useState<string | null>('high_error')
  return (
    <CohortFilter selected={selected} onSelect={setSelected} residuals={residualsBlock} />
  )
}

function InteractiveGuidedToolbar() {
  const [selection, setSelection] = useState<ExplanationSelection>(guidedSelection)
  return <GuidedToolbar selection={selection} onSelectionChange={setSelection} workload="forecasting" />
}

const meta: Meta<typeof ExplanationLab> = {
  title: 'Features/Explanation Lab',
  component: ExplanationLab,
  parameters: {
    layout: 'fullscreen',
    mockApi: { ...forecastMockApi, ...optimisationMockApi, ...stateMockApi },
  },
  args: {
    artifacts: [forecastArtifact],
    experimentId: FORECAST_EXPERIMENT_ID,
  },
}

export default meta
type Story = StoryObj<typeof ExplanationLab>

export const Overview: Story = {
  // The full gallery is for visual review. The focused stories below exercise its interactions.
  tags: ['!test'],
  render: () => (
    <div className="flex flex-col gap-10 p-8">
      <div>
        <Text variant="display" tone="default">Explanation Lab</Text>
        <Text size="sm" tone="muted" className="mt-1">
          Grounded XAI explanations for forecasting and optimisation experiments: guided task-oriented narratives, interactive feature attribution, and solver evidence.
        </Text>
      </div>

      <Section
        title="Guided question answers"
        description="Clean document-style answers translating model math into operational decisions for energy managers — every question per workload, plus the no-evidence fallback."
      >
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
          <State label="Forecasting — What drove this?">
            <GuidedAnswer selection={guidedSelection} artifact={forecastArtifact} experimentId={FORECAST_EXPERIMENT_ID} />
          </State>
          <State label="Forecasting — Why vs baseline?">
            <GuidedAnswer selection={{ ...guidedSelection, scope: 'baseline' }} artifact={forecastArtifact} experimentId={FORECAST_EXPERIMENT_ID} />
          </State>
          <State label="Forecasting — Where unreliable?">
            <GuidedAnswer selection={{ ...guidedSelection, scope: 'reliability' }} artifact={forecastArtifact} experimentId={FORECAST_EXPERIMENT_ID} />
          </State>
          <State label="Forecasting — What if?">
            <GuidedAnswer selection={{ ...guidedSelection, scope: 'counterfactual' }} artifact={forecastArtifact} experimentId={FORECAST_EXPERIMENT_ID} />
          </State>
          <State label="Optimisation — What drives the cost?">
            <GuidedAnswer selection={guidedSelection} artifact={optimisationArtifact} experimentId={OPTIMISATION_EXPERIMENT_ID} />
          </State>
          <State label="Optimisation — Which limits bind?">
            <GuidedAnswer selection={{ ...guidedSelection, scope: 'baseline' }} artifact={optimisationArtifact} experimentId={OPTIMISATION_EXPERIMENT_ID} />
          </State>
          <State label="Optimisation — How close to optimal?">
            <GuidedAnswer selection={{ ...guidedSelection, scope: 'counterfactual' }} artifact={optimisationArtifact} experimentId={OPTIMISATION_EXPERIMENT_ID} />
          </State>
          <State label="Optimisation — Flexibility headroom?">
            <GuidedAnswer selection={{ ...guidedSelection, scope: 'reliability' }} artifact={optimisationArtifact} experimentId={OPTIMISATION_EXPERIMENT_ID} />
          </State>
          <State label="Forecasting — no covariates (What drove this?)">
            <GuidedAnswer selection={guidedSelection} artifact={emptyForecastArtifact} experimentId={FORECAST_EXPERIMENT_ID} />
          </State>
          <State label="Forecasting — no reference forecast (Why vs baseline?)">
            <GuidedAnswer selection={{ ...guidedSelection, scope: 'baseline' }} artifact={noBaselineForecastArtifact} experimentId={FORECAST_EXPERIMENT_ID} />
          </State>
          <State label="Blocks failed to load (endpoints 500)">
            <GuidedAnswer selection={guidedSelection} artifact={errorForecastArtifact} experimentId={FORECAST_EXPERIMENT_ID} />
          </State>
        </div>
      </Section>

      <Section
        title="Guided toolbar & question selection"
        description="Segmented ToggleGroup controllers allowing quick switching between operational questions; hidden in expert mode."
      >
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card className="p-4">
            <State label="Forecasting workload questions">
              <GuidedToolbar selection={guidedSelection} onSelectionChange={fn()} workload="forecasting" />
            </State>
          </Card>
          <Card className="p-4">
            <State label="Optimisation workload questions">
              <GuidedToolbar selection={{ ...guidedSelection, scope: 'baseline' }} onSelectionChange={fn()} workload="optimisation" />
            </State>
          </Card>
          <Card className="p-4">
            <State label="Interactive (click a question)">
              <InteractiveGuidedToolbar />
            </State>
          </Card>
          <Card className="p-4">
            <State label="Expert mode (pills hidden)">
              <GuidedToolbar selection={{ ...guidedSelection, mode: 'expert' }} onSelectionChange={fn()} workload="forecasting" />
            </State>
          </Card>
        </div>
      </Section>

      <Section
        title="Full Explanation Lab shells"
        description="Complete view shells integrating the toolbar, evidence rail, and interactive inspection modules."
      >
        <div className="flex flex-col gap-6">
          <div className="overflow-hidden rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-5">
            <Text variant="eyebrow" tone="muted" className="mb-3 block">Forecasting Lab (Guided mode)</Text>
            <ExplanationLab
              artifacts={[forecastArtifact]}
              experimentId={FORECAST_EXPERIMENT_ID}
            />
          </div>
          <div className="overflow-hidden rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-5">
            <Text variant="eyebrow" tone="muted" className="mb-3 block">Optimisation Lab (Guided mode)</Text>
            <ExplanationLab
              artifacts={[optimisationArtifact]}
              experimentId={OPTIMISATION_EXPERIMENT_ID}
            />
          </div>
        </div>
      </Section>

      <Section
        title="Linked forecast vs actual"
        description="7-day hourly forecast against actuals with the P10–P90 band, filtered by the selected cohort."
      >
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <State label="All hours">
            <LinkedTimeSeries selection={forecastSelection} artifact={forecastArtifact} />
          </State>
          <State label="Weekend cohort">
            <LinkedTimeSeries selection={{ ...forecastSelection, cohort: 'weekend' }} artifact={forecastArtifact} />
          </State>
          <State label="High-error cohort">
            <LinkedTimeSeries selection={{ ...forecastSelection, cohort: 'high_error' }} artifact={forecastArtifact} />
          </State>
          <State label="Empty (no residual series)">
            <LinkedTimeSeries selection={forecastSelection} artifact={emptyForecastArtifact} />
          </State>
          <State label="Loading">
            <LinkedTimeSeries selection={forecastSelection} artifact={loadingForecastArtifact} />
          </State>
          <State label="Error (block endpoints 500)">
            <LinkedTimeSeries selection={forecastSelection} artifact={errorForecastArtifact} />
          </State>
        </div>
      </Section>

      <Section
        title="Driver ranking"
        description="Top covariate drivers as a BarList; cohort selection falls back to the global ranking."
      >
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2 xl:grid-cols-3">
          <State label="SHAP ranking">
            <DriverRanking selection={forecastSelection} artifact={forecastArtifact} />
          </State>
          <State label="Cohort selected (weekend)">
            <DriverRanking selection={{ ...forecastSelection, cohort: 'weekend' }} artifact={forecastArtifact} />
          </State>
          <State label="Empty">
            <DriverRanking selection={forecastSelection} artifact={emptyForecastArtifact} />
          </State>
          <State label="Loading">
            <DriverRanking selection={forecastSelection} artifact={loadingForecastArtifact} />
          </State>
          <State label="Error (endpoint 500)">
            <DriverRanking selection={forecastSelection} artifact={errorForecastArtifact} />
          </State>
        </div>
      </Section>

      <Section
        title="Feature × hour attribution heatmap"
        description="Hourly association strength for the top six covariates."
      >
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2 xl:grid-cols-3">
          <State label="Hourly attribution">
            <FeatureTimeHeatmap selection={forecastSelection} artifact={forecastArtifact} />
          </State>
          <State label="Cohort selected (summer)">
            <FeatureTimeHeatmap selection={{ ...forecastSelection, cohort: 'summer' }} artifact={forecastArtifact} />
          </State>
          <State label="Empty">
            <FeatureTimeHeatmap selection={forecastSelection} artifact={emptyForecastArtifact} />
          </State>
          <State label="Loading">
            <FeatureTimeHeatmap selection={forecastSelection} artifact={loadingForecastArtifact} />
          </State>
          <State label="Error (endpoint 500)">
            <FeatureTimeHeatmap selection={forecastSelection} artifact={errorForecastArtifact} />
          </State>
        </div>
      </Section>

      <Section
        title="Optimisation solver evidence"
        description="Expert optimisation workspace: reconciliation check, cost terms and constraint slack side by side at one height, dispatch schedule."
      >
        <div className="grid grid-cols-1 gap-8">
          <State label="Reconciled">
            <OptimisationEvidence artifact={optimisationArtifact} experimentId={OPTIMISATION_EXPERIMENT_ID} />
          </State>
          <State label="Reconciliation drift">
            <OptimisationEvidence artifact={driftOptimisationArtifact} experimentId={OPTIMISATION_EXPERIMENT_ID} />
          </State>
          <State label="Empty">
            <OptimisationEvidence artifact={emptyOptimisationArtifact} experimentId={OPTIMISATION_EXPERIMENT_ID} />
          </State>
          <State label="Loading">
            <OptimisationEvidence artifact={loadingOptimisationArtifact} experimentId={OPTIMISATION_EXPERIMENT_ID} />
          </State>
          <State label="Error (block endpoints 500)">
            <OptimisationEvidence artifact={errorOptimisationArtifact} experimentId={OPTIMISATION_EXPERIMENT_ID} />
          </State>
        </div>
      </Section>

      <Section
        title="Dispatch schedule"
        description="24 h demand, PV, grid import and BESS charge/discharge on the shared energy time-series chart."
      >
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <State label="Day-ahead schedule">
            <DispatchChart data={dispatchDay} />
          </State>
          <State label="Compact (180 px)">
            <DispatchChart data={dispatchDay} height={180} />
          </State>
          <State label="Net load only (no per-asset split)">
            <DispatchChart data={dispatchDay.map(d => ({ ...d, pv: 0, battery: 0, gridImport: d.demand }))} />
          </State>
          <State label="Empty">
            <DispatchChart data={[]} />
          </State>
        </div>
      </Section>

      <Section
        title="Cohort filter"
        description="Inline segmented control of the expert workspace: real per-cohort hour counts; cohorts without hours (winter in a June window) or without calendar dates are disabled and the reason is written under the control."
      >
        <div className="flex flex-col gap-6">
          <State label="All hours">
            <CohortFilter selected={null} onSelect={fn()} residuals={residualsBlock} />
          </State>
          <State label="Weekend selected">
            <CohortFilter selected="weekend" onSelect={fn()} residuals={residualsBlock} />
          </State>
          <State label="Interactive">
            <InteractiveCohortFilter />
          </State>
          <State label="No residuals computed">
            <CohortFilter selected={null} onSelect={fn()} residuals={null} />
          </State>
          <State label="Rows without calendar dates">
            <CohortFilter selected={null} onSelect={fn()} residuals={undatedResidualsBlock} />
          </State>
        </div>
      </Section>

      <Section
        title="Evidence drawer & assistant"
        description="Content of the “Ask the evidence” drawer: grounded assistant with suggested prompts, and the provenance of every computed block."
      >
        <div className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-3">
          <State label="Evidence panel — forecasting">
            <EvidencePanel selection={forecastSelection} artifact={forecastArtifact} blocks={forecastBlocks} />
          </State>
          <State label="Evidence panel — optimisation">
            <EvidencePanel selection={optimisationSelection} artifact={optimisationArtifact} blocks={optimisationBlocks} />
          </State>
          <State label="Evidence panel — no blocks">
            <EvidencePanel selection={forecastSelection} artifact={forecastArtifact} blocks={[]} />
          </State>
          <State label="Assistant — intro (forecasting)">
            <EvidenceAgentThread selection={forecastSelection} artifact={forecastArtifact} blocks={forecastBlocks} />
          </State>
          <State label="Assistant — intro (optimisation)">
            <EvidenceAgentThread selection={optimisationSelection} artifact={optimisationArtifact} blocks={optimisationBlocks} />
          </State>
          <State label="Assistant — no evidence">
            <EvidenceAgentThread selection={forecastSelection} artifact={forecastArtifact} blocks={[]} />
          </State>
        </div>
      </Section>

      <Section
        title="Quality & counterfactual review"
        description="Accuracy metrics against target, and the counterfactual proposal awaiting a run."
      >
        <div className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-4">
          <State label="Quality — within target">
            <QualityPanel artifact={forecastArtifact} units="kW" />
          </State>
          <State label="Quality — degraded model">
            <QualityPanel
              artifact={{
                ...forecastArtifact,
                quality_summary: {
                  mae: { value: 31.4, direction: 'lower_is_better' },
                  rmse: { value: 42.9, direction: 'lower_is_better' },
                  coverage_p10_p90: { value: 0.61, direction: 'higher_is_better' },
                  mape: { value: 18.7, direction: 'lower_is_better' },
                },
              }}
              units="kW"
            />
          </State>
          <State label="Quality — no metrics">
            <QualityPanel artifact={{ ...forecastArtifact, quality_summary: null }} />
          </State>
          <State label="Counterfactual — proposed">
            <CounterfactualReview proposal={sampleProposal} onRun={fn()} />
          </State>
          <State label="Counterfactual — nothing held fixed">
            <CounterfactualReview proposal={{ ...sampleProposal, held_fixed: {} }} onRun={fn()} />
          </State>
          <State label="Counterfactual — completed (no run action)">
            <CounterfactualReview proposal={{ ...sampleProposal, state: 'completed' }} onRun={fn()} />
          </State>
          <State label="Counterfactual — no proposal">
            <div className="rounded-lg border border-dashed border-(--border-subtle) p-4">
              <CounterfactualReview proposal={null} onRun={fn()} />
              <Text size="sm" tone="soft">Renders nothing without a proposal.</Text>
            </div>
          </State>
        </div>
      </Section>

      <Section
        title="Computed explanation blocks"
        description="Framed table listing every computed block with kind, units and provenance."
      >
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
          <State label="Forecast blocks">
            <ExplanationDataTable blocks={forecastBlocks} />
          </State>
          <State label="Optimisation blocks">
            <ExplanationDataTable blocks={optimisationBlocks} />
          </State>
          <State label="Empty">
            <ExplanationDataTable blocks={[]} />
          </State>
        </div>
      </Section>
    </div>
  ),
}

/** Expert forecasting: the inline cohort filter re-filters the linked chart; empty cohorts are disabled. */
export const ForecastExpert: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('radio', { name: 'Expert' }))
    // June validation window: no winter hours, so Winter cannot be picked.
    await expect(await canvas.findByRole('radio', { name: /^Winter/ })).toBeDisabled()
    await userEvent.click(await canvas.findByRole('radio', { name: /^Weekends/ }))
    // 8–14 June 2026 holds one weekend: 48 hourly steps.
    await expect(await canvas.findByText('Weekends · 48 steps')).toBeInTheDocument()
  },
}

/** Guided → "Ask the evidence" opens the drawer; a suggested prompt is answered from the residuals block. */
export const AskTheEvidence: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('button', { name: 'Ask the evidence' }))
    const drawer = within(await within(canvasElement.ownerDocument.body).findByRole('dialog', { name: 'Evidence assistant' }))
    await userEvent.click(await drawer.findByRole('button', { name: 'Which hours miss the most?' }))
    await expect(await drawer.findByText(/The hours of day with the largest average miss are/)).toBeInTheDocument()
  },
}

/** Expert optimisation: objective decomposition, per-building margin and constraint slack charts. */
export const OptimisationExpert: Story = {
  args: { artifacts: [optimisationArtifact], experimentId: OPTIMISATION_EXPERIMENT_ID },
  parameters: { mockApi: optimisationMockApi },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('radio', { name: 'Expert' }))
    await expect(await canvas.findByText(/Reconciled: per-term sum matches/)).toBeInTheDocument()
  },
}

/** Assistant Q&A grounded in the driver ranking, then a suggested prompt answered from residuals. */
export const AnsweredDriversQuestion: Story = {
  render: () => (
    <div className="max-w-md p-6">
      <EvidenceAgentThread
        selection={forecastSelection}
        artifact={forecastArtifact}
        blocks={forecastBlocks}
      />
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.type(canvas.getByRole('textbox', { name: 'Ask the evidence assistant' }), 'Which feature drives the load most?')
    await userEvent.click(canvas.getByRole('button', { name: 'Ask' }))
    await expect(await canvas.findByText(/temperature 2m \(0\.61\)/)).toBeInTheDocument()
    await userEvent.click(canvas.getByRole('button', { name: 'How does it compare to the baseline?' }))
    await expect(await canvas.findByText(/for the baseline — \d+% lower error/)).toBeInTheDocument()
  },
}

/** Assistant Q&A grounded in optimisation constraints. */
export const OptimisationAssistant: Story = {
  render: () => (
    <div className="max-w-md p-6">
      <EvidenceAgentThread
        selection={{ ...forecastSelection, target: 'total_cost_eur' }}
        artifact={optimisationArtifact}
        blocks={optimisationBlocks}
      />
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.type(canvas.getByRole('textbox', { name: 'Ask the evidence assistant' }), 'Which constraints are binding?')
    await userEvent.click(canvas.getByRole('button', { name: 'Ask' }))
    await expect(await canvas.findByText(/2 of 6 constraints are binding/)).toBeInTheDocument()
  },
}

/** Provenance panel expanded to list every computed block. */
export const ProvenanceExpanded: Story = {
  render: () => (
    <div className="max-w-md p-6">
      <EvidencePanel
        selection={forecastSelection}
        artifact={forecastArtifact}
        blocks={forecastBlocks}
      />
    </div>
  ),
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: /Evidence provenance/ }))
  },
}

/** Provenance expanded with no computed blocks (former EvidenceRail NoBlocks play). */
export const ProvenanceNoBlocks: Story = {
  render: () => (
    <div className="max-w-md p-6">
      <EvidencePanel selection={forecastSelection} artifact={forecastArtifact} blocks={[]} />
    </div>
  ),
  play: ProvenanceExpanded.play,
}

const runCounterfactual = fn()

/** Running a proposed counterfactual: the button switches to its loading state and fires `onRun` once. */
export const CounterfactualRunning: Story = {
  render: () => (
    <div className="max-w-md p-6">
      <CounterfactualReview proposal={sampleProposal} onRun={runCounterfactual} />
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: 'Run counterfactual' }))
    await expect(runCounterfactual).toHaveBeenCalledWith(2, 'abc123hash', expect.stringMatching(/^cf-1-run-/))
    await expect(canvas.getByRole('button', { name: /Running/ })).toBeDisabled()
  },
}

/** Dispatch schedule disclosure expanded in guided answer. */
export const OptimisationDispatchExpanded: Story = {
  render: () => (
    <div className="max-w-3xl p-6">
      <GuidedAnswer
        selection={{ ...guidedSelection, scope: 'reliability' }}
        artifact={optimisationArtifact}
        experimentId={OPTIMISATION_EXPERIMENT_ID}
      />
    </div>
  ),
  parameters: { mockApi: optimisationMockApi },
  play: async ({ canvasElement }) => {
    await userEvent.click(await within(canvasElement).findByRole('button', { name: /Dispatch schedule/ }))
  },
}

export const Generating: Story = {
  args: { artifacts: [queuedArtifact], generating: true, onGenerate: fn(async () => {}) },
}

export const GenerationError: Story = {
  args: {
    artifacts: [failedArtifact],
    onGenerate: fn(async () => {}),
    generationError: 'Explanation job failed: SHAP explainer timed out after 600 s.',
  },
}

export const NoArtifacts: Story = {
  args: { artifacts: [], onGenerate: fn(async () => {}) },
}

export const BlocksUnavailable: Story = {
  parameters: { mockApi: failAll(forecastMockApi) },
}
