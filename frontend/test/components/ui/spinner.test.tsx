import { render, screen } from '@testing-library/react'
import { describe, it, expect } from 'vitest'
import { Spinner } from '@/components/ui/spinner'

describe('Spinner', () => {
  it('renders with role="status"', () => {
    render(<Spinner />)
    const spinner = screen.getByRole('status')
    expect(spinner).toBeInTheDocument()
  })

  it('has default aria-label of Loading', () => {
    render(<Spinner />)
    expect(screen.getByRole('status')).toHaveAttribute('aria-label', 'Loading')
  })

  it('accepts custom aria-label', () => {
    render(<Spinner aria-label="Please wait" />)
    expect(screen.getByRole('status')).toHaveAttribute('aria-label', 'Please wait')
  })

  it('accepts custom className', () => {
    render(<Spinner className="custom-test-class" />)
    expect(screen.getByRole('status').getAttribute('class')).toContain('custom-test-class')
  })

  it('renders 9 dots for the 3x3 matrix', () => {
    const { container } = render(<Spinner />)
    const dots = container.querySelectorAll('span[aria-hidden="true"]')
    expect(dots.length).toBe(9)
  })

  it('renders label in eyebrow style', () => {
    render(<Spinner label="Calculating dispatch…" />)
    const label = screen.getByText('Calculating dispatch…')
    expect(label).toBeInTheDocument()
    expect(label.className).toContain('text-eyebrow')
  })
})
