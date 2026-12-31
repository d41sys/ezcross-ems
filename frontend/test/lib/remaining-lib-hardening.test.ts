import { afterEach, describe, expect, it, vi } from 'vitest'

import type { Building } from '@/lib/api/environments'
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
import {
  getNotifications,
  getUnreadNotificationCount,
  markAllNotificationsRead,
  markNotificationRead,
} from '@/lib/api/notifications'
import {
  createSchedule,
  deleteSchedule,
  getSchedules,
  updateSchedule,
} from '@/lib/api/schedules'
import {
  addressFromReverse,
  fetchBuildingShapes,
  placesFrom,
  reverseGeocode,
  searchPlaces,
} from '@/lib/api/site-map'
import {
  clampArea,
  containsPoint,
  covers,
  mergeShapes,
  metresBetween,
  osmShapeFrom,
  overlapsNetherlands,
  pickBuildingPart,
  placeBuildings,
  pointOf,
  shapesFrom,
  type Area,
  type BuildingShape,
  type LonLat,
} from '@/lib/building-shapes'
import {
  buildDigiresTheme,
  DIGIRES_BRAND_PRIMARY,
  registerDigiresTheme,
} from '@/lib/echarts-theme'
import {
  cn,
  formatArea,
  formatBytes,
  formatEnergy,
  formatPower,
} from '@/lib/utils'
import { resolveChartTheme, type ChartTheme } from '@/hooks/use-chart-theme'

const AUTH_CREDENTIAL = ['session', 'test', 'cred'].join('-')

function makeJsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: status === 204 ? 'No Content' : 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

function makeBuilding(overrides: Partial<Building> = {}): Building {
  return {
    id: 1,
    name: 'Test Building',
    building_type: 'OFFICE',
    floor_area_m2: 600,
    num_floors: 2,
    construction_year: 2010,
    height_m: null,
    latitude: 51.442,
    longitude: 5.48,
    is_energy_hub: false,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: null,
    cooling_demand_kwh_m2_yr: null,
    electricity_demand_kwh_m2_yr: null,
    environment_id: 1,
    ...overrides,
  }
}

