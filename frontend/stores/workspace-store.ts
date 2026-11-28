'use client'
import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import type { Workspace } from '@/types/workspace'

const DEFAULT_WORKSPACES: Workspace[] = [
  {
    id: 1,
    name: 'My Workspace',
    slug: 'my-workspace',
    description: null,
    owner_id: 1,
    created_at: '2024-01-01T00:00:00Z',
    updated_at: '2024-01-01T00:00:00Z',
    member_count: 1,
  },
]

interface WorkspaceStore {
  activeWorkspaceId: number | null
  workspaces: Workspace[]
  setActiveWorkspace: (id: number) => void
  setWorkspaces: (workspaces: Workspace[]) => void
  getActiveWorkspace: () => Workspace | null
}

export const useWorkspaceStore = create<WorkspaceStore>()(
  persist(
    (set, get) => ({
      activeWorkspaceId: 1,
      workspaces: DEFAULT_WORKSPACES,
      setActiveWorkspace: (id) => set({ activeWorkspaceId: id }),
      setWorkspaces: (workspaces) => set({ workspaces }),
      getActiveWorkspace: () => {
        const { activeWorkspaceId, workspaces } = get()
        return workspaces.find((w) => w.id === activeWorkspaceId) ?? null
      },
    }),
    {
      name: 'digires-workspace',
      merge: (persisted, current) => {
        const state = persisted as Partial<WorkspaceStore>
        if (!state.workspaces?.length) {
          return { ...current, workspaces: DEFAULT_WORKSPACES, activeWorkspaceId: 1 }
        }
        return { ...current, ...state }
      },
    },
  ),
)
