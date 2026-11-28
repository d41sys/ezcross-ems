import { render, screen, fireEvent } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import { Textarea } from '@/components/ui/input'

describe('Textarea', () => {
  it('renders textarea element', () => {
    render(<Textarea />)
    expect(screen.getByRole('textbox')).toBeInTheDocument()
    expect(screen.getByRole('textbox').tagName).toBe('TEXTAREA')
  })

  it('renders label when provided', () => {
    render(<Textarea label="Description" id="desc" />)
    const label = screen.getByText('Description')
    expect(label.tagName).toBe('LABEL')
    expect(label).toHaveAttribute('for', 'desc')
  })

  it('does not render label when not provided', () => {
    const { container } = render(<Textarea />)
    expect(container.querySelector('label')).toBeNull()
  })

  it('renders error message when error prop given', () => {
    render(<Textarea error="This field is required" />)
    const error = screen.getByText('This field is required')
    expect(error).toBeInTheDocument()
  })

  it('defaults to 4 rows', () => {
    render(<Textarea />)
    const textarea = screen.getByRole('textbox') as HTMLTextAreaElement
    expect(textarea.rows).toBe(4)
  })

  it('accepts custom rows prop', () => {
    render(<Textarea rows={8} />)
    const textarea = screen.getByRole('textbox') as HTMLTextAreaElement
    expect(textarea.rows).toBe(8)
  })

  it('forwards onChange handler', () => {
    const onChange = vi.fn()
    render(<Textarea onChange={onChange} />)
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'new text' } })
    expect(onChange).toHaveBeenCalledOnce()
  })

  it('renders error with role="alert"', () => {
    render(<Textarea error="Something went wrong" />)
    expect(screen.getByRole('alert')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Something went wrong')
  })
})
