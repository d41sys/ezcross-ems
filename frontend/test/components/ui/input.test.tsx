import { render, screen, fireEvent } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import { Field, FieldLabel, Input } from '@/components/ui/input'

describe('Input', () => {
  it('renders input element', () => {
    render(<Input />)
    expect(screen.getByRole('textbox')).toBeInTheDocument()
  })

  it('renders label when provided', () => {
    render(<Input label="Email address" id="email" />)
    expect(screen.getByText('Email address')).toBeInTheDocument()
    const label = screen.getByText('Email address')
    expect(label.tagName).toBe('LABEL')
    expect(label).toHaveAttribute('for', 'email')
  })

  it('keeps two inputs of one field apart and lets the label name the first', () => {
    render(
      <Field>
        <FieldLabel>Range</FieldLabel>
        <Input aria-label="From" />
        <Input aria-label="To" />
      </Field>,
    )
    const [from, to] = screen.getAllByRole('textbox')
    expect(from.id).not.toBe(to.id)
    expect(screen.getByText('Range')).toHaveAttribute('for', from.id)
  })

  it('does not render label when not provided', () => {
    const { container } = render(<Input id="no-label" />)
    expect(container.querySelector('label')).toBeNull()
  })

  it('renders error message when error prop given', () => {
    render(<Input error="This field is required" />)
    const error = screen.getByText('This field is required')
    expect(error).toBeInTheDocument()
  })

  it('marks the field invalid when error prop given', () => {
    render(<Input error="Invalid value" />)
    expect(screen.getByRole('textbox')).toHaveAttribute('aria-invalid', 'true')
  })

  it('does not mark the field invalid without an error', () => {
    render(<Input />)
    expect(screen.getByRole('textbox')).not.toHaveAttribute('aria-invalid')
  })

  it('forwards onChange handler', () => {
    const onChange = vi.fn()
    render(<Input onChange={onChange} />)
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'hello' } })
    expect(onChange).toHaveBeenCalledOnce()
  })

  it('passes placeholder prop to input', () => {
    render(<Input placeholder="Enter text here" />)
    expect(screen.getByPlaceholderText('Enter text here')).toBeInTheDocument()
  })

  it('merges custom className', () => {
    render(<Input className="custom-input" />)
    expect(screen.getByRole('textbox').className).toContain('custom-input')
  })
  it('uses a compact rounded-md text field shape', () => {
    render(<Input />)
    const input = screen.getByRole('textbox')
    expect(input.className).toContain('rounded-md')
    expect(input.className).not.toContain('rounded-sm')
    expect(input.className).not.toContain('rounded-[var(--radius-lg)]')
  })
})
