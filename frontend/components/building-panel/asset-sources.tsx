'use client'

import { useId, useState } from 'react'
import {
  Alert,
  Badge,
  Button,
  Collapse,
  FileUpload,
  Link,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  Text,
  ToggleGroup,
  ToggleGroupItem,
} from '@/components/ui'
import { uploadDataset, type Dataset, type DatasetCategory } from '@/lib/api/datasets'
import type { ForecastTask, ForecastType } from '@/lib/api/forecast-tasks'
import { formatNumber } from '@/lib/formatters'
import { ForecastRunner } from './forecast-runner'

/**
 * What an asset can be linked to besides the demand and PV profiles the experiments read: one
 * reference per asset, stored in the asset's parameters under `source_refs.*` and read back from
 * there. The reference is data to model the asset from, not an experiment input.
 */
export interface AssetSourceSlot {
  /** Parameter key the reference is stored under. */
  key: string
  title: string
  forecastType: ForecastType
  /** Category an uploaded CSV is filed under in the workspace datasets. */
  category: DatasetCategory
  /** What the reference means for this asset, including whether experiments read it. */
  note: string
}

const NOT_READ = 'Stored with this asset as a reference. Experiments do not read it.'

export const ASSET_SOURCE_SLOTS: Record<string, AssetSourceSlot> = {
  SOLAR_PV: {
    key: 'source_refs.generation',
    title: 'Generation reference',
    forecastType: 'pv_generation',
    category: 'PV',
    note: 'Stored with this asset as a reference. Experiments read the PV generation profile above, not this.',
  },
  BATTERY: { key: 'source_refs.price_signal', title: 'Price signal reference', forecastType: 'market_price', category: 'TARIFF', note: NOT_READ },
  HEAT_PUMP: { key: 'source_refs.heat_demand', title: 'Heat demand reference', forecastType: 'heat_demand', category: 'OTHER', note: NOT_READ },
  BOILER: { key: 'source_refs.heat_demand', title: 'Heat demand reference', forecastType: 'heat_demand', category: 'OTHER', note: NOT_READ },
  EV_CHARGER: { key: 'source_refs.charging_load', title: 'Charging load reference', forecastType: 'electric_demand', category: 'DEMAND', note: NOT_READ },
}

/** A dataset or forecast attached to an asset. */
export interface SourceRef {
  kind: 'dataset' | 'forecast'
  id: number
  name: string
}

/** The stored value as a reference, or null when nothing (or something unreadable) is stored. */
export function parseSourceRef(value: unknown): SourceRef | null {
  if (typeof value !== 'object' || value === null) return null
  const { kind, id, name } = value as Record<string, unknown>
  if ((kind !== 'dataset' && kind !== 'forecast') || typeof id !== 'number' || typeof name !== 'string') return null
  return { kind, id, name }
}

type Mode = 'dataset' | 'file' | 'forecast'

export interface AssetSourceFieldProps {
  slot: AssetSourceSlot
  token: string
  /** Names the uploaded dataset and the forecast run, so they trace back to this building and asset. */
  context: string
  /** Identifies this asset's reference source; the forecast task a run makes is bound to it. */
  binding: string
  /** The stored reference as read back from the asset's parameters. */
  value: unknown
  /** Workspace datasets (`null` while loading, or when loading failed). */
  datasets: readonly Dataset[] | null
  datasetsFailed?: boolean
  /** Forecast tasks (`null` while loading, or when loading failed). */
  forecastTasks: readonly ForecastTask[] | null
  tasksFailed?: boolean
  /** Persist the reference (`null` detaches it); resolves once the asset's parameters hold it. */
  onAttach: (ref: SourceRef | null) => Promise<void>
  onDatasetCreated: (dataset: Dataset) => void
  /** A forecast task was created or updated by a run from here. */
  onForecastSaved: (task: ForecastTask) => void
}

