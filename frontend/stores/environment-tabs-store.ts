'use client'
import { create } from 'zustand'
import { createJSONStorage, persist, type StateStorage } from 'zustand/middleware'

export interface EnvironmentTab {
  id: number
  /** Unknown until the environment list has been read. */
  name?: string
  /** The page that was open last in this tab; the tab returns to it. */
  path: string
}

/** Account-wide resources, planning tools, and research studios that open as application tabs beside environments. */
export const RESOURCE_PATHS = Object.freeze({
  datasets: '/dashboard/library/datasets',
  documents: '/dashboard/library/documents',
  'forecasting-algorithms': '/dashboard/library/forecasting-algorithms',
  'optimization-algorithms': '/dashboard/library/optimization-algorithms',
  tariffs: '/dashboard/tariffs',
  'market-prices': '/dashboard/market-prices',
  alerts: '/dashboard/alerts',
  portfolio: '/dashboard/portfolio',
  'analytics-studio': '/dashboard/analytics-studio',
  'study-pipeline': '/dashboard/study-pipeline',
  'district-planning': '/dashboard/district-planning',
  integrations: '/dashboard/integrations',
  'baseline-delta': '/dashboard/baseline-delta',
  flexibility: '/dashboard/flexibility',
  'rolling-horizon': '/dashboard/rolling-horizon',
  'forecasting-leaderboard': '/dashboard/forecasting-leaderboard',
  'forecast-verification': '/dashboard/forecast-verification',
  'conformal-calibration': '/dashboard/conformal-calibration',
  'dro-dispatch': '/dashboard/dro-dispatch',
  'network-flex': '/dashboard/network-flex',
  'multi-energy': '/dashboard/multi-energy',
  'ev-depot': '/dashboard/ev-depot',
  'grid-congestion': '/dashboard/grid-congestion',
  'ancillary-markets': '/dashboard/ancillary-markets',
  'market-compliance': '/dashboard/market-compliance',
  'clean-energy-compliance': '/dashboard/clean-energy-compliance',
  'asset-diagnostics': '/dashboard/asset-diagnostics',
  'ngsi-ld': '/dashboard/ngsi-ld',
  'p2x-hydrogen': '/dashboard/p2x-hydrogen',
  'thermal-systems': '/dashboard/thermal-systems',
  'grid-code-vvo': '/dashboard/grid-code-vvo',
  'community-markets': '/dashboard/community-markets',
  'dso-deferral': '/dashboard/dso-deferral',
  'system-adequacy': '/dashboard/system-adequacy',
  'stochastic-stability': '/dashboard/stochastic-stability',
  'ci-flexibility': '/dashboard/ci-flexibility',
  'industrial-municipal': '/dashboard/industrial-municipal',
  'renewable-thermal-hubs': '/dashboard/renewable-thermal-hubs',
  'transport-hubs': '/dashboard/transport-hubs',
  'heavy-industry-offshore': '/dashboard/heavy-industry-offshore',
  'agri-bipv-desalination': '/dashboard/agri-bipv-desalination',
} as const)

const RESOURCE_ENTRIES = Object.entries(RESOURCE_PATHS) as Array<[ResourceId, string]>

export type ResourceId = keyof typeof RESOURCE_PATHS

export const DEFAULT_HOME_PATH = '/dashboard'
export const MAX_ENVIRONMENT_TABS = 50

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isValidTabId(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

function isResourceId(value: unknown): value is ResourceId {
  return typeof value === 'string' && Object.hasOwn(RESOURCE_PATHS, value)
}

const SAFE_INTERNAL_ORIGIN = 'https://digires.invalid'
const UNSAFE_PATH_CHARS_RE = /[\u0000-\u001f\u007f\\]/

function isSafeInternalPath(value: unknown): value is string {
  if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//')) {
    return false
  }
  if (UNSAFE_PATH_CHARS_RE.test(value)) {
    return false
  }
  try {
    return new URL(value, SAFE_INTERNAL_ORIGIN).origin === SAFE_INTERNAL_ORIGIN
  } catch {
    return false
  }
}

