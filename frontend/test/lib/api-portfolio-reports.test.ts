import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  downloadReportFile,
  generateReportHtml,
  generateReportJson,
  getPortfolioSummary,
} from '@/lib/api'

function makeOkJsonResponse(body: unknown, status = 200): Response {
  return {
    ok: true,
    status,
    statusText: 'OK',
    json: () => Promise.resolve(body),
  } as unknown as Response
}

function makeOkBlobResponse(content: string, contentType: string): Response {
  const blob = new Blob([content], { type: contentType })
  return {
    ok: true,
    status: 200,
    statusText: 'OK',
    blob: () => Promise.resolve(blob),
  } as unknown as Response
}

describe('portfolio & reports API helpers', () => {
  afterEach(() => vi.restoreAllMocks())

  it('GETs user-wide portfolio summary without workspace_id query param', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkJsonResponse({
        workspace_id: null,
        workspace_name: 'All My Environments',
        environment_count: 2,
        total_buildings: 4,
        total_assets: 6,
        total_pv_kwp: 180,
        total_bess_kwh: 320,
        fleet_total_cost_eur: 1400,
        fleet_cost_savings_eur: 350,
        avg_self_sufficiency_pct: 58.5,
        fleet_co2_kg: 1900,
        environments: [],
        scorecard: null,
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const summary = await getPortfolioSummary('jwt-token')

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toMatch(/\/portfolio\/summary$/)
    expect((options.headers as Record<string, string>)['Authorization']).toBe(
      'Bearer jwt-token',
    )
    expect(summary.environment_count).toBe(2)
  })

  it('GETs workspace-scoped portfolio summary when workspaceId is provided', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkJsonResponse({
        workspace_id: 7,
        workspace_name: 'TU/e Lab',
        environment_count: 1,
        total_buildings: 2,
        total_assets: 3,
        total_pv_kwp: 100,
        total_bess_kwh: 200,
        fleet_total_cost_eur: 950,
        fleet_cost_savings_eur: 200,
        avg_self_sufficiency_pct: 61,
        fleet_co2_kg: 1100,
        environments: [],
        scorecard: null,
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const summary = await getPortfolioSummary('jwt-token', 7)

    const [url] = mockFetch.mock.calls[0] as [string]
    expect(url).toContain('/portfolio/summary?workspace_id=7')
    expect(summary.workspace_id).toBe(7)
  })

  it('POSTs structured JSON report generation with role preset and simulation overrides', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkJsonResponse({
        report_id: 'rep-123',
        generated_at: '2026-12-13T00:00:00Z',
        report_scope: 'environment',
        role_preset: 'research',
        title: 'Campus — Energy Study Report',
        subtitle: 'NL · LEC',
        executive_summary: ['Saved 200 EUR'],
        metadata: {},
        kpi_comparison: [],
        assets_fleet: [],
        portfolio_environments: [],
        dispatch_summary: null,
        dispatch_sample: [],
        provenance: {},
        scorecard: null,
      }),
    )
    vi.stubGlobal('fetch', mockFetch)

    const report = await generateReportJson('jwt-token', {
      report_scope: 'environment',
      role_preset: 'research',
      environment_id: 12,
      baseline_simulation_id: 3,
      candidate_simulation_id: 9,
    })

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/reports/generate')
    expect(options.method).toBe('POST')
    expect(JSON.parse(options.body as string)).toEqual({
      report_scope: 'environment',
      role_preset: 'research',
      environment_id: 12,
      baseline_simulation_id: 3,
      candidate_simulation_id: 9,
      format: 'json',
    })
    expect(report.report_id).toBe('rep-123')
  })

  it('downloads native XLSX report blob with deterministic filename', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkBlobResponse(
        'PK\x03\x04fake-xlsx',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      ),
    )
    vi.stubGlobal('fetch', mockFetch)

    const { blob, filename } = await downloadReportFile('jwt-token', {
      report_scope: 'portfolio',
      role_preset: 'business',
      format: 'xlsx',
      workspace_id: 4,
    })

    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/reports/generate')
    expect(options.method).toBe('POST')
    expect((options.headers as Record<string, string>)['Authorization']).toBe(
      'Bearer jwt-token',
    )
    expect((options.headers as Record<string, string>)['Content-Type']).toBe(
      'application/json',
    )
    expect(filename).toBe('digires-portfolio-ws-4-business.xlsx')
    expect(blob.size).toBeGreaterThan(0)
  })

  it('generates printable HTML report text via blob helper', async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      makeOkBlobResponse('<!DOCTYPE html><html><body>OK</body></html>', 'text/html'),
    )
    vi.stubGlobal('fetch', mockFetch)

    const html = await generateReportHtml('jwt-token', {
      report_scope: 'environment',
      role_preset: 'business',
      environment_id: 5,
    })

    expect(html).toContain('<!DOCTYPE html>')
  })
})
