import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { Database } from '@/components/ui/solar-icons'
import { EmptyState } from '@/components/ui/empty-state'
import { Button } from '@/components/ui/button'

describe('EmptyState', () => {
  it('renders with role="status" and title', () => {
    render(<EmptyState title="No records available." />)
    expect(screen.getByRole('status')).toBeInTheDocument()
    expect(screen.getByText('No records available.')).toBeInTheDocument()
  })

  it('renders explicit title, description, and custom icon', () => {
    render(
      <EmptyState
        icon={<Database data-testid="custom-icon" className="size-5" />}
        title="Custom Title"
        description="Detailed description for this empty state."
      />,
    )
    expect(screen.getByText('Custom Title')).toBeInTheDocument()
    expect(screen.getByText('Detailed description for this empty state.')).toBeInTheDocument()
    expect(screen.getByTestId('custom-icon')).toBeInTheDocument()
  })

  it('renders action and calls onReset handler with custom label', () => {
    const onReset = vi.fn()
    render(
      <EmptyState
        title="Filtered out"
        description="No results match your criteria."
        action={<Button size="sm">Create new</Button>}
        onReset={onReset}
        resetLabel="Clear query"
      />,
    )

    expect(screen.getByRole('button', { name: 'Create new' })).toBeInTheDocument()
    const resetBtn = screen.getByRole('button', { name: /clear query/i })
    fireEvent.click(resetBtn)
    expect(onReset).toHaveBeenCalledOnce()
  })
})