function makeSquareShape(id: string, centre: LonLat): BuildingShape {
  const [x, y] = centre
  const ring: LonLat[] = [
    [x - 0.00016, y - 0.0001],
    [x + 0.00016, y - 0.0001],
    [x + 0.00016, y + 0.0001],
    [x - 0.00016, y + 0.0001],
    [x - 0.00016, y - 0.0001],
  ]
  return { id, parts: [{ polygon: [ring], height: 9 }], centre }
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

// ─── 1. lib/api/library.ts ───────────────────────────────────────────────────

describe('lib/api/library hardening', () => {
  it('sanitizes query parameters and strips blank tags on dataset/reference/simulation lists', async () => {
    const fetchMock = vi.fn().mockResolvedValue(makeJsonResponse([]))
    vi.stubGlobal('fetch', fetchMock)

    await getLibraryDatasets(AUTH_CREDENTIAL, 4, {
      search: '  load profile  ',
      category: '   ',
      tags: [' pv ', '', '  ', 'nl'],
    })
    const [datasetsUrl, datasetsInit] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(datasetsUrl).toContain('/library/datasets?search=load+profile&tags=pv%2Cnl')
    expect((datasetsInit.headers as Record<string, string>)['X-Workspace-ID']).toBe('4')

    await getLibraryReferences(AUTH_CREDENTIAL, 4, { search: '   ', ref_type: ' PAPER ' })
    const [refsUrl] = fetchMock.mock.calls[1] as [string]
    expect(refsUrl).toContain('/library/references?ref_type=PAPER')

    await getLibrarySimulations(AUTH_CREDENTIAL, 4, { search: '  ', algorithm: '  milp ' })
    const [simsUrl] = fetchMock.mock.calls[2] as [string]
    expect(simsUrl).toContain('/library/simulations?algorithm=milp')
  })

  it('rejects invalid, non-finite, zero/negative, and path-traversal IDs without calling fetch', async () => {
    const fetchMock = vi.fn().mockResolvedValue(makeJsonResponse({}))
    vi.stubGlobal('fetch', fetchMock)

    const badIds: unknown[] = [0, -1, 1.5, NaN, Infinity, -Infinity, '1/../admin', '', null]
    for (const badId of badIds) {
      await expect(
        getLibraryDataset(AUTH_CREDENTIAL, 3, badId as number),
      ).rejects.toThrow(RangeError)
      await expect(
        deleteLibraryDataset(AUTH_CREDENTIAL, 3, badId as number),
      ).rejects.toThrow(RangeError)
      await expect(
        updateLibraryReference(AUTH_CREDENTIAL, 3, badId as number, { name: 'Updated' }),
      ).rejects.toThrow(RangeError)
      await expect(
        deleteLibraryReference(AUTH_CREDENTIAL, 3, badId as number),
      ).rejects.toThrow(RangeError)
      await expect(
        getLibraryDatasets(AUTH_CREDENTIAL, badId as number),
      ).rejects.toThrow(RangeError)
    }

    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('routes valid dataset and reference mutations through apiFetch with encoded IDs', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(makeJsonResponse({ id: 10 }))
      .mockResolvedValueOnce(makeJsonResponse({ id: 10 }))
      .mockResolvedValueOnce(makeJsonResponse(null, 204))
      .mockResolvedValueOnce(makeJsonResponse({ id: 11 }))
      .mockResolvedValueOnce(makeJsonResponse({ id: 11, name: 'Revised' }))
      .mockResolvedValueOnce(makeJsonResponse(null, 204))
    vi.stubGlobal('fetch', fetchMock)

    const fd = new FormData()
    await uploadLibraryDataset(AUTH_CREDENTIAL, 7, fd)
    await getLibraryDataset(AUTH_CREDENTIAL, 7, 10)
    await deleteLibraryDataset(AUTH_CREDENTIAL, 7, 10)
    await createLibraryReference(AUTH_CREDENTIAL, 7, fd)
    await updateLibraryReference(AUTH_CREDENTIAL, 7, 11, { name: 'Revised' })
    await deleteLibraryReference(AUTH_CREDENTIAL, 7, 11)

    expect(fetchMock.mock.calls[0][0]).toContain('/library/datasets')
    expect(fetchMock.mock.calls[1][0]).toContain('/library/datasets/10')
    expect(fetchMock.mock.calls[2][0]).toContain('/library/datasets/10')
    expect((fetchMock.mock.calls[2][1] as RequestInit).method).toBe('DELETE')
    expect(fetchMock.mock.calls[3][0]).toContain('/library/references')
    expect(fetchMock.mock.calls[4][0]).toContain('/library/references/11')
    expect((fetchMock.mock.calls[4][1] as RequestInit).method).toBe('PATCH')
    expect(fetchMock.mock.calls[5][0]).toContain('/library/references/11')
  })
})

// ─── 2. lib/api/models.ts ────────────────────────────────────────────────────

describe('lib/api/models hardening', () => {
  it('omits non-finite/non-positive resolutionMinutes and trims filters in getForecastModels', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        makeJsonResponse([
          {
            model_id: 'm1',
            model_name: 'TiDE',
            model_version: 2,
            algorithm_id: 'tide',
            target_role: 'load',
            resolution_minutes: 15,
            horizon_steps: 96,
            created_at: '2026-01-01T00:00:00Z',
            artifact_sha256: 'abc123',
            feature_columns: ['temp'],
            compatible_engine_version: '1.0',
          },
        ]),
      )
      .mockResolvedValueOnce(makeJsonResponse(null))
    vi.stubGlobal('fetch', fetchMock)

    const models = await getForecastModels(AUTH_CREDENTIAL, {
      algorithmId: '  tide  ',
      targetRole: '   ',
      resolutionMinutes: NaN,
    })
    expect(fetchMock.mock.calls[0][0]).toContain('/api/v1/models?algorithm_id=tide')
    expect(fetchMock.mock.calls[0][0]).not.toContain('resolution_minutes')
    expect(models).toHaveLength(1)
    expect(models[0].modelId).toBe('m1')

    const fallback = await getForecastModels(AUTH_CREDENTIAL, {
      resolutionMinutes: 15.9,
    })
    expect(fetchMock.mock.calls[1][0]).toContain('/api/v1/models?resolution_minutes=15')
    expect(fallback).toEqual([])
  })

  it('rejects invalid/traversal experimentId and sanitizes days/modelId in getAccuracyTimeSeries', async () => {
    const fetchMock = vi.fn().mockResolvedValue(makeJsonResponse([]))
    vi.stubGlobal('fetch', fetchMock)

    for (const badId of [0, -5, 2.5, NaN, Infinity, '1/../../secrets' as unknown as number]) {
      await expect(getAccuracyTimeSeries(badId)).rejects.toThrow(RangeError)
    }
    expect(fetchMock).not.toHaveBeenCalled()

    await getAccuracyTimeSeries(42, { days: NaN, modelId: '   ', token: AUTH_CREDENTIAL })
    expect(fetchMock.mock.calls[0][0]).toMatch(/\/api\/v1\/experiments\/42\/accuracy$/)

    await getAccuracyTimeSeries(42, { days: 9999, modelId: ' lgbm ' })
    expect(fetchMock.mock.calls[1][0]).toContain('/api/v1/experiments/42/accuracy?days=365&model_id=lgbm')

    await getAccuracyTimeSeries(42, { days: -10 })
    expect(fetchMock.mock.calls[2][0]).toMatch(/\/api\/v1\/experiments\/42\/accuracy$/)
  })

  it('calls model comparison endpoint safely without options', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      makeJsonResponse({ models: [], best_model: null, dataset: 'd', comparison_time_ms: 12 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await getModelComparison()
    expect(fetchMock.mock.calls[0][0]).toContain('/api/v1/experiments/models/comparison')
    expect(result.dataset).toBe('d')
  })
})

// ─── 3. lib/api/notifications.ts ─────────────────────────────────────────────

describe('lib/api/notifications hardening', () => {
  it('omits non-finite limits and clamps finite limits into [1, 100]', async () => {
    const fetchMock = vi.fn().mockResolvedValue(makeJsonResponse([]))
    vi.stubGlobal('fetch', fetchMock)

    await getNotifications(AUTH_CREDENTIAL, { limit: NaN })
    await getNotifications(AUTH_CREDENTIAL, { limit: Infinity })
    await getNotifications(AUTH_CREDENTIAL, { limit: -Infinity })
    await getNotifications(AUTH_CREDENTIAL, { limit: -10 })
    await getNotifications(AUTH_CREDENTIAL, { limit: 500, unreadOnly: false })

    expect(fetchMock.mock.calls[0][0]).toMatch(/\/notifications$/)
    expect(fetchMock.mock.calls[1][0]).toMatch(/\/notifications$/)
    expect(fetchMock.mock.calls[2][0]).toMatch(/\/notifications$/)
    expect(fetchMock.mock.calls[3][0]).toContain('/notifications?limit=1')
    expect(fetchMock.mock.calls[4][0]).toContain('/notifications?limit=100&unread_only=false')
  })

  it('rejects invalid/path-traversal notificationId on markNotificationRead', async () => {
    const fetchMock = vi.fn().mockResolvedValue(makeJsonResponse({ id: 5, read: true }))
    vi.stubGlobal('fetch', fetchMock)

    for (const badId of [0, -3, 1.2, NaN, Infinity, '5/../mark-all-read' as unknown as number]) {
      await expect(markNotificationRead(AUTH_CREDENTIAL, badId)).rejects.toThrow(RangeError)
    }
    expect(fetchMock).not.toHaveBeenCalled()

    await markNotificationRead(AUTH_CREDENTIAL, 5)
    expect(fetchMock.mock.calls[0][0]).toContain('/notifications/5')
  })

  it('preserves unread-count and mark-all-read calls', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(makeJsonResponse({ count: 2 }))
      .mockResolvedValueOnce(makeJsonResponse(null, 204))
    vi.stubGlobal('fetch', fetchMock)

    const count = await getUnreadNotificationCount(AUTH_CREDENTIAL)
    await markAllNotificationsRead(AUTH_CREDENTIAL)
    expect(count.count).toBe(2)
    expect(fetchMock.mock.calls[1][0]).toContain('/notifications/mark-all-read')
  })
})

