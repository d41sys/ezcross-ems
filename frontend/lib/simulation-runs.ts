import type { EnvironmentRun, EnvironmentRunKpis } from '@/lib/api'
import {
  batteryWasResetDaily,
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
  /** The run used the older calculation that reset the battery every day. */
  batteryResetDaily: boolean
  comparable: boolean
}

function hasOwn(obj: object, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(obj, key)
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return value != null && typeof value === 'object' && !Array.isArray(value)
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function normalizeStatus(status: unknown): string {
  return typeof status === 'string' ? status.trim().toUpperCase() : ''
}

function parseTimestampMs(value: unknown): number {
  if (typeof value !== 'string' || !value.trim()) return Number.NEGATIVE_INFINITY
  const parsed = Date.parse(value)
  return Number.isFinite(parsed) ? parsed : Number.NEGATIVE_INFINITY
}

function mapLatestStatus(status: EnvironmentRun['status'] | string | null | undefined): SimulationRowLatestStatus {
  switch (normalizeStatus(status)) {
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

function normalizeTroefKpis(raw: unknown, rowId: string): EnvironmentRunKpis | null {
  if (!isPlainRecord(raw)) return null
  const { sc, ss, bess, fp, cap, cost } = raw
  if (
    !isFiniteNumber(sc) ||
    !isFiniteNumber(ss) ||
    !isFiniteNumber(bess) ||
    !isFiniteNumber(fp) ||
    !isFiniteNumber(cap) ||
    !isFiniteNumber(cost)
  ) {
    return null
  }
  return { SC: sc, SS: ss, BESS: bess, FP: fp, Cap: cap, Cost: cost, row_id: rowId }
}

function extractLegacyKpis(resultSummary: unknown, rowId: string): EnvironmentRunKpis | null {
  if (!isPlainRecord(resultSummary) || !hasOwn(resultSummary, 'by_simulation_id')) {
    return null
  }

  const bySimulationId = resultSummary.by_simulation_id
  if (!isPlainRecord(bySimulationId) || !hasOwn(bySimulationId, rowId)) {
    return null
  }

  const raw = bySimulationId[rowId]
  if (!isPlainRecord(raw)) return null

  const { SC, SS, BESS, FP, Cap, Cost } = raw
  if (
    !isFiniteNumber(SC) ||
    !isFiniteNumber(SS) ||
    !isFiniteNumber(BESS) ||
    !isFiniteNumber(FP) ||
    !isFiniteNumber(Cap) ||
    !isFiniteNumber(Cost)
  ) {
    return null
  }

  return {
    SC,
    SS,
    BESS,
    FP,
    Cap,
    Cost,
    row_id: typeof raw.row_id === 'string' && raw.row_id.trim() ? raw.row_id : rowId,
  }
}

function extractRunEntry(run: EnvironmentRun, rowId: string): SimulationRowRunEntry {
  const troef =
    isPlainRecord(run.result_summary) && hasOwn(run.result_summary, rowId)
      ? extractTroefSimResult(run.result_summary, rowId)
      : null
  const kpis: EnvironmentRunKpis | null = troef
    ? normalizeTroefKpis(troef.kpis, rowId)
    : extractLegacyKpis(run.result_summary, rowId)
  const normalizedStatus = normalizeStatus(run.status)

  return {
    runId: run.id,
    rowId,
    status: run.status,
    latestStatus: mapLatestStatus(run.status),
    algorithm: typeof run.algorithm === 'string' ? run.algorithm : '',
    createdAt: typeof run.created_at === 'string' ? run.created_at : '',
    completedAt: typeof run.completed_at === 'string' ? run.completed_at : null,
    runError: typeof run.error_message === 'string' ? run.error_message : null,
    kpis,
    series: troef?.series ?? null,
    batteryResetDaily: troef != null && batteryWasResetDaily(troef),
    comparable: normalizedStatus === 'COMPLETED' && kpis != null,
  }
}

export function buildSimulationRowRunIndex(
  runs: EnvironmentRun[],
): Record<string, SimulationRowRunEntry[]> {
  const index: Record<string, SimulationRowRunEntry[]> = {}
  if (!Array.isArray(runs)) return index

  const sortedRuns = runs
    .filter((run): run is EnvironmentRun => isPlainRecord(run))
    .sort((left, right) => {
      const rightMs = parseTimestampMs(right.created_at)
      const leftMs = parseTimestampMs(left.created_at)
      if (rightMs !== leftMs) {
        return rightMs > leftMs ? 1 : -1
      }
      const rightId = isFiniteNumber(right.id) ? right.id : Number.NEGATIVE_INFINITY
      const leftId = isFiniteNumber(left.id) ? left.id : Number.NEGATIVE_INFINITY
      if (rightId !== leftId) {
        return rightId > leftId ? 1 : -1
      }
      return 0
    })

  for (const run of sortedRuns) {
    if (!Array.isArray(run.selected_simulation_ids)) continue
    const seenRowIds = new Set<string>()
    for (const rowId of run.selected_simulation_ids) {
      if (typeof rowId !== 'string' || !rowId.trim() || seenRowIds.has(rowId)) continue
      seenRowIds.add(rowId)
      const entry = extractRunEntry(run, rowId)
      if (!hasOwn(index, rowId)) {
        Object.defineProperty(index, rowId, {
          value: [],
          enumerable: true,
          writable: true,
          configurable: true,
        })
      }
      index[rowId].push(entry)
    }
  }

  return index
}

function getRowEntries(
  runs: EnvironmentRun[],
  rowId: string,
): SimulationRowRunEntry[] {
  if (typeof rowId !== 'string' || !rowId.trim()) return []
  const index = buildSimulationRowRunIndex(runs)
  return hasOwn(index, rowId) ? index[rowId] : []
}

function getLatestRunForRow(
  runs: EnvironmentRun[],
  rowId: string,
): SimulationRowRunEntry | null {
  return getRowEntries(runs, rowId)[0] ?? null
}

export function getLatestCompletedRunForRow(
  runs: EnvironmentRun[],
  rowId: string,
): SimulationRowRunEntry | null {
  return getRowEntries(runs, rowId).find((entry) => entry.comparable) ?? null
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
  return getRowEntries(runs, rowId).filter((entry) => entry.comparable)
}
