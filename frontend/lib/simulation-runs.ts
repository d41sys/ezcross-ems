import type { EnvironmentRun, EnvironmentRunKpis } from '@/lib/api'
import {
  extractTroefSimResult,
  type TroefSeries,
} from '@/lib/visualization-utils'

export type SimulationRowLatestStatus =
  | 'Draft'
  | 'Queued'
  | 'Running'
  | 'Completed'
  | 'Failed'

export interface SimulationRowRunEntry {
  runId: number
  rowId: string
  status: EnvironmentRun['status']
  latestStatus: SimulationRowLatestStatus
  algorithm: string
  createdAt: string
  completedAt: string | null
  runError: string | null
  kpis: EnvironmentRunKpis | null
  series: TroefSeries | null
  comparable: boolean
}

function mapLatestStatus(status: EnvironmentRun['status']): SimulationRowLatestStatus {
  switch (status) {
    case 'QUEUED':
    case 'PENDING':
      return 'Queued'
    case 'RUNNING':
      return 'Running'
    case 'COMPLETED':
      return 'Completed'
    case 'FAILED':
    default:
      return 'Failed'
  }
}

function extractLegacyKpis(resultSummary: unknown, rowId: string): EnvironmentRunKpis | null {
  if (
    !resultSummary ||
    typeof resultSummary !== 'object' ||
    !('by_simulation_id' in resultSummary)
  ) {
    return null
  }

  const bySimulationId = (resultSummary as {
    by_simulation_id?: Record<string, EnvironmentRunKpis>
  }).by_simulation_id
  const kpis = bySimulationId?.[rowId]
  return kpis ?? null
}

function extractRunEntry(run: EnvironmentRun, rowId: string): SimulationRowRunEntry {
  const troef = extractTroefSimResult(run.result_summary, rowId)
  const legacyKpis = troef ? null : extractLegacyKpis(run.result_summary, rowId)
  const kpis: EnvironmentRunKpis | null = troef
    ? {
        SC: troef.kpis.sc,
        SS: troef.kpis.ss,
        BESS: troef.kpis.bess,
        FP: troef.kpis.fp,
        Cap: troef.kpis.cap,
        Cost: troef.kpis.cost,
        row_id: rowId,
      }
    : legacyKpis

  return {
    runId: run.id,
    rowId,
    status: run.status,
    latestStatus: mapLatestStatus(run.status),
    algorithm: run.algorithm,
    createdAt: run.created_at,
    completedAt: run.completed_at,
    runError: run.error_message,
    kpis,
    series: troef?.series ?? null,
    comparable: run.status === 'COMPLETED' && kpis != null,
  }
}

export function buildSimulationRowRunIndex(
  runs: EnvironmentRun[],
): Record<string, SimulationRowRunEntry[]> {
  const index: Record<string, SimulationRowRunEntry[]> = {}

  const sortedRuns = [...runs].sort(
    (left, right) =>
      new Date(right.created_at).getTime() - new Date(left.created_at).getTime(),
  )

  for (const run of sortedRuns) {
    for (const rowId of run.selected_simulation_ids ?? []) {
      if (!rowId) continue
      const entry = extractRunEntry(run, rowId)
      if (!index[rowId]) {
        index[rowId] = []
      }
      index[rowId].push(entry)
    }
  }

  return index
}

function getLatestRunForRow(
  runs: EnvironmentRun[],
  rowId: string,
): SimulationRowRunEntry | null {
  return buildSimulationRowRunIndex(runs)[rowId]?.[0] ?? null
}

export function getLatestCompletedRunForRow(
  runs: EnvironmentRun[],
  rowId: string,
): SimulationRowRunEntry | null {
  return (
    buildSimulationRowRunIndex(runs)[rowId]?.find((entry) => entry.comparable) ?? null
  )
}

export function getLatestRowStatus(
  runs: EnvironmentRun[],
  rowId: string,
): SimulationRowLatestStatus {
  return getLatestRunForRow(runs, rowId)?.latestStatus ?? 'Draft'
}

export function getComparableRunEntries(
  runs: EnvironmentRun[],
  rowId: string,
): SimulationRowRunEntry[] {
  return (buildSimulationRowRunIndex(runs)[rowId] ?? []).filter(
    (entry) => entry.comparable,
  )
}
