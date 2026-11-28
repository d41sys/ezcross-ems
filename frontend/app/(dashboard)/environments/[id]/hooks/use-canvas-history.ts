'use client'

import { useCallback, useRef, useState } from 'react'
import type { SystemConfig } from '@/components/energy-system/energy-system-flow'

export interface CanvasHistory {
  config: SystemConfig | null
  setConfig: React.Dispatch<React.SetStateAction<SystemConfig | null>>
  /** Apply an immutable update to config, pushing the previous value onto the undo stack. */
  commitConfigUpdate: (
    updater: (prev: SystemConfig) => SystemConfig,
    options?: { skipHistory?: boolean },
  ) => void
  handleUndo: () => void
  handleRedo: () => void
  canUndo: boolean
  canRedo: boolean
  /** Replace config and clear both history stacks (used on load / import). */
  resetHistory: (next: SystemConfig | null) => void
}

/**
 * Owns the editor `SystemConfig` plus its undo/redo stacks.
 *
 * History is tracked with refs (mutation-free snapshots) and surfaced through a
 * version counter so callers re-render when the stacks change.
 */
export function useCanvasHistory(initialConfig: SystemConfig | null): CanvasHistory {
  const [config, setConfig] = useState<SystemConfig | null>(initialConfig)
  const undoStackRef = useRef<SystemConfig[]>([])
  const redoStackRef = useRef<SystemConfig[]>([])
  const applyingHistoryRef = useRef(false)
  // Stack depths mirrored into state so `canUndo`/`canRedo` stay render-safe.
  const [stackSizes, setStackSizes] = useState({ undo: 0, redo: 0 })

  const syncStackSizes = useCallback(() => {
    setStackSizes({ undo: undoStackRef.current.length, redo: redoStackRef.current.length })
  }, [])

  const commitConfigUpdate = useCallback(
    (updater: (prev: SystemConfig) => SystemConfig, options?: { skipHistory?: boolean }) => {
      setConfig((prev) => {
        if (!prev) return prev
        const next = updater(prev)
        if (JSON.stringify(next) === JSON.stringify(prev)) return prev
        if (!options?.skipHistory && !applyingHistoryRef.current) {
          undoStackRef.current.push(prev)
          redoStackRef.current = []
        }
        return next
      })
      syncStackSizes()
    },
    [syncStackSizes],
  )

  const handleUndo = useCallback(() => {
    setConfig((current) => {
      if (undoStackRef.current.length === 0 || !current) return current
      const previous = undoStackRef.current.pop()
      if (!previous) return current
      redoStackRef.current.push(current)
      applyingHistoryRef.current = true
      queueMicrotask(() => {
        applyingHistoryRef.current = false
      })
      return previous
    })
    syncStackSizes()
  }, [syncStackSizes])

  const handleRedo = useCallback(() => {
    setConfig((current) => {
      if (redoStackRef.current.length === 0 || !current) return current
      const next = redoStackRef.current.pop()
      if (!next) return current
      undoStackRef.current.push(current)
      applyingHistoryRef.current = true
      queueMicrotask(() => {
        applyingHistoryRef.current = false
      })
      return next
    })
    syncStackSizes()
  }, [syncStackSizes])

  const resetHistory = useCallback((next: SystemConfig | null) => {
    undoStackRef.current = []
    redoStackRef.current = []
    setConfig(next)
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
