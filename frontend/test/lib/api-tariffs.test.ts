import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiFetchMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/core', () => ({
  apiFetch: apiFetchMock,
  apiFetchBlob: vi.fn(),
}))

import {
  compareTariffBill,
  createTariff,
  deleteTariff,
  evaluateTariffBill,
  getTariff,
  getTariffs,
  importTariffCsv,
  importTariffCsvFile,
  updateTariff,
} from '@/lib/api/tariffs'

describe('tariffs API client', () => {
  beforeEach(() => {
    apiFetchMock.mockReset()
  })

  it('lists tariffs with optional workspace_id query parameter', async () => {
    apiFetchMock.mockResolvedValue([])

    await getTariffs('tok-1')
    expect(apiFetchMock).toHaveBeenCalledWith('/tariffs', { token: 'tok-1' })

    await getTariffs('tok-1', 42)
    expect(apiFetchMock).toHaveBeenCalledWith('/tariffs?workspace_id=42', { token: 'tok-1' })
  })

  it('supports CRUD endpoints for tariff profiles', async () => {
    const sample = {
      id: 7,
      user_id: 1,
      workspace_id: null,
      name: 'BE VREG 2026',
      country: 'BE',
      tariff_type: 'be_vreg',
      currency: 'EUR',
      demand_charge_eur_per_kw: 41.0,
      fixed_monthly_eur: 15.0,
      feed_in_eur_per_kwh: 0.05,
      config_json: { min_billing_peak_kw: 2.5 },
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
    }
    apiFetchMock.mockResolvedValue(sample)

    const created = await createTariff(
      {
        name: 'BE VREG 2026',
        country: 'BE',
        tariff_type: 'be_vreg',
        demand_charge_eur_per_kw: 41.0,
      },
      'tok-1',
    )
    expect(created.id).toBe(7)
    expect(apiFetchMock).toHaveBeenCalledWith(
      '/tariffs',
      expect.objectContaining({ method: 'POST', token: 'tok-1' }),
    )

    await getTariff(7, 'tok-1')
    expect(apiFetchMock).toHaveBeenCalledWith('/tariffs/7', { token: 'tok-1' })

    await updateTariff(7, { name: 'BE VREG Updated' }, 'tok-1')
    expect(apiFetchMock).toHaveBeenCalledWith(
      '/tariffs/7',
      expect.objectContaining({ method: 'PATCH', token: 'tok-1' }),
    )

    apiFetchMock.mockResolvedValueOnce(null)
    await deleteTariff(7, 'tok-1')
    expect(apiFetchMock).toHaveBeenCalledWith('/tariffs/7', { method: 'DELETE', token: 'tok-1' })
  })

  it('imports CSV price strips via JSON or multipart FormData', async () => {
    apiFetchMock.mockResolvedValue({
      tariff: { id: 9, tariff_type: 'dynamic_strip' },
      row_count: 24,
      min_price_eur_per_kwh: 0.07,
      max_price_eur_per_kwh: 0.41,
      mean_price_eur_per_kwh: 0.19,
      price_unit_detected: 'eur_per_kwh',
      has_export_prices: false,
    })

    const res = await importTariffCsv(
      {
        name: 'EPEX NL',
        country: 'NL',
        csv_content: 'timestamp,import_price_eur_kwh\n00:00,0.12\n',
        demand_charge_eur_per_kw: 5.0,
      },
      'tok-1',
    )
    expect(res.row_count).toBe(24)
    expect(apiFetchMock).toHaveBeenCalledWith(
      '/tariffs/import-csv',
      expect.objectContaining({ method: 'POST', token: 'tok-1' }),
    )

    const file = new File(['timestamp,price_eur_mwh\n00:00,120\n'], 'spot.csv', {
      type: 'text/csv',
    })
    await importTariffCsvFile(
      file,
      { name: 'NordPool SE3', country: 'SE', demand_charge_eur_per_kw: 7.0 },
      'tok-1',
    )
    const lastCall = apiFetchMock.mock.calls.at(-1)
    expect(lastCall?.[0]).toBe('/tariffs/import-csv')
    expect(lastCall?.[1]?.body).toBeInstanceOf(FormData)
  })

  it('evaluates and compares tariff bills', async () => {
    apiFetchMock.mockResolvedValueOnce({
      tariff_id: 7,
      total_bill_eur: 45.2,
      reconciled: true,
    })
    const evalRes = await evaluateTariffBill(7, { import_kw: [3, 12, 4], dt_hours: 1 }, 'tok-1')
    expect(evalRes.total_bill_eur).toBe(45.2)
    expect(apiFetchMock).toHaveBeenCalledWith(
      '/tariffs/7/evaluate',
      expect.objectContaining({ method: 'POST', token: 'tok-1' }),
    )

    apiFetchMock.mockResolvedValueOnce({
      tariff_id: 7,
      total_savings_eur: 14.8,
      total_savings_pct: 22.4,
      reconciled: true,
    })
    const cmpRes = await compareTariffBill(
      7,
      { baseline_import_kw: [3, 15, 4], controlled_import_kw: [5, 8, 5], dt_hours: 1 },
      'tok-1',
    )
    expect(cmpRes.total_savings_eur).toBe(14.8)
    expect(apiFetchMock).toHaveBeenCalledWith(
      '/tariffs/7/compare',
      expect.objectContaining({ method: 'POST', token: 'tok-1' }),
    )
  })
})
