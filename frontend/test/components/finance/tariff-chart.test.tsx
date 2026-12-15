import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useSession } from 'next-auth/react'

import { TariffChart } from '@/components/finance/tariff-chart'
import { getTariffPreview } from '@/lib/api/tariff-preview'

vi.mock('next-auth/react', () => ({
  useSession: vi.fn(),
}))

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
  const fetchSpy = vi.fn((_input: RequestInfo | URL, _init?: RequestInit) => tariff())
  vi.stubGlobal('fetch', fetchSpy)
  return fetchSpy
}

const chartOption = () => JSON.parse(screen.getByTestId('echarts').dataset.option ?? '{}')

beforeEach(() => {
  vi.mocked(useSession).mockReturnValue({
    data: {
      user: {
        id: '1',
        email: 'demo@digires.eu',
        name: 'Demo User',
        role: 'researcher',
        accessToken: 'session-jwt',
      },
      expires: '2099-01-01T00:00:00.000Z',
    },
    status: 'authenticated',
    update: vi.fn(),
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('TariffChart', () => {
  it('shows a loading state while the preview request is open', () => {
    mockFetch(() => Promise.withResolvers<never>().promise)
    render(<TariffChart country="NL" />)
    expect(screen.getByRole('status', { name: /loading chart/i })).toBeInTheDocument()
  })

  it('waits while NextAuth session is loading without calling fetch', () => {
    vi.mocked(useSession).mockReturnValue({
      data: null,
      status: 'loading',
      update: vi.fn(),
    })
    const fetchSpy = mockFetch(() => Promise.resolve({ ok: true, json: () => Promise.resolve(preview) }))
    render(<TariffChart country="NL" />)
    expect(screen.getByRole('status', { name: /loading chart/i })).toBeInTheDocument()
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  it('shows the failure reason when the tariff lookup fails', async () => {
    mockFetch(() => Promise.resolve(Response.json({ detail: 'No tariff for this country.' }, { status: 404 })))
    render(<TariffChart country="SE" />)
    expect(await screen.findByRole('alert')).toHaveTextContent('No tariff for this country.')
  })

  it('switches from the hourly curve to mean price per time-of-use band and never fetches /api/auth/session', async () => {
    const fetchSpy = mockFetch(() => Promise.resolve({ ok: true, json: () => Promise.resolve(preview) }))
    render(<TariffChart country="NL" />)

    await screen.findByTestId('echarts')
    // Hourly: a stepped import line; each price holds until the next hour's.
    const importLine = chartOption().series.find((s: { id?: string }) => s.id === 'import')
    const prices = (importLine.data as Array<[number, number]>).map(([, y]) => y).filter((y, i, all) => y !== all[i - 1])
    expect(prices).toEqual([0.1, 0.3, 0.2])

    // Must use useSession() token via getTariffPreview and never call /api/auth/session directly.
    const calledUrls = fetchSpy.mock.calls.map((call) => String(call[0]))
    expect(calledUrls.some((url) => url.includes('/api/auth/session'))).toBe(false)
    expect(calledUrls).toHaveLength(1)
    expect(calledUrls[0]).toContain('/tariffs/NL/preview')
    const init = fetchSpy.mock.calls[0]?.[1] as { headers?: Record<string, string> } | undefined
    expect(init?.headers?.Authorization).toBe('Bearer session-jwt')

    await userEvent.click(screen.getByRole('radio', { name: 'Bands' }))
    expect(chartOption().xAxis.data).toEqual(['Off-peak', 'Shoulder', 'Peak'])
    expect(chartOption().series[0].data).toEqual([0.1, 0.2, 0.3])
  })
})

describe('getTariffPreview', () => {
  it('encodes the country code and forwards the bearer token via apiFetch', async () => {
    const fetchSpy = mockFetch(() => Promise.resolve({ ok: true, json: () => Promise.resolve(preview) }))
    const result = await getTariffPreview('NL/BE', 'abc-token')
    expect(result).toEqual(preview)
    expect(fetchSpy).toHaveBeenCalledTimes(1)
    expect(String(fetchSpy.mock.calls[0]?.[0])).toContain('/tariffs/NL%2FBE/preview')
    const init = fetchSpy.mock.calls[0]?.[1] as { headers?: Record<string, string> } | undefined
    expect(init?.headers?.Authorization).toBe('Bearer abc-token')
  })
})
