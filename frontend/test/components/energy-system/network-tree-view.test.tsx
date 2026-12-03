import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { NetworkTreeView } from '@/components/energy-system/network-tree-view'
import type { Asset } from '@/lib/api'

const buildings = [
  { id: 1, name: 'Library', building_type: 'RESIDENTIAL', floor_area_m2: 1000, electricity_demand_kwh_m2_yr: 87.6, connected_to_network: true },
  { id: 2, name: 'Office', building_type: 'OFFICE', connected_to_network: true },
  { id: 3, name: 'Detached hall', connected_to_network: false },
]

const asset = (id: number, building_id: number, asset_type: string, capacity_kw: number, storage_kwh: number | null = null): Asset => ({
  id, name: asset_type, asset_type, capacity_kw, storage_kwh, efficiency: null, environment_id: 1, building_id,
})

describe('NetworkTreeView', () => {
  it('draws the same zones, buses and equipment as the diagram, with each building\'s assets in the editor\'s notation', () => {
    render(
      <NetworkTreeView
        buildings={buildings}
        assets={[asset(1, 1, 'SOLAR_PV', 11), asset(2, 1, 'BATTERY', 100, 215)]}
      />,
    )

    for (const name of ['Grid source', 'MV bus, 10 kV', 'Residential Transformer', 'Residential LV bus, 0.4 kV', 'Industrial Transformer', 'Library', 'Office']) {
      expect(screen.getByRole('button', { name: new RegExp(`^${name}`) })).toBeInTheDocument()
    }
    expect(screen.queryByText('Detached hall')).not.toBeInTheDocument()

    const library = screen.getByRole('button', { name: /^Library/ })
    const assets = within(library).getByRole('list', { name: 'Installed assets' })
    expect(within(assets).getByText('11 kW')).toBeInTheDocument()
    expect(within(assets).getByText('215 kWh · 100 kW')).toBeInTheDocument()
    expect(within(library).getByText(/10 kW avg/)).toBeInTheDocument()
  })

  it('keeps selecting and opening on equipment and buses, and shows the cable drawn to a building', async () => {
    const onNodeSelect = vi.fn()
    const onNodeDoubleClick = vi.fn()
    render(
      <NetworkTreeView
        buildings={buildings}
        selectedNodeId="lvBus-0"
        customEdges={[
          { id: 'c1', source: 'lvBus-0', sourceHandle: 'bottom-left', target: 'tap-1', targetHandle: 'top', distance_meters: 85, cable_type: 'underground', max_capacity_kw: 250 },
        ]}
        onNodeSelect={onNodeSelect}
        onNodeDoubleClick={onNodeDoubleClick}
      />,
    )

    expect(screen.getByRole('button', { name: /^Residential LV bus/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByTitle('Underground cable')).toHaveTextContent('85m · 250 kW')

    await userEvent.click(screen.getByRole('button', { name: /^MV bus/ }))
    await userEvent.dblClick(screen.getByRole('button', { name: /^Office/ }))
    expect(onNodeSelect).toHaveBeenCalledWith('mvBus')
    expect(onNodeDoubleClick).toHaveBeenCalledWith('building-2')
  })
})
