import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import AccuracyChart from '@/components/experiments/accuracy-chart'

vi.mock('next-auth/react', () => ({
  useSession: () => ({
    data: { user: { accessToken: 'mock-token' } },
    status: 'authenticated',
  }),
}))

vi.mock('@/components/charts/echarts-base', () => ({
  EChartsBase: () => <div data-testid="echarts-base">Mocked Chart</div>,
}))

vi.mock('@/lib/api/models', () => ({
  getAccuracyTimeSeries: vi.fn().mockResolvedValue([]),
}))

describe('AccuracyChart', () => {
  it('renders with default props', () => {
    render(<AccuracyChart experimentId={1} />)

    expect(screen.getByText('Forecast accuracy over time')).toBeTruthy()
    expect(screen.getByText(/Daily SMAPE and MAE for the last 30 days/)).toBeTruthy()
  })

  it('shows model id in description when provided', () => {
    render(<AccuracyChart experimentId={1} modelId="tide" />)

    expect(screen.getByText(/tide/)).toBeTruthy()
  })

  it('shows custom days in description', () => {
    render(<AccuracyChart experimentId={1} days={7} />)

    expect(screen.getByText(/last 7 days/)).toBeTruthy()
  })
})
