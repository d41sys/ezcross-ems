import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeAll, describe, expect, it, vi } from 'vitest'

import { LecDetailDialog } from '@/components/lec-panel/lec-detail-dialog'
import * as envApi from '@/lib/api/environments'
import type { LEC } from '@/lib/api/environments'

const lec: LEC = {
  id: 2,
  name: 'Community A',
  description: null,
  transformer_capacity_kw: 250,
  topologies: {},
  environment_id: 7,
  building_ids: [],
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

beforeAll(() => {
  HTMLElement.prototype.scrollIntoView = vi.fn()
})

describe('LecDetailDialog', () => {
  it('uses tab and table primitives with accessible roles', async () => {
    vi.spyOn(envApi, 'getLecParameters').mockResolvedValue({ parameters: {} })
    vi.spyOn(envApi, 'getBuildings').mockResolvedValue([])

    render(<LecDetailDialog lec={lec} envId={7} token="token" onClose={() => {}} />)

    expect(screen.getByRole('dialog', { name: 'Community A' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: /buildings/i })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: /parameters/i })).toBeInTheDocument()
    expect(await screen.findByRole('table')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /add building/i })).toBeInTheDocument()
  })

  it('shows the capacity of the community when none is saved as a parameter', async () => {
    vi.spyOn(envApi, 'getLecParameters').mockResolvedValue({ parameters: {} })
    vi.spyOn(envApi, 'getBuildings').mockResolvedValue([])

    render(<LecDetailDialog lec={lec} envId={7} token="token" onClose={() => {}} />)
    await userEvent.click(screen.getByRole('tab', { name: /parameters/i }))

    expect(await screen.findByLabelText('Transformer capacity')).toHaveValue(250)
  })

  it('shows the capacity of the community, not an older parameter, and saves only what was changed', async () => {
    vi.spyOn(envApi, 'getLecParameters').mockResolvedValue({
      parameters: { 'lec.transformer_kw': 100, 'lec.type': 'REC', 'lec.tariff_zone': 'NL-1' },
    })
    vi.spyOn(envApi, 'getBuildings').mockResolvedValue([])
    const save = vi
      .spyOn(envApi, 'setLecParameters')
      .mockRejectedValueOnce(new Error('Transformer capacity must be more than 0 kW'))
      .mockResolvedValue({ parameters: { 'lec.transformer_kw': 100, 'lec.type': 'REC', 'lec.tariff_zone': 'NL-2' } })

    render(<LecDetailDialog lec={lec} envId={7} token="token" onClose={() => {}} />)
    await userEvent.click(screen.getByRole('tab', { name: /parameters/i }))
    const zone = await screen.findByDisplayValue('NL-1')
    expect(screen.getByLabelText('Transformer capacity')).toHaveValue(250)
    const button = screen.getByRole('button', { name: 'Save parameters' })
    expect(button).toBeDisabled()

    fireEvent.change(zone, { target: { value: 'NL-2' } })
    await userEvent.click(button)
    expect(await screen.findByRole('alert')).toHaveTextContent('Transformer capacity must be more than 0 kW')
    expect(zone).toHaveValue('NL-2')

    await userEvent.click(button)
    await waitFor(() => expect(button).toBeDisabled())
    expect(screen.getByLabelText('Transformer capacity')).toHaveValue(250)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(save.mock.calls).toEqual(Array(2).fill(['token', 2, { 'lec.tariff_zone': 'NL-2' }]))
  })

  it('shows no form when the saved parameters could not be read', async () => {
    vi.spyOn(envApi, 'getLecParameters').mockRejectedValue(new Error('offline'))
    vi.spyOn(envApi, 'getBuildings').mockResolvedValue([])

    render(<LecDetailDialog lec={lec} envId={7} token="token" onClose={() => {}} />)
    await userEvent.click(screen.getByRole('tab', { name: /parameters/i }))

    expect(await screen.findByText(/saved parameters could not be loaded/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save parameters' })).not.toBeInTheDocument()
  })

  it('creates buildings from an inline design-system form', async () => {
    vi.spyOn(envApi, 'getLecParameters').mockResolvedValue({ parameters: {} })
    vi.spyOn(envApi, 'getBuildings').mockResolvedValue([])
    const createBuilding = vi.spyOn(envApi, 'createBuilding').mockResolvedValue({
      id: 8,
      name: 'Library',
      building_type: 'RESIDENTIAL',
      floor_area_m2: 450,
      num_floors: 1,
      construction_year: null,
      height_m: null,
      latitude: null,
      longitude: null,
      is_energy_hub: false,
      connected_to_network: false,
      heating_demand_kwh_m2_yr: null,
      cooling_demand_kwh_m2_yr: null,
      electricity_demand_kwh_m2_yr: null,
      environment_id: 7,
    })
    const addBuildingToLec = vi.spyOn(envApi, 'addBuildingToLec').mockResolvedValue({
      ...lec,
      building_ids: [8],
    })

    render(<LecDetailDialog lec={lec} envId={7} token="token" onClose={() => {}} />)

    fireEvent.click(screen.getByRole('button', { name: /add building/i }))
    fireEvent.change(screen.getByLabelText(/building name/i), {
      target: { value: 'Library' },
    })
    fireEvent.change(screen.getByLabelText(/floor area/i), {
      target: { value: '450' },
    })
    fireEvent.click(screen.getByRole('button', { name: /create building/i }))

    await waitFor(() => {
      expect(createBuilding).toHaveBeenCalledWith('token', 7, {
        name: 'Library',
        building_type: 'RESIDENTIAL',
        floor_area_m2: 450,
      })
    })
    expect(addBuildingToLec).toHaveBeenCalledWith('token', 2, 8)
    expect(await screen.findByText('Library')).toBeInTheDocument()
  })

  it('shows asset badges for each building in the buildings table', async () => {
    const lecWithBuilding = { ...lec, building_ids: [8] }
    vi.spyOn(envApi, 'getLecParameters').mockResolvedValue({ parameters: {} })
    vi.spyOn(envApi, 'getBuildings').mockResolvedValue([
      {
        id: 8,
        name: 'Library',
        building_type: 'PUBLIC',
        floor_area_m2: 450,
        num_floors: 1,
        construction_year: null,
        height_m: null,
        latitude: null,
        longitude: null,
        is_energy_hub: false,
        connected_to_network: true,
        heating_demand_kwh_m2_yr: null,
        cooling_demand_kwh_m2_yr: null,
        electricity_demand_kwh_m2_yr: null,
        environment_id: 7,
      },
    ])
    const getAssetsByBuilding = vi.spyOn(envApi, 'getAssetsByBuilding').mockResolvedValue({ 8: [
      {
        id: 41,
        name: 'Solar PV',
        asset_type: 'SOLAR_PV',
        capacity_kw: 10,
        storage_kwh: null,
        efficiency: null,
        environment_id: 7,
        building_id: 8,
      },
      {
        id: 42,
        name: 'Battery',
        asset_type: 'BATTERY',
        capacity_kw: 20,
        storage_kwh: 40,
        efficiency: 0.95,
        environment_id: 7,
        building_id: 8,
      },
    ] })

    render(<LecDetailDialog lec={lecWithBuilding} envId={7} token="token" onClose={() => {}} />)

    expect(await screen.findByText('Library')).toBeInTheDocument()
    expect(await screen.findByText('Solar PV')).toBeInTheDocument()
    expect(screen.getByText('Battery')).toBeInTheDocument()
    expect(getAssetsByBuilding).toHaveBeenCalledExactlyOnceWith('token', 7)
  })

  it('saves the Energy Community type parameter', async () => {
    vi.spyOn(envApi, 'getLecParameters').mockResolvedValue({
      parameters: { 'lec.type': 'informal' },
    })
    vi.spyOn(envApi, 'getBuildings').mockResolvedValue([])
    const setLecParameters = vi.spyOn(envApi, 'setLecParameters').mockResolvedValue({
      parameters: { 'lec.type': 'REC' },
    })

    render(<LecDetailDialog lec={lec} envId={7} token="token" onClose={() => {}} />)

    fireEvent.mouseDown(screen.getByRole('tab', { name: /parameters/i }))
    const typeSelect = await screen.findByRole('combobox', {
      name: /energy community type/i,
    })
    fireEvent.click(typeSelect)
    fireEvent.click(await screen.findByRole('option', { name: 'REC' }))
    fireEvent.click(screen.getByRole('button', { name: /save parameters/i }))

    await waitFor(() => {
      expect(setLecParameters).toHaveBeenCalledWith('token', 2, expect.objectContaining({
        'lec.type': 'REC',
      }))
    })
  })

  it('creates a building once when adding it to the community has to be tried again', async () => {
    vi.spyOn(envApi, 'getLecParameters').mockResolvedValue({ parameters: {} })
    vi.spyOn(envApi, 'getBuildings').mockResolvedValue([])
    vi.spyOn(window, 'alert').mockImplementation(() => {})
    const building = { id: 31, name: 'Gym', building_type: 'RESIDENTIAL', floor_area_m2: 100 } as envApi.Building
    const create = vi.spyOn(envApi, 'createBuilding').mockResolvedValue(building)
    vi.spyOn(envApi, 'updateBuilding').mockResolvedValue(building)
    const add = vi.spyOn(envApi, 'addBuildingToLec').mockRejectedValueOnce(new Error('offline')).mockResolvedValue(lec)

    render(<LecDetailDialog lec={lec} envId={7} token="token" onClose={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: /add building/i }))
    fireEvent.change(await screen.findByLabelText('Building name'), { target: { value: 'Gym' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create building' }))
    await waitFor(() => expect(window.alert).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('button', { name: 'Create building' }))

    expect(await screen.findByText('Gym')).toBeInTheDocument()
    expect(create).toHaveBeenCalledTimes(1)
    expect(add).toHaveBeenCalledTimes(2)
  })
})
