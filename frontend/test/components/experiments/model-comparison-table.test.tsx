import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import ModelComparisonTable from '@/components/experiments/model-comparison-table'
import * as modelsApi from '@/lib/api/models'
import type { ModelComparisonResponse } from '@/lib/api/models'

// Mock the API module
vi.mock('@/lib/api/models', () => ({
  getModelComparison: vi.fn(),
}))

describe('ModelComparisonTable', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('renders loading state initially', async () => {
    let resolvePromise: (value: ModelComparisonResponse) => void
    const promise = new Promise<ModelComparisonResponse>((resolve) => {
      resolvePromise = resolve
    })

    vi.mocked(modelsApi.getModelComparison).mockReturnValue(promise)

    const { container: _container } = render(<ModelComparisonTable />)

    // Component starts in loading state
    // Check that it's not showing the error or data state
    expect(screen.queryByText('Model Performance Metrics')).toBeNull()
    expect(screen.queryByText('Error')).toBeNull()

    // Resolve to clean up
    resolvePromise!({
      models: [],
      best_model: 'tide',
      dataset: 'test',
      comparison_time_ms: 1,
    })
  })

  it('renders model comparison data', async () => {
    const mockData = {
      models: [
        {
          id: 'tide',
          name: 'TiDE',
          smape: 12.3,
          mae: 45.2,
          rmse: 67.8,
          r2: 0.89,
          status: 'trained' as const,
        },
        {
          id: 'gru',
          name: 'GRU',
          smape: 99.9,
          mae: 999.9,
          rmse: 999.9,
          r2: 0.0,
          status: 'placeholder' as const,
        },
      ],
      best_model: 'tide',
      dataset: 'innova_building_2026',
      comparison_time_ms: 1.23,
    }

    vi.mocked(modelsApi.getModelComparison).mockResolvedValue(mockData)

    render(<ModelComparisonTable />)

    // Wait for data to load
    await waitFor(() => {
      expect(screen.getByText('Model Performance Metrics')).toBeTruthy()
    })

    // Should show TiDE model (use getAllByText since it appears twice)
    expect(screen.getAllByText('TiDE').length).toBeGreaterThan(0)
    expect(screen.getByText('Best')).toBeTruthy()

    // Should show GRU model
    expect(screen.getByText('GRU')).toBeTruthy()

    // Should show metrics
    expect(screen.getByText('12.30')).toBeTruthy()
    expect(screen.getByText('45.20')).toBeTruthy()

    // Should show placeholder note
    expect(screen.getByText(/Models marked as "Placeholder"/)).toBeTruthy()
  })

  it('renders error state', async () => {
    vi.mocked(modelsApi.getModelComparison).mockRejectedValue(
      new Error('Network error')
    )

    render(<ModelComparisonTable />)

    await waitFor(() => {
      expect(screen.getByText('Error')).toBeTruthy()
      expect(screen.getByText('Network error')).toBeTruthy()
    })
  })

  it('sorts models by SMAPE', async () => {
    const mockData = {
      models: [
        {
          id: 'gru',
          name: 'GRU',
          smape: 99.9,
          mae: 999.9,
          rmse: 999.9,
          r2: 0.0,
          status: 'placeholder' as const,
        },
        {
          id: 'tide',
          name: 'TiDE',
          smape: 12.3,
          mae: 45.2,
          rmse: 67.8,
          r2: 0.89,
          status: 'trained' as const,
        },
      ],
      best_model: 'tide',
      dataset: 'innova_building_2026',
      comparison_time_ms: 1.23,
    }

    vi.mocked(modelsApi.getModelComparison).mockResolvedValue(mockData)

    render(<ModelComparisonTable />)

    await waitFor(() => {
      expect(screen.getByText('Model Performance Metrics')).toBeTruthy()
    })

    // Get all rows
    const rows = document.querySelectorAll('tbody tr')

    // First row should be TiDE (lower SMAPE)
    expect(rows[0].textContent).toContain('TiDE')

    // Second row should be GRU (higher SMAPE)
    expect(rows[1].textContent).toContain('GRU')
  })
})
