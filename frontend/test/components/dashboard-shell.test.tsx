import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { DashboardShell } from '@/components/layout/dashboard-shell'

let mockPathname = '/dashboard'

vi.mock('next/navigation', () => ({
  usePathname: () => mockPathname,
  useSearchParams: () => new URLSearchParams(),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: null, status: 'unauthenticated' }),
}))

vi.mock('@/components/layout/topbar', () => ({
  TopBar: () => <header data-testid="mock-topbar">Topbar</header>,
}))

function renderShell(pathname: string) {
  mockPathname = pathname
  render(
    <DashboardShell userName="Maya Chen" userEmail="maya@example.com">
      <h1>Page content</h1>
    </DashboardShell>,
  )
}

describe('DashboardShell', () => {
  it('puts the page inside the labelled main landmark, under the top bar', () => {
    renderShell('/dashboard')

    const main = screen.getByRole('main', { name: 'Dashboard content' })
    expect(main).toContainElement(screen.getByRole('heading', { name: 'Page content' }))
    expect(main).not.toContainElement(screen.getByTestId('mock-topbar'))
  })

  it('shows the breadcrumb for a nested page', () => {
    renderShell('/forecasting/new')

    const trail = screen.getByRole('navigation', { name: 'Breadcrumb' })
    expect(trail).toHaveTextContent('Forecasting')
    expect(trail).toHaveTextContent('New forecast')
  })

  it('shows no breadcrumb on a top-level page', () => {
    renderShell('/dashboard')

    expect(screen.queryByRole('navigation', { name: 'Breadcrumb' })).not.toBeInTheDocument()
  })

  it('gives the environment editor the bare page, without top bar or breadcrumb', () => {
    renderShell('/environments/12')

    expect(screen.getByRole('heading', { name: 'Page content' })).toBeInTheDocument()
    expect(screen.queryByTestId('mock-topbar')).not.toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Breadcrumb' })).not.toBeInTheDocument()
  })

  it('keeps the top bar on the pages inside an environment', () => {
    renderShell('/environments/12/visualization')

    expect(screen.getByTestId('mock-topbar')).toBeInTheDocument()
  })
})