/** Link an asset to a workspace dataset, a CSV uploaded as a new dataset, or a forecast. */
export function AssetSourceField({
  slot,
  token,
  context,
  binding,
  value,
  datasets,
  datasetsFailed = false,
  forecastTasks,
  tasksFailed = false,
  onAttach,
  onDatasetCreated,
  onForecastSaved,
}: AssetSourceFieldProps) {
  const id = useId()
  const [mode, setMode] = useState<Mode>('dataset')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const attached = parseSourceRef(value)
  const tasks = (forecastTasks ?? []).filter((task) => task.forecast_type === slot.forecastType)

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setError(null)
    try {
      await action()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update the reference')
    } finally {
      setBusy(false)
    }
  }

  const uploadCsv = (file: File) =>
    run(async () => {
      const dataset = await uploadDataset(file, { name: `${context} · ${slot.title.toLowerCase()}`, category: slot.category }, token)
      onDatasetCreated(dataset)
      await onAttach({ kind: 'dataset', id: dataset.id, name: dataset.name })
    })

  return (
    <div role="group" aria-label={slot.title} className="flex flex-col gap-2">
      <div className="flex flex-col gap-1.5">
        <Text size="xs" weight="medium" tone="soft">
          {slot.title}
        </Text>
        <ToggleGroup
          type="single"
          size="sm"
          equalWidth
          aria-label={`${slot.title} source`}
          value={mode}
          onValueChange={(next) => next && setMode(next as Mode)}
          className="w-full"
        >
          <ToggleGroupItem value="dataset">Dataset</ToggleGroupItem>
          <ToggleGroupItem value="file">CSV</ToggleGroupItem>
          <ToggleGroupItem value="forecast">Forecast</ToggleGroupItem>
        </ToggleGroup>
      </div>

      <div>
        <Collapse open={mode === 'dataset'} innerClassName="-m-1 p-1">
          <Select
            value={attached?.kind === 'dataset' ? String(attached.id) : ''}
            onValueChange={(next) => {
              const dataset = datasets?.find((d) => String(d.id) === next)
              if (dataset) void run(() => onAttach({ kind: 'dataset', id: dataset.id, name: dataset.name }))
            }}
            disabled={datasets === null || busy || datasets.length === 0}
          >
            <SelectTrigger id={`${id}-dataset`} aria-label={`${slot.title} dataset`} className="text-xs">
              <SelectValue placeholder={datasetsFailed && datasets === null ? 'Datasets could not be loaded' : datasets === null ? 'Loading…' : datasets.length ? 'Select a dataset' : 'No datasets yet'} />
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
        </Collapse>

        <Collapse open={mode === 'file'} innerClassName="-m-1 p-1">
          <div className="flex min-h-9 items-center justify-between gap-4">
            <Text size="xs" tone="muted" className="min-w-0">
              Saved as a new dataset, then attached.
            </Text>
            <FileUpload
              variant="button"
              inputLabel={`Upload ${slot.title.toLowerCase()} CSV`}
              accept=".csv,text/csv"
              disabled={busy}
              buttonVariant="outline"
              buttonSize="sm"
              buttonClassName="shrink-0"
              onSelect={(file) => void uploadCsv(file)}
              icon={busy ? <Spinner variant="ring" size="xs" ariaLabel="Uploading" /> : undefined}
            >
              {busy ? 'Uploading…' : 'Upload'}
            </FileUpload>
          </div>
        </Collapse>

        <Collapse open={mode === 'forecast'} innerClassName="-m-1 p-1">
          <div className="flex flex-col gap-3">
            <Select
              value={attached?.kind === 'forecast' ? String(attached.id) : ''}
              onValueChange={(next) => {
                const task = tasks.find((t) => String(t.id) === next)
                if (task) void run(() => onAttach({ kind: 'forecast', id: task.id, name: task.name }))
              }}
              disabled={forecastTasks === null || busy || tasks.length === 0}
            >
              <SelectTrigger id={`${id}-forecast`} aria-label={`${slot.title} forecast`} className="min-w-0 text-xs">
                <SelectValue placeholder={tasksFailed && forecastTasks === null ? 'Forecasts could not be loaded' : forecastTasks === null ? 'Loading…' : tasks.length ? 'Attach an existing forecast' : 'No forecasts of this kind yet'} />
              </SelectTrigger>
              <SelectContent>
                {tasks.map((t) => (
                  <SelectItem key={t.id} value={String(t.id)}>
                    {t.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <ForecastRunner
              forecastType={slot.forecastType}
              token={token}
              taskName={`${context} · ${slot.title.toLowerCase()}`}
              binding={binding}
              datasets={datasets}
              datasetsFailed={datasetsFailed}
              tasks={forecastTasks}
              tasksFailed={tasksFailed}
              onTaskSaved={onForecastSaved}
              onDatasetCreated={onDatasetCreated}
              disabled={busy}
            >
              {({ task }) => (
                <div className="flex justify-end">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={busy || (attached?.kind === 'forecast' && attached.id === task.id)}
                    onClick={() => void run(() => onAttach({ kind: 'forecast', id: task.id, name: task.name }))}
                  >
                    Use as reference
                  </Button>
                </div>
              )}
            </ForecastRunner>
          </div>
        </Collapse>
      </div>

      <div role="status" className="flex min-w-0 items-center justify-between gap-3">
        {attached ? (
          <>
            <div className="flex min-w-0 items-center gap-2">
              <Badge variant="neutral" size="xs">
                {attached.kind === 'dataset' ? 'Dataset' : 'Forecast'}
              </Badge>
              <Text size="xs" weight="medium" truncate>
                {attached.name}
              </Text>
            </div>
            <div className="flex shrink-0 items-center gap-3">
              {attached.kind === 'forecast' ? (
                <Link href={`/forecasting/${attached.id}`} external size="sm" className="text-xs">
                  Open
                </Link>
              ) : null}
              <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={() => void run(() => onAttach(null))}>
                Detach
              </Button>
            </div>
          </>
        ) : (
          <Text size="xs" tone="muted" truncate>
            Nothing attached
          </Text>
        )}
      </div>
      <Text size="xs" tone="muted" leading="relaxed" className="text-pretty">
        {slot.note}
      </Text>
      {error ? <Alert variant="danger" description={error} /> : null}
    </div>
  )
}
