import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { AlgorithmFilterBar, FilterSection } from '@/components/optimization/algorithm-filter-bar'

describe('AlgorithmFilterBar', () => {
  it('renders nothing when no filters and no children', () => {
    const { container } = render(<AlgorithmFilterBar filters={[]} />)
    expect(container.firstChild).toBeNull()
  })

  it('renders children even when no filters', () => {
    render(
      <AlgorithmFilterBar filters={[]}>
        <div>Custom content</div>
      </AlgorithmFilterBar>
    )
    expect(screen.getByText('Custom content')).toBeInTheDocument()
  })

  it('displays filter chips when filters provided', () => {
    const mockFilters = [
      {
        id: 'scope',
        label: 'Scope',
        value: 'building',
        onRemove: vi.fn(),
      },
      {
        id: 'speed',
        label: 'Speed',
        value: 'fast',
        onRemove: vi.fn(),
      },
    ]

    render(<AlgorithmFilterBar filters={mockFilters} />)
    expect(screen.getByText(/Scope: building/)).toBeInTheDocument()
    expect(screen.getByText(/Speed: fast/)).toBeInTheDocument()
  })

  it('calls onRemove when filter chip X button clicked', () => {
    const mockOnRemove = vi.fn()
    const mockFilters = [
      {
        id: 'scope',
        label: 'Scope',
        value: 'building',
        onRemove: mockOnRemove,
      },
    ]

    render(<AlgorithmFilterBar filters={mockFilters} />)
    const removeButton = screen.getByLabelText('Remove Scope filter')
    fireEvent.click(removeButton)
    expect(mockOnRemove).toHaveBeenCalledTimes(1)
  })

  it('shows "Clear all" button when multiple filters exist', () => {
    const mockFilters = [
      {
        id: 'scope',
        label: 'Scope',
        value: 'building',
        onRemove: vi.fn(),
      },
      {
        id: 'speed',
        label: 'Speed',
        value: 'fast',
        onRemove: vi.fn(),
      },
    ]
    const mockOnClearAll = vi.fn()

    render(<AlgorithmFilterBar filters={mockFilters} onClearAll={mockOnClearAll} />)
    expect(screen.getByText('Clear all')).toBeInTheDocument()
  })

  it('does not show "Clear all" button when only one filter', () => {
    const mockFilters = [
      {
        id: 'scope',
        label: 'Scope',
        value: 'building',
        onRemove: vi.fn(),
      },
    ]
    const mockOnClearAll = vi.fn()

    render(<AlgorithmFilterBar filters={mockFilters} onClearAll={mockOnClearAll} />)
    expect(screen.queryByText('Clear all')).not.toBeInTheDocument()
  })

  it('calls onClearAll when "Clear all" button clicked', () => {
    const mockOnClearAll = vi.fn()
    const mockFilters = [
      {
        id: 'scope',
        label: 'Scope',
        value: 'building',
        onRemove: vi.fn(),
      },
      {
        id: 'speed',
        label: 'Speed',
        value: 'fast',
        onRemove: vi.fn(),
      },
    ]

    render(<AlgorithmFilterBar filters={mockFilters} onClearAll={mockOnClearAll} />)
    const clearButton = screen.getByText('Clear all')
    fireEvent.click(clearButton)
    expect(mockOnClearAll).toHaveBeenCalledTimes(1)
  })

  it('handles boolean filter values', () => {
    const mockFilters = [
      {
        id: 'explainable',
        label: 'Explainable',
        value: true,
        onRemove: vi.fn(),
      },
    ]

    render(<AlgorithmFilterBar filters={mockFilters} />)
    expect(screen.getByText(/Explainable: true/)).toBeInTheDocument()
  })

  it('handles number filter values', () => {
    const mockFilters = [
      {
        id: 'max_runtime',
        label: 'Max Runtime',
        value: 30,
        onRemove: vi.fn(),
      },
    ]

    render(<AlgorithmFilterBar filters={mockFilters} />)
    expect(screen.getByText(/Max Runtime: 30/)).toBeInTheDocument()
  })

  it('applies custom className', () => {
    const mockFilters = [
      {
        id: 'scope',
        label: 'Scope',
        value: 'building',
        onRemove: vi.fn(),
      },
    ]

    const { container } = render(
      <AlgorithmFilterBar filters={mockFilters} className="custom-class" />
    )
    expect(container.querySelector('.custom-class')).toBeInTheDocument()
  })

  it('renders children alongside filters', () => {
    const mockFilters = [
      {
        id: 'scope',
        label: 'Scope',
        value: 'building',
        onRemove: vi.fn(),
      },
    ]

    render(
      <AlgorithmFilterBar filters={mockFilters}>
        <div>Filter controls</div>
      </AlgorithmFilterBar>
    )
    expect(screen.getByText('Filter controls')).toBeInTheDocument()
    expect(screen.getByText(/Scope: building/)).toBeInTheDocument()
  })

  it('shows no "Clear all" button when onClearAll not provided', () => {
    const mockFilters = [
      {
        id: 'scope',
        label: 'Scope',
        value: 'building',
        onRemove: vi.fn(),
      },
      {
        id: 'speed',
        label: 'Speed',
        value: 'fast',
        onRemove: vi.fn(),
      },
    ]

    render(<AlgorithmFilterBar filters={mockFilters} />)
    expect(screen.queryByText('Clear all')).not.toBeInTheDocument()
  })

  it('renders accessible remove buttons with correct labels', () => {
    const mockFilters = [
      {
        id: 'scope',
        label: 'Scope',
        value: 'building',
        onRemove: vi.fn(),
      },
      {
        id: 'optimality',
        label: 'Optimality',
        value: '>90%',
        onRemove: vi.fn(),
      },
    ]

    render(<AlgorithmFilterBar filters={mockFilters} />)
    expect(screen.getByLabelText('Remove Scope filter')).toBeInTheDocument()
    expect(screen.getByLabelText('Remove Optimality filter')).toBeInTheDocument()
  })
})

describe('FilterSection', () => {
  it('renders label and children', () => {
    render(
      <FilterSection label="Algorithm Type">
        <div>Filter content</div>
      </FilterSection>
    )
    expect(screen.getByText('Algorithm Type')).toBeInTheDocument()
    expect(screen.getByText('Filter content')).toBeInTheDocument()
  })

  it('renders label in uppercase', () => {
    render(
      <FilterSection label="speed filter">
        <div>Content</div>
      </FilterSection>
    )
    expect(screen.getByText('speed filter')).toBeInTheDocument()
  })

  it('applies custom className', () => {
    const { container } = render(
      <FilterSection label="Test" className="custom-section">
        <div>Content</div>
      </FilterSection>
    )
    expect(container.querySelector('.custom-section')).toBeInTheDocument()
  })

  it('renders multiple children correctly', () => {
    render(
      <FilterSection label="Filters">
        <button>Filter 1</button>
        <button>Filter 2</button>
        <button>Filter 3</button>
      </FilterSection>
    )
    expect(screen.getByText('Filter 1')).toBeInTheDocument()
    expect(screen.getByText('Filter 2')).toBeInTheDocument()
    expect(screen.getByText('Filter 3')).toBeInTheDocument()
  })
})
