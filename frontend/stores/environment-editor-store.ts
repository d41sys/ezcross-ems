'use client'
import { create } from 'zustand'

export interface EnvironmentEditorState {
  selectedLecId: number | null
  selectedBuildingId: number | null
  setSelectedLecId: (id: number | null) => void
  setSelectedBuildingId: (id: number | null) => void
  closeAll: () => void
}

function isValidEntityId(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

export const useEnvironmentEditorStore = create<EnvironmentEditorState>((set) => ({
  selectedLecId: null,
  selectedBuildingId: null,
  setSelectedLecId: (id) =>
    set((state) => {
      if (id === null) {
        return state.selectedLecId === null && state.selectedBuildingId === null
          ? state
          : { selectedLecId: null, selectedBuildingId: null }
      }
      if (!isValidEntityId(id)) return state
      if (state.selectedLecId === id && state.selectedBuildingId === null) return state
      return { selectedLecId: id, selectedBuildingId: null }
    }),
  setSelectedBuildingId: (id) =>
    set((state) => {
      if (id === null) {
        return state.selectedBuildingId === null ? state : { selectedBuildingId: null }
      }
      if (!isValidEntityId(id)) return state
      if (state.selectedBuildingId === id) return state
      return { selectedBuildingId: id }
    }),
  closeAll: () =>
    set((state) =>
      state.selectedLecId === null && state.selectedBuildingId === null
        ? state
        : { selectedLecId: null, selectedBuildingId: null },
    ),
}))
