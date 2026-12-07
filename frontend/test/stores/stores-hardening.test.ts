import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useEnvironmentEditorStore } from '@/stores/environment-editor-store'
import {
  DEFAULT_HOME_PATH,
  environmentIdOf,
  isToolPath,
  MAX_ENVIRONMENT_TABS,
  RESOURCE_PATHS,
  resourceOf,
  tabOf,
  useEnvironmentTabsStore,
  type ResourceId,
} from '@/stores/environment-tabs-store'
import { useWorkspaceStore } from '@/stores/workspace-store'
import type { Workspace } from '@/types/workspace'

const TABS_STORAGE_KEY = 'digires-environment-tabs'
const WORKSPACE_STORAGE_KEY = 'digires-workspace'
const originalLocalStorageDescriptor = Object.getOwnPropertyDescriptor(window, 'localStorage')

function makeWorkspace(overrides: Partial<Workspace> & { id: number }): Workspace {
  return {
    name: `Workspace ${overrides.id}`,
    slug: `workspace-${overrides.id}`,
    description: null,
    owner_id: 1,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    member_count: 1,
    ...overrides,
  }
}

function restoreLocalStorage() {
  if (originalLocalStorageDescriptor) {
    Object.defineProperty(window, 'localStorage', originalLocalStorageDescriptor)
  }
  vi.restoreAllMocks()
}

function mockThrowingLocalStorageGetter(error: Error) {
  Object.defineProperty(window, 'localStorage', {
    configurable: true,
    get() {
      throw error
    },
  })
}

function resetEditorStore() {
  useEnvironmentEditorStore.setState({ selectedLecId: null, selectedBuildingId: null })
}

function resetTabsStore() {
  useEnvironmentTabsStore.setState({
    owner: '1',
    tabs: [],
    resources: [],
    active: null,
    homePath: DEFAULT_HOME_PATH,
    navCollapsed: true,
    agentOpen: false,
  })
}

function resetWorkspaceStore() {
  useWorkspaceStore.setState({
    activeWorkspaceId: 1,
    workspaces: [makeWorkspace({ id: 1, name: 'My Workspace', slug: 'my-workspace' })],
  })
}

describe('useEnvironmentEditorStore hardening', () => {
  beforeEach(() => {
    resetEditorStore()
  })

  it('selects valid LEC and building IDs, resets building when LEC changes, and clears via closeAll', () => {
    const store = useEnvironmentEditorStore
    store.getState().setSelectedLecId(7)
    store.getState().setSelectedBuildingId(42)
    expect(store.getState()).toMatchObject({ selectedLecId: 7, selectedBuildingId: 42 })

    // Switching LEC clears the selected building.
    store.getState().setSelectedLecId(8)
    expect(store.getState()).toMatchObject({ selectedLecId: 8, selectedBuildingId: null })

    // Re-selecting the same LEC still clears an open building selection.
    store.getState().setSelectedBuildingId(99)
    store.getState().setSelectedLecId(8)
    expect(store.getState()).toMatchObject({ selectedLecId: 8, selectedBuildingId: null })

    store.getState().setSelectedBuildingId(99)
    store.getState().closeAll()
    expect(store.getState()).toMatchObject({ selectedLecId: null, selectedBuildingId: null })
  })

  it('rejects NaN, ±Infinity, zero, negative, non-integer, unsafe integer, and non-number IDs without corrupting state', () => {
    const store = useEnvironmentEditorStore
    store.getState().setSelectedLecId(5)
    store.getState().setSelectedBuildingId(12)

    const invalidInputs: unknown[] = [
      Number.NaN,
      Number.POSITIVE_INFINITY,
      Number.NEGATIVE_INFINITY,
      0,
      -0,
      -1,
      -999,
      1.5,
      Number.MAX_SAFE_INTEGER + 1,
      '5',
      undefined,
      {},
      [],
    ]

    for (const invalid of invalidInputs) {
      store.getState().setSelectedLecId(invalid as number)
      expect(store.getState()).toMatchObject({ selectedLecId: 5, selectedBuildingId: 12 })

      store.getState().setSelectedBuildingId(invalid as number)
      expect(store.getState()).toMatchObject({ selectedLecId: 5, selectedBuildingId: 12 })
    }
  })

  it('avoids redundant subscriber notifications on no-op or invalid updates', () => {
    const store = useEnvironmentEditorStore
    const listener = vi.fn()
    const unsubscribe = store.subscribe(listener)

    try {
      store.getState().closeAll()
      store.getState().setSelectedLecId(null)
      store.getState().setSelectedBuildingId(null)
      store.getState().setSelectedLecId(Number.NaN)
      store.getState().setSelectedBuildingId(-3)
      expect(listener).not.toHaveBeenCalled()

      store.getState().setSelectedLecId(10)
      store.getState().setSelectedLecId(10)
      store.getState().setSelectedBuildingId(20)
      store.getState().setSelectedBuildingId(20)
      expect(listener).toHaveBeenCalledTimes(2)
    } finally {
      unsubscribe()
    }
  })
})

