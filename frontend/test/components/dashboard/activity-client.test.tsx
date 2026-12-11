import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ActivityClient } from '@/components/dashboard/activity-client'
import { getEnvironments } from '@/lib/api'
import type * as ApiModule from '@/lib/api'
import { getActivity, type ActivityItem } from '@/lib/api/activity'

const replace = vi.fn()
let search = ''

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace }),
  usePathname: () => '/dashboard/activity',
  useSearchParams: () => new URLSearchParams(search),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { name: 'Alex Doe', accessToken: 'token' } }, status: 'authenticated' }),
}))

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiModule>()),
  getEnvironments: vi.fn(),
}))

vi.mock('@/lib/api/activity', () => ({
  getActivity: vi.fn(),
}))

function entry(overrides: Partial<ActivityItem> & Pick<ActivityItem, 'objectId' | 'objectName' | 'occurredAt'>): ActivityItem {
  return {
    id: `experiment:${overrides.objectId}:ran`,
    category: 'forecast',
    action: 'ran',
    objectType: 'experiment',
    status: 'completed',
    detail: 'lightgbm',
    environmentId: 9,
    environmentName: 'Rotterdam LEC',
    forecastTaskId: 11,
    scheduleId: null,
    actorName: 'Alex Doe',
    ...overrides,
  }
}

describe('ActivityClient', () => {
  beforeEach(() => {
    replace.mockReset()
    search = ''
    vi.mocked(getEnvironments).mockResolvedValue([
      {
        id: 9,
        name: 'Rotterdam LEC',
        description: null,
        environment_type: 'LEC',
        status: 'DRAFT',
        country: 'NL',
        latitude: null,
        longitude: null,
        metadata: null,
        created_at: '2026-04-22T10:00:00.000Z',
        updated_at: '2026-04-22T10:00:00.000Z',
      },
    ])
  })

  it('queries the log from the URL filters and groups entries by day', async () => {
    search = 'category=forecast&environment=9&q=load&page=2'
    vi.mocked(getActivity).mockResolvedValue({
      items: [
        entry({ objectId: 4, objectName: 'Load forecast', occurredAt: '2026-05-12T15:10:00' }),
        entry({ objectId: 3, objectName: 'Load backtest', occurredAt: '2026-05-12T09:00:00' }),
        entry({ objectId: 2, objectName: 'Load baseline', occurredAt: '2026-05-10T09:00:00', forecastTaskId: null }),
      ],
      total: 28,
      hasMore: false,
    })
    render(<ActivityClient />)

    const day = within(await screen.findByRole('region', { name: '12 May 2026' }))
    expect(getActivity).toHaveBeenCalledWith('token', {
      categories: ['forecast'],
      environmentIds: [9],
      search: 'load',
      skip: 25,
      limit: 25,
    })
    expect(day.getByRole('link', { name: 'Load forecast' })).toHaveAttribute('href', '/forecasting/11/result/4')
    expect(day.getByText('Load backtest')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Page 2' })).toHaveAttribute('aria-current', 'page')
    expect(within(screen.getByRole('region', { name: '10 May 2026' })).getByText('Load baseline')).toBeInTheDocument()

    fireEvent.click(await screen.findByRole('button', { name: 'Remove filter Forecasts' }))
    expect(replace).toHaveBeenLastCalledWith('/dashboard/activity?environment=9&q=load', { scroll: false })
  })

  it('keeps a filter removed while a typed search is still debouncing', async () => {
    search = 'category=forecast&environment=9'
    vi.mocked(getActivity).mockResolvedValue({ items: [], total: 0, hasMore: false })
    const { rerender } = render(<ActivityClient />)

    fireEvent.change(await screen.findByRole('searchbox'), { target: { value: 'load' } })
    fireEvent.click(await screen.findByRole('button', { name: 'Remove filter Forecasts' }))
    expect(replace).toHaveBeenLastCalledWith('/dashboard/activity?environment=9', { scroll: false })
    search = 'environment=9'
    rerender(<ActivityClient />)

    // The search lands on the URL as it is when the debounce fires, not as it was when typing began.
    await waitFor(() => expect(replace).toHaveBeenCalledTimes(2))
    expect(replace).toHaveBeenLastCalledWith('/dashboard/activity?environment=9&q=load', { scroll: false })
  })

  it('offers a reset when filters match nothing', async () => {
    search = 'category=dataset'
    vi.mocked(getActivity).mockResolvedValue({ items: [], total: 0, hasMore: false })
    render(<ActivityClient />)

    expect(await screen.findByText('No matching activity')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /reset filters/i }))
    expect(replace).toHaveBeenLastCalledWith('/dashboard/activity', { scroll: false })
  })
})
