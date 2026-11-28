import { render, screen, fireEvent } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import { Badge, statusToBadgeVariant, BadgeGroup } from '@/components/ui/badge'

describe('Badge', () => {
  it('renders children', () => {
    render(<Badge>Active</Badge>)
    expect(screen.getByText('Active')).toBeInTheDocument()
  })

  it('renders as a span element', () => {
    render(<Badge>Span Badge</Badge>)
    expect(screen.getByText('Span Badge').tagName).toBe('SPAN')
  })

  it('renders dot indicator when dot is true', () => {
    const { container } = render(<Badge dot variant="success">Connected</Badge>)
    const dot = container.querySelector('[aria-hidden="true"]')
    expect(dot).toBeInTheDocument()
    expect(dot?.className).toContain('rounded-full')
  })

  it('renders remove button and handles onRemove callback', () => {
    const onRemove = vi.fn()
    render(<Badge onRemove={onRemove}>Dismissible</Badge>)
    const button = screen.getByRole('button', { name: 'Remove Dismissible' })
    expect(button).toBeInTheDocument()
    fireEvent.click(button)
    expect(onRemove).toHaveBeenCalledTimes(1)
  })

  it('correctly maps statuses via statusToBadgeVariant', () => {
    expect(statusToBadgeVariant('completed')).toBe('success')
    expect(statusToBadgeVariant('running')).toBe('brand')
    expect(statusToBadgeVariant('failed')).toBe('danger')
    expect(statusToBadgeVariant('fresh')).toBe('success')
    expect(statusToBadgeVariant('stale')).toBe('warning')
    expect(statusToBadgeVariant('not_run')).toBe('info')
    expect(statusToBadgeVariant('unknown_status')).toBe('neutral')
  })

})
