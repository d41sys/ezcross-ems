import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { SiteSummary } from '@/components/energy-system/site-panels'
import type { Asset, Building } from '@/lib/api'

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
