import { fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'

import {
  DashboardLoadingShell,
  DashboardPageShell,
  DashboardShell,
  MarketingShell,
  PageSection,
  RouteError,
} from '@/components/layout'

vi.mock('next-auth/react', () => ({
  signOut: vi.fn(),
  useSession: () => ({ data: null, status: 'unauthenticated' }),
}))

vi.mock('next/navigation', () => ({
  usePathname: () => '/dashboard',
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))

vi.mock('@/components/workspace/workspace-switcher', () => ({
  WorkspaceSwitcher: () => <div data-testid="workspace-switcher" />,
}))

vi.mock('@/components/notifications/notification-bell', () => ({
  NotificationBell: () => <button type="button" aria-label="Notifications, none unread" />,
}))

function ProviderHarness({ children }: { children: ReactNode }) {
  return <div>{children}</div>
}

describe('layout shell primitives', () => {
  it('renders dashboard shell chrome once around page content', () => {
    render(
      <ProviderHarness>
        <DashboardShell userName="Ada Lovelace" userEmail="ada@example.com">
          <div>Dashboard content</div>
        </DashboardShell>
      </ProviderHarness>,
    )

    expect(screen.getByTestId('dashboard-product-shell')).toBeInTheDocument()
    expect(screen.getByTestId('dashboard-content-frame')).toBeInTheDocument()
    expect(screen.getByRole('main')).toHaveTextContent('Dashboard content')
    expect(screen.getByTestId('workspace-switcher')).toBeInTheDocument()
  })

  it('renders page, marketing, and loading shells with stable dimensions', () => {
    render(
      <>
        <MarketingShell>Marketing content</MarketingShell>
        <DashboardPageShell header={<h1>Projects</h1>}>Project content</DashboardPageShell>
        <DashboardLoadingShell label="Loading projects" />
        <PageSection>Section content</PageSection>
      </>,
    )

    expect(screen.getByTestId('marketing-shell')).toHaveTextContent('Marketing content')
    // The loading shell is built on the same page shell, so there are two; the first is the page itself.
    expect(screen.getAllByTestId('dashboard-page-shell')[0]).toHaveTextContent('Project content')
    expect(screen.getByRole('status', { name: 'Loading projects' })).toBeInTheDocument()
    expect(screen.getByText('Section content')).toBeInTheDocument()
  })

  it('surfaces route errors and lets the user retry', () => {
    const reset = vi.fn()

    render(<RouteError error={new Error('Chart failed')} reset={reset} label="Visualization" />)
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    expect(screen.getByRole('alert')).toHaveTextContent('Visualization failed to load')
    expect(reset).toHaveBeenCalledTimes(1)
  })
})
