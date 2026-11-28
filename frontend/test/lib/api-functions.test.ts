/**
 * Tests for the higher-level API functions in lib/api.ts:
 *   - createEnvironmentRun
 *   - uploadEnvironmentFile
 *   - getEnvironmentRun
 *   - apiFetch with FormData (omits Content-Type header)
 *   - apiFetch with workspaceId header
 */
import { describe, it, expect, vi, afterEach } from 'vitest'

import {
  createEnvironmentRun,
  deleteAsset,
  deleteLec,
  getAssetParameters,
  getLecs,
  setAssetParameters,
  updateLecTopologies,
  uploadEnvironmentFile,
  getEnvironmentRun,
  apiFetch,
  type EnvironmentRun,
  type EnvironmentRunCreate,
} from '@/lib/api'

// ── Utilities ────────────────────────────────────────────────────────────────

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

function makeEnvironmentRun(overrides: Partial<EnvironmentRun> = {}): EnvironmentRun {
  return {
    id: 7,
    environment_id: 3,
    status: 'QUEUED',
    algorithm: 'troef',
    selected_simulation_ids: ['sim-1'],
    input_metadata_snapshot: {},
    result_summary: null,
    error_message: null,
    celery_task_id: null,
    started_at: null,
    completed_at: null,
    created_at: '2024-06-01T00:00:00Z',
    updated_at: '2024-06-01T00:00:00Z',
    ...overrides,
  }
}

// ── createEnvironmentRun ─────────────────────────────────────────────────────

describe('createEnvironmentRun', () => {
  afterEach(() => vi.restoreAllMocks())

  it('POSTs to /environments/:envId/runs with the serialised body', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse(makeEnvironmentRun()))
    vi.stubGlobal('fetch', mockFetch)

    const payload: EnvironmentRunCreate = {
      algorithm: 'troef',
      selected_simulation_ids: ['sim-1', 'sim-2'],
      input_metadata_snapshot: { grid_kw: 100 },
    }

    await createEnvironmentRun('my-token', 3, payload)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/environments/3/runs')
    expect(options.method).toBe('POST')
    expect(JSON.parse(options.body as string)).toEqual(payload)
  })

  it('sends the Authorization header', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse(makeEnvironmentRun()))
    vi.stubGlobal('fetch', mockFetch)

    await createEnvironmentRun('jwt-abc', 3, {
      algorithm: 'troef',
      selected_simulation_ids: [],
      input_metadata_snapshot: {},
    })

    const [, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    const headers = options.headers as Record<string, string>
    expect(headers['Authorization']).toBe('Bearer jwt-abc')
  })

  it('returns an EnvironmentRun with the correct shape', async () => {
    const expected = makeEnvironmentRun({ id: 42, status: 'QUEUED' })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(makeOkResponse(expected)))

    const result = await createEnvironmentRun('token', 3, {
      algorithm: 'troef',
      selected_simulation_ids: [],
      input_metadata_snapshot: {},
    })

    expect(result.id).toBe(42)
    expect(result.status).toBe('QUEUED')
    expect(result.environment_id).toBe(3)
  })

  it('propagates an ApiError when the server responds with 422', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        status: 422,
        statusText: 'Unprocessable',
        json: () => Promise.resolve({ detail: 'validation failed' }),
      } as unknown as Response),
    )

    await expect(
      createEnvironmentRun('token', 3, {
        algorithm: 'bad',
        selected_simulation_ids: [],
        input_metadata_snapshot: {},
      }),
    ).rejects.toMatchObject({ status: 422 })
  })
})

// ── getEnvironmentRun ────────────────────────────────────────────────────────

describe('getEnvironmentRun', () => {
  afterEach(() => vi.restoreAllMocks())

  it('GETs /environments/:envId/runs/:runId', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse(makeEnvironmentRun({ id: 9 })))
    vi.stubGlobal('fetch', mockFetch)

    const result = await getEnvironmentRun('token', 3, 9)

    const [url] = mockFetch.mock.calls[0] as [string]
    expect(url).toContain('/environments/3/runs/9')
    expect(result.id).toBe(9)
  })

  it('sends the Authorization header', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse(makeEnvironmentRun()))
    vi.stubGlobal('fetch', mockFetch)

    await getEnvironmentRun('bearer-xyz', 3, 9)

    const [, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    const headers = options.headers as Record<string, string>
    expect(headers['Authorization']).toBe('Bearer bearer-xyz')
  })
})

describe('LEC API helpers', () => {
  afterEach(() => vi.restoreAllMocks())

  it('GETs LECs for an environment', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse([]))
    vi.stubGlobal('fetch', mockFetch)

    await getLecs('token', 5)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/environments/5/lecs')
    expect((options.headers as Record<string, string>)['Authorization']).toBe('Bearer token')
  })

  it('PUTs topology payloads to the LEC topology endpoint', async () => {
    const body = {
      topologies: {
        Group: [
          {
            bus: 1,
            name: 'Main',
            ps_limit_kw: 450,
            ph_limit_kw: 120,
            soc_ini_pct: 50,
            soc_max_pct: 90,
            soc_min_pct: 10,
            pess_limit_kw: 80,
            battery_capacity_kwh: 160,
            e_cycle: 1,
            pess_ramp_kw: 80,
            eff_ch_pct: 95,
            eff_dis_pct: 95,
          },
        ],
      },
    }
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse(body))
    vi.stubGlobal('fetch', mockFetch)

    await updateLecTopologies('token', 9, body)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/lecs/9/topologies')
    expect(options.method).toBe('PUT')
    expect(JSON.parse(options.body as string)).toEqual(body)
  })

  it('DELETEs an LEC by id', async () => {
    const mockFetch = vi.fn().mockResolvedValue({ ok: true, status: 204 } as Response)
    vi.stubGlobal('fetch', mockFetch)

    await deleteLec('token', 9)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/lecs/9')
    expect(options.method).toBe('DELETE')
    expect((options.headers as Record<string, string>)['Authorization']).toBe('Bearer token')
  })
})

