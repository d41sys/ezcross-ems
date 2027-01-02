import type { Schedule, ScheduleRun } from '@/lib/api/schedules'

/** Deterministic schedule fixtures (NL / SE / BE communities). */

const run = (id: number, status: string, day: number, durationSec: number | null, rmse: number | null): ScheduleRun => ({
  id,
  status,
  createdAt: `2026-06-${String(day).padStart(2, '0')}T06:00:00Z`,
  durationSec,
  metrics: rmse == null ? null : { rmse, mae: Number((rmse * 0.78).toFixed(3)) },
  errorMessage: status === 'failed' ? 'ENTSO-E day-ahead feed timed out' : null,
})

export const schedules: Schedule[] = [
  {
    id: 1,
    ownerId: 1,
    name: 'Amsterdam-Noord daily load forecast',
    templateConfig: { service: 'forecasting', engine_id: 'innova', target_role: 'load', forecast_horizon_days: 2 },
    cronExpression: '0 6 * * *',
    intervalSeconds: null,
    timezone: 'Europe/Amsterdam',
    enabled: true,
    nextRunAt: '2026-06-16T06:00:00Z',
    lastRunExperimentId: 812,
    createdAt: '2026-05-01T09:00:00Z',
    // Newest first, as `GET /api/v1/schedules` returns `recent_runs`.
    recentRuns: [
      run(812, 'completed', 15, 169, 33.6),
      run(811, 'completed', 14, 172, 34.8),
      run(810, 'completed', 13, 188, 35.4),
      run(809, 'completed', 12, 179, 36.9),
      run(807, 'completed', 11, 181, 38.1),
      run(805, 'failed', 10, 12, null),
      run(803, 'completed', 9, 176, 39.8),
      run(801, 'completed', 8, 184, 41.2),
    ],
  },
  {
    id: 2,
    ownerId: 1,
    name: 'Uppsala-Östra heat pump dispatch (MILP)',
    templateConfig: { service: 'optimisation', engine_id: 'digires-milp', optimization_scope: 'lec' },
    cronExpression: null,
    intervalSeconds: 3600 * 6,
    timezone: 'Europe/Amsterdam',
    enabled: true,
    nextRunAt: '2026-06-15T12:00:00Z',
    lastRunExperimentId: 820,
    createdAt: '2026-05-20T09:00:00Z',
    recentRuns: [run(820, 'running', 15, null, null), run(819, 'completed', 15, 61, null), run(818, 'completed', 15, 64, null)],
  },
  {
    id: 3,
    ownerId: 1,
    name: 'Gent-Zuid PV forecast (weekly retrain)',
    templateConfig: { service: 'forecasting', engine_id: 'innova', target_role: 'pv' },
    cronExpression: '0 6 * * 1',
    intervalSeconds: null,
    timezone: 'Europe/Amsterdam',
    enabled: false,
    nextRunAt: null,
    lastRunExperimentId: null,
    createdAt: '2026-04-11T09:00:00Z',
    recentRuns: [run(701, 'completed', 8, 402, 52.3), run(700, 'failed', 1, 30, null)],
  },
]

/** Raw `POST /api/v1/schedules` response row. */
export const createdScheduleRow = {
  id: 4,
  owner_id: 1,
  name: 'Daily forecast',
  template_config: { service: 'forecasting' },
  cron_expression: null,
  interval_seconds: 86400,
  timezone: 'Europe/Amsterdam',
  enabled: true,
  next_run_at: '2026-06-16T06:00:00Z',
  last_run_experiment_id: null,
  created_at: '2026-06-15T10:00:00Z',
  recent_runs: [],
}
