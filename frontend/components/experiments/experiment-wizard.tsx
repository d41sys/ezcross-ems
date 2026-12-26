// digires-ds-escape: Experiment wizard dialog composition with design-system tokens.
'use client'

import { useReducer, useEffect, useRef, useState, useMemo, useCallback, startTransition } from 'react'
import { useRouter } from 'next/navigation'
import { ArrowLeft, ArrowRight, Play, X } from '@/components/ui/solar-icons'
import { StepService }     from './wizard-steps/step-service'
import { StepEnvironment } from './wizard-steps/step-environment'
import { StepScope }       from './wizard-steps/step-scope'
import { StepBuilding }    from './wizard-steps/step-building'
import { StepEngine }      from './wizard-steps/step-engine'
import { StepDataset }     from './wizard-steps/step-dataset'
import { StepAlgorithms }  from './wizard-steps/step-algorithms'
import { StepKpis }        from './wizard-steps/step-kpis'
import type { MetaLearnConfig } from './wizard-steps/step-environment'
import { Button, Dialog, DialogContent, DialogTitle, Alert, Input, Stepper, Text, type Phase } from '@/components/ui'
import { useFocusTrap } from '@/hooks'
import {
  getEngines, getAlgorithms, getKpis, createExperiment, getMetaLearnDatasets, getMetaLearnBuildings,
  type Engine, type Algorithm, type KpiOption, type ServiceType,
  type OptimizationScope, type Experiment, type MetaLearnDatasetSummary,
} from '@/lib/api/experiments'
import { getDatasets, type Dataset } from '@/lib/api/datasets'
import { getForecastModels, type ForecastModel } from '@/lib/api/models'
import { getEnvironment, getBuildings, getLecs } from '@/lib/api/environments'
import type { EnvironmentMetadata } from '@/lib/environment-metadata'
import { COVARIATE_PRESETS } from './covariate-presets'
// ── Step definitions ──────────────────────────────────────────────────────────

type StepId =
  | 'service'
  | 'dataset'
  | 'environment'
  | 'scope'
  | 'building'
  | 'engine'
  | 'algorithms'
  | 'kpis'

const STEP_LABEL: Record<StepId, string> = {
  service:     'Service',
  dataset:     'Dataset',
  environment: 'Environment',
  scope:       'Scope',
  building:    'Building',
  engine:      'Engine',
  algorithms:  'Algorithms',
  kpis:        'KPIs',
}


const STEP_DESCRIPTION: Record<StepId, string> = {
  service:     'Choose whether to predict energy demand or plan optimal dispatch.',
  dataset:     'Pick a historical CSV, configure the forecast target column, and choose how many days ahead to forecast.',
  environment: 'Select the environment, its dataset/challenge, and simulation settings for this run.',
  scope:       'Define how broadly the optimiser should look — building, community, or whole environment.',
  building:    'Choose one or more buildings to include in the optimisation.',
  engine:      'Pick the ML engine that will execute the experiment.',
  algorithms:  'Select one or more solver algorithms to compare in this run.',
  kpis:        'Choose which performance metrics to compute and display in results.',
}

const PRETRAINED_FORECAST_MODEL_IDS: Record<string, string> = {
  tide: 'innova-tide-load-v1',
  lstm: 'innova-lstm-load-v1',
  gru: 'innova-gru-load-v1',
  xgboost: 'innova-xgboost-load-v1',
}

function getStepIds(service: ServiceType | null, engineId: string | null, scope: OptimizationScope | null): StepId[] {
  if (service === 'forecasting') return ['service', 'dataset', 'engine', 'algorithms', 'kpis']
  if (service === 'optimisation') {
    const steps: StepId[] = ['service', 'environment', 'scope']
    if (scope !== null) steps.push('building')
    steps.push('engine', 'algorithms')
    return [...steps, 'kpis']
  }
  // before service is chosen — show forecasting path as preview
  return ['service', 'dataset', 'engine', 'algorithms', 'kpis']
}

type _WizardPhase = { label: string; stepIds: StepId[] }

function getPhases(service: ServiceType | null): Phase[] {
  if (service === 'forecasting') return [
    { label: 'Type',  stepIds: ['service'] },
    { label: 'Data',  stepIds: ['dataset'] },
    { label: 'Model', stepIds: ['engine', 'algorithms'] },
    { label: 'KPIs',  stepIds: ['kpis'] },
  ]
  if (service === 'optimisation') return [
    { label: 'Type',  stepIds: ['service'] },
    { label: 'Setup', stepIds: ['environment', 'scope', 'building'] },
    { label: 'Model', stepIds: ['engine', 'algorithms'] },
    { label: 'KPIs',  stepIds: ['kpis'] },
  ]
  return [
    { label: 'Type',  stepIds: ['service'] },
    { label: 'Setup', stepIds: ['dataset', 'environment', 'scope', 'building'] },
    { label: 'Model', stepIds: ['engine', 'algorithms'] },
    { label: 'KPIs',  stepIds: ['kpis'] },
  ]
}



// ── State ─────────────────────────────────────────────────────────────────────

interface WizardState {
  step: number
  name: string
  service: ServiceType | null
  environmentId: number | null
  scope: OptimizationScope | null
  lecId: number | null
  buildingIds: number[]
  engineId: string | null
  datasetId: number | null
  targetColumn: string | null
  baselineColumn: string | null
  covariateColumns: string[]
  forecastHorizonDays: number
  forecastHorizonSteps: number | null
  validationWindowDays: number
  algorithmIds: string[]
  kpiIds: string[]
  modelSelection: Record<string, string>
  weatherSource: 'off' | 'open_meteo' | 'csv'
  metalearn: MetaLearnConfig
  /** True once Step 4's pre-selection was derived from a LEC/All scope —
   *  a restored draft must not re-run the derivation on top of it. */
  scopeDerivedBuildings: boolean
}

