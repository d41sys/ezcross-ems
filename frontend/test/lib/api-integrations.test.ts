import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  createPersonalAccessToken,
  createWebhook,
  deleteWebhook,
  listPersonalAccessTokens,
  listWebhookDeliveries,
  listWebhooks,
  revokePersonalAccessToken,
  testWebhook,
  updateWebhook,
} from '@/lib/api'

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

describe('integrations API helpers', () => {
  afterEach(() => vi.restoreAllMocks())

  it('lists personal access tokens with Bearer auth', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse([]))
    vi.stubGlobal('fetch', mockFetch)

    await listPersonalAccessTokens('jwt-token')

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/integrations/tokens')
    expect((options.headers as Record<string, string>)['Authorization']).toBe(
      'Bearer jwt-token',
    )
  })

  it('creates and revokes a personal access token', async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        makeOkResponse(
          {
            id: 4,
            name: 'CI',
            token_prefix: 'ezc_pat_1234',
            scopes: ['read', 'write'],
            expires_at: null,
            last_used_at: null,
            revoked_at: null,
            created_at: '2026-12-13T00:00:00Z',
            token: 'ezc_pat_1234567890abcdef',
          },
          201,
        ),
      )
      .mockResolvedValueOnce({ ok: true, status: 204 } as Response)
    vi.stubGlobal('fetch', mockFetch)

    const created = await createPersonalAccessToken('jwt-token', {
      name: 'CI',
      scopes: ['read', 'write'],
      expires_in_days: 30,
    })
    expect(created.token).toBe('ezc_pat_1234567890abcdef')

    const [createUrl, createOpts] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(createUrl).toContain('/integrations/tokens')
    expect(createOpts.method).toBe('POST')
    expect(JSON.parse(createOpts.body as string)).toEqual({
      name: 'CI',
      scopes: ['read', 'write'],
      expires_in_days: 30,
    })

    await revokePersonalAccessToken('jwt-token', 4)
    const [revokeUrl, revokeOpts] = mockFetch.mock.calls[1] as [string, RequestInit]
    expect(revokeUrl).toContain('/integrations/tokens/4')
    expect(revokeOpts.method).toBe('DELETE')
  })

  it('rejects non-positive IDs for PAT and webhook endpoints', async () => {
    await expect(revokePersonalAccessToken('tok', 0)).rejects.toThrow(RangeError)
    await expect(deleteWebhook('tok', -3)).rejects.toThrow(RangeError)
    await expect(testWebhook('tok', 1.5)).rejects.toThrow(RangeError)
    await expect(listWebhookDeliveries('tok', 0)).rejects.toThrow(RangeError)
  })

  it('lists, creates, updates, tests, inspects deliveries, and deletes webhooks', async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(makeOkResponse([]))
      .mockResolvedValueOnce(
        makeOkResponse(
          {
            id: 9,
            workspace_id: 2,
            name: 'Slack Relay',
            target_url: 'https://hooks.example.com/events',
            signing_secret_preview: '••••abcd',
            signing_secret: 'secret-once-abcd',
            events: ['experiment.completed'],
            is_enabled: true,
            created_at: '2026-12-13T00:00:00Z',
            updated_at: '2026-12-13T00:00:00Z',
          },
          201,
        ),
      )
      .mockResolvedValueOnce(
        makeOkResponse({
          id: 9,
          workspace_id: 2,
          name: 'Slack Relay',
          target_url: 'https://hooks.example.com/events',
          signing_secret_preview: '••••abcd',
          events: ['experiment.completed'],
          is_enabled: false,
          created_at: '2026-12-13T00:00:00Z',
          updated_at: '2026-12-13T00:01:00Z',
        }),
      )
      .mockResolvedValueOnce(
        makeOkResponse({
          delivery: {
            id: 101,
            subscription_id: 9,
            event_type: 'webhook.test',
            payload_json: { event: 'webhook.test' },
            status_code: 200,
            delivered: true,
            error_message: null,
            attempt_count: 1,
            created_at: '2026-12-13T00:02:00Z',
          },
        }),
      )
      .mockResolvedValueOnce(makeOkResponse([]))
      .mockResolvedValueOnce({ ok: true, status: 204 } as Response)
    vi.stubGlobal('fetch', mockFetch)

    await listWebhooks('tok', 2)
    expect((mockFetch.mock.calls[0] as [string])[0]).toContain(
      '/integrations/webhooks?workspace_id=2',
    )

    const created = await createWebhook('tok', {
      name: 'Slack Relay',
      target_url: 'https://hooks.example.com/events',
      events: ['experiment.completed'],
      workspace_id: 2,
    })
    expect(created.signing_secret).toBe('secret-once-abcd')

    const updated = await updateWebhook('tok', 9, { is_enabled: false })
    expect(updated.is_enabled).toBe(false)
    expect((mockFetch.mock.calls[2] as [string, RequestInit])[1].method).toBe('PATCH')

    const ping = await testWebhook('tok', 9)
    expect(ping.delivery.delivered).toBe(true)
    expect((mockFetch.mock.calls[3] as [string])[0]).toContain(
      '/integrations/webhooks/9/test',
    )

    await listWebhookDeliveries('tok', 9, 250)
    expect((mockFetch.mock.calls[4] as [string])[0]).toContain(
      '/integrations/webhooks/9/deliveries?limit=100',
    )

    await deleteWebhook('tok', 9)
    expect((mockFetch.mock.calls[5] as [string, RequestInit])[1].method).toBe('DELETE')
  })
})
