import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import type * as LibApi from '@/lib/api'
import { listEnvironmentSimulations } from '@/lib/api'
import type { EnvironmentSimulationResponse, SimulationStatus } from '@/lib/api/generated/contract'
import { SimulationsClient } from '@/components/simulations/simulations-client'

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } }, status: 'authenticated' }),
}))

vi.mock('next/navigation', () => {
  const router = { push: vi.fn() }
  return { useRouter: () => router }
})

vi.mock('@/lib/api', async () => ({
  ...(await vi.importActual<typeof LibApi>('@/lib/api')),
  listEnvironmentSimulations: vi.fn(),
}))

const simulation = (status: SimulationStatus, kpis: Record<string, number> | null = null): EnvironmentSimulationResponse => ({
  id: 30,
  name: 'Amsterdam baseline',
  building_id: 7,
  building_name: 'Campus hall',
  lec_id: null,
  lec_name: null,
  strategy_id: 20,
  status,
  algorithm_used: null,
  pv_factor: 1,
  bess_factor: 1,
  power_contract_kw: 100,
  horizon_hours: 24,
  sim_year: null,
  // Shape written by simulation_runner from compute_full_kpi_suite: KPIs are percentages.
  kpis,
  solve_time_s: null,
  error_message: null,
  started_at: null,
  completed_at: null,
  created_at: '2026-06-01T10:00:00Z',
})
const COMPLETED = simulation('COMPLETED', { self_consumption_pct: 71.2, self_sufficiency_pct: 43.8, total_cost_eur: 12.5 })

describe('SimulationsClient', () => {
  beforeEach(() => {
    vi.mocked(listEnvironmentSimulations).mockReset()
  })
  afterEach(() => vi.useRealTimers())

  it('shows the self-consumption and self-sufficiency the run stored as percentages', async () => {
    vi.mocked(listEnvironmentSimulations).mockResolvedValue([COMPLETED])
    render(<SimulationsClient envId={5} />)

    expect(await screen.findByText('71.2%')).toBeTruthy()
    expect(screen.getByText('43.8%')).toBeTruthy()
  })

  it('names the community a run is of', async () => {
    const ofCommunity = { ...COMPLETED, building_id: null, building_name: null, lec_id: 3, lec_name: 'North' }
    vi.mocked(listEnvironmentSimulations).mockResolvedValue([ofCommunity])
    render(<SimulationsClient envId={5} />)

    expect(await screen.findByText('North')).toBeTruthy()
  })

  it('follows a run until it ends, also past a failed request', async () => {
    vi.useFakeTimers()
    vi.mocked(listEnvironmentSimulations)
      .mockResolvedValueOnce([simulation('RUNNING')])
      .mockRejectedValueOnce(new Error('Connection lost'))
      .mockResolvedValue([COMPLETED])
    render(<SimulationsClient envId={5} />)

    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(screen.getByRole('cell', { name: /Running/ })).toBeTruthy()
    await act(() => vi.advanceTimersByTimeAsync(2000))
    expect(screen.getByRole('alert')).toHaveTextContent('Connection lost')
    expect(screen.getByRole('cell', { name: /Running/ })).toBeTruthy()
    await act(() => vi.advanceTimersByTimeAsync(2000))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByText('71.2%')).toBeTruthy()

    await act(() => vi.advanceTimersByTimeAsync(60_000))
    expect(listEnvironmentSimulations).toHaveBeenCalledTimes(3)
  })
})
