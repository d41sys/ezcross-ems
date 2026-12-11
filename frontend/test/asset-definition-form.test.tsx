import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AssetDefinitionForm } from '@/components/building-panel/asset-definition-form'
import { BuildingDetailDialog } from '@/components/building-panel/building-detail-dialog'
import {
  BUILTIN_ASSET_DEFINITIONS,
  formatFieldLimit,
  getAssetDefinition,
  listAssetDefinitions,
  registerAssetDefinition,
  validateAssetConfig,
  type AssetTypeDefinition,
} from '@/lib/asset-definitions'
import * as comparisonsApi from '@/lib/api/comparisons'
import * as datasetsApi from '@/lib/api/datasets'
import * as envApi from '@/lib/api/environments'
import * as forecastApi from '@/lib/api/forecast-tasks'
import type { Asset, Building } from '@/lib/api/environments'

describe('asset-definitions registry & validator', () => {
  it('registers all core DigiRES asset types and resolves aliases like BESS', () => {
    const types = listAssetDefinitions().map((def) => def.type)
    expect(types).toEqual(
      expect.arrayContaining([
        'SOLAR_PV',
        'SOLAR_THERMAL',
        'BATTERY',
        'EV_CHARGER',
        'HEAT_PUMP',
        'THERMAL_STORAGE',
        'BOILER',
        'CHP',
        'P2X',
      ]),
    )

    expect(getAssetDefinition('SOLAR_THERMAL')?.creatable).not.toBe(false)
    expect(getAssetDefinition('THERMAL_STORAGE')?.creatable).toBe(false)
    expect(getAssetDefinition('P2X')?.creatable).toBe(false)

    expect(getAssetDefinition('BESS')?.type).toBe('BATTERY')
    expect(getAssetDefinition('bess')?.type).toBe('BATTERY')
    expect(getAssetDefinition('solar_pv')?.type).toBe('SOLAR_PV')
  })

  it('rejects out-of-range, empty, non-numeric, and fractional integer values with clear messages', () => {
    const ev = getAssetDefinition('EV_CHARGER')!
    const result = validateAssetConfig(ev, {
      max_power_kw: 500,
      min_power_kw: '',
      charger_count: 2.5,
      charging_efficiency_pct: 'abc',
      v2g_enabled: false,
    })

    expect(result.valid).toBe(false)
    expect(result.fieldErrors.max_power_kw).toBe('Max power must be between 1.4 and 350 kW')
    expect(result.fieldErrors.min_power_kw).toBe('Min power is required')
    expect(result.fieldErrors.charger_count).toBe('Charger count must be a whole number')
    expect(result.fieldErrors.charging_efficiency_pct).toBe('Charging efficiency must be a valid number')
  })

  it('enforces cross-field physics rules for BESS, EV charger, thermal storage, and CHP', () => {
    const battery = getAssetDefinition('BATTERY')!
    const badSocOrder = validateAssetConfig(battery, {
      storage_kwh: 100,
      max_power_kw: 50,
      min_soc_pct: 80,
      max_soc_pct: 60,
      initial_soc_pct: 70,
      round_trip_efficiency_pct: 90,
    })
    expect(badSocOrder.valid).toBe(false)
    expect(badSocOrder.formErrors).toContain('Minimum SoC (80 %) cannot exceed Maximum SoC (60 %)')

    const badInitialSoc = validateAssetConfig(battery, {
      storage_kwh: 100,
      max_power_kw: 50,
      min_soc_pct: 20,
      max_soc_pct: 80,
      initial_soc_pct: 90,
      round_trip_efficiency_pct: 90,
    })
    expect(badInitialSoc.valid).toBe(false)
    expect(badInitialSoc.formErrors).toContain(
      'Initial SoC (90 %) must be between Minimum SoC (20 %) and Maximum SoC (80 %)',
    )

    const ev = getAssetDefinition('EV_CHARGER')!
    const badEvPower = validateAssetConfig(ev, {
      max_power_kw: 11,
      min_power_kw: 22,
      charger_count: 2,
      charging_efficiency_pct: 92,
      v2g_enabled: true,
    })
    expect(badEvPower.valid).toBe(false)
    expect(badEvPower.formErrors).toContain('Min power (22 kW) cannot exceed Max power (11 kW)')

    const tes = getAssetDefinition('THERMAL_STORAGE')!
    const badTemps = validateAssetConfig(tes, {
      storage_kwh: 100,
      max_thermal_power_kw: 25,
      standing_loss_pct_h: 0.2,
      min_temperature_c: 70,
      max_temperature_c: 70,
    })
    expect(badTemps.valid).toBe(false)
    expect(badTemps.formErrors).toContain(
      'Minimum temperature (70 °C) must be less than Maximum temperature (70 °C)',
    )

    const chp = getAssetDefinition('CHP')!
    const badChpEff = validateAssetConfig(chp, {
      electric_capacity_kw: 50,
      thermal_capacity_kw: 80,
      electric_efficiency_pct: 55,
      thermal_efficiency_pct: 55,
      min_modulation_pct: 40,
    })
    expect(badChpEff.valid).toBe(false)
    expect(badChpEff.formErrors).toContain(
      'Combined electric (55 %) and thermal (55 %) efficiency cannot exceed 100 %',
    )

    const solarThermal = getAssetDefinition('SOLAR_THERMAL')!
    const badSolarThermalFlow = validateAssetConfig(solarThermal, {
      thermal_capacity_kw: 15,
      collector_area_m2: 20,
      tilt_deg: 35,
      azimuth_deg: 180,
      optical_efficiency_pct: 75,
      min_flow_temperature_c: 85,
      max_flow_temperature_c: 80,
    })
    expect(badSolarThermalFlow.valid).toBe(false)
    expect(badSolarThermalFlow.formErrors).toContain(
      'Minimum flow temperature (85 °C) must be less than Maximum flow temperature (80 °C)',
    )
  })

  it('formats min-only, max-only, and unbounded limits and validates select/boolean/one-sided bounds', () => {
    const customDef: AssetTypeDefinition = {
      type: 'CUSTOM_TEST',
      aliases: ['CT_ALIAS'],
      label: 'Custom test asset',
      shortLabel: 'CT',
      carrier: 'electricity',
      description: 'Test fixture for one-sided bounds, selects, and booleans.',
      fields: [
        { key: 'min_only', label: 'Min only', kind: 'number', unit: 'kW', min: 5, required: true, defaultValue: 10 },
        { key: 'max_only', label: 'Max only', kind: 'number', unit: '%', max: 80, required: true, defaultValue: 50 },
        { key: 'unbounded', label: 'Unbounded', kind: 'number', defaultValue: 0 },
        {
          key: 'mode',
          label: 'Mode',
          kind: 'select',
          required: true,
          defaultValue: 'auto',
          options: [
            { value: 'auto', label: 'Auto' },
            { value: 'manual', label: 'Manual' },
          ],
        },
        { key: 'active', label: 'Active', kind: 'boolean', required: true, defaultValue: true },
      ],
    }

    expect(formatFieldLimit(customDef.fields[0])).toBe('≥ 5 kW')
    expect(formatFieldLimit(customDef.fields[1])).toBe('≤ 80 %')
    expect(formatFieldLimit(customDef.fields[2])).toBeNull()
    expect(formatFieldLimit(customDef.fields[3])).toBeNull()

    const unregister = registerAssetDefinition(customDef)
    expect(getAssetDefinition('CT_ALIAS')?.type).toBe('CUSTOM_TEST')

    const bad = validateAssetConfig(customDef, {
      min_only: 2,
      max_only: 95,
      unbounded: '',
      mode: 'invalid_mode',
      active: 'not-a-bool',
    })
    expect(bad.valid).toBe(false)
    expect(bad.fieldErrors.min_only).toBe('Min only must be at least 5 kW')
    expect(bad.fieldErrors.max_only).toBe('Max only must be at most 80 %')
    expect(bad.fieldErrors.unbounded).toBeUndefined()
    expect(bad.fieldErrors.mode).toBe('Mode must be one of the available options')
    expect(bad.fieldErrors.active).toBe('Active must be enabled or disabled')

    const missingSelectAndBool = validateAssetConfig(customDef, {
      min_only: 10,
      max_only: 50,
      mode: '',
      active: null,
    })
    expect(missingSelectAndBool.fieldErrors.mode).toBe('Mode is required')
    expect(missingSelectAndBool.fieldErrors.active).toBe('Active is required')

    const coerced = validateAssetConfig(customDef, {
      min_only: '12',
      max_only: '60',
      mode: 'manual',
      active: 'false',
    })
    expect(coerced.valid).toBe(true)
    expect(coerced.values).toEqual({
      min_only: 12,
      max_only: 60,
      mode: 'manual',
      active: false,
    })

    // Overriding and restoring an existing definition cleans up cleanly
    const unregisterOverride = registerAssetDefinition({
      ...customDef,
      label: 'Updated custom test asset',
    })
    expect(getAssetDefinition('CUSTOM_TEST')?.label).toBe('Updated custom test asset')
    unregisterOverride()
    expect(getAssetDefinition('CUSTOM_TEST')?.label).toBe('Custom test asset')

    unregister()
    expect(getAssetDefinition('CUSTOM_TEST')).toBeUndefined()
    expect(getAssetDefinition('CT_ALIAS')).toBeUndefined()
  })
})

