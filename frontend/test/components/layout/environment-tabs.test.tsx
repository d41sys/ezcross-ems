import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { EnvironmentTabs } from '@/components/layout/environment-tabs'
import { useEnvironmentTabsStore } from '@/stores/environment-tabs-store'

let mockPathname = '/dashboard'
let mockUser: { id: string; accessToken: string } | undefined
const push = vi.fn()
const getEnvironments = vi.fn()

vi.mock('next/navigation', () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ push }),
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: mockUser && { user: mockUser } }),
}))

vi.mock('@/lib/api', () => ({
  getEnvironments: (...args: unknown[]) => getEnvironments(...args),
}))

function at(pathname: string) {
  mockPathname = pathname
  return <EnvironmentTabs />
}

describe('EnvironmentTabs', () => {
  beforeEach(() => {
    push.mockClear()
    getEnvironments.mockReset()
    getEnvironments.mockResolvedValue([
      { id: 12, name: 'LEC Template' },
      { id: 13, name: 'Harbour site' },
    ])
    mockUser = { id: '1', accessToken: 'token' }
    useEnvironmentTabsStore.setState({ owner: '1', tabs: [], homePath: '/dashboard' })
  })

  it('opens a named tab for the environment in view, and Home returns to the last page outside it', async () => {
    const view = render(at('/forecasting'))
    expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute('aria-current', 'page')

    view.rerender(at('/environments/12/simulations'))

    const tab = await screen.findByRole('link', { name: 'LEC Template' })
    expect(tab).toHaveAttribute('aria-current', 'page')
    expect(tab).toHaveAttribute('href', '/environments/12/simulations')
    const home = screen.getByRole('link', { name: 'Home' })
    expect(home).toHaveAttribute('href', '/forecasting')
    expect(home).not.toHaveAttribute('aria-current')
  })

  it('keeps a tab on the page of its environment that was open last', async () => {
    const view = render(at('/environments/12/visualization'))
    await screen.findByRole('link', { name: 'LEC Template' })

    view.rerender(at('/dashboard'))

    expect(screen.getByRole('link', { name: 'LEC Template' })).toHaveAttribute('href', '/environments/12/visualization')
  })

  it('closing the tab in view goes to its neighbour; closing another tab stays put', async () => {
    useEnvironmentTabsStore.setState({
      tabs: [
        { id: 12, name: 'LEC Template', path: '/environments/12' },
        { id: 13, name: 'Harbour site', path: '/environments/13/comparison' },
      ],
    })
    render(at('/environments/12'))

    await userEvent.click(screen.getByRole('button', { name: 'Close LEC Template' }))

    expect(push).toHaveBeenCalledWith('/environments/13/comparison')
    expect(screen.queryByRole('link', { name: 'LEC Template' })).not.toBeInTheDocument()

    push.mockClear()
    await userEvent.click(screen.getByRole('button', { name: 'Close Harbour site' }))
    expect(push).not.toHaveBeenCalled()
  })

  it('closing the last tab in view goes Home', async () => {
    useEnvironmentTabsStore.setState({ tabs: [{ id: 12, name: 'LEC Template', path: '/environments/12' }], homePath: '/optimization' })
    render(at('/environments/12'))

    await userEvent.click(screen.getByRole('button', { name: 'Close LEC Template' }))

    expect(push).toHaveBeenCalledWith('/optimization')
  })

  it('drops a stored tab whose environment no longer exists', async () => {
    useEnvironmentTabsStore.setState({
      tabs: [
        { id: 12, path: '/environments/12' },
        { id: 99, path: '/environments/99' },
      ],
    })
    render(at('/dashboard'))

    await screen.findByRole('link', { name: 'LEC Template' })
    expect(screen.queryByRole('link', { name: 'Environment 99' })).not.toBeInTheDocument()
  })

  it('drops a stored tab that already has a name when its environment is gone', async () => {
    useEnvironmentTabsStore.setState({
      tabs: [
        { id: 12, name: 'LEC Template', path: '/environments/12' },
        { id: 99, name: 'Deleted site', path: '/environments/99' },
      ],
    })
    render(at('/dashboard'))

    await waitFor(() => expect(screen.queryByRole('link', { name: 'Deleted site' })).not.toBeInTheDocument())
    expect(getEnvironments).toHaveBeenCalledTimes(1)
  })

  it('does not pull the open tab back into view on an unrelated render', () => {
    const scrollIntoView = vi.fn()
    const original = HTMLElement.prototype.scrollIntoView
    HTMLElement.prototype.scrollIntoView = scrollIntoView
    useEnvironmentTabsStore.setState({ tabs: [{ id: 12, name: 'LEC Template', path: '/environments/12' }] })
    const view = render(at('/environments/12'))

    view.rerender(at('/environments/12'))

    expect(scrollIntoView).toHaveBeenCalledTimes(1)
    HTMLElement.prototype.scrollIntoView = original
  })

  it('shows no tabs of another account, and keeps the open environment when the session arrives late', async () => {
    useEnvironmentTabsStore.setState({ owner: '7', tabs: [{ id: 13, name: 'Harbour site', path: '/environments/13' }] })
    mockUser = undefined
    const view = render(at('/environments/12'))
    expect(screen.queryByRole('link', { name: 'Harbour site' })).not.toBeInTheDocument()

    mockUser = { id: '1', accessToken: 'token' }
    view.rerender(at('/environments/12'))

    expect(await screen.findByRole('link', { name: 'LEC Template' })).toHaveAttribute('aria-current', 'page')
    expect(screen.queryByRole('link', { name: 'Harbour site' })).not.toBeInTheDocument()
  })
})
