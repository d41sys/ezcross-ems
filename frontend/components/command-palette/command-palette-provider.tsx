'use client'

import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { CommandPalette } from './command-palette'

interface CommandPaletteContextValue {
  openCommandPalette: () => void
  closeCommandPalette: () => void
  toggleCommandPalette: () => void
}

const NOOP: CommandPaletteContextValue = {
  openCommandPalette: () => {},
  closeCommandPalette: () => {},
  toggleCommandPalette: () => {},
}

const CommandPaletteContext = createContext<CommandPaletteContextValue>(NOOP)

export function useCommandPalette() {
  return useContext(CommandPaletteContext)
}

export function CommandPaletteProvider({ children }: { children: React.ReactNode }) {
  const [open, setOpen] = useState(false)

  const openCommandPalette = useCallback(() => setOpen(true), [])
  const closeCommandPalette = useCallback(() => setOpen(false), [])
  const toggleCommandPalette = useCallback(() => setOpen((o) => !o), [])

  // Global keyboard shortcut: Cmd+K / Ctrl+K
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault()
        e.stopPropagation()
        setOpen((o) => !o)
      }
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => document.removeEventListener('keydown', handleKeyDown)
  }, [])

  return (
    <CommandPaletteContext.Provider value={{ openCommandPalette, closeCommandPalette, toggleCommandPalette }}>
      {children}
      <CommandPalette open={open} onOpenChange={setOpen} />
    </CommandPaletteContext.Provider>
  )
}
