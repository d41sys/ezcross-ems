'use client'

import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { resumeFrom, stepReveal, type RevealState } from '@/lib/agent/smooth-text'

/**
 * Hand-off between the streaming row and the final message row.
 *
 * On `message_end` the stream ghost unmounts and the finished message mounts as a
 * new row (its id changes from `turn_*` to `msg_*`). The ghost records how far it
 * had revealed; the new row resumes from there instead of snapping to the full
 * text. One stream runs at a time, so a single slot is enough.
 */
export interface RevealHandoff {
  current: { text: string; shown: number } | null
}

export const RevealHandoffContext = createContext<RevealHandoff | null>(null)

const prefersReducedMotion = (): boolean =>
  typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true

function initialShown(text: string, live: boolean, handoff: RevealHandoff | null): number {
  if (live) return 0
  const prior = handoff?.current
  if (!prior || prefersReducedMotion()) return text.length
  const resumed = resumeFrom(prior.text, prior.shown, text)
  return resumed > 0 ? resumed : text.length
}

function writeHandoff(handoff: RevealHandoff, value: RevealHandoff['current']) {
  handoff.current = value
}

/**
 * Text to render for an assistant message, revealed at a steady pace.
 * `live` marks the stream ghost; a finished message only animates when it continues a hand-off.
 */
export function useSmoothText(text: string, live: boolean): { visible: string; revealing: boolean } {
  const handoff = useContext(RevealHandoffContext)
  const [reveal, setReveal] = useState(() => ({ text, shown: initialShown(text, live, handoff) }))

  // Target changed: keep progress if the new text extends what is shown
  // ("adjust state while rendering", React docs: storing information from previous renders).
  let current = reveal
  if (reveal.text !== text) {
    current = { text, shown: resumeFrom(reveal.text, reveal.shown, text) }
    setReveal(current)
  }

  const target = text.length
  const revealing = current.shown < target
  const carryRef = useRef<RevealState>({ shown: current.shown, carry: 0 })

  useEffect(() => {
    if (!revealing) return
    if (prefersReducedMotion()) {
      const frame = requestAnimationFrame(() => setReveal({ text, shown: target }))
      return () => cancelAnimationFrame(frame)
    }
    carryRef.current = { shown: current.shown, carry: carryRef.current.carry }
    let frame = 0
    let last = performance.now()
    const tick = (now: number) => {
      const next = stepReveal(carryRef.current, target, now - last)
      last = now
      carryRef.current = next
      setReveal({ text, shown: next.shown })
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
    if (live) writeHandoff(handoff, { text, shown: current.shown })
  }, [live, handoff, text, current.shown])
  useEffect(() => {
    if (!live && handoff) writeHandoff(handoff, null)
  }, [live, handoff])

  return { visible: text.slice(0, current.shown), revealing }
}
