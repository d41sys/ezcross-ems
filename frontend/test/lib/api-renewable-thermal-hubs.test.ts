import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  buildGeothermalOrcPreset,
  buildGreenhouseHubPreset,
  buildSolarPtesPreset,
  buildWteBiomassChpPreset,
  runGeothermalOrcDispatch,
  runGreenhouseHubSimulation,
  runSolarPtesDispatch,
  runWteBiomassChpDispatch,
} from '@/lib/api/renewable-thermal-hubs'

describe('renewable-thermal-hubs API client & presets', () => {
  const fetchMock = vi.fn<typeof fetch>()

  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  function mockJsonResponse(body: unknown) {
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
  }

  it('calls POST /renewable-thermal-hubs/solar-ptes with auth token and payload', async () => {
    mockJsonResponse({
      stratified_ptes: { layer_temperatures_c: [[35.0, 35.0], [35.5, 34.9]] },
      kpis: { opex_savings_eur: 120.5 },
      hydrated_from_environment: null,
    })
    const payload = buildSolarPtesPreset({ environmentId: 7 })
    const controller = new AbortController()

    const res = await runSolarPtesDispatch('tok-solar', payload, controller.signal)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(String(url)).toContain('/renewable-thermal-hubs/solar-ptes')
    expect(init?.method).toBe('POST')
    expect((init?.headers as Record<string, string>)?.Authorization).toBe('Bearer tok-solar')
    expect(init?.signal).toBe(controller.signal)
    expect(JSON.parse(String(init?.body))).toMatchObject({ environment_id: 7 })
    expect(res.stratified_ptes?.layer_temperatures_c).toHaveLength(2)
  })

  it('calls POST /renewable-thermal-hubs/geothermal-orc with nested time_series', async () => {
    mockJsonResponse({ kpis: { net_savings_eur: 88.2 }, hydrated_from_environment: null })
    const payload = buildGeothermalOrcPreset({ cogenerationMode: 'series' })

    await runGeothermalOrcDispatch('tok-geo', payload)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(String(url)).toContain('/renewable-thermal-hubs/geothermal-orc')
    expect(init?.method).toBe('POST')
    const sent = JSON.parse(String(init?.body))
    expect(sent.time_series.heat_demand_mw_th.length).toBeGreaterThanOrEqual(4)
    expect(sent.orc.cogeneration_mode).toBe('series')
  })

  it('calls POST /renewable-thermal-hubs/wte-biomass-chp with flat MW contract', async () => {
    mockJsonResponse({
      dispatch: {
        chp_extraction_heat_mw: [18.2],
        chp_bypass_heat_mw: [4.5],
        chp_electric_mw: [12.1],
        direct_condensation_heat_mw: [5.4],
        hp_heat_mw: [3.2],
        aux_boiler_heat_mw: [0.0],
        tes_soc_mwh: [49.5, 51.0],
        tes_charge_mw: [1.5],
        tes_discharge_mw: [0.0],
      },
      kpis: { cost_savings_eur: 210.0 },
      hydrated_from_environment: null,
    })
    const payload = buildWteBiomassChpPreset({ etsPriceEurPerTonne: 95 })

    const res = await runWteBiomassChpDispatch('tok-wte', payload)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(String(url)).toContain('/renewable-thermal-hubs/wte-biomass-chp')
    const sent = JSON.parse(String(init?.body))
    expect(sent.ets_price_eur_per_tonne).toBe(95)
    expect(Array.isArray(sent.heat_demand_mw)).toBe(true)
    expect(res.dispatch.chp_extraction_heat_mw).toEqual([18.2])
    expect(res.dispatch.chp_bypass_heat_mw).toEqual([4.5])
    expect(res.dispatch.chp_electric_mw).toEqual([12.1])
    expect(res.dispatch.direct_condensation_heat_mw).toEqual([5.4])
  })

  it('calls POST /renewable-thermal-hubs/greenhouse-hub with step_hours', async () => {
    mockJsonResponse({ conservation: { all_balanced: true }, hydrated_from_environment: null })
    const payload = buildGreenhouseHubPreset({ dliTargetMolM2Day: 18 })

    await runGreenhouseHubSimulation('tok-gh', payload)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(String(url)).toContain('/renewable-thermal-hubs/greenhouse-hub')
    const sent = JSON.parse(String(init?.body))
    expect(sent.step_hours).toBe(1.0)
    expect(sent.lighting.dli_target_mol_m2_day).toBe(18)
  })

  it('enforces all Gate B physics invariants on every sample preset', () => {
    // 1. Solar PTES: required collector temps, active solar cycling (initial_soc_fraction=0), & positive PTES caps
    const solar = buildSolarPtesPreset()
    expect(solar.collector.ambient_temp_c).toBeDefined()
    expect(solar.collector.mean_fluid_temp_c).toBeDefined()
    expect(solar.ptes.ptes_max_charge_kw).toBeGreaterThan(0)
    expect(solar.ptes.ptes_max_discharge_kw).toBeGreaterThan(0)
    expect(solar.ptes.initial_soc_fraction).toBe(0)
    expect(Number.isInteger(solar.economics?.project_lifetime_years)).toBe(true)

    // 2. Geothermal ORC: nested time_series & dh_supply > dh_return
    const geo = buildGeothermalOrcPreset()
    expect(Number(geo.time_series.dh_supply_temp_c)).toBeGreaterThan(
      Number(geo.time_series.dh_return_temp_c),
    )

    // 3. WtE / Biomass CHP: CHP polygon invariant
    const wte = buildWteBiomassChpPreset()
    const cm = wte.back_pressure_cm ?? 0.35
    const cv = wte.power_loss_cv ?? 0.15
    const etaCond = wte.condensing_electric_efficiency ?? 0.28
    const etaBoiler = wte.boiler_efficiency ?? 0.88
    expect(((1 + cm) * etaCond) / (cm + cv)).toBeLessThanOrEqual(etaBoiler + 1e-12)

    // 4. Greenhouse Hub: 24 / step_hours integer, export <= import, chp eta sum <= 1
    const gh = buildGreenhouseHubPreset()
    expect(Number.isInteger(24 / gh.step_hours)).toBe(true)
    const exp = gh.elec_export_price_eur_per_kwh as number[]
    gh.elec_price_eur_per_kwh.forEach((imp, idx) => {
      expect(exp[idx]).toBeLessThanOrEqual(imp)
    })
    expect((gh.chp?.eta_elec ?? 0) + (gh.chp?.eta_th ?? 0)).toBeLessThanOrEqual(1.0)
  })
})