type WizardAction =
  | { type: 'SET_STEP'; step: number }
  | { type: 'SET_NAME'; name: string }
  | { type: 'SET_SERVICE'; service: ServiceType }
  | { type: 'SET_SCOPE'; scope: OptimizationScope }
  | { type: 'SET_LEC'; id: number | null }
  | { type: 'SET_ENV'; id: number }
  | { type: 'SET_BUILDINGS'; ids: number[] }
  | { type: 'SET_ENGINE'; id: string }
  | { type: 'SET_DATASET'; id: number }
  | { type: 'SET_TARGET_COLUMN'; column: string | null }
  | { type: 'SET_BASELINE_COLUMN'; column: string | null }
  | { type: 'SET_COVARIATE_COLUMNS'; columns: string[] }
  | { type: 'SET_FORECAST_HORIZON'; days: number }
  | { type: 'SET_FORECAST_HORIZON_STEPS'; steps: number | null }
  | { type: 'SET_VALIDATION_WINDOW'; days: number }
  | { type: 'SET_ALGORITHMS'; ids: string[] }
  | { type: 'SET_KPIS'; ids: string[] }
  | { type: 'SET_MODEL_SELECTION'; algorithmId: string; modelId: string | null }
  | { type: 'SET_WEATHER_SOURCE'; source: 'off' | 'open_meteo' | 'csv' }
  | { type: 'SET_METALEARN_CONFIG'; config: MetaLearnConfig }
  | { type: 'SET_METALEARN_DATASET_AUTO'; name: string }
  | { type: 'SET_METALEARN_BUILDINGS_AUTO'; names: string[] }
  | { type: 'SET_METALEARN_PROFILE'; buildingName: string; profile: string | null }
  | { type: 'RESET' }

const INITIAL_METALEARN: MetaLearnConfig = {
  datasetName: null,
  buildings: [],
  profileMap: {},
  randomSeed: 42,
  simulationStartTimeStep: 0,
  // Reference notebook recipe: one full day (96 × 900s = 24h) per episode.
  simulationEndTimeStep: 95,
  episodeTimeSteps: 96,
  secondsPerTimeStep: 900,
}
const INITIAL: WizardState = {
  step: 1, name: '', service: null, environmentId: null,
  scope: null, lecId: null, buildingIds: [], engineId: null,
  datasetId: null, targetColumn: null, baselineColumn: null, covariateColumns: [],
  forecastHorizonDays: 60,
  forecastHorizonSteps: null,
  validationWindowDays: 60,
  algorithmIds: [], kpiIds: [],
  modelSelection: {},
  weatherSource: 'off',
  metalearn: INITIAL_METALEARN,
  scopeDerivedBuildings: false,
}

const DRAFT_KEY = 'wizard_draft'
const WIZARD_DIALOG_CLASS = 'experiment-wizard-performance left-0 top-0 h-screen max-h-none w-screen max-w-none translate-x-0 translate-y-0 overflow-hidden rounded-none border-none bg-transparent p-4 shadow-none [contain:layout_paint] [isolation:isolate]'
const WIZARD_PANEL_CLASS = 'h-full w-full overflow-hidden rounded-lg bg-(--surface-bg) shadow-float'
const WIZARD_SCROLL_CLASS = 'scrollbar-y-visible flex-1 overscroll-contain px-6 pb-4 pt-3 [contain:layout_paint]'

function initState(): WizardState {
  if (typeof window === 'undefined') return INITIAL
  try {
    const saved = sessionStorage.getItem(DRAFT_KEY)
    return saved ? (JSON.parse(saved) as WizardState) : INITIAL
  } catch { return INITIAL }
}

function stateFromExperiment(exp: Experiment): WizardState {
  return {
    ...INITIAL,
    name:                exp.name,
    service:             exp.service,
    environmentId:       exp.environmentId || null,
    scope:               exp.optimizationScope ?? null,
    lecId:               exp.lecId ?? null,
    buildingIds:         exp.buildingIds ?? [],
    scopeDerivedBuildings: (exp.buildingIds ?? []).length > 0,
    engineId:            exp.engineId,
    datasetId:           exp.datasetId,
    targetColumn:        exp.targetColumn,
    baselineColumn:      exp.baselineColumn ?? null,
    covariateColumns:    exp.covariateColumns,
    forecastHorizonDays: exp.forecastHorizonDays ?? 60,
    forecastHorizonSteps: exp.forecastHorizonSteps ?? null,
    validationWindowDays: exp.validationWindowDays ?? 60,
    algorithmIds:        exp.algorithmIds,
    kpiIds:              exp.kpiIds,
    modelSelection:      exp.modelSelection ?? {},
    metalearn: exp.metalearnConfig ? {
      ...INITIAL_METALEARN,
      ...exp.metalearnConfig,
      profileMap: exp.metalearnConfig.profileMap ?? {},
    } : INITIAL_METALEARN,
  }
}

