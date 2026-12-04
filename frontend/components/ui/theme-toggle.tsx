'use client'

import { Moon, Sun } from '@/components/ui/solar-icons'
import { useDesignSystem } from '@/components/providers/design-system-provider'
import { ToggleGroup, ToggleGroupItem } from './toggle-group'

export function ThemeToggle({ className }: { className?: string }) {
  const { resolvedTheme, setTheme } = useDesignSystem()

  return (
    <ToggleGroup
      type="single"
      size="sm"
      value={resolvedTheme === 'dark' ? 'dark' : 'light'}
      onValueChange={(v) => setTheme(v as 'light' | 'dark')}
      aria-label="Color theme"
      className={className}
    >
      <ToggleGroupItem value="light" aria-label="Light mode">
        <Sun />
      </ToggleGroupItem>
      <ToggleGroupItem value="dark" aria-label="Dark mode">
        <Moon />
      </ToggleGroupItem>
    </ToggleGroup>
  )
}