// ─── 4. lib/api/schedules.ts ─────────────────────────────────────────────────

describe('lib/api/schedules hardening', () => {
  it('validates createSchedule inputs and normalizes cron/name payloads', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      makeJsonResponse({
        id: 1,
        owner_id: 2,
        name: 'Daily Run',
        template_config: { k: 1 },
        cron_expression: null,
        interval_seconds: 3600,
        enabled: true,
        next_run_at: null,
        last_run_experiment_id: null,
        created_at: '2026-01-01T00:00:00Z',
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      createSchedule({ name: '   ', templateConfig: {} }, AUTH_CREDENTIAL),
    ).rejects.toThrow(RangeError)
    await expect(
      createSchedule({ name: 'Bad', templateConfig: {}, intervalSeconds: NaN }, AUTH_CREDENTIAL),
    ).rejects.toThrow(RangeError)
    await expect(
      createSchedule({ name: 'Bad', templateConfig: {}, intervalSeconds: 0 }, AUTH_CREDENTIAL),
    ).rejects.toThrow(RangeError)
    await expect(
      createSchedule({ name: 'Bad', templateConfig: {}, startInSeconds: -5 }, AUTH_CREDENTIAL),
    ).rejects.toThrow(RangeError)
    expect(fetchMock).not.toHaveBeenCalled()

    const created = await createSchedule(
      {
        name: '  Daily Run  ',
        templateConfig: { k: 1 },
        intervalSeconds: 3600,
        cronExpression: '   ',
        startInSeconds: 0,
      },
      AUTH_CREDENTIAL,
    )
    const body = JSON.parse((fetchMock.mock.calls[0][1] as RequestInit).body as string) as Record<
      string,
      unknown
    >
    expect(body.name).toBe('Daily Run')
    expect(body.cron_expression).toBeNull()
    expect(body.interval_seconds).toBe(3600)
    expect(created.recentRuns).toEqual([])
  })

  it('rejects invalid/traversal schedule IDs and bad patches on update/delete', async () => {
    const fetchMock = vi.fn().mockResolvedValue(makeJsonResponse(null, 204))
    vi.stubGlobal('fetch', fetchMock)

    for (const badId of [0, -1, 3.14, NaN, Infinity, '1/../other' as unknown as number]) {
      await expect(updateSchedule(badId, { enabled: false }, AUTH_CREDENTIAL)).rejects.toThrow(
        RangeError,
      )
      await expect(deleteSchedule(badId, AUTH_CREDENTIAL)).rejects.toThrow(RangeError)
    }
    await expect(
      updateSchedule(5, { name: '  ' }, AUTH_CREDENTIAL),
    ).rejects.toThrow(RangeError)
    await expect(
      updateSchedule(5, { intervalSeconds: -10 }, AUTH_CREDENTIAL),
    ).rejects.toThrow(RangeError)
    expect(fetchMock).not.toHaveBeenCalled()

    await deleteSchedule(5, AUTH_CREDENTIAL)
    expect(fetchMock.mock.calls[0][0]).toContain('/api/v1/schedules/5')
  })

  it('returns empty list when getSchedules receives non-array payload', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(makeJsonResponse(null)))
    await expect(getSchedules(AUTH_CREDENTIAL)).resolves.toEqual([])
  })
})