function freezeTab(tab: EnvironmentTab): EnvironmentTab {
  const copy: EnvironmentTab =
    tab.name !== undefined ? { id: tab.id, name: tab.name, path: tab.path } : { id: tab.id, path: tab.path }
  Object.freeze(copy)
  return copy
}

function freezeList<T>(items: T[]): T[] {
  Object.freeze(items)
  return items
}

function sanitizeTabs(raw: unknown): EnvironmentTab[] {
  if (!Array.isArray(raw)) return freezeList([])
  const seen = new Set<number>()
  const result: EnvironmentTab[] = []
  for (const item of raw) {
    if (result.length >= MAX_ENVIRONMENT_TABS) break
    if (!isRecord(item) || !isValidTabId(item.id) || seen.has(item.id)) continue
    seen.add(item.id)
    const path = isSafeInternalPath(item.path) ? item.path : `/environments/${item.id}`
    const name = typeof item.name === 'string' && item.name.trim().length > 0 ? item.name : undefined
    result.push(freezeTab({ id: item.id, path, name }))
  }
  return freezeList(result)
}

function sanitizeResources(raw: unknown): ResourceId[] {
  if (!Array.isArray(raw)) return freezeList([])
  const seen = new Set<ResourceId>()
  const result: ResourceId[] = []
  for (const item of raw) {
    if (!isResourceId(item) || seen.has(item)) continue
    seen.add(item)
    result.push(item)
  }
  return freezeList(result)
}

function readBrowserLocalStorage(): Storage | null {
  try {
    if (typeof window === 'undefined') return null
    const storage = window.localStorage
    if (
      !storage ||
      typeof storage.getItem !== 'function' ||
      typeof storage.setItem !== 'function' ||
      typeof storage.removeItem !== 'function'
    ) {
      return null
    }
    return storage
  } catch {
    return null
  }
}

function createSafeLocalStorage(): StateStorage {
  return {
    getItem: (name) => {
      const storage = readBrowserLocalStorage()
      if (!storage) return null
      try {
        const raw = storage.getItem(name)
        if (typeof raw !== 'string' || raw.length === 0) return null
        const parsed: unknown = JSON.parse(raw)
        if (!isRecord(parsed)) return null
        return raw
      } catch {
        return null
      }
    },
    setItem: (name, value) => {
      const storage = readBrowserLocalStorage()
      if (!storage) return
      try {
        storage.setItem(name, value)
      } catch {
        // Ignore QuotaExceededError / SecurityError so in-memory tab actions never crash.
      }
    },
    removeItem: (name) => {
      const storage = readBrowserLocalStorage()
      if (!storage) return
      try {
        storage.removeItem(name)
      } catch {
        // Ignore SecurityError when storage is blocked.
      }
    },
  }
}

