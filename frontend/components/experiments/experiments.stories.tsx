import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { MOCK_PENDING } from '../../.storybook/harness'
import type { ReactNode } from 'react'
import { fn } from 'storybook/test'
import { Euro, Gauge, Sun, TrendingDown } from '@/components/ui/solar-icons'
import { Text } from '@/components/ui'
import AccuracyChart from './accuracy-chart'
import { ExperimentCard } from './experiment-card'
import { ExperimentList } from './experiment-list'
import { ExperimentWizard } from './experiment-wizard'
import { ExperimentsClient } from './experiments-client'
import ModelComparisonTable from './model-comparison-table'
import { ResultView } from './result-view'
import { ResultsKpiCard } from './results-kpi-card'
import { ExecutionLog } from '@/components/forecasting/results/execution-log'
import { StepAlgorithms } from './wizard-steps/step-algorithms'
import { StepBuilding } from './wizard-steps/step-building'
import { StepDataset } from './wizard-steps/step-dataset'
import { StepEngine } from './wizard-steps/step-engine'
import { StepEnvironment, type MetaLearnConfig } from './wizard-steps/step-environment'
import { StepKpis } from './wizard-steps/step-kpis'
import { StepScope } from './wizard-steps/step-scope'
import { StepService } from './wizard-steps/step-service'
import {
  AggregatorSubstationChart,
  BuildingDispatchChart,
  ForecastChart,
  OptimizationDispatchChart,
  OptimizationResultsChart,
} from './results-chart'
import {
  accuracySeries,
  aggregatorSeries,
  buildingDispatch,
  buildingNames,
  completedForecast,
  completedOptimisation,
  datasets,
  dispatchSeries,
  engines,
  forecastAlgorithms,
  forecastKpis,
  forecastModels,
  metalearnDatasets,
  optimisationAlgorithms,
  optimisationKpis,
  environments,
  experimentApiRows,
  experiments,
  forecastSeries,
  modelComparison,
  optimisationResults,
  runLogLines,
  seedWizardDraft,
  wizardEnvironments,
  wizardMockApi,
} from './__fixtures__/experiments'

/* Same comparison URL, state picked by the bearer token of each table instance. */
function comparisonByToken(_url: string, init?: RequestInit) {
  const auth = (init?.headers as Record<string, string> | undefined)?.Authorization ?? ''
  if (auth.endsWith('pending')) return MOCK_PENDING
  if (auth.endsWith('error')) return { status: 500, body: { detail: 'Comparison worker unavailable' } }
  if (auth.endsWith('no-winner')) {
    return {
      ...modelComparison,
      best_model: null,
      models: modelComparison.models.map(m => ({ ...m, smape: null, mae: null, rmse: null, r2: null, status: 'placeholder' })),
    }
  }
  return modelComparison
}

/* Specific keys first: the harness resolves the first substring match. */
const overviewMockApi = {
  '/experiments/42/accuracy': accuracySeries,
  '/experiments/43/accuracy': accuracySeries.map(p => ({ ...p, smape: null, mae: null, count: 0 })),
  '/experiments/44/accuracy': { status: 500, body: { detail: 'Accuracy service unavailable' } },
  '/experiments/45/accuracy': MOCK_PENDING,
  '/experiments/models/comparison': comparisonByToken,
  '/api/v1/experiments': experimentApiRows,
  ...wizardMockApi,
  '/environments': environments,
}

const METALEARN: MetaLearnConfig = {
  datasetName: metalearnDatasets[0]?.name ?? null,
  buildings: [],
  profileMap: {},
  randomSeed: 42,
  simulationStartTimeStep: 0,
  simulationEndTimeStep: 95,
  episodeTimeSteps: 96,
  secondsPerTimeStep: 900,
}

const datasetHandlers = {
  onChange: fn(),
  onTargetColumnChange: fn(),
  onBaselineColumnChange: fn(),
  onCovariateColumnsChange: fn(),
  onForecastHorizonChange: fn(),
  onForecastHorizonStepsChange: fn(),
  onWeatherSourceChange: fn(),
}