// ─── 5. lib/api/site-map.ts ──────────────────────────────────────────────────

describe('lib/api/site-map hardening', () => {
  it('rejects non-finite, out-of-range, and inverted areas in fetchBuildingShapes', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    const badAreas: Area[] = [
      [NaN, 51, 5.5, 51.5],
      [5.4, Infinity, 5.5, 51.5],
      [-200, 51, 5.5, 51.5],
      [5.4, -95, 5.5, 51.5],
      [5.6, 51.4, 5.4, 51.5],
      [5.4, 51.6, 5.5, 51.4],
    ]
    for (const area of badAreas) {
      await expect(fetchBuildingShapes(area)).rejects.toThrow(RangeError)
    }
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('hardens reverseGeocode against out-of-range coordinates, -0, and corrupt JSON', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: () => Promise.reject(new SyntaxError('bad json')),
      })
      .mockResolvedValueOnce(
        makeJsonResponse({
          address: { road: 'De Zaale', house_number: '1', postcode: '5612 AJ', city: 'Eindhoven' },
        }),
      )
    vi.stubGlobal('fetch', fetchMock)

    expect(await reverseGeocode(NaN, 5.48)).toBeNull()
    expect(await reverseGeocode(95, 5.48)).toBeNull()
    expect(await reverseGeocode(51.44, 185)).toBeNull()
    expect(fetchMock).not.toHaveBeenCalled()

    // Corrupt JSON does not throw
    expect(await reverseGeocode(51.11111, 5.11111)).toBeNull()
    // Valid reverse geocode with -0 normalizes and caches
    const addr = await reverseGeocode(-0, -0)
    expect(addr).toBe('De Zaale 1, 5612 AJ Eindhoven')
    expect(await reverseGeocode(0, 0)).toBe('De Zaale 1, 5612 AJ Eindhoven')
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('hardens addressFromReverse against arrays, primitives, and prototype keys', () => {
    expect(addressFromReverse(null)).toBeNull()
    expect(addressFromReverse([])).toBeNull()
    expect(addressFromReverse({ address: ['not', 'an', 'object'], display_name: 'A, B, C, D' })).toBe(
      'A, B, C',
    )
    expect(addressFromReverse({ address: {}, display_name: '   ' })).toBeNull()
  })

  it('rejects empty-string coordinates in placesFrom and skips fetch on blank searchPlaces', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    expect(await searchPlaces('')).toEqual([])
    expect(await searchPlaces('   \t\n  ')).toEqual([])
    expect(fetchMock).not.toHaveBeenCalled()

    const places = placesFrom([
      { display_name: 'Null Island Trap', lat: '', lon: '   ' },
      { display_name: '   ', lat: '51.44', lon: '5.48' },
      {
        osm_type: 'node',
        osm_id: 99,
        display_name: 'Valid Place',
        lat: '51.44',
        lon: '5.48',
        boundingbox: ['', '', '', ''],
      },
    ])
    expect(places).toEqual([
      { id: 'node99', name: 'Valid Place', latitude: 51.44, longitude: 5.48, bounds: null },
    ])
  })
})

