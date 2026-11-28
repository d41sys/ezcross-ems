import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { WhatIfPanel } from '@/components/optimization/what-if-panel'

describe('WhatIfPanel', () => {
  const defaultProps = {
    simulationId: 1,
    baseScenario: {
      batteryCapacityKwh: 10,
      pvCapacityKwp: 5,
      totalCostEur: 100,
      gridImportKwh: 50,
      gridExportKwh: 10,
      selfSufficiencyPct: 65,
    },
    onGenerateCounterfactual: vi.fn().mockResolvedValue({
      id: 1,
      simulation_id: 1,
      original_params: { battery_capacity_kwh: 10 },
      counterfactual_params: { battery_capacity_kwh: 15 },
      original_cost: 100,
      counterfactual_cost: 85,
      cost_delta: -15,
      cost_delta_pct: -15,
      kpi_deltas: {
        grid_import_kwh: -5,
        grid_export_kwh: 2,
        self_sufficiency_pct: 7,
      },
      created_at: '2026-01-01T00:00:00Z',
    }),
  }

  it('renders the panel', () => {
    render(<WhatIfPanel {...defaultProps} />)
    expect(screen.getByText(/what-if analysis/i)).toBeInTheDocument()
  })

  it('shows battery capacity slider', () => {
    render(<WhatIfPanel {...defaultProps} />)
    expect(screen.getByText(/battery capacity/i)).toBeInTheDocument()
  })

  it('shows generate button', () => {
    render(<WhatIfPanel {...defaultProps} />)
    expect(screen.getByRole('button', { name: /generate counterfactual/i })).toBeInTheDocument()
  })

  it('shows PV capacity slider', () => {
    render(<WhatIfPanel {...defaultProps} />)
    expect(screen.getByText(/pv capacity/i)).toBeInTheDocument()
  })

  it('shows EV charging shift slider', () => {
    render(<WhatIfPanel {...defaultProps} />)
    expect(screen.getByText(/ev charging time shift/i)).toBeInTheDocument()
  })

  it('shows reset button', () => {
    render(<WhatIfPanel {...defaultProps} />)
    expect(screen.getByRole('button', { name: /reset/i })).toBeInTheDocument()
  })
})