const handlers = { onOpen: fn(), onEdit: fn(), onDelete: fn(), onDuplicate: fn() }

function Section({ index, title, description, children }: { index: string; title: string; description: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-4">
      <div>
        <Text variant="eyebrow">{index} / {title}</Text>
        <Text size="sm" tone="soft" className="mt-1">{description}</Text>
      </div>
      {children}
    </section>
  )
}

function StateLabel({ children }: { children: ReactNode }) {
  return <Text variant="eyebrow" tone="muted" className="mb-2">{children}</Text>
}

const meta: Meta = {
  title: 'Features/Experiments',
  parameters: { layout: 'fullscreen', mockApi: overviewMockApi },
  beforeEach: () => sessionStorage.removeItem('wizard_draft'),
}

export default meta
type Story = StoryObj

export const Overview: Story = {
  render: () => (
    <div className="mx-auto flex max-w-7xl flex-col gap-12 bg-(--surface-canvas) p-6 md:p-10">
      <div>
        <Text variant="eyebrow" tone="brand">Features / Experiments</Text>
        <Text as="h1" variant="display" className="mt-2">Forecasting & optimisation experiments</Text>
        <Text tone="soft" className="mt-2 max-w-[70ch]">
          Run records, results KPIs, charts, execution logs and model benchmarks. The configuration wizard and the
          full page shell have their own stories.
        </Text>
      </div>

      <Section index="01" title="Experiment records" description="Toolbar, framed table with DataPagination and a card grid view (List / LayoutGrid toggle top-right). Status uses Badge status.">
        <ExperimentList experiments={experiments} {...handlers} />
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <div>
            <StateLabel>Empty</StateLabel>
            <ExperimentList experiments={[]} {...handlers} />
          </div>
          <div className="flex flex-col gap-2">
            <StateLabel>Card rows · completed / running / failed</StateLabel>
            {experiments.slice(0, 3).map(e => (
              <ExperimentCard key={e.id} experiment={e} {...handlers} />
            ))}
          </div>
        </div>
      </Section>

      <Section index="02" title="Results KPIs" description="ResultsKpiCard wraps CardStat; `tone` colours the figure and icon tile by quality or metric family.">
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          <ResultsKpiCard label="Energy cost" value="18 420" unit="€" sub="Import minus export income" icon={Euro} />
          <ResultsKpiCard label="Self-sufficiency" value="62.4" unit="%" icon={Sun} tone="yellow" />
          <ResultsKpiCard label="Peak reduction" value="21.8" unit="%" icon={TrendingDown} tone="warning" />
          <ResultsKpiCard label="MAPE" value="26.4" unit="%" sub="Lower is better" icon={Gauge} tone="danger" />
        </div>
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <div>
            <StateLabel>Result view · metrics</StateLabel>
            <ResultView experiment={completedForecast} />
          </div>
          <div>
            <StateLabel>Result view · no results yet</StateLabel>
            <ResultView experiment={{ ...completedForecast, results: null }} />
          </div>
        </div>
      </Section>

      <Section index="03" title="Result charts" description="Forecast, optimisation KPIs and dispatch charts with their empty states.">
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
          <ForecastChart data={forecastSeries} allData={forecastSeries} />
          <ForecastChart data={[]} allData={[]} />
          <OptimizationResultsChart
            perAlgorithm={optimisationResults.perAlgorithm ?? {}}
            kpiIds={['total_cost_eur', 'self_sufficiency_pct', 'peak_reduction_pct']}
          />
          <OptimizationResultsChart
            perAlgorithm={{ milp_dispatch: { status: 'error', kpis: {}, error: 'Infeasible: transformer limit 400 kW' } }}
            kpiIds={['total_cost_eur']}
          />
          <OptimizationDispatchChart data={dispatchSeries} />
          <AggregatorSubstationChart data={aggregatorSeries} />
        </div>
        <BuildingDispatchChart buildingData={buildingDispatch} buildingNames={buildingNames} />
      </Section>

      <Section index="04" title="Execution log" description="Terminal log: timestamps, level colours, sticky auto-scroll, copy; live cursor and waiting state before the first event.">
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <ExecutionLog logs={runLogLines} />
          <ExecutionLog logs={[]} live />
        </div>
      </Section>

      <Section index="05" title="Model benchmarks" description="Model comparison table (data, no benchmark winner, loading, error) and the ChartCard-based accuracy chart (data, empty, loading, error).">
        <ModelComparisonTable token="storybook-token" />
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
          <div>
            <StateLabel>No benchmark winner</StateLabel>
            <ModelComparisonTable token="no-winner" />
          </div>
          <div>
            <StateLabel>Loading</StateLabel>
            <ModelComparisonTable token="pending" />
          </div>
          <div>
            <StateLabel>Error</StateLabel>
            <ModelComparisonTable token="error" />
          </div>
        </div>
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
          <AccuracyChart experimentId={42} />
          <AccuracyChart experimentId={43} days={7} />
          <AccuracyChart experimentId={45} />
          <AccuracyChart experimentId={44} />
        </div>
      </Section>

      <Section index="06" title="Wizard steps" description="Every configuration step as rendered inside the wizard dialog, in its key states.">
        <div className="grid grid-cols-1 gap-8 lg:grid-cols-2">
          <div><StateLabel>Service · unselected</StateLabel><StepService value={null} onChange={fn()} /></div>
          <div><StateLabel>Service · optimisation</StateLabel><StepService value="optimisation" onChange={fn()} /></div>
          <div>
            <StateLabel>Dataset · configured forecast</StateLabel>
            <StepDataset
              datasets={datasets}
              value={11}
              service="forecasting"
              targetColumn="load_kw"
              baselineColumn={null}
              covariateColumns={['temperature_c', 'irradiance_wm2']}
              forecastHorizonDays={60}
              forecastHorizonSteps={96}
              {...datasetHandlers}
            />
          </div>
          <div>
            <StateLabel>Dataset · no datasets</StateLabel>
            <StepDataset
              datasets={[]}
              value={null}
              service="optimisation"
              targetColumn={null}
              baselineColumn={null}
              covariateColumns={[]}
              forecastHorizonDays={60}
              forecastHorizonSteps={null}
              {...datasetHandlers}
            />
          </div>
          <div>
            <StateLabel>Environment · selected</StateLabel>
            <StepEnvironment
              environments={wizardEnvironments}
              value={5}
              metalearn={METALEARN}
              datasets={metalearnDatasets}
              datasetsLoading={false}
              datasetsError={false}
              onRetryDatasets={fn()}
              onChange={fn()}
              onMetalearnChange={fn()}
              onAutoSelectDataset={fn()}
            />
          </div>
          <div className="flex flex-col gap-8">
            <div>
              <StateLabel>Environment · datasets loading</StateLabel>
              <StepEnvironment
                environments={wizardEnvironments.slice(0, 1)}
                value={null}
                metalearn={{ ...METALEARN, datasetName: null }}
                datasets={[]}
                datasetsLoading
                datasetsError={false}
                onRetryDatasets={fn()}
                onChange={fn()}
                onMetalearnChange={fn()}
                onAutoSelectDataset={fn()}
              />
            </div>
            <div>
              <StateLabel>Environment · datasets error</StateLabel>
              <StepEnvironment
                environments={wizardEnvironments.slice(0, 1)}
                value={null}
                metalearn={{ ...METALEARN, datasetName: null }}
                datasets={[]}
                datasetsLoading={false}
                datasetsError
                onRetryDatasets={fn()}
                onChange={fn()}
                onMetalearnChange={fn()}
                onAutoSelectDataset={fn()}
              />
            </div>
          </div>
          <div><StateLabel>Scope · community with LECs</StateLabel><StepScope value="lec" onChange={fn()} lecId={null} onLecChange={fn()} environmentId={5} token="storybook-token" /></div>
          <div>
            <StateLabel>Building · selected</StateLabel>
            <StepBuilding
              environmentId={5}
              value={[21]}
              token="storybook-token"
              onChange={fn()}
              enforceDatasetCapacity={false}
              datasetBuildingCount={null}
              datasetName={null}
              datasetProfiles={null}
              profileMap={{}}
              onAssignProfile={fn()}
            />
          </div>
          <div><StateLabel>Engine · selected</StateLabel><StepEngine engines={engines} value={engines[0]?.id ?? null} onChange={fn()} /></div>
          <div><StateLabel>Engine · none available</StateLabel><StepEngine engines={[]} value={null} onChange={fn()} /></div>
          <div>
            <StateLabel>Algorithms · pre-trained models</StateLabel>
            <StepAlgorithms
              algorithms={forecastAlgorithms}
              value={[forecastAlgorithms[0]?.id ?? '']}
              onChange={fn()}
              availableModels={forecastModels}
              onModelSelectionChange={fn()}
            />
          </div>
          <div>
            <StateLabel>Algorithms · optimisation, no price CSV</StateLabel>
            <StepAlgorithms algorithms={optimisationAlgorithms} value={[]} onChange={fn()} priceFileAttached={false} buildingCount={50} />
          </div>
          <div><StateLabel>KPIs · forecasting selected</StateLabel><StepKpis kpis={forecastKpis} value={forecastKpis.slice(0, 2).map(k => k.id)} onChange={fn()} /></div>
          <div><StateLabel>KPIs · optimisation none selected</StateLabel><StepKpis kpis={optimisationKpis} value={[]} onChange={fn()} /></div>
        </div>
      </Section>
    </div>
  ),
}

