'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'

export interface SlidingHighlightProps {
  /**
   * Attribute-driven lists (Radix menus, Select, cmdk): selector of the one active item,
   * e.g. `[data-highlighted]`. Re-evaluated whenever item attributes or children change.
   */
  active?: string
  /**
   * Pointer-driven lists (table rows, plain buttons): selector of the items. The item under
   * the pointer, or holding keyboard focus, is active.
   *
   * With `active` as well, the box rests on the active item, moves to the hovered or focused one and
   * returns; it carries `data-resting` while it rests, so `className` can give the two states their colours.
   */
  items?: string
  /** Shrink the box inside each item (px), e.g. to keep a tab's underline uncovered. */
  inset?: { top?: number; right?: number; bottom?: number; left?: number }
  /** Colour/radius of the box. */
  className?: string
}

/** Item attributes that can move the active item. */
const WATCHED = ['data-highlighted', 'data-selected', 'data-state', 'data-disabled', 'aria-current', 'hidden']

/** Offset of `el` inside `container`'s content box, ignoring transforms and scroll. */
function offsetWithin(el: HTMLElement, container: HTMLElement) {
  let x = 0
  let y = 0
  let node: HTMLElement | null = el
  while (node && node !== container) {
    x += node.offsetLeft
    y += node.offsetTop
    node = node.offsetParent as HTMLElement | null
  }
  return node === container ? { x, y } : null
}

/**
 * One shared hover/selection box that glides between the rows of a list instead of each
 * row snapping its own background on and off.
 *
 * Render it as the FIRST child of the list container. The container must be
 * `relative isolate`: the box sits at `z-index: -1` inside that stacking context, so it paints
 * above the container background but under every row (and under row backgrounds such as a
 * selected state). Rows must not paint their own hover background.
 *
 * A list nested in another one that has its own box marks its container `data-highlight-scope`,
 * so the outer box leaves those rows alone.
 */
export function SlidingHighlight({ active, items, inset, className }: SlidingHighlightProps) {
  const ref = React.useRef<HTMLSpanElement>(null)
  const top = inset?.top ?? 0
  const right = inset?.right ?? 0
  const bottom = inset?.bottom ?? 0
  const left = inset?.left ?? 0

  React.useLayoutEffect(() => {
    const box = ref.current
    const container = box?.parentElement
    if (!box || !container) return

    const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false
    let shown = false
    let hideTimer: number | undefined
    // A resize caused by the list re-rendering (e.g. a pagination window shifting) should still
    // slide; only a bare resize (window, sidebar) jumps.
    let lastMutation = 0
    let pointerItem: HTMLElement | null = null
    let focusItem: HTMLElement | null = null

    const current = () => {
      if (pointerItem?.isConnected) return pointerItem
      if (focusItem?.isConnected) return focusItem
      if (active) {
        const el = container.querySelector<HTMLElement>(active)
        const scope = el?.closest('[data-highlight-scope]')
        if (el && (!scope || scope.contains(container))) return el
      }
      return null
    }

    const hide = () => {
      box.style.opacity = '0'
      shown = false
      // Pointer-driven lists go back to zero observers until the next hover/focus.
      if (!active) {
        mutations?.disconnect()
        resize?.disconnect()
        mutations = null
        resize = null
      }
    }

    let mutations: MutationObserver | null = null
    let resize: ResizeObserver | null = null
    function watch() {
      if (!mutations) {
        mutations = new MutationObserver(() => {
          lastMutation = performance.now()
          place()
        })
        mutations.observe(container!, { subtree: true, childList: true, attributes: true, attributeFilter: WATCHED })
      }
      if (!resize && shown && typeof ResizeObserver !== 'undefined') {
        resize = new ResizeObserver(() => place(Boolean(active) && performance.now() - lastMutation < 150))
        resize.observe(container!)
      }
    }

    let lastItem: HTMLElement | null = null
    const place = (slide = true) => {
      const item = current()
      const pos = item ? offsetWithin(item, container) : null
      if (!item || !pos) {
        // Crossing the gap between two rows briefly clears the active item (Radix menus
        // un-highlight on pointer leave). Wait a beat so the box slides instead of blinking.
        if (shown && hideTimer === undefined) hideTimer = window.setTimeout(() => {
          hideTimer = undefined
          hide()
        }, 60)
        return
      }
      window.clearTimeout(hideTimer)
      hideTimer = undefined
      // First placement (and resizes) jump into position; later moves glide on the GPU compositor.
      box.style.transitionProperty =
        reduceMotion ? 'none' : shown && (slide || item !== lastItem) ? 'transform, width, height, opacity, background-color' : 'opacity'
      box.style.transitionDuration = reduceMotion ? '0ms' : '160ms'
      box.style.transitionTimingFunction = 'cubic-bezier(0.2, 0, 0, 1)'
      box.style.willChange = 'transform, opacity'
      box.style.transform = `translate3d(${pos.x + left}px, ${pos.y + top}px, 0)`
      box.style.width = `${item.offsetWidth - left - right}px`
      box.style.height = `${item.offsetHeight - top - bottom}px`
      box.style.opacity = '1'
      box.dataset.variant = item.dataset.variant ?? ''
      box.toggleAttribute('data-resting', active !== undefined && item.matches(active))
      shown = true
      lastItem = item
      watch()
    }

    const itemFrom = (target: EventTarget | null) => {
      if (!items || !(target instanceof Element)) return null
      const el = target.closest<HTMLElement>(items)
      return el && container.contains(el) ? el : null
    }
    const onPointerOver = (event: PointerEvent) => {
      pointerItem = itemFrom(event.target)
      place()
    }
    const onPointerLeave = () => {
      pointerItem = null
      place()
    }
    const onFocusIn = (event: FocusEvent) => {
      const target = event.target as Element
      let visible = true
      try {
        visible = target.matches(':focus-visible')
      } catch {
        // Engines without :focus-visible: treat every focus as visible.
      }
      focusItem = visible ? itemFrom(target) : null
      place()
    }
    const onFocusOut = () => {
      focusItem = null
      place()
    }

    // Observers attach lazily: attribute-driven lists need mutations from the start; pointer-driven
    // ones (tables with thousands of rows) pay nothing until the first hover/focus.
    if (active) {
      watch()
      place()
    }
    if (items) {
      container.addEventListener('pointerover', onPointerOver)
      container.addEventListener('pointerleave', onPointerLeave)
      container.addEventListener('focusin', onFocusIn)
      container.addEventListener('focusout', onFocusOut)
    }
    return () => {
      window.clearTimeout(hideTimer)
      mutations?.disconnect()
      resize?.disconnect()
      container.removeEventListener('pointerover', onPointerOver)
      container.removeEventListener('pointerleave', onPointerLeave)
      container.removeEventListener('focusin', onFocusIn)
      container.removeEventListener('focusout', onFocusOut)
    }
  }, [active, items, top, right, bottom, left])

  return (
    <span
      ref={ref}
      aria-hidden="true"
      data-slot="sliding-highlight"
      className={cn(
        'pointer-events-none absolute top-0 left-0 -z-10 opacity-0 duration-200 ease-out',
        className,
      )}
    />
  )
}
