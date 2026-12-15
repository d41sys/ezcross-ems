import { act, render, screen, waitFor } from '@testing-library/react'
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
    useEnvironmentTabsStore.setState({ owner: '1', tabs: [], resources: [], active: null, homePath: '/dashboard' })
  })

  it('opens a named tab for the environment in view', async () => {
    const view = render(at('/forecasting'))
    expect(screen.queryByRole('link', { name: 'LEC Template' })).not.toBeInTheDocument()

    view.rerender(at('/environments/12/simulations'))

    const tab = await screen.findByRole('link', { name: 'LEC Template' })
    expect(tab).toHaveAttribute('aria-current', 'page')
    expect(tab).toHaveAttribute('href', '/environments/12/simulations')
  })

  it('keeps a tab on the page of its environment that was open last', async () => {
    const view = render(at('/environments/12/visualization'))
    await screen.findByRole('link', { name: 'LEC Template' })

    view.rerender(at('/dashboard'))

    expect(screen.getByRole('link', { name: 'LEC Template' })).toHaveAttribute('href', '/environments/12/visualization')
  })

  it('keeps a forecasting page opened inside an environment in that tab, until a page outside the tabs is chosen', async () => {
    const view = render(at('/environments/12'))
    await screen.findByRole('link', { name: 'LEC Template' })

    view.rerender(at('/forecasting/151'))

    const tab = screen.getByRole('link', { name: 'LEC Template' })
    expect(tab).toHaveAttribute('aria-current', 'page')
    expect(tab).toHaveAttribute('href', '/forecasting/151')

    // What a link of the main navigation does on click.
    act(() => useEnvironmentTabsStore.getState().activate(null))

    expect(tab).not.toHaveAttribute('aria-current')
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
    expect(screen.getByRole('link', { name: 'Harbour site' })).toHaveFocus()

    push.mockClear()
    await userEvent.click(screen.getByRole('button', { name: 'Close Harbour site' }))
    expect(push).not.toHaveBeenCalled()
  })

  it('closing the last tab in view goes to the last Home page', async () => {
    useEnvironmentTabsStore.setState({ tabs: [{ id: 12, name: 'LEC Template', path: '/environments/12' }], homePath: '/optimization' })
    render(at('/environments/12'))

    await userEvent.click(screen.getByRole('button', { name: 'Close LEC Template' }))

    expect(push).toHaveBeenCalledWith('/optimization')
    expect(screen.getByRole('link', { name: 'Home' })).toHaveFocus()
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

  it('opens a tab for a resource page without disturbing Home or the environment tabs', async () => {
    useEnvironmentTabsStore.setState({ tabs: [{ id: 12, name: 'LEC Template', path: '/environments/12' }], homePath: '/optimization' })
    render(at('/dashboard/library/datasets'))

    const tab = await screen.findByRole('link', { name: 'Datasets' })
    expect(tab).toHaveAttribute('aria-current', 'page')
    expect(tab).toHaveAttribute('href', '/dashboard/library/datasets')
    expect(screen.getByRole('link', { name: 'Home' })).not.toHaveAttribute('aria-current')
    expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute('href', '/optimization')
    expect(screen.getByRole('link', { name: 'LEC Template' })).not.toHaveAttribute('aria-current')
    expect(useEnvironmentTabsStore.getState().homePath).toBe('/optimization')
  })

  it('closing the resource tab in view goes to its neighbour, then Home; closing another one stays put', async () => {
    useEnvironmentTabsStore.setState({ resources: ['datasets', 'documents'], homePath: '/forecasting' })
    const view = render(at('/dashboard/library/datasets'))

    await userEvent.click(screen.getByRole('button', { name: 'Close Datasets' }))
    expect(push).toHaveBeenCalledWith('/dashboard/library/documents')
    expect(screen.getByRole('link', { name: 'Documents' })).toHaveFocus()
    expect(screen.queryByRole('link', { name: 'Datasets' })).not.toBeInTheDocument()

    push.mockClear()
    view.rerender(at('/dashboard/library/documents'))
    act(() => useEnvironmentTabsStore.setState({ resources: ['datasets', 'documents'] }))
    await userEvent.click(await screen.findByRole('button', { name: 'Close Datasets' }))
    expect(push).not.toHaveBeenCalled()
  })

  it('closing the last tab in view, a resource, goes to the last Home page', async () => {
    useEnvironmentTabsStore.setState({ resources: ['documents'], homePath: '/forecasting' })
    render(at('/dashboard/library/documents'))

    await userEvent.click(screen.getByRole('button', { name: 'Close Documents' }))

    expect(push).toHaveBeenCalledWith('/forecasting')
    expect(screen.getByRole('link', { name: 'Home' })).toHaveFocus()
  })

  it('Command+W in Electron closes the active environment or resource, but never Home', async () => {
    const userAgent = vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 Electron/45.4.1')
    try {
      useEnvironmentTabsStore.setState({
        tabs: [{ id: 12, name: 'LEC Template', path: '/environments/12' }],
        resources: ['documents'],
      })
      const view = render(at('/environments/12'))
      const user = userEvent.setup()
      await user.keyboard('{Meta>}w{/Meta}')
      expect(push).toHaveBeenLastCalledWith('/dashboard/library/documents')
      expect(screen.queryByRole('link', { name: 'LEC Template' })).not.toBeInTheDocument()

      view.rerender(at('/dashboard/library/documents'))
      await user.keyboard('{Meta>}w{/Meta}')
      expect(push).toHaveBeenLastCalledWith('/dashboard')
      expect(screen.queryByRole('link', { name: 'Documents' })).not.toBeInTheDocument()

      view.rerender(at('/dashboard'))
      push.mockClear()
      await user.keyboard('{Meta>}w{/Meta}')
      expect(push).not.toHaveBeenCalled()
      expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute('aria-current', 'page')
    } finally {
      userAgent.mockRestore()
    }
  })

  it('shows no resource tabs of another account', () => {
    useEnvironmentTabsStore.setState({ owner: '7', resources: ['documents'] })
    mockUser = undefined
    render(at('/dashboard'))

    expect(screen.queryByRole('link', { name: 'Documents' })).not.toBeInTheDocument()
  })

  describe('launcher', () => {
    const entries = ['Environments', 'Datasets', 'Documents', 'Forecasting algorithms', 'Optimization algorithms']
    const shown = () => entries.map((name) => screen.queryByRole('link', { name })).filter(Boolean)

    it('opens on keyboard focus, leads to every resource, and Escape closes it and keeps focus on the plus', async () => {
      const user = userEvent.setup()
      render(at('/dashboard'))

      await user.tab() // Home
      await user.tab() // the plus
      const plus = screen.getByRole('button', { name: 'Open a tab' })
      expect(plus).toHaveFocus()
      expect(plus).toHaveAttribute('aria-expanded', 'true')
      expect(shown()).toHaveLength(entries.length)
      expect(screen.getByRole('link', { name: 'Forecasting algorithms' })).toHaveAttribute('href', '/dashboard/library/forecasting-algorithms')
      expect(screen.getByRole('link', { name: 'Optimization algorithms' })).toHaveAttribute('href', '/dashboard/library/optimization-algorithms')

      await user.tab() // into the entries
      expect(screen.getByRole('link', { name: 'Environments' })).toHaveFocus()
      await user.keyboard('{Escape}')

      expect(shown()).toHaveLength(0)
      expect(plus).toHaveFocus()
    })

    it('opens on hover and closes when the pointer leaves, unless a click pinned it', async () => {
      vi.useFakeTimers()
      // @testing-library/react's asyncWrapper checks global `jest` to advance its microtask flush timer under fake timers.
      vi.stubGlobal('jest', {
        advanceTimersByTime: vi.advanceTimersByTime.bind(vi),
      })
      try {
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) })
        render(at('/dashboard'))
        const plus = screen.getByRole('button', { name: 'Open a tab' })

        await user.hover(plus)
        expect(shown()).toHaveLength(entries.length)
        await user.unhover(plus)
        await act(async () => {
          vi.advanceTimersByTime(250)
        })
        expect(shown()).toHaveLength(0)

        await user.click(plus) // hover opens it, the click pins it
        await user.unhover(plus)
        await act(async () => {
          vi.advanceTimersByTime(250)
        })
        expect(shown()).toHaveLength(entries.length)

        await user.click(document.body)
        expect(shown()).toHaveLength(0)
      } finally {
        vi.unstubAllGlobals()
        vi.useRealTimers()
      }
    })

    it('is reachable by a tap alone: no hover, one tap opens it and the next closes it', () => {
      render(at('/dashboard'))
      const plus = screen.getByRole('button', { name: 'Open a tab' })

      // A tap sends a click without a mouse pointer entering first.
      act(() => plus.click())
      expect(shown()).toHaveLength(entries.length)
      act(() => plus.click())
      expect(shown()).toHaveLength(0)
    })
  })
})
