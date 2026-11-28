import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { BuildingDetailDialog } from '@/components/building-panel/building-detail-dialog'
import * as comparisonsApi from '@/lib/api/comparisons'
import * as envApi from '@/lib/api/environments'
import * as datasetsApi from '@/lib/api/datasets'
import type { Dataset } from '@/lib/api/datasets'
import type { Asset, Building } from '@/lib/api/environments'

const building: Building = {
  id: 3,
  name: 'Library',
  building_type: 'PUBLIC',
  floor_area_m2: 1200,
  num_floors: 2,
  construction_year: 1998,
  height_m: null,
  latitude: null,
  longitude: null,
  is_energy_hub: false,
  connected_to_network: true,
  heating_demand_kwh_m2_yr: null,
  cooling_demand_kwh_m2_yr: null,
  electricity_demand_kwh_m2_yr: null,
  environment_id: 7,
}

const batteryAsset: Asset = {
  id: 41,
  name: 'Battery',
  asset_type: 'BATTERY',
  capacity_kw: 80,
  storage_kwh: 160,
  efficiency: 0.95,
  environment_id: 7,
  building_id: 3,
}

const pvAsset: Asset = {
  id: 42,
  name: 'Solar PV',
  asset_type: 'SOLAR_PV',
  capacity_kw: 15,
  storage_kwh: null,
  efficiency: null,
  environment_id: 7,
  building_id: 3,
}

const evAsset: Asset = {
  id: 43,
  name: 'EV Charger',
  asset_type: 'EV_CHARGER',
  capacity_kw: 11,
  storage_kwh: null,
  efficiency: null,
  environment_id: 7,
  building_id: 3,
}