function wizardReducer(state: WizardState, action: WizardAction): WizardState {
  switch (action.type) {
    case 'SET_STEP':    return { ...state, step: action.step }
    case 'SET_NAME':    return { ...state, name: action.name }
    case 'SET_SERVICE': return {
      ...state,
      step:       1,
      service:    action.service,
      buildingIds: [],
      datasetId:  null,
      targetColumn: null,
      baselineColumn: null,
      covariateColumns: [],
      forecastHorizonDays: 60,
      forecastHorizonSteps: null,
      validationWindowDays: 60,
      scope:      null,
      lecId:      null,
    }
    case 'SET_ENV':      return {
      ...state,
      environmentId: action.id,
      buildingIds: [],
      lecId: null,
      // Building names may no longer exist in the new environment.
      metalearn: { ...state.metalearn, buildings: [], profileMap: {} },
      scopeDerivedBuildings: false,
    }
    case 'SET_SCOPE':    return {
      ...state,
      scope: action.scope,
      lecId: null,
      buildingIds: [],
      scopeDerivedBuildings: false,
      step: Math.min(state.step, getStepIds(state.service, state.engineId, action.scope).length),
    }
    case 'SET_LEC':      return { ...state, lecId: action.id }
    case 'SET_BUILDINGS': return { ...state, buildingIds: action.ids, scopeDerivedBuildings: true }
    case 'SET_ENGINE':   return { ...state, engineId: action.id }
    case 'SET_METALEARN_CONFIG': return { ...state, metalearn: action.config }
    case 'SET_DATASET':  return { ...state, datasetId: action.id, targetColumn: null, baselineColumn: null, covariateColumns: [], forecastHorizonSteps: null }
    case 'SET_TARGET_COLUMN':     return { ...state, targetColumn: action.column }
    case 'SET_BASELINE_COLUMN':   return { ...state, baselineColumn: action.column }
    case 'SET_COVARIATE_COLUMNS': return { ...state, covariateColumns: action.columns }
    case 'SET_FORECAST_HORIZON':  return { ...state, forecastHorizonDays: action.days }
    case 'SET_FORECAST_HORIZON_STEPS': return { ...state, forecastHorizonSteps: action.steps }
    case 'SET_VALIDATION_WINDOW': return { ...state, validationWindowDays: action.days }
    case 'SET_ALGORITHMS': return {
      ...state,
      algorithmIds: action.ids,
      modelSelection: Object.fromEntries(
        Object.entries(state.modelSelection).filter(([k]) => action.ids.includes(k))
      ),
    }
    case 'SET_KPIS':       return { ...state, kpiIds: action.ids }
    case 'SET_WEATHER_SOURCE': return { ...state, weatherSource: action.source }
    case 'SET_METALEARN_DATASET_AUTO': {
      // Only-one-dataset auto-select. Merges against the reducer's live state
      // (not a snapshot captured when the effect was scheduled), so it can't
      // clobber an edit the user made while the datasets fetch was in flight.
      return { ...state, metalearn: { ...state.metalearn, datasetName: action.name, profileMap: {} } }
    }
    case 'SET_METALEARN_BUILDINGS_AUTO': {
      // Maps Step 4's selected building IDs onto real building names, which
      // the backend uses to relabel the dataset's canned profiles positionally
      // (_relabel_schema_buildings). `onAutoSelectBuildings` is an inline
      // arrow (new reference every render) sitting in the calling effect's
      // deps, so this MUST bail out with the same `state` reference when
      // nothing actually changed — otherwise every render re-dispatches,
      // which re-renders, which re-fires the effect: infinite loop.
      const { buildings, profileMap } = state.metalearn
      const unchanged = buildings.length === action.names.length
        && buildings.every((b, i) => b === action.names[i])
      if (unchanged && Object.keys(profileMap).every(name => action.names.includes(name))) return state
      const nextProfileMap = Object.fromEntries(
        Object.entries(profileMap).filter(([name]) => action.names.includes(name)),
      )
      return { ...state, metalearn: { ...state.metalearn, buildings: action.names, profileMap: nextProfileMap } }
    }
    case 'SET_METALEARN_PROFILE': {
      // Explicit real-building -> canned profile binding from Step 4's
      // dropdowns. Null removes the override (falls back to positional).
      // A profile already held by another building is swapped, mirroring
      // the backend's duplicate-assignment 422.
      const nextProfileMap = { ...state.metalearn.profileMap }
      if (action.profile === null) {
        delete nextProfileMap[action.buildingName]
      } else {
        for (const [holder, profile] of Object.entries(nextProfileMap)) {
          if (profile === action.profile && holder !== action.buildingName) {
            delete nextProfileMap[holder]
          }
        }
        nextProfileMap[action.buildingName] = action.profile
      }
      return { ...state, metalearn: { ...state.metalearn, profileMap: nextProfileMap } }
    }
    case 'SET_MODEL_SELECTION': {
      if (action.modelId == null) {
        const { [action.algorithmId]: _removed, ...rest } = state.modelSelection
        return { ...state, modelSelection: rest }
      }
      return { ...state, modelSelection: { ...state.modelSelection, [action.algorithmId]: action.modelId } }
    }
    case 'RESET':          return { ...INITIAL }
    default:               return state
  }
}
function pickDefaultTargetColumn(columns: string[]): string | null {
  return columns.find(c => /load|demand|power|energy|kw|kwh/i.test(c))
    ?? columns.find(c => !/time|date|timestamp/i.test(c))
    ?? columns[0]
    ?? null;
}

function pickTimeColumn(columns: string[]): string | null {
  return columns.find(c => /^(valid_?time|timestamp|time|datetime|date)$/i.test(c))
    ?? columns.find(c => /time|date/i.test(c))
    ?? null;
}

function getResolutionMinutes(dataset: Dataset | undefined): number {
  const resolution = dataset?.metadata_?.resolution_minutes
  return typeof resolution === 'number' && resolution > 0 ? resolution : 60
}

function getDefaultForecastHorizonSteps(dataset: Dataset | undefined): number {
  return Math.max(1, Math.ceil(60 / getResolutionMinutes(dataset)))
}

