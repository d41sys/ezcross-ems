import { describe, expect, it } from 'vitest'
import { DRAIN_MS, MIN_CPS, resumeFrom, stepReveal, wordEnd, type RevealState } from '@/lib/agent/smooth-text'

const run = (target: number, ms: number, from: RevealState = { shown: 0, carry: 0 }) => {
  let state = from
  for (let t = 0; t < ms; t += 16) state = stepReveal(state, target, 16)
  return state
}

describe('stepReveal', () => {
  it('drains a large burst linearly in about DRAIN_MS, never overshooting', () => {
    const half = run(400, DRAIN_MS / 2).shown
    expect(half).toBeGreaterThan(150)
    expect(half).toBeLessThan(250)
    expect(run(400, DRAIN_MS + 50).shown).toBe(400)
  })

  it('still moves a short tail at the minimum rate', () => {
    const after = run(5, 1000 / MIN_CPS + 20)
    expect(after.shown).toBeGreaterThanOrEqual(1)
  })

  it('never goes backwards and stops at the target', () => {
    expect(stepReveal({ shown: 10, carry: 0.4 }, 10, 16)).toMatchObject({ shown: 10, carry: 0 })
    expect(stepReveal({ shown: 3, carry: 0 }, 10, 0).shown).toBe(3)
  })
})

describe('wordEnd', () => {
  it('runs to the end of the word the reveal stands in, and stays between words', () => {
    expect(wordEnd('I will check', 4)).toBe(6)
    expect(wordEnd('I will check', 7)).toBe(7)
    expect(wordEnd('I will check', 8)).toBe(12)
    expect(wordEnd('I will', 0)).toBe(0)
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
