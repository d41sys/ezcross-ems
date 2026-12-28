'use client'

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'

/*
 * Keeps the end of a growing thread in view. The view glides after the end on every frame instead of
 * jumping when content lands; the reader lets go by scrolling up and takes hold again at the end.
 * Same behaviour as stackblitz-labs/use-stick-to-bottom.
 */

/** Distance from the end that counts as being at the end. */
const AT_END_PX = 24
/** The glide is a critically damped spring: it starts and stops softly and arrives after about five of these. */
const GLIDE_MS = 65

const reducedMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false

/** Text in `el` is being marked. */
function selecting(el: HTMLElement): boolean {
  const selection = window.getSelection()
  return selection !== null && !selection.isCollapsed && el.contains(selection.anchorNode)
}

export interface TailFollow {
  /** The view follows the end. */
  following: boolean
  onScroll: () => void
  /** Takes the reader to the end and follows it again. */
  toEnd: () => void
  /** Stops following, for example before older rows are put above the reader. */
  release: () => void
}

export function useTailFollow(scroller: RefObject<HTMLElement | null>, content: RefObject<HTMLElement | null>): TailFollow {
  const [following, setFollowing] = useState(true)
  const hold = useRef(true)
  const frame = useRef(0)
  const seen = useRef({ top: 0, height: 0 })
  const pressed = useRef(false)

  const set = useCallback((next: boolean) => {
    hold.current = next
    setFollowing(next)
  }, [])

  const glide = useCallback(() => {
    if (frame.current !== 0) return
    let last = performance.now()
    let top = scroller.current?.scrollTop ?? 0
    let speed = 0
    const tick = (now: number) => {
      frame.current = 0
      const el = scroller.current
      if (!el || !hold.current) return
      // Text must not slide away under the pointer that marks it.
      if (pressed.current && selecting(el)) {
        set(false)
        return
      }
      const end = el.scrollHeight - el.clientHeight
      // The browser moved the view, for example because rows above it folded away.
      if (Math.abs(el.scrollTop - top) > 1) top = el.scrollTop
      if (end - top > 1.5 * el.clientHeight || reducedMotion()) top = end
      else {
        const steps = (now - last) / GLIDE_MS
        const change = speed * (now - last) + (top - end) * steps
        const decay = Math.exp(-steps)
        speed = (speed - change / GLIDE_MS) * decay
        top = end + (top - end + change) * decay
      }
      last = now
      if (end - top < 0.5) top = end
      el.scrollTop = top
      seen.current = { top: el.scrollTop, height: el.scrollHeight }
      if (top < end) frame.current = requestAnimationFrame(tick)
    }
    frame.current = requestAnimationFrame(tick)
  }, [scroller, set])

  useLayoutEffect(() => {
    scroller.current?.scrollTo?.(0, Number.MAX_SAFE_INTEGER)
  }, [scroller])

  useEffect(() => {
    const el = scroller.current
    const inner = content.current
    if (!el || !inner) return
    const observer = new ResizeObserver(() => {
      if (hold.current) glide()
    })
    observer.observe(el)
    observer.observe(inner)
    const onWheel = (event: WheelEvent) => {
      if (event.deltaY < 0 && el.scrollTop > 0) set(false)
    }
    const onPress = () => {
      pressed.current = true
    }
    // The button may come up outside the thread.
    const onLift = () => {
      pressed.current = false
    }
    el.addEventListener('wheel', onWheel, { passive: true })
    el.addEventListener('mousedown', onPress)
    window.addEventListener('mouseup', onLift)
    return () => {
      observer.disconnect()
      el.removeEventListener('wheel', onWheel)
      el.removeEventListener('mousedown', onPress)
      window.removeEventListener('mouseup', onLift)
      cancelAnimationFrame(frame.current)
      frame.current = 0
    }
  }, [scroller, content, glide, set])

  const onScroll = () => {
    const el = scroller.current
    if (!el) return
    const { top, height } = seen.current
    const wentUp = el.scrollTop < top - 1 && el.scrollHeight === height
    seen.current = { top: el.scrollTop, height: el.scrollHeight }
    if (el.scrollHeight - el.scrollTop - el.clientHeight <= AT_END_PX) {
      if (!wentUp && !hold.current) set(true)
    } else if (wentUp && hold.current) set(false)
  }

  const toEnd = useCallback(() => {
    set(true)
    glide()
  }, [glide, set])
  const release = useCallback(() => set(false), [set])

  return { following, onScroll, toEnd, release }
}