describe('asset parameter API helpers', () => {
  afterEach(() => vi.restoreAllMocks())

  it('GETs asset-scoped parameters', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse({ parameters: { 'assets.soc_min': 20 } }))
    vi.stubGlobal('fetch', mockFetch)

    const result = await getAssetParameters('token', 12)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/assets/12/parameters')
    expect((options.headers as Record<string, string>)['Authorization']).toBe('Bearer token')
    expect(result.parameters['assets.soc_min']).toBe(20)
  })

  it('PUTs asset-scoped parameters', async () => {
    const payload = { 'assets.soc_min': 15, 'assets.soc_max': 95 }
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse({ parameters: payload }))
    vi.stubGlobal('fetch', mockFetch)

    await setAssetParameters('token', 12, payload)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/assets/12/parameters')
    expect(options.method).toBe('PUT')
    expect(JSON.parse(options.body as string)).toEqual({ parameters: payload })
  })

  it('DELETEs assets by id', async () => {
    const mockFetch = vi.fn().mockResolvedValue({ ok: true, status: 204 } as Response)
    vi.stubGlobal('fetch', mockFetch)

    await deleteAsset('token', 12)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/assets/12')
    expect(options.method).toBe('DELETE')
  })
})

// ── uploadEnvironmentFile ────────────────────────────────────────────────────

describe('uploadEnvironmentFile', () => {
  afterEach(() => vi.restoreAllMocks())

  it('POSTs to /environments/:id/files/:category', async () => {
    const responseBody = {
      fileName: 'demand.csv',
      filePath: '/uploads/demand.csv',
      uploadedAt: '2024-01-01T00:00:00Z',
    }
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse(responseBody))
    vi.stubGlobal('fetch', mockFetch)

    const file = new File(['ts,value\n0,1\n'], 'demand.csv', { type: 'text/csv' })

    await uploadEnvironmentFile('token', 5, 'demand', file)

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/environments/5/files/demand')
    expect(options.method).toBe('POST')
  })

  it('sends the file wrapped in FormData', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({ fileName: 'f.csv', filePath: '/p', uploadedAt: '' }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const file = new File(['data'], 'pv.csv', { type: 'text/csv' })
    await uploadEnvironmentFile('token', 5, 'pv', file)

    const [, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(options.body).toBeInstanceOf(FormData)

    const fd = options.body as FormData
    expect(fd.get('file')).toBe(file)
  })

  it('does NOT include a Content-Type header (lets the browser set multipart boundary)', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({ fileName: 'f.csv', filePath: '/p', uploadedAt: '' }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const file = new File(['x'], 'test.csv', { type: 'text/csv' })
    await uploadEnvironmentFile('token', 5, 'pv', file)

    const [, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    const headers = options.headers as Record<string, string>
    expect(headers['Content-Type']).toBeUndefined()
  })

  it('returns the parsed EnvironmentFileUploadResponse', async () => {
    const expected = {
      fileName: 'demand.csv',
      filePath: '/uploads/env5/demand.csv',
      uploadedAt: '2024-06-01T10:00:00Z',
    }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(makeOkResponse(expected)))

    const file = new File(['t,v'], 'demand.csv', { type: 'text/csv' })
    const result = await uploadEnvironmentFile('token', 5, 'demand', file)

    expect(result.fileName).toBe('demand.csv')
    expect(result.filePath).toBe('/uploads/env5/demand.csv')
  })

  it('supports the building-parameters category', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse({ fileName: 'bp.csv', filePath: '/p', uploadedAt: '' }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const file = new File(['x'], 'bp.csv', { type: 'text/csv' })
    await uploadEnvironmentFile('token', 5, 'building-parameters', file)

    const [url] = mockFetch.mock.calls[0] as [string]
    expect(url).toContain('/files/building-parameters')
  })
})

// ── apiFetch — additional header scenarios ───────────────────────────────────

describe('apiFetch — workspaceId header', () => {
  afterEach(() => vi.restoreAllMocks())

  it('sends X-Workspace-ID header when workspaceId is provided', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse({}))
    vi.stubGlobal('fetch', mockFetch)

    await apiFetch('/some-path', { token: 'tok', workspaceId: 42 })

    const [, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    const headers = options.headers as Record<string, string>
    expect(headers['X-Workspace-ID']).toBe('42')
  })

  it('omits X-Workspace-ID header when workspaceId is not provided', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse({}))
    vi.stubGlobal('fetch', mockFetch)

    await apiFetch('/some-path', { token: 'tok' })

    const [, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    const headers = options.headers as Record<string, string>
    expect(headers['X-Workspace-ID']).toBeUndefined()
  })
})