describe('useEnvironmentTabsStore hardening', () => {
  beforeEach(() => {
    restoreLocalStorage()
    window.localStorage.clear()
    resetTabsStore()
  })

  afterEach(() => {
    restoreLocalStorage()
    window.localStorage.clear()
  })

  it('parses environmentIdOf, resourceOf, isToolPath, and tabOf safely against malformed inputs', () => {
    expect(environmentIdOf('/environments/12')).toBe(12)
    expect(environmentIdOf('/environments/12/simulations')).toBe(12)
    expect(environmentIdOf('/environments/12?tab=grid')).toBe(12)
    expect(environmentIdOf('/environments/12#top')).toBe(12)
    expect(environmentIdOf('/environments/0')).toBeNull()
    expect(environmentIdOf('/environments/-5')).toBeNull()
    expect(environmentIdOf('/environments/12abc')).toBeNull()
    expect(environmentIdOf('/environments/9999999999999999999999999999')).toBeNull()
    expect(environmentIdOf(`/environments/${'9'.repeat(400)}`)).toBeNull()
    expect(environmentIdOf(null as unknown as string)).toBeNull()

    expect(resourceOf('/dashboard/library/datasets')).toBe('datasets')
    expect(resourceOf('/dashboard/library/__proto__')).toBeNull()
    expect(resourceOf('/dashboard/library/constructor')).toBeNull()
    expect(resourceOf(undefined as unknown as string)).toBeNull()

    expect(isToolPath('/forecasting')).toBe(true)
    expect(isToolPath('/forecasting/151')).toBe(true)
    expect(isToolPath('/optimization?run=1')).toBe(true)
    expect(isToolPath('/experiments#latest')).toBe(true)
    expect(isToolPath('/forecasting-algorithms')).toBe(false)
    expect(isToolPath(null as unknown as string)).toBe(false)

    expect(tabOf('/forecasting/1', { tabs: [{ id: 12, path: '/environments/12' }], active: 12 })).toBe(12)
    expect(tabOf('/forecasting/1', { tabs: [{ id: 12, path: '/environments/12' }], active: Number.NaN })).toBeNull()
    expect(tabOf('/forecasting/1', { tabs: null as unknown as [], active: 12 })).toBeNull()
    expect(tabOf(123 as unknown as string, { tabs: [], active: null })).toBeNull()
  })

  it('guards claim, visit, activate, close, closeResource, and setAgentOpen against invalid inputs', () => {
    const store = useEnvironmentTabsStore

    // Empty / whitespace / non-string owner cannot wipe current owner or tabs.
    store.getState().visit('/environments/12')
    store.getState().claim('')
    store.getState().claim('   ')
    store.getState().claim(null as unknown as string)
    expect(store.getState().owner).toBe('1')
    expect(store.getState().tabs).toHaveLength(1)

    // Unsafe or malformed paths are ignored.
    const unsafePaths: unknown[] = [
      '',
      '   ',
      'https://evil.example',
      'https://evil.example/environments/13',
      '//evil.example',
      '//evil.example/environments/13',
      '/\\evil.example/phish',
      '/\t/evil.example/tab',
      '/\n/evil.example',
      '/\r/evil.example',
      '/\u007f/evil.example',
      'javascript:alert(1)',
      '/environments/13\nSet-Cookie: a=b',
      '/environments/13\r\nX: y',
      '/environments/13\0',
      null,
      undefined,
      42,
    ]
    for (const badPath of unsafePaths) {
      store.getState().visit(badPath as string)
    }
    expect(store.getState().tabs).toEqual([{ id: 12, path: '/environments/12' }])
    expect(store.getState().homePath).toBe(DEFAULT_HOME_PATH)

    // activate rejects invalid IDs and IDs that are not currently open.
    store.getState().activate(999)
    store.getState().activate(Number.NaN)
    store.getState().activate(Number.POSITIVE_INFINITY)
    store.getState().activate(0)
    store.getState().activate(-1)
    store.getState().activate(12.5)
    expect(store.getState().active).toBe(12)

    // close ignores invalid or unknown IDs.
    store.getState().close(999)
    store.getState().close(Number.NaN)
    store.getState().close(-1)
    expect(store.getState().tabs).toEqual([{ id: 12, path: '/environments/12' }])
    expect(store.getState().active).toBe(12)

    // closeResource ignores unknown or prototype keys.
    store.getState().visit(RESOURCE_PATHS.datasets)
    store.getState().closeResource('toString' as ResourceId)
    store.getState().closeResource('documents')
    expect(store.getState().resources).toEqual(['datasets'])

    // setAgentOpen ignores non-booleans; toggleNav flips navCollapsed cleanly.
    store.getState().setAgentOpen('true' as unknown as boolean)
    expect(store.getState().agentOpen).toBe(false)
    store.getState().setAgentOpen(true)
    expect(store.getState().agentOpen).toBe(true)
    expect(store.getState().navCollapsed).toBe(true)
    store.getState().toggleNav()
    expect(store.getState().navCollapsed).toBe(false)
    store.getState().toggleNav()
    expect(store.getState().navCollapsed).toBe(true)
  })

  it('uses deterministic neighbor fallback when closing the active tab (right -> left -> Home)', () => {
    const store = useEnvironmentTabsStore
    store.getState().visit('/environments/10')
    store.getState().visit('/environments/20')
    store.getState().visit('/environments/30')
    store.getState().activate(20)

    // Closing middle active tab falls back to its right neighbor (30).
    store.getState().close(20)
    expect(store.getState().tabs.map((t) => t.id)).toEqual([10, 30])
    expect(store.getState().active).toBe(30)

    // Closing rightmost active tab falls back to its left neighbor (10).
    store.getState().close(30)
    expect(store.getState().tabs.map((t) => t.id)).toEqual([10])
    expect(store.getState().active).toBe(10)

    // Closing the final tab falls back to Home (null).
    store.getState().close(10)
    expect(store.getState().tabs).toEqual([])
    expect(store.getState().active).toBeNull()
  })

  it('keeps active tab unchanged when closing an inactive tab', () => {
    const store = useEnvironmentTabsStore
    store.getState().visit('/environments/10')
    store.getState().visit('/environments/20')
    store.getState().visit('/environments/30')
    store.getState().activate(20)

    store.getState().close(10)
    expect(store.getState().tabs.map((t) => t.id)).toEqual([20, 30])
    expect(store.getState().active).toBe(20)
  })

  it('reconcile drops deleted environments, deduplicates, sanitizes bad inputs, and falls back active deterministically', () => {
    const store = useEnvironmentTabsStore
    store.getState().visit('/environments/10')
    store.getState().visit('/environments/20')
    store.getState().visit('/environments/30')
    store.getState().activate(20)

    // Non-array input is safely ignored.
    store.getState().reconcile(null as unknown as Array<{ id: number; name: string }>)
    expect(store.getState().tabs).toHaveLength(3)

    // Active tab 20 was deleted -> falls back to right surviving neighbor (30).
    store.getState().reconcile([
      { id: 10, name: 'North' },
      { id: 30, name: 'South' },
      { id: 30, name: 'Duplicate South' },
      { id: Number.NaN, name: 'Bad' },
      { id: -1, name: 'Negative' },
    ])
    expect(store.getState().tabs).toEqual([
      { id: 10, name: 'North', path: '/environments/10' },
      { id: 30, name: 'South', path: '/environments/30' },
    ])
    expect(store.getState().active).toBe(30)

    // Active tab 30 deleted -> falls back to left surviving neighbor (10).
    store.getState().reconcile([{ id: 10, name: 'North' }])
    expect(store.getState().tabs).toEqual([{ id: 10, name: 'North', path: '/environments/10' }])
    expect(store.getState().active).toBe(10)

    // All remaining environments deleted -> falls back to Home (null).
    store.getState().reconcile([])
    expect(store.getState().tabs).toEqual([])
    expect(store.getState().active).toBeNull()
  })

  it('enforces bounded tab count invariant when opening more than MAX_ENVIRONMENT_TABS', () => {
    const store = useEnvironmentTabsStore
    for (let id = 1; id <= MAX_ENVIRONMENT_TABS + 10; id += 1) {
      store.getState().visit(`/environments/${id}`)
    }

    const { tabs, active } = store.getState()
    expect(tabs).toHaveLength(MAX_ENVIRONMENT_TABS)
    expect(new Set(tabs.map((t) => t.id)).size).toBe(MAX_ENVIRONMENT_TABS)
    expect(active).toBe(MAX_ENVIRONMENT_TABS + 10)
    expect(tabs.some((t) => t.id === active)).toBe(true)
  })

  it('sanitizes corrupt, duplicate, malformed, and out-of-bounds localStorage payloads on rehydrate', async () => {
    const store = useEnvironmentTabsStore

    // 1. Invalid JSON does not crash and still completes hydration.
    window.localStorage.setItem(TABS_STORAGE_KEY, '{not-valid-json')
    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    expect(store.persist.hasHydrated()).toBe(true)
    expect(store.getState().tabs).toEqual([])

    // 2. Valid JSON with non-object root or null state.
    window.localStorage.setItem(TABS_STORAGE_KEY, JSON.stringify({ state: null, version: 0 }))
    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    expect(store.getState().tabs).toEqual([])

    window.localStorage.setItem(TABS_STORAGE_KEY, JSON.stringify('primitive-root'))
    await expect(store.persist.rehydrate()).resolves.toBeUndefined()

    // 3. Valid envelope with corrupt field types, duplicate tabs, unsafe paths, dangling active, and future version.
    window.localStorage.setItem(
      TABS_STORAGE_KEY,
      JSON.stringify({
        state: {
          owner: '  user-42  ',
          tabs: [
            null,
            'junk',
            { id: -5, path: '/environments/-5' },
            { id: 0, path: '/environments/0' },
            { id: 1.5, path: '/environments/1.5' },
            { id: 12, name: 'Valid A', path: '/environments/12/simulations' },
            { id: 12, name: 'Duplicate A', path: '/environments/12/other' },
            { id: 13, name: '   ', path: 'https://evil.example/phish' },
          ],
          resources: ['datasets', 'datasets', 'toString', '__proto__', 'unknown', 123, 'documents'],
          active: 999,
          homePath: '//evil.example/redirect',
          navCollapsed: 'not-a-bool',
          agentOpen: true,
        },
        version: 99,
      }),
    )

    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    const state = store.getState()
    expect(state.owner).toBe('user-42')
    expect(state.tabs).toEqual([
      { id: 12, name: 'Valid A', path: '/environments/12/simulations' },
      { id: 13, path: '/environments/13' },
    ])
    expect(state.resources).toEqual(['datasets', 'documents'])
    expect(state.active).toBeNull()
    expect(state.homePath).toBe(DEFAULT_HOME_PATH)
    expect(state.navCollapsed).toBe(true)
    expect(state.agentOpen).toBe(true)

    // 4. Non-array tabs/resources payloads are coerced safely to empty lists.
    window.localStorage.setItem(
      TABS_STORAGE_KEY,
      JSON.stringify({
        state: { tabs: 'not-an-array', resources: { bad: true }, active: '12', owner: 12345 },
        version: 0,
      }),
    )
    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    expect(store.getState().tabs).toEqual([])
    expect(store.getState().resources).toEqual([])
    expect(store.getState().active).toBeNull()
    expect(store.getState().owner).toBeUndefined()
  })

  it('rejects backslash, control-character, and cross-origin URL bypass paths in visit and localStorage rehydration', async () => {
    const store = useEnvironmentTabsStore
    const bypassPaths = [
      '/\\evil.example/phish',
      '/\t/evil.example/tab',
      '/\n/evil.example',
      '//evil.example',
      'https://evil.example',
    ]

    for (const badPath of bypassPaths) {
      store.getState().visit(badPath)
      expect(store.getState().homePath).toBe(DEFAULT_HOME_PATH)
      expect(store.getState().tabs).toEqual([])
    }

    // Rehydration with backslash and tab bypass payloads in tab paths and homePath.
    window.localStorage.setItem(
      TABS_STORAGE_KEY,
      JSON.stringify({
        state: {
          owner: '1',
          tabs: [
            { id: 14, name: 'Backslash Tab', path: '/\\evil.example/phish' },
            { id: 15, name: 'Tab Control Tab', path: '/\t/evil.example/tab' },
            { id: 16, name: 'Newline Tab', path: '/\n/evil.example' },
            { id: 17, name: 'Protocol Relative Tab', path: '//evil.example' },
            { id: 18, name: 'External URL Tab', path: 'https://evil.example' },
          ],
          resources: [],
          active: 14,
          homePath: '/\\evil.example/phish',
          navCollapsed: true,
          agentOpen: false,
        },
        version: 0,
      }),
    )

    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    expect(store.getState().homePath).toBe(DEFAULT_HOME_PATH)
    expect(store.getState().tabs).toEqual([
      { id: 14, name: 'Backslash Tab', path: '/environments/14' },
      { id: 15, name: 'Tab Control Tab', path: '/environments/15' },
      { id: 16, name: 'Newline Tab', path: '/environments/16' },
      { id: 17, name: 'Protocol Relative Tab', path: '/environments/17' },
      { id: 18, name: 'External URL Tab', path: '/environments/18' },
    ])

    // Rehydration with ASCII tab bypass payload in homePath.
    window.localStorage.setItem(
      TABS_STORAGE_KEY,
      JSON.stringify({
        state: {
          owner: '1',
          tabs: [],
          resources: [],
          active: null,
          homePath: '/\t/evil.example/tab',
          navCollapsed: true,
          agentOpen: false,
        },
        version: 0,
      }),
    )

    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    expect(store.getState().homePath).toBe(DEFAULT_HOME_PATH)
  })

  it('never crashes when localStorage throws SecurityError or QuotaExceededError', async () => {
    const store = useEnvironmentTabsStore

    // QuotaExceededError on setItem
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Quota exceeded', 'QuotaExceededError')
    })
    expect(() => store.getState().visit('/environments/77')).not.toThrow()
    expect(store.getState().tabs).toEqual([{ id: 77, path: '/environments/77' }])

    // SecurityError on getItem / removeItem
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('Access denied', 'SecurityError')
    })
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
      throw new DOMException('Access denied', 'SecurityError')
    })
    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    expect(() => store.persist.clearStorage()).not.toThrow()

    // SecurityError on window.localStorage getter itself
    restoreLocalStorage()
    mockThrowingLocalStorageGetter(new DOMException('Storage disabled', 'SecurityError'))
    expect(() => store.getState().visit('/environments/88')).not.toThrow()
    expect(store.getState().active).toBe(88)
    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
  })

  it('exposes frozen immutable tabs and resources collections', () => {
    const store = useEnvironmentTabsStore
    store.getState().visit('/environments/12')
    store.getState().visit(RESOURCE_PATHS.documents)

    const { tabs, resources } = store.getState()
    expect(Object.isFrozen(tabs)).toBe(true)
    expect(Object.isFrozen(tabs[0])).toBe(true)
    expect(Object.isFrozen(resources)).toBe(true)
    expect(() => {
      tabs.push({ id: 99, path: '/environments/99' })
    }).toThrow(TypeError)
    expect(() => {
      tabs[0].path = '/tampered'
    }).toThrow(TypeError)
  })
})

