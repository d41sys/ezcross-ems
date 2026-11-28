import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { describe, it, expect, beforeEach } from 'vitest'
import type { ReactNode } from 'react'
import { ThemeProvider } from 'next-themes'
import { DesignSystemProvider, useDesignSystem, useTheme } from '@/components/providers/design-system-provider'

// Mirrors app/layout.tsx: next-themes owns the colour theme, DesignSystemProvider the remaining preferences.
function renderWithProviders(children: ReactNode) {
  return render(
    <ThemeProvider attribute="class" defaultTheme="light" enableSystem disableTransitionOnChange>
      <DesignSystemProvider>{children}</DesignSystemProvider>
    </ThemeProvider>,
  )
}

function Consumer() {
  const ds = useDesignSystem()
  const themeApi = useTheme()

  return (
    <div>
      <span data-testid="theme">{ds.theme}</span>
      <span data-testid="resolved-theme">{ds.resolvedTheme}</span>
      <span data-testid="surface-style">{ds.surfaceStyle}</span>
      <span data-testid="interaction-style">{ds.interactionStyle}</span>
      <span data-testid="motion-level">{ds.motionLevel}</span>
      <span data-testid="legacy-theme">{themeApi.theme}</span>
      <button type="button" onClick={() => ds.setTheme('dark')}>dark</button>
      <button type="button" onClick={() => ds.setSurfaceStyle('translucent')}>translucent</button>
      <button type="button" onClick={() => ds.setInteractionStyle('flat')}>flat</button>
      <button type="button" onClick={() => ds.setMotionLevel('none')}>none</button>
    </div>
  )
}

describe('DesignSystemProvider', () => {
  beforeEach(() => {
    const store = new Map<string, string>()
    let prefersDark = false

    Object.defineProperty(window, 'localStorage', {
      value: {
        getItem: (key: string) => store.get(key) ?? null,
        setItem: (key: string, value: string) => store.set(key, value),
        removeItem: (key: string) => store.delete(key),
      },
      configurable: true,
    })
    Object.defineProperty(window, 'matchMedia', {
      value: (query: string) => ({
        matches: query === '(prefers-color-scheme: dark)' ? prefersDark : false,
        media: query,
        onchange: null,
        addEventListener: () => {},
        removeEventListener: () => {},
        addListener: () => {},
        removeListener: () => {},
        dispatchEvent: () => false,
      }),
      configurable: true,
    })
    Object.defineProperty(window, '__setPrefersDark', {
      value: (nextValue: boolean) => {
        prefersDark = nextValue
      },
      configurable: true,
    })
    document.documentElement.className = ''
    document.documentElement.removeAttribute('style')
    document.documentElement.removeAttribute('data-surface-style')
    document.documentElement.removeAttribute('data-interaction-style')
    document.documentElement.removeAttribute('data-motion-level')
  })

  it('hydrates default preferences and applies document attributes', () => {
    ;(window as typeof window & { __setPrefersDark: (nextValue: boolean) => void }).__setPrefersDark(true)

    renderWithProviders(<Consumer />)

    expect(screen.getByTestId('theme')).toHaveTextContent('light')
    expect(screen.getByTestId('resolved-theme')).toHaveTextContent('light')
    expect(screen.getByTestId('surface-style')).toHaveTextContent('filled')
    expect(screen.getByTestId('interaction-style')).toHaveTextContent('soft')
    expect(screen.getByTestId('motion-level')).toHaveTextContent('all')
    expect(document.documentElement.classList.contains('dark')).toBe(false)
    expect(document.documentElement.dataset.surfaceStyle).toBe('filled')
    expect(document.documentElement.dataset.interactionStyle).toBe('soft')
    expect(document.documentElement.dataset.motionLevel).toBe('all')
  })

  it('updates preferences and persists them', () => {
    renderWithProviders(<Consumer />)

    fireEvent.click(screen.getByRole('button', { name: 'dark' }))
    fireEvent.click(screen.getByRole('button', { name: 'translucent' }))
    fireEvent.click(screen.getByRole('button', { name: 'flat' }))
    fireEvent.click(screen.getByRole('button', { name: 'none' }))

    expect(screen.getByTestId('legacy-theme')).toHaveTextContent('dark')
    expect(document.documentElement.classList.contains('dark')).toBe(true)
    expect(window.localStorage.getItem('theme')).toBe('dark')
    expect(window.localStorage.getItem('digires-surface-style')).toBe('translucent')
    expect(window.localStorage.getItem('digires-interaction-style')).toBe('flat')
    expect(window.localStorage.getItem('digires-motion-level')).toBe('none')
  })

  it('hydrates stored preferences after mount', async () => {
    window.localStorage.setItem('theme', 'dark')
    window.localStorage.setItem('digires-surface-style', 'translucent')
    window.localStorage.setItem('digires-interaction-style', 'flat')
    window.localStorage.setItem('digires-motion-level', 'micro')

    renderWithProviders(<Consumer />)

    await waitFor(() => {
      expect(screen.getByTestId('theme')).toHaveTextContent('dark')
      expect(screen.getByTestId('surface-style')).toHaveTextContent('translucent')
      expect(screen.getByTestId('interaction-style')).toHaveTextContent('flat')
      expect(screen.getByTestId('motion-level')).toHaveTextContent('micro')
      expect(document.documentElement.classList.contains('dark')).toBe(true)
    })
  })
})
