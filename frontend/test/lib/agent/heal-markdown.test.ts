import { describe, expect, it } from 'vitest'
import { healStreamingMarkdown as heal } from '@/lib/agent/heal-markdown'

describe('healStreamingMarkdown', () => {
  it('closes open bold and italic in the last paragraph', () => {
    expect(heal('1. **MILP (HiGH')).toBe('1. **MILP (HiGH**')
    expect(heal('an *estimate')).toBe('an *estimate*')
  })

  it('drops a dangling opener with no text after it', () => {
    expect(heal('Compare **')).toBe('Compare ')
  })

  it('keeps closed emphasis and list bullets untouched', () => {
    expect(heal('**done** and\n* item')).toBe('**done** and\n* item')
  })

  it('closes inline code and code fences', () => {
    expect(heal('run `pnpm te')).toBe('run `pnpm te`')
    expect(heal('```ts\nconst a = 1')).toBe('```ts\nconst a = 1\n```')
  })

  it('shows only the label of a half-typed link', () => {
    expect(heal('see [the docs](https://exa')).toBe('see the docs')
    expect(heal('see [the do')).toBe('see the do')
  })

  it('only looks at the last paragraph', () => {
    expect(heal('a *b\n\nnext')).toBe('a *b\n\nnext')
  })

  it('leaves finished text unchanged', () => {
    const done = 'For **Amsterdam-Noord** I will compare `MILP` and [rules](https://x.y).'
    expect(heal(done)).toBe(done)
  })
})
