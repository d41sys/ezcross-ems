'use client'

import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { resumeFrom, stepReveal, wordEnd, type RevealState } from '@/lib/agent/smooth-text'

/**
 * Hand-off between the streaming row and the final message row.
 *
 * On `message_end` the stream ghost unmounts and the finished message mounts as a
 * new row (its id changes from `turn_*` to `msg_*`). The ghost records how far it
 * had revealed; the new row resumes from there instead of snapping to the full
 * text. One stream runs at a time, so a single slot is enough.
 */
export interface RevealHandoff {
  current: { text: string; shown: number; solid: number } | null
}

export const RevealHandoffContext = createContext<RevealHandoff | null>(null)

/** Characters behind the reveal over which a word goes from clear to solid. */
export const REVEAL_EDGE = 28

const prefersReducedMotion = (): boolean =>
  typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true

interface Reveal {
  text: string
  /** Position of the reveal. It runs {@link REVEAL_EDGE} past the end so that the last words turn solid too. */
  shown: number
  /** Everything before this has been solid once and stays so, also when new text restarts the reveal. */
  solid: number
}

const settled = (text: string): Reveal => ({ text, shown: text.length + REVEAL_EDGE, solid: text.length })

function initialReveal(text: string, live: boolean, handoff: RevealHandoff | null): Reveal {
  if (live) return { text, shown: 0, solid: 0 }
  const prior = handoff?.current
  if (!prior || prefersReducedMotion()) return settled(text)
  const resumed = resumeFrom(prior.text, prior.shown, text)
  return resumed > 0 ? { text, shown: resumed, solid: Math.min(prior.solid, resumed) } : settled(text)
}

function writeHandoff(handoff: RevealHandoff, value: RevealHandoff['current']) {
  handoff.current = value
}

export interface SmoothText {
  visible: string
  /** Still appearing, or its last words still turning solid. */
  revealing: boolean
  /** Position of the reveal and where the solid text ends, in characters of `visible`. */
  shown: number
  solid: number
}

/**
 * Text to render for an assistant message, revealed at a steady pace, whole words at a time.
 * `live` marks the stream ghost; a finished message only animates when it continues a hand-off.
 */
export function useSmoothText(text: string, live: boolean): SmoothText {
  const handoff = useContext(RevealHandoffContext)
  const [reveal, setReveal] = useState(() => initialReveal(text, live, handoff))

  // Target changed: keep progress if the new text extends what is shown
  // ("adjust state while rendering", React docs: storing information from previous renders).
  let current = reveal
  if (reveal.text !== text) {
    const shown = resumeFrom(reveal.text, reveal.shown, text)
    // Words that had already appeared never fade again.
    const solid = reveal.shown >= reveal.text.length ? shown : Math.min(reveal.solid, shown)
    current = { text, shown, solid }
    setReveal(current)
  }

  const target = text.length + REVEAL_EDGE
  const revealing = current.shown < target
  const carryRef = useRef<RevealState>({ shown: current.shown, carry: 0 })

  useEffect(() => {
    if (!revealing || text.length === 0) return
    if (prefersReducedMotion()) {
      const frame = requestAnimationFrame(() => setReveal(settled(text)))
      return () => cancelAnimationFrame(frame)
    }
    carryRef.current = { shown: current.shown, carry: carryRef.current.carry }
    let frame = 0
    let last = performance.now()
    const tick = (now: number) => {
      const next = stepReveal(carryRef.current, target, now - last)
      last = now
      carryRef.current = next
      setReveal(prev => ({ text, shown: next.shown, solid: Math.max(prev.solid, next.shown - REVEAL_EDGE) }))
      if (next.shown < target) frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
    // `current.shown` is read once per (re)start; the loop owns progress afterwards.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [revealing, text, target])

  // The ghost publishes progress; the final row consumes it once on mount.
  useEffect(() => {
    if (!handoff) return
    if (live) writeHandoff(handoff, { text, shown: current.shown, solid: current.solid })
  }, [live, handoff, text, current.shown, current.solid])
  useEffect(() => {
    if (!live && handoff) writeHandoff(handoff, null)
  }, [live, handoff])

  return {
    visible: text.slice(0, wordEnd(text, current.shown)),
    revealing: revealing && text.length > 0,
    shown: current.shown,
    solid: current.solid,
  }
}
