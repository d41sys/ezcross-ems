'use client'

import { createContext, useContext, useMemo, useState, type ReactNode } from 'react'

interface HeaderStateValue {
  title: string | null
  parentTitle: string | null
  meta: string | null
  setHeaderState: (next: { title?: string | null; parentTitle?: string | null; meta?: string | null }) => void
  clearHeaderState: () => void
}

const HeaderStateContext = createContext<HeaderStateValue | null>(null)

export function HeaderStateProvider({ children }: { children: ReactNode }) {
  const [title, setTitle] = useState<string | null>(null)
  const [parentTitle, setParentTitle] = useState<string | null>(null)
  const [meta, setMeta] = useState<string | null>(null)

  const value = useMemo<HeaderStateValue>(() => ({
    title,
    parentTitle,
    meta,
    setHeaderState: (next) => {
      setTitle(next.title ?? null)
      setParentTitle(next.parentTitle ?? null)
      setMeta(next.meta ?? null)
    },
    clearHeaderState: () => {
      setTitle(null)
      setParentTitle(null)
      setMeta(null)
    },
  }), [meta, parentTitle, title])

  return (
    <HeaderStateContext.Provider value={value}>
      {children}
    </HeaderStateContext.Provider>
  )
}

export function useHeaderState() {
  const context = useContext(HeaderStateContext)
  if (!context) {
    throw new Error('useHeaderState must be used within HeaderStateProvider')
  }
  return context
}

/** Header state when rendered inside the dashboard shell; null elsewhere (stories, tests, embeds). */
export function useOptionalHeaderState() {
  return useContext(HeaderStateContext)
}
