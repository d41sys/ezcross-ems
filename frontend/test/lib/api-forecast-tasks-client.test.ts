import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  crawlForecastData,
  crawlHistoricalData,
  createForecastTask,
  deleteForecastTask,
  deleteForecastTaskSchedule,
  getForecastModelCatalog,
  getForecastSeries,
  getForecastTask,
  listForecastTaskRuns,
  listForecastTasks,
  profileForecastTask,
  runForecastTask,
  scheduleForecastTask,
  updateForecastTask,
  type EDAProfile,
  type ForecastDataCrawl,
  type ForecastModelCatalog,
  type ForecastSeriesDay,
  type ForecastTask,
  type ForecastTaskRun,
  type ForecastType,
} from '@/lib/api/forecast-tasks'

function makeJsonResponse(body: unknown, status = 200, statusText = 'OK'): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    statusText,
    headers: status === 204 ? undefined : { 'Content-Type': 'application/json' },
  })
}

function stubFetchWith(response: Response): ReturnType<typeof vi.fn> {
  const mockFetch = vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', mockFetch)
  return mockFetch
}

function getCall(mockFetch: ReturnType<typeof vi.fn>, index = 0): {
  url: string
  init: RequestInit
  headers: Record<string, string>
} {
  const call = mockFetch.mock.calls[index]
  expect(call).toBeDefined()
  const [url, init] = call as [string, RequestInit]
  return {
    url,
    init,
    headers: (init.headers ?? {}) as Record<string, string>,
  }
}

const sampleEdaProfile: EDAProfile = {
  row_count: 8760,
  series_count: 1,
  resolution: '1h',
  duration: '365d',
  time_coverage: {
    start: '2025-01-01T00:00:00Z',
    end: '2025-12-31T23:00:00Z',
    span_hours: 8760,
    tz_aware: true,
  },
  missing_percentage: 0,
  duplicate_timestamps: 0,
  outlier_count: 3,
  daily_seasonality: true,
  weekly_seasonality: true,
  detected_seasonality: ['daily', 'weekly'],
  quality: {
    missing_values: 0,
    duplicates: 0,
    gaps: 0,
    constant_columns: [],
    parse_failures: 0,
    outliers: 3,
  },
  correlations: [{ feature: 'temperature_2m', correlation: -0.62 }],
  line_chart: [{ timestamp: '2025-01-01T00:00:00Z', value: 120.5 }],
  target_column: 'load_kw',
  timestamp_column: 'timestamp',
  numeric_columns: ['load_kw', 'temperature_2m'],
}

function makeRawTask(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 7,
    workspace_id: 3,
    owner_id: 1,
    name: 'Campus Electric Demand',
    forecast_type: 'electric_demand',
    historical_source: { kind: 'upload', datasetId: 42 },
    start_date: '2025-01-01',
    end_date: '2025-12-31',
    dataset_id: 42,
    target_column: 'load_kw',
    timestamp_column: 'timestamp',
    series_id_column: null,
    column_mappings: {},
    eda_profile: null,
    dataset_fingerprint: 'sha256-abc',
    use_multivariate: true,
    covariate_provider: 'open_meteo',
    covariate_provider_config: { model: 'knmi_seamless' },
    feature_pack: 'weather_basic',
    selected_covariates: ['temperature_2m'],
    model_id: 'lightgbm',
    metrics: ['mae', 'rmse'],
    primary_metric: 'mae',
    advanced_config: { horizon_hours: 24 },
    latest_experiment_id: 99,
    latest_experiment: null,
    schedule_policy: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
    ...overrides,
  }
}

