'use client'

import { useEffect, useRef, type RefObject } from 'react'

const FOCUSABLE = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'textarea:not([disabled])',
  'select:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
  '[contenteditable]:not([contenteditable="false"])',
].join(',')

export interface UseFocusTrapOptions {
  /**
   * When provided, this element receives focus on open instead of the first
   * focusable element inside the container. Accepts a ref object or a function
   * returning an HTMLElement | null.
   */
  initialFocus?: RefObject<HTMLElement | null> | (() => HTMLElement | null)
}

function isFocusableElement(el: HTMLElement, container: HTMLElement): boolean {
  if (el.hasAttribute('hidden')) return false
  if (el.closest('[hidden], [inert], [aria-hidden="true"]')) return false
  if (el.matches(':disabled')) return false
  if (typeof window !== 'undefined') {
    const ownStyle = window.getComputedStyle(el)
    if (ownStyle.display === 'none' || ownStyle.visibility === 'hidden') {
      return false
    }
    let ancestor: HTMLElement | null = el.parentElement
    while (ancestor) {
      const ancestorStyle = window.getComputedStyle(ancestor)
      if (ancestorStyle.display === 'none') return false
      if (ancestorStyle.visibility === 'hidden' && el.style.visibility !== 'visible') {
        return false
      }
      if (ancestor === container) break
      ancestor = ancestor.parentElement
    }
  }
  return true
}

function getFocusableElements(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(el =>
    isFocusableElement(el, container),
  )
}

/**
 * Traps keyboard focus inside `containerRef` while `open` is true.
 * Auto-focuses the `initialFocus` target or the first focusable element
 * inside the container on open, wraps Shift+Tab / Tab cycling across all
 * focusable controls (including form inputs), and restores focus on close
 * or unmount while open.
 * Returns a stable `containerRef` to attach.
 */
export function useFocusTrap<T extends HTMLElement = HTMLDivElement>(
  open: boolean,
  options?: UseFocusTrapOptions,
): RefObject<T | null> {
  const containerRef = useRef<T | null>(null)
  const previousRef = useRef<HTMLElement | null>(null)
  const pendingRestoreTargetRef = useRef<HTMLElement | null>(null)
  const restoreRafRef = useRef<number | null>(null)
  const initialFocusRef = useRef(options?.initialFocus)

  // Keep latest initialFocus without re-running the open-focus effect on inline options
  useEffect(() => {
    initialFocusRef.current = options?.initialFocus
  }, [options?.initialFocus])

  // Manage focus entry on open and focus restoration on close or unmount-while-open
  useEffect(() => {
    if (!open) return

    if (restoreRafRef.current !== null) {
      cancelAnimationFrame(restoreRafRef.current)
      restoreRafRef.current = null
      previousRef.current = pendingRestoreTargetRef.current
      pendingRestoreTargetRef.current = null
    } else {
      previousRef.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null
    }

    // Defer to next frame so dialog content has finished mounting
    const openRaf = requestAnimationFrame(() => {
      const el = containerRef.current
      if (!el) return
      const initialFocus = initialFocusRef.current
      const explicitTarget =
        typeof initialFocus === 'function'
          ? initialFocus()
          : (initialFocus?.current ?? null)
      const target = explicitTarget ?? getFocusableElements(el)[0] ?? null
      target?.focus()
    })

    return () => {
      cancelAnimationFrame(openRaf)
      const prev = previousRef.current
      previousRef.current = null
      if (prev && prev.isConnected && typeof prev.focus === 'function') {
        pendingRestoreTargetRef.current = prev
        restoreRafRef.current = requestAnimationFrame(() => {
          restoreRafRef.current = null
          pendingRestoreTargetRef.current = null
          if (prev.isConnected) {
            prev.focus()
          }
        })
      }
    }
  }, [open])

  // Trap Tab / Shift+Tab inside the dialog container
  useEffect(() => {
    if (!open) return
    function handleFocusTrapKeydown(e: KeyboardEvent) {
      if (e.key !== 'Tab') return
      const container = containerRef.current
      if (!container) return
      const focusable = getFocusableElements(container)
      if (focusable.length === 0) {
        e.preventDefault()
        return
      }
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      const active =
        document.activeElement instanceof HTMLElement ? document.activeElement : null
      if (e.shiftKey) {
        if (
          active === first ||
          active === container ||
          !active ||
          !container.contains(active)
        ) {
          e.preventDefault()
          last.focus()
        }
      } else {
        if (active === last || !active || !container.contains(active)) {
          e.preventDefault()
          first.focus()
        }
      }
    }
    document.addEventListener('keydown', handleFocusTrapKeydown)
    return () => document.removeEventListener('keydown', handleFocusTrapKeydown)
  }, [open])

  return containerRef
}