const heatPumpAsset: Asset = {
  id: 44,
  name: 'Heat pump',
  asset_type: 'HEAT_PUMP',
  capacity_kw: 12,
  storage_kwh: null,
  efficiency: 0.35,
  environment_id: 7,
  building_id: 3,
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

const demandDataset: Dataset = {
  id: 21,
  name: 'Library meter 2024',
  description: null,
  file_type: 'CSV',
  category: 'DEMAND',
  file_size_bytes: 1024,
  row_count: 8760,
  metadata_: null,
  tags: [],
  uploaded_by: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

function mockProfiles({ stored = [], datasets = [] }: { stored?: comparisonsApi.BuildingProfileSummary[]; datasets?: Dataset[] } = {}) {
  vi.spyOn(comparisonsApi, 'getBuildingProfiles').mockResolvedValue(stored)
  vi.spyOn(datasetsApi, 'getDatasets').mockResolvedValue(datasets)
  vi.spyOn(envApi, 'getEnvironment').mockResolvedValue({
    id: 7,
    name: 'Environment',
    description: null,
    status: 'DRAFT',
    environment_type: 'BUILDING',
    country: 'NL',
    latitude: null,
    longitude: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    metadata: {},
  })
}

describe('BuildingDetailDialog', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('contains modal scrolling so wheel events do not reach the canvas', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([])
    const onWheelOutside = vi.fn()
    document.addEventListener('wheel', onWheelOutside)

    render(
      <BuildingDetailDialog building={building} token="token" onClose={() => {}} />,
    )

    const scrollRegion = await screen.findByTestId('building-dialog-scroll-region')
    fireEvent.wheel(scrollRegion)

    expect(onWheelOutside).not.toHaveBeenCalled()
    document.removeEventListener('wheel', onWheelOutside)
  })

  it('shows a loading state in the assets section until all asset parameters are ready', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([batteryAsset])
    const assetParameters = deferred<{ parameters: Record<string, unknown> }>()
    vi.spyOn(envApi, 'getAssetParameters').mockReturnValue(assetParameters.promise)

    render(<BuildingDetailDialog building={building} token="token" onClose={() => {}} />)

    fireEvent.mouseDown(screen.getByRole('tab', { name: /energy assets/i }))
    expect(await screen.findByText('Loading parameters...')).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Energy assets' })).not.toBeInTheDocument()

    assetParameters.resolve({ parameters: { 'assets.soc_min': 20 } })

    const editorList = await screen.findByRole('group', { name: 'Energy assets' })
    expect(within(editorList).getByRole('button', { name: /^battery/i })).toBeInTheDocument()
    expect(screen.queryByText('Loading parameters...')).not.toBeInTheDocument()
  })

  it('hydrates DB-backed battery parameters and saves edits from the footer', async () => {
    mockProfiles()
    const getBuildingAssets = vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([batteryAsset])
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({
      parameters: { 'assets.soc_min': 20 },
    })
    const setAssetParameters = vi.spyOn(envApi, 'setAssetParameters').mockResolvedValue({
      parameters: { 'assets.soc_min': 25 },
    })

    render(<BuildingDetailDialog building={building} token="token" onClose={() => {}} />)

    const save = screen.getByRole('button', { name: /save changes/i })
    expect(save).toBeDisabled()

    fireEvent.mouseDown(screen.getByRole('tab', { name: /energy assets/i }))
    const socMinInput = await screen.findByLabelText(/SoC Min/i)
    expect(socMinInput).toHaveValue(20)

    fireEvent.change(socMinInput, { target: { value: '25' } })
    expect(save).toBeEnabled()
    fireEvent.click(save)

    await waitFor(() => {
      expect(setAssetParameters).toHaveBeenCalledWith('token', 41, expect.objectContaining({
        'assets.soc_min': 25,
      }))
    })
    await waitFor(() => expect(save).toBeDisabled())
    expect(getBuildingAssets).toHaveBeenCalledWith('token', 3)
  })

  it('removes an enabled asset from the asset list', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([batteryAsset])
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({ parameters: {} })
    const deleteAsset = vi.spyOn(envApi, 'deleteAsset').mockResolvedValue(null)

    render(<BuildingDetailDialog building={building} token="token" onClose={() => {}} />)

    fireEvent.mouseDown(screen.getByRole('tab', { name: /energy assets/i }))
    fireEvent.click(await screen.findByRole('button', { name: /remove battery/i }))

    await waitFor(() => {
      expect(deleteAsset).toHaveBeenCalledWith('token', 41)
    })
    await waitFor(() => {
      expect(screen.queryByRole('group', { name: 'Energy assets' })).not.toBeInTheDocument()
    })
    expect(screen.getByText('No energy assets yet')).toBeInTheDocument()
    expect(within(screen.getByRole('list', { name: 'Site energy assets' })).queryByRole('button', { name: /^battery/i })).not.toBeInTheDocument()
  })

  it('configures PV like demand: a generation profile source plus its sizing rows', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([pvAsset, evAsset])
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({ parameters: {} })

    render(<BuildingDetailDialog building={building} token="token" onClose={() => {}} />)

    fireEvent.mouseDown(screen.getByRole('tab', { name: /energy assets/i }))

    const profile = await screen.findByRole('group', { name: 'PV generation profile' })
    expect(within(profile).getByRole('radiogroup', { name: 'PV generation profile source' })).toBeInTheDocument()
    expect(screen.getByLabelText('Peak capacity')).toHaveValue(pvAsset.capacity_kw)
    expect(screen.queryByLabelText(/Tilt/i)).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/Azimuth/i)).not.toBeInTheDocument()

    fireEvent.click(within(screen.getByRole('group', { name: 'Energy assets' })).getByRole('button', { name: /^ev charger/i }))
    expect(screen.getByLabelText(/Charger Capacity/i)).toBeInTheDocument()
  })

  it('uploads a chosen dataset as the building demand profile', async () => {
    mockProfiles({ datasets: [demandDataset] })
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([])
    const csv = new Blob(['timestamp,value\n2024-01-01 00:00,1\n'], { type: 'text/csv' })
    const download = vi.spyOn(datasetsApi, 'downloadDataset').mockResolvedValue(csv)
    const upload = vi.spyOn(comparisonsApi, 'uploadDemandProfile').mockResolvedValue({ kind: 'demand', year: 2024, row_count: 8760, preview: [] })

    render(<BuildingDetailDialog building={building} token="token" onClose={() => {}} />)

    const demand = await screen.findByRole('group', { name: 'Demand profile' })
    expect(within(demand).getByRole('radio', { name: 'Dataset' })).toHaveAttribute('aria-checked', 'true')
    await waitFor(() => expect(within(demand).getByRole('status')).toHaveTextContent('No demand profile uploaded yet'))

    const select = within(demand).getByRole('combobox', { name: /demand profile dataset/i })
    await waitFor(() => expect(select).toBeEnabled())
    fireEvent.click(select)
    fireEvent.click(await screen.findByRole('option', { name: /library meter 2024/i }))

    await waitFor(() => expect(upload).toHaveBeenCalledWith('token', 3, expect.any(File)))
    expect(download).toHaveBeenCalledWith(21, 'token')
    expect((upload.mock.calls[0][2] as File).name).toBe('Library meter 2024.csv')
    await waitFor(() =>
      expect(within(demand).getByRole('status')).toHaveTextContent('Simulations use the 2024 profile · 8,760 h from Library meter 2024'),
    )
  })

  it('warns when the uploaded year is older than the profile simulations read', async () => {
    mockProfiles({ stored: [{ kind: 'demand', year: 2025, row_count: 8760 }] })
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([])
    vi.spyOn(comparisonsApi, 'uploadDemandProfile').mockResolvedValue({ kind: 'demand', year: 2023, row_count: 8760, preview: [] })

    render(<BuildingDetailDialog building={building} token="token" onClose={() => {}} />)

    const demand = await screen.findByRole('group', { name: 'Demand profile' })
    const file = new File(['timestamp,value\n'], 'meter-2023.csv', { type: 'text/csv' })
    // The source switch reveals the file upload.
    fireEvent.click(within(demand).getByRole('radio', { name: 'Upload file' }))
    fireEvent.change(within(demand).getByLabelText(/upload demand profile/i), { target: { files: [file] } })

    expect(await within(demand).findByText(/meter-2023\.csv was stored as 2023, but simulations use the newest year \(2025\)/)).toBeInTheDocument()
    expect(within(demand).getByRole('status')).toHaveTextContent('Simulations use the 2025 profile')
  })

  it('lists every site asset with its figures next to the preview', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([batteryAsset, pvAsset])
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({ parameters: {} })

    render(<BuildingDetailDialog building={building} token="token" onClose={() => {}} />)

    const siteList = await screen.findByRole('list', { name: 'Site energy assets' })
    await waitFor(() => expect(within(siteList).getAllByRole('button')).toHaveLength(3))
    const battery = within(siteList).getByRole('button', { name: /^battery/i })
    expect(battery).toHaveAccessibleName('Battery, capacity 80.0 kW, storage 160 kWh, efficiency 95%')
    expect(battery).toHaveTextContent(/^BESS$/)
    expect(within(siteList).getByRole('button', { name: /^grid connection/i })).toBeInTheDocument()

    fireEvent.click(battery)
    expect(battery).toHaveAttribute('aria-pressed', 'true')
  })

  it('reports the heat pump efficiency as a COP in the site list, the editor row and its field', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([heatPumpAsset])
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({ parameters: {} })

    render(<BuildingDetailDialog building={building} token="token" onClose={() => {}} />)

    const siteList = await screen.findByRole('list', { name: 'Site energy assets' })
    await waitFor(() => expect(within(siteList).getByRole('button', { name: /^heat pump/i })).toHaveAccessibleName('Heat pump, capacity 12.0 kW, COP 3.5'))

    fireEvent.mouseDown(screen.getByRole('tab', { name: /energy assets/i }))
    const editor = await screen.findByRole('group', { name: 'Energy assets' })
    expect(within(editor).getByRole('button', { name: /^heat pump/i })).toHaveTextContent('HP · 12.0 kW · COP 3.5')
    expect(screen.getByLabelText(/COP \(heat\)/)).toHaveValue(3.5)
  })

  it('shows the static building render when WebGL is unavailable', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([])

    render(<BuildingDetailDialog building={building} token="token" onClose={() => {}} />)

    const preview = await screen.findByTestId('building-preview')
    await waitFor(() => expect(preview).toHaveAttribute('data-state', 'fallback'))
    expect(preview.querySelector('img')?.getAttribute('src')).toMatch(/^\/models\/buildings\/previews\/.+\.png$/)
  })
})
