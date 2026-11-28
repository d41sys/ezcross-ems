import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Alert } from '@/components/ui/alert'

vi.mock('@/components/providers/design-system-provider', () => ({
  useDesignSystem: () => ({
    resolvedTheme: 'dark',
    setTheme: vi.fn(),
  }),
}))

describe('Alert feedback contract', () => {
  it('uses vertically-centered feedback styling with status tokens', () => {
    render(<Alert variant="danger" description="Validation failed" />)
    const alert = screen.getByRole('alert')
    expect(alert.className).toContain('items-center')
    expect(alert.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    expect(alert.className).toContain('bg-(--danger-surface)')
    expect(alert.className).toContain('border-(--danger-border)')
  })
})
