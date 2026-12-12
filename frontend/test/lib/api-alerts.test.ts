import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  checkDatasetQuality,
  createAlertRule,
  deleteAlertRule,
  evaluateAlerts,
  getAlertRules,
  getAlertSummary,
  getDatasetQuality,
  updateAlertRule,
} from '@/lib/api'

function makeOkResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

describe('alert rules and dataset quality API helpers', () => {
  afterEach(() => vi.restoreAllMocks())

  it('GETs alert rules with optional scope filters', async () => {
    const mockFetch = vi.fn().mockResolvedValue(makeOkResponse([]))
    vi.stubGlobal('fetch', mockFetch)

    await getAlertRules('tok', { workspaceId: 3, ruleType: 'data_quality_low' })

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/alerts/rules?workspace_id=3&rule_type=data_quality_low')
    expect((options.headers as Record<string, string>)['Authorization']).toBe('Bearer tok')
  })

  it('POSTs a new alert rule', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkResponse(
        {
          id: 1,
          user_id: 2,
          workspace_id: null,
          environment_id: null,
          name: 'Low Quality',
          rule_type: 'data_quality_low',
          metric: 'quality_score',
          operator: 'lt',
          threshold: 80,
          cooldown_minutes: 60,
          is_enabled: true,
          last_triggered_at: null,
          created_at: '2026-12-13T00:00:00Z',
          updated_at: '2026-12-13T00:00:00Z',
        },
        201,
      ),
    )
    vi.stubGlobal('fetch', mockFetch)

    const rule = await createAlertRule(
      {
        name: 'Low Quality',
        rule_type: 'data_quality_low',
        metric: 'quality_score',
        operator: 'lt',
        threshold: 80,
      },
      'tok',
    )

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/alerts/rules')
    expect(options.method).toBe('POST')
    expect(rule.id).toBe(1)
  })

  it('PATCHes and DELETEs an alert rule by id', async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(makeOkResponse({ id: 5, is_enabled: false }))
      .mockResolvedValueOnce({ ok: true, status: 204 } as Response)
    vi.stubGlobal('fetch', mockFetch)

    await updateAlertRule(5, { is_enabled: false }, 'tok')
    await deleteAlertRule(5, 'tok')

    const [patchUrl, patchOpts] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(patchUrl).toContain('/alerts/rules/5')
    expect(patchOpts.method).toBe('PATCH')
    expect(JSON.parse(patchOpts.body as string)).toEqual({ is_enabled: false })

    const [delUrl, delOpts] = mockFetch.mock.calls[1] as [string, RequestInit]
    expect(delUrl).toContain('/alerts/rules/5')
    expect(delOpts.method).toBe('DELETE')
  })

  it('rejects non-positive rule IDs before issuing requests', async () => {
    expect(() => updateAlertRule(0, { is_enabled: false }, 'tok')).toThrow(RangeError)
    await expect(deleteAlertRule(-1, 'tok')).rejects.toThrow(RangeError)
  })

  it('POSTs alert evaluation and GETs alert summary', async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        makeOkResponse({
          triggered_rule_ids: [1],
          skipped_cooldown_rule_ids: [],
          notifications_created: 1,
          notification_ids: [11],
        }),
      )
      .mockResolvedValueOnce(
        makeOkResponse({
          total_rules: 2,
          enabled_rules: 1,
          unread_alerts_count: 1,
          recent_triggered: [],
        }),
      )
    vi.stubGlobal('fetch', mockFetch)

    const evalRes = await evaluateAlerts(
      { rule_type: 'grid_limit_breach', metric: 'peak_import_kw', value: 150 },
      'tok',
    )
    const summary = await getAlertSummary('tok')

    expect(evalRes.notifications_created).toBe(1)
    expect(summary.total_rules).toBe(2)
  })

  it('GETs and POSTs dataset quality checks', async () => {
    const sampleReport = {
      dataset_id: 9,
      dataset_name: 'Meter CSV',
      checked_at: '2026-12-13T00:00:00Z',
      overall_score: 92.5,
      grade: 'excellent',
      total_rows: 48,
      columns_checked: 1,
      missing_pct: 0,
      gap_count: 0,
      spike_count: 0,
      stuck_run_count: 0,
      stuck_points: 0,
      out_of_bounds_count: 0,
      columns: [],
      issues: [],
      notifications_created: 0,
    }
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(makeOkResponse(sampleReport))
      .mockResolvedValueOnce(makeOkResponse({ ...sampleReport, notifications_created: 1 }))
    vi.stubGlobal('fetch', mockFetch)

    const fetched = await getDatasetQuality(9, 'tok')
    const checked = await checkDatasetQuality(9, 'tok', { notify: true })

    expect(fetched.overall_score).toBe(92.5)
    expect(checked.notifications_created).toBe(1)

    const [getUrl] = mockFetch.mock.calls[0] as [string]
    const [postUrl, postOpts] = mockFetch.mock.calls[1] as [string, RequestInit]
    expect(getUrl).toContain('/datasets/9/quality')
    expect(postUrl).toContain('/datasets/9/quality')
    expect(postOpts.method).toBe('POST')
  })
})
