import { render, screen } from '@testing-library/react'
import { describe, it, expect } from 'vitest'
import { Progress } from '@/components/ui/progress'

describe('Progress', () => {
  it('renders progressbar role', () => {
    render(<Progress value={50} />)
    expect(screen.getByRole('progressbar')).toBeInTheDocument()
  })

  it('sets aria-valuenow to value', () => {
    render(<Progress value={42} />)
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '42')
  })

  it('sets aria-valuemin=0 and aria-valuemax=100 by default', () => {
    render(<Progress value={50} />)
    const bar = screen.getByRole('progressbar')
    expect(bar).toHaveAttribute('aria-valuemin', '0')
    expect(bar).toHaveAttribute('aria-valuemax', '100')
  })

  it('clamps value to max (does not exceed max)', () => {
    render(<Progress value={150} max={100} />)
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100')
  })

  it('clamps value to 0 when value is negative', () => {
    render(<Progress value={-10} />)
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '0')
  })

  it('renders label when provided', () => {
    render(<Progress value={60} label="Battery capacity" />)
    expect(screen.getByText('Battery capacity')).toBeInTheDocument()
  })

  it('does not render label element when label is not provided', () => {
    const { container } = render(<Progress value={60} />)
    expect(container.querySelector('span')).toBeNull()
  })

  it('respects custom max value', () => {
    render(<Progress value={5} max={10} />)
    const bar = screen.getByRole('progressbar')
    expect(bar).toHaveAttribute('aria-valuemax', '10')
    expect(bar).toHaveAttribute('aria-valuenow', '5')
  })
})
