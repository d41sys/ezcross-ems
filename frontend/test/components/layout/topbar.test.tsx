import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { signOut } from 'next-auth/react'

import { TopBar } from '@/components/layout/topbar'
import { TooltipProvider } from '@/components/ui'
import { useEnvironmentTabsStore } from '@/stores/environment-tabs-store'

let mockPathname = '/dashboard'
const openCommandPalette = vi.fn()

vi.mock('next/navigation', () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ push: vi.fn() }),
}))

vi.mock('next-auth/react', () => ({
  signOut: vi.fn(),
  useSession: () => ({ data: null, status: 'unauthenticated' }),
}))

vi.mock('@/components/providers/theme-provider', () => ({
  useTheme: () => ({ theme: 'light', resolvedTheme: 'light', setTheme: vi.fn() }),
}))

vi.mock('@/components/command-palette', () => ({
  useCommandPalette: () => ({ openCommandPalette }),
}))

vi.mock('@/components/notifications/notification-bell', () => ({
  NotificationBell: () => <button type="button">Notifications</button>,
}))

vi.mock('@/components/workspace/workspace-switcher', () => ({
  WorkspaceSwitcher: () => <div>Workspace</div>,
}))

function renderBar(pathname: string) {
  mockPathname = pathname
  render(
    <TooltipProvider>
      <TopBar userName="Maya Chen" userEmail="maya@example.com" />
    </TooltipProvider>,
  )
}

describe('TopBar', () => {
  beforeEach(() => {
    openCommandPalette.mockClear()
    useEnvironmentTabsStore.setState({ tabs: [], homePath: '/dashboard' })
  })

  it('marks the link of the current page, and only that one', () => {
    renderBar('/forecasting/12/result/34')

    const nav = screen.getByRole('navigation', { name: 'Main navigation' })
    expect(within(nav).getByRole('link', { name: 'Forecasting' })).toHaveAttribute('aria-current', 'page')
    expect(within(nav).getByRole('link', { name: 'Dashboard' })).not.toHaveAttribute('aria-current')
    expect(within(nav).getByRole('link', { name: 'Optimization' })).not.toHaveAttribute('aria-current')
  })

  it('does not mark Dashboard as current on a deeper path of its own', () => {
    renderBar('/dashboard/activity')

    const nav = screen.getByRole('navigation', { name: 'Main navigation' })
    expect(within(nav).getByRole('link', { name: 'Dashboard' })).not.toHaveAttribute('aria-current')
  })

  it('switches to the environment links inside an environment, with Home as the way out', () => {
    renderBar('/environments/12/visualization')

    const nav = screen.getByRole('navigation', { name: 'Environment navigation' })
    expect(within(nav).getByRole('link', { name: 'Visualization' })).toHaveAttribute('aria-current', 'page')
    expect(within(nav).getByRole('link', { name: 'Simulations' })).toHaveAttribute('href', '/environments/12/simulations')
    expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute('href', '/dashboard')
    expect(within(nav).queryByRole('link', { name: 'Forecasting' })).not.toBeInTheDocument()
  })

  it('opens the command palette from the search button', async () => {
    renderBar('/dashboard')

    await userEvent.click(screen.getByRole('button', { name: 'Search routes and actions' }))

    expect(openCommandPalette).toHaveBeenCalledTimes(1)
  })

  it('opens the account menu with identity and signs out', async () => {
    renderBar('/dashboard')
    const user = userEvent.setup()

    await user.click(screen.getByRole('button', { name: 'User menu' }))
    const menu = await screen.findByRole('menu')

    expect(within(menu).getByText('maya@example.com')).toBeInTheDocument()
    expect(within(menu).getByRole('radiogroup', { name: 'Theme' })).toBeInTheDocument()

    await user.click(within(menu).getByRole('menuitem', { name: /sign out/i }))
    expect(signOut).toHaveBeenCalledWith({ redirectTo: '/auth/login' })
  })
})