/** The resource, planning tool, or studio whose page this is, or null. */
export function resourceOf(pathname: string): ResourceId | null {
  if (typeof pathname !== 'string') return null
  const clean = pathname.split(/[?#]/, 1)[0].replace(/\/+$/, '') || '/'
  for (const [id, path] of RESOURCE_ENTRIES) {
    if (clean === path || clean.startsWith(`${path}/`)) return id
  }
  return null
}

export interface EnvironmentTabsStore {
  tabs: EnvironmentTab[]
  /** Open resource tabs, in the order they were opened; they follow the environment tabs. */
  resources: ResourceId[]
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
  /** Record a page view in the tab it belongs to: opens or updates an environment's tab, opens a resource's tab, or moves Home. */
  visit: (pathname: string) => void
  /** Bring a tab into view before going to its page; null is Home. */
  activate: (id: number | null) => void
  close: (id: number) => void
  closeResource: (id: ResourceId) => void
  /** Name the tabs from the environment list and drop tabs whose environment is gone. */
  reconcile: (environments: Array<{ id: number; name: string }>) => void
  toggleNav: () => void
  setAgentOpen: (open: boolean) => void
}

export function environmentIdOf(pathname: string): number | null {
  if (typeof pathname !== 'string') return null
  const id = pathname.match(/^\/environments\/(\d+)(?:\/|[?#]|$)/)?.[1]
  if (!id) return null
  const parsed = Number(id)
  return isValidTabId(parsed) ? parsed : null
}

/**
 * Forecasting, optimisation and experiment pages have no environment in their address: they open in
 * whichever tab is in view, so a run is started without leaving the environment.
 * shortcut: the tab is remembered, not in the address, so browser Back into another tab's run page
 * keeps the tab in view; move these pages under /environments/[id]/ when that matters.
 */
export function isToolPath(pathname: string): boolean {
  if (typeof pathname !== 'string') return false
  return /^\/(forecasting|optimization|experiments)(?:\/|[?#]|$)/.test(pathname)
}

/** The environment whose tab holds this page, or null for Home. */
export function tabOf(pathname: string, state: Pick<EnvironmentTabsStore, 'tabs' | 'active'>): number | null {
  if (typeof pathname !== 'string') return null
  const id = environmentIdOf(pathname)
  if (id !== null) return id
  if (!isValidTabId(state.active) || !Array.isArray(state.tabs)) return null
  return isToolPath(pathname) && state.tabs.some((tab) => tab.id === state.active) ? state.active : null
}

export const useEnvironmentTabsStore = create<EnvironmentTabsStore>()(
  persist(
    (set) => ({
      tabs: freezeList([]),
      resources: freezeList([]),
      active: null,
      homePath: DEFAULT_HOME_PATH,
      navCollapsed: true,
      agentOpen: false,
      claim: (owner) =>
        set((state) => {
          if (typeof owner !== 'string') return state
          const normalized = owner.trim()
          if (normalized.length === 0 || state.owner === normalized) return state
          return {
            owner: normalized,
            tabs: freezeList([]),
            resources: freezeList([]),
            active: null,
            homePath: DEFAULT_HOME_PATH,
          }
        }),
      visit: (pathname) =>
        set((state) => {
          if (!isSafeInternalPath(pathname)) return state
          const resource = resourceOf(pathname)
          if (resource) {
            // A resource tab is its own place: it leaves no environment tab and no Home page remembered behind it.
            const open = state.resources.includes(resource)
            if (open && state.active === null) return state
            return { active: null, resources: open ? state.resources : freezeList([...state.resources, resource]) }
          }
          const id = tabOf(pathname, state)
          if (id === null) {
            return state.homePath === pathname && state.active === null ? state : { homePath: pathname, active: null }
          }
          const open = state.tabs.find((tab) => tab.id === id)
          if (open?.path === pathname && state.active === id) return state
          if (open) {
            return {
              active: id,
              tabs: freezeList(
                state.tabs.map((tab) => (tab.id === id ? freezeTab({ ...tab, path: pathname }) : tab)),
              ),
            }
          }
          let baseTabs = state.tabs
          if (baseTabs.length >= MAX_ENVIRONMENT_TABS) {
            const evictIndex = baseTabs.findIndex((tab) => tab.id !== state.active)
            const dropAt = evictIndex >= 0 ? evictIndex : 0
            baseTabs = [...baseTabs.slice(0, dropAt), ...baseTabs.slice(dropAt + 1)]
          }
          return {
            active: id,
            tabs: freezeList([...baseTabs, freezeTab({ id, path: pathname })]),
          }
        }),
      activate: (id) =>
        set((state) => {
          if (id === null) return state.active === null ? state : { active: null }
          if (!isValidTabId(id)) return state
          if (!state.tabs.some((tab) => tab.id === id)) return state
          if (state.active === id) return state
          return { active: id }
        }),
      close: (id) =>
        set((state) => {
          if (!isValidTabId(id)) return state
          const index = state.tabs.findIndex((tab) => tab.id === id)
          if (index === -1) return state
          const nextTabs = freezeList(state.tabs.filter((tab) => tab.id !== id))
          const nextActive =
            state.active === id
              ? (state.tabs[index + 1]?.id ?? state.tabs[index - 1]?.id ?? null)
              : state.active !== null && nextTabs.some((tab) => tab.id === state.active)
                ? state.active
                : null
          return { tabs: nextTabs, active: nextActive }
        }),
      closeResource: (id) =>
        set((state) => {
          if (!isResourceId(id) || !state.resources.includes(id)) return state
          return { resources: freezeList(state.resources.filter((open) => open !== id)) }
        }),
      reconcile: (environments) =>
        set((state) => {
          if (!Array.isArray(environments)) return state
          const names = new Map<number, string | undefined>()
          for (const environment of environments) {
            if (!isRecord(environment) || !isValidTabId(environment.id) || names.has(environment.id)) continue
            const validName =
              typeof environment.name === 'string' && environment.name.trim().length > 0
                ? environment.name
                : undefined
            names.set(environment.id, validName)
          }
          const seen = new Set<number>()
          const nextTabs: EnvironmentTab[] = []
          for (const tab of state.tabs) {
            if (!isValidTabId(tab.id) || seen.has(tab.id) || !names.has(tab.id)) continue
            seen.add(tab.id)
            const safePath = isSafeInternalPath(tab.path) ? tab.path : `/environments/${tab.id}`
            nextTabs.push(freezeTab({ id: tab.id, path: safePath, name: names.get(tab.id) }))
          }
          const frozenTabs = freezeList(nextTabs)
          let nextActive: number | null = state.active
          if (nextActive !== null && !seen.has(nextActive)) {
            const prevIndex = state.tabs.findIndex((tab) => tab.id === state.active)
            const right =
              prevIndex >= 0 ? state.tabs.slice(prevIndex + 1).find((tab) => seen.has(tab.id)) : undefined
            const left =
              prevIndex > 0
                ? [...state.tabs.slice(0, prevIndex)].reverse().find((tab) => seen.has(tab.id))
                : undefined
            nextActive = right?.id ?? left?.id ?? frozenTabs[0]?.id ?? null
          }
          return { tabs: frozenTabs, active: nextActive }
        }),
      toggleNav: () => set((state) => ({ navCollapsed: !state.navCollapsed })),
      setAgentOpen: (agentOpen) =>
        set((state) => {
          if (typeof agentOpen !== 'boolean' || state.agentOpen === agentOpen) return state
          return { agentOpen }
        }),
    }),
    // Read from storage after the first render (see EnvironmentTabs), so server and client HTML match.
    {
      name: 'digires-environment-tabs',
      skipHydration: true,
      storage: createJSONStorage(createSafeLocalStorage),
      partialize: (state) => ({
        tabs: state.tabs,
        resources: state.resources,
        active: state.active,
        homePath: state.homePath,
        navCollapsed: state.navCollapsed,
        agentOpen: state.agentOpen,
        owner: state.owner,
      }),
      migrate: (persistedState) => persistedState,
      merge: (persisted, current) => {
        if (!isRecord(persisted)) return current
        const tabs = persisted.tabs === undefined ? current.tabs : sanitizeTabs(persisted.tabs)
        const resources =
          persisted.resources === undefined ? current.resources : sanitizeResources(persisted.resources)
        const active =
          isValidTabId(persisted.active) && tabs.some((tab) => tab.id === persisted.active)
            ? persisted.active
            : null
        const homePath = isSafeInternalPath(persisted.homePath) ? persisted.homePath : DEFAULT_HOME_PATH
        const navCollapsed =
          typeof persisted.navCollapsed === 'boolean' ? persisted.navCollapsed : current.navCollapsed
        const agentOpen = typeof persisted.agentOpen === 'boolean' ? persisted.agentOpen : current.agentOpen
        const owner =
          typeof persisted.owner === 'string' && persisted.owner.trim().length > 0
            ? persisted.owner.trim()
            : undefined
        return {
          ...current,
          tabs,
          resources,
          active,
          homePath,
          navCollapsed,
          agentOpen,
          owner,
        }
      },
    },
  ),
)
