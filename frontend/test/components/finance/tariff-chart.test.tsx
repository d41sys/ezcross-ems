import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { TariffChart } from '@/components/finance/tariff-chart'

// Canvas does not render in jsdom: expose the option so tests can read the series.
vi.mock('@/components/charts/echarts-base', () => ({
  EChartsBase: ({ option }: { option: unknown }) => (
    <div data-testid="echarts" data-option={JSON.stringify(option)} />
  ),
}))

const preview = {
  hours: [0, 1, 2, 3],
  import_prices: [0.1, 0.3, 0.3, 0.2],
  export_price: 0.05,
  peak_hours: [1, 2],
  shoulder_hours: [3],
  offpeak_hours: [0],
  currency: 'EUR',
  country: 'NL',
}

function mockFetch(tariff: () => Promise<unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) =>
      url.includes('/api/auth/session')
        ? Promise.resolve({ ok: true, json: () => Promise.resolve({ user: { accessToken: 't' } }) })
        : tariff(),
    ),
  )
}

const chartOption = () => JSON.parse(screen.getByTestId('echarts').dataset.option ?? '{}')

afterEach(() => vi.unstubAllGlobals())

describe('TariffChart', () => {
  it('shows a loading state while the preview request is open', () => {
    mockFetch(() => Promise.withResolvers<never>().promise)
    render(<TariffChart country="NL" />)
    expect(screen.getByRole('status', { name: /loading chart/i })).toBeInTheDocument()
  })

  it('shows the failure reason when the tariff lookup fails', async () => {
    mockFetch(() => Promise.resolve(Response.json({ detail: 'No tariff for this country.' }, { status: 404 })))
    render(<TariffChart country="SE" />)
    expect(await screen.findByRole('alert')).toHaveTextContent('No tariff for this country.')
  })

  it('switches from the hourly curve to mean price per time-of-use band', async () => {
    mockFetch(() => Promise.resolve({ ok: true, json: () => Promise.resolve(preview) }))
    render(<TariffChart country="NL" />)

    await screen.findByTestId('echarts')
    // Hourly: a stepped import line; each price holds until the next hour's.
    const importLine = chartOption().series.find((s: { id?: string }) => s.id === 'import')
    const prices = (importLine.data as Array<[number, number]>).map(([, y]) => y).filter((y, i, all) => y !== all[i - 1])
    expect(prices).toEqual([0.1, 0.3, 0.2])

    await userEvent.click(screen.getByRole('radio', { name: 'Bands' }))
    expect(chartOption().xAxis.data).toEqual(['Off-peak', 'Shoulder', 'Peak'])
    expect(chartOption().series[0].data).toEqual([0.1, 0.2, 0.3])
  })
})
