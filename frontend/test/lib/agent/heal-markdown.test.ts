import { describe, expect, it } from 'vitest'
import { drawableMarkdown as heal } from '@/lib/agent/heal-markdown'

describe('drawableMarkdown', () => {
  it('closes open bold and italic in the last paragraph', () => {
    expect(heal('1. **MILP (HiGH')).toBe('1. **MILP (HiGH**')
    expect(heal('an *estimate')).toBe('an *estimate*')
  })

  it('drops a dangling opener with no text after it', () => {
    expect(heal('Compare **')).toBe('Compare ')
  })

  it('closes in front of a trailing space, where a marker still closes', () => {
    expect(heal('**MILP ')).toBe('**MILP**')
    expect(heal('run `pnpm ')).toBe('run `pnpm`')
  })

  it('waits with a line that is only a marker so far', () => {
    for (const marker of ['- ', '2. ', '## ', '> ', '```py']) expect(heal(`Text\n${marker}`)).toBe('Text\n')
    expect(heal('Text\n- one')).toBe('Text\n- one')
  })

  it('waits with a table for its first row, then shows whole rows', () => {
    const head = 'Text\n\n| a | b |\n| - | - |\n'
    expect(heal(head)).toBe('Text\n\n')
    expect(heal(`${head}| 1 | 2`)).toBe('Text\n\n')
    expect(heal(`${head}| 1 | 2 |\n| 3 `)).toBe(`${head}| 1 | 2 |\n`)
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
