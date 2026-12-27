/**
 * Pacing for streamed assistant text.
 *
 * Model deltas arrive in bursts (one word, then forty characters, then a pause).
 * Rendering them as they land makes the text jump. Instead the UI reveals the
 * received text at a steady rate: whenever more text arrives, the rate is reset
 * so the whole backlog drains linearly in about {@link DRAIN_MS} (never slower
 * than {@link MIN_CPS}). Same idea as the AI SDK's `smoothStream`, on the client.
 */

/** Slowest reveal rate, characters per second. */
export const MIN_CPS = 90
/** Fastest reveal rate, characters per second. */
const MAX_CPS = 2400
/** Target time to drain whatever is buffered. */
export const DRAIN_MS = 350

export interface RevealState {
  /** Characters of the target currently shown. */
  shown: number
  /** Fractional characters carried to the next frame. */
  carry: number
  /** Target length the current rate was computed for. */
  target?: number
  /** Current rate, characters per second. */
  cps?: number
}

/**
 * Advance the reveal by one frame.
 * `shown` never exceeds `targetLength` and never decreases.
 */
export function stepReveal(state: RevealState, targetLength: number, dtMs: number): RevealState {
  const backlog = targetLength - state.shown
  if (backlog <= 0) return { shown: Math.max(state.shown, 0), carry: 0, target: targetLength, cps: state.cps }
  const cps =
    state.target === targetLength && state.cps !== undefined
      ? state.cps
      : Math.min(MAX_CPS, Math.max(MIN_CPS, (backlog * 1000) / DRAIN_MS))
  const budget = state.carry + (cps * Math.max(dtMs, 0)) / 1000
  const whole = Math.floor(budget)
  const shown = Math.min(targetLength, state.shown + whole)
  return { shown, carry: shown === targetLength ? 0 : budget - whole, target: targetLength, cps }
}

/** End of the word the reveal stands in, so that words appear whole. */
export function wordEnd(text: string, shown: number): number {
  if (shown <= 0) return 0
  if (shown >= text.length) return text.length
  if (/\s/.test(text[shown - 1]!)) return shown
  const rest = text.slice(shown).search(/\s/)
  return rest === -1 ? text.length : shown + rest
}

/**
 * Where to resume when the text the reveal was following changes.
 * Keeps progress when the new text extends what was shown; restarts otherwise
 * (the model rewrote earlier text, or this is a different message).
 */
export function resumeFrom(previousText: string, shown: number, nextText: string): number {
  const kept = previousText.slice(0, shown)
  return nextText.startsWith(kept) ? kept.length : 0
}
