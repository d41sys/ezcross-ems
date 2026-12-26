'use client'

import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from 'react'
import {
  type EDAProfile,
  type ForecastMetric,
  type ForecastModelCatalog,
  type ForecastModelInfo,
  type ForecastTask,
  type ForecastTaskRun,
  type ForecastType,
  type WeatherModel,
  crawlForecastData,
  crawlHistoricalData,
  createForecastTask,
  deleteForecastTaskSchedule,
  type ForecastTaskCreatePayload,
  getForecastModelCatalog,
  listForecastTaskRuns,
  profileForecastTask,
  runForecastTask,
  scheduleForecastTask,
  updateForecastTask,
} from '@/lib/api/forecast-tasks'
import { getDataset, getDatasets, type Dataset } from '@/lib/api/datasets'
import { deleteExperiment } from '@/lib/api/experiments'
import { toLocalDateString } from '@/components/ui'
import { DEFAULT_FEATURE_PACKS, FORECAST_TYPE_LABELS, IN_FILE_PROVIDER, SEASONAL_FEATURES, WEATHER_FEATURES, WEATHER_MODELS } from './forecast-options'
import type { CovariateCrawlState } from './covariate-crawl'
import { browserTimeZone, dateToZonedTime, zonedTimeToDate } from './workbench-pickers'

