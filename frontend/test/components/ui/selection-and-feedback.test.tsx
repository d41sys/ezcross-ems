import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { Alert } from '@/components/ui/alert'
import { Switch } from '@/components/ui/switch'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'

describe('ToggleGroup', () => {
  it('selects an item and never deselects in single mode', () => {
    const onValueChange = vi.fn()
    render(
      <ToggleGroup type="single" defaultValue="nl" onValueChange={onValueChange} aria-label="Market">
        <ToggleGroupItem value="nl">NL</ToggleGroupItem>
        <ToggleGroupItem value="se">SE</ToggleGroupItem>
      </ToggleGroup>,
    )
    fireEvent.click(screen.getByRole('radio', { name: 'SE' }))
    expect(onValueChange).toHaveBeenLastCalledWith('se')
    fireEvent.click(screen.getByRole('radio', { name: 'SE' }))
    expect(onValueChange).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('radio', { name: 'SE' })).toHaveAttribute('data-state', 'on')
  })
})

describe('Switch', () => {
  it('calls onToggle when clicked', () => {
    const onToggle = vi.fn()
    render(<Switch isChecked={false} onToggle={onToggle} label="Motion level" />)
    fireEvent.click(screen.getByRole('switch', { name: 'Motion level' }))
    expect(onToggle).toHaveBeenCalledOnce()
  })
})

describe('Alert', () => {
  it('renders message with alert semantics', () => {
    render(<Alert variant="danger" description="Validation failed" />)
    expect(screen.getByRole('alert')).toHaveTextContent('Validation failed')
  })
})
