/**
 * End-to-end behavioral tests for domain API client modules exercising real
 * `apiFetch` URL construction, auth & workspace headers, FormData handling,
 * response mapping, and `ApiError` propagation via mocked global `fetch`.
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { ApiError } from '@/lib/api/core'
import {
  acceptInvite,
  createWorkspace,
  createWorkspaceInvite,
  deleteWorkspace,
  getWorkspace,
  getWorkspaceInvites,
  getWorkspaceMembers,
  getWorkspaces,
  removeWorkspaceMember,
  resendWorkspaceInvite,
  revokeWorkspaceInvite,
  updateWorkspace,
  updateWorkspaceMember,
} from '@/lib/api/workspaces'
import {
  createSchedule,
  deleteSchedule,
  getSchedules,
  runScheduleNow,
  updateSchedule,
} from '@/lib/api/schedules'
import {
  createComparison,
  getBuildingProfiles,
  getComparison,
  getComparisonDispatch,
  getComparisons,
  uploadDemandProfile,
  uploadPvProfile,
  type ComparisonCreate,
} from '@/lib/api/comparisons'
import {
  getComplianceChecklist,
  getComplianceReport,
} from '@/lib/api/compliance'
import { getConfigParams, updateConfigParam } from '@/lib/api/config'
import { getActivity } from '@/lib/api/activity'
import {
  createLibraryReference,
  deleteLibraryDataset,
  deleteLibraryReference,
  getLibraryDataset,
  getLibraryDatasets,
  getLibraryReferences,
  getLibrarySimulations,
  updateLibraryReference,
  uploadLibraryDataset,
} from '@/lib/api/library'
import {
  getAccuracyTimeSeries,
  getForecastModels,
  getModelComparison,
} from '@/lib/api/models'

type CapturedCall = {
  url: string
  init: RequestInit
  headers: Record<string, string>
}

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

function makeNoContentResponse(): Response {
  return {
    ok: true,
    status: 204,
    statusText: 'No Content',
    json: () => Promise.resolve(null),
  } as unknown as Response
}

function makeErrorResponse(status: number, body: unknown, statusText = 'Error'): Response {
  return {
    ok: false,
    status,
    statusText,
    json: () => Promise.resolve(body),
  } as unknown as Response
}

function stubFetch(response: Response) {
  const mockFetch = vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', mockFetch)
  return {
    mockFetch,
    getCall(index = 0): CapturedCall {
      const [url, init] = mockFetch.mock.calls[index] as [string, RequestInit]
      return {
        url,
        init,
        headers: (init.headers ?? {}) as Record<string, string>,
      }
    },
  }
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

// ── workspaces.ts ────────────────────────────────────────────────────────────

describe('workspaces API client', () => {
  it('covers workspace CRUD with exact URLs, methods, auth headers, and cache policy', async () => {
    const ws = { id: 4, name: 'TU/e Lab', slug: 'tue-lab', description: null, owner_id: 1, created_at: '', updated_at: '' }

    let harness = stubFetch(makeOkResponse([ws]))
    expect(await getWorkspaces('tok-ws')).toEqual([ws])
    let call = harness.getCall()
    expect(call.url).toBe('/api/v1/workspaces')
    expect(call.init.method).toBeUndefined()
    expect(call.init.cache).toBe('no-store')
    expect(call.headers['Authorization']).toBe('Bearer tok-ws')

    harness = stubFetch(makeOkResponse(ws))
    expect(await getWorkspace('tok-ws', 4)).toEqual(ws)
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/workspaces/4')
    expect(call.init.cache).toBe('no-store')

    harness = stubFetch(makeOkResponse(ws, 201))
    await createWorkspace('tok-ws', { name: 'TU/e Lab', description: 'EMS' })
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/workspaces')
    expect(call.init.method).toBe('POST')
    expect(call.headers['Content-Type']).toBe('application/json')
    expect(JSON.parse(call.init.body as string)).toEqual({ name: 'TU/e Lab', description: 'EMS' })

    harness = stubFetch(makeOkResponse(ws))
    await updateWorkspace('tok-ws', 4, { name: 'Renamed' })
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/workspaces/4')
    expect(call.init.method).toBe('PATCH')
    expect(JSON.parse(call.init.body as string)).toEqual({ name: 'Renamed' })

    harness = stubFetch(makeNoContentResponse())
    expect(await deleteWorkspace('tok-ws', 4)).toBeNull()
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/workspaces/4')
    expect(call.init.method).toBe('DELETE')
  })

  it('forwards X-Workspace-ID on member and invite operations and URL-encodes acceptInvite tokens', async () => {
    let harness = stubFetch(makeOkResponse([]))
    await getWorkspaceMembers('tok-m', 7)
    let call = harness.getCall()
    expect(call.url).toBe('/api/v1/workspaces/7/members')
    expect(call.headers['X-Workspace-ID']).toBe('7')
    expect(call.headers['Authorization']).toBe('Bearer tok-m')

    harness = stubFetch(makeOkResponse({ id: 1, role: 'ADMIN' }))
    await updateWorkspaceMember('tok-m', 7, 12, 'ADMIN')
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/workspaces/7/members/12')
    expect(call.init.method).toBe('PATCH')
    expect(call.headers['X-Workspace-ID']).toBe('7')
    expect(JSON.parse(call.init.body as string)).toEqual({ role: 'ADMIN' })

    harness = stubFetch(makeNoContentResponse())
    expect(await removeWorkspaceMember('tok-m', 7, 12)).toBeNull()
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/workspaces/7/members/12')
    expect(call.init.method).toBe('DELETE')
    expect(call.headers['X-Workspace-ID']).toBe('7')

    harness = stubFetch(makeOkResponse([]))
    await getWorkspaceInvites('tok-i', 7)
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/workspaces/7/invites')
    expect(call.headers['X-Workspace-ID']).toBe('7')

    harness = stubFetch(makeOkResponse({ id: 9, email: 'a@b.eu', role: 'MEMBER' }))
    await createWorkspaceInvite('tok-i', 7, { email: 'a@b.eu', role: 'MEMBER' })
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/workspaces/7/invites')
    expect(call.init.method).toBe('POST')
    expect(call.headers['X-Workspace-ID']).toBe('7')
    expect(JSON.parse(call.init.body as string)).toEqual({ email: 'a@b.eu', role: 'MEMBER' })

    harness = stubFetch(makeNoContentResponse())
    await revokeWorkspaceInvite('tok-i', 7, 9)
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/workspaces/7/invites/9')
    expect(call.init.method).toBe('DELETE')
    expect(call.headers['X-Workspace-ID']).toBe('7')

    harness = stubFetch(makeOkResponse({ id: 9 }))
    await resendWorkspaceInvite('tok-i', 7, 9)
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/workspaces/7/invites/9/resend')
    expect(call.init.method).toBe('POST')
    expect(call.headers['X-Workspace-ID']).toBe('7')

    harness = stubFetch(makeOkResponse({ message: 'Accepted' }))
    const res = await acceptInvite('tok-i', 'abc+def/123?x=1')
    expect(res).toEqual({ message: 'Accepted' })
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/invites/abc%2Bdef%2F123%3Fx%3D1/accept')
    expect(call.init.method).toBe('POST')
    expect(call.headers['Authorization']).toBe('Bearer tok-i')
  })
})

// ── schedules.ts ─────────────────────────────────────────────────────────────

describe('schedules API client', () => {
  const apiRow = {
    id: 5,
    owner_id: 2,
    name: 'Nightly Forecast',
    template_config: { horizon: 24 },
    cron_expression: '0 2 * * *',
    interval_seconds: null,
    timezone: 'Europe/Amsterdam',
    enabled: true,
    next_run_at: '2026-06-02T02:00:00Z',
    last_run_experiment_id: 42,
    created_at: '2026-06-01T00:00:00Z',
    recent_runs: [
      {
        id: 101,
        status: 'COMPLETED',
        created_at: '2026-06-01T02:00:00Z',
        duration_sec: 12.4,
        metrics: { mae: 1.2 },
        error_message: null,
      },
    ],
  }

  it('normalizes /api/v1/schedules URL without double prefix and maps snake_case response', async () => {
    const harness = stubFetch(makeOkResponse([apiRow]))
    const schedules = await getSchedules('tok-sched')

    const call = harness.getCall()
    expect(call.url).toBe('/api/v1/schedules')
    expect(call.headers['Authorization']).toBe('Bearer tok-sched')
    expect(schedules).toEqual([
      {
        id: 5,
        ownerId: 2,
        name: 'Nightly Forecast',
        templateConfig: { horizon: 24 },
        cronExpression: '0 2 * * *',
        intervalSeconds: null,
        timezone: 'Europe/Amsterdam',
        enabled: true,
        nextRunAt: '2026-06-02T02:00:00Z',
        lastRunExperimentId: 42,
        createdAt: '2026-06-01T00:00:00Z',
        recentRuns: [
          {
            id: 101,
            status: 'COMPLETED',
            createdAt: '2026-06-01T02:00:00Z',
            durationSec: 12.4,
            metrics: { mae: 1.2 },
            errorMessage: null,
          },
        ],
      },
    ])
  })

  it('POSTs createSchedule with default nulls/zero and handles omitted recent_runs', async () => {
    const { recent_runs: _omitted, ...rowWithoutRuns } = apiRow
    void _omitted
    const harness = stubFetch(makeOkResponse(rowWithoutRuns, 201))

    const created = await createSchedule(
      { name: 'Hourly', templateConfig: { model: 'ridge' }, intervalSeconds: 3600, timezone: 'Europe/Amsterdam' },
      'tok-c',
    )

    const call = harness.getCall()
    expect(call.url).toBe('/api/v1/schedules')
    expect(call.init.method).toBe('POST')
    expect(JSON.parse(call.init.body as string)).toEqual({
      name: 'Hourly',
      template_config: { model: 'ridge' },
      interval_seconds: 3600,
      cron_expression: null,
      timezone: 'Europe/Amsterdam',
      start_in_seconds: 0,
    })
    expect(created.recentRuns).toEqual([])
  })

  it('PATCHes only provided fields (including falsy enabled: false) and DELETEs schedules', async () => {
    let harness = stubFetch(makeOkResponse({ ...apiRow, enabled: false }))
    const updated = await updateSchedule(5, { enabled: false, intervalSeconds: 900 }, 'tok-u')

    let call = harness.getCall()
    expect(call.url).toBe('/api/v1/schedules/5')
    expect(call.init.method).toBe('PATCH')
    expect(JSON.parse(call.init.body as string)).toEqual({
      enabled: false,
      interval_seconds: 900,
    })
    expect(updated.enabled).toBe(false)

    harness = stubFetch(makeOkResponse({ job_id: 'j' }, 201))
    await runScheduleNow(5, 'tok-r')
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/schedules/5/trigger')
    expect(call.init.method).toBe('POST')

    harness = stubFetch(makeNoContentResponse())
    await deleteSchedule(5, 'tok-d')
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/schedules/5')
    expect(call.init.method).toBe('DELETE')
    expect(call.headers['Authorization']).toBe('Bearer tok-d')
  })
})

// ── comparisons.ts ───────────────────────────────────────────────────────────

describe('comparisons API client', () => {
  it('uploads demand and PV profiles as FormData without Content-Type header', async () => {
    const profileResp = { kind: 'demand', year: 2024, row_count: 8760, preview: [1.1, 2.2] }
    const demandFile = new File(['kW\n1.1\n'], 'demand.csv', { type: 'text/csv' })
    const pvFile = new File(['kW\n0.0\n'], 'pv.csv', { type: 'text/csv' })

    let harness = stubFetch(makeOkResponse(profileResp))
    expect(await uploadDemandProfile('tok-cmp', 14, demandFile)).toEqual(profileResp)
    let call = harness.getCall()
    expect(call.url).toBe('/api/v1/buildings/14/profiles/demand')
    expect(call.init.method).toBe('POST')
    expect(call.init.body).toBeInstanceOf(FormData)
    expect((call.init.body as FormData).get('file')).toBe(demandFile)
    expect(call.headers['Content-Type']).toBeUndefined()
    expect(call.headers['Authorization']).toBe('Bearer tok-cmp')

    harness = stubFetch(makeOkResponse({ ...profileResp, kind: 'pv' }))
    await uploadPvProfile('tok-cmp', 14, pvFile)
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/buildings/14/profiles/pv')
    expect(call.headers['Content-Type']).toBeUndefined()
    expect((call.init.body as FormData).get('file')).toBe(pvFile)
  })

  it('fetches profiles, creates comparisons, and fetches summaries and dispatch', async () => {
    let harness = stubFetch(makeOkResponse([{ kind: 'demand', year: 2024, row_count: 8760 }]))
    await getBuildingProfiles('tok-cmp', 14)
    expect(harness.getCall().url).toBe('/api/v1/buildings/14/profiles')
    expect(harness.getCall().init.cache).toBe('no-store')

    const payload: ComparisonCreate = {
      year: 2024,
      pv_factor: 1.0,
      bat_capacity_kwh: 100,
      bat_power_kw: 50,
      soc_min: 10,
      soc_max: 90,
      soc_initial: 50,
      charge_efficiency: 95,
      discharge_efficiency: 95,
      power_contract_kw: 200,
      mpc_horizon_hours: 24,
      mpc_step_hours: 1,
    }
    harness = stubFetch(makeOkResponse({ id: 88, status: 'PENDING' }, 201))
    await createComparison('tok-cmp', 14, payload)
    const call = harness.getCall()
    expect(call.url).toBe('/api/v1/buildings/14/comparisons')
    expect(call.init.method).toBe('POST')
    expect(JSON.parse(call.init.body as string)).toEqual(payload)

    harness = stubFetch(makeOkResponse([]))
    await getComparisons('tok-cmp', 14)
    expect(harness.getCall().url).toBe('/api/v1/buildings/14/comparisons')

    harness = stubFetch(makeOkResponse({ id: 88 }))
    await getComparison('tok-cmp', 88)
    expect(harness.getCall().url).toBe('/api/v1/comparisons/88')

    harness = stubFetch(makeOkResponse({ timestamps: [], rule_based: {}, milp: {}, mpc: {} }))
    await getComparisonDispatch('tok-cmp', 88)
    expect(harness.getCall().url).toBe('/api/v1/comparisons/88/dispatch')
  })
})

// ── compliance.ts ────────────────────────────────────────────────────────────

describe('compliance API client', () => {
  it('omits query string when no boolean options are provided and forwards optional token', async () => {
    const harness = stubFetch(makeOkResponse({ report_id: 'rep-1' }))
    await getComplianceReport(42)

    const call = harness.getCall()
    expect(call.url).toBe('/api/v1/simulations/42/compliance-report')
    expect(call.headers['Authorization']).toBeUndefined()
  })

  it('serializes explicit false and true boolean flags in query params and fetches checklist', async () => {
    let harness = stubFetch(makeOkResponse({ report_id: 'rep-2' }))
    await getComplianceReport(42, {
      include_shap: false,
      include_rules: true,
      include_override_history: false,
      token: 'tok-eu',
    })

    let call = harness.getCall()
    expect(call.url).toBe(
      '/api/v1/simulations/42/compliance-report?include_shap=false&include_rules=true&include_override_history=false',
    )
    expect(call.headers['Authorization']).toBe('Bearer tok-eu')

    harness = stubFetch(makeOkResponse({ regulation: 'EU AI Act', checks: [] }))
    await getComplianceChecklist(42, 'tok-eu')
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/simulations/42/compliance-checklist')
    expect(call.headers['Authorization']).toBe('Bearer tok-eu')
  })
})

// ── config.ts ────────────────────────────────────────────────────────────────

describe('config API client', () => {
  it('encodes scope and optional scope_id query params for getConfigParams', async () => {
    let harness = stubFetch(makeOkResponse([]))
    await getConfigParams('tok-cfg', 'global')
    expect(harness.getCall().url).toBe('/api/v1/config?scope=global')
    expect(harness.getCall().init.cache).toBe('no-store')

    harness = stubFetch(makeOkResponse([]))
    await getConfigParams('tok-cfg', 'workspace', 12)
    expect(harness.getCall().url).toBe('/api/v1/config?scope=workspace&scope_id=12')
  })

  it('PATCHes config params with encoded path segments while preserving hierarchical slashes', async () => {
    let harness = stubFetch(makeOkResponse({ key: 'assets.soc_min', value_json: 15 }))
    await updateConfigParam('tok-cfg', 'assets.soc_min', 15, 'global')
    let call = harness.getCall()
    expect(call.url).toBe('/api/v1/config/assets.soc_min')
    expect(call.init.method).toBe('PATCH')
    expect(JSON.parse(call.init.body as string)).toEqual({
      value_json: 15,
      scope: 'global',
      scope_id: null,
    })

    harness = stubFetch(makeOkResponse({ key: 'tariff/nl?v=2#a' }))
    await updateConfigParam('tok-cfg', 'tariff/nl?v=2#a', { eur: 0.25 }, 'environment', 9)
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/config/tariff/nl%3Fv%3D2%23a')
    expect(JSON.parse(call.init.body as string)).toEqual({
      value_json: { eur: 0.25 },
      scope: 'environment',
      scope_id: 9,
    })
  })
})

// ── activity.ts ──────────────────────────────────────────────────────────────

describe('activity API client', () => {
  it('encodes repeated categories, environment IDs, trimmed search, pagination, and AbortSignal', async () => {
    const controller = new AbortController()
    const apiPage = {
      total: 1,
      has_more: false,
      items: [
        {
          id: 'act-1',
          category: 'simulation',
          action: 'ran',
          object_type: 'simulation',
          object_id: 77,
          object_name: 'Winter Peak',
          status: 'COMPLETED',
          detail: 'MILP',
          environment_id: 3,
          environment_name: 'Campus',
          forecast_task_id: null,
          schedule_id: 5,
          actor_name: 'Ada',
          occurred_at: '2026-06-01T12:00:00Z',
        },
      ],
    }
    const harness = stubFetch(makeOkResponse(apiPage))

    const page = await getActivity(
      'tok-act',
      {
        categories: ['simulation', 'forecast'],
        environmentIds: [3, 8],
        search: '  winter & peak  ',
        inventory: true,
        skip: 10,
        limit: 25,
      },
      controller.signal,
    )

    const call = harness.getCall()
    expect(call.url).toBe(
      '/api/v1/activity?category=simulation&category=forecast&environment_id=3&environment_id=8&q=winter+%26+peak&inventory=true&skip=10&limit=25',
    )
    expect(call.init.signal).toBe(controller.signal)
    expect(call.init.cache).toBe('no-store')
    expect(call.headers['Authorization']).toBe('Bearer tok-act')
    expect(page).toEqual({
      total: 1,
      hasMore: false,
      items: [
        {
          id: 'act-1',
          category: 'simulation',
          action: 'ran',
          objectType: 'simulation',
          objectId: 77,
          objectName: 'Winter Peak',
          status: 'COMPLETED',
          detail: 'MILP',
          environmentId: 3,
          environmentName: 'Campus',
          forecastTaskId: null,
          scheduleId: 5,
          actorName: 'Ada',
          occurredAt: '2026-06-01T12:00:00Z',
        },
      ],
    })
  })

  it('omits query suffix when query is empty or whitespace-only', async () => {
    const harness = stubFetch(makeOkResponse({ items: [], total: 0, has_more: false }))
    const page = await getActivity('tok-act', { search: '   ', inventory: false, skip: 0 })

    expect(harness.getCall().url).toBe('/api/v1/activity')
    expect(page).toEqual({ items: [], total: 0, hasMore: false })
  })
})

// ── library.ts ───────────────────────────────────────────────────────────────

describe('library API client', () => {
  it('handles dataset list filtering, FormData upload, detail, and deletion with workspace headers', async () => {
    let harness = stubFetch(makeOkResponse([]))
    await getLibraryDatasets('tok-lib', 9, {
      search: 'pv & load',
      category: 'PV',
      tags: ['nl', '2024'],
    })
    let call = harness.getCall()
    expect(call.url).toBe('/api/v1/library/datasets?search=pv+%26+load&category=PV&tags=nl%2C2024')
    expect(call.headers['Authorization']).toBe('Bearer tok-lib')
    expect(call.headers['X-Workspace-ID']).toBe('9')
    expect(call.init.cache).toBe('no-store')

    harness = stubFetch(makeOkResponse([]))
    await getLibraryDatasets('tok-lib', 9, { tags: [] })
    expect(harness.getCall().url).toBe('/api/v1/library/datasets')

    const formData = new FormData()
    formData.append('name', 'Campus PV')
    harness = stubFetch(makeOkResponse({ id: 3 }))
    await uploadLibraryDataset('tok-lib', 9, formData)
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/library/datasets')
    expect(call.init.method).toBe('POST')
    expect(call.init.body).toBe(formData)
    expect(call.headers['Content-Type']).toBeUndefined()
    expect(call.headers['X-Workspace-ID']).toBe('9')

    harness = stubFetch(makeOkResponse({ id: 3, preview_columns: ['ts'], preview_rows: [] }))
    await getLibraryDataset('tok-lib', 9, 3)
    expect(harness.getCall().url).toBe('/api/v1/library/datasets/3')
    expect(harness.getCall().headers['X-Workspace-ID']).toBe('9')

    harness = stubFetch(makeNoContentResponse())
    expect(await deleteLibraryDataset('tok-lib', 9, 3)).toBeNull()
    expect(harness.getCall().url).toBe('/api/v1/library/datasets/3')
    expect(harness.getCall().init.method).toBe('DELETE')
  })

  it('handles reference CRUD and library simulations queries with workspace scoping', async () => {
    let harness = stubFetch(makeOkResponse([]))
    await getLibraryReferences('tok-lib', 9, { search: 'MILP', ref_type: 'PAPER' })
    expect(harness.getCall().url).toBe('/api/v1/library/references?search=MILP&ref_type=PAPER')
    expect(harness.getCall().headers['X-Workspace-ID']).toBe('9')

    const refForm = new FormData()
    refForm.append('name', 'IEEE Paper')
    harness = stubFetch(makeOkResponse({ id: 5 }))
    await createLibraryReference('tok-lib', 9, refForm)
    let call = harness.getCall()
    expect(call.url).toBe('/api/v1/library/references')
    expect(call.init.method).toBe('POST')
    expect(call.headers['Content-Type']).toBeUndefined()

    harness = stubFetch(makeOkResponse({ id: 5, name: 'Updated' }))
    await updateLibraryReference('tok-lib', 9, 5, { name: 'Updated', year: 2026 })
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/library/references/5')
    expect(call.init.method).toBe('PATCH')
    expect(JSON.parse(call.init.body as string)).toEqual({ name: 'Updated', year: 2026 })

    harness = stubFetch(makeNoContentResponse())
    await deleteLibraryReference('tok-lib', 9, 5)
    expect(harness.getCall().url).toBe('/api/v1/library/references/5')
    expect(harness.getCall().init.method).toBe('DELETE')

    harness = stubFetch(makeOkResponse([]))
    await getLibrarySimulations('tok-lib', 9, { search: 'campus', algorithm: 'troef' })
    expect(harness.getCall().url).toBe('/api/v1/library/simulations?search=campus&algorithm=troef')
    expect(harness.getCall().headers['X-Workspace-ID']).toBe('9')
  })
})

// ── models.ts & ApiError propagation ─────────────────────────────────────────

describe('models API client', () => {
  it('filters and maps forecast models from snake_case to camelCase', async () => {
    const apiModel = {
      model_id: 'mdl-1',
      model_name: 'LightGBM Demand',
      model_version: 2,
      algorithm_id: 'lgbm',
      target_role: 'electricity_demand',
      resolution_minutes: 15,
      horizon_steps: 96,
      created_at: '2026-05-01T00:00:00Z',
      artifact_sha256: 'deadbeef',
      feature_columns: ['hour', 'temp_c'],
      compatible_engine_version: '1.2.0',
    }
    const harness = stubFetch(makeOkResponse([apiModel]))

    const models = await getForecastModels('tok-mdl', {
      algorithmId: 'lgbm',
      targetRole: 'electricity_demand',
      resolutionMinutes: 15,
    })

    const call = harness.getCall()
    expect(call.url).toBe('/api/v1/models?algorithm_id=lgbm&target_role=electricity_demand&resolution_minutes=15')
    expect(call.headers['Authorization']).toBe('Bearer tok-mdl')
    expect(models).toEqual([
      {
        modelId: 'mdl-1',
        modelName: 'LightGBM Demand',
        modelVersion: 2,
        algorithmId: 'lgbm',
        targetRole: 'electricity_demand',
        resolutionMinutes: 15,
        horizonSteps: 96,
        createdAt: '2026-05-01T00:00:00Z',
        artifactSha256: 'deadbeef',
        featureColumns: ['hour', 'temp_c'],
        compatibleEngineVersion: '1.2.0',
      },
    ])
  })

  it('fetches model comparison and accuracy time series with optional auth and query params', async () => {
    let harness = stubFetch(makeOkResponse({ models: [], best_model: null, dataset: 'default', comparison_time_ms: 12 }))
    await getModelComparison({ token: 'tok-cmp' })
    let call = harness.getCall()
    expect(call.url).toBe('/api/v1/experiments/models/comparison')
    expect(call.headers['Authorization']).toBe('Bearer tok-cmp')

    harness = stubFetch(makeOkResponse([]))
    await getAccuracyTimeSeries(19, { days: 30, modelId: 'mdl-1', token: 'tok-acc' })
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/experiments/19/accuracy?days=30&model_id=mdl-1')
    expect(call.headers['Authorization']).toBe('Bearer tok-acc')

    harness = stubFetch(makeOkResponse([]))
    await getAccuracyTimeSeries(19)
    call = harness.getCall()
    expect(call.url).toBe('/api/v1/experiments/19/accuracy')
    expect(call.headers['Authorization']).toBeUndefined()
  })

  it('propagates FastAPI detail message via ApiError on HTTP errors', async () => {
    stubFetch(makeErrorResponse(403, { detail: 'Only ADMIN users can modify global config parameters' }, 'Forbidden'))

    await expect(updateConfigParam('tok-user', 'assets.soc_min', 10, 'global')).rejects.toSatisfy(
      (err: unknown) =>
        err instanceof ApiError &&
        err.status === 403 &&
        err.message === 'Only ADMIN users can modify global config parameters',
    )
  })
})