describe('AssetDefinitionForm', () => {
  it.each(BUILTIN_ASSET_DEFINITIONS)(
    'renders $type ($label) with visible units and limits for every numeric field',
    (definition) => {
      render(<AssetDefinitionForm assetType={definition.type} onSubmit={vi.fn()} />)

      expect(screen.getByRole('heading', { name: definition.label })).toBeInTheDocument()

      for (const field of definition.fields) {
        const fieldRow = screen.getByTestId(`asset-field-${field.key}`)
        expect(within(fieldRow).getByText(field.label)).toBeInTheDocument()

        if (field.kind === 'number') {
          const input = within(fieldRow).getByLabelText(field.label)
          expect(input).toHaveValue(field.defaultValue)
          if (field.unit) {
            expect(within(fieldRow).getByText(field.unit)).toBeInTheDocument()
          }
          const limit = formatFieldLimit(field)
          if (limit) {
            expect(within(fieldRow).getByText(`Limits: ${limit}`)).toBeInTheDocument()
          }
        }
      }
    },
  )

  it('refuses out-of-range and empty required values with clear inline errors and prevents onSubmit', () => {
    const onSubmit = vi.fn()
    render(<AssetDefinitionForm assetType="BATTERY" onSubmit={onSubmit} />)

    const maxSocInput = screen.getByLabelText('Maximum SoC')
    fireEvent.change(maxSocInput, { target: { value: '120' } })

    expect(maxSocInput).toHaveAttribute('aria-invalid', 'true')
    const errorMessage = screen.getByText('Maximum SoC must be between 10 and 100 %')
    expect(errorMessage).toBeInTheDocument()
    expect(maxSocInput.getAttribute('aria-describedby')).toContain(errorMessage.id)

    const capacityInput = screen.getByLabelText('Storage capacity')
    fireEvent.change(capacityInput, { target: { value: '' } })
    expect(capacityInput).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByText('Storage capacity is required')).toBeInTheDocument()

    const submitButton = screen.getByRole('button', { name: /save configuration/i })
    expect(submitButton).toBeDisabled()
    fireEvent.submit(screen.getByRole('form', { name: /battery \(bess\) configuration/i }))
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('refuses cross-field violations (min_soc > max_soc and CHP total efficiency > 100%)', () => {
    const onBatterySubmit = vi.fn()
    const { unmount } = render(<AssetDefinitionForm assetType="BESS" onSubmit={onBatterySubmit} />)

    fireEvent.change(screen.getByLabelText('Minimum SoC'), { target: { value: '80' } })
    fireEvent.change(screen.getByLabelText('Maximum SoC'), { target: { value: '60' } })

    expect(
      screen.getByText('Minimum SoC (80 %) cannot exceed Maximum SoC (60 %)'),
    ).toBeInTheDocument()
    expect(screen.getByLabelText('Minimum SoC')).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByLabelText('Maximum SoC')).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('button', { name: /save configuration/i })).toBeDisabled()
    fireEvent.submit(screen.getByRole('form', { name: /battery \(bess\) configuration/i }))
    expect(onBatterySubmit).not.toHaveBeenCalled()

    unmount()

    const onChpSubmit = vi.fn()
    render(<AssetDefinitionForm assetType="CHP" onSubmit={onChpSubmit} />)

    fireEvent.change(screen.getByLabelText('Electric efficiency'), { target: { value: '50' } })
    fireEvent.change(screen.getByLabelText('Thermal efficiency'), { target: { value: '60' } })

    expect(
      screen.getByText('Combined electric (50 %) and thermal (60 %) efficiency cannot exceed 100 %'),
    ).toBeInTheDocument()
    fireEvent.submit(screen.getByRole('form', { name: /chp configuration/i }))
    expect(onChpSubmit).not.toHaveBeenCalled()
  })

  it('submits typed normalized values when all fields and cross-field rules are valid', () => {
    const onSubmit = vi.fn()
    render(<AssetDefinitionForm assetType="SOLAR_PV" onSubmit={onSubmit} />)

    fireEvent.change(screen.getByLabelText('Peak capacity'), { target: { value: '42.5' } })
    fireEvent.change(screen.getByLabelText('Tilt angle'), { target: { value: '30' } })
    fireEvent.change(screen.getByLabelText('Azimuth'), { target: { value: '195' } })
    fireEvent.change(screen.getByLabelText('Inverter efficiency'), { target: { value: '97.5' } })
    fireEvent.click(screen.getByRole('switch', { name: 'Curtailment allowed' }))

    const submitButton = screen.getByRole('button', { name: /save configuration/i })
    expect(submitButton).toBeEnabled()
    fireEvent.click(submitButton)

    expect(onSubmit).toHaveBeenCalledTimes(1)
    expect(onSubmit).toHaveBeenCalledWith({
      capacity_kw: 42.5,
      tilt_deg: 30,
      azimuth_deg: 195,
      inverter_efficiency_pct: 97.5,
      curtailment_allowed: false,
    })
  })

  it('renders and validates a brand-new custom AssetTypeDefinition with zero new form code', () => {
    const fuelCellDefinition: AssetTypeDefinition = {
      type: 'FUEL_CELL',
      label: 'Stationary fuel cell',
      shortLabel: 'FC',
      carrier: 'multi-energy',
      description: 'Hydrogen fuel cell generating electricity and recoverable heat.',
      fields: [
        {
          key: 'rated_output_kw',
          label: 'Rated output',
          kind: 'number',
          unit: 'kW',
          min: 5,
          max: 500,
          step: 5,
          required: true,
          defaultValue: 50,
          section: 'Sizing',
        },
        {
          key: 'stack_type',
          label: 'Stack type',
          kind: 'select',
          required: true,
          defaultValue: 'SOFC',
          options: [
            { value: 'SOFC', label: 'Solid oxide (SOFC)' },
            { value: 'PEMFC', label: 'Proton exchange (PEMFC)' },
          ],
          section: 'Technology',
        },
        {
          key: 'heat_recovery',
          label: 'Heat recovery enabled',
          kind: 'boolean',
          defaultValue: true,
          section: 'Technology',
        },
      ],
      crossFieldRules: [
        {
          id: 'pemfc_max_output',
          fields: ['rated_output_kw', 'stack_type'],
          validate: (values) => {
            if (values.stack_type === 'PEMFC' && Number(values.rated_output_kw) > 250) {
              return 'PEMFC stack rated output cannot exceed 250 kW'
            }
            return null
          },
        },
      ],
    }

    const onSubmit = vi.fn()
    render(<AssetDefinitionForm definition={fuelCellDefinition} onSubmit={onSubmit} />)

    expect(screen.getByRole('heading', { name: 'Stationary fuel cell' })).toBeInTheDocument()
    expect(screen.getByText('Limits: 5–500 kW')).toBeInTheDocument()

    // Trigger custom select + cross-field rule
    fireEvent.click(screen.getByRole('combobox', { name: 'Stack type' }))
    fireEvent.click(screen.getByRole('option', { name: 'Proton exchange (PEMFC)' }))
    fireEvent.change(screen.getByLabelText('Rated output'), { target: { value: '300' } })

    expect(screen.getByText('PEMFC stack rated output cannot exceed 250 kW')).toBeInTheDocument()
    fireEvent.submit(screen.getByRole('form', { name: /stationary fuel cell configuration/i }))
    expect(onSubmit).not.toHaveBeenCalled()

    // Fix value and toggle boolean
    fireEvent.change(screen.getByLabelText('Rated output'), { target: { value: '150' } })
    fireEvent.click(screen.getByRole('switch', { name: 'Heat recovery enabled' }))
    fireEvent.click(screen.getByRole('button', { name: /save configuration/i }))

    expect(onSubmit).toHaveBeenCalledWith({
      rated_output_kw: 150,
      stack_type: 'PEMFC',
      heat_recovery: false,
    })
  })

  it('shows a clear warning when asked to render an unregistered asset type', () => {
    render(<AssetDefinitionForm assetType="UNKNOWN_TURBINE" />)
    expect(screen.getByRole('alert')).toHaveTextContent('No asset definition is registered for "UNKNOWN_TURBINE".')
  })
})

