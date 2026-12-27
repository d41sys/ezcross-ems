'use client'

import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { cn } from '@/lib/utils'

/*
 * Motion of the agent chat.
 *
 * Focal moment: the sent message rises from the composer to its place in the thread.
 * Continuity: a step, card or answer rises into place once, when it happens, and never again; the
 * pane slides in over the page, so the map and the page under it are not laid out on every frame.
 * Feedback: a step's ring closes into a tick the moment the step is done.
 * A conversation that is loaded, not lived, is simply there.
 */

const FLIGHT_MS = 520
const FLIGHT_EASE = 'cubic-bezier(0.16, 1, 0.3, 1)'

export interface ArrivalLog {
  /** Ids that have arrived. The same step is drawn by several rows on its way into the thread. */
  seen: Set<string>
  /** The message in flight; the row of the pending prompt hands it to the row of the stored message. */
  flight: { text: string; startedAt: number } | null
}

interface AgentMotionState {
  /** True while the agent works: only then does something that appears count as an arrival. */
  live: boolean
  log: ArrivalLog
}

export const AgentMotionContext = createContext<AgentMotionState | null>(null)

function recordFlight(log: ArrivalLog, flight: ArrivalLog['flight']) {
  log.flight = flight
}

/** `true` for the life of a component that was the first to show `id` while the agent works. */
export function useArrival(id: string): boolean {
  const motion = useContext(AgentMotionContext)
  const [arrived] = useState(() => motion !== null && motion.live && !motion.log.seen.has(id))
  const log = motion?.log
  useEffect(() => {
    log?.seen.add(id)
  }, [log, id])
  return arrived
}

/** Lifts its content into place when it arrives while the agent works. */
export function Rise({ id, children, className }: { id: string; children: ReactNode; className?: string }) {
  return <div className={cn(useArrival(id) && 'agent-rise', className)}>{children}</div>
}

const reducedMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false

interface Box {
  left: number
  top: number
  right: number
  bottom: number
}

/**
 * Grows a surface out of the box it had while `size` was `small`, and lets it settle when it is small
 * again. The new layout is there at once; only its clip, or its opacity and place, is animated, so
 * nothing in it is laid out twice. `null` while the surface is not on screen.
 */
export function useSurfaceGrowth(ref: RefObject<HTMLElement | null>, size: 'small' | 'large' | null, settleFrom: Keyframe) {
  const before = useRef<{ size: typeof size; box: Box } | null>(null)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const box: Box = {
      left: el.offsetLeft,
      top: el.offsetTop,
      right: el.offsetLeft + el.offsetWidth,
      bottom: el.offsetTop + el.offsetHeight,
    }
    const prior = before.current
    before.current = { size, box }
    if (!prior?.size || !size || prior.size === size || typeof el.animate !== 'function' || reducedMotion()) return
    if (size === 'small') {
      el.animate([settleFrom, {}], { duration: 260, easing: FLIGHT_EASE })
      return
    }
    const inset = [prior.box.top - box.top, box.right - prior.box.right, box.bottom - prior.box.bottom, prior.box.left - box.left]
    el.animate(
      [{ clipPath: `inset(${inset.map(edge => `${edge}px`).join(' ')} round 16px)` }, { clipPath: 'inset(0 round 16px)' }],
      { duration: 320, easing: FLIGHT_EASE },
    )
    // `settleFrom` is a constant of the caller.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ref, size])
}

/** The id of a sent message until the agent has stored it. */
export const PENDING_MESSAGE = 'pending'

/** Carries a message the person just sent from the composer to its place in the thread. */
export function useSentFlight(ref: RefObject<HTMLElement | null>, id: string, text: string) {
  const log = useContext(AgentMotionContext)?.log
  const arrived = useArrival(id)

  useLayoutEffect(() => {
    const el = ref.current
    if (!log || !arrived || !el || typeof el.animate !== 'function' || reducedMotion()) return
    const now = performance.now()
    // The row of the stored message takes over from the row of the pending one, mid-flight.
    const startedAt = id !== PENDING_MESSAGE && log.flight?.text === text ? log.flight.startedAt : now
    recordFlight(log, id === PENDING_MESSAGE ? { text, startedAt } : null)
    const elapsed = now - startedAt
    if (elapsed >= FLIGHT_MS) return

    // The thread scrolls to its end after this effect; measured before that, the start would be off.
    el.style.opacity = '0'
    const frame = requestAnimationFrame(() => {
      el.style.opacity = ''
      const field = el.closest('[data-slot=agent-panel]')?.querySelector('[data-slot=agent-composer]')
      if (!field) return
      const from = field.getBoundingClientRect()
      const to = el.getBoundingClientRect()
      const flight = el.animate(
        [
          { transform: `translate(${from.left - to.left + 8}px, ${from.top - to.top}px)`, opacity: 0.4 },
          { opacity: 1, offset: 0.35 },
          { transform: 'none', opacity: 1 },
        ],
        { duration: FLIGHT_MS, easing: FLIGHT_EASE },
      )
      flight.currentTime = elapsed
    })
    return () => {
      cancelAnimationFrame(frame)
      el.style.opacity = ''
    }
  }, [ref, log, arrived, id, text])
}
