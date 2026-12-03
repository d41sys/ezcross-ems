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
    useEnvironmentTabsStore.setState({ tabs: [], active: null, homePath: '/dashboard' })
  })

  it('opens the command palette from the search button', async () => {
    renderBar('/dashboard')

    await userEvent.click(screen.getByRole('button', { name: 'Search routes and actions' }))

    expect(openCommandPalette).toHaveBeenCalledTimes(1)
  })

  it('marks the Home tab on a Home page and points it back at the dashboard', () => {
    useEnvironmentTabsStore.setState({ homePath: '/forecasting' })
    renderBar('/forecasting/12/result/34')

    const home = within(screen.getByRole('navigation', { name: 'Open tabs' })).getByRole('link', { name: 'Home' })
    expect(home).toHaveAttribute('aria-current', 'page')
    expect(home).toHaveAttribute('href', '/dashboard')
  })

  it('inside an environment, points the unmarked Home tab at the last Home page and offers the list of environments from the launcher', async () => {
    useEnvironmentTabsStore.setState({ homePath: '/forecasting' })
    renderBar('/environments/12/visualization')

    const tabs = screen.getByRole('navigation', { name: 'Open tabs' })
    expect(within(tabs).getByRole('link', { name: 'Home' })).not.toHaveAttribute('aria-current')
    expect(within(tabs).getByRole('link', { name: 'Home' })).toHaveAttribute('href', '/forecasting')

    await userEvent.click(within(tabs).getByRole('button', { name: 'Open a tab' }))
    expect(within(tabs).getByRole('link', { name: 'Environments' })).toHaveAttribute('href', '/environments')
  })

  it('asks for the AI agent pane and shows whether it is open', async () => {
    const toggled = vi.fn()
    window.addEventListener('agent:toggle', toggled)
    useEnvironmentTabsStore.setState({ agentOpen: true })
    renderBar('/environments/12/simulations')

    const button = screen.getByRole('button', { name: 'Open AI agent' })
    expect(button).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(button)
    expect(toggled).toHaveBeenCalledTimes(1)
    window.removeEventListener('agent:toggle', toggled)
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
