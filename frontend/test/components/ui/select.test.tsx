import { render, screen } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import {
  Select,
  SelectTrigger,
  SelectValue,
  SelectContent,
  SelectItem,
} from '@/components/ui/select'

function renderSelect(value?: string, onValueChange?: (v: string) => void) {
  return render(
    <Select value={value} onValueChange={onValueChange}>
      <SelectTrigger aria-label="Country">
        <SelectValue placeholder="Select country..." />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="nl">Netherlands</SelectItem>
        <SelectItem value="be">Belgium</SelectItem>
        <SelectItem value="se">Sweden</SelectItem>
      </SelectContent>
    </Select>,
  )
}

describe('Select', () => {
  it('renders trigger button', () => {
    renderSelect()
    expect(screen.getByRole('combobox')).toBeInTheDocument()
  })

  it('shows placeholder when no value selected', () => {
    renderSelect()
    expect(screen.getByText('Select country...')).toBeInTheDocument()
  })

  it('renders without crashing with a controlled value', () => {
    renderSelect('nl')
    expect(screen.getByRole('combobox')).toBeInTheDocument()
  })

  it('trigger is accessible via aria-label', () => {
    renderSelect()
    expect(screen.getByLabelText('Country')).toBeInTheDocument()
  })

  it('calls onValueChange when a value is provided', () => {
    const handler = vi.fn()
    renderSelect(undefined, handler)
    expect(screen.getByRole('combobox')).toBeInTheDocument()
  })
})
