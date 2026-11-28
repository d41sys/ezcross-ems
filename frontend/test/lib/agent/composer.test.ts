import { describe, expect, it } from 'vitest'
import { dequeueMessage, enqueueMessage, removeQueuedMessage, shouldSubmitOnEnter } from '@/lib/agent/composer'

const enter = { key: 'Enter', shiftKey: false, isComposing: false, keyCode: 13 }

describe('shouldSubmitOnEnter', () => {
  it('submits on a plain Enter', () => {
    expect(shouldSubmitOnEnter(enter, false)).toBe(true)
  })
  it('never submits on Shift+Enter or other keys', () => {
    expect(shouldSubmitOnEnter({ ...enter, shiftKey: true }, false)).toBe(false)
    expect(shouldSubmitOnEnter({ ...enter, key: 'a', keyCode: 65 }, false)).toBe(false)
  })
  it('does not submit while a Telex/VNI composition is active', () => {
    expect(shouldSubmitOnEnter({ ...enter, isComposing: true }, true)).toBe(false)
    expect(shouldSubmitOnEnter({ ...enter, keyCode: 229 }, false)).toBe(false)
  })
  it('covers the WebKit Enter that lands right after compositionend', () => {
    expect(shouldSubmitOnEnter(enter, true)).toBe(false)
  })
})

describe('composer queue', () => {
  it('keeps FIFO order, trims, and ignores blank text', () => {
    let q = enqueueMessage([], ' Thêm kịch bản ')
    q = enqueueMessage(q, '   ')
    q = enqueueMessage(q, 'Second')
    expect(q.map(m => m.text)).toEqual(['Thêm kịch bản', 'Second'])
    const { next, rest } = dequeueMessage(q)
    expect(next?.text).toBe('Thêm kịch bản')
    expect(rest.map(m => m.text)).toEqual(['Second'])
    expect(dequeueMessage([])).toEqual({ next: null, rest: [] })
  })
  it('removes one item by id', () => {
    const q = enqueueMessage(enqueueMessage([], 'a'), 'b')
    expect(removeQueuedMessage(q, q[0].id).map(m => m.text)).toEqual(['b'])
  })
})
