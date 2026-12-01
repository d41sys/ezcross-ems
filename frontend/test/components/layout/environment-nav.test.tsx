import { render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { EnvironmentNav } from '@/components/layout/environment-nav'
import { useEnvironmentTabsStore } from '@/stores/environment-tabs-store'

let mockPathname = '/dashboard'

vi.mock('next/navigation', () => ({
  usePathname: () => mockPathname,
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { id: '1' } } }),
}))

function renderNav(pathname: string) {
  mockPathname = pathname
  render(<EnvironmentNav />)
}

describe('EnvironmentNav', () => {
  beforeEach(() => {
    useEnvironmentTabsStore.setState({ owner: '1', tabs: [], active: null, homePath: '/dashboard', agentOpen: false })
  })

  it('shows the pages of the environment in view and marks the current one', () => {
    renderNav('/environments/12/visualization')

    const nav = screen.getByRole('navigation', { name: 'Environment navigation' })
    expect(within(nav).getByRole('link', { name: 'Monitoring' })).toHaveAttribute('aria-current', 'page')
    expect(within(nav).getByRole('link', { name: 'Energy system' })).not.toHaveAttribute('aria-current')
    expect(within(nav).getByRole('link', { name: 'Logs' })).toHaveAttribute('href', '/environments/12/simulations')
  })

  it('keeps the environment navigation on a forecasting page opened from its tab', () => {
    useEnvironmentTabsStore.setState({ tabs: [{ id: 12, name: 'LEC Template', path: '/environments/12' }], active: 12 })
    renderNav('/forecasting/151')

    const nav = screen.getByRole('navigation', { name: 'Environment navigation' })
    expect(within(nav).getByRole('link', { name: 'Forecasting' })).toHaveAttribute('aria-current', 'page')
    expect(within(nav).getByRole('link', { name: 'Energy system' })).toHaveAttribute('href', '/environments/12')
    expect(within(nav).getByRole('link', { name: 'Optimization' })).toHaveAttribute('href', '/optimization')
  })

  it('shows no environment navigation at Home, and when the remembered tab was closed', () => {
    useEnvironmentTabsStore.setState({ tabs: [], active: 12 })
    renderNav('/optimization/7')

    expect(screen.queryByRole('navigation', { name: 'Environment navigation' })).not.toBeInTheDocument()
  })

  it('opens the documents tab from the end of the row', () => {
    renderNav('/environments/12')

    expect(screen.getByRole('link', { name: 'Open docs' })).toHaveAttribute('href', '/dashboard/library/documents')
  })
})
