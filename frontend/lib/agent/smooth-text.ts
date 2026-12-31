/**
 * Pacing for streamed assistant text.
 *
 * Model deltas arrive in bursts (one word, then forty characters, then a pause).
 * Rendering them as they land makes the text jump. Instead the UI reveals the
 * received text about {@link DRAIN_MS} behind the stream, at a speed that eases
 * towards what the backlog calls for, so a burst or a pause changes the speed
 * and not the text. Same idea as the AI SDK's `smoothStream`, on the client.
 */

/** Slowest reveal rate, characters per second. */
const MIN_CPS = 60
/** Fastest reveal rate, characters per second. */
const MAX_CPS = 2400
/** How far the reveal runs behind what has arrived. */
export const DRAIN_MS = 450
/** Time in which the speed follows a change of the backlog. */
const EASE_MS = 220
/** A run without a space that is longer than this is not a word to wait for (URLs, languages without spaces). */
const LONGEST_WORD = 32

export interface RevealState {
  /** Characters of the target passed so far, with their fraction. */
  shown: number
  /** Current rate, characters per second. */
  cps: number
}

export const REVEAL_START: RevealState = { shown: 0, cps: MIN_CPS }

/** Advances the reveal by one frame. `shown` never exceeds `targetLength` and never decreases. */
export function stepReveal({ shown, cps }: RevealState, targetLength: number, dtMs: number): RevealState {
  const backlog = targetLength - shown
  if (backlog <= 0) return { shown, cps }
  const wanted = Math.min(MAX_CPS, Math.max(MIN_CPS, (backlog * 1000) / DRAIN_MS))
  const speed = cps + (wanted - cps) * (1 - Math.exp(-dtMs / EASE_MS))
  return { shown: Math.min(targetLength, shown + (speed * dtMs) / 1000), cps: speed }
}

/**
 * Where the drawn text ends when the reveal stands at `shown`: after the last word it has passed.
 * The word at the end of the received text may still grow, so it waits unless the text is `complete`.
 */
export function revealedEnd(text: string, shown: number, complete: boolean): number {
  if (shown >= text.length && complete) return text.length
  const at = Math.min(Math.floor(shown), text.length)
  let end = at
  while (end > 0 && !/\s/.test(text[end - 1]!)) end--
  return at - end > LONGEST_WORD ? at : end
}

/**
 * Where to resume when the text the reveal was following changes.
 * Keeps progress when the new text extends what was shown; restarts otherwise
 * (the model rewrote earlier text, or this is a different message).
 */
export function resumeFrom(previousText: string, shown: number, nextText: string): number {
  return nextText.startsWith(previousText.slice(0, Math.floor(shown))) ? shown : 0
}
