import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { BuildingInspector, SiteSummary } from '@/components/energy-system/site-panels'
import type { Asset, Building, EnvironmentRun } from '@/lib/api'

const building: Building = {
  id: 1,
  name: 'Town Hall',
  building_type: 'OFFICE',
  floor_area_m2: 2400,
  num_floors: 3,
  construction_year: 1998,
  height_m: null,
  latitude: null,
  longitude: null,
  is_energy_hub: false,
  connected_to_network: true,
  heating_demand_kwh_m2_yr: 85,
  cooling_demand_kwh_m2_yr: null,
  electricity_demand_kwh_m2_yr: 60,
  environment_id: 12,
}

function asset(id: number, asset_type: string, name: string, capacity_kw: number, storage_kwh: number | null = null): Asset {
  return { id, name, asset_type, capacity_kw, storage_kwh, efficiency: null, environment_id: 12, building_id: 1 }
}

function run(id: number, status: EnvironmentRun['status'], algorithm: string): EnvironmentRun {
  return {
    id,
    environment_id: 12,
    status,
    algorithm,
    selected_simulation_ids: [],
    input_metadata_snapshot: {},
    result_summary: null,
    error_message: null,
    celery_task_id: null,
    started_at: null,
    completed_at: null,
    created_at: '2026-01-05T10:00:00Z',
    updated_at: '2026-01-05T10:00:00Z',
  }
}

/** The row (`<div>` holding label and value) of a label inside a panel. */
const rowOf = (panel: HTMLElement, label: string) => within(panel).getByText(label).closest('div')

describe('SiteSummary', () => {
  it('totals what is installed per kind from the given assets, without a transformer row', () => {
    render(
      <SiteSummary
        buildings={[building, { ...building, id: 2 }]}
        assets={[
          asset(1, 'SOLAR_PV', 'Roof A', 120),
          asset(2, 'SOLAR_PV', 'Roof B', 80),
          asset(3, 'BATTERY', 'Battery', 50, 200),
          asset(4, 'HEAT_PUMP', 'Heat pump', 30),
        ]}
        lecs={[{ transformer_capacity_kw: 400 }, { transformer_capacity_kw: 600 }]}
      />,
    )

    const card = screen.getByRole('region', { name: 'Installed on this site' })
    expect(within(card).getByText('2 buildings, 2 communities')).toBeInTheDocument()
    expect(rowOf(card, 'Solar')).toHaveTextContent('200 kW')
    expect(rowOf(card, 'Storage')).toHaveTextContent('200 kWh')
    expect(rowOf(card, 'Heat pumps')).toHaveTextContent('30 kW')
    expect(within(card).queryByText('Transformers')).toBeNull()
  })

  it('reads 0 for kinds that are not installed and counts one building in the singular', () => {
    render(<SiteSummary buildings={[building]} assets={[]} lecs={[]} />)

    const card = screen.getByRole('region', { name: 'Installed on this site' })
    expect(within(card).getByText('1 building')).toBeInTheDocument()
    expect(rowOf(card, 'Solar')).toHaveTextContent('0 kW')
  })
})

describe('BuildingInspector', () => {
  const handlers = () => ({
    onClose: vi.fn(),
    onOpenDetails: vi.fn(),
    onRun: vi.fn(),
    onCompare: vi.fn(),
    onExport: vi.fn(),
  })

  it('shows the building, its energy community and one row per asset', () => {
    render(
      <BuildingInspector
        building={building}
        assets={[asset(1, 'SOLAR_PV', 'Roof PV', 120), asset(3, 'BATTERY', 'Cellar battery', 50, 200)]}
        lec={{ name: 'Leidsche Rijn', transformer_capacity_kw: 630 }}
        runs={[]}
        {...handlers()}
      />,
    )

    const panel = screen.getByRole('region', { name: 'Town Hall details' })
    expect(within(panel).getByRole('heading', { name: 'Town Hall' })).toBeInTheDocument()
    expect(within(panel).getByText(/Office · 2,400 m² · 3 floors/)).toBeInTheDocument()
    expect(within(panel).getByText('In Leidsche Rijn')).toBeInTheDocument()
    expect(rowOf(panel, 'Roof PV')).toHaveTextContent('120 kW')
    expect(rowOf(panel, 'Cellar battery')).toHaveTextContent('200 kWh · 50 kW')
    expect(rowOf(panel, 'Built')).toHaveTextContent('1998')
  })

  it('says so when nothing is installed, no community and no runs', () => {
    render(<BuildingInspector building={building} assets={[]} lec={null} runs={[]} {...handlers()} />)

    expect(screen.getByText('Not in an energy community')).toBeInTheDocument()
    expect(screen.getByText(/Nothing installed yet/)).toBeInTheDocument()
    expect(screen.getByText(/No runs yet/)).toBeInTheDocument()
  })

  it('lists only the three latest runs and flags a failed one', () => {
    render(
      <BuildingInspector
        building={building}
        assets={[]}
        lec={null}
        runs={[run(4, 'FAILED', 'MPC'), run(3, 'COMPLETED', 'Rule-based'), run(2, 'RUNNING', 'Greedy'), run(1, 'COMPLETED', 'Oldest')]}
        {...handlers()}
      />,
    )

    expect(screen.getByText('MPC')).toBeInTheDocument()
    expect(screen.getByText('Failed')).toBeInTheDocument()
    expect(screen.getByText('Greedy')).toBeInTheDocument()
    expect(screen.queryByText('Oldest')).not.toBeInTheDocument()
  })

  it('calls the matching handler for each action button', async () => {
    const h = handlers()
    render(<BuildingInspector building={building} assets={[]} lec={null} runs={[]} {...h} />)

    await userEvent.click(screen.getByRole('button', { name: /^run/i }))
    await userEvent.click(screen.getByRole('button', { name: 'Details' }))
    await userEvent.click(screen.getByRole('button', { name: 'Compare' }))
    await userEvent.click(screen.getByRole('button', { name: 'Export' }))
    await userEvent.click(screen.getByRole('button', { name: 'Close details' }))

    expect(h.onRun).toHaveBeenCalledTimes(1)
    expect(h.onOpenDetails).toHaveBeenCalledTimes(1)
    expect(h.onCompare).toHaveBeenCalledTimes(1)
    expect(h.onExport).toHaveBeenCalledTimes(1)
    expect(h.onClose).toHaveBeenCalledTimes(1)
  })
})
