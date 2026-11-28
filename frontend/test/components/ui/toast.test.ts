import { renderHook } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { useToast } from '@/components/ui/sonner'

vi.mock('sonner', () => ({
  toast: {
    success: vi.fn(() => 'id-success'),
    error: vi.fn(() => 'id-error'),
    warning: vi.fn(() => 'id-warning'),
    info: vi.fn(() => 'id-info'),
  },
}))

import { toast as sonnerToast } from 'sonner'

describe('useToast', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('exposes a toast function', () => {
    const { result } = renderHook(() => useToast())
    expect(typeof result.current.toast).toBe('function')
  })

  it('delegates each type to the matching sonner method with the message', () => {
    const { result } = renderHook(() => useToast())
    result.current.toast('success', 'Saved')
    result.current.toast('error', 'Failed')
    result.current.toast('warning', 'Careful')
    result.current.toast('info', 'Heads up')
    expect(sonnerToast.success).toHaveBeenCalledWith('Saved')
    expect(sonnerToast.error).toHaveBeenCalledWith('Failed')
    expect(sonnerToast.warning).toHaveBeenCalledWith('Careful')
    expect(sonnerToast.info).toHaveBeenCalledWith('Heads up')
  })

  it('returns the sonner id wrapped in an object', () => {
    const { result } = renderHook(() => useToast())
    const returned = result.current.toast('success', 'Saved')
    expect(returned).toEqual({ id: 'id-success' })
  })
})