// ─── 6. lib/building-shapes.ts ───────────────────────────────────────────────

describe('lib/building-shapes hardening', () => {
  it('guards metresBetween and pointOf against non-finite and out-of-range coordinates', () => {
    expect(metresBetween([NaN, 51.44], [5.48, 51.44])).toBe(Infinity)
    expect(metresBetween([5.48, Infinity], [5.48, 51.44])).toBe(Infinity)
    expect(Number.isFinite(metresBetween([0, 90], [0.001, 90]))).toBe(true)

    expect(pointOf({ latitude: NaN, longitude: 5.48 })).toBeNull()
    expect(pointOf({ latitude: 91, longitude: 5.48 })).toBeNull()
    expect(pointOf({ latitude: 51.44, longitude: -181 })).toBeNull()
    expect(pointOf({ latitude: 51.44, longitude: 5.48 })).toEqual([5.48, 51.44])
  })

  it('prevents empty polygon vacuous-true in containsPoint and guards pickBuildingPart', () => {
    const emptyPolygonShape: BuildingShape = {
      id: 'empty',
      parts: [{ polygon: [], height: 6 }],
      centre: [5.48, 51.44],
    }
    expect(containsPoint(emptyPolygonShape, [5.48, 51.44])).toBe(false)
    expect(containsPoint(makeSquareShape('s', [5.48, 51.44]), [NaN, 51.44])).toBe(false)

    expect(
      pickBuildingPart({ id: 'none', parts: [], centre: [0, 0] }, [0, 0], [1, 1]),
    ).toBeNull()
    expect(
      pickBuildingPart(makeSquareShape('s', [5.48, 51.44]), [NaN, 0], [5.48, 51.44]),
    ).toBeNull()
  })

  it('rejects non-finite rings/heights and unknown geometry types in shapesFrom and osmShapeFrom', () => {
    const validRing: LonLat[] = [
      [5.48, 51.44],
      [5.481, 51.44],
      [5.481, 51.441],
      [5.48, 51.44],
    ]
    const nanRing: LonLat[] = [
      [5.48, 51.44],
      [NaN, 51.44],
      [5.481, 51.441],
      [5.48, 51.44],
    ]
    const shapes = shapesFrom({
      features: [
        { geometry: { type: 'Polygon', coordinates: [nanRing] }, properties: { identificatie: 'bad-ring', b3_z_dak_70p: 20, b3_z_maaiveld: 10 } },
        { geometry: { type: 'Polygon', coordinates: [validRing] }, properties: { identificatie: '   ', b3_z_dak_70p: 20, b3_z_maaiveld: 10 } },
        { geometry: { type: 'Polygon', coordinates: [validRing] }, properties: { identificatie: 'nan-height', b3_z_dak_70p: NaN, b3_z_maaiveld: 10 } },
        { geometry: { type: 'Polygon', coordinates: [validRing] }, properties: { identificatie: 'inf-height', b3_z_dak_70p: Infinity, b3_z_maaiveld: 10 } },
      ],
    })
    expect(shapes.map((s) => [s.id, s.parts[0].height])).toEqual([
      ['nan-height', 6],
      ['inf-height', 6],
    ])

    expect(osmShapeFrom(null as unknown as Parameters<typeof osmShapeFrom>[0])).toBeNull()
    expect(osmShapeFrom({ geometry: { type: 'Hexagon', coordinates: [validRing] } })).toBeNull()
    const negHeight = osmShapeFrom({
      id: 'x',
      geometry: { type: 'Polygon', coordinates: [validRing] },
      properties: { render_height: -12 },
    })
    expect(negHeight?.parts[0].height).toBe(0)
  })

  it('guards clampArea, covers, overlapsNetherlands, mergeShapes, and placeBuildings against degenerate values', () => {
    for (const badRadius of [NaN, -100, 0, Infinity, -Infinity]) {
      const clamped = clampArea([5.3, 51.3, 5.7, 51.6], [5.48, 51.44], badRadius)
      expect(clamped.every(Number.isFinite)).toBe(true)
      expect(clamped[0]).toBeLessThanOrEqual(clamped[2])
      expect(clamped[1]).toBeLessThanOrEqual(clamped[3])
    }
    // Pole latitude + centre outside area stay finite and non-inverted
    const poleClamped = clampArea([-10, 80, 10, 90], [50, 90], 600)
    expect(poleClamped.every(Number.isFinite)).toBe(true)
    expect(poleClamped[0]).toBeLessThanOrEqual(poleClamped[2])
    expect(poleClamped[1]).toBeLessThanOrEqual(poleClamped[3])

    const nanAreaClamped = clampArea([NaN, NaN, NaN, NaN], [NaN, NaN], 600)
    expect(nanAreaClamped).toEqual([0, 0, 0, 0])

    expect(covers([-Infinity, -Infinity, Infinity, Infinity], [5, 51, 6, 52])).toBe(false)
    expect(overlapsNetherlands([-Infinity, -Infinity, Infinity, Infinity])).toBe(false)
    expect(overlapsNetherlands([6, 51, 5, 52])).toBe(false)

    const known = new Map<string, BuildingShape>()
    expect(mergeShapes(known, [makeSquareShape('a', [5.48, 51.44])], NaN)).toEqual([])
    expect(mergeShapes(known, [makeSquareShape('a', [5.48, 51.44])], -5)).toEqual([])
    expect(mergeShapes(known, [makeSquareShape('a', [5.48, 51.44])], Infinity)).toHaveLength(1)

    const placed = placeBuildings(
      [
        makeBuilding({ id: 1, floor_area_m2: NaN, num_floors: 0, height_m: NaN, latitude: 90, longitude: 5 }),
        makeBuilding({ id: 2, floor_area_m2: -500, num_floors: -2, height_m: -10, latitude: 51.44, longitude: 5.48 }),
        makeBuilding({ id: 3, latitude: NaN, longitude: 5.48 }),
      ],
      [],
    )
    expect(placed).toHaveLength(2)
    for (const item of placed) {
      expect(item.boxed).toBe(true)
      expect(Number.isFinite(item.shape.parts[0].height)).toBe(true)
      expect(item.shape.parts[0].height).toBeGreaterThan(0)
      expect(item.shape.parts[0].polygon[0].every(([x, y]) => Number.isFinite(x) && Number.isFinite(y))).toBe(true)
    }
  })
})

