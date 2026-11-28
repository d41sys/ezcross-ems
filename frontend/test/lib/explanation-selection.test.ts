import { describe, expect, it } from 'vitest'
import {
  createSelection,
  updateSelection,
  selectionToParams,
  paramsToSelection,
} from '@/lib/explanation-selection'

describe('explanation selection', () => {
  it('creates default selection', () => {
    const sel = createSelection()
    expect(sel.mode).toBe('guided')
    expect(sel.artifactVersion).toBe(1)
    expect(sel.start).toBeNull()
  })

  it('creates selection with overrides', () => {
    const sel = createSelection({ target: 'load_kw', mode: 'expert' })
    expect(sel.target).toBe('load_kw')
    expect(sel.mode).toBe('expert')
  })

  it('updates selection immutably', () => {
    const original = createSelection()
    const updated = updateSelection(original, { target: 'new_target' })
    expect(updated.target).toBe('new_target')
    expect(original.target).toBe('') // original unchanged
    expect(original).not.toBe(updated) // new object
  })

  it('round-trips through URL params', () => {
    const original = createSelection({
      target: 'load_kw',
      start: '2024-01-01',
      end: '2024-01-02',
      mode: 'expert',
      cohort: 'weekday',
    })
    const params = selectionToParams(original)
    const restored = paramsToSelection(params)
    expect(restored.target).toBe('load_kw')
    expect(restored.start).toBe('2024-01-01')
    expect(restored.end).toBe('2024-01-02')
    expect(restored.mode).toBe('expert')
    expect(restored.cohort).toBe('weekday')
  })

  it('handles missing params gracefully', () => {
    const params = new URLSearchParams()
    const sel = paramsToSelection(params)
    expect(sel.mode).toBe('guided')
    expect(sel.target).toBe('')
  })
})