describe('BuildingDetailDialog inspector integration', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  const building: Building = {
    id: 11,
    name: 'Energy Hub North',
    building_type: 'OFFICE',
    floor_area_m2: 2400,
    num_floors: 3,
    construction_year: 2018,
    height_m: 12,
    latitude: null,
    longitude: null,
    is_energy_hub: true,
    connected_to_network: true,
    heating_demand_kwh_m2_yr: null,
    cooling_demand_kwh_m2_yr: null,
    electricity_demand_kwh_m2_yr: null,
    environment_id: 2,
  }

  function mockInspectorApis(assets: Asset[]) {
    vi.spyOn(envApi, 'getBuildingParameters').mockResolvedValue({ parameters: {} })
    vi.spyOn(envApi, 'getBuildingAssets').mockResolvedValue(assets)
    vi.spyOn(envApi, 'getAssetParameters').mockResolvedValue({ parameters: {} })
    vi.spyOn(comparisonsApi, 'getBuildingProfiles').mockResolvedValue([])
    vi.spyOn(datasetsApi, 'getDatasets').mockResolvedValue([])
    vi.spyOn(forecastApi, 'listForecastTasks').mockResolvedValue([])
  }

  it('renders registry asset types (e.g. CHP and dynamically registered types) and blocks saving invalid edits', async () => {
    const unregister = registerAssetDefinition({
      type: 'WIND_MICRO',
      label: 'Micro wind turbine',
      shortLabel: 'Wind',
      carrier: 'electricity',
      description: 'Roof-mounted micro wind generator.',
      fields: [
        {
          key: 'rotor_power_kw',
          label: 'Rotor rated power',
          kind: 'number',
          unit: 'kW',
          min: 1,
          max: 50,
          step: 0.5,
          required: true,
          defaultValue: 5,
        },
      ],
    })

    try {
      const chpAsset: Asset = {
        id: 201,
        name: 'Campus CHP',
        asset_type: 'CHP',
        capacity_kw: 50,
        storage_kwh: null,
        efficiency: 0.85,
        environment_id: 2,
        building_id: 11,
      }
      const windAsset: Asset = {
        id: 202,
        name: 'Roof turbine',
        asset_type: 'WIND_MICRO',
        capacity_kw: 5,
        storage_kwh: null,
        efficiency: null,
        environment_id: 2,
        building_id: 11,
      }
      mockInspectorApis([chpAsset, windAsset])
      const setParams = vi.spyOn(envApi, 'setAssetParameters').mockResolvedValue({ parameters: {} })

      render(<BuildingDetailDialog embedded building={building} token="tok" onClose={() => {}} />)

      // Dynamically registered asset type renders with units & limits without new form code
      fireEvent.click(await screen.findByRole('button', { name: /^Roof turbine/ }))
      const rotorInput = await screen.findByLabelText('Rotor rated power')
      expect(rotorInput).toHaveValue(5)
      expect(screen.getByText('Limits: 1–50 kW')).toBeInTheDocument()

      // Entering an out-of-range value disables saving and shows a clear error
      fireEvent.change(rotorInput, { target: { value: '120' } })
      expect(screen.getByText('Rotor rated power must be between 1 and 50 kW')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /save changes/i })).toBeDisabled()
      expect(setParams).not.toHaveBeenCalled()

      // Fixing the value re-enables saving and persists normalized numeric parameters
      fireEvent.change(rotorInput, { target: { value: '12.5' } })
      const saveButton = screen.getByRole('button', { name: /save changes/i })
      expect(saveButton).toBeEnabled()
      fireEvent.click(saveButton)

      await waitFor(() =>
        expect(setParams).toHaveBeenCalledWith('tok', 202, expect.objectContaining({ 'assets.rotor_power_kw': 12.5 })),
      )
    } finally {
      unregister()
    }
  })

  it('keeps inline field errors and aria-invalid visible after collapsing and reopening an invalid asset', async () => {
    const chpAsset: Asset = {
      id: 301,
      name: 'Campus CHP',
      asset_type: 'CHP',
      capacity_kw: 50,
      storage_kwh: null,
      efficiency: 0.85,
      environment_id: 2,
      building_id: 11,
    }
    const solarThermalAsset: Asset = {
      id: 302,
      name: 'Roof Solar Thermal',
      asset_type: 'SOLAR_THERMAL',
      capacity_kw: 15,
      storage_kwh: null,
      efficiency: 0.75,
      environment_id: 2,
      building_id: 11,
    }
    mockInspectorApis([chpAsset, solarThermalAsset])

    render(<BuildingDetailDialog embedded building={building} token="tok" onClose={() => {}} />)

    // Open CHP and enter an out-of-range value
    fireEvent.click(await screen.findByRole('button', { name: /^Campus CHP/ }))
    const electricInput = await screen.findByLabelText('Electric capacity')
    fireEvent.change(electricInput, { target: { value: '0' } })
    expect(screen.getByText('Electric capacity must be between 1 and 50000 kW')).toBeInTheDocument()
    expect(electricInput).toHaveAttribute('aria-invalid', 'true')

    // Switch away to Solar Thermal (collapsing Campus CHP)
    fireEvent.click(screen.getByRole('button', { name: /^Roof Solar Thermal/ }))
    expect(await screen.findByLabelText('Collector area')).toBeInTheDocument()
    expect(screen.queryByLabelText('Electric capacity')).not.toBeInTheDocument()

    // Reopen Campus CHP — inline error and aria-invalid must still be visible
    fireEvent.click(screen.getByRole('button', { name: /^Campus CHP/ }))
    const reopenedInput = await screen.findByLabelText('Electric capacity')
    expect(reopenedInput).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByText('Electric capacity must be between 1 and 50000 kW')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /save changes/i })).toBeDisabled()
  })

  it('excludes non-creatable asset types from Add asset and surfaces creation failures cleanly', async () => {
    const user = userEvent.setup()
    mockInspectorApis([])
    vi.spyOn(envApi, 'createAsset').mockRejectedValue(new Error('422 Unprocessable Entity'))

    render(<BuildingDetailDialog embedded building={building} token="tok" onClose={() => {}} />)

    const addButton = await screen.findByRole('button', { name: /add asset/i })
    await user.click(addButton)

    // Backend-supported canonical types (including Solar thermal & CHP) are offered
    const solarThermalItem = await screen.findByRole('menuitem', { name: /solar thermal/i })
    expect(solarThermalItem).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /^chp$/i })).toBeInTheDocument()

    // Inspectable-only types not accepted by backend AssetCreate are excluded
    expect(screen.queryByRole('menuitem', { name: /thermal storage/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: /p2x electrolyser/i })).not.toBeInTheDocument()

    // A rejected createAsset call surfaces a user-facing alert instead of an unhandled rejection
    await user.click(solarThermalItem)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not add Solar thermal: 422 Unprocessable Entity',
    )
  })
})
