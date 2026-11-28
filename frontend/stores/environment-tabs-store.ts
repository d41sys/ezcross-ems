'use client'
import { create } from 'zustand'
import { persist } from 'zustand/middleware'

export interface EnvironmentTab {
  id: number
  /** Unknown until the environment list has been read. */
  name?: string
  /** The page of this environment that was open last; the tab returns to it. */
  path: string
}

interface EnvironmentTabsStore {
  tabs: EnvironmentTab[]
  /** The last page outside any environment; the Home tab returns to it. */
  homePath: string
  /** The signed-in user id the tabs belong to. */
  owner?: string
  /** Start empty when another account signs in on this machine, so its tabs never show the previous user's environments. */
  claim: (owner: string) => void
  /** Record a page view: opens (or updates) that environment's tab, or moves Home. */
  visit: (pathname: string) => void
  close: (id: number) => void
  /** Name the tabs from the environment list and drop tabs whose environment is gone. */
  reconcile: (environments: Array<{ id: number; name: string }>) => void
}

export function environmentIdOf(pathname: string): number | null {
  const id = pathname.match(/^\/environments\/(\d+)/)?.[1]
  return id ? Number(id) : null
}

export const useEnvironmentTabsStore = create<EnvironmentTabsStore>()(
  persist(
    (set) => ({
      tabs: [],
      homePath: '/dashboard',
      claim: (owner) => set((state) => (state.owner === owner ? state : { owner, tabs: [], homePath: '/dashboard' })),
      visit: (pathname) =>
        set((state) => {
          const id = environmentIdOf(pathname)
          if (id === null) return state.homePath === pathname ? state : { homePath: pathname }
          const open = state.tabs.find((tab) => tab.id === id)
          if (open?.path === pathname) return state
          return {
            tabs: open
              ? state.tabs.map((tab) => (tab.id === id ? { ...tab, path: pathname } : tab))
              : [...state.tabs, { id, path: pathname }],
          }
        }),
      close: (id) => set((state) => ({ tabs: state.tabs.filter((tab) => tab.id !== id) })),
      reconcile: (environments) =>
        set((state) => {
          const names = new Map(environments.map((environment) => [environment.id, environment.name]))
          return { tabs: state.tabs.filter((tab) => names.has(tab.id)).map((tab) => ({ ...tab, name: names.get(tab.id) })) }
        }),
    }),
    // Read from storage after the first render (see EnvironmentTabs), so server and client HTML match.
    { name: 'digires-environment-tabs', skipHydration: true },
  ),
)
