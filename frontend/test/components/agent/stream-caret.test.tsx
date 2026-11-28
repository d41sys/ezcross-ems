import { describe, expect, it } from 'vitest'
import { render } from '@testing-library/react'
import { StreamingAgentMarkdown, placeStreamCaret } from '@/components/agent/agent-markdown'
import { STREAM_CARET, healWithStreamCaret } from '@/lib/agent/heal-markdown'

function renderCaret(visible: string) {
  const { container } = render(<StreamingAgentMarkdown text={healWithStreamCaret(visible)} />)
  const carets = container.querySelectorAll('[data-slot="agent-caret"]')
  expect(carets).toHaveLength(1)
  expect(container.textContent).not.toContain(STREAM_CARET)
  return { container, caret: carets[0]! }
}

describe('streaming caret', () => {
  it('sits at the end of the last paragraph', () => {
    const { caret } = renderCaret('First paragraph.\n\nSecond one is still typ')
    expect(caret.parentElement?.tagName).toBe('P')
    expect(caret.parentElement?.textContent).toBe('Second one is still typ')
  })

  it('sits inside the last list item, including nested lists', () => {
    const flat = renderCaret('- one\n- two\n- thr')
    expect(flat.caret.closest('li')?.textContent).toBe('thr')
    const nested = renderCaret('1. top\n   - inner a\n   - inner b')
    expect(nested.caret.closest('li')?.textContent).toBe('inner b')
    expect(nested.caret.closest('ul')?.closest('li')).not.toBeNull()
  })

  it('sits inside an unclosed code block', () => {
    const { caret } = renderCaret('Run this:\n\n```python\nprint("hi")\nx = 1')
    expect(caret.closest('pre code')).not.toBeNull()
  })

  it('sits inside the last table cell', () => {
    const { caret } = renderCaret('| a | b |\n| --- | --- |\n| 1 | 2')
    expect(caret.closest('td')?.textContent).toBe('2')
  })

  it('stays after bold text healed mid-stream and alone before the first token', () => {
    expect(renderCaret('Pick **Amster').caret.previousElementSibling?.tagName).toBe('STRONG')
    renderCaret('')
  })

  it('strips sentinels from model text and from inside tags', () => {
    renderCaret(`a${STREAM_CARET}b${STREAM_CARET}`)
    expect(placeStreamCaret(`<a href="x${STREAM_CARET}">y</a>`)).toMatch(/^<a href="x">y<\/a><span[^>]*data-slot="agent-caret"/)
    expect(placeStreamCaret('<p>no caret</p>')).toBe('<p>no caret</p>')
  })
})
