import { describe, expect, it, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { AlgorithmFilterBar, FilterSection } from '@/components/optimization/algorithm-filter-bar'

describe('AlgorithmFilterBar', () => {
  it('renders nothing when no filters and no children', () => {
    const { container } = render(<AlgorithmFilterBar filters={[]} />)
    expect(container.firstChild).toBeNull()
  })

  it('renders filter chips with labels and values', () => {
    const filters = [
      { id: 'algo', label: 'Algorithm', value: 'SAC', onRemove: vi.fn() },
      { id: 'cost', label: 'Max Cost', value: '€50', onRemove: vi.fn() },
    ]
    render(<AlgorithmFilterBar filters={filters} />)

    expect(screen.getByText(/Algorithm: SAC/)).toBeInTheDocument()
    expect(screen.getByText(/Max Cost: €50/)).toBeInTheDocument()
  })

  it('calls onRemove when chip remove button is clicked', () => {
    const onRemove = vi.fn()
    const filters = [{ id: 'algo', label: 'Algorithm', value: 'MILP', onRemove }]
    render(<AlgorithmFilterBar filters={filters} />)

    const removeBtn = screen.getByRole('button', { name: /Remove Algorithm filter/ })
    fireEvent.click(removeBtn)

    expect(onRemove).toHaveBeenCalledTimes(1)
  })

  it('shows "Clear all" button when more than one filter', () => {
    const filters = [
      { id: 'a', label: 'A', value: '1', onRemove: vi.fn() },
      { id: 'b', label: 'B', value: '2', onRemove: vi.fn() },
    ]
    render(<AlgorithmFilterBar filters={filters} onClearAll={vi.fn()} />)

    expect(screen.getByText('Clear all')).toBeInTheDocument()
  })

  it('does not show "Clear all" with single filter', () => {
    const filters = [{ id: 'a', label: 'A', value: '1', onRemove: vi.fn() }]
    render(<AlgorithmFilterBar filters={filters} onClearAll={vi.fn()} />)

    expect(screen.queryByText('Clear all')).not.toBeInTheDocument()
  })

  it('calls onClearAll when "Clear all" is clicked', () => {
    const onClearAll = vi.fn()
    const filters = [
      { id: 'a', label: 'A', value: '1', onRemove: vi.fn() },
      { id: 'b', label: 'B', value: '2', onRemove: vi.fn() },
    ]
    render(<AlgorithmFilterBar filters={filters} onClearAll={onClearAll} />)

    fireEvent.click(screen.getByText('Clear all'))
    expect(onClearAll).toHaveBeenCalledTimes(1)
  })

  it('renders children alongside filters', () => {
    render(
      <AlgorithmFilterBar filters={[]} className="test-class">
        <span>Custom content</span>
      </AlgorithmFilterBar>
    )

    expect(screen.getByText('Custom content')).toBeInTheDocument()
  })
})

describe('FilterSection', () => {
  it('renders label and children', () => {
    render(
      <FilterSection label="Algorithm Type">
        <select>
          <option>SAC</option>
        </select>
      </FilterSection>
    )

    expect(screen.getByText('Algorithm Type')).toBeInTheDocument()
    expect(screen.getByText('SAC')).toBeInTheDocument()
  })
})
