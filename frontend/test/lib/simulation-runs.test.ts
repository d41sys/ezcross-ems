import { describe, expect, it } from 'vitest'

import type { EnvironmentRun } from '@/lib/api'
import {
  buildSimulationRowRunIndex,
  getComparableRunEntries,
  getLatestCompletedRunForRow,
  getLatestRowStatus,
} from '@/lib/simulation-runs'

function buildRun(overrides: Partial<EnvironmentRun>): EnvironmentRun {
  return {
    id: 1,
    environment_id: 12,
    status: 'COMPLETED',
    algorithm: 'TROEF Building Model',
    selected_simulation_ids: ['row-1'],
    input_metadata_snapshot: {},
    result_summary: {
      'row-1': {
        kpis: { sc: 0.72, ss: 0.61, bess: 0.33, fp: 1.1, cap: 12, cost: 420 },
        series: {
          demand: [1, 2, 3],
          pv: [4, 5, 6],
          grid_import: [7, 8, 9],
          grid_export: [0, 0, 0],
          battery_charge: [1, 1, 1],
          battery_discharge: [0, 0, 0],
          soc: [0.5, 0.6, 0.7],
          net_load: [3, 3, 3],
        },
        hidden_fields: {},
      },
    },
    error_message: null,
    celery_task_id: null,
    started_at: '2026-04-17T10:00:00Z',
    completed_at: '2026-04-17T10:15:00Z',
    created_at: '2026-04-17T10:00:00Z',
    updated_at: '2026-04-17T10:15:00Z',
    ...overrides,
  }
}

describe('simulation run indexing', () => {
  it('builds per-row run history newest first across shared environment runs', () => {
    const runs: EnvironmentRun[] = [
      buildRun({
        id: 101,
        created_at: '2026-04-17T09:00:00Z',
        selected_simulation_ids: ['row-1', 'row-2'],
        result_summary: {
          'row-1': {
            kpis: { sc: 0.70, ss: 0.55, bess: 0.2, fp: 1.0, cap: 10, cost: 500 },
            series: {
              demand: [1],
              pv: [2],
              grid_import: [3],
              grid_export: [0],
              battery_charge: [0],
              battery_discharge: [0],
              soc: [0.4],
              net_load: [1],
            },
            hidden_fields: {},
          },
          'row-2': {
            kpis: { sc: 0.60, ss: 0.45, bess: 0.1, fp: 0.8, cap: 8, cost: 650 },
            series: {
              demand: [1],
              pv: [1],
              grid_import: [4],
              grid_export: [0],
              battery_charge: [0],
              battery_discharge: [0],
              soc: [0.3],
              net_load: [2],
            },
            hidden_fields: {},
          },
        },
      }),
      buildRun({
        id: 102,
        status: 'FAILED',
        created_at: '2026-04-17T11:00:00Z',
        completed_at: '2026-04-17T11:05:00Z',
        selected_simulation_ids: ['row-1'],
        result_summary: null,
        error_message: 'solver error',
      }),
      buildRun({
        id: 103,
        status: 'RUNNING',
        created_at: '2026-04-17T12:00:00Z',
        completed_at: null,
        selected_simulation_ids: ['row-2'],
        result_summary: null,
      }),
    ]

    const index = buildSimulationRowRunIndex(runs)

    expect(index['row-1'].map((entry) => entry.runId)).toEqual([102, 101])
    expect(index['row-2'].map((entry) => entry.runId)).toEqual([103, 101])
  })

  it('returns the latest completed run with KPI and series data for a row', () => {
    const runs: EnvironmentRun[] = [
      buildRun({
        id: 201,
        status: 'FAILED',
        created_at: '2026-04-17T12:00:00Z',
        completed_at: '2026-04-17T12:05:00Z',
        result_summary: null,
        error_message: 'boom',
      }),
      buildRun({
        id: 202,
        created_at: '2026-04-17T11:00:00Z',
      }),
    ]

    const latestCompleted = getLatestCompletedRunForRow(runs, 'row-1')

    expect(latestCompleted?.runId).toBe(202)
    expect(latestCompleted?.kpis?.SC).toBe(0.72)
    expect(latestCompleted?.series?.pv?.at(-1)).toBe(6)
  })

  it('maps row status to Draft, Queued, Running, Completed, or Failed', () => {
    expect(getLatestRowStatus([], 'row-1')).toBe('Draft')
    expect(getLatestRowStatus([buildRun({ status: 'PENDING' })], 'row-1')).toBe('Queued')
    expect(getLatestRowStatus([buildRun({ status: 'RUNNING' })], 'row-1')).toBe('Running')
    expect(getLatestRowStatus([buildRun({ status: 'COMPLETED' })], 'row-1')).toBe('Completed')
    expect(getLatestRowStatus([buildRun({ status: 'FAILED', result_summary: null })], 'row-1')).toBe('Failed')
  })

  it('only exposes completed runs as comparable entries', () => {
    const runs: EnvironmentRun[] = [
      buildRun({ id: 301, status: 'COMPLETED', selected_simulation_ids: ['row-1'] }),
      buildRun({ id: 302, status: 'FAILED', selected_simulation_ids: ['row-1'], result_summary: null }),
      buildRun({ id: 303, status: 'RUNNING', selected_simulation_ids: ['row-1'], result_summary: null }),
    ]

    const comparable = getComparableRunEntries(runs, 'row-1')

    expect(comparable.map((entry) => entry.runId)).toEqual([301])
  })
})
