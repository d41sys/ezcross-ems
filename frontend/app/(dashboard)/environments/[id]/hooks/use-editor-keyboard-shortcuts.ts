'use client'

import { useEffect, useRef } from 'react'

interface EditorKeyboardHandlers {
  onEscape: () => void
  onDelete: (selectedNodeId: string) => void
  onUndo: () => void
  onRedo: () => void
  selectedNodeId: string | null
}

/**
 * Global editor keyboard shortcuts: Escape (clear selection/menu), Delete/Backspace
 * (remove selected node), Cmd/Ctrl+Z (undo), Cmd/Ctrl+Y or Shift+Z (redo).
 *
 * Handlers are read through a ref so the listener stays subscribed once while
 * always invoking the latest callbacks — no re-subscription churn per render.
 */
export function useEditorKeyboardShortcuts(handlers: EditorKeyboardHandlers): void {
  const handlersRef = useRef(handlers)
  useEffect(() => {
    handlersRef.current = handlers
  })

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      const target = event.target as HTMLElement
      if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable) return

      const current = handlersRef.current

      if (event.key === 'Escape') {
        current.onEscape()
        return
      }

      if ((event.key === 'Delete' || event.key === 'Backspace') && current.selectedNodeId) {
        event.preventDefault()
        current.onDelete(current.selectedNodeId)
        return
      }

      if ((event.metaKey || event.ctrlKey) && event.key === 'z' && !event.shiftKey) {
        event.preventDefault()
        current.onUndo()
        return
      }

      if ((event.metaKey || event.ctrlKey) && (event.key === 'y' || (event.key === 'z' && event.shiftKey))) {
        event.preventDefault()
        current.onRedo()
        return
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [])
}