function getForecastTimeSeriesInputs(
  dataset: Dataset | undefined,
  targetColumn: string | null,
) {
  const columns = dataset?.metadata_?.columns ?? []
  const timeColumn = pickTimeColumn(columns)
  if (!dataset || !targetColumn || !timeColumn) return []
  return [{
    role: 'load' as const,
    datasetId: dataset.id,
    timeColumn,
    valueColumn: targetColumn,
  }]
}

function canAdvance(stepId: StepId, state: WizardState, _hasPriceCsv: boolean): boolean {
  switch (stepId) {
    case 'service':     return state.service !== null
    case 'scope':       return state.scope !== null && (state.scope !== 'lec' || state.lecId !== null)
    case 'building':    return state.buildingIds.length > 0
    case 'environment': {
      if (state.environmentId === null) return false
      return true
    }
    case 'engine': {
      if (state.engineId === null) return false
      return state.engineId !== 'metalearn' || state.metalearn.datasetName !== null
    }
    case 'dataset':     return state.datasetId !== null && state.targetColumn !== null
    case 'algorithms':  return state.algorithmIds.length > 0
    case 'kpis':        return true
    default:            return true
  }
}

// ── Component ─────────────────────────────────────────────────────────────────

interface ExperimentWizardProps {
  open: boolean
  onClose: () => void
  environments: { id: number; name: string; metadata?: EnvironmentMetadata | null }[]
  token: string
  editingExperiment?: Experiment
}

