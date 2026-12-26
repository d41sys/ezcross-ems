'use client'

import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Play } from '@/components/ui/solar-icons'
import {
  Alert,
  Button,
  ChartCard,
  DatePicker,
  Field,
  FieldLabel,
  FileUpload,
  Progress,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  Text,
  parseLocalDateString,
  toLocalDateString,
} from '@/components/ui'
import { EnergyTimeSeriesChart, inferSamplesPerDay } from '@/components/charts/energy-time-series-chart'
import { forecastSeries } from '@/components/charts/forecast-series'
import { IN_FILE_PROVIDER } from '@/components/forecasting/forecast-options'
import { guessTargetColumn, guessTimestampColumn } from '@/components/forecasting/use-forecast-workbench'
import {
  findInferenceFallback,
  normalizeForecastRows,
  pointsFromRows,
  type ForecastDataRow,
} from '@/components/forecasting/results/run-data'
import { getDatasetPreview, uploadDataset, type Dataset, type DatasetCategory } from '@/lib/api/datasets'
import { getExperiment, getExperimentResults, type ExperimentResults } from '@/lib/api/experiments'
import {
  createForecastTask,
  getForecastModelCatalog,
  runForecastTask,
  updateForecastTask,
  type ForecastModelCatalog,
  type ForecastTask,
  type ForecastTaskCreatePayload,
  type ForecastType,
} from '@/lib/api/forecast-tasks'
import { formatNumber } from '@/lib/formatters'
import { ParamRow } from './config-fields'

const POLL_MS = 1500
/** Consecutive failed status reads tolerated before the run view gives up (the run itself keeps going). */
const MAX_POLL_FAILURES = 3
const AUTO = 'auto'
const UPLOAD_CATEGORY: Record<ForecastType, DatasetCategory> = {
  electric_demand: 'DEMAND',
  pv_generation: 'PV',
  market_price: 'TARIFF',
  heat_demand: 'OTHER',
}

/** A completed run: the saved forecast task, its run and the scored rows (forecast next to actual). */
export interface ForecastRunResult {
  task: ForecastTask
  experimentId: number
  rows: ForecastDataRow[]
}

type Phase =
  | { kind: 'idle' }
  | { kind: 'starting' }
  | { kind: 'running'; task: ForecastTask; experimentId: number; status: string; progress: number | null }
  | { kind: 'failed'; message: string }
  | { kind: 'done'; result: ForecastRunResult; results: ExperimentResults; summary: string }

export interface ForecastRunnerProps {
  forecastType: ForecastType
  token: string
  /** Name of the forecast task behind the runs, so it traces back to its building. */
  taskName: string
  /** Identifies the building source (profile or asset reference) the task belongs to; stored on the task. */
  binding: string
  /** Workspace datasets (`null` while loading, or when loading failed). */
  datasets: readonly Dataset[] | null
  datasetsFailed?: boolean
  /** Forecast tasks (`null` while loading, or when loading failed); the task bound to `binding` is updated in place, others never. */
  tasks: readonly ForecastTask[] | null
  tasksFailed?: boolean
  /** A task was created or updated for a run. */
  onTaskSaved: (task: ForecastTask) => void
  onDatasetCreated: (dataset: Dataset) => void
  disabled?: boolean
  /** What the caller does with a completed run (import it, attach it); shown under the chart. */
  children?: (result: ForecastRunResult) => ReactNode
}

const errorText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback)

/**
 * Runs a real forecast from a workspace dataset (or a CSV added here) with the chosen algorithm, follows
 * the run until it ends and charts the scored window inline: forecast against the actuals it was
 * scored on. The window is the last days of the data (or the dates picked), never an extension of it.
 */