/** Full page: header with New experiment, stat cards (total / completed / in progress / failed) and records. */
export const ExperimentsPage: Story = {
  render: () => <ExperimentsClient token="storybook-token" />,
}

/** Configuration wizard (modal) opened on the forecasting dataset step. */
export const Wizard: Story = {
  beforeEach: () => seedWizardDraft({
    step: 2,
    name: 'Amsterdam-Noord day-ahead load',
    service: 'forecasting',
    datasetId: 11,
    targetColumn: 'load_kw',
    covariateColumns: ['temperature_c', 'irradiance_wm2'],
    forecastHorizonSteps: 96,
  }),
  render: () => (
    <ExperimentWizard open onClose={fn()} environments={wizardEnvironments} token="storybook-token" />
  ),
}

/** Wizard on the optimisation Building step (scope → buildings mapping). */
export const WizardOptimisationBuilding: Story = {
  beforeEach: () => seedWizardDraft({
    step: 4,
    service: 'optimisation',
    environmentId: 5,
    scope: 'building',
    buildingIds: [21],
    scopeDerivedBuildings: true,
  }),
  render: () => (
    <ExperimentWizard open onClose={fn()} environments={wizardEnvironments} token="storybook-token" />
  ),
}

/** Wizard editing an existing optimisation run. */
export const WizardEdit: Story = {
  render: () => (
    <ExperimentWizard
      open
      onClose={fn()}
      environments={wizardEnvironments}
      token="storybook-token"
      editingExperiment={completedOptimisation}
    />
  ),
}

/** Wizard when the engines reference data fails to load. */
export const WizardReferenceDataError: Story = {
  parameters: { mockApi: { '/engines': { status: 500, body: { detail: 'boom' } } } },
  render: () => (
    <ExperimentWizard open onClose={fn()} environments={wizardEnvironments} token="storybook-token" />
  ),
}

/** Accuracy chart without a session token (signed-out message). */
export const AccuracySignedOut: Story = {
  parameters: { session: null },
  render: () => (
    <div className="max-w-4xl p-6">
      <AccuracyChart experimentId={42} />
    </div>
  ),
}
