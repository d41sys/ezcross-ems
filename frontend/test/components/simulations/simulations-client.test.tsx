import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import type * as LibApi from '@/lib/api'
import { SimulationsClient } from '@/components/simulations/simulations-client'

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } }, status: 'authenticated' }),
}))

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof LibApi>('@/lib/api')
  return {
    ...actual,
    apiFetch: vi.fn(async (path: string) => {
      if (path === '/environments/5/scenarios') return [{ id: 10, name: 'Amsterdam Baseline', environment_id: 5, created_at: '', updated_at: '' }]
      if (path === '/scenarios/10/strategies') return [{ id: 20, scenario_id: 10, algorithm_type: 'MILP', scope: 'LEC' }]
      if (path === '/strategies/20/simulations') {
        // Shape written by simulation_runner from compute_full_kpi_suite: KPIs are percentages.
        return [{
          id: 30,
          strategy_id: 20,
          status: 'COMPLETED',
          pv_factor: 1,
          bess_factor: 1,
          horizon_hours: 24,
          sim_year: 2025,
          kpis: { self_consumption_pct: 71.2, self_sufficiency_pct: 43.8, total_cost_eur: 12.5 },
          error_message: null,
          created_at: '2026-06-01T10:00:00Z',
        }]
      }
      throw new Error(`unexpected ${path}`)
    }),
  }
})

describe('SimulationsClient', () => {
  it('shows the self-consumption and self-sufficiency the run stored as percentages', async () => {
    render(<SimulationsClient envId={5} />)

    expect(await screen.findByText('71.2%')).toBeTruthy()
    expect(screen.getByText('43.8%')).toBeTruthy()
  })
})