describe('useWorkspaceStore hardening', () => {
  beforeEach(() => {
    restoreLocalStorage()
    window.localStorage.clear()
    resetWorkspaceStore()
  })

  afterEach(() => {
    restoreLocalStorage()
    window.localStorage.clear()
  })

  it('switches active workspace only to valid existing IDs and ignores invalid/unknown IDs', () => {
    const store = useWorkspaceStore
    const ws1 = makeWorkspace({ id: 10, name: 'North' })
    const ws2 = makeWorkspace({ id: 20, name: 'South' })
    store.getState().setWorkspaces([ws1, ws2])

    expect(store.getState().activeWorkspaceId).toBe(10)
    expect(store.getState().getActiveWorkspace()?.name).toBe('North')

    store.getState().setActiveWorkspace(20)
    expect(store.getState().activeWorkspaceId).toBe(20)
    expect(store.getState().getActiveWorkspace()?.name).toBe('South')

    const invalidIds: unknown[] = [
      999,
      Number.NaN,
      Number.POSITIVE_INFINITY,
      Number.NEGATIVE_INFINITY,
      0,
      -5,
      10.5,
      Number.MAX_SAFE_INTEGER + 1,
      null,
      undefined,
      '10',
    ]
    for (const invalid of invalidIds) {
      store.getState().setActiveWorkspace(invalid as number)
      expect(store.getState().activeWorkspaceId).toBe(20)
    }
  })

  it('deduplicates, sanitizes, and reconciles stale activeWorkspaceId on setWorkspaces', () => {
    const store = useWorkspaceStore
    const ws1 = makeWorkspace({ id: 10, name: 'Primary' })
    const ws1Dup = makeWorkspace({ id: 10, name: 'Duplicate' })
    const ws2 = makeWorkspace({ id: 20, name: 'Secondary', member_count: Number.NaN })
    const invalidEntries: unknown[] = [
      null,
      { id: Number.NaN, name: 'NaN', slug: 'nan', description: null, owner_id: 1, created_at: '', updated_at: '' },
      { id: -2, name: 'Neg', slug: 'neg', description: null, owner_id: 1, created_at: '', updated_at: '' },
      { id: 30, name: '   ', slug: 'empty-name', description: null, owner_id: 1, created_at: '', updated_at: '' },
    ]

    store.getState().setWorkspaces([ws1, ws1Dup, ws2, ...(invalidEntries as Workspace[])])
    expect(store.getState().workspaces.map((w) => w.id)).toEqual([10, 20])
    expect(store.getState().workspaces[0].name).toBe('Primary')
    expect(store.getState().workspaces[1].member_count).toBeUndefined()
    expect(store.getState().activeWorkspaceId).toBe(10)

    // Active workspace stays selected when still present in updated list.
    store.getState().setActiveWorkspace(20)
    store.getState().setWorkspaces([ws1, ws2, makeWorkspace({ id: 30, name: 'Third' })])
    expect(store.getState().activeWorkspaceId).toBe(20)

    // Deleting active workspace 20 cleanly falls back to the first surviving workspace (10).
    store.getState().setWorkspaces([ws1, makeWorkspace({ id: 30, name: 'Third' })])
    expect(store.getState().activeWorkspaceId).toBe(10)
    expect(store.getState().getActiveWorkspace()?.id).toBe(10)

    // Empty workspace list clears activeWorkspaceId to null (never dangling), and switching stays null.
    store.getState().setWorkspaces([])
    expect(store.getState().workspaces).toEqual([])
    expect(store.getState().activeWorkspaceId).toBeNull()
    expect(store.getState().getActiveWorkspace()).toBeNull()
    store.getState().setActiveWorkspace(10)
    expect(store.getState().activeWorkspaceId).toBeNull()

    // Non-array runtime input does not crash or corrupt current state.
    store.getState().setWorkspaces([ws1])
    store.getState().setWorkspaces('corrupt' as unknown as Workspace[])
    expect(store.getState().workspaces.map((w) => w.id)).toEqual([10])
    expect(store.getState().activeWorkspaceId).toBe(10)
  })

  it('protects store state from external mutation of input arrays and objects', () => {
    const store = useWorkspaceStore
    const inputWorkspace = makeWorkspace({ id: 5, name: 'Original' })
    const inputList = [inputWorkspace]

    store.getState().setWorkspaces(inputList)

    // Mutate caller-owned objects after passing them in.
    inputWorkspace.name = 'Mutated Outside'
    inputList.push(makeWorkspace({ id: 6, name: 'Injected' }))

    expect(store.getState().workspaces).toHaveLength(1)
    expect(store.getState().workspaces[0].name).toBe('Original')

    // Exposed collection and items are frozen.
    const exposed = store.getState().workspaces
    expect(Object.isFrozen(exposed)).toBe(true)
    expect(Object.isFrozen(exposed[0])).toBe(true)
    expect(() => {
      exposed.push(makeWorkspace({ id: 9, name: 'Direct Push' }))
    }).toThrow(TypeError)
    expect(() => {
      exposed[0].name = 'Direct Mutation'
    }).toThrow(TypeError)
  })

  it('recovers cleanly from corrupt, null, primitive, duplicate, and stale localStorage payloads on rehydrate', async () => {
    const store = useWorkspaceStore

    // 1. Invalid JSON falls back to default workspace without crashing.
    window.localStorage.setItem(WORKSPACE_STORAGE_KEY, '{broken-json')
    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    expect(store.getState().workspaces).toHaveLength(1)
    expect(store.getState().activeWorkspaceId).toBe(1)

    // 2. Null persisted state (previously threw TypeError in merge!).
    window.localStorage.setItem(WORKSPACE_STORAGE_KEY, JSON.stringify({ state: null, version: 0 }))
    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    expect(store.getState().workspaces).toHaveLength(1)
    expect(store.getState().activeWorkspaceId).toBe(1)

    // 3. String "workspaces" (truthy .length previously bypassed guard and crashed .find!).
    window.localStorage.setItem(
      WORKSPACE_STORAGE_KEY,
      JSON.stringify({ state: { workspaces: 'corrupt-string', activeWorkspaceId: 1 }, version: 0 }),
    )
    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    expect(Array.isArray(store.getState().workspaces)).toBe(true)
    expect(store.getState().activeWorkspaceId).toBe(1)

    // 4. Stale activeWorkspaceId + duplicate workspaces + malformed entries + future version.
    window.localStorage.setItem(
      WORKSPACE_STORAGE_KEY,
      JSON.stringify({
        state: {
          activeWorkspaceId: 999,
          workspaces: [
            null,
            { id: -1, name: 'Bad', slug: 'bad', description: null, owner_id: 1, created_at: '', updated_at: '' },
            makeWorkspace({ id: 7, name: 'District Lab' }),
            makeWorkspace({ id: 7, name: 'Duplicate Lab' }),
            makeWorkspace({ id: 8, name: 'Harbour Lab' }),
          ],
        },
        version: 42,
      }),
    )
    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    expect(store.getState().workspaces.map((w) => w.id)).toEqual([7, 8])
    expect(store.getState().workspaces[0].name).toBe('District Lab')
    expect(store.getState().activeWorkspaceId).toBe(7)
    expect(store.getState().getActiveWorkspace()?.name).toBe('District Lab')

    // 5. Valid persisted activeWorkspaceId matching an existing workspace is preserved.
    window.localStorage.setItem(
      WORKSPACE_STORAGE_KEY,
      JSON.stringify({
        state: {
          activeWorkspaceId: 8,
          workspaces: [makeWorkspace({ id: 7, name: 'District Lab' }), makeWorkspace({ id: 8, name: 'Harbour Lab' })],
        },
        version: 0,
      }),
    )
    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    expect(store.getState().activeWorkspaceId).toBe(8)
    expect(store.getState().getActiveWorkspace()?.name).toBe('Harbour Lab')
  })

  it('never crashes when localStorage throws SecurityError or QuotaExceededError', async () => {
    const store = useWorkspaceStore

    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Quota exceeded', 'QuotaExceededError')
    })
    expect(() => store.getState().setWorkspaces([makeWorkspace({ id: 42, name: 'Quota Safe' })])).not.toThrow()
    expect(store.getState().activeWorkspaceId).toBe(42)

    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('Blocked', 'SecurityError')
    })
    await expect(store.persist.rehydrate()).resolves.toBeUndefined()
    expect(store.getState().activeWorkspaceId).toBe(1)

    restoreLocalStorage()
    mockThrowingLocalStorageGetter(new DOMException('Storage disabled', 'SecurityError'))
    expect(() => store.getState().setWorkspaces([makeWorkspace({ id: 55, name: 'Memory Only' })])).not.toThrow()
    expect(store.getState().activeWorkspaceId).toBe(55)
    expect(() => store.persist.clearStorage()).not.toThrow()
  })
})
