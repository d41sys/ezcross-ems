import { render, screen } from '@testing-library/react'
import { describe, it, expect } from 'vitest'
import { Avatar } from '@/components/ui/avatar'

describe('Avatar', () => {
  it('renders initials from a full name (two words → first letters uppercased)', () => {
    render(<Avatar name="John Doe" />)
    expect(screen.getByText('JD')).toBeInTheDocument()
  })

  it('renders initials from a single name (first two chars uppercased)', () => {
    render(<Avatar name="Alice" />)
    expect(screen.getByText('AL')).toBeInTheDocument()
  })

  it('renders initials using first and last word when name has more than two words', () => {
    render(<Avatar name="Mary Jane Watson" />)
    expect(screen.getByText('MW')).toBeInTheDocument()
  })

  it('sets aria-label to the name', () => {
    render(<Avatar name="John Doe" />)
    expect(screen.getByLabelText('John Doe')).toBeInTheDocument()
  })
})
