import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { EnvironmentsClient } from '@/components/dashboard/environments-client'
import { getEnvironments, type Environment } from '@/lib/api'
import type * as ApiModule from '@/lib/api'

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } }, status: 'authenticated' }),
}))

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiModule>()),
  getEnvironments: vi.fn(),
}))

const environment = (id: number, name: string, environment_type: Environment['environment_type']): Environment => ({
  id,
  name,
  description: null,
  environment_type,
  status: 'PUBLISHED',
  country: 'NL',
  latitude: null,
  longitude: null,
  metadata: null,
  created_at: '2026-04-22T10:00:00.000Z',
  updated_at: '2026-04-22T10:00:00.000Z',
})

describe('EnvironmentsClient', () => {
  beforeEach(() => {
    vi.mocked(getEnvironments).mockResolvedValue([environment(7, 'Amsterdam District', 'BUILDING'), environment(9, 'Rotterdam LEC', 'LEC')])
  })

  it('filters environments by search text and type, and resets an empty result', async () => {
    render(<EnvironmentsClient />)

    const search = await screen.findByRole('searchbox', { name: 'Search environments' })
    fireEvent.change(search, { target: { value: 'rotterdam' } })
    expect(screen.queryByRole('link', { name: /amsterdam district environment/i })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: /rotterdam lec environment/i })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('radio', { name: 'Buildings' }))
    expect(screen.getByText('No matching environments')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /reset filters/i }))
    expect(screen.getByRole('link', { name: /amsterdam district environment/i })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /rotterdam lec environment/i })).toBeInTheDocument()
  })

  it('offers an inline New environment action in the empty state', async () => {
    vi.mocked(getEnvironments).mockResolvedValueOnce([])
    render(<EnvironmentsClient />)

    expect(await screen.findByText('No environments yet')).toBeInTheDocument()
    // One button in the header and one inline inside the empty state.
    expect(screen.getAllByRole('button', { name: /new environment/i }).length).toBeGreaterThanOrEqual(2)
  })

  it('offers a copy of each environment beside its link', async () => {
    render(<EnvironmentsClient />)

    fireEvent.click(await screen.findByRole('button', { name: 'Make a copy of Rotterdam LEC' }))
    expect(screen.getByRole('textbox', { name: /name of the copy/i })).toHaveValue('Copy of Rotterdam LEC')
  })
})
