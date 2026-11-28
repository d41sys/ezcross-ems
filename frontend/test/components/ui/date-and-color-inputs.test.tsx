import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ColorInput } from '@/components/ui/color-input'
import { DatePicker } from '@/components/ui/date-picker'

describe('DatePicker', () => {
  it('renders the selected day and navigates months', () => {
    const selected = new Date(2026, 3, 22)
    const onChange = vi.fn()

    render(<DatePicker value={selected} onChange={onChange} defaultOpen />)
    expect(screen.getByRole('button', { name: selected.toLocaleDateString() })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /next month/i }))
    expect(screen.getByText('May 2026')).toBeInTheDocument()
  })
})

describe('ColorInput', () => {
  it('marks the selected swatch and reports picks', () => {
    const onChange = vi.fn()
    render(<ColorInput value="#22c55e" onChange={onChange} />)

    const hexInput = screen.getByLabelText(/hex colour code/i)
    expect(hexInput).toHaveAttribute('data-slot', 'input')

    expect(screen.getByRole('option', { name: '#22c55e' })).toHaveAttribute('aria-selected', 'true')

    fireEvent.click(screen.getByRole('option', { name: '#3b82f6' }))
    expect(onChange).toHaveBeenCalled()
  })
})