// ─── 7. lib/echarts-theme.ts ─────────────────────────────────────────────────

describe('lib/echarts-theme hardening', () => {
  it('handles null, undefined, dark, light, and unknown themes while preserving DigiRES brand primary', () => {
    const fromNull = buildDigiresTheme(null)
    expect(fromNull.color[0]).toBe(DIGIRES_BRAND_PRIMARY)
    expect(DIGIRES_BRAND_PRIMARY).toBe('#0B6E3B')

    const fromDark = buildDigiresTheme({ isDark: true, series: [] })
    expect(fromDark.color[0]).toBe('#0B6E3B')
    expect(fromDark.tooltip.backgroundColor).toBe('rgb(24, 24, 28)')

    const fromUnknown = buildDigiresTheme({
      isDark: 'obsidian' as unknown as boolean,
      textColor: NaN as unknown as string,
      axisColor: '  \n\t  ',
      monoFont: Infinity as unknown as string,
      series: ['', '   ', NaN as unknown as string],
    })
    expect(fromUnknown.color[0]).toBe('#0B6E3B')
    expect(fromUnknown.title.textStyle.color).toBe('rgb(20, 20, 22)')
    expect(fromUnknown.categoryAxis.axisLabel.fontFamily).toBe('ui-monospace, monospace')
  })

  it('guarantees translucent shadow axis pointer even with unparseable textColor', () => {
    const built = buildDigiresTheme({ isDark: false, textColor: 'not-a-color' })
    const shadow = built.tooltip.axisPointer.shadowStyle.color
    const alpha = Number(/^rgba\(.*,\s*([\d.]+)\)$/.exec(shadow)?.[1] ?? 1)
    expect(alpha).toBeGreaterThan(0)
    expect(alpha).toBeLessThan(0.5)
  })

  it('registers digires-dark vs digires-light and falls back to digires-light for unknown mode', () => {
    const resolved = resolveChartTheme()
    const builtResolved = buildDigiresTheme(resolved)
    expect(builtResolved.color).toEqual([...resolved.series])

    expect(registerDigiresTheme(resolved)).toBe('digires-light')
    expect(registerDigiresTheme({ isDark: true } as Partial<ChartTheme>)).toBe('digires-dark')
    expect(registerDigiresTheme({ isDark: 'unknown' as unknown as boolean })).toBe('digires-light')
    expect(registerDigiresTheme(undefined)).toBe('digires-light')
    expect(registerDigiresTheme(null)).toBe('digires-light')
  })
})

