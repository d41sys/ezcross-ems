import { StrictMode } from 'react'
import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppOpeningIntro, resetOpeningIntroForTest } from '@/components/layout/app-opening-intro'

describe('AppOpeningIntro', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    resetOpeningIntroForTest()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('plays the opening sequence under StrictMode, signals handoff to the shell, and unmounts cleanly', () => {
    const onActiveChange = vi.fn()
    render(
      <StrictMode>
        <AppOpeningIntro force onActiveChange={onActiveChange} />
      </StrictMode>,
    )

    act(() => {
      vi.advanceTimersByTime(10)
    })
    expect(screen.getByTestId('app-opening-intro')).toBeInTheDocument()
    expect(onActiveChange).toHaveBeenCalledWith(true)

    act(() => {
      vi.advanceTimersByTime(720)
    })
    expect(onActiveChange).toHaveBeenCalledWith(false)

    act(() => {
      vi.advanceTimersByTime(400)
    })
    expect(screen.queryByTestId('app-opening-intro')).not.toBeInTheDocument()
  })

  it('dismisses early on Escape', () => {
    const onActiveChange = vi.fn()
    render(<AppOpeningIntro force onActiveChange={onActiveChange} />)

    act(() => {
      vi.advanceTimersByTime(10)
    })
    expect(screen.getByTestId('app-opening-intro')).toBeInTheDocument()

    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    })
    expect(onActiveChange).toHaveBeenCalledWith(false)

    act(() => {
      vi.advanceTimersByTime(250)
    })
    expect(screen.queryByTestId('app-opening-intro')).not.toBeInTheDocument()
  })
})