/** Local wall-clock `YYYY-MM-DDTHH:mm` (what `new Date(value)` parses back as local time). */
function toLocalDateTimeString(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${toLocalDateString(date)}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export type DataSource = 'api' | 'upload'
type IngestionState = 'empty' | 'ingesting' | 'profiled' | 'failed'
export type ExecutionMode = 'run_now' | 'schedule'
/** Field that failed validation on submit (drives inline errors and focus). */
type InvalidField = 'name' | 'data' | 'target'
type ModelParams = Record<string, number | string>
/** One saved configuration of a batch: its readable summary and the task payload it runs with. */
interface BatchEntry {
  id: number
  label: string
  payload: ForecastTaskCreatePayload
  /** Experiment the entry started; null until the batch has run it. */
  runId: number | null
}

type Setter<T> = (value: T) => void

/** Run statuses that are still moving; the run list is polled while any run has one. */
const ACTIVE_RUN = new Set(['queued', 'running', 'pending'])
const RUN_POLL_MS = 2000

/** Everything the workbench pieces read and call; owned by `useForecastWorkbench`. */
export interface ForecastWorkbenchModel {
  isEditing: boolean
  initialName: string
  /** The saved task behind the page: the edited task, or the draft created by the first profile / run. */
  taskId: number | null
  // definition
  taskName: string
  setTaskName: Setter<string>
  /** Rename the forecast and save the name straight away (the draft already exists). */
  renameTask: (name: string) => Promise<void>
  forecastType: ForecastType
  handleTypeChange: (type: ForecastType) => void
  // data
  sourceTab: DataSource
  setSourceTab: Setter<DataSource>
  apiEndpoint: string
  setApiEndpoint: Setter<string>
  startDate: string
  setStartDate: Setter<string>
  endDate: string
  setEndDate: Setter<string>
  derivedDurationDays: number | null
  selectedDatasetId: number | null
  setSelectedDatasetId: Setter<number | null>
  availableDatasets: Dataset[]
  datasetsLoading: boolean
  selectedDataset: Dataset | null
  edaProfile: EDAProfile | null
  /** `ingesting` = a new source is being crawled / profiled (the profile card waits for it). */
  ingestionState: IngestionState
  /** The target changed on a profiled dataset and the profile is being recomputed in place. */
  reprofiling: boolean
  ingestError: string | null
  handleCrawlHistorical: () => Promise<void>
  handleProfileDataset: () => Promise<void>
  /** Header of the selected workspace dataset (null when unknown, e.g. the IoE API source). */
  datasetColumns: string[] | null
  /** Columns offered as the target: the profile's numeric columns, else the dataset header. */
  targetOptions: string[]
  // target & features
  targetColumn: string
  /** Pick another target on a profiled dataset; re-profiles so the preview follows. */
  changeTarget: (column: string) => void
  timestampColumn: string
  useMultivariate: boolean
  setUseMultivariate: Setter<boolean>
  covariateProvider: string
  setCovariateProvider: Setter<string>
  selectedCovariates: string[]
  setSelectedCovariates: Setter<string[]>
  weatherModel: WeatherModel
  setWeatherModel: Setter<WeatherModel>
  /** Latest forecast-data crawl (restored from the task), or null before the first one. */
  crawl: CovariateCrawlState | null
  handleCrawlCovariates: () => Promise<void>
  /** Weather features the last successful crawl returned (what the feature table offers). */
  crawledWeather: string[]
  /** Seasonal & calendar features are part of the table (computed on request). */
  seasonalFeatures: boolean
  setSeasonalFeatures: Setter<boolean>
  /** Recommended features for the type that the table can offer now. */
  applyRecommendedPack: () => void
  // model & metrics
  catalog: ForecastModelCatalog | null
  catalogError: string | null
  selectedModel: string
  /** Switching model resets its parameters and lookback to that model's defaults. */
  setSelectedModel: Setter<string>
  modelInfo: ForecastModelInfo | null
  /** Dataset columns the chosen pretrained model was trained on; empty for every other model. */
  modelInputs: string[]
  /** Candidate covariate columns of the dataset when the provider is "In file"; null for a crawl provider. */
  fileColumns: string[] | null
  modelParams: ModelParams
  setModelParam: (key: string, value: number | string) => void
  /** Lookback of the chosen model in days (only TiDE offers it); null = the catalog default. */
  lookbackDays: number | null
  setLookbackDays: Setter<number | null>
  /** Every run reports all four error metrics. */
  selectedMetrics: ForecastMetric[]
  /** Auto ranks its candidates by RMSE. */
  primaryMetric: ForecastMetric
  /** Candidates the auto tournament runs (a subset of the catalog's). */
  autoCandidates: string[]
  setAutoCandidates: Setter<string[]>
  horizonHours: number
  setHorizonHours: Setter<number>
  /** Test range (inclusive local dates `YYYY-MM-DD`): scored window; training is everything before it. */
  testStart: string | null
  testEnd: string | null
  setTestRange: (start: string, end: string) => void
  rollingBacktestWindows: number
  setRollingBacktestWindows: Setter<number>
  rollingStride: number
  setRollingStride: Setter<number>
  // runs
  runs: ForecastTaskRun[]
  // schedule
  executionMode: ExecutionMode
  setExecutionMode: Setter<ExecutionMode>
  firstRunAt: string
  setFirstRunAt: Setter<string>
  /** `firstRunAt` read in `timezone`: what the backend schedules and the comparison counts down to. */
  firstRunInstant: Date
  timezone: string
  setTimezone: Setter<string>
  repeatEnabled: boolean
  setRepeatEnabled: Setter<boolean>
  repeatEveryDays: number
  setRepeatEveryDays: Setter<number>
  /** The schedule on screen is the one stored on the task. */
  scheduleSaved: boolean
  /** A schedule is stored on the task (even if the fields on screen were edited since). */
  hasSavedSchedule: boolean
  /** Delete a run (experiment) and its results; the comparison refreshes. */
  deleteRun: (experimentId: number) => Promise<void>
  /** Drop the scheduled run: deletes a saved schedule, then switches back to Run now. */
  cancelSchedule: () => Promise<void>
  cancellingSchedule: boolean
  // ui
  /** The datasets could not be read, so an empty `availableDatasets` does not mean there are none. */
  datasetsFailed: boolean
  /** Same for `runs`. */
  runsFailed: boolean
  drawerOpen: boolean
  setDrawerOpen: Setter<boolean>
  isSubmitting: boolean
  formError: string | null
  invalidField: InvalidField | null
  handlePrimarySubmit: () => Promise<void>
  /** Saved configurations; with two or more, the primary action runs them all. */
  batch: BatchEntry[]
  addToBatch: () => void
  removeFromBatch: (id: number) => void
  /** Runs started so far while a batch is running; null otherwise. */
  batchProgress: { done: number; total: number } | null
  typeResetNotice: string | null
  dismissTypeResetNotice: () => void
}

const DAY_MS = 86_400_000

/** Inputs the hook focuses on validation errors; owned by the rendering component. */
export interface ForecastWorkbenchRefs {
  name: RefObject<HTMLInputElement | null>
  /** The target field (the column Select's trigger). */
  target: RefObject<HTMLElement | null>
  data?: RefObject<HTMLDivElement | null>
}

/** Defaults of a catalog model: every param's default value, and the default lookback. */
function modelDefaults(model: ForecastModelInfo | null | undefined): { params: ModelParams } {
  return { params: Object.fromEntries((model?.params ?? []).map((p) => [p.key, p.default])) }
}

export function useForecastWorkbench(
  initialTask: ForecastTask | null | undefined,
  token: string,
  refs: ForecastWorkbenchRefs,
): ForecastWorkbenchModel {
  const { name: nameRef, target: targetRef, data: dataRef } = refs
  const isEditing = Boolean(initialTask?.id)
  const initialType = initialTask?.forecast_type || 'electric_demand'
  const advanced = initialTask?.advanced_config ?? {}
  const [taskId, setTaskId] = useState<number | null>(initialTask?.id ?? null)
  // ── Definition ──────────────────────────────────────────────────────────────
  const [taskName, setTaskName] = useState(initialTask?.name || 'New forecast model')
  const [forecastType, setForecastType] = useState<ForecastType>(initialType)

  // ── Data ────────────────────────────────────────────────────────────────────
  // A task that already has a workspace dataset opens on it; the IoE crawl is the default for new tasks.
  const [sourceTab, setSourceTab] = useState<DataSource>(
    initialTask?.historical_source?.kind === 'upload' || (initialTask?.dataset_id && initialTask.historical_source?.kind !== 'api')
      ? 'upload'
      : 'api',
  )
  const [apiEndpoint, setApiEndpoint] = useState(
    (initialTask?.historical_source?.endpoint as string) || 'urn:ngsi-ld:Building:001',
  )
  const [startDate, setStartDate] = useState(
    initialTask?.start_date
      ? initialTask.start_date.slice(0, 10)
      : new Date(Date.now() - 30 * DAY_MS).toISOString().slice(0, 10),
  )
  const [endDate, setEndDate] = useState(
    initialTask?.end_date ? initialTask.end_date.slice(0, 10) : new Date().toISOString().slice(0, 10),
  )
  const [selectedDatasetId, setSelectedDatasetIdState] = useState<number | null>(initialTask?.dataset_id || null)
  const [availableDatasets, setAvailableDatasets] = useState<Dataset[]>([])
  const [datasetsLoadedToken, setDatasetsLoadedToken] = useState<string | null>(null)
  const datasetsLoading = Boolean(token) && datasetsLoadedToken !== token
  const [edaProfile, setEdaProfile] = useState<EDAProfile | null>(initialTask?.eda_profile || null)
  const [ingestionState, setIngestionState] = useState<IngestionState>(
    initialTask?.eda_profile ? 'profiled' : 'empty',
  )
  const [reprofiling, setReprofiling] = useState(false)
  const [ingestError, setIngestError] = useState<string | null>(null)

  // ── Target & features ───────────────────────────────────────────────────────
  // No free-text defaults: the target is guessed from the header, else detected by the profile.
  const [targetColumn, setTargetColumn] = useState(initialTask?.target_column ?? '')
  const [timestampColumn, setTimestampColumn] = useState(initialTask?.timestamp_column ?? '')

  const selectedDataset = useMemo(
    () => availableDatasets.find((d) => d.id === selectedDatasetId) ?? null,
    [availableDatasets, selectedDatasetId],
  )
  const datasetColumns = selectedDataset?.metadata_?.columns ?? null
  const [mappedColumnsKey, setMappedColumnsKey] = useState<string | null>(null)
  const columnsKey = datasetColumns ? datasetColumns.join('\u0000') : null
  if (datasetColumns && columnsKey !== mappedColumnsKey) {
    setMappedColumnsKey(columnsKey)
    if (!datasetColumns.includes(timestampColumn)) setTimestampColumn(guessTimestampColumn(datasetColumns) ?? '')
    if (!datasetColumns.includes(targetColumn)) setTargetColumn(guessTargetColumn(datasetColumns, forecastType) ?? '')
  }
  const targetOptions = edaProfile?.numeric_columns ?? datasetColumns?.filter((c) => c !== timestampColumn) ?? []

  const [useMultivariate, setUseMultivariate] = useState(initialTask?.use_multivariate || false)
  // New tasks read covariates from the dataset itself; a saved task keeps the provider it was set up with.
  const [covariateProvider, setCovariateProvider] = useState(initialTask?.covariate_provider || IN_FILE_PROVIDER)
  /** "In file": every numeric dataset column except the target and timestamp is a candidate covariate. */
  const fileColumns =
    covariateProvider === IN_FILE_PROVIDER ? targetOptions.filter((c) => c !== targetColumn && c !== timestampColumn) : null
  const [selectedCovariates, setSelectedCovariates] = useState<string[]>(() => selectedCovariatesInitial(initialTask, initialType))
  const providerConfig = initialTask?.covariate_provider_config ?? {}
  const [weatherModel, setWeatherModel] = useState<WeatherModel>(
    isWeatherModel(providerConfig.model) ? providerConfig.model : 'knmi_seamless',
  )
  // The last crawl is saved with the task, so a reopened playground keeps its weather features.
  const [crawl, setCrawl] = useState<CovariateCrawlState | null>(() => savedCrawl(providerConfig.crawl))
  const crawledWeather = crawl?.status === 'done' ? (crawl.result?.available_features ?? []) : []
  const [seasonalFeatures, setSeasonalFeaturesState] = useState(() =>
    selectedCovariatesInitial(initialTask, initialType).some((id) => SEASONAL_FEATURES.has(id)),
  )
  /** Removing the seasonal group also drops its features from the selection. */
  function setSeasonalFeatures(on: boolean) {
    setSeasonalFeaturesState(on)
    if (!on) setSelectedCovariates((prev) => prev.filter((id) => !SEASONAL_FEATURES.has(id)))
  }

  // ── Model & metrics ─────────────────────────────────────────────────────────
  const [catalog, setCatalog] = useState<ForecastModelCatalog | null>(null)
  const [catalogError, setCatalogError] = useState<string | null>(null)
  const [selectedModel, setSelectedModelState] = useState(initialTask?.model_id || 'auto')
  const [modelParams, setModelParams] = useState<ModelParams>(advanced.model_params ?? {})
  const [lookbackDays, setLookbackDays] = useState<number | null>(advanced.lookback_days ?? null)
  const modelInfo = catalog?.models.find((m) => m.id === selectedModel) ?? null
  /** Dataset columns the chosen pretrained model was trained on (empty for every other model). */
  const modelInputs = modelInfo?.required_covariates ?? []
  /**
   * Switching model resets its parameters and lookback, and swaps the covariate recommendation: the old
   * model's trained inputs leave the selection, the new model's inputs the dataset has are picked. Its inputs
   * are dataset columns, so multivariate turns on with the "In file" provider; the user can still change it.
   */
  function setSelectedModel(modelId: string) {
    if (modelId === selectedModel) return
    setSelectedModelState(modelId)
    const next = catalog?.models.find((m) => m.id === modelId)
    const defaults = modelDefaults(next)
    setModelParams(defaults.params)
    setLookbackDays(null)
    const nextInputs = (next?.required_covariates ?? []).filter((c) => !datasetColumns || datasetColumns.includes(c))
    setSelectedCovariates((prev) => {
      const kept = prev.filter((c) => !modelInputs.includes(c))
      return [...kept, ...nextInputs.filter((c) => !kept.includes(c))]
    })
    if (nextInputs.length > 0) {
      setUseMultivariate(true)
      setCovariateProvider(IN_FILE_PROVIDER)
    }
  }
  const setModelParam = (key: string, value: number | string) => setModelParams((prev) => ({ ...prev, [key]: value }))

  const [autoCandidates, setAutoCandidatesState] = useState<string[] | null>(
    Array.isArray(advanced.auto_candidates) ? advanced.auto_candidates.map(String) : null,
  )
  // Unset = every catalog candidate; a saved subset keeps only ids the catalog still offers.
  const catalogCandidates = catalog?.auto.candidates ?? []
  const autoCandidatesValue = autoCandidates
    ? autoCandidates.filter((id) => catalogCandidates.length === 0 || catalogCandidates.includes(id))
    : catalogCandidates
  // Any horizon; new tasks start on the 25 h day-ahead default.
  const [horizonInput, setHorizonHours] = useState(advanced.horizon_hours ?? 25)
  // The field may be empty (0) or out of range mid-edit; every use takes 1–168 h (the crawl's limit).
  const horizonHours = Math.min(168, Math.max(1, horizonInput))
  // A saved range, else the profile's last week (a reopened task has a profile but may predate test ranges).
  const initialRange = initialTask?.eda_profile ? defaultTestRange(initialTask.eda_profile) : null
  const [testStart, setTestStart] = useState<string | null>(
    typeof advanced.test_start === 'string' ? advanced.test_start : (initialRange?.start ?? null),
  )
  const [testEnd, setTestEnd] = useState<string | null>(
    typeof advanced.test_end === 'string' ? advanced.test_end : (initialRange?.end ?? null),
  )
  function setTestRange(start: string, end: string) {
    setTestStart(start <= end ? start : end)
    setTestEnd(start <= end ? end : start)
  }
  const [rollingBacktestWindows, setRollingBacktestWindows] = useState(advanced.rolling_backtest_windows || 3)
  const [rollingStride, setRollingStride] = useState(advanced.rolling_stride || 24)

  // ── Runs ────────────────────────────────────────────────────────────────────
  const [runs, setRuns] = useState<ForecastTaskRun[]>([])

  // ── Schedule ────────────────────────────────────────────────────────────────
  const initialSchedule = initialTask?.schedule_policy?.mode === 'schedule' ? initialTask.schedule_policy : null
  const [executionMode, setExecutionMode] = useState<ExecutionMode>(initialSchedule ? 'schedule' : 'run_now')
  // Wall-clock time in `timezone` (a saved schedule shows its first run in its own zone, not the browser's).
  const [firstRunAt, setFirstRunAt] = useState(() =>
    initialSchedule?.firstRunAt
      ? dateToZonedTime(new Date(initialSchedule.firstRunAt), initialSchedule.timezone)
      : toLocalDateTimeString(new Date(Date.now() + 300_000)),
  )
  const [timezone, setTimezone] = useState(initialSchedule?.timezone || 'UTC')
  const hasSavedTimezone = Boolean(initialSchedule?.timezone)
  // New schedules default to the browser's zone; read after mount so server and client markup match.
  useEffect(() => {
    if (hasSavedTimezone) return
    let cancelled = false
    queueMicrotask(() => {
      if (!cancelled) setTimezone(browserTimeZone())
    })
    return () => {
      cancelled = true
    }
  }, [hasSavedTimezone])
  const [repeatEnabled, setRepeatEnabled] = useState(Boolean(initialSchedule?.repeatEveryDays))
  const [repeatEveryDays, setRepeatEveryDays] = useState(initialSchedule?.repeatEveryDays || 1)
  const scheduleKey = (instant: Date, repeat: number | null) => `${instant.toISOString()}|${repeat ?? 0}`
  const [savedScheduleKey, setSavedScheduleKey] = useState<string | null>(
    initialSchedule ? scheduleKey(new Date(initialSchedule.firstRunAt), initialSchedule.repeatEveryDays) : null,
  )
  /** The first run as an instant: the picked wall-clock time read in the picked timezone. */
  const firstRunInstant = zonedTimeToDate(firstRunAt, timezone)
  const scheduleSaved =
    executionMode === 'schedule' && savedScheduleKey === scheduleKey(firstRunInstant, repeatEnabled ? repeatEveryDays : null)

  // ── UI ──────────────────────────────────────────────────────────────────────
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [invalidField, setInvalidField] = useState<InvalidField | null>(null)
  const [typeResetNotice, setTypeResetNotice] = useState<string | null>(null)

  const [datasetsFailed, setDatasetsFailed] = useState(false)
  useEffect(() => {
    if (!token) return
    let active = true
    getDatasets(token)
      .then((list) => {
        if (!active) return
        setAvailableDatasets(list)
        setDatasetsFailed(false)
      })
      .catch(() => {
        if (active) setDatasetsFailed(true)
      })
      .finally(() => {
        if (active) setDatasetsLoadedToken(token)
      })
    return () => {
      active = false
    }
  }, [token])

  const catalogRequestKey = `${forecastType}:${token}`
  const [prevCatalogRequestKey, setPrevCatalogRequestKey] = useState(catalogRequestKey)
  if (prevCatalogRequestKey !== catalogRequestKey) {
    setPrevCatalogRequestKey(catalogRequestKey)
    setCatalogError(null)
  }

  // The model catalog depends on the forecast type (pretrained models are per target role).
  useEffect(() => {
    if (!token) return
    let live = true
    getForecastModelCatalog(forecastType, token)
      .then((next) => {
        if (!live) return
        // An empty / proxied response must not take the page down: treat it as "catalog unavailable".
        if (!next || !Array.isArray(next.models) || !Array.isArray(next.engines)) {
          setCatalogError('Model catalog unavailable.')
          return
        }
        setCatalog(next)
        // A model the catalog no longer offers (or cannot run) falls back to auto selection.
        setSelectedModelState((current) => {
          const known = next.models.find((m) => m.id === current)
          if (known?.available) return current
          setModelParams({})
          return 'auto'
        })
      })
      .catch((err: unknown) => {
        if (live) setCatalogError(err instanceof Error ? err.message : 'Model catalog unavailable.')
      })
    return () => {
      live = false
    }
  }, [forecastType, token])

  // Runs of the task: loaded once there is a task, then polled while any run is queued or running.
  // When a load fails the last rows stay; the run page has the authoritative state.
  const [runsFailed, setRunsFailed] = useState(false)
  const refreshRuns = useCallback(async () => {
    if (!token || taskId == null) return
    try {
      const next = await listForecastTaskRuns(taskId, token)
      setRuns(Array.isArray(next) ? next : [])
      setRunsFailed(false)
    } catch {
      setRunsFailed(true)
    }
  }, [taskId, token])
  useEffect(() => {
    if (!token || taskId == null) return
    let cancelled = false
    listForecastTaskRuns(taskId, token)
      .then((next) => {
        if (cancelled) return
        setRuns(Array.isArray(next) ? next : [])
        setRunsFailed(false)
      })
      .catch(() => {
        if (!cancelled) setRunsFailed(true)
      })
    return () => {
      cancelled = true
    }
  }, [taskId, token])
  const hasActiveRun = runs.some((run) => ACTIVE_RUN.has(run.status))
  useEffect(() => {
    if (!hasActiveRun) return
    const poll = window.setInterval(() => void refreshRuns(), RUN_POLL_MS)
    return () => window.clearInterval(poll)
  }, [hasActiveRun, refreshRuns])

  const derivedDurationDays = useMemo(() => {
    if (!startDate || !endDate) return null
    const diff = new Date(endDate).getTime() - new Date(startDate).getTime()
    return Math.max(0, Math.round(diff / DAY_MS))
  }, [startDate, endDate])

  /** A new dataset invalidates the profile: the profile card waits for the next "Profile". */
  function setSelectedDatasetId(id: number | null) {
    if (id === selectedDatasetId) return
    setSelectedDatasetIdState(id)
    setEdaProfile(null)
    setIngestionState('empty')
    setIngestError(null)
  }

  function handleTypeChange(newType: ForecastType) {
    if (newType === forecastType) return
    setForecastType(newType)
    setTypeResetNotice(
      `Forecast type changed to ${FORECAST_TYPE_LABELS[newType]}. Model metric defaults, feature pack recommendations, and target mappings were refreshed.`,
    )
    setTargetColumn(datasetColumns ? (guessTargetColumn(datasetColumns, newType) ?? '') : '')
    setSelectedCovariates(DEFAULT_FEATURE_PACKS[newType])
  }

  // Profile / crawl / run calls on a new page share one draft task instead of creating one each.
  const draftRef = useRef<Promise<number> | null>(null)
  async function ensureTask(fields: { datasetId?: number; startDate?: string; endDate?: string }): Promise<number> {
    if (taskId != null) return taskId
    draftRef.current ??= createForecastTask({ name: taskName, forecastType, ...fields }, token).then((draft) => {
      setTaskId(draft.id)
      return draft.id
    })
    try {
      return await draftRef.current
    } catch (err) {
      draftRef.current = null
      throw err
    }
  }

  async function handleCrawlHistorical() {
    if (!token) return
    setIngestionState('ingesting')
    setEdaProfile(null)
    setIngestError(null)
    try {
      const startIso = new Date(startDate).toISOString()
      const endIso = new Date(endDate).toISOString()
      const activeTaskId = await ensureTask({ startDate: startIso, endDate: endIso })
      const res = await crawlHistoricalData(
        activeTaskId,
        { provider: 'ioe', endpoint: apiEndpoint, startDate: startIso, endDate: endIso },
        token,
      )
      // A crawl creates a new dataset the list doesn't know yet; fetch it so its header drives the mapping.
      const crawled = await getDataset(res.dataset_id, token)
      setAvailableDatasets((prev) => [...prev.filter((d) => d.id !== crawled.id), crawled])
      setSelectedDatasetIdState(res.dataset_id)
      applyProfile(res.eda_profile)
    } catch (err: unknown) {
      setIngestError(err instanceof Error ? err.message : 'Ingestion failed.')
      setIngestionState('failed')
    }
  }

  function applyProfile(profile: EDAProfile) {
    setEdaProfile(profile)
    // Keep a test range that still fits the new data; otherwise the last week is scored.
    const range = defaultTestRange(profile)
    if (range && !(testStart && testEnd && testStart >= range.first && testEnd <= range.last && testStart > range.first)) {
      setTestStart(range.start)
      setTestEnd(range.end)
    }
    if (profile.target_column) setTargetColumn(profile.target_column)
    if (profile.timestamp_column) setTimestampColumn(profile.timestamp_column)
    setIngestionState('profiled')
  }

  /**
   * Profile the selected dataset. The timestamp is always auto-detected; the target is the guessed /
   * chosen column, else the backend picks the first numeric one. `target` re-profiles for another target.
   */
  async function profile(target?: string) {
    if (!token || !selectedDatasetId) return
    const column = (c: string) => (c && (!datasetColumns || datasetColumns.includes(c)) ? c : undefined)
    const requestedTarget = column(target ?? targetColumn)
    const requestedTimestamp = column(timestampColumn)
    if (target) setReprofiling(true)
    else {
      setIngestionState('ingesting')
      setEdaProfile(null)
    }
    setIngestError(null)
    try {
      const activeTaskId = await ensureTask({ datasetId: selectedDatasetId })
      const result = await profileForecastTask(
        activeTaskId,
        { datasetId: selectedDatasetId, targetColumn: requestedTarget, timestampColumn: requestedTimestamp },
        token,
      )
      applyProfile(result)
      if (invalidField === 'target' || invalidField === 'data') {
        setInvalidField(null)
        setFormError(null)
      }
    } catch (err: unknown) {
      setIngestError(err instanceof Error ? err.message : 'Profiling failed.')
      if (!target) setIngestionState('failed')
    } finally {
      setReprofiling(false)
    }
  }

  function changeTarget(column: string) {
    if (column === targetColumn) return
    setTargetColumn(column)
    if (edaProfile && selectedDatasetId) void profile(column)
  }

  /** Crawl every provider-backed weather feature for the horizon with the chosen weather model. */
  async function handleCrawlCovariates() {
    if (!token || taskId == null) return
    const features = [...WEATHER_FEATURES]
    const started: CovariateCrawlState = {
      status: 'crawling',
      model: weatherModel,
      horizonHours,
      features,
      startedAt: new Date().toISOString(),
      finishedAt: null,
      result: null,
      error: null,
    }
    setCrawl(started)
    try {
      const result = await crawlForecastData(taskId, { provider: covariateProvider, model: weatherModel, horizonHours, features }, token)
      const done: CovariateCrawlState = { ...started, status: 'done', finishedAt: new Date().toISOString(), result }
      setCrawl(done)
      // The feature table opens collapsed with the recommended pack already picked.
      applyRecommendedPack(result.available_features)
      // Saved straight away (like the profile), so a reload or Back from a result keeps the feature table.
      await updateForecastTask(
        taskId,
        { useMultivariate: true, covariateProvider, covariateProviderConfig: { model: weatherModel, crawl: done } },
        token,
      ).catch(() => {
        setFormError('The crawl finished but could not be saved with the task; it will be saved on the next run.')
      })
    } catch (err: unknown) {
      setCrawl({
        ...started,
        status: 'failed',
        finishedAt: new Date().toISOString(),
        error: err instanceof Error ? err.message : 'The provider did not answer.',
      })
    }
  }

  /**
   * Recommended covariates: a pretrained model's trained inputs the dataset has (it reads nothing else);
   * otherwise the type's pack, limited to what the table offers (crawled weather unless "In file", opted-in
   * seasonal).
   */
  const recommendedCovariates =
    modelInputs.length > 0
      ? modelInputs.filter((c) => !datasetColumns || datasetColumns.includes(c))
      : DEFAULT_FEATURE_PACKS[forecastType]
  function applyRecommendedPack(weather: string[] = crawledWeather) {
    if (modelInputs.length > 0) {
      setSelectedCovariates(recommendedCovariates)
      return
    }
    const offeredWeather = fileColumns ? [] : weather
    if (recommendedCovariates.some((id) => SEASONAL_FEATURES.has(id))) setSeasonalFeaturesState(true)
    setSelectedCovariates(recommendedCovariates.filter((id) => !WEATHER_FEATURES.has(id) || offeredWeather.includes(id)))
  }

  function fail(field: InvalidField, message: string) {
    setFormError(message)
    setInvalidField(field)
    if (field === 'name') {
      nameRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
      nameRef.current?.focus?.()
    } else if (field === 'target') {
      targetRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
      targetRef.current?.focus?.()
    } else if (field === 'data') {
      dataRef?.current?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
    }
  }

  async function deleteRun(experimentId: number) {
    try {
      await deleteExperiment(experimentId, token)
    } catch (err: unknown) {
      setFormError(err instanceof Error ? `Run #${experimentId} could not be deleted: ${err.message}` : `Run #${experimentId} could not be deleted.`)
      return
    }
    setRuns((prev) => prev.filter((run) => run.experiment_id !== experimentId))
    void refreshRuns()
  }

  async function renameTask(name: string) {
    const next = name.trim()
    if (!next || next === taskName) return
    setTaskName(next)
    if (taskId == null) return
    try {
      await updateForecastTask(taskId, { name: next }, token)
    } catch (err: unknown) {
      setFormError(err instanceof Error ? `The new name could not be saved: ${err.message}` : 'The new name could not be saved.')
    }
  }

  const [cancellingSchedule, setCancellingSchedule] = useState(false)
  async function cancelSchedule() {
    if (savedScheduleKey != null && taskId != null) {
      setCancellingSchedule(true)
      try {
        await deleteForecastTaskSchedule(taskId, token)
      } catch (err: unknown) {
        setFormError(err instanceof Error ? `The schedule could not be cancelled: ${err.message}` : 'The schedule could not be cancelled.')
        return
      } finally {
        setCancellingSchedule(false)
      }
      setSavedScheduleKey(null)
    }
    setExecutionMode('run_now')
  }

  /** Checks the configuration can run; on failure shows why (next to the Run button) and returns false. */
  function validateRun(): boolean {
    setFormError(null)
    setInvalidField(null)

    if (!taskName.trim()) {
      fail('name', 'Forecast name is required.')
      return false
    }
    if (!selectedDatasetId || !edaProfile) {
      fail('data', 'Profile a dataset first: pick one under Historical data and press "Profile selected dataset".')
      return false
    }
    if (!targetColumn.trim()) {
      fail('target', 'Target column mapping is required.')
      return false
    }
    // A pretrained model reads exactly its trained inputs: say whether the dataset lacks one or it is unticked.
    const modelName = modelInfo?.name ?? 'This model'
    const notInDataset = modelInputs.filter((c) => datasetColumns != null && !datasetColumns.includes(c))
    if (notInDataset.length > 0) {
      setFormError(`${modelName} was trained on ${notInDataset.join(', ')}, which the selected dataset does not have. Pick a dataset with these columns.`)
      return false
    }
    const unticked = modelInputs.filter((c) => !useMultivariate || !selectedCovariates.includes(c))
    if (unticked.length > 0) {
      setFormError(`${modelName} runs only on the covariates it was trained on. Select ${unticked.join(', ')} under Optional multivariate covariates.`)
      return false
    }
    return true
  }

  const schedule = {
    firstRunAt: firstRunInstant.toISOString(),
    timezone,
    repeatEveryDays: repeatEnabled ? repeatEveryDays : null,
  }

  /** The task as configured on screen: what is saved before a run and what a batch entry snapshots. */
  function buildPayload(): ForecastTaskCreatePayload {
    return {
      name: taskName,
      forecastType,
      datasetId: selectedDatasetId ?? undefined,
      targetColumn,
      timestampColumn: timestampColumn || undefined,
      // The date range belongs to the IoE crawl. Sending it for a workspace dataset would count as a
      // data change on every save and the backend would drop the profile.
      ...(sourceTab === 'api'
        ? { startDate: new Date(startDate).toISOString(), endDate: new Date(endDate).toISOString() }
        : {}),
      useMultivariate,
      covariateProvider: useMultivariate ? covariateProvider : undefined,
      covariateProviderConfig: { model: weatherModel, crawl: crawl?.status === 'done' ? crawl : null },
      // Only covariates the table offers: file columns ("In file", even when named like a crawled weather
      // feature), crawled weather, opted-in seasonal, lags and market.
      selectedCovariates: useMultivariate
        ? selectedCovariates.filter(
            (id) =>
              fileColumns?.includes(id) ||
              ((!WEATHER_FEATURES.has(id) || (!fileColumns && crawledWeather.includes(id))) &&
                (!SEASONAL_FEATURES.has(id) || seasonalFeatures)),
          )
        : [],
      modelId: selectedModel,
      metrics: ALL_METRICS,
      primaryMetric: PRIMARY_METRIC,
      advancedConfig: {
        horizon_hours: horizonHours,
        // Only TiDE takes a user lookback (never below the window it was trained on); others keep their default.
        lookback_days:
          selectedModel === 'tide' && lookbackDays != null
            ? Math.max(lookbackDays, modelInfo?.lookback?.min_days ?? 1)
            : undefined,
        model_params: modelParams,
        auto_candidates: selectedModel === 'auto' ? autoCandidatesValue : undefined,
        test_start: testStart,
        test_end: testEnd,
        rolling_backtest_windows: rollingBacktestWindows,
        rolling_stride: rollingStride,
        quantiles: [0.1, 0.5, 0.9],
      },
      schedulePolicy:
        executionMode === 'schedule' ? { mode: 'schedule' as const, ...schedule } : { mode: 'run_now' as const },
    }
  }

  // ── Batch: several configurations run one after another, then compared in Compare runs ──────────────
  const [batch, setBatch] = useState<BatchEntry[]>([])
  const [batchProgress, setBatchProgress] = useState<{ done: number; total: number } | null>(null)

  /** Snapshots the on-screen configuration as one batch entry (validated like a run). */
  function addToBatch() {
    if (!validateRun()) return
    const payload = buildPayload()
    const covariates = payload.selectedCovariates?.length ?? 0
    const lookback = payload.advancedConfig?.lookback_days
    const label = [
      modelInfo?.name ?? selectedModel,
      `${horizonHours} h`,
      typeof lookback === 'number' ? `lookback ${lookback * 24} h` : null,
      `${covariates} covariate${covariates === 1 ? '' : 's'}`,
    ]
      .filter(Boolean)
      .join(' · ')
    // A batch that has fully run stays listed with its run IDs until the next configuration starts a new one.
    setBatch((prev) => {
      const kept = prev.every((entry) => entry.runId != null) ? [] : prev
      return [...kept, { id: (prev.at(-1)?.id ?? 0) + 1, label, payload, runId: null }]
    })
  }

  function removeFromBatch(id: number) {
    setBatch((prev) => prev.filter((entry) => entry.id !== id))
  }

  /** Saves the task with each entry's configuration and starts its run, in order; the task ends on the last. */
  async function runBatch() {
    const pending = batch.filter((entry) => entry.runId == null)
    if (pending.length === 0) return
    setFormError(null)
    setIsSubmitting(true)
    setBatchProgress({ done: 0, total: pending.length })
    let savedTaskId = taskId
    try {
      for (const [index, entry] of pending.entries()) {
        const payload = { ...entry.payload, schedulePolicy: { mode: 'run_now' as const } }
        savedTaskId = savedTaskId != null
          ? (await updateForecastTask(savedTaskId, payload, token)).id
          : (await createForecastTask(payload, token)).id
        setTaskId(savedTaskId)
        const run = await runForecastTask(savedTaskId, token)
        setBatch((prev) => prev.map((e) => (e.id === entry.id ? { ...e, runId: run.experiment_id } : e)))
        setBatchProgress({ done: index + 1, total: pending.length })
      }
    } catch (err: unknown) {
      setFormError(err instanceof Error ? `Batch stopped: ${err.message}` : 'Batch stopped.')
    } finally {
      if (savedTaskId != null) {
        const next = await listForecastTaskRuns(savedTaskId, token).catch(() => null)
        setRunsFailed(next == null)
        if (Array.isArray(next)) setRuns(next)
      }
      setBatchProgress(null)
      setIsSubmitting(false)
    }
  }

  async function handlePrimarySubmit() {
    // Two or more saved configurations: the primary action runs the batch.
    if (executionMode === 'run_now' && batch.filter((entry) => entry.runId == null).length > 1) return runBatch()
    if (!validateRun()) return

    setIsSubmitting(true)
    try {
      const payload = buildPayload()
      const savedTaskId = taskId != null
        ? (await updateForecastTask(taskId, payload, token)).id
        : (await createForecastTask(payload, token)).id
      setTaskId(savedTaskId)

      if (executionMode === 'run_now') {
        // Playground: the run starts in place and lands in the comparison table as it progresses.
        await runForecastTask(savedTaskId, token)
        const next = await listForecastTaskRuns(savedTaskId, token)
        setRuns(Array.isArray(next) ? next : [])
      } else {
        // Playground: stay here; the comparison shows the scheduled run counting down.
        await scheduleForecastTask(savedTaskId, schedule, token)
        setSavedScheduleKey(scheduleKey(firstRunInstant, schedule.repeatEveryDays))
      }
    } catch (err: unknown) {
      setFormError(err instanceof Error ? err.message : 'Operation failed.')
    } finally {
      setIsSubmitting(false)
    }
  }

  return {
    isEditing,
    initialName: initialTask?.name ?? '',
    taskId,
    // definition
    taskName,
    setTaskName,
    renameTask,
    forecastType,
    handleTypeChange,
    // data
    sourceTab,
    setSourceTab,
    apiEndpoint,
    setApiEndpoint,
    startDate,
    setStartDate,
    endDate,
    setEndDate,
    derivedDurationDays,
    selectedDatasetId,
    setSelectedDatasetId,
    availableDatasets,
    datasetsLoading,
    selectedDataset,
    edaProfile,
    ingestionState,
    reprofiling,
    ingestError,
    handleCrawlHistorical,
    handleProfileDataset: () => profile(),
    datasetColumns,
    targetOptions,
    // target & features
    targetColumn,
    changeTarget,
    timestampColumn,
    useMultivariate,
    setUseMultivariate,
    covariateProvider,
    setCovariateProvider,
    selectedCovariates,
    setSelectedCovariates,
    weatherModel,
    setWeatherModel,
    crawl,
    handleCrawlCovariates,
    crawledWeather,
    seasonalFeatures,
    setSeasonalFeatures,
    applyRecommendedPack: () => applyRecommendedPack(),
    datasetsFailed,
    runsFailed,
    // model & metrics
    catalog,
    catalogError,
    selectedModel,
    setSelectedModel,
    modelInfo,
    modelInputs,
    fileColumns,
    modelParams,
    setModelParam,
    lookbackDays,
    setLookbackDays,
    selectedMetrics: ALL_METRICS,
    primaryMetric: PRIMARY_METRIC,
    autoCandidates: autoCandidatesValue,
    setAutoCandidates: setAutoCandidatesState,
    horizonHours: horizonInput,
    setHorizonHours,
    testStart,
    testEnd,
    setTestRange,
    rollingBacktestWindows,
    setRollingBacktestWindows,
    rollingStride,
    setRollingStride,
    // runs
    runs,
    // schedule
    executionMode,
    setExecutionMode,
    firstRunAt,
    setFirstRunAt,
    firstRunInstant,
    timezone,
    setTimezone,
    repeatEnabled,
    setRepeatEnabled,
    repeatEveryDays,
    setRepeatEveryDays,
    scheduleSaved,
    hasSavedSchedule: savedScheduleKey != null,
    deleteRun,
    cancelSchedule,
    cancellingSchedule,
    // ui
    drawerOpen,
    setDrawerOpen,
    isSubmitting,
    formError,
    invalidField,
    handlePrimarySubmit,
    batch,
    addToBatch,
    removeFromBatch,
    batchProgress,
    typeResetNotice,
    dismissTypeResetNotice: () => setTypeResetNotice(null),
  }
}

/** Every run reports these; the primary one ranks the auto tournament. */
const ALL_METRICS: ForecastMetric[] = ['mae', 'rmse', 'smape', 'wql']
const PRIMARY_METRIC: ForecastMetric = 'rmse'

/** Default test range for a profile: its last 7 days (fewer on short data, always leaving a training day). */
function defaultTestRange(profile: EDAProfile): { first: string; last: string; start: string; end: string } | null {
  const days = profile.daily_overview?.map((d) => d.date) ?? []
  if (days.length < 2) return null
  const first = days[0]
  const last = days[days.length - 1]
  const start = days[Math.max(1, days.length - 7)]
  return { first, last, start, end: last }
}

function isWeatherModel(value: unknown): value is WeatherModel {
  return WEATHER_MODELS.some((m) => m.id === value)
}

/** A crawl saved in `covariate_provider_config.crawl`, if it has the shape the card needs. */
function savedCrawl(value: unknown): CovariateCrawlState | null {
  if (!value || typeof value !== 'object') return null
  if (!('status' in value) || value.status !== 'done' || !('result' in value) || !value.result) return null
  if (!('model' in value) || !isWeatherModel(value.model)) return null
  // Validated just enough for the card: it was written by this hook when the crawl finished.
  const crawl: CovariateCrawlState = value as CovariateCrawlState
  return crawl
}

function selectedCovariatesInitial(task: ForecastTask | null | undefined, type: ForecastType): string[] {
  return task?.selected_covariates && task.selected_covariates.length > 0 ? task.selected_covariates : DEFAULT_FEATURE_PACKS[type]
}

/** Calendar/cyclic helper features that are never the forecast target. */
const CALENDAR_FEATURE = /^(hour|day_of_week|day_of_year|month|week|year|holiday.*|is_weekend|.*_(sin|cos))$/i

/**
 * Column names that mean the forecast type's measured quantity. Generic units (`kWh`, `kW`) are
 * deliberately absent: a demand file has several kWh columns (nominated plan, realised load,
 * imbalance) and picking the first would forecast the wrong one.
 */
const TARGET_HINTS: Record<ForecastType, RegExp> = {
  electric_demand: /realisatie|realised|realized|actual|load|demand|consumption/i,
  pv_generation: /\bpv\b|pv_|solar|generation|yield/i,
  market_price: /price|tariff|eur_?\/?mwh/i,
  heat_demand: /heat|thermal/i,
}

export function guessTimestampColumn(columns: string[]): string | null {
  return columns.find((c) => /^(timestamp|datetime|date_?time|time|date)$/i.test(c)) ?? columns.find((c) => /date|time/i.test(c)) ?? null
}

/** The single column matching the forecast type, or null when none or several match (the user picks). */
export function guessTargetColumn(columns: string[], type: ForecastType): string | null {
  const timestamp = guessTimestampColumn(columns)
  const matches = columns.filter((c) => c !== timestamp && !CALENDAR_FEATURE.test(c) && TARGET_HINTS[type].test(c))
  return matches.length === 1 ? matches[0] : null
}
