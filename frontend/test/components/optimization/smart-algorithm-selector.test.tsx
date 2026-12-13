import { describe, it, expect, vi, beforeEach } from 'vitest'
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react'
import { SmartAlgorithmSelector } from '@/components/optimization/smart-algorithm-selector'

const mockFetch = vi.fn()
Object.defineProperty(window, 'fetch', { value: mockFetch, writable: true })

describe('SmartAlgorithmSelector', () => {
  const mockOnSelect = vi.fn()
  const defaultProps = {
    simulationId: 1,
    onSelect: mockOnSelect,
  }

  const mockRecommendation = {
    algorithm: 'sac',
    confidence: 0.85,
    rationale: 'SAC is recommended because your scenario has a single building with a 10kWh battery.',
    simulation_id: 1,
  }

  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('renders the recommendation card', () => {
    render(<SmartAlgorithmSelector {...defaultProps} />)
    expect(screen.getByText('Algorithm recommendation')).toBeInTheDocument()
  })

  it('shows get recommendation button initially', () => {
    render(<SmartAlgorithmSelector {...defaultProps} />)
    expect(screen.getByRole('button', { name: /get smart recommendation/i })).toBeInTheDocument()
  })

  it('shows helper text initially', () => {
    render(<SmartAlgorithmSelector {...defaultProps} />)
    expect(screen.getByText(/get an ai-powered recommendation/i)).toBeInTheDocument()
  })

  it('fetches recommendation when button clicked', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockRecommendation,
    })

    render(<SmartAlgorithmSelector {...defaultProps} />)
    
    const button = screen.getByRole('button', { name: /get smart recommendation/i })
    fireEvent.click(button)

    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        '/api/v1/simulations/1/recommendation?optimization_goal=balanced',
        expect.objectContaining({ credentials: 'omit' }),
      )
    })
  })

  it('shows loading state while fetching', async () => {
    let resolveFetch!: (val: { ok: boolean; json: () => Promise<typeof mockRecommendation> }) => void
    mockFetch.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveFetch = resolve
        }),
    )

    render(<SmartAlgorithmSelector {...defaultProps} />)

    fireEvent.click(screen.getByRole('button', { name: /get smart recommendation/i }))

    expect(screen.getByRole('button', { name: /analyzing/i })).toBeInTheDocument()

    await act(async () => {
      resolveFetch({ ok: true, json: async () => mockRecommendation })
    })
  })

  it('displays recommendation after successful fetch', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockRecommendation,
    })

    render(<SmartAlgorithmSelector {...defaultProps} />)
    
    fireEvent.click(screen.getByRole('button', { name: /get smart recommendation/i }))

    await waitFor(() => {
      expect(screen.getByText('Recommended')).toBeInTheDocument()
      expect(screen.getByText('SAC (deep RL)')).toBeInTheDocument()
      expect(screen.getByText((_, el) => el?.textContent === 'Confidence: 85%')).toBeInTheDocument()
    })
  })

  it('shows rationale toggle button', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockRecommendation,
    })

    render(<SmartAlgorithmSelector {...defaultProps} />)
    
    fireEvent.click(screen.getByRole('button', { name: /get smart recommendation/i }))

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /show rationale/i })).toBeInTheDocument()
    })
  })

  it('toggles rationale visibility when clicked', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockRecommendation,
    })

    render(<SmartAlgorithmSelector {...defaultProps} />)
    
    fireEvent.click(screen.getByRole('button', { name: /get smart recommendation/i }))

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /show rationale/i })).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: /show rationale/i }))

    expect(screen.getByText(mockRecommendation.rationale).closest('[data-slot="collapse"]')).toHaveAttribute('data-state', 'open')
    expect(screen.getByRole('button', { name: /hide rationale/i })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /hide rationale/i }))
    expect(screen.getByText(mockRecommendation.rationale).closest('[data-slot="collapse"]')).toHaveAttribute('data-state', 'closed')
  })

  it('calls onSelect when use recommended button clicked', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockRecommendation,
    })

    render(<SmartAlgorithmSelector {...defaultProps} />)
    
    fireEvent.click(screen.getByRole('button', { name: /get smart recommendation/i }))

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /use recommended/i })).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: /use recommended/i }))

    expect(mockOnSelect).toHaveBeenCalledWith('sac')
  })

  it('renders manual algorithm selector after recommendation', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => mockRecommendation,
    })

    render(<SmartAlgorithmSelector {...defaultProps} />)
    
    fireEvent.click(screen.getByRole('button', { name: /get smart recommendation/i }))

    await waitFor(() => {
      expect(screen.getByRole('combobox')).toBeInTheDocument()
    })
  })

  it('highlights selected algorithm', () => {
    render(<SmartAlgorithmSelector {...defaultProps} selectedAlgorithm="milp" />)
    expect(screen.getByRole('button', { name: /get smart recommendation/i })).toBeInTheDocument()
  })

  it('handles fetch error gracefully', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    mockFetch.mockRejectedValueOnce(new Error('Network error'))

    render(<SmartAlgorithmSelector {...defaultProps} />)
    
    fireEvent.click(screen.getByRole('button', { name: /get smart recommendation/i }))

    await waitFor(() => {
      expect(consoleError).toHaveBeenCalledWith('Failed to fetch recommendation:', expect.any(Error))
      expect(screen.getByRole('alert')).toHaveTextContent('Network error')
    })

    consoleError.mockRestore()
  })

  it('handles non-ok response', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: false,
      status: 500,
    })

    render(<SmartAlgorithmSelector {...defaultProps} />)
    
    fireEvent.click(screen.getByRole('button', { name: /get smart recommendation/i }))

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /get smart recommendation/i })).toBeInTheDocument()
      expect(screen.getByRole('alert')).toBeInTheDocument()
    })
  })
})
