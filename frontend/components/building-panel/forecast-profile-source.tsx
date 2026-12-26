'use client'

import { useMemo } from 'react'
import { Button, Text } from '@/components/ui'
import type { BuildingProfileKind } from '@/lib/api/comparisons'
import type { Dataset } from '@/lib/api/datasets'
import type { ForecastTask, ForecastType } from '@/lib/api/forecast-tasks'
import { ForecastRunner, type ForecastRunResult } from './forecast-runner'
import { forecastToProfileCsv } from './forecast-profile'

const FORECAST_TYPE: Record<BuildingProfileKind, ForecastType> = { demand: 'electric_demand', pv: 'pv_generation' }
const NOUN: Record<BuildingProfileKind, string> = { demand: 'demand', pv: 'PV generation' }

export interface ForecastProfileSourceProps {
  kind: BuildingProfileKind
  token: string
  /** Names the forecast run from here, so it traces back to this building. */
  context: string
  /** Identifies this building's source of the profile; the forecast task it makes is bound to it. */
  binding: string
  datasets: readonly Dataset[] | null
  datasetsFailed?: boolean
  /** Every forecast task (`null` while loading, or when loading failed). */
  tasks: readonly ForecastTask[] | null
  tasksFailed?: boolean
  onTaskSaved: (task: ForecastTask) => void
  onDatasetCreated: (dataset: Dataset) => void
  /** Upload the run's values as the building's profile. */
  onImport: (file: File) => void
  disabled: boolean
}

/**
 * Run a forecast and, when its values are a whole hourly year, use them as the building's demand or PV
 * profile. A run that covers less (the usual scored window) is charted but never padded or repeated
 * into a year, so it cannot be imported.
 */
export function ForecastProfileSource({ kind, token, context, binding, datasets, datasetsFailed, tasks, tasksFailed, onTaskSaved, onDatasetCreated, onImport, disabled }: ForecastProfileSourceProps) {
  return (
    <ForecastRunner
      forecastType={FORECAST_TYPE[kind]}
      token={token}
      taskName={`${context} · ${NOUN[kind]} profile`}
      binding={binding}
      datasets={datasets}
      datasetsFailed={datasetsFailed}
      tasks={tasks}
      tasksFailed={tasksFailed}
      onTaskSaved={onTaskSaved}
      onDatasetCreated={onDatasetCreated}
      disabled={disabled}
    >
      {(result) => <ImportRun kind={kind} result={result} disabled={disabled} onImport={onImport} />}
    </ForecastRunner>
  )
}

function ImportRun({ kind, result, disabled, onImport }: { kind: BuildingProfileKind; result: ForecastRunResult; disabled: boolean; onImport: (file: File) => void }) {
  const profile = useMemo(() => forecastToProfileCsv(result.rows, kind), [result.rows, kind])
  return (
    <div className="flex items-center justify-between gap-3">
      <Text size="xs" tone="muted" leading="relaxed" className="min-w-0 text-pretty">
        {profile.ok
          ? `${profile.hours.toLocaleString('en-US')} hourly values for ${profile.year}, ready to import as the annual ${NOUN[kind]} profile.`
          : `Not importable as the annual ${NOUN[kind]} profile: ${profile.reason} This forecast is for review; experiments read only the stored annual profile.`}
      </Text>
      <Button
        type="button"
        size="sm"
        className="shrink-0"
        disabled={disabled || !profile.ok}
        onClick={() => {
          if (profile.ok) onImport(new File([profile.csv], `${result.task.name} · run ${result.experimentId}.csv`, { type: 'text/csv' }))
        }}
      >
        Import
      </Button>
    </div>
  )
}
