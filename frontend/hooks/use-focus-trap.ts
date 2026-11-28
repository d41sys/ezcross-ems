'use client'

import { useCallback, useEffect, useRef, type RefObject } from 'react'

const FOCUSABLE =
  'a[href],button:not([disabled]),input:not([disabled]),textarea:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex="-1"])'

export interface UseFocusTrapOptions {
  /**
   * When provided, this element receives focus on open instead of the first
   * focusable element inside the container. Accepts a ref object or a function
   * returning an HTMLElement | null.
   */
  initialFocus?: RefObject<HTMLElement | null> | (() => HTMLElement | null)
}

/**
 * Traps keyboard focus inside `containerRef` while `open` is true.
 * Auto-focuses the `initialFocus` target or the first focusable element
 * inside the container on open. Wraps Shift+Tab / Tab cycling.
 * Returns a stable `containerRef` to attach.
 */
export function useFocusTrap<T extends HTMLElement = HTMLDivElement>(
  open: boolean,
  options?: UseFocusTrapOptions,
): RefObject<T | null> {
  const containerRef = useRef<T | null>(null)
  const previousRef = useRef<HTMLElement | null>(null)

  // Store the element that had focus before the trap activated
  useEffect(() => {
    if (open) {
      previousRef.current = document.activeElement as HTMLElement | null
    }
  }, [open])

  // Resolve the initialFocus target
  const getInitialFocus = useCallback((): HTMLElement | null => {
    if (!options?.initialFocus) return null
    if (typeof options.initialFocus === 'function') {
      return options.initialFocus()
    }
    return options.initialFocus.current ?? null
  }, [options])

  // Focus the initialFocus target or the first focusable element inside the container
  useEffect(() => {
    if (!open) return
    const el = containerRef.current
    if (!el) return
    // Defer to next frame so Radix Content has finished mounting
    const raf = requestAnimationFrame(() => {
      const target = getInitialFocus() ?? el.querySelector<HTMLElement>(FOCUSABLE)
      target?.focus()
    })
    return () => cancelAnimationFrame(raf)
  }, [open, getInitialFocus])

  // Trap Tab / Shift+Tab and handle Escape
  const handleKeyDown = useCallback(
    (e: KeyboardEvent) => {
      // Guard: skip typing targets so keyboard shortcuts don't interfere
      const target = e.target as HTMLElement
      if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable) return
      if (e.key === 'Escape') {
        // Let Radix onOpenChange handle Escape (it calls onOpenChange(false))
        return
      }
      if (e.key !== 'Tab') return
      const container = containerRef.current
      if (!container) return
      const focusable = Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE))
      if (focusable.length === 0) return
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      const active = document.activeElement as HTMLElement | null
      if (e.shiftKey) {
        if (active === first || !container.contains(active)) {
          e.preventDefault()
          last.focus()
        }
      } else {
        if (active === last || !container.contains(active)) {
          e.preventDefault()
          first.focus()
        }
      }
    },
    [],
  )

  useEffect(() => {
    if (!open) return
    function handleFocusTrapKeydown(e: KeyboardEvent) {
      // Guard: skip typing targets
      const target = e.target as HTMLElement
      if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable) return
      if (e.key !== 'Tab') return
      const container = containerRef.current
      if (!container) return
      const focusable = Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE))
      if (focusable.length === 0) return
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      const active = document.activeElement as HTMLElement | null
      if (e.shiftKey) {
        if (active === first || !container.contains(active)) {
          e.preventDefault()
          last.focus()
        }
      } else {
        if (active === last || !container.contains(active)) {
          e.preventDefault()
          first.focus()
        }
      }
    }
    document.addEventListener('keydown', handleFocusTrapKeydown)
    return () => document.removeEventListener('keydown', handleFocusTrapKeydown)
  }, [open])

  // Restore focus to the previously focused element on close
  useEffect(() => {
    return () => {
      const prev = previousRef.current
      if (prev && typeof prev.focus === 'function') {
        // Defer so the dialog DOM is fully removed first
        requestAnimationFrame(() => {
          prev!.focus()
        })
      }
    }
  }, [])

  return containerRef
}
