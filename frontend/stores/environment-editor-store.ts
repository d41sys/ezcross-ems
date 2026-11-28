import { create } from 'zustand'

interface EnvironmentEditorState {
  selectedLecId: number | null
  selectedBuildingId: number | null
  setSelectedLecId: (id: number | null) => void
  setSelectedBuildingId: (id: number | null) => void
  closeAll: () => void
}

export const useEnvironmentEditorStore = create<EnvironmentEditorState>((set) => ({
  selectedLecId: null,
  selectedBuildingId: null,
  setSelectedLecId: (id) => set({ selectedLecId: id, selectedBuildingId: null }),
  setSelectedBuildingId: (id) => set({ selectedBuildingId: id }),
  closeAll: () => set({ selectedLecId: null, selectedBuildingId: null }),
}))
