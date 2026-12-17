'use client'
import { create } from 'zustand'
import { createJSONStorage, persist, type StateStorage } from 'zustand/middleware'
import type { Workspace } from '@/types/workspace'

const DEFAULT_WORKSPACE: Readonly<Workspace> = Object.freeze({
  id: 1,
  name: 'My Workspace',
  slug: 'my-workspace',
  description: null,
  owner_id: 1,
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:00:00Z',
  member_count: 1,
})

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isPositiveSafeInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

function isNonNegativeSafeInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

function freezeObject<T extends object>(value: T): T {
  Object.freeze(value)
  return value
}

function freezeList<T>(items: T[]): T[] {
  Object.freeze(items)
  return items
}

function createDefaultWorkspaces(): Workspace[] {
  return freezeList([freezeObject({ ...DEFAULT_WORKSPACE })])
}

function sanitizeWorkspace(raw: unknown): Workspace | null {
  if (!isRecord(raw)) return null
  if (!isPositiveSafeInteger(raw.id)) return null
  if (typeof raw.name !== 'string' || raw.name.trim().length === 0) return null
  if (typeof raw.slug !== 'string') return null
  if (!isNonNegativeSafeInteger(raw.owner_id)) return null

  const workspace: Workspace = {
    id: raw.id,
    name: raw.name,
    slug: raw.slug,
    description: typeof raw.description === 'string' ? raw.description : null,
    owner_id: raw.owner_id,
    created_at: typeof raw.created_at === 'string' ? raw.created_at : '',
    updated_at: typeof raw.updated_at === 'string' ? raw.updated_at : '',
  }
  if (isNonNegativeSafeInteger(raw.member_count)) {
    workspace.member_count = raw.member_count
  }
  return freezeObject(workspace)
}

function sanitizeWorkspaces(raw: unknown): Workspace[] {
  if (!Array.isArray(raw)) return freezeList([])
  const seen = new Set<number>()
  const result: Workspace[] = []
  for (const item of raw) {
    const clean = sanitizeWorkspace(item)
    if (!clean || seen.has(clean.id)) continue
    seen.add(clean.id)
    result.push(clean)
  }
  return freezeList(result)
}

function resolveActiveWorkspaceId(candidate: unknown, workspaces: Workspace[]): number | null {
  if (workspaces.length === 0) return null
  if (isPositiveSafeInteger(candidate) && workspaces.some((w) => w.id === candidate)) {
    return candidate
  }
  return workspaces[0].id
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
        // Ignore QuotaExceededError / SecurityError so workspace updates never crash.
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

export interface WorkspaceStore {
  activeWorkspaceId: number | null
  workspaces: Workspace[]
  /** True once real workspaces have been synced from the API (prevents speculative fetches on synthetic default ID 1). */
  synced: boolean
  setActiveWorkspace: (id: number) => void
  setWorkspaces: (workspaces: Workspace[]) => void
  getActiveWorkspace: () => Workspace | null
}

export const useWorkspaceStore = create<WorkspaceStore>()(
  persist(
    (set, get) => ({
      activeWorkspaceId: DEFAULT_WORKSPACE.id,
      workspaces: createDefaultWorkspaces(),
      synced: false,
      setActiveWorkspace: (id) =>
        set((state) => {
          if (!isPositiveSafeInteger(id)) return state
          if (!state.workspaces.some((w) => w.id === id)) return state
          if (state.activeWorkspaceId === id) return state
          return { activeWorkspaceId: id }
        }),
      setWorkspaces: (workspaces) =>
        set((state) => {
          if (!Array.isArray(workspaces)) return state
          const sanitized = sanitizeWorkspaces(workspaces)
          const nextActiveId = resolveActiveWorkspaceId(state.activeWorkspaceId, sanitized)
          return { workspaces: sanitized, activeWorkspaceId: nextActiveId, synced: true }
        }),
      getActiveWorkspace: () => {
        const { activeWorkspaceId, workspaces } = get()
        if (!isPositiveSafeInteger(activeWorkspaceId) || !Array.isArray(workspaces)) return null
        return workspaces.find((w) => w.id === activeWorkspaceId) ?? null
      },
    }),
    {
      name: 'digires-workspace',
      storage: createJSONStorage(createSafeLocalStorage),
      partialize: (state) => ({
        activeWorkspaceId: state.activeWorkspaceId,
        workspaces: state.workspaces,
      }),
      migrate: (persistedState) => persistedState,
      merge: (persisted, current) => {
        if (!isRecord(persisted)) {
          return { ...current, workspaces: createDefaultWorkspaces(), activeWorkspaceId: DEFAULT_WORKSPACE.id }
        }
        const sanitized = sanitizeWorkspaces(persisted.workspaces)
        if (sanitized.length === 0) {
          return { ...current, workspaces: createDefaultWorkspaces(), activeWorkspaceId: DEFAULT_WORKSPACE.id }
        }
        return {
          ...current,
          workspaces: sanitized,
          activeWorkspaceId: resolveActiveWorkspaceId(persisted.activeWorkspaceId, sanitized),
        }
      },
    },
  ),
)
