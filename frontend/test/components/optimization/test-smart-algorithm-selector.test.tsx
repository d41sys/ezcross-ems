import { describe, expect, it, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { SmartAlgorithmSelector } from '@/components/optimization/smart-algorithm-selector'

// Mock fetch globally
const mockFetch = vi.fn()
vi.stubGlobal('fetch', mockFetch)

beforeEach(() => {
  mockFetch.mockReset()
})

describe('SmartAlgorithmSelector', () => {
  it('renders initial state with recommendation button', () => {
    render(
      <SmartAlgorithmSelector simulationId={1} onSelect={vi.fn()} />
    )

    expect(screen.getByText('Algorithm recommendation')).toBeInTheDocument()
    expect(screen.getByText('Get smart recommendation')).toBeInTheDocument()
  })

  it('shows loading state while fetching', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        algorithm: 'sac',
        confidence: 0.85,
        rationale: 'Recommended for battery optimization.',
      }),
    })

    render(
      <SmartAlgorithmSelector simulationId={1} onSelect={vi.fn()} />
    )

    fireEvent.click(screen.getByText('Get smart recommendation'))

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /analyzing/i })).toBeInTheDocument()
    })
  })

  it('displays recommendation after fetch', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        algorithm: 'milp',
        confidence: 0.92,
        rationale: 'Small problem size, optimal solution guaranteed.',
      }),
    })

    render(
      <SmartAlgorithmSelector simulationId={42} onSelect={vi.fn()} />
    )

    fireEvent.click(screen.getByText('Get smart recommendation'))

    await waitFor(() => {
      expect(screen.getByText('MILP (Optimal)')).toBeInTheDocument()
      expect(screen.getByText((_, el) => el?.textContent === 'Confidence: 92%')).toBeInTheDocument()
    })
  })

  it('shows rationale when toggled', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        algorithm: 'sac',
        confidence: 0.85,
        rationale: 'Fast inference for single battery.',
      }),
    })

    render(
      <SmartAlgorithmSelector simulationId={1} onSelect={vi.fn()} />
    )

    fireEvent.click(screen.getByText('Get smart recommendation'))

    await waitFor(() => {
      expect(screen.getByText('SAC (deep RL)')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByText('Show rationale'))

    expect(screen.getByText('Fast inference for single battery.')).toBeInTheDocument()
  })

  it('calls onSelect when "Use recommended" is clicked', async () => {
    const onSelect = vi.fn()
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        algorithm: 'sac',
        confidence: 0.85,
        rationale: 'Recommended.',
      }),
    })

    render(
      <SmartAlgorithmSelector simulationId={1} onSelect={onSelect} />
    )

    fireEvent.click(screen.getByText('Get smart recommendation'))

    await waitFor(() => {
      expect(screen.getByText('Use recommended')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByText('Use recommended'))
    expect(onSelect).toHaveBeenCalledWith('sac')
  })

  it('fetches with correct URL', async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        algorithm: 'sac',
        confidence: 0.8,
        rationale: 'Test.',
      }),
    })

    render(
      <SmartAlgorithmSelector simulationId={99} onSelect={vi.fn()} />
    )

    fireEvent.click(screen.getByText('Get smart recommendation'))

    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledWith(
        '/api/v1/simulations/99/recommendation?optimization_goal=balanced',
        expect.objectContaining({ credentials: 'omit' }),
      )
    })
  })

  it('handles fetch failure gracefully', async () => {
    mockFetch.mockRejectedValueOnce(new Error('Network error'))

    render(
      <SmartAlgorithmSelector simulationId={1} onSelect={vi.fn()} />
    )

    fireEvent.click(screen.getByText('Get smart recommendation'))

    await waitFor(() => {
      // Should return to initial state, not crash
      expect(screen.getByText('Get smart recommendation')).toBeInTheDocument()
    })
  })
})
