import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'

import { useChartTheme } from '@/hooks/use-chart-theme'

const TOKEN_CSS = `
  :root { --text-default: #111111; --border-subtle: #dddddd; --interactive-primary-bg: #0b6e3b; --status-indigo: #6366f1; }
  :root.dark { --text-default: #eeeeee; --border-subtle: #333333; --interactive-primary-bg: #17a957; --status-indigo: #818cf8; }
`

describe('useChartTheme', () => {
  let style: HTMLStyleElement

  beforeEach(() => {
    style = document.createElement('style')
    style.textContent = TOKEN_CSS
    document.head.appendChild(style)
    document.documentElement.classList.remove('dark')
  })

  afterEach(() => {
    style.remove()
    document.documentElement.classList.remove('dark')
  })

  it('resolves tokens to canvas-safe colours and re-resolves when the theme class flips', async () => {
    const { result } = renderHook(() => useChartTheme())

    expect(result.current.isDark).toBe(false)
    expect(result.current.textColor).toBe('rgb(17, 17, 17)')
    expect(result.current.gridColor).toBe('rgb(221, 221, 221)')
    expect(result.current.accent).toBe('rgb(11, 110, 59)')
    expect(result.current.series[0]).toBe('rgb(99, 102, 241)')

    act(() => {
      document.documentElement.classList.add('dark')
    })

    await waitFor(() => expect(result.current.isDark).toBe(true))
    expect(result.current.textColor).toBe('rgb(238, 238, 238)')
    expect(result.current.gridColor).toBe('rgb(51, 51, 51)')
    expect(result.current.accent).toBe('rgb(23, 169, 87)')
    expect(result.current.series[0]).toBe('rgb(129, 140, 248)')
  })

  it('keeps the same palette object when an unrelated class change resolves identical values', async () => {
    const { result } = renderHook(() => useChartTheme())
    const before = result.current

    act(() => {
      document.documentElement.classList.add('some-unrelated-class')
    })
    // Let the MutationObserver callback run.
    await act(async () => {
      await Promise.resolve()
    })

    expect(result.current).toBe(before)
    document.documentElement.classList.remove('some-unrelated-class')
  })
})
