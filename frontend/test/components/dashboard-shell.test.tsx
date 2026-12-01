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
    renderShell('/environments/12/visualization')

    const main = screen.getByRole('main', { name: 'Dashboard content' })
    expect(main).toContainElement(screen.getByRole('heading', { name: 'Page content' }))
    expect(main).not.toContainElement(screen.getByTestId('mock-topbar'))
    // The page row sits under the header, above the panes, and no left panel stands beside the page.
    expect(screen.getByTestId('environment-nav')).not.toContainElement(main)
    expect(screen.getByTestId('environment-pane')).not.toContainElement(screen.getByTestId('environment-nav'))
  })

  it('gives Home the pane without environment navigation', () => {
    renderShell('/dashboard')

    expect(screen.getByRole('main', { name: 'Dashboard content' })).toBeInTheDocument()
    expect(screen.queryByTestId('environment-nav')).not.toBeInTheDocument()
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

  it('keeps the top bar and navigation around the environment editor, without a breadcrumb', () => {
    renderShell('/environments/12')

    expect(screen.getByRole('heading', { name: 'Page content' })).toBeInTheDocument()
    expect(screen.getByTestId('mock-topbar')).toBeInTheDocument()
    expect(screen.getByTestId('environment-nav')).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Breadcrumb' })).not.toBeInTheDocument()
  })

  it('keeps the top bar on the pages inside an environment', () => {
    renderShell('/environments/12/visualization')

    expect(screen.getByTestId('mock-topbar')).toBeInTheDocument()
  })
})