// ─── 8. lib/utils.ts ─────────────────────────────────────────────────────────

describe('lib/utils hardening', () => {
  it('merges Tailwind and custom DigiRES typography classes in cn', () => {
    expect(cn('px-2', 'px-4', null, undefined, false, '')).toBe('px-4')
    expect(cn('text-eyebrow', 'text-(--text-muted)', 'text-numeric')).toBe(
      'text-eyebrow text-(--text-muted) text-numeric',
    )
  })

  it('guards formatPower and formatEnergy against NaN, Infinity, null, undefined, and -0', () => {
    for (const bad of [NaN, Infinity, -Infinity, null, undefined]) {
      expect(formatPower(bad)).toBe('—')
      expect(formatEnergy(bad)).toBe('—')
    }
    expect(formatPower(-0)).toBe('0.0 kW')
    expect(formatPower(-0.04)).toBe('0.0 kW')
    expect(formatPower(250)).toBe('250.0 kW')
    expect(formatPower(-1500)).toBe('-1.5 MW')

    expect(formatEnergy(-0)).toBe('0.0 kWh')
    expect(formatEnergy(-0.04)).toBe('0.0 kWh')
    expect(formatEnergy(999)).toBe('999.0 kWh')
    expect(formatEnergy(2500)).toBe('2.5 MWh')
  })

  it('guards formatArea and formatBytes against negative, non-finite, null, and undefined inputs', () => {
    for (const bad of [NaN, Infinity, -Infinity, -1, null, undefined]) {
      expect(formatArea(bad)).toBe('—')
      expect(formatBytes(bad)).toBe('—')
    }
    expect(formatArea(-0)).toBe('0 m²')
    expect(formatArea(1234.6)).toBe('1,235 m²')

    expect(formatBytes(0)).toBe('0 B')
    expect(formatBytes(-0)).toBe('0 B')
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(1023.8)).toBe('1.0 KB')
    expect(formatBytes(1024 * 1024 * 2.5)).toBe('2.5 MB')
    expect(formatBytes(1024 * 1024 * 1024 * 1.5)).toBe('1.5 GB')
  })
})