export function ForecastRunner({ forecastType, token, taskName, binding, datasets, datasetsFailed = false, tasks, tasksFailed = false, onTaskSaved, onDatasetCreated, disabled = false, children }: ForecastRunnerProps) {
  const [datasetId, setDatasetId] = useState<number | null>(null)
  const [previewColumns, setPreviewColumns] = useState<{ id: number; columns: string[] } | null>(null)
  const [target, setTarget] = useState('')
  const [timestamp, setTimestamp] = useState('')
  const [modelId, setModelId] = useState(AUTO)
  const [catalog, setCatalog] = useState<ForecastModelCatalog | null>(null)
  const [catalogError, setCatalogError] = useState<string | null>(null)
  const [horizon, setHorizon] = useState('24')
  const [testStart, setTestStart] = useState('')
  const [testEnd, setTestEnd] = useState('')
  const [uploading, setUploading] = useState(false)
  const [inputError, setInputError] = useState<string | null>(null)
  const [phase, setPhase] = useState<Phase>({ kind: 'idle' })

  const dataset = datasets?.find((d) => d.id === datasetId) ?? null
  const storedColumns = dataset?.metadata_?.columns
  const columns = storedColumns ?? (previewColumns?.id === datasetId ? previewColumns.columns : null)
  const columnsKey = columns?.join('\u0000') ?? null

  const catalogKey = `${forecastType}:${token}`
  const [prevCatalogKey, setPrevCatalogKey] = useState(catalogKey)
  if (prevCatalogKey !== catalogKey) {
    setPrevCatalogKey(catalogKey)
    setCatalog(null)
    setCatalogError(null)
  }

  // The model catalog of this forecast type.
  useEffect(() => {
    let live = true
    getForecastModelCatalog(forecastType, token)
      .then((next) => live && setCatalog(next))
      .catch((err: unknown) => live && setCatalogError(errorText(err, 'The algorithm list is unavailable.')))
    return () => {
      live = false
    }
  }, [forecastType, token])

  // A dataset without stored column metadata is read through its preview.
  useEffect(() => {
    if (!dataset || storedColumns) return
    let live = true
    getDatasetPreview(dataset.id, token, 1)
      .then((preview) => live && setPreviewColumns({ id: dataset.id, columns: preview.columns }))
      .catch((err: unknown) => live && setInputError(errorText(err, `Could not read the columns of ${dataset.name}.`)))
    return () => {
      live = false
    }
  }, [dataset, storedColumns, token])

  // Columns the dataset offers: guess the timestamp and the target; the target stays empty when ambiguous.
  const columnGuessKey = columns ? `${columnsKey ?? ''}|${forecastType}` : null
  const [prevColumnGuessKey, setPrevColumnGuessKey] = useState<string | null>(null)
  if (columns && prevColumnGuessKey !== columnGuessKey) {
    setPrevColumnGuessKey(columnGuessKey)
    setTimestamp(guessTimestampColumn(columns) ?? '')
    setTarget(guessTargetColumn(columns, forecastType) ?? '')
  }

  const model = catalog?.models.find((m) => m.id === modelId) ?? null
  const requiredInputs = model?.required_covariates ?? []
  const missingInputs = columns ? requiredInputs.filter((c) => !columns.includes(c)) : []
  const horizonHours = Math.min(168, Math.max(1, Math.round(Number(horizon)) || 24))
  const windowIncomplete = Boolean(testStart) !== Boolean(testEnd)
  const windowReversed = Boolean(testStart && testEnd) && testStart > testEnd

  const running = phase.kind === 'starting' || phase.kind === 'running'
  const blocker = tasks === null
    ? tasksFailed ? 'Your forecasts could not be loaded. Open this again in a moment.' : 'Loading forecasts…'
    : !dataset
      ? 'Pick the dataset to forecast from.'
      : !columns
        ? 'Reading the dataset columns…'
        : !timestamp || !target
          ? 'Choose the timestamp and target columns.'
          : modelId !== AUTO && !model?.available
            ? 'This algorithm is not available.'
            : missingInputs.length > 0
              ? `${model?.name} needs the columns ${missingInputs.join(', ')}.`
              : windowIncomplete
                ? 'Set both dates of the scored window, or neither.'
                : windowReversed
                  ? 'The scored window ends before it starts.'
                  : null

  async function addCsv(file: File) {
    setUploading(true)
    setInputError(null)
    try {
      const created = await uploadDataset(file, { name: `${taskName} · ${file.name}`, category: UPLOAD_CATEGORY[forecastType] }, token)
      onDatasetCreated(created)
      setDatasetId(created.id)
    } catch (err) {
      setInputError(errorText(err, 'Could not add the CSV.'))
    } finally {
      setUploading(false)
    }
  }

  async function run() {
    if (!dataset || blocker) return
    setPhase({ kind: 'starting' })
    try {
      const payload: ForecastTaskCreatePayload = {
        name: taskName,
        historicalSource: { kind: 'upload', datasetId: dataset.id, binding },
        forecastType,
        datasetId: dataset.id,
        targetColumn: target,
        timestampColumn: timestamp,
        useMultivariate: requiredInputs.length > 0,
        covariateProvider: requiredInputs.length > 0 ? IN_FILE_PROVIDER : undefined,
        selectedCovariates: requiredInputs,
        modelId,
        metrics: ['mae', 'rmse', 'smape', 'wql'],
        primaryMetric: 'rmse',
        advancedConfig: {
          horizon_hours: horizonHours,
          test_start: testStart || null,
          test_end: testEnd || null,
          quantiles: [0.1, 0.5, 0.9],
        },
        schedulePolicy: { mode: 'run_now' },
      }
      // Only a task this same source created earlier is updated; any other task is left as it is.
      const existing = tasks?.find((t) => t.forecast_type === forecastType && t.historical_source?.binding === binding)
      const saved = existing ? await updateForecastTask(existing.id, payload, token) : await createForecastTask(payload, token)
      onTaskSaved(saved)
      const started = await runForecastTask(saved.id, token)
      setPhase({ kind: 'running', task: saved, experimentId: started.experiment_id, status: started.status, progress: null })
    } catch (err) {
      setPhase({ kind: 'failed', message: errorText(err, 'The forecast could not be started.') })
    }
  }

  // Follow the started run until it ends; polling stops when it ends, the run changes or this unmounts.
  const followed = phase.kind === 'running' ? phase : null
  const followedTask = followed?.task
  const followedId = followed?.experimentId ?? null
  useEffect(() => {
    if (followedId === null || !followedTask) return
    let live = true
    let inFlight = false
    let failures = 0
    const summary = `Run ${followedId} · ${model?.name ?? 'Auto'} · ${dataset?.name ?? 'dataset'} · ${target}`
    const stop = () => {
      live = false
      window.clearInterval(timer)
    }
    const tick = async () => {
      if (inFlight || !live) return
      inFlight = true
      try {
        const experiment = await getExperiment(followedId, token)
        if (!live) return
        failures = 0
        if (experiment.status === 'completed') {
          const results = await getExperimentResults(followedId, token)
          if (!live) return
          stop()
          const rows = normalizeForecastRows(results.forecastRows)
          setPhase(
            rows.length === 0
              ? { kind: 'failed', message: 'The run completed but returned no forecast rows to chart.' }
              : { kind: 'done', result: { task: followedTask, experimentId: followedId, rows }, results, summary },
          )
        } else if (experiment.status === 'failed' || experiment.status === 'cancelled') {
          stop()
          setPhase({ kind: 'failed', message: experiment.errorMessage ?? `The run ${experiment.status}.` })
        } else {
          setPhase((current) =>
            current.kind === 'running' && current.experimentId === followedId
              ? { ...current, status: experiment.status, progress: experiment.progressPct }
              : current,
          )
        }
      } catch (err) {
        if (!live) return
        failures += 1
        if (failures >= MAX_POLL_FAILURES) {
          stop()
          setPhase({ kind: 'failed', message: errorText(err, 'Could not read the run status.') })
        }
      } finally {
        inFlight = false
      }
    }
    const timer = window.setInterval(() => void tick(), POLL_MS)
    void tick()
    return () => {
      live = false
      window.clearInterval(timer)
    }
    // The run being followed is the only input; the labels are read once when it starts.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [followedId, token])

  const result = phase.kind === 'done' ? phase : null
  const points = useMemo(() => (result ? pointsFromRows(result.result.rows) : []), [result])
  const chartTarget = result?.result.task.target_column ?? target
  // A dataset column can contain energy rather than power; never relabel its values as kW.
  const unit = chartTarget.match(/\[([^\]]+)\]/)?.[1] ?? chartTarget.match(/_(kWh|kW|MWh|MW|Wh|W)$/i)?.[1] ?? ''
  const series = useMemo(
    () =>
      forecastSeries({
        actual: points.map((p) => p.actual),
        forecast: points.map((p) => p.forecasted),
        lower: points.some((p) => p.p10 != null) ? points.map((p) => p.p10) : [],
        upper: points.some((p) => p.p90 != null) ? points.map((p) => p.p90) : [],
        unit,
      }),
    [points, unit],
  )
  const labels = useMemo(() => points.map((p) => p.t), [points])
  const fallback = result ? findInferenceFallback(result.results) : null
  const metricText = result
    ? (['mae', 'rmse'] as const)
        .filter((key) => typeof result.results.metrics?.[key] === 'number')
        .map((key) => `${key.toUpperCase()} ${formatNumber(result.results.metrics[key], 2)} ${unit}`)
        .join(' · ')
    : ''
  const days = new Set(points.map((p) => p.day)).size

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-2">
        <Select value={datasetId === null ? '' : String(datasetId)} onValueChange={(next) => setDatasetId(Number(next))} disabled={datasets === null || running || datasets.length === 0}>
          <SelectTrigger aria-label="Forecast history dataset" className="min-w-0 flex-1 text-xs">
            <SelectValue placeholder={datasetsFailed && datasets === null ? 'Datasets could not be loaded' : datasets === null ? 'Loading…' : datasets.length ? 'Select the history to forecast from' : 'No datasets yet — add a CSV'} />
          </SelectTrigger>
          <SelectContent>
            {(datasets ?? []).map((d) => (
              <SelectItem key={d.id} value={String(d.id)}>
                <span className="flex items-center gap-3">
                  <Text as="span" size="sm">
                    {d.name}
                  </Text>
                  <Text as="span" size="xs" mono tone="muted">
                    {d.row_count == null ? d.file_type : `${formatNumber(d.row_count)} rows`}
                  </Text>
                </span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <FileUpload
          variant="button"
          inputLabel="Add forecast history CSV"
          accept=".csv,text/csv"
          disabled={uploading || running}
          buttonVariant="outline"
          buttonSize="sm"
          buttonClassName="shrink-0"
          onSelect={(file) => void addCsv(file)}
          icon={uploading ? <Spinner variant="ring" size="xs" ariaLabel="Uploading" /> : undefined}
        >
          {uploading ? 'Adding…' : 'Add CSV'}
        </FileUpload>
      </div>

      {columns ? (
        <div className="grid grid-cols-2 gap-2">
          <Select value={timestamp} onValueChange={setTimestamp} disabled={running}>
            <SelectTrigger aria-label="Timestamp column" className="min-w-0 text-xs">
              <SelectValue placeholder="Timestamp column" />
            </SelectTrigger>
            <SelectContent>
              {columns.map((c) => (
                <SelectItem key={c} value={c}>
                  {c}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={target} onValueChange={setTarget} disabled={running}>
            <SelectTrigger aria-label="Target column" className="min-w-0 text-xs">
              <SelectValue placeholder="Target column" />
            </SelectTrigger>
            <SelectContent>
              {columns
                .filter((c) => c !== timestamp)
                .map((c) => (
                  <SelectItem key={c} value={c}>
                    {c}
                  </SelectItem>
                ))}
            </SelectContent>
          </Select>
        </div>
      ) : null}

      <Select value={modelId} onValueChange={setModelId} disabled={running || catalog === null}>
        <SelectTrigger aria-label="Forecast algorithm" className="min-w-0 text-xs">
          <SelectValue placeholder={catalogError ? 'Algorithms unavailable' : 'Loading algorithms…'} />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={AUTO}>Auto · best of the available algorithms</SelectItem>
          {(catalog?.models ?? [])
            .filter((m) => m.id !== AUTO)
            .map((m) => {
              const lacks = columns ? m.required_covariates.filter((c) => !columns.includes(c)) : []
              return (
                <SelectItem key={m.id} value={m.id} disabled={!m.available || lacks.length > 0}>
                  {m.name}
                  {!m.available ? ` · ${m.unavailable_reason ?? 'unavailable'}` : lacks.length > 0 ? ` · needs ${lacks.join(', ')}` : ''}
                </SelectItem>
              )
            })}
        </SelectContent>
      </Select>
      {catalogError ? <Alert variant="danger" description={catalogError} /> : null}

      <ParamRow
        label="Horizon"
        hint="Hours forecast ahead of each scored day"
        unit="h"
        min={1}
        max={168}
        step={1}
        value={horizon}
        onChange={setHorizon}
      />
      <div className="grid grid-cols-2 gap-2">
        <Field>
          <FieldLabel htmlFor="forecast-scored-from">Scored from</FieldLabel>
          <DatePicker
            id="forecast-scored-from"
            value={parseLocalDateString(testStart)}
            onChange={(d) => setTestStart(d ? toLocalDateString(d) : '')}
            placeholder="Start date"
            disabled={running}
          />
        </Field>
        <Field>
          <FieldLabel htmlFor="forecast-scored-to">Scored to</FieldLabel>
          <DatePicker
            id="forecast-scored-to"
            value={parseLocalDateString(testEnd)}
            onChange={(d) => setTestEnd(d ? toLocalDateString(d) : '')}
            placeholder="End date"
            disabled={running}
          />
        </Field>
      </div>
      <Text size="xs" tone="muted" leading="relaxed" className="text-pretty">
        The model learns from the data before the scored window and is compared with what really happened in it. Without dates, the last days of the data are scored.
      </Text>

      <div className="flex items-center justify-between gap-3">
        <Text size="xs" tone="muted" className="min-w-0" truncate>
          {blocker ?? 'Ready to run.'}
        </Text>
        <Button type="button" size="sm" className="shrink-0" disabled={disabled || running || blocker !== null} onClick={() => void run()}>
          {running ? <Spinner variant="ring" size="xs" ariaLabel="Starting" /> : <Play aria-hidden />}
          Run forecast
        </Button>
      </div>

      {inputError ? <Alert variant="danger" description={inputError} /> : null}
      {phase.kind === 'failed' ? <Alert variant="danger" title="Forecast failed" description={phase.message} /> : null}

      {phase.kind === 'running' ? (
        <div role="status" className="flex flex-col gap-1.5">
          <Progress value={phase.progress ?? undefined} indeterminate={phase.progress == null} size="sm" aria-label="Forecast progress" />
          <Text size="xs" tone="muted">
            Run {phase.experimentId} · {phase.status}
            {phase.progress != null ? ` · ${Math.round(phase.progress)}%` : ''}
          </Text>
        </div>
      ) : null}

      {result ? (
        <div className="flex flex-col gap-2">
          {fallback ? (
            <Alert
              variant="warning"
              title="Baseline result"
              description={`${fallback.algorithm} did not run, so this forecast is a seasonal-naive baseline, not the chosen algorithm.${fallback.reason ? ` Reason: ${fallback.reason}.` : ''}`}
            />
          ) : null}
          <ChartCard
            title="Forecast vs actual"
            description={`${result.summary} · ${formatNumber(points.length)} values over ${days} day${days === 1 ? '' : 's'} (scored window)`}
            height={240}
          >
            <EnergyTimeSeriesChart
              labels={labels}
              series={series}
              samplesPerDay={inferSamplesPerDay(labels)}
              startDate={new Date(result.result.rows[0].timestamp)}
              className="h-full min-h-0 flex-1 rounded-lg border-0 bg-transparent p-0"
            />
          </ChartCard>
          {metricText ? (
            <Text size="xs" tone="muted" mono>
              {metricText}
            </Text>
          ) : null}
          {children?.(result.result)}
        </div>
      ) : null}
    </div>
  )
}
