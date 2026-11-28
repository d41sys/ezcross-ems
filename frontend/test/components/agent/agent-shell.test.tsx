import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { DashboardShell } from '@/components/layout/dashboard-shell'

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } } }),
}))

vi.mock('next/navigation', () => ({
  usePathname: () => '/dashboard',
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))

vi.mock('@/components/providers/theme-provider', () => ({
  useTheme: () => ({ resolvedTheme: 'light', setTheme: vi.fn() }),
}))

vi.mock('@/components/workspace/workspace-switcher', () => ({
  WorkspaceSwitcher: () => <div data-testid="workspace-switcher" />,
}))

vi.mock('@/components/command-palette', () => ({
  useCommandPalette: () => ({ openCommandPalette: vi.fn() }),
}))

vi.mock('@/components/notifications/notification-bell', () => ({
  NotificationBell: () => <div data-testid="notification-bell" />,
}))

describe('agent shell', () => {
  it('renders the Open AI agent button', () => {
    render(
      <DashboardShell userName="Test" userEmail="test@test.com">
        <div>content</div>
      </DashboardShell>,
    )
    expect(screen.getByRole('button', { name: /open ai agent/i })).toBeInTheDocument()
  })

  it('drawer is closed by default', () => {
    render(
      <DashboardShell userName="Test" userEmail="test@test.com">
        <div>content</div>
      </DashboardShell>,
    )
    expect(screen.queryByRole('dialog', { name: /ai agent/i })).not.toBeInTheDocument()
  })

  it('opens the drawer when agent button is clicked', async () => {
    const user = userEvent.setup()
    render(
      <DashboardShell userName="Test" userEmail="test@test.com">
        <div>content</div>
      </DashboardShell>,
    )

    await user.click(screen.getByRole('button', { name: /open ai agent/i }))
    expect(screen.getByRole('dialog', { name: /ai agent/i })).toBeInTheDocument()
  })

  it('closes the drawer with Escape key', async () => {
    const user = userEvent.setup()
    render(
      <DashboardShell userName="Test" userEmail="test@test.com">
        <div>content</div>
      </DashboardShell>,
    )

    await user.click(screen.getByRole('button', { name: /open ai agent/i }))
    expect(screen.getByRole('dialog', { name: /ai agent/i })).toBeInTheDocument()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog', { name: /ai agent/i })).not.toBeInTheDocument()
  })
})