describe('frontend/lib/api/forecast-tasks.ts', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  describe('listForecastTasks and schedule_policy normalization', () => {
    it('GETs /api/v1/forecast-tasks without query string when workspaceId is undefined', async () => {
      const mockFetch = stubFetchWith(
        makeJsonResponse([
          makeRawTask({
            id: 1,
            schedule_policy: {
              mode: 'schedule',
              first_run_at: '2026-02-01T06:00:00Z',
              timezone: 'Europe/Amsterdam',
              repeat_every_days: 1,
            },
          }),
          makeRawTask({
            id: 2,
            schedule_policy: { mode: 'run_now' },
          }),
          makeRawTask({
            id: 3,
            schedule_policy: { mode: 'schedule', timezone: 'UTC' },
          }),
          makeRawTask({
            id: 4,
            schedule_policy: { mode: 'unknown_mode' },
          }),
        ]),
      )

      const tasks = await listForecastTasks(undefined, 'tok-ft')

      const { url, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/forecast-tasks')
      expect(headers.Authorization).toBe('Bearer tok-ft')
      expect(tasks).toHaveLength(4)
      expect(tasks[0].schedule_policy).toEqual({
        mode: 'schedule',
        firstRunAt: '2026-02-01T06:00:00Z',
        timezone: 'Europe/Amsterdam',
        repeatEveryDays: 1,
      })
      expect(tasks[1].schedule_policy).toEqual({ mode: 'run_now' })
      expect(tasks[2].schedule_policy).toBeNull()
      expect(tasks[3].schedule_policy).toBeNull()
    })

    it('includes workspace_id query param for positive workspaceId and preserves workspaceId=0', async () => {
      const posMock = stubFetchWith(makeJsonResponse([]))
      await listForecastTasks(15, 'tok-ft')
      expect(getCall(posMock).url).toBe('/api/v1/forecast-tasks?workspace_id=15')

      const zeroMock = stubFetchWith(makeJsonResponse([]))
      await listForecastTasks(0, 'tok-ft')
      expect(getCall(zeroMock).url).toBe('/api/v1/forecast-tasks?workspace_id=0')
    })

    it('omits Authorization header when token is not provided', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse([]))

      await listForecastTasks()

      const { headers } = getCall(mockFetch)
      expect(headers.Authorization).toBeUndefined()
    })
  })

  describe('getForecastTask, createForecastTask, updateForecastTask, deleteForecastTask', () => {
    it('getForecastTask GETs /api/v1/forecast-tasks/:id and normalizes camelCase schedule_policy', async () => {
      const mockFetch = stubFetchWith(
        makeJsonResponse(
          makeRawTask({
            schedule_policy: {
              mode: 'schedule',
              firstRunAt: '2026-03-01T08:00:00Z',
              timezone: 'Europe/Amsterdam',
              repeatEveryDays: 7,
            },
          }),
        ),
      )

      const task: ForecastTask = await getForecastTask(7, 'tok-get')

      const { url, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/forecast-tasks/7')
      expect(headers.Authorization).toBe('Bearer tok-get')
      expect(task.schedule_policy).toEqual({
        mode: 'schedule',
        firstRunAt: '2026-03-01T08:00:00Z',
        timezone: 'Europe/Amsterdam',
        repeatEveryDays: 7,
      })
    })

    it('createForecastTask maps minimal payload defaults to backend snake_case fields', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(makeRawTask(), 201))

      await createForecastTask(
        { name: 'PV Task', forecastType: 'pv_generation' },
        'tok-create',
      )

      const { url, init, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/forecast-tasks')
      expect(init.method).toBe('POST')
      expect(headers.Authorization).toBe('Bearer tok-create')
      expect(JSON.parse(init.body as string)).toEqual({
        name: 'PV Task',
        forecast_type: 'pv_generation',
        historical_source: {},
        column_mappings: {},
        use_multivariate: false,
        covariate_provider_config: {},
        selected_covariates: [],
        model_id: 'auto',
        metrics: [],
        advanced_config: {},
      })
    })

    it('createForecastTask maps all optional camelCase fields to snake_case', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(makeRawTask(), 201))

      await createForecastTask(
        {
          name: 'Full Task',
          forecastType: 'market_price',
          workspaceId: 9,
          historicalSource: { kind: 'api', endpoint: '/prices' },
          startDate: '2025-01-01',
          endDate: '2025-06-30',
          datasetId: 12,
          targetColumn: 'eur_mwh',
          timestampColumn: 'ts',
          seriesIdColumn: 'zone',
          columnMappings: { eur_mwh: 'target' },
          useMultivariate: true,
          covariateProvider: 'open_meteo',
          covariateProviderConfig: { lat: 51.4 },
          featurePack: 'market_v1',
          selectedCovariates: ['wind_speed_10m'],
          modelId: 'chronos',
          metrics: ['mae', 'wql'],
          primaryMetric: 'wql',
          advancedConfig: { horizon_hours: 48, quantiles: [0.1, 0.5, 0.9] },
          schedulePolicy: { mode: 'run_now' },
        },
        'tok-create',
      )

      const { init } = getCall(mockFetch)
      expect(JSON.parse(init.body as string)).toEqual({
        name: 'Full Task',
        forecast_type: 'market_price',
        workspace_id: 9,
        historical_source: { kind: 'api', endpoint: '/prices' },
        start_date: '2025-01-01',
        end_date: '2025-06-30',
        dataset_id: 12,
        target_column: 'eur_mwh',
        timestamp_column: 'ts',
        series_id_column: 'zone',
        column_mappings: { eur_mwh: 'target' },
        use_multivariate: true,
        covariate_provider: 'open_meteo',
        covariate_provider_config: { lat: 51.4 },
        feature_pack: 'market_v1',
        selected_covariates: ['wind_speed_10m'],
        model_id: 'chronos',
        metrics: ['mae', 'wql'],
        primary_metric: 'wql',
        advanced_config: { horizon_hours: 48, quantiles: [0.1, 0.5, 0.9] },
        schedule_policy: { mode: 'run_now' },
      })
    })

    it('updateForecastTask PATCHes only defined fields and preserves falsy values', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(makeRawTask({ use_multivariate: false })))

      await updateForecastTask(
        7,
        {
          name: 'Renamed',
          forecastType: 'heat_demand',
          workspaceId: 0,
          historicalSource: {},
          startDate: '2025-02-01',
          endDate: '2025-03-01',
          datasetId: 0,
          targetColumn: 'heat_kw',
          timestampColumn: 'ts',
          seriesIdColumn: 'site',
          columnMappings: {},
          edaProfile: sampleEdaProfile,
          datasetFingerprint: 'fp-2',
          useMultivariate: false,
          covariateProvider: 'open_meteo',
          covariateProviderConfig: {},
          featurePack: 'basic',
          selectedCovariates: [],
          modelId: 'lightgbm',
          metrics: ['smape'],
          primaryMetric: 'smape',
          advancedConfig: { lookback_days: 30 },
          schedulePolicy: { mode: 'run_now' },
        },
        'tok-patch',
      )

      const { url, init, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/forecast-tasks/7')
      expect(init.method).toBe('PATCH')
      expect(headers.Authorization).toBe('Bearer tok-patch')
      expect(JSON.parse(init.body as string)).toEqual({
        name: 'Renamed',
        forecast_type: 'heat_demand',
        workspace_id: 0,
        historical_source: {},
        start_date: '2025-02-01',
        end_date: '2025-03-01',
        dataset_id: 0,
        target_column: 'heat_kw',
        timestamp_column: 'ts',
        series_id_column: 'site',
        column_mappings: {},
        eda_profile: sampleEdaProfile,
        dataset_fingerprint: 'fp-2',
        use_multivariate: false,
        covariate_provider: 'open_meteo',
        covariate_provider_config: {},
        feature_pack: 'basic',
        selected_covariates: [],
        model_id: 'lightgbm',
        metrics: ['smape'],
        primary_metric: 'smape',
        advanced_config: { lookback_days: 30 },
        schedule_policy: { mode: 'run_now' },
      })
    })

    it('updateForecastTask omits undefined keys on sparse updates', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(makeRawTask()))

      await updateForecastTask(7, { modelId: 'auto' }, 'tok-patch')

      const { init } = getCall(mockFetch)
      expect(JSON.parse(init.body as string)).toEqual({ model_id: 'auto' })
    })

    it('deleteForecastTask DELETEs /api/v1/forecast-tasks/:id and handles 204', async () => {
      const mockFetch = stubFetchWith(makeJsonResponse(null, 204))

      const res = await deleteForecastTask(7, 'tok-del')

      expect(res).toBeNull()
      const { url, init, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/forecast-tasks/7')
      expect(init.method).toBe('DELETE')
      expect(headers.Authorization).toBe('Bearer tok-del')
    })
  })

  describe('Data crawl, profiling, execution, scheduling, series, catalog, and runs', () => {
    it('crawlHistoricalData POSTs with default provider "ioe" and explicit provider override', async () => {
      const responsePayload = { dataset_id: 55, status: 'ready', eda_profile: sampleEdaProfile }
      const defaultMock = stubFetchWith(makeJsonResponse(responsePayload))

      const res = await crawlHistoricalData(
        7,
        { endpoint: '/ioe/meters/1', startDate: '2025-01-01', endDate: '2025-02-01' },
        'tok-crawl',
      )

      expect(res).toEqual(responsePayload)
      const firstCall = getCall(defaultMock)
      expect(firstCall.url).toBe('/api/v1/forecast-tasks/7/historical-data/crawl')
      expect(firstCall.init.method).toBe('POST')
      expect(JSON.parse(firstCall.init.body as string)).toEqual({
        provider: 'ioe',
        endpoint: '/ioe/meters/1',
        start_date: '2025-01-01',
        end_date: '2025-02-01',
      })

      const customMock = stubFetchWith(makeJsonResponse(responsePayload))
      await crawlHistoricalData(
        7,
        { provider: 'entsoe', endpoint: '/prices', startDate: '2025-01-01', endDate: '2025-01-07' },
        'tok-crawl',
      )
      expect(JSON.parse(getCall(customMock).init.body as string).provider).toBe('entsoe')
    })

    it('profileForecastTask POSTs to /profile with optional and full request payloads', async () => {
      const emptyMock = stubFetchWith(makeJsonResponse(sampleEdaProfile))
      const res = await profileForecastTask(7, undefined, 'tok-prof')
      expect(res).toEqual(sampleEdaProfile)
      expect(getCall(emptyMock).url).toBe('/api/v1/forecast-tasks/7/profile')
      expect(getCall(emptyMock).init.method).toBe('POST')
      expect(JSON.parse(getCall(emptyMock).init.body as string)).toEqual({})

      const fullMock = stubFetchWith(makeJsonResponse(sampleEdaProfile))
      await profileForecastTask(
        7,
        {
          datasetId: 42,
          targetColumn: 'load_kw',
          timestampColumn: 'ts',
          seriesIdColumn: 'meter_id',
          startDate: '2025-01-01',
          endDate: '2025-06-01',
        },
        'tok-prof',
      )
      expect(JSON.parse(getCall(fullMock).init.body as string)).toEqual({
        dataset_id: 42,
        target_column: 'load_kw',
        timestamp_column: 'ts',
        series_id_column: 'meter_id',
        start_date: '2025-01-01',
        end_date: '2025-06-01',
      })
    })

    it('crawlForecastData POSTs defaults and explicit weather model/location/features', async () => {
      const crawlResult: ForecastDataCrawl = {
        provider: 'open_meteo',
        model: 'knmi_seamless',
        horizon_hours: 48,
        latitude: 51.4416,
        longitude: 5.4697,
        features: ['temperature_2m', 'shortwave_radiation'],
        unsupported_features: [],
        recommended_features: ['temperature_2m'],
        covered: true,
        valid_through: '2026-01-05T00:00:00Z',
        available_features: ['temperature_2m', 'shortwave_radiation'],
        rows: 48,
        start: '2026-01-03T00:00:00Z',
        end: '2026-01-05T00:00:00Z',
        summary: [
          { feature: 'temperature_2m', variable: 'temperature_2m', min: 2, mean: 6.5, max: 11 },
        ],
      }
      const defaultMock = stubFetchWith(makeJsonResponse(crawlResult))
      await crawlForecastData(7, {}, 'tok-w')
      expect(getCall(defaultMock).url).toBe('/api/v1/forecast-tasks/7/forecast-data/crawl')
      expect(getCall(defaultMock).init.method).toBe('POST')
      expect(JSON.parse(getCall(defaultMock).init.body as string)).toEqual({
        provider: 'open_meteo',
        horizon_hours: 24,
      })

      const explicitMock = stubFetchWith(makeJsonResponse(crawlResult))
      const res = await crawlForecastData(
        7,
        {
          provider: 'open_meteo',
          model: 'knmi_seamless',
          latitude: 51.4416,
          longitude: 5.4697,
          horizonHours: 48,
          features: ['temperature_2m', 'shortwave_radiation'],
        },
        'tok-w',
      )
      expect(res).toEqual(crawlResult)
      expect(JSON.parse(getCall(explicitMock).init.body as string)).toEqual({
        provider: 'open_meteo',
        model: 'knmi_seamless',
        latitude: 51.4416,
        longitude: 5.4697,
        horizon_hours: 48,
        features: ['temperature_2m', 'shortwave_radiation'],
      })
    })

    it('runForecastTask POSTs to /api/v1/forecast-tasks/:id/run', async () => {
      const runRes = { experiment_id: 101, status: 'QUEUED', name: 'Run #1', results: {} }
      const mockFetch = stubFetchWith(makeJsonResponse(runRes, 202))

      const res = await runForecastTask(7, 'tok-run')

      expect(res).toEqual(runRes)
      const { url, init, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/forecast-tasks/7/run')
      expect(init.method).toBe('POST')
      expect(headers.Authorization).toBe('Bearer tok-run')
    })

    it('scheduleForecastTask PUTs schedule and deleteForecastTaskSchedule DELETEs it', async () => {
      const scheduleRes = {
        schedule_id: 12,
        name: 'Daily forecast',
        enabled: true,
        next_run_at: '2026-02-01T06:00:00Z',
        timezone: 'Europe/Amsterdam',
        interval_seconds: 86400,
      }
      const putMock = stubFetchWith(makeJsonResponse(scheduleRes))

      const res = await scheduleForecastTask(
        7,
        { firstRunAt: '2026-02-01T06:00:00Z', timezone: 'Europe/Amsterdam', repeatEveryDays: 1 },
        'tok-sched',
      )

      expect(res).toEqual(scheduleRes)
      const putCall = getCall(putMock)
      expect(putCall.url).toBe('/api/v1/forecast-tasks/7/schedule')
      expect(putCall.init.method).toBe('PUT')
      expect(JSON.parse(putCall.init.body as string)).toEqual({
        first_run_at: '2026-02-01T06:00:00Z',
        timezone: 'Europe/Amsterdam',
        repeat_every_days: 1,
      })

      const delMock = stubFetchWith(makeJsonResponse(null, 204))
      await deleteForecastTaskSchedule(7, 'tok-sched')
      const delCall = getCall(delMock)
      expect(delCall.url).toBe('/api/v1/forecast-tasks/7/schedule')
      expect(delCall.init.method).toBe('DELETE')
    })

    it('getForecastSeries omits date query when null and URL-encodes date when provided', async () => {
      const day: ForecastSeriesDay = {
        date: '2025-05-01',
        points: [{ timestamp: '2025-05-01T00:00:00Z', value: 15.2 }],
        prev_date: '2025-04-30',
        next_date: '2025-05-02',
        first_date: '2025-01-01',
        last_date: '2025-12-31',
      }
      const nullDateMock = stubFetchWith(makeJsonResponse(day))
      expect(await getForecastSeries(7, null, 'tok-s')).toEqual(day)
      expect(getCall(nullDateMock).url).toBe('/api/v1/forecast-tasks/7/series')

      const encodedDateMock = stubFetchWith(makeJsonResponse(day))
      await getForecastSeries(7, '2025-05-01&extra=1', 'tok-s')
      expect(getCall(encodedDateMock).url).toBe(
        '/api/v1/forecast-tasks/7/series?date=2025-05-01%26extra%3D1',
      )
    })

    it('getForecastModelCatalog encodes forecast_type query parameter', async () => {
      const catalog: ForecastModelCatalog = {
        engines: [{ id: 'ml', name: 'ML', description: 'Tabular models' }],
        models: [],
        auto: { candidates: ['lightgbm'] },
      }
      const validMock = stubFetchWith(makeJsonResponse(catalog))
      expect(await getForecastModelCatalog('pv_generation', 'tok-cat')).toEqual(catalog)
      expect(getCall(validMock).url).toBe(
        '/api/v1/forecast-tasks/model-catalog?forecast_type=pv_generation',
      )

      const encodedMock = stubFetchWith(makeJsonResponse(catalog))
      const unsafeType = 'pv_generation&admin=1#frag' as ForecastType
      await getForecastModelCatalog(unsafeType, 'tok-cat')
      expect(getCall(encodedMock).url).toBe(
        '/api/v1/forecast-tasks/model-catalog?forecast_type=pv_generation%26admin%3D1%23frag',
      )
    })

    it('listForecastTaskRuns GETs /api/v1/forecast-tasks/:id/runs', async () => {
      const runs: ForecastTaskRun[] = [
        {
          experiment_id: 201,
          name: 'LightGBM baseline',
          status: 'COMPLETED',
          progress_pct: 100,
          created_at: '2026-01-01T00:00:00Z',
          completed_at: '2026-01-01T00:02:00Z',
          duration_sec: 120,
          error_message: null,
          model_id: 'lightgbm',
          model_label: 'LightGBM',
          chosen_model_id: 'lightgbm',
          fallback_reason: null,
          primary_metric: 'mae',
          metrics: { mae: 4.1, rmse: 5.9 },
        },
      ]
      const mockFetch = stubFetchWith(makeJsonResponse(runs))

      const res = await listForecastTaskRuns(7, 'tok-runs')

      expect(res).toEqual(runs)
      const { url, headers } = getCall(mockFetch)
      expect(url).toBe('/api/v1/forecast-tasks/7/runs')
      expect(headers.Authorization).toBe('Bearer tok-runs')
    })

    it('propagates ApiError on HTTP failure responses', async () => {
      stubFetchWith(makeJsonResponse({ detail: 'Forecast task not found' }, 404, 'Not Found'))

      await expect(getForecastTask(999, 'tok-err')).rejects.toSatisfy((err: unknown) => {
        expect(err).toBeInstanceOf(ApiError)
        const apiErr = err as ApiError
        expect(apiErr.status).toBe(404)
        expect(apiErr.message).toBe('Forecast task not found')
        return true
      })
    })
  })
})
