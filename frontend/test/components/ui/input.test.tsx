import { render, screen, fireEvent } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import { Checkbox } from '@/components/ui/checkbox'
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

  it('lets the label of a field name its only control', () => {
    render(
      <Field>
        <FieldLabel>Capacity</FieldLabel>
        <Input />
      </Field>,
    )
    expect(screen.getByRole('textbox', { name: 'Capacity' })).toBeInTheDocument()
  })

  it('names the group, and switches nothing on a click, when the field has several controls', () => {
    const onCheckedChange = vi.fn()
    render(
      <Field>
        <FieldLabel>Scopes</FieldLabel>
        <label><Checkbox checked onCheckedChange={onCheckedChange} />read</label>
        <label><Checkbox checked={false} onCheckedChange={onCheckedChange} />write</label>
      </Field>,
    )
    expect(screen.getByRole('group', { name: 'Scopes' })).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: 'read' })).toBeInTheDocument()
    fireEvent.click(screen.getByText('Scopes'))
    expect(onCheckedChange).not.toHaveBeenCalled()
    fireEvent.click(screen.getByText('write'))
    expect(onCheckedChange).toHaveBeenCalledOnce()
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
