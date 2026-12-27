import { describe, expect, it } from 'vitest'
import { DRAIN_MS, REVEAL_START, resumeFrom, revealedEnd, stepReveal, type RevealState } from '@/lib/agent/smooth-text'

describe('stepReveal', () => {
  it('shows a burst in about a second and never overshoots', () => {
    let state: RevealState = REVEAL_START
    for (let t = 0; t < 2.5 * DRAIN_MS; t += 16) state = stepReveal(state, 200, 16)
    expect(state.shown).toBe(200)
    expect(stepReveal(state, 200, 16).shown).toBe(200)
  })

  it('keeps an even pace when text arrives in lumps', () => {
    let state: RevealState = REVEAL_START
    const speeds: number[] = []
    for (let frame = 0; frame < 600; frame++) {
      // 30 characters every 200 ms: 150 per second.
      const arrived = 30 * (1 + Math.floor((frame * 16) / 200))
      const next = stepReveal(state, arrived, 16)
      if (frame > 150) speeds.push((next.shown - state.shown) / 0.016)
      state = next
    }
    expect(Math.min(...speeds)).toBeGreaterThan(90)
    expect(Math.max(...speeds)).toBeLessThan(210)
  })
})

describe('revealedEnd', () => {
  it('stops after the last word that was passed', () => {
    expect(revealedEnd('I will check', 4, false)).toBe(2)
    expect(revealedEnd('I will check', 7.4, false)).toBe(7)
  })

  it('holds the last word until the text is complete, because it may still grow', () => {
    expect(revealedEnd('I will che', 10, false)).toBe(7)
    expect(revealedEnd('I will check', 12, true)).toBe(12)
  })

  it('does not wait for a space in text that has none', () => {
    const text = '电'.repeat(60)
    expect(revealedEnd(text, 40, false)).toBe(40)
  })
})

describe('resumeFrom', () => {
  it('keeps progress when the text grows', () => {
    expect(resumeFrom('I will', 6, 'I will check')).toBe(6)
  })

  it('restarts when earlier text was rewritten', () => {
    expect(resumeFrom('I will check', 12, 'We should check')).toBe(0)
  })
})
