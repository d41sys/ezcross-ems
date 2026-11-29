'use client'
import { create } from 'zustand'
import { persist } from 'zustand/middleware'

export interface EnvironmentTab {
  id: number
  /** Unknown until the environment list has been read. */
  name?: string
  /** The page that was open last in this tab; the tab returns to it. */
  path: string
}

interface EnvironmentTabsStore {
  tabs: EnvironmentTab[]
  /** The tab in view; null is Home. An environment address always wins over it. */
  active: number | null
  /** The last page opened under Home; the Home tab returns to it. */
  homePath: string
  /** The left panel shows icons only. */
  navCollapsed: boolean
  /** The AI agent pane is open beside the environment pane. */
  agentOpen: boolean
  /** The signed-in user id the tabs belong to. */
  owner?: string
  /** Start empty when another account signs in on this machine, so its tabs never show the previous user's environments. */
  claim: (owner: string) => void
  /** Record a page view in the tab it belongs to: opens or updates an environment's tab, or moves Home. */
  visit: (pathname: string) => void
  /** Bring a tab into view before going to its page; null is Home. */
  activate: (id: number | null) => void
  close: (id: number) => void
  /** Name the tabs from the environment list and drop tabs whose environment is gone. */
  reconcile: (environments: Array<{ id: number; name: string }>) => void
  toggleNav: () => void
  setAgentOpen: (open: boolean) => void
}

export function environmentIdOf(pathname: string): number | null {
  const id = pathname.match(/^\/environments\/(\d+)/)?.[1]
  return id ? Number(id) : null
}

/**
 * Forecasting, optimisation and experiment pages have no environment in their address: they open in
 * whichever tab is in view, so a run is started without leaving the environment.
 * shortcut: the tab is remembered, not in the address, so browser Back into another tab's run page
 * keeps the tab in view; move these pages under /environments/[id]/ when that matters.
 */
export function isToolPath(pathname: string): boolean {
  return /^\/(forecasting|optimization|experiments)(\/|$)/.test(pathname)
}

/** The environment whose tab holds this page, or null for Home. */
export function tabOf(pathname: string, state: Pick<EnvironmentTabsStore, 'tabs' | 'active'>): number | null {
  const id = environmentIdOf(pathname)
  if (id !== null) return id
  return isToolPath(pathname) && state.tabs.some((tab) => tab.id === state.active) ? state.active : null
}

export const useEnvironmentTabsStore = create<EnvironmentTabsStore>()(
  persist(
    (set) => ({
      tabs: [],
      active: null,
      homePath: '/dashboard',
      navCollapsed: true,
      agentOpen: false,
      claim: (owner) => set((state) => (state.owner === owner ? state : { owner, tabs: [], active: null, homePath: '/dashboard' })),
      visit: (pathname) =>
        set((state) => {
          const id = tabOf(pathname, state)
          if (id === null) return state.homePath === pathname && state.active === null ? state : { homePath: pathname, active: null }
          const open = state.tabs.find((tab) => tab.id === id)
          if (open?.path === pathname && state.active === id) return state
          return {
            active: id,
            tabs: open
              ? state.tabs.map((tab) => (tab.id === id ? { ...tab, path: pathname } : tab))
              : [...state.tabs, { id, path: pathname }],
          }
        }),
      activate: (id) => set({ active: id }),
      close: (id) =>
        set((state) => ({ tabs: state.tabs.filter((tab) => tab.id !== id), active: state.active === id ? null : state.active })),
      reconcile: (environments) =>
        set((state) => {
          const names = new Map(environments.map((environment) => [environment.id, environment.name]))
          return { tabs: state.tabs.filter((tab) => names.has(tab.id)).map((tab) => ({ ...tab, name: names.get(tab.id) })) }
        }),
      toggleNav: () => set((state) => ({ navCollapsed: !state.navCollapsed })),
      setAgentOpen: (agentOpen) => set({ agentOpen }),
    }),
    // Read from storage after the first render (see EnvironmentTabs), so server and client HTML match.
    { name: 'digires-environment-tabs', skipHydration: true },
  ),
)
