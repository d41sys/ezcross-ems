'use client'

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { useTheme as useNextTheme } from 'next-themes'

type Theme = 'light' | 'dark' | 'system'
type ResolvedTheme = 'light' | 'dark'
type SurfaceStyle = 'filled' | 'translucent'
type InteractionStyle = 'flat' | 'soft'
type MotionLevel = 'all' | 'micro' | 'none'

interface DesignSystemContextValue {
  theme: Theme
  resolvedTheme: ResolvedTheme
  surfaceStyle: SurfaceStyle
  interactionStyle: InteractionStyle
  motionLevel: MotionLevel
  setTheme: (theme: Theme) => void
  setSurfaceStyle: (surfaceStyle: SurfaceStyle) => void
  setInteractionStyle: (interactionStyle: InteractionStyle) => void
  setMotionLevel: (motionLevel: MotionLevel) => void
}

const STORAGE_KEYS = {
  surfaceStyle: 'digires-surface-style',
  interactionStyle: 'digires-interaction-style',
  motionLevel: 'digires-motion-level',
} as const

const DEFAULTS = {
  surfaceStyle: 'filled' as SurfaceStyle,
  interactionStyle: 'soft' as InteractionStyle,
  motionLevel: 'all' as MotionLevel,
}

const DesignSystemContext = createContext<DesignSystemContextValue>({
  theme: 'light',
  resolvedTheme: 'light',
  surfaceStyle: DEFAULTS.surfaceStyle,
  interactionStyle: DEFAULTS.interactionStyle,
  motionLevel: DEFAULTS.motionLevel,
  setTheme: () => {},
  setSurfaceStyle: () => {},
  setInteractionStyle: () => {},
  setMotionLevel: () => {},
})

function readStoredValue<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  if (typeof window === 'undefined') return fallback
  try {
    const stored = localStorage.getItem(key)
    return stored && allowed.includes(stored as T) ? (stored as T) : fallback
  } catch {
    return fallback
  }
}

function writeStoredValue(key: string, value: string): void {
  try {
    localStorage.setItem(key, value)
  } catch {
    // Ignore storage quota or private-mode security errors
  }
}

export function DesignSystemProvider({ children }: { children: ReactNode }) {
  const { theme: nextTheme, setTheme: setNextTheme, resolvedTheme: nextResolved, forcedTheme } = useNextTheme()
  const [surfaceStyle, setSurfaceStyleState] = useState<SurfaceStyle>(() =>
    readStoredValue(STORAGE_KEYS.surfaceStyle, ['filled', 'translucent'] as const, DEFAULTS.surfaceStyle),
  )
  const [interactionStyle, setInteractionStyleState] = useState<InteractionStyle>(() =>
    readStoredValue(STORAGE_KEYS.interactionStyle, ['flat', 'soft'] as const, DEFAULTS.interactionStyle),
  )
  const [motionLevel, setMotionLevelState] = useState<MotionLevel>(() =>
    readStoredValue(STORAGE_KEYS.motionLevel, ['all', 'micro', 'none'] as const, DEFAULTS.motionLevel),
  )

  const theme = (nextTheme ?? 'light') as Theme
  const resolvedTheme = (forcedTheme ?? nextResolved ?? 'light') as ResolvedTheme

  useEffect(() => {
    const root = document.documentElement
    root.dataset.surfaceStyle = surfaceStyle
    root.dataset.interactionStyle = interactionStyle
    root.dataset.motionLevel = motionLevel
  }, [interactionStyle, motionLevel, surfaceStyle])

  const setTheme = useCallback((next: Theme) => {
    setNextTheme(next)
  }, [setNextTheme])

  // Dark-mode keyboard shortcut: Cmd+Shift+D (Mac) / Ctrl+Shift+D (other)
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || !e.shiftKey || e.key.toLowerCase() !== 'd') return
      const target = e.target as HTMLElement
      if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable) return
      e.preventDefault()
      const next = resolvedTheme === 'dark' ? 'light' : 'dark'
      setTheme(next)
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => document.removeEventListener('keydown', handleKeyDown)
  }, [resolvedTheme, setTheme])

  const setSurfaceStyle = useCallback((next: SurfaceStyle) => {
    setSurfaceStyleState(next)
    writeStoredValue(STORAGE_KEYS.surfaceStyle, next)
  }, [])

  const setInteractionStyle = useCallback((next: InteractionStyle) => {
    setInteractionStyleState(next)
    writeStoredValue(STORAGE_KEYS.interactionStyle, next)
  }, [])

  const setMotionLevel = useCallback((next: MotionLevel) => {
    setMotionLevelState(next)
    writeStoredValue(STORAGE_KEYS.motionLevel, next)
  }, [])

  const value = useMemo(
    () => ({
      theme,
      resolvedTheme,
      surfaceStyle,
      interactionStyle,
      motionLevel,
      setTheme,
      setSurfaceStyle,
      setInteractionStyle,
      setMotionLevel,
    }),
    [theme, resolvedTheme, surfaceStyle, interactionStyle, motionLevel, setTheme, setSurfaceStyle, setInteractionStyle, setMotionLevel],
  )

  return <DesignSystemContext.Provider value={value}>{children}</DesignSystemContext.Provider>
}

export function useDesignSystem() {
  return useContext(DesignSystemContext)
}

export function useTheme() {
  const { theme, resolvedTheme, setTheme } = useDesignSystem()
  return { theme, resolvedTheme, setTheme }
}

export type {
  Theme,
  SurfaceStyle,
  InteractionStyle,
  MotionLevel,
}