export function ExperimentWizard({ open, onClose, environments, token, editingExperiment }: ExperimentWizardProps) {
  const router = useRouter()
  const [state, dispatch] = useReducer(wizardReducer, undefined, initState)
  const [engines, setEngines]             = useState<Engine[]>([])
  const [datasets, setDatasets]           = useState<Dataset[]>([])
  const [algorithms, setAlgorithms]       = useState<Algorithm[]>([])
  const [kpis, setKpis]                   = useState<KpiOption[]>([])
  const [forecastModels, setForecastModels] = useState<ForecastModel[]>([])
  const [metalearnDatasetSummaries, setMetalearnDatasetSummaries] = useState<MetaLearnDatasetSummary[]>([])
  const [metalearnDatasetsLoading, setMetalearnDatasetsLoading] = useState(true)
  const [metalearnDatasetsError, setMetalearnDatasetsError] = useState(false)
  const [error, setError]                 = useState<string | null>(null)
  /** `null` while the profile names of the dataset are not known. */
  const [metalearnProfiles, setMetalearnProfiles] = useState<string[] | null>(null)
  const [submitting, setSubmitting]       = useState(false)
  const closeBtnRef = useRef<HTMLButtonElement>(null)
  const focusTrapRef = useFocusTrap(open, { initialFocus: closeBtnRef })

  const selectedEnv = useMemo(
    () => environments.find(e => e.id === state.environmentId),
    [environments, state.environmentId],
  )
  const [asyncEnvMetadata, setAsyncEnvMetadata] = useState<EnvironmentMetadata | null>(null)

  useEffect(() => {
    if (!state.environmentId || state.service !== 'optimisation' || selectedEnv?.metadata) {
      return
    }
    let active = true
    void getEnvironment(token, state.environmentId)
      .then(env => {
        if (active) setAsyncEnvMetadata(env.metadata)
      })
      .catch(() => {
        if (active) setAsyncEnvMetadata(null)
      })
    return () => {
      active = false
    }
  }, [state.environmentId, state.service, selectedEnv?.metadata, token])

  const selectedEnvMetadata = selectedEnv?.metadata ?? asyncEnvMetadata

  // The backend reads prices only from the environment's own upload.
  const uploadedFiles = selectedEnvMetadata?.uploaded_files
  const hasPriceCsv = Array.isArray(uploadedFiles) && uploadedFiles.some((file) => file?.category === 'price')

  const availableModels = forecastModels

  const stepIds = useMemo(
    () => getStepIds(state.service, state.engineId, state.scope),
    [state.service, state.engineId, state.scope],
  )
  const phases = useMemo(() => getPhases(state.service), [state.service])
  const currentStepId = stepIds[state.step - 1]

  // Persist draft synchronously on every state change (only for new
  // experiments, not edits) — the user may follow the "Open editor" link at
  // any moment, and a page navigation kills pending idle callbacks.
  useEffect(() => {
    if (!open || editingExperiment) return
    sessionStorage.setItem(DRAFT_KEY, JSON.stringify(state))
  }, [state, open, editingExperiment])
  // Scope-derived building pre-selection for the Building step (LEC/All
  // scopes). The derived list is a starting value — the user may override it
  // within dataset capacity. `scopeDerivedBuildings` guards restored drafts
  // against double-application.
  useEffect(() => {
    if (state.scopeDerivedBuildings) return
    if (state.scope !== 'lec' && state.scope !== 'all') return
    if (state.service !== 'optimisation' || state.environmentId === null) return
    if (state.scope === 'lec' && state.lecId === null) return
    if (state.buildingIds.length > 0) {
      // Manual override already present — mark derived, don't clobber.
      dispatch({ type: 'SET_BUILDINGS', ids: state.buildingIds })
      return
    }
    if (state.metalearn.datasetName !== null && metalearnDatasetSummaries.length > 0
      && !metalearnDatasetSummaries.some(d => d.name === state.metalearn.datasetName)) return
    let active = true
    void (async () => {
      let derived: number[] = []
      try {
        if (state.scope === 'lec' && state.lecId !== null) {
          const lec = (await getLecs(token, state.environmentId!))
            .find(l => l.id === state.lecId)
          derived = lec?.building_ids ?? []
        } else if (state.scope === 'all') {
          derived = (await getBuildings(token, state.environmentId!)).map(b => b.id)
        }
      } catch {
        if (active) setError('Failed to load the buildings of this scope, so none are selected.')
      }
      if (!active) return
      dispatch({ type: 'SET_BUILDINGS', ids: derived })
    })()
    return () => { active = false }
  }, [state.scope, state.scopeDerivedBuildings, state.service, state.environmentId, state.lecId, state.buildingIds, state.metalearn.datasetName, metalearnDatasetSummaries, token])

  // Once MetaLearn is selected, trim any buildings chosen before the engine
  // was known to the selected dataset's profile capacity.
  useEffect(() => {
    if (state.engineId !== 'metalearn') return
    const capacity = metalearnDatasetSummaries
      .find(d => d.name === state.metalearn.datasetName)?.buildingCount
    if (capacity == null || state.buildingIds.length <= capacity) return
    dispatch({ type: 'SET_BUILDINGS', ids: state.buildingIds.slice(0, capacity) })
  }, [state.engineId, state.buildingIds, state.metalearn.datasetName, metalearnDatasetSummaries])
  // Map Step 4's selected building IDs onto their real environment building

  // Map Step 4's selected building IDs onto their real environment building
  // names. These become metalearn.buildings — the backend relabels the
  // dataset's canned profiles positionally with them. Bail-out-safe dispatch
  // (reducer returns the same state when names already match).
  useEffect(() => {
    if (state.engineId !== 'metalearn' || state.environmentId === null || state.buildingIds.length === 0) return
    let active = true
    void getBuildings(token, state.environmentId)
      .then(all => {
        if (!active) return
        const names = state.buildingIds
          .map(id => all.find(b => b.id === id)?.name)
          .filter((name): name is string => name != null)
        dispatch({ type: 'SET_METALEARN_BUILDINGS_AUTO', names })
      })
      .catch(() => { if (active) setError('Failed to load the names of the selected buildings.') })
    return () => { active = false }
  }, [state.engineId, state.environmentId, state.buildingIds, token])

  useEffect(() => {
    if (!open) return
    if (editingExperiment) {
      dispatch({ type: 'RESET' })
      const seed = stateFromExperiment(editingExperiment)
      // replay each field so the reducer handles derived resets correctly
      dispatch({ type: 'SET_SERVICE',            service:  seed.service! })
      if (seed.environmentId) dispatch({ type: 'SET_ENV', id: seed.environmentId })
      dispatch({ type: 'SET_ENGINE',             id:       seed.engineId ?? '' })
      if (seed.datasetId)        dispatch({ type: 'SET_DATASET',            id:      seed.datasetId })
      if (seed.targetColumn)     dispatch({ type: 'SET_TARGET_COLUMN',      column:  seed.targetColumn })
      if (seed.baselineColumn)   dispatch({ type: 'SET_BASELINE_COLUMN',    column:  seed.baselineColumn })
      if (seed.covariateColumns.length) dispatch({ type: 'SET_COVARIATE_COLUMNS', columns: seed.covariateColumns })
      dispatch({ type: 'SET_FORECAST_HORIZON',   days:     seed.forecastHorizonDays })
      if (seed.forecastHorizonSteps) dispatch({ type: 'SET_FORECAST_HORIZON_STEPS', steps: seed.forecastHorizonSteps })
      dispatch({ type: 'SET_VALIDATION_WINDOW',  days:     seed.validationWindowDays })
      dispatch({ type: 'SET_ALGORITHMS',         ids:      seed.algorithmIds })
      dispatch({ type: 'SET_KPIS',               ids:      seed.kpiIds })
      if (seed.scope) dispatch({ type: 'SET_SCOPE', scope: seed.scope })
      if (seed.lecId !== null) dispatch({ type: 'SET_LEC', id: seed.lecId })
      if (seed.buildingIds.length) dispatch({ type: 'SET_BUILDINGS', ids: seed.buildingIds })
      dispatch({ type: 'SET_METALEARN_CONFIG', config: seed.metalearn })
      // Restore model selections
      Object.entries(seed.modelSelection).forEach(([algorithmId, modelId]) => {
        dispatch({ type: 'SET_MODEL_SELECTION', algorithmId, modelId })
      })
      dispatch({ type: 'SET_NAME',               name:     seed.name })
    }
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setError(null)
    setMetalearnDatasetsLoading(true)
    setMetalearnDatasetsError(false)
    void (async () => {
      try {
        const [eng, ds, ml] = await Promise.all([
          getEngines(token), getDatasets(token), getMetaLearnDatasets(token),
        ])
        startTransition(() => {
          setEngines(eng)
          setDatasets(ds)
          setMetalearnDatasetSummaries(ml)
          setMetalearnDatasetsLoading(false)
        })
      } catch {
        startTransition(() => {
          setError('Failed to load data. Please try again.')
          setMetalearnDatasetsError(true)
          setMetalearnDatasetsLoading(false)
        })
      }
    })()
  }, [open, token, editingExperiment])

  // Single shared dataset fetch for the wizard: Step 2 renders from these
  // props, so re-entering the step or picking a dataset never refetches.
  const reloadMetalearnDatasets = useCallback(() => {
    setMetalearnDatasetsLoading(true)
    setMetalearnDatasetsError(false)
    void getMetaLearnDatasets(token)
      .then(rows => startTransition(() => {
        setMetalearnDatasetSummaries(rows)
        setMetalearnDatasetsLoading(false)
      }))
      .catch(() => startTransition(() => {
        setMetalearnDatasetsError(true)
        setMetalearnDatasetsLoading(false)
      }))
  }, [token])

  const handleAutoSelectDataset = useCallback(
    (name: string) => dispatch({ type: 'SET_METALEARN_DATASET_AUTO', name }),
    [],
  )

  const [prevMetalearnDataset, setPrevMetalearnDataset] = useState(state.metalearn.datasetName)
  if (prevMetalearnDataset !== state.metalearn.datasetName) {
    setPrevMetalearnDataset(state.metalearn.datasetName)
    if (state.metalearn.datasetName === null) {
      setMetalearnProfiles(null)
    }
  }

  // Canned profile names (Building_1..N) for the chosen dataset — powers the
  // explicit per-building mapping dropdown in Step 4.
  useEffect(() => {
    if (state.metalearn.datasetName === null) return
    let active = true
    void getMetaLearnBuildings(state.metalearn.datasetName, token)
      .then(names => { if (active) setMetalearnProfiles(names) })
      .catch(() => {
        if (!active) return
        setMetalearnProfiles(null)
        setError('The building profiles of this dataset could not be loaded, so none can be assigned.')
      })
    return () => { active = false }
  }, [state.metalearn.datasetName, token])

  useEffect(() => {
    if (!state.engineId || !state.service) return
    let active = true
    void getAlgorithms(state.engineId, state.service, token)
      .then(algos => {
        if (!active) return
        const fallback = state.engineId === 'metalearn'
          ? {
              id: 'metalearn_gurobi_aggregator',
              name: 'MetaLearn Aggregator',
              description: 'Bilevel multi-building aggregator coordination with exact HiGHS optimization',
              service: 'optimisation' as const,
            }
          : {
              id: 'day_ahead_aggregator',
              name: 'Day-Ahead Aggregator',
              description: 'Bilevel multi-building aggregator coordination with customer bill protection and exact HiGHS optimization',
              service: 'optimisation' as const,
            }
        const nextAlgorithms = state.service === 'optimisation' && !algos.some(a => a.id === fallback.id)
          ? [...algos, fallback]
          : algos
        startTransition(() => setAlgorithms(nextAlgorithms))
      })
      .catch(() => { if (active) startTransition(() => setError('Failed to load algorithms.')) })
    return () => { active = false }
  }, [state.engineId, state.service, token])
  useEffect(() => {
    if (!state.service) return
    let active = true
    void getKpis(state.service)
      .then((kpi) => { if (active) startTransition(() => setKpis(kpi)) })
      .catch(() => { if (active) startTransition(() => setError('Failed to load KPIs.')) })
    return () => { active = false }
  }, [state.service])

  // Fetch available pre-trained models.
  useEffect(() => {
    if (!token) return
    const selectedDataset = datasets.find(ds => ds.id === state.datasetId)
    const resolutionMinutes = selectedDataset?.metadata_?.resolution_minutes
    let active = true
    void getForecastModels(token, {
      ...(state.service === 'forecasting' ? { targetRole: 'load' } : {}),
      ...(typeof resolutionMinutes === 'number' ? { resolutionMinutes } : {}),
    })
      .then((fm) => { if (active) startTransition(() => setForecastModels(fm)) })
      // Not blocking: a run can start without choosing a trained model.
      .catch(() => { if (active) startTransition(() => setError('The trained models could not be loaded, so none can be chosen.')) })
    return () => { active = false }
  }, [state.service, state.datasetId, datasets, token])

  function handleClose() {
    sessionStorage.removeItem(DRAFT_KEY)
    dispatch({ type: 'RESET' })
    onClose()
  }

  function advance() {
    const nextStep = state.step + 1
    const newStepIds = getStepIds(state.service, state.engineId, state.scope)
    dispatch({ type: 'SET_STEP', step: Math.min(nextStep, newStepIds.length) })
  }
  function back() { dispatch({ type: 'SET_STEP', step: state.step - 1 }) }

  async function handleRun() {
    if (!state.service) return
    if (state.engineId === 'metalearn') {
      if (!state.metalearn.datasetName || state.metalearn.buildings.length === 0) {
        setError('Select a MetaLearn dataset and at least one building before running.')
        return
      }
      setSubmitting(true)
      setError(null)
      try {
        const exp = await createExperiment(
          {
            name: state.name || `optimisation — ${state.metalearn.datasetName}`,
            environmentId: null,
            engineId: 'metalearn',
            service: 'optimisation',
            datasetId: null,
            algorithmIds: state.algorithmIds.length > 0 ? state.algorithmIds : ['metalearn_gurobi_aggregator'],
            kpiIds: state.kpiIds,
            metalearnConfig: {
              profileMap: state.metalearn.profileMap,
              datasetName: state.metalearn.datasetName,
              buildings: state.metalearn.buildings,
              randomSeed: state.metalearn.randomSeed,
              simulationStartTimeStep: state.metalearn.simulationStartTimeStep,
              simulationEndTimeStep: state.metalearn.simulationEndTimeStep,
              episodeTimeSteps: state.metalearn.episodeTimeSteps,
              secondsPerTimeStep: state.metalearn.secondsPerTimeStep,
            },
          },
          token,
        )
        setSubmitting(false)
        sessionStorage.removeItem(DRAFT_KEY)
        dispatch({ type: 'RESET' })
        onClose()
        router.push(`/experiments/${exp.id}/results`)
      } catch {
        setError('Failed to start experiment. Please try again.')
        setSubmitting(false)
      }
      return
    }
    if (!state.engineId) return
    if (state.service === 'forecasting' && (!state.datasetId || !state.targetColumn)) {
      setError('Select a dataset and forecast target before running.')
      return
    }
    if (state.service === 'optimisation' && !state.environmentId) {
      setError('Select an environment before running.')
      return
    }
    setSubmitting(true)
    setError(null)
    try {
      const envName = environments.find(e => e.id === state.environmentId)?.name ?? ''
      const selectedDataset = datasets.find(ds => ds.id === state.datasetId)
      const forecastHorizonSteps = state.service === 'forecasting'
        ? state.forecastHorizonSteps ?? getDefaultForecastHorizonSteps(selectedDataset)
        : undefined
      const timeSeriesInputs = state.service === 'forecasting'
        ? getForecastTimeSeriesInputs(selectedDataset, state.targetColumn)
        : []
      // Use the user's explicit model selection (set via the algorithms step).
      // Fall back to the static defaults only when no dynamic models are loaded.
      const dynamicModelIds = Object.fromEntries(availableModels.map(m => [m.algorithmId, m.modelId]))
      const resolvedModelSelection = state.service === 'forecasting'
        ? Object.fromEntries(
            state.algorithmIds
              .map(id => {
                const selected = state.modelSelection[id]
                  ?? dynamicModelIds[id]
                  ?? PRETRAINED_FORECAST_MODEL_IDS[id]
                return selected ? [id, selected] : null
              })
              .filter((entry): entry is [string, string] => entry !== null),
          )
        : {}
      const modelSelection = resolvedModelSelection
      const exp = await createExperiment(
        {
          name:                state.name || `${state.service} — ${envName}`,
          environmentId:       state.environmentId,
          engineId:            state.engineId,
          service:             state.service,
          datasetId:           state.datasetId,
          targetColumn:        state.targetColumn,
          baselineColumn:      state.baselineColumn,
          covariateColumns:    state.covariateColumns,
          algorithmIds:        state.algorithmIds,
          kpiIds:              state.kpiIds,
          optimizationScope:   state.scope,
          lecId:               state.scope === 'lec' ? state.lecId : null,
          buildingIds:         state.scope === 'building' ? state.buildingIds : [],
          forecastHorizonDays: state.forecastHorizonDays,
          forecastHorizonSteps,
          validationWindowDays: state.validationWindowDays,
          timeSeriesInputs,
          targetRole:          state.service === 'forecasting' ? 'load' : null,
          modelSelection,
          weatherSource: state.weatherSource !== 'off' ? state.weatherSource : undefined,
        },
        token,
      )
      setSubmitting(false)
      sessionStorage.removeItem(DRAFT_KEY)
      dispatch({ type: 'RESET' })
      onClose()
      router.push(`/experiments/${exp.id}/results`)
    } catch {
      setError('Failed to start experiment. Please try again.')
      setSubmitting(false)
    }
  }

  const handleDatasetChange = useCallback((id: number) => {
    const dataset = datasets.find(ds => ds.id === id)
    const columns = dataset?.metadata_?.columns ?? []
    dispatch({ type: 'SET_DATASET', id })
    if (state.service === 'forecasting' && columns.length > 0) {
      const pickedTarget = pickDefaultTargetColumn(columns)
      dispatch({ type: 'SET_TARGET_COLUMN', column: pickedTarget })
      const detectedBaseline =
        columns.find(
          c => /nominatie|baseline|reference/i.test(c) && c !== pickedTarget
        ) ?? null
      dispatch({ type: 'SET_BASELINE_COLUMN', column: detectedBaseline })
    }
  }, [datasets, state.service])

  return (
    <Dialog modal={false} open={open} onOpenChange={v => { if (!v) handleClose() }}>
        <DialogContent
          ref={focusTrapRef}
          aria-describedby={undefined}
          showCloseButton={false}
          className={WIZARD_DIALOG_CLASS}
        >
          <DialogTitle className="sr-only">{editingExperiment ? 'Edit experiment' : 'New experiment'}</DialogTitle>
          <div data-slot="experiment-wizard-panel" className={WIZARD_PANEL_CLASS}>
      <div className="flex h-full flex-col">

        {/* Header */}
        <div className="border-b border-(--border-subtle) px-6 pb-4 pt-5">
          <Text variant="eyebrow" tone="muted">
            {editingExperiment ? 'Edit experiment' : 'New experiment'}
          </Text>
          <div className="mt-1.5 flex items-center justify-between gap-4">
            <Text as="h2" variant="heading" leading="snug">
              {editingExperiment ? 'Update configuration' : 'Configure experiment'}
            </Text>
            <Button ref={closeBtnRef} type="button" onClick={handleClose} variant="ghost" size="icon" className="shrink-0" aria-label="Close wizard">
              <X className="size-3.5" aria-hidden="true" />
            </Button>
          </div>
        </div>

        {/* Progress stepper */}
        <Stepper
          currentStep={state.step}
          steps={stepIds.map((id) => ({ id, label: STEP_LABEL[id], description: STEP_DESCRIPTION[id] }))}
          phases={phases}
        />

        {error && (
          <div className="px-6 pt-3">
            <Alert variant="danger" description={error} />
          </div>
        )}

        {/* Step content */}
        <div data-scroll-region="experiment-wizard" className={WIZARD_SCROLL_CLASS}>
          {currentStepId === 'service' && (
            <div className="flex flex-col gap-4">
              <Input
                type="text"
                label="Experiment name"
                hint="Optional — defaults to the service and environment."
                placeholder="e.g. Amsterdam-Noord day-ahead load"
                value={state.name}
                onChange={e => dispatch({ type: 'SET_NAME', name: e.target.value })}
              />
              <StepService
                value={state.service}
                onChange={service => dispatch({ type: 'SET_SERVICE', service })}
              />
            </div>
          )}

          {currentStepId === 'dataset' && (
            <StepDataset
              datasets={datasets}
              value={state.datasetId}
              service={state.service}
              targetColumn={state.targetColumn}
              baselineColumn={state.baselineColumn}
              covariateColumns={state.covariateColumns}
              forecastHorizonDays={state.forecastHorizonDays}
              forecastHorizonSteps={state.forecastHorizonSteps}
              weatherSource={state.weatherSource}
              onChange={handleDatasetChange}
              onTargetColumnChange={column => dispatch({ type: 'SET_TARGET_COLUMN', column })}
              onBaselineColumnChange={column => dispatch({ type: 'SET_BASELINE_COLUMN', column })}
              onCovariateColumnsChange={columns => dispatch({ type: 'SET_COVARIATE_COLUMNS', columns })}
              onForecastHorizonChange={days => dispatch({ type: 'SET_FORECAST_HORIZON', days })}
              onForecastHorizonStepsChange={steps => dispatch({ type: 'SET_FORECAST_HORIZON_STEPS', steps })}
              onWeatherSourceChange={source => dispatch({ type: 'SET_WEATHER_SOURCE', source })}
            />
          )}

          {currentStepId === 'environment' && (
            <StepEnvironment
              environments={environments}
              value={state.environmentId}
              metalearn={state.metalearn}
              datasets={metalearnDatasetSummaries}
              datasetsLoading={metalearnDatasetsLoading}
              datasetsError={metalearnDatasetsError}
              onRetryDatasets={reloadMetalearnDatasets}
              onChange={id => dispatch({ type: 'SET_ENV', id })}
              onMetalearnChange={config => dispatch({ type: 'SET_METALEARN_CONFIG', config })}
              onAutoSelectDataset={handleAutoSelectDataset}
            />
          )}

          {currentStepId === 'scope' && (
            <StepScope
              value={state.scope}
              onChange={scope => dispatch({ type: 'SET_SCOPE', scope })}
              lecId={state.lecId}
              onLecChange={id => dispatch({ type: 'SET_LEC', id })}
              environmentId={state.environmentId}
              token={token}
            />
          )}

          {currentStepId === 'building' && state.environmentId !== null && (
            <StepBuilding
              environmentId={state.environmentId}
              value={state.buildingIds}
              token={token}
              onChange={ids => dispatch({ type: 'SET_BUILDINGS', ids })}
              enforceDatasetCapacity={state.engineId === 'metalearn'}
              datasetBuildingCount={
                metalearnDatasetSummaries.find(d => d.name === state.metalearn.datasetName)?.buildingCount ?? null
              }
              datasetName={state.metalearn.datasetName}
              datasetProfiles={metalearnProfiles}
              profileMap={state.metalearn.profileMap}
              onAssignProfile={(buildingName, profile) =>
                dispatch({ type: 'SET_METALEARN_PROFILE', buildingName, profile })
              }
            />
          )}

          {currentStepId === 'engine' && (
            <StepEngine
              engines={engines}
              value={state.engineId}
              onChange={id => dispatch({ type: 'SET_ENGINE', id })}
            />
          )}
          {currentStepId === 'algorithms' && (
            <StepAlgorithms
              algorithms={algorithms}
              value={state.algorithmIds}
              onChange={ids => {
                dispatch({ type: 'SET_ALGORITHMS', ids })
                if (
                  state.service === 'forecasting' &&
                  ids.includes('tide') &&
                  state.covariateColumns.length === 0 &&
                  state.datasetId !== null
                ) {
                  const ds = datasets.find(d => d.id === state.datasetId)
                  const cols = ds?.metadata_?.columns ?? []
                  const weatherPreset = COVARIATE_PRESETS.suffix_20.columns.filter(
                    c => cols.includes(c) && c !== state.targetColumn
                  )
                  if (weatherPreset.length > 0) {
                    dispatch({ type: 'SET_COVARIATE_COLUMNS', columns: weatherPreset })
                  }
                }
              }}
              availableModels={availableModels}
              modelSelection={state.modelSelection}
              priceFileAttached={hasPriceCsv}
              onModelSelectionChange={(algorithmId, modelId) =>
                dispatch({ type: 'SET_MODEL_SELECTION', algorithmId, modelId })
              }
            />
          )}

          {currentStepId === 'kpis' && (
            <StepKpis
              kpis={kpis}
              value={state.kpiIds}
              onChange={ids => dispatch({ type: 'SET_KPIS', ids })}
              experimentName={state.name}
            />
          )}
        </div>

        {/* Step description */}
        <div className="border-t border-(--border-subtle) px-6 py-3">
          <Text variant="eyebrow" tone="muted">{STEP_LABEL[currentStepId]}</Text>
          <Text size="sm" className="mt-0.5">{STEP_DESCRIPTION[currentStepId]}</Text>
        </div>

        {/* Navigation */}
        <div className="flex items-center justify-between border-t border-(--border-subtle) bg-(--surface-subtle) px-6 py-4">
          <Button
            type="button"
            onClick={back}
            disabled={state.step === 1 || submitting}
            variant="outline"
            size="sm"
          >
            <ArrowLeft className="size-3" aria-hidden="true" />
            Back
          </Button>
          {currentStepId === 'kpis' ? (
            <Button
              type="button"
              onClick={handleRun}
              disabled={state.kpiIds.length === 0 || submitting}
              aria-busy={submitting}
              size="sm"
            >
              {!submitting && <Play className="size-3" aria-hidden="true" />}
              {submitting ? 'Starting...' : 'Run experiment'}
            </Button>
          ) : (
            <Button
              type="button"
              onClick={advance}
              disabled={!canAdvance(currentStepId, state, hasPriceCsv)}
              size="sm"
            >
              Next
              <ArrowRight className="size-3" aria-hidden="true" />
            </Button>
          )}
        </div>
      </div>
          </div>
        </DialogContent>
      </Dialog>
  );
}
