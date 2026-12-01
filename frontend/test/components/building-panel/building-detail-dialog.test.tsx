import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { BuildingDetailDialog } from '@/components/building-panel/building-detail-dialog'
import * as comparisonsApi from '@/lib/api/comparisons'
import * as envApi from '@/lib/api/environments'
import * as datasetsApi from '@/lib/api/datasets'
import * as experimentsApi from '@/lib/api/experiments'
import * as forecastApi from '@/lib/api/forecast-tasks'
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
      expect(within(demand).getByRole('status')).toHaveTextContent(/2024.*8,760.*Library meter 2024/),
    )
  })

  it('explains how to use an uploaded year older than the latest stored profile', async () => {
    mockProfiles({ stored: [{ kind: 'demand', year: 2025, row_count: 8760 }] })
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([])
    vi.spyOn(comparisonsApi, 'uploadDemandProfile').mockResolvedValue({ kind: 'demand', year: 2023, row_count: 8760, preview: [] })

    render(<BuildingDetailDialog building={building} token="token" onClose={() => {}} />)

    const demand = await screen.findByRole('group', { name: 'Demand profile' })
    const file = new File(['timestamp,value\n'], 'meter-2023.csv', { type: 'text/csv' })
    // The source switch reveals the file upload.
    fireEvent.click(within(demand).getByRole('radio', { name: 'Upload file' }))
    fireEvent.change(within(demand).getByLabelText(/upload demand profile/i), { target: { files: [file] } })

    expect(await within(demand).findByText(/Set the simulation year to 2023 to use it; the latest stored profile is 2025/)).toBeInTheDocument()
    expect(within(demand).getByRole('status')).toHaveTextContent('2025')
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

describe('BuildingDetailDialog embedded', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  const run: envApi.EnvironmentRun = {
    id: 9,
    environment_id: 7,
    status: 'COMPLETED',
    algorithm: 'MILP',
    selected_simulation_ids: [],
    input_metadata_snapshot: {},
    result_summary: null,
    error_message: null,
    celery_task_id: null,
    started_at: null,
    completed_at: null,
    created_at: '2026-01-02T10:00:00Z',
    updated_at: '2026-01-02T10:00:00Z',
  }

  it('renders inline with no modal, so the rest of the page stays reachable', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([pvAsset])
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({ parameters: {} })

    render(<BuildingDetailDialog embedded building={building} token="token" onClose={() => {}} />)

    expect(await screen.findByRole('region', { name: 'Library details' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Close dialog' })).not.toBeInTheDocument()
    expect(screen.getByTestId('building-summary')).toHaveTextContent('1,200 m²')
  })

  it('gives each asset its own tab with its profile source next to its parameters', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([pvAsset, heatPumpAsset, batteryAsset])
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({ parameters: {} })
    const upload = vi.spyOn(comparisonsApi, 'uploadPvProfile').mockResolvedValue({ kind: 'pv', year: 2024, row_count: 8760, preview: [] })

    render(<BuildingDetailDialog embedded building={building} token="token" onClose={() => {}} />)

    fireEvent.mouseDown(await screen.findByRole('tab', { name: 'Solar PV' }))
    const pv = await screen.findByRole('group', { name: 'PV generation profile' })
    fireEvent.click(within(pv).getByRole('radio', { name: 'Upload file' }))
    const file = new File(['timestamp,value\n'], 'pv-2024.csv', { type: 'text/csv' })
    fireEvent.change(within(pv).getByLabelText(/upload pv generation profile/i), { target: { files: [file] } })
    await waitFor(() => expect(upload).toHaveBeenCalledWith('token', 3, file))
    expect(screen.getByLabelText('Peak capacity')).toHaveValue(pvAsset.capacity_kw)

    // Heat has no simulation profile: it gets a reference source and never the demand or PV profile.
    fireEvent.mouseDown(screen.getByRole('tab', { name: 'Heat pump' }))
    expect(await screen.findByRole('group', { name: 'Heat demand reference' })).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Demand profile' })).not.toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'PV generation profile' })).not.toBeInTheDocument()

    fireEvent.mouseDown(screen.getByRole('tab', { name: 'Battery' }))
    expect(await screen.findByLabelText(/SoC Min/i)).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Price signal reference' })).toBeInTheDocument()
  })

  it('attaches a dataset to an asset, reads it back from the stored parameters and detaches it', async () => {
    mockProfiles({ datasets: [demandDataset] })
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([heatPumpAsset])
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({ parameters: {} })
    vi.spyOn(forecastApi, 'listForecastTasks').mockResolvedValue([])
    const set = vi.spyOn(envApi, 'setAssetParameters').mockImplementation(async (_token, _id, parameters) => ({ parameters }))
    const ref = { kind: 'dataset', id: 21, name: 'Library meter 2024' }

    render(<BuildingDetailDialog embedded building={building} token="token" onClose={() => {}} />)

    fireEvent.mouseDown(await screen.findByRole('tab', { name: 'Heat pump' }))
    const source = await screen.findByRole('group', { name: 'Heat demand reference' })
    const select = within(source).getByRole('combobox', { name: /heat demand reference dataset/i })
    await waitFor(() => expect(select).toBeEnabled())
    fireEvent.click(select)
    fireEvent.click(await screen.findByRole('option', { name: /library meter 2024/i }))

    await waitFor(() => expect(set).toHaveBeenCalledWith('token', 44, { 'source_refs.heat_demand': ref }))
    await waitFor(() => expect(within(source).getByRole('status')).toHaveTextContent('Library meter 2024'))
    expect(within(source).getByText(/simulations do not read it/i)).toBeInTheDocument()
    // A reference is saved on its own, not as an unsaved edit.
    expect(screen.getByRole('button', { name: /save changes/i })).toBeDisabled()

    fireEvent.click(within(source).getByRole('button', { name: 'Detach' }))
    await waitFor(() => expect(set).toHaveBeenLastCalledWith('token', 44, { 'source_refs.heat_demand': null }))
    expect(await within(source).findByText('Nothing attached')).toBeInTheDocument()
  })

  it('uploads a CSV as a new dataset named after the building and asset, then attaches it', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([batteryAsset])
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({ parameters: {} })
    vi.spyOn(forecastApi, 'listForecastTasks').mockResolvedValue([])
    const created = { ...demandDataset, id: 30, name: 'Library · Battery · price signal reference', category: 'TARIFF' as const }
    const upload = vi.spyOn(datasetsApi, 'uploadDataset').mockResolvedValue(created)
    const set = vi.spyOn(envApi, 'setAssetParameters').mockImplementation(async (_token, _id, parameters) => ({ parameters }))

    render(<BuildingDetailDialog embedded building={building} token="token" onClose={() => {}} />)

    fireEvent.mouseDown(await screen.findByRole('tab', { name: 'Battery' }))
    const source = await screen.findByRole('group', { name: 'Price signal reference' })
    fireEvent.click(within(source).getByRole('radio', { name: 'CSV' }))
    const file = new File(['timestamp,price\n'], 'prices.csv', { type: 'text/csv' })
    fireEvent.change(within(source).getByLabelText(/upload price signal reference csv/i), { target: { files: [file] } })

    await waitFor(() =>
      expect(upload).toHaveBeenCalledWith(file, { name: 'Library · Battery · price signal reference', category: 'TARIFF' }, 'token'),
    )
    await waitFor(() =>
      expect(set).toHaveBeenCalledWith('token', 41, {
        'source_refs.price_signal': { kind: 'dataset', id: 30, name: 'Library · Battery · price signal reference' },
      }),
    )
  })

  it('creates a forecast of the asset kind carrying the building and asset context, and links to it', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([heatPumpAsset])
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({ parameters: {} })
    vi.spyOn(forecastApi, 'listForecastTasks').mockResolvedValue([])
    const create = vi
      .spyOn(forecastApi, 'createForecastTask')
      .mockResolvedValue({ id: 55, name: 'Library · Heat pump · heat demand reference', forecast_type: 'heat_demand' } as forecastApi.ForecastTask)
    vi.spyOn(envApi, 'setAssetParameters').mockImplementation(async (_token, _id, parameters) => ({ parameters }))

    render(<BuildingDetailDialog embedded building={building} token="token" onClose={() => {}} />)

    fireEvent.mouseDown(await screen.findByRole('tab', { name: 'Heat pump' }))
    const source = await screen.findByRole('group', { name: 'Heat demand reference' })
    fireEvent.click(within(source).getByRole('radio', { name: 'Forecast' }))
    fireEvent.click(within(source).getByRole('button', { name: 'New forecast' }))

    await waitFor(() =>
      expect(create).toHaveBeenCalledWith({ name: 'Library · Heat pump · heat demand reference', forecastType: 'heat_demand' }, 'token'),
    )
    expect(await within(source).findByRole('link', { name: 'Open' })).toHaveAttribute('href', '/forecasting/55')
  })

  it('reports unsaved parameter edits and clears them on save and on unmount', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([batteryAsset])
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({ parameters: { 'assets.soc_min': 20 } })
    vi.spyOn(envApi, 'setAssetParameters').mockResolvedValue({ parameters: { 'assets.soc_min': 25 } })
    const onDirtyChange = vi.fn()

    const { unmount } = render(
      <BuildingDetailDialog embedded building={building} token="token" onClose={() => {}} onDirtyChange={onDirtyChange} />,
    )

    fireEvent.mouseDown(await screen.findByRole('tab', { name: 'Battery' }))
    fireEvent.change(await screen.findByLabelText(/SoC Min/i), { target: { value: '25' } })
    await waitFor(() => expect(onDirtyChange).toHaveBeenLastCalledWith(true))

    fireEvent.click(screen.getByRole('button', { name: /save changes/i }))
    await waitFor(() => expect(onDirtyChange).toHaveBeenLastCalledWith(false))

    fireEvent.change(screen.getByLabelText(/SoC Min/i), { target: { value: '30' } })
    await waitFor(() => expect(onDirtyChange).toHaveBeenLastCalledWith(true))
    unmount()
    expect(onDirtyChange).toHaveBeenLastCalledWith(false)
  })

  it('lists the given runs and opens the chosen one; failed runs cannot open results', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([])
    const onOpenRun = vi.fn()

    render(
      <BuildingDetailDialog
        embedded
        building={building}
        token="token"
        onClose={() => {}}
        runs={[run, { ...run, id: 8, status: 'FAILED', algorithm: 'SAC' }]}
        onOpenRun={onOpenRun}
      />,
    )

    const list = await screen.findByRole('list', { name: 'Runs of this building' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Open results of run R-8' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Open results of run R-9' }))
    expect(onOpenRun).toHaveBeenCalledWith(run)
  })

  it('says so when no run includes the building', async () => {
    mockProfiles()
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([])

    render(<BuildingDetailDialog embedded building={building} token="token" onClose={() => {}} />)

    expect(await screen.findByText('No runs include this building yet.')).toBeInTheDocument()
  })

  it('keeps an unsaved parameter edit when a reference is attached to the same asset', async () => {
    mockProfiles({ datasets: [demandDataset] })
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([batteryAsset])
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({ parameters: { 'assets.soc_min': 20 } })
    vi.spyOn(forecastApi, 'listForecastTasks').mockResolvedValue([])
    // The server answers with every stored parameter, including the stale soc_min.
    vi.spyOn(envApi, 'setAssetParameters').mockImplementation(async (_token, _id, parameters) => ({ parameters: { 'assets.soc_min': 20, ...parameters } }))

    render(<BuildingDetailDialog embedded building={building} token="token" onClose={() => {}} />)

    fireEvent.mouseDown(await screen.findByRole('tab', { name: 'Battery' }))
    fireEvent.change(await screen.findByLabelText(/SoC Min/i), { target: { value: '25' } })
    const source = screen.getByRole('group', { name: 'Price signal reference' })
    const select = within(source).getByRole('combobox', { name: /price signal reference dataset/i })
    await waitFor(() => expect(select).toBeEnabled())
    fireEvent.click(select)
    fireEvent.click(await screen.findByRole('option', { name: /library meter 2024/i }))

    await waitFor(() => expect(within(source).getByRole('status')).toHaveTextContent('Library meter 2024'))
    expect(screen.getByLabelText(/SoC Min/i)).toHaveValue(25)
    expect(screen.getByRole('button', { name: /save changes/i })).toBeEnabled()
  })

  describe('forecast as a building profile', () => {
    const task = { id: 7, name: 'Library load', forecast_type: 'electric_demand' } as forecastApi.ForecastTask
    const completedRun = {
      experiment_id: 70,
      name: 'Run',
      status: 'completed',
      model_label: 'TiDE',
      created_at: '2026-01-01T00:00:00Z',
      completed_at: '2026-01-01T01:00:00Z',
    } as forecastApi.ForecastTaskRun

    interface ForecastRow {
      timestamp: string
      forecasted: number
      actual: number
    }

    const hourly = (count: number): ForecastRow[] =>
      Array.from({ length: count }, (_, hour) => ({
        timestamp: new Date(Date.UTC(2025, 0, 1, hour)).toISOString().slice(0, 19),
        forecasted: 1 + (hour % 5),
        actual: 1,
      }))

    async function openForecastSource(rows: ForecastRow[]) {
      mockProfiles()
      vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue([])
      vi.spyOn(forecastApi, 'listForecastTasks').mockResolvedValue([task])
      vi.spyOn(forecastApi, 'listForecastTaskRuns').mockResolvedValue([completedRun])
      vi.spyOn(experimentsApi, 'getExperimentResults').mockResolvedValue({ metrics: {}, forecastRows: rows.map((row) => ({ ...row })) })

      render(<BuildingDetailDialog embedded building={building} token="token" onClose={() => {}} />)

      const demand = await screen.findByRole('group', { name: 'Demand profile' })
      fireEvent.click(within(demand).getByRole('radio', { name: 'Forecast' }))
      const select = within(demand).getByRole('combobox', { name: 'demand forecast' })
      await waitFor(() => expect(select).toBeEnabled())
      fireEvent.click(select)
      fireEvent.click(await screen.findByRole('option', { name: 'Library load' }))
      return demand
    }

    it('imports a completed run that covers a whole hourly year as the demand profile', async () => {
      const upload = vi.spyOn(comparisonsApi, 'uploadDemandProfile').mockResolvedValue({ kind: 'demand', year: 2025, row_count: 8760, preview: [] })
      const demand = await openForecastSource(hourly(8760))

      await within(demand).findByText('8,760 hourly values for 2025, ready to import.')
      fireEvent.click(within(demand).getByRole('button', { name: 'Import' }))

      await waitFor(() => expect(upload).toHaveBeenCalledWith('token', 3, expect.any(File)))
      const file = upload.mock.calls[0][2] as File
      expect(file.name).toBe('Library load · run 70.csv')
      const { promise: contents, resolve } = Promise.withResolvers<string>()
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result))
      reader.readAsText(file)
      const text = await contents
      const lines = text.trim().split('\n')
      expect(lines[0]).toBe('timestamp,demand_kW')
      expect(lines).toHaveLength(8761)
      expect(lines[1]).toBe('2025-01-01 00:00:00,1.000000')
      expect(lines[8760]).toBe('2025-12-31 23:00:00,' + (1 + (8759 % 5)).toFixed(6))
      await waitFor(() => expect(within(demand).getByRole('status')).toHaveTextContent(/2025.*8,760.*Library load/))
    })

    it('refuses a run whose horizon does not cover the year and says why', async () => {
      const upload = vi.spyOn(comparisonsApi, 'uploadDemandProfile')
      const demand = await openForecastSource(hourly(336))

      expect(await within(demand).findByText(/Cannot import: The run covers 336 h; an annual profile needs 8,760 consecutive hours\./)).toBeInTheDocument()
      expect(within(demand).getByRole('button', { name: 'Import' })).toBeDisabled()
      expect(upload).not.toHaveBeenCalled()
    })
  })
})
