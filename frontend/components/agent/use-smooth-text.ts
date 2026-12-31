'use client'

import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { REVEAL_START, resumeFrom, revealedEnd, stepReveal, type RevealState } from '@/lib/agent/smooth-text'

/**
 * Hand-off between the streaming row and the row of the finished message, for a message that moves:
 * text with a tool call becomes a step of the run, and a message without an id gets one. The first row
 * records how far it had revealed; the new one resumes from there instead of snapping to the full text.
 * An answer keeps its row. One stream runs at a time, so a single slot is enough.
 */
export interface RevealHandoff {
  current: { text: string; at: RevealState } | null
}

export const RevealHandoffContext = createContext<RevealHandoff | null>(null)

/** Time the last words need to turn solid (`.agent-word`) before the finished text takes their place. */
const SETTLE_MS = 320

const prefersReducedMotion = (): boolean =>
  typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true

function initialReveal(text: string, live: boolean, handoff: RevealHandoff | null): RevealState {
  if (live) return REVEAL_START
  const prior = handoff?.current
  if (!prior || prefersReducedMotion()) return { shown: text.length, cps: 0 }
  const shown = resumeFrom(prior.text, prior.at.shown, text)
  return { shown: shown > 0 ? shown : text.length, cps: prior.at.cps }
}

function writeHandoff(handoff: RevealHandoff, value: RevealHandoff['current']) {
  handoff.current = value
}

export interface SmoothText {
  visible: string
  /** Words are still appearing, or the last ones still turning solid. */
  revealing: boolean
}

/**
 * Text to draw for an assistant message, revealed at an even pace, whole words at a time. It renders
 * once per word, not once per frame. `live` marks the stream ghost; a finished message only animates
 * when it continues a hand-off.
 */
export function useSmoothText(text: string, live: boolean): SmoothText {
  const handoff = useContext(RevealHandoffContext)
  const [start] = useState(() => initialReveal(text, live, handoff))
  const [drawn, setDrawn] = useState(() => ({ text, end: revealedEnd(text, start.shown, !live) }))
  const [settled, setSettled] = useState(() => !live && drawn.end >= text.length)
  const position = useRef({ text, at: start })

  // Target changed: keep what is drawn if the new text extends it
  // ("adjust state while rendering", React docs: storing information from previous renders).
  let current = drawn
  if (drawn.text !== text) {
    current = { text, end: resumeFrom(drawn.text, drawn.end, text) }
    setDrawn(current)
    if (settled) setSettled(false)
  }

  useEffect(() => {
    if (settled) return
    const show = (shown: number) =>
      setDrawn(prev => {
        const end = revealedEnd(text, shown, !live)
        return prev.text === text && prev.end >= end ? prev : { text, end }
      })
    const { text: before, at } = position.current
    position.current = { text, at: { ...at, shown: resumeFrom(before, at.shown, text) } }
    let last = performance.now()
    let frame = 0
    const tick = (now: number) => {
      const next = prefersReducedMotion() ? { shown: text.length, cps: 0 } : stepReveal(position.current.at, text.length, now - last)
      last = now
      position.current = { text, at: next }
      if (live && handoff) writeHandoff(handoff, position.current)
      show(next.shown)
      if (next.shown < text.length) frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [text, live, handoff, settled])

  useEffect(() => {
    if (!live && handoff) writeHandoff(handoff, null)
  }, [live, handoff])

  const finished = !live && current.end >= text.length
  useEffect(() => {
    if (!finished || settled) return
    const timer = setTimeout(() => setSettled(true), SETTLE_MS)
    return () => clearTimeout(timer)
  }, [finished, settled])

  return { visible: text.slice(0, current.end), revealing: !live && !settled && text.length > 0 }
}
