import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/core'
import {
  exportEnvironmentToNgsiLd,
  importNgsiLdEnvironment,
  pushEnvironmentToNgsiLdBroker,
  queryNgsiLdTemporal,
  validateNgsiLdBundle,
} from '@/lib/api/ngsi-ld'

function makeJsonResponse(body: unknown, status = 200, statusText = 'OK'): Response {
  return new Response(JSON.stringify(body), {
    status,
    statusText,
    headers: { 'Content-Type': 'application/json' },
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

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('lib/api/ngsi-ld', () => {
  it('exports an environment as an NGSI-LD JSON-LD bundle', async () => {
    const payload = {
      environment_id: 7,
      environment_name: 'TU/e Lab',
      entity_count: 3,
      entity_types: { EnergyCommunity: 1, Building: 1, PhotovoltaicDevice: 1 },
      bundle: {
        '@context': ['https://uri.etsi.org/ngsi-ld/v1/ngsi-ld-core-context-v1.8.jsonld'],
        entities: [{ id: 'urn:ngsi-ld:EnergyCommunity:7', type: 'EnergyCommunity' }],
      },
    }
    const mockFetch = stubFetchWith(makeJsonResponse(payload))

    const res = await exportEnvironmentToNgsiLd(7, 'jwt-token')
    expect(res).toEqual(payload)

    const { url, init, headers } = getCall(mockFetch)
    expect(url).toMatch(/\/api\/v1\/ngsi-ld\/environments\/7\/export$/)
    expect(init.cache).toBe('no-store')
    expect(headers.Authorization).toBe('Bearer jwt-token')
  })

  it('validates an NGSI-LD bundle', async () => {
    const responseBody = {
      valid: true,
      errors: [],
      warnings: [],
      entity_count: 1,
      entity_types: { EnergyCommunity: 1 },
    }
    const mockFetch = stubFetchWith(makeJsonResponse(responseBody))
    const bundle = { '@context': 'https://example.org/ctx.jsonld', entities: [] }

    const res = await validateNgsiLdBundle(bundle, 'jwt-token')
    expect(res).toEqual(responseBody)

    const { url, init } = getCall(mockFetch)
    expect(url).toMatch(/\/api\/v1\/ngsi-ld\/validate$/)
    expect(init.method).toBe('POST')
    expect(JSON.parse(String(init.body))).toEqual({ bundle })
  })

  it('imports an NGSI-LD bundle with optional workspace and name override', async () => {
    const responseBody = {
      environment_id: 19,
      name: 'Imported Campus',
      country: 'NL',
      buildings_created: 1,
      assets_created: 2,
      warnings: [],
    }
    const mockFetch = stubFetchWith(makeJsonResponse(responseBody, 201, 'Created'))
    const bundle = { '@context': 'https://example.org/ctx.jsonld', entities: [] }

    const res = await importNgsiLdEnvironment(
      { bundle, workspaceId: 4, nameOverride: 'Imported Campus' },
      'jwt-token',
    )
    expect(res).toEqual(responseBody)

    const { url, init } = getCall(mockFetch)
    expect(url).toMatch(/\/api\/v1\/ngsi-ld\/import$/)
    expect(init.method).toBe('POST')
    expect(JSON.parse(String(init.body))).toEqual({
      bundle,
      workspace_id: 4,
      name_override: 'Imported Campus',
    })
  })

  it('pushes an environment to a configured NGSI-LD Context Broker', async () => {
    const responseBody = {
      environment_id: 7,
      broker_url: 'https://broker.example.org',
      tenant: 'tue_lab',
      status_code: 201,
      upserted_count: 3,
      entity_ids: ['urn:ngsi-ld:EnergyCommunity:7'],
      errors: [],
    }
    const mockFetch = stubFetchWith(makeJsonResponse(responseBody))

    const res = await pushEnvironmentToNgsiLdBroker(
      7,
      { brokerUrl: 'https://broker.example.org', tenant: 'tue_lab' },
      'jwt-token',
    )
    expect(res).toEqual(responseBody)

    const { url, init } = getCall(mockFetch)
    expect(url).toMatch(/\/api\/v1\/ngsi-ld\/environments\/7\/push$/)
    expect(init.method).toBe('POST')
    expect(JSON.parse(String(init.body))).toEqual({
      broker_url: 'https://broker.example.org',
      tenant: 'tue_lab',
    })
  })

  it('queries NGSI-LD temporal telemetry and propagates ApiError on failure', async () => {
    const responseBody = {
      broker_url: 'https://broker.example.org',
      entity_id: 'urn:ngsi-ld:Building:001',
      attribute: 'activePower',
      tenant: 'tue',
      point_count: 2,
      start: '2026-04-01T00:00:00Z',
      end: '2026-04-01T01:00:00Z',
      points: [
        { timestamp: '2026-04-01T00:00:00Z', value: 12.5 },
        { timestamp: '2026-04-01T01:00:00Z', value: 14.0 },
      ],
    }
    const mockFetch = stubFetchWith(makeJsonResponse(responseBody))

    const res = await queryNgsiLdTemporal(
      {
        brokerUrl: 'https://broker.example.org',
        entityId: 'urn:ngsi-ld:Building:001',
        attribute: 'activePower',
        startDate: '2026-04-01T00:00:00Z',
        endDate: '2026-04-02T00:00:00Z',
        tenant: 'tue',
      },
      'jwt-token',
    )
    expect(res).toEqual(responseBody)

    const { url, init } = getCall(mockFetch)
    expect(url).toMatch(/\/api\/v1\/ngsi-ld\/temporal\/query$/)
    expect(JSON.parse(String(init.body))).toEqual({
      broker_url: 'https://broker.example.org',
      entity_id: 'urn:ngsi-ld:Building:001',
      attribute: 'activePower',
      start_date: '2026-04-01T00:00:00Z',
      end_date: '2026-04-02T00:00:00Z',
      tenant: 'tue',
    })

    stubFetchWith(makeJsonResponse({ detail: 'No NGSI-LD Context Broker URL is configured' }, 503, 'Service Unavailable'))
    await expect(
      queryNgsiLdTemporal({
        entityId: 'urn:ngsi-ld:Building:001',
        attribute: 'activePower',
        startDate: '2026-04-01T00:00:00Z',
        endDate: '2026-04-02T00:00:00Z',
      }),
    ).rejects.toBeInstanceOf(ApiError)
  })
})
