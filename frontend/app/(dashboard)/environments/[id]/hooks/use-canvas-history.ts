'use client'

import { useCallback, useRef, useState } from 'react'
import type { XYPosition } from '@xyflow/react'
import type { SystemConfig } from '@/components/energy-system/energy-system-flow'

export interface HistoryGridPositionsTransition {
  before: Record<string, XYPosition>
  after: Record<string, XYPosition>
}

interface HistoryEntry {
  config: SystemConfig
  gridPositions?: HistoryGridPositionsTransition
}

export interface CanvasHistory {
  config: SystemConfig | null
  setConfig: React.Dispatch<React.SetStateAction<SystemConfig | null>>
  /** Apply an immutable update to config, pushing the previous value onto the undo stack. */
  commitConfigUpdate: (
    updater: (prev: SystemConfig) => SystemConfig,
    options?: { skipHistory?: boolean; gridPositions?: HistoryGridPositionsTransition },
  ) => void
  /** Undoes the latest history entry and returns any associated grid position snapshot to restore. */
  handleUndo: () => Record<string, XYPosition> | null
  /** Redoes the latest undone entry and returns any associated grid position snapshot to restore. */
  handleRedo: () => Record<string, XYPosition> | null
  canUndo: boolean
  canRedo: boolean
  /** Replace config and clear both history stacks (used on load / import). */
  resetHistory: (next: SystemConfig | null) => void
}

/**
 * Owns the editor `SystemConfig` plus its undo/redo stacks (including optional
 * synchronized schematic grid-position snapshots attached to layout steps).
 */
export function useCanvasHistory(initialConfig: SystemConfig | null): CanvasHistory {
  const [config, setConfigState] = useState<SystemConfig | null>(initialConfig)
  const currentConfigRef = useRef<SystemConfig | null>(initialConfig)
  const undoStackRef = useRef<HistoryEntry[]>([])
  const redoStackRef = useRef<HistoryEntry[]>([])
  // Stack depths mirrored into state so `canUndo`/`canRedo` stay render-safe.
  const [stackSizes, setStackSizes] = useState({ undo: 0, redo: 0 })

  const syncStackSizes = useCallback(() => {
    setStackSizes({ undo: undoStackRef.current.length, redo: redoStackRef.current.length })
  }, [])

  const setConfig: React.Dispatch<React.SetStateAction<SystemConfig | null>> = useCallback(
    (action) => {
      const next =
        typeof action === 'function' ? action(currentConfigRef.current) : action
      currentConfigRef.current = next
      setConfigState(next)
    },
    [],
  )

  const commitConfigUpdate = useCallback(
    (
      updater: (prev: SystemConfig) => SystemConfig,
      options?: { skipHistory?: boolean; gridPositions?: HistoryGridPositionsTransition },
    ) => {
      const prev = currentConfigRef.current
      if (!prev) return
      const next = updater(prev)
      if (!options?.gridPositions && JSON.stringify(next) === JSON.stringify(prev)) {
        return
      }
      if (!options?.skipHistory) {
        undoStackRef.current.push({
          config: prev,
          ...(options?.gridPositions ? { gridPositions: options.gridPositions } : {}),
        })
        redoStackRef.current = []
      }
      currentConfigRef.current = next
      setConfigState(next)
      syncStackSizes()
    },
    [syncStackSizes],
  )

  const handleUndo = useCallback((): Record<string, XYPosition> | null => {
    const current = currentConfigRef.current
    if (undoStackRef.current.length === 0 || !current) return null
    const entry = undoStackRef.current.pop()
    if (!entry) return null
    redoStackRef.current.push({
      config: current,
      ...(entry.gridPositions ? { gridPositions: entry.gridPositions } : {}),
    })
    currentConfigRef.current = entry.config
    setConfigState(entry.config)
    syncStackSizes()
    return entry.gridPositions ? entry.gridPositions.before : null
  }, [syncStackSizes])

  const handleRedo = useCallback((): Record<string, XYPosition> | null => {
    const current = currentConfigRef.current
    if (redoStackRef.current.length === 0 || !current) return null
    const entry = redoStackRef.current.pop()
    if (!entry) return null
    undoStackRef.current.push({
      config: current,
      ...(entry.gridPositions ? { gridPositions: entry.gridPositions } : {}),
    })
    currentConfigRef.current = entry.config
    setConfigState(entry.config)
    syncStackSizes()
    return entry.gridPositions ? entry.gridPositions.after : null
  }, [syncStackSizes])

  const resetHistory = useCallback((next: SystemConfig | null) => {
    undoStackRef.current = []
    redoStackRef.current = []
    currentConfigRef.current = next
    setConfigState(next)
    syncStackSizes()
  }, [syncStackSizes])

  return {
    config,
    setConfig,
    commitConfigUpdate,
    handleUndo,
    handleRedo,
    canUndo: stackSizes.undo > 0,
    canRedo: stackSizes.redo > 0,
    resetHistory,
  }
}
