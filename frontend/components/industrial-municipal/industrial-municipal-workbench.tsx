'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { EChartsBase } from '@/components/charts/echarts-base'
import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardStat,
  CardTitle,
  ChartCard,
  Field,
  FieldLabel,
  Input,
  MonitoringWorkbenchIcon,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
} from '@/components/ui'
import { useChartTheme, withAlpha } from '@/hooks/use-chart-theme'
import {
  getEnvironments,
  runFuelSwitchingEts,
  runSteamAirFlex,
  runUrbanPublicFlex,
  runWaterPumping,
  type Environment,
  type FuelSwitchingEtsRequest,
  type FuelSwitchingEtsResponse,
  type SteamAirFlexRequest,
  type SteamAirFlexResponse,
  type UrbanPublicFlexRequest,
  type UrbanPublicFlexResponse,
  type WaterPumpingRequest,
  type WaterPumpingResponse,
} from '@/lib/api'
import type { HydratedEnvironmentInfo } from '@/lib/api/industrial-municipal'

type TabId = 'fuel-switching' | 'steam-air' | 'water-pumping' | 'urban-public'

const HOURS_24 = Array.from({ length: 24 }, (_, i) => `${String(i).padStart(2, '0')}:00`)

// Synthetic 24-hour EPEX-like day-ahead electricity price profile (EUR/kWh)
const SAMPLE_ELEC_PRICES_KWH: number[] = [
  0.052, 0.044, 0.036, 0.032, 0.038, 0.068,
  0.118, 0.162, 0.145, 0.094, 0.056, 0.034,
  0.022, 0.028, 0.048, 0.082, 0.142, 0.215,
  0.238, 0.198, 0.148, 0.108, 0.078, 0.058,
]

const SAMPLE_HEAT_DEMAND_KW_TH: number[] = [
  1150, 1100, 1080, 1100, 1220, 1450,
  1750, 1950, 2000, 1920, 1880, 1850,
  1820, 1860, 1900, 1940, 1880, 1760,
  1600, 1480, 1380, 1300, 1240, 1180,
]

const SAMPLE_AIR_DEMAND_NM3_MIN: number[] = [
  12, 11, 11, 12, 14, 17,
  21, 24, 25, 24, 23, 22,
  21, 22, 24, 24, 23, 20,
  17, 15, 14, 13, 12, 12,
]

const SAMPLE_WATER_DEMAND_M3_H: number[] = [
  130, 115, 105, 110, 125, 170,
  245, 295, 280, 250, 235, 240,
  245, 235, 230, 245, 275, 305,
  290, 255, 220, 190, 165, 145,
]

const SAMPLE_TRAFFIC_INDEX: number[] = [
  0.14, 0.10, 0.08, 0.08, 0.12, 0.24,
  0.54, 0.84, 0.90, 0.72, 0.62, 0.66,
  0.70, 0.68, 0.66, 0.76, 0.90, 0.94,
  0.80, 0.62, 0.46, 0.34, 0.24, 0.18,
]

const SAMPLE_SWAP_DEMAND_PACKS: number[] = [
  1.0, 0.5, 0.5, 0.5, 1.0, 2.0,
  4.0, 7.0, 8.0, 5.0, 4.0, 5.0,
  6.0, 5.0, 5.0, 6.0, 9.0, 10.0,
  8.0, 6.0, 4.0, 3.0, 2.0, 1.5,
]

const SAMPLE_URBAN_PV_KW: number[] = [
  0, 0, 0, 0, 0, 0,
  1.5, 5.0, 10.0, 14.5, 17.5, 19.5,
  20.0, 18.5, 15.0, 10.5, 5.5, 1.5,
  0, 0, 0, 0, 0, 0,
]

function parsePositiveNumber(raw: string, fallback: number, min = 0): number {
  const n = Number(raw)
  if (!Number.isFinite(n) || n < min) return fallback
  return n
}

function fmtNum(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function fmtPct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${fmtNum(value, digits)}%`
}

function ProvenanceBanner({
  hydrated,
  presetLabel,
}: {
  hydrated: HydratedEnvironmentInfo | null | undefined
  presetLabel: string
}) {
  const overrideEntries = hydrated ? Object.entries(hydrated.applied_overrides) : []
  return (
    <Card surface="subtle" rounded="xl">
      <CardContent className="flex flex-col gap-2 p-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="warning" size="sm">
            Sample scenario (labelled)
          </Badge>
          {hydrated ? (
            <Badge variant="success" size="sm">
              Environment hydrated: {hydrated.environment_name} ({hydrated.country})
            </Badge>
          ) : (
            <Badge variant="neutral" size="sm">
              Standalone synthetic preset
            </Badge>
          )}
          <Text as="span" size="xs" tone="soft">
            {presetLabel}
          </Text>
        </div>

        {hydrated && (
          <div className="flex flex-wrap items-center gap-1.5">
            {overrideEntries.length > 0 ? (
              overrideEntries.map(([key, val]) => (
                <Badge key={key} variant="outline" size="xs">
                  {key}={typeof val === 'number' ? fmtNum(val, 2) : String(val)}
                </Badge>
              ))
            ) : (
              <Text as="span" size="xs" tone="muted">
                {hydrated.notes[0] ?? 'No asset overrides applied'}
              </Text>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  )
}

export function IndustrialMunicipalWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const theme = useChartTheme()

  const [activeTab, setActiveTab] = useState<TabId>('fuel-switching')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')
  const parsedEnvId = selectedEnvId === 'none' ? null : Number(selectedEnvId)

  // ── Tab 1: EU ETS / CBAM Fuel Switching state ─────────────────────────────
  const [euaPrice, setEuaPrice] = useState<string>('90')
  const [cbamYear, setCbamYear] = useState<string>('2026')
  const [gasPriceKwh, setGasPriceKwh] = useState<string>('0.055')
  const [hthpMaxKw, setHthpMaxKw] = useState<string>('900')
  const [tesCapKwh, setTesCapKwh] = useState<string>('4000')
  const [includeScope2, setIncludeScope2] = useState<boolean>(false)
  const [fuelLoading, setFuelLoading] = useState<boolean>(false)
  const [fuelError, setFuelError] = useState<string | null>(null)
  const [fuelResult, setFuelResult] = useState<FuelSwitchingEtsResponse | null>(null)

  // ── Tab 2: Steam & Compressed Air state ───────────────────────────────────
  const [steamAirMode, setSteamAirMode] = useState<'coupled' | 'steam_header_only' | 'compressed_air_only'>('coupled')
  const [gasPriceMwh, setGasPriceMwh] = useState<string>('52')
  const [steamEtsPrice, setSteamEtsPrice] = useState<string>('85')
  const [accVolumeM3, setAccVolumeM3] = useState<string>('40')
  const [airTankM3, setAirTankM3] = useState<string>('25')
  const [compressorType, setCompressorType] = useState<'vsd' | 'load_unload'>('vsd')
  const [steamLoading, setSteamLoading] = useState<boolean>(false)
  const [steamError, setSteamError] = useState<string | null>(null)
  const [steamResult, setSteamResult] = useState<SteamAirFlexResponse | null>(null)

  // ── Tab 3: Water Pumping & WWTP Biogas CHP state ──────────────────────────
  const [fireReserveM3, setFireReserveM3] = useState<string>('1000')
  const [waterDemandCharge, setWaterDemandCharge] = useState<string>('6')
  const [pumpMaxFlow, setPumpMaxFlow] = useState<string>('420')
  const [biogasEnabled, setBiogasEnabled] = useState<boolean>(true)
  const [chpMaxKw, setChpMaxKw] = useState<string>('45')
  const [waterLoading, setWaterLoading] = useState<boolean>(false)
  const [waterError, setWaterError] = useState<string | null>(null)
  const [waterResult, setWaterResult] = useState<WaterPumpingResponse | null>(null)

  // ── Tab 4: Urban Lighting & Swap Cabinets state ───────────────────────────
  const [numLuminaires, setNumLuminaires] = useState<string>('400')
  const [nominalClass, setNominalClass] = useState<string>('M3')
  const [swapBays, setSwapBays] = useState<string>('24')
  const [feederCapKw, setFeederCapKw] = useState<string>('55')
  const [lightingDrEnabled, setLightingDrEnabled] = useState<boolean>(true)
  const [urbanLoading, setUrbanLoading] = useState<boolean>(false)
  const [urbanError, setUrbanError] = useState<string | null>(null)
  const [urbanResult, setUrbanResult] = useState<UrbanPublicFlexResponse | null>(null)

  // Track which tabs have already auto-run for the current environment selection
  const autoRanRef = useRef<Record<TabId, string | null>>({
    'fuel-switching': null,
    'steam-air': null,
    'water-pumping': null,
    'urban-public': null,
  })

  // Load user's environments for optional DB hydration (StrictMode-safe)
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((envs) => {
        if (!cancelled) setEnvironments(envs)
      })
      .catch(() => {
        if (!cancelled) setEnvironments([])
      })
    return () => {
      cancelled = true
    }
  }, [token])

  // ── Build request payloads ────────────────────────────────────────────────

  const buildFuelPayload = useCallback((): FuelSwitchingEtsRequest => ({
    environment_id: parsedEnvId,
    dt_hours: 1.0,
    heat_demand_kw_th: SAMPLE_HEAT_DEMAND_KW_TH,
    electricity_price_eur_per_kwh: SAMPLE_ELEC_PRICES_KWH,
    gas_price_eur_per_kwh: parsePositiveNumber(gasPriceKwh, 0.055, 0),
    eua_price_eur_per_tco2: parsePositiveNumber(euaPrice, 90, 0),
    gas_boiler: { max_th_kw: 2400.0, eta_gas: 0.90 },
    electric_boiler: { max_th_kw: 1200.0, eta_elec_boiler: 0.99 },
    hthp: { max_th_kw: parsePositiveNumber(hthpMaxKw, 900, 0), cop_hthp: 3.0 },
    clean_fuel_burner: {
      max_th_kw: 600.0,
      clean_fuel_eur_per_kwh: 0.11,
      fuel_name: 'biomethane',
    },
    tes: {
      capacity_kwh_th: parsePositiveNumber(tesCapKwh, 4000, 0),
      max_charge_kw_th: 1000.0,
      max_discharge_kw_th: 1000.0,
      soc_min: 0.10,
      soc_max: 0.95,
      soc_init: 0.50,
    },
    ets_cbam: {
      year: Math.min(2034, Math.max(2026, Math.round(parsePositiveNumber(cbamYear, 2026, 2026)))),
      production_tonnes: 25.0,
      benchmark_tco2_per_tonne: 0.25,
      include_scope2_in_carbon_price: includeScope2,
      tradeable_free_allocation: false,
    },
    include_timeseries: true,
  }), [cbamYear, euaPrice, gasPriceKwh, hthpMaxKw, includeScope2, parsedEnvId, tesCapKwh])

  const buildSteamAirPayload = useCallback((): SteamAirFlexRequest => {
    const pricesMwh = SAMPLE_ELEC_PRICES_KWH.map((p) => Number((p * 1000).toFixed(2)))
    const req: SteamAirFlexRequest = {
      environment_id: parsedEnvId,
      dt_hours: 1.0,
      electricity_prices_eur_per_mwh: pricesMwh,
    }
    if (steamAirMode === 'coupled' || steamAirMode === 'compressed_air_only') {
      req.compressed_air = {
        demand_nm3_per_min: SAMPLE_AIR_DEMAND_NM3_MIN,
        tank_volume_m3: parsePositiveNumber(airTankM3, 25, 1),
        p_min_bar_g: 6.0,
        p_max_bar_g: 8.0,
        rated_power_kw: 180.0,
        rated_flow_nm3_per_min: 32.0,
        compressor_type: compressorType,
        leak_rate_ref_nm3_per_min: 1.2,
      }
    }
    if (steamAirMode === 'coupled' || steamAirMode === 'steam_header_only') {
      req.steam_header = {
        steam_demand_kw_th: SAMPLE_HEAT_DEMAND_KW_TH,
        gas_price_eur_per_mwh: parsePositiveNumber(gasPriceMwh, 52, 0),
        p_eb_max_kw_th: 1500.0,
        p_gb_max_kw_th: 2500.0,
        ets_carbon_price_eur_per_tco2: parsePositiveNumber(steamEtsPrice, 85, 0),
        accumulator_volume_m3: parsePositiveNumber(accVolumeM3, 40, 0),
        p_steam_min_bar: 5.0,
        p_steam_max_bar: 15.0,
        baseline_mode: 'gas_only',
      }
    }
    return req
  }, [accVolumeM3, airTankM3, compressorType, gasPriceMwh, parsedEnvId, steamAirMode, steamEtsPrice])

  const buildWaterPayload = useCallback((): WaterPumpingRequest => {
    const reserve = Math.min(2400, parsePositiveNumber(fireReserveM3, 1000, 0))
    const qMax = Math.max(320, parsePositiveNumber(pumpMaxFlow, 420, 320))
    return {
      environment_id: parsedEnvId,
      step_hours: 1.0,
      water_demand_m3_per_h: SAMPLE_WATER_DEMAND_M3_H,
      electricity_price_eur_per_kwh: SAMPLE_ELEC_PRICES_KWH,
      demand_charge_eur_per_kw: parsePositiveNumber(waterDemandCharge, 6, 0),
      pump: {
        h_static_m: 42.0,
        k_friction_h2_per_m5: 0.00018,
        q_max_m3_per_h: qMax,
        q_bep_m3_per_h: Number((qMax * 0.74).toFixed(1)),
      },
      reservoir: {
        capacity_m3: 3500.0,
        v_min_m3: 450.0,
        v_fire_reserve_m3: reserve,
        v_max_m3: 3300.0,
        v_init_m3: Math.max(reserve + 200, 2100.0),
      },
      biogas: biogasEnabled
        ? {
            inflow_nm3_per_h: Array(24).fill(10.0),
            gasometer_capacity_nm3: 1200.0,
            chp_eta_elec: 0.38,
            chp_eta_th: 0.45,
            chp_p_elec_max_kw: parsePositiveNumber(chpMaxKw, 45, 0),
          }
        : null,
    }
  }, [biogasEnabled, chpMaxKw, fireReserveM3, parsedEnvId, pumpMaxFlow, waterDemandCharge])

  const buildUrbanPayload = useCallback((): UrbanPublicFlexRequest => {
    const minSafetyMap: Record<string, string> = {
      M2: 'M4',
      M3: 'M5',
      M4: 'M6',
      P2: 'P4',
      P3: 'P5',
    }
    return {
      environment_id: parsedEnvId,
      dt_hours: 1.0,
      import_price_eur_kwh: SAMPLE_ELEC_PRICES_KWH,
      street_lighting: {
        num_luminaires: Math.round(parsePositiveNumber(numLuminaires, 400, 0)),
        rated_power_w: 90.0,
        nominal_class: nominalClass,
        min_safety_class: minSafetyMap[nominalClass] ?? 'M5',
        traffic_index: SAMPLE_TRAFFIC_INDEX,
        latitude_deg: parsedEnvId === null ? 51.4416 : null,
        longitude_deg: parsedEnvId === null ? 5.4697 : null,
        day_of_year: 15,
        dr_enabled: lightingDrEnabled,
        dr_price_threshold_eur_kwh: 0.14,
      },
      swap_cabinet: {
        num_bays: Math.max(4, Math.round(parsePositiveNumber(swapBays, 24, 4))),
        pack_capacity_kwh: 1.5,
        slot_charge_rate_kw: 0.75,
        swap_demand_packs: SAMPLE_SWAP_DEMAND_PACKS,
        min_reserve_packs: 4.0,
        initial_ready_packs: Math.min(16, Math.max(4, Math.round(parsePositiveNumber(swapBays, 24, 4)) - 4)),
      },
      feeder: {
        import_cap_kw: parsePositiveNumber(feederCapKw, 55, 10),
        pv_generation_kw: SAMPLE_URBAN_PV_KW,
        export_price_eur_kwh: 0.015,
      },
    }
  }, [feederCapKw, lightingDrEnabled, nominalClass, numLuminaires, parsedEnvId, swapBays])

  // ── Manual execution callbacks ────────────────────────────────────────────

  const executeFuel = useCallback(async (signal?: AbortSignal) => {
    if (!token) return
    setFuelLoading(true)
    setFuelError(null)
    try {
      const res = await runFuelSwitchingEts(token, buildFuelPayload(), signal)
      if (!signal?.aborted) setFuelResult(res)
    } catch (err) {
      if (!signal?.aborted) {
        setFuelError(err instanceof Error ? err.message : 'Failed to run fuel-switching model')
      }
    } finally {
      if (!signal?.aborted) setFuelLoading(false)
    }
  }, [buildFuelPayload, token])

  const executeSteamAir = useCallback(async (signal?: AbortSignal) => {
    if (!token) return
    setSteamLoading(true)
    setSteamError(null)
    try {
      const res = await runSteamAirFlex(token, buildSteamAirPayload(), signal)
      if (!signal?.aborted) setSteamResult(res)
    } catch (err) {
      if (!signal?.aborted) {
        setSteamError(err instanceof Error ? err.message : 'Failed to run steam & air model')
      }
    } finally {
      if (!signal?.aborted) setSteamLoading(false)
    }
  }, [buildSteamAirPayload, token])

  const executeWater = useCallback(async (signal?: AbortSignal) => {
    if (!token) return
    setWaterLoading(true)
    setWaterError(null)
    try {
      const res = await runWaterPumping(token, buildWaterPayload(), signal)
      if (!signal?.aborted) setWaterResult(res)
    } catch (err) {
      if (!signal?.aborted) {
        setWaterError(err instanceof Error ? err.message : 'Failed to run water pumping model')
      }
    } finally {
      if (!signal?.aborted) setWaterLoading(false)
    }
  }, [buildWaterPayload, token])

  const executeUrban = useCallback(async (signal?: AbortSignal) => {
    if (!token) return
    setUrbanLoading(true)
    setUrbanError(null)
    try {
      const res = await runUrbanPublicFlex(token, buildUrbanPayload(), signal)
      if (!signal?.aborted) setUrbanResult(res)
    } catch (err) {
      if (!signal?.aborted) {
        setUrbanError(err instanceof Error ? err.message : 'Failed to run urban flexibility model')
      }
    } finally {
      if (!signal?.aborted) setUrbanLoading(false)
    }
  }, [buildUrbanPayload, token])

  const executorsRef = useRef({
    executeFuel,
    executeSteamAir,
    executeWater,
    executeUrban,
  })

  useEffect(() => {
    executorsRef.current = {
      executeFuel,
      executeSteamAir,
      executeWater,
      executeUrban,
    }
  }, [executeFuel, executeSteamAir, executeWater, executeUrban])

  // Auto-run active tab once per environment selection (StrictMode-safe)
  useEffect(() => {
    if (!token) return
    const runKey = `${selectedEnvId}`
    const autoRanMap = autoRanRef.current
    if (autoRanMap[activeTab] === runKey) return

    const controller = new AbortController()
    let completed = false
    autoRanMap[activeTab] = runKey

    const run = async () => {
      const {
        executeFuel: runFuel,
        executeSteamAir: runSteam,
        executeWater: runWater,
        executeUrban: runUrban,
      } = executorsRef.current
      if (activeTab === 'fuel-switching') await runFuel(controller.signal)
      else if (activeTab === 'steam-air') await runSteam(controller.signal)
      else if (activeTab === 'water-pumping') await runWater(controller.signal)
      else if (activeTab === 'urban-public') await runUrban(controller.signal)
      if (!controller.signal.aborted) {
        completed = true
      }
    }
    void run()

    return () => {
      controller.abort()
      if (!completed && autoRanMap[activeTab] === runKey) {
        autoRanMap[activeTab] = null
      }
    }
  }, [activeTab, selectedEnvId, token])

  // ── Chart Options ─────────────────────────────────────────────────────────

  const fuelDispatchOption: EChartsOption = useMemo(() => {
    const ts = fuelResult?.timeseries
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: theme.softColor } },
      grid: { top: 24, left: 56, right: 24, bottom: 48 },
      xAxis: { type: 'category', data: HOURS_24 },
      yAxis: { type: 'value', name: 'kW_th' },
      series: [
        {
          name: 'HT-HP',
          type: 'bar',
          stack: 'supply',
          data: ts?.hthp_heat_kw_th ?? [],
          itemStyle: { color: theme.node.heatPump },
        },
        {
          name: 'Electric Boiler',
          type: 'bar',
          stack: 'supply',
          data: ts?.electric_boiler_heat_kw_th ?? [],
          itemStyle: { color: theme.status.blue },
        },
        {
          name: 'Clean Fuel',
          type: 'bar',
          stack: 'supply',
          data: ts?.clean_fuel_heat_kw_th ?? [],
          itemStyle: { color: theme.status.emerald },
        },
        {
          name: 'Gas Boiler',
          type: 'bar',
          stack: 'supply',
          data: ts?.gas_heat_kw_th ?? [],
          itemStyle: { color: theme.node.boiler },
        },
        {
          name: 'TES Discharge',
          type: 'bar',
          stack: 'supply',
          data: ts?.tes_discharge_kw_th ?? [],
          itemStyle: { color: theme.status.violet },
        },
        {
          name: 'Heat Demand',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: SAMPLE_HEAT_DEMAND_KW_TH,
          lineStyle: { width: 2.5, color: theme.textColor },
        },
      ],
    }
  }, [fuelResult, theme])

  const fuelCspOption: EChartsOption = useMemo(() => {
    const ts = fuelResult?.timeseries
    const euaNum = parsePositiveNumber(euaPrice, 90, 0)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: theme.softColor } },
      grid: { top: 24, left: 56, right: 24, bottom: 48 },
      xAxis: { type: 'category', data: HOURS_24 },
      yAxis: { type: 'value', name: 'EUR/tCO2' },
      series: [
        {
          name: 'HT-HP Switching Price',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: ts?.csp_hthp_eur_per_tco2 ?? [],
          lineStyle: { width: 2, color: theme.status.emerald },
        },
        {
          name: 'Electric Boiler Switching Price',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: ts?.csp_electric_boiler_eur_per_tco2 ?? [],
          lineStyle: { width: 2, color: theme.status.blue },
        },
        {
          name: 'EUA Carbon Price',
          type: 'line',
          symbol: 'none',
          data: Array(24).fill(euaNum),
          lineStyle: { width: 2, type: 'dashed', color: theme.status.red },
        },
      ],
    }
  }, [euaPrice, fuelResult, theme])

  const steamPowerOption: EChartsOption = useMemo(() => {
    const summary = steamResult?.plant_summary
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: theme.softColor } },
      grid: { top: 24, left: 56, right: 56, bottom: 48 },
      xAxis: { type: 'category', data: HOURS_24 },
      yAxis: [
        { type: 'value', name: 'kW' },
        { type: 'value', name: 'EUR/MWh' },
      ],
      series: [
        {
          name: 'Baseline Electric Load',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: summary?.baseline_electric_power_kw ?? [],
          lineStyle: { width: 2, type: 'dashed', color: theme.axisColor },
        },
        {
          name: 'Flexible Electric Load',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: summary?.flexible_electric_power_kw ?? [],
          lineStyle: { width: 2.5, color: theme.status.blue },
          areaStyle: { color: withAlpha(theme.status.blue, 0.14) },
        },
        {
          name: 'EPEX Price (EUR/MWh)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          symbol: 'none',
          data: SAMPLE_ELEC_PRICES_KWH.map((p) => Number((p * 1000).toFixed(1))),
          lineStyle: { width: 1.5, color: theme.status.violet },
        },
      ],
    }
  }, [steamResult, theme])

  const steamStorageOption: EChartsOption = useMemo(() => {
    const steamEnergy = steamResult?.steam_header?.flexible.accumulator_energy_kwh_th?.slice(1) ?? []
    const airPressure = steamResult?.compressed_air?.flexible.pressure_bar_g?.slice(1) ?? []
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: theme.softColor } },
      grid: { top: 24, left: 56, right: 56, bottom: 48 },
      xAxis: { type: 'category', data: HOURS_24 },
      yAxis: [
        { type: 'value', name: 'Steam kWh_th' },
        { type: 'value', name: 'Air bar_g', min: 5, max: 9 },
      ],
      series: [
        {
          name: 'Ruths Accumulator Energy',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: steamEnergy,
          lineStyle: { width: 2.5, color: theme.status.orange },
          areaStyle: { color: withAlpha(theme.status.orange, 0.16) },
        },
        {
          name: 'Receiver Tank Pressure',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          symbol: 'none',
          data: airPressure,
          lineStyle: { width: 2.5, color: theme.status.cyan },
        },
      ],
    }
  }, [steamResult, theme])

  const waterReservoirOption: EChartsOption = useMemo(() => {
    const baseVol = waterResult?.baseline.timeseries.reservoir_volume_m3?.slice(1) ?? []
    const flexVol = waterResult?.flexible.timeseries.reservoir_volume_m3?.slice(1) ?? []
    const vMin = waterResult?.v_min_effective_m3 ?? parsePositiveNumber(fireReserveM3, 1000, 0)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: theme.softColor } },
      grid: { top: 24, left: 60, right: 24, bottom: 48 },
      xAxis: { type: 'category', data: HOURS_24 },
      yAxis: { type: 'value', name: 'm3' },
      series: [
        {
          name: 'Baseline Reservoir',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: baseVol,
          lineStyle: { width: 2, type: 'dashed', color: theme.axisColor },
        },
        {
          name: 'Flexible Reservoir',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: flexVol,
          lineStyle: { width: 2.5, color: theme.status.blue },
          areaStyle: { color: withAlpha(theme.status.blue, 0.16) },
        },
        {
          name: 'Mandatory Fire Reserve Floor',
          type: 'line',
          symbol: 'none',
          data: Array(24).fill(vMin),
          lineStyle: { width: 2, type: 'dashed', color: theme.status.red },
        },
      ],
    }
  }, [fireReserveM3, theme, waterResult])

  const waterPowerOption: EChartsOption = useMemo(() => {
    const baseImp = waterResult?.baseline.timeseries.grid_import_kw ?? []
    const flexImp = waterResult?.flexible.timeseries.grid_import_kw ?? []
    const chpKw = waterResult?.flexible.timeseries.chp_elec_kw ?? []
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: theme.softColor } },
      grid: { top: 24, left: 56, right: 24, bottom: 48 },
      xAxis: { type: 'category', data: HOURS_24 },
      yAxis: { type: 'value', name: 'kW' },
      series: [
        {
          name: 'Baseline Grid Import',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: baseImp,
          lineStyle: { width: 2, type: 'dashed', color: theme.axisColor },
        },
        {
          name: 'Flexible Grid Import',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: flexImp,
          lineStyle: { width: 2.5, color: theme.status.indigo },
          areaStyle: { color: withAlpha(theme.status.indigo, 0.14) },
        },
        {
          name: 'WWTP Biogas CHP',
          type: 'bar',
          data: chpKw,
          itemStyle: { color: theme.status.emerald },
        },
      ],
    }
  }, [theme, waterResult])

  const urbanFeederOption: EChartsOption = useMemo(() => {
    const s = urbanResult?.series
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: theme.softColor } },
      grid: { top: 24, left: 56, right: 24, bottom: 48 },
      xAxis: { type: 'category', data: HOURS_24 },
      yAxis: { type: 'value', name: 'kW' },
      series: [
        {
          name: 'Uncontrolled Municipal Import',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: s?.feeder_uncontrolled_import_kw ?? [],
          lineStyle: { width: 2, type: 'dashed', color: theme.status.red },
        },
        {
          name: 'Adaptive Baseline Import',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: s?.feeder_baseline_import_kw ?? [],
          lineStyle: { width: 2, type: 'dotted', color: theme.axisColor },
        },
        {
          name: 'Co-Optimized Flexible Import',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: s?.feeder_flexible_import_kw ?? [],
          lineStyle: { width: 2.5, color: theme.status.blue },
          areaStyle: { color: withAlpha(theme.status.blue, 0.16) },
        },
        {
          name: 'Local PV Generation',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: s?.pv_generation_kw ?? [],
          lineStyle: { width: 2, color: theme.node.pv },
        },
      ],
    }
  }, [theme, urbanResult])

  const urbanCabinetOption: EChartsOption = useMemo(() => {
    const s = urbanResult?.series
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: theme.softColor } },
      grid: { top: 24, left: 56, right: 56, bottom: 48 },
      xAxis: { type: 'category', data: HOURS_24 },
      yAxis: [
        { type: 'value', name: 'Ready Packs' },
        { type: 'value', name: 'Lighting kW' },
      ],
      series: [
        {
          name: 'Baseline Ready Packs',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: s?.cabinet_baseline_ready_packs?.slice(1) ?? [],
          lineStyle: { width: 2, type: 'dashed', color: theme.axisColor },
        },
        {
          name: 'Flexible Ready Packs',
          type: 'line',
          smooth: true,
          symbol: 'none',
          data: s?.cabinet_flexible_ready_packs?.slice(1) ?? [],
          lineStyle: { width: 2.5, color: theme.status.emerald },
        },
        {
          name: 'EN 13201 Flexible Lighting',
          type: 'bar',
          yAxisIndex: 1,
          data: s?.lighting_flexible_kw ?? [],
          itemStyle: { color: withAlpha(theme.status.yellow, 0.72) },
        },
      ],
    }
  }, [theme, urbanResult])

  return (
    <DashboardPageShell
      maxWidth="4xl"
      header={
        <PageHeader
          eyebrow="Industrial & Municipal Flexibility Studio"
          title="Process Decarbonization & Public Infrastructure"
          description="Co-optimize EU ETS/CBAM fuel switching, Ruths steam and compressed-air storage, municipal water pumping with WWTP biogas CHP, and EN 13201 adaptive street lighting with battery-swap cabinets."
          icon={<MonitoringWorkbenchIcon className="size-4" aria-hidden="true" />}
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <div className="w-60">
                <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                  <SelectTrigger aria-label="Hydrate from environment">
                    <SelectValue placeholder="Standalone sample preset" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="none">Standalone sample preset</SelectItem>
                    {environments.map((env) => (
                      <SelectItem key={env.id} value={String(env.id)}>
                        {env.name} ({env.country})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
          }
        />
      }
    >
      <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as TabId)}>
        <TabsList>
          <TabsTrigger value="fuel-switching">EU ETS / CBAM Fuel Switching</TabsTrigger>
          <TabsTrigger value="steam-air">Steam &amp; Compressed Air</TabsTrigger>
          <TabsTrigger value="water-pumping">Water &amp; WWTP Pumping</TabsTrigger>
          <TabsTrigger value="urban-public">Urban Lighting &amp; Swap Cabinets</TabsTrigger>
        </TabsList>

        {/* ── TAB 1: EU ETS / CBAM FUEL SWITCHING ─────────────────────────── */}
        <TabsContent value="fuel-switching" className="mt-5 flex flex-col gap-5">
          <ProvenanceBanner
            hydrated={fuelResult?.hydrated_from_environment}
            presetLabel="Dutch food/chemical process heat (24h, kW_th / EUR/kWh) under EU ETS Phase 4 & CBAM"
          />

          <Card rounded="xl">
            <CardHeader
              action={
                <Button
                  type="button"
                  size="sm"
                  onClick={() => void executeFuel()}
                  disabled={fuelLoading || !token}
                >
                  {fuelLoading ? 'Solving…' : 'Run Fuel Switching'}
                </Button>
              }
            >
              <CardTitle>Process-Heat &amp; Carbon Pricing Controls</CardTitle>
              <CardDescription>
                Adjust EUA carbon price, EU CBAM compliance year, natural gas tariff, HT-HP capacity, and industrial TES buffer.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-6">
              <Field>
                <FieldLabel htmlFor="fuel-eua">EUA Price (EUR/tCO2)</FieldLabel>
                <Input
                  id="fuel-eua"
                  type="number"
                  min={0}
                  step={5}
                  value={euaPrice}
                  onChange={(e) => setEuaPrice(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="fuel-year">CBAM Year</FieldLabel>
                <Input
                  id="fuel-year"
                  type="number"
                  min={2026}
                  max={2034}
                  step={1}
                  value={cbamYear}
                  onChange={(e) => setCbamYear(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="fuel-gas">Gas Price (EUR/kWh)</FieldLabel>
                <Input
                  id="fuel-gas"
                  type="number"
                  min={0}
                  step={0.005}
                  value={gasPriceKwh}
                  onChange={(e) => setGasPriceKwh(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="fuel-hthp">HT-HP Cap (kW_th)</FieldLabel>
                <Input
                  id="fuel-hthp"
                  type="number"
                  min={0}
                  step={100}
                  value={hthpMaxKw}
                  onChange={(e) => setHthpMaxKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="fuel-tes">TES Buffer (kWh_th)</FieldLabel>
                <Input
                  id="fuel-tes"
                  type="number"
                  min={0}
                  step={500}
                  value={tesCapKwh}
                  onChange={(e) => setTesCapKwh(e.target.value)}
                />
              </Field>
              <div className="flex items-end pb-1">
                <Switch
                  label="Price Scope 2"
                  checked={includeScope2}
                  onCheckedChange={setIncludeScope2}
                />
              </div>
            </CardContent>
          </Card>

          {fuelError && (
            <Alert variant="danger" title="Fuel-switching simulation failed" description={fuelError} />
          )}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Total Cost Savings"
                  value={fmtNum(fuelResult?.comparison.total_cost_savings_eur, 0)}
                  unit="EUR"
                  sublabel={
                    fuelResult?.comparison.total_cost_savings_pct != null
                      ? `${fmtPct(fuelResult.comparison.total_cost_savings_pct)} vs gas baseline`
                      : 'vs gas boiler baseline'
                  }
                  tone="success"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Avoided Scope 1+2 CO2"
                  value={fmtNum(fuelResult?.comparison.avoided_scope12_tco2, 2)}
                  unit="tCO2"
                  sublabel={`Scope 1 avoided: ${fmtNum(fuelResult?.comparison.avoided_scope1_tco2, 2)} t`}
                  tone="brand"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Electrification Share"
                  value={fmtPct((fuelResult?.hybrid.electrification_share ?? 0) * 100, 1)}
                  sublabel={`CBAM phase-in: ${fmtPct((fuelResult?.metadata.cbam_phase_in_factor ?? 0) * 100, 1)}`}
                  tone="blue"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Physics & Dominance"
                  value={
                    fuelResult
                      ? fuelResult.comparison.dominance_satisfied && fuelResult.conservation.all_balanced
                        ? 'Verified'
                        : 'Check'
                      : '—'
                  }
                  sublabel={
                    fuelResult
                      ? `Carbon savings: ${fmtNum(fuelResult.comparison.carbon_cost_savings_eur, 0)} EUR`
                      : 'Awaiting run'
                  }
                  tone={fuelResult?.conservation.all_balanced ? 'success' : 'default'}
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <ChartCard
              title="Hybrid Process-Heat Dispatch Stack"
              description="Hourly supply mix (HT-HP, electric boiler, clean fuel, gas boiler, TES) meeting process heat demand."
              height={320}
              loading={fuelLoading}
              empty={!fuelLoading && !fuelResult}
            >
              <EChartsBase option={fuelDispatchOption} height={320} />
            </ChartCard>

            <ChartCard
              title="Hourly Carbon Switching Prices vs EUA"
              description="Break-even carbon price (EUR/tCO2) for HT-HP and electric boiler relative to natural gas."
              height={320}
              loading={fuelLoading}
              empty={!fuelLoading && !fuelResult}
            >
              <EChartsBase option={fuelCspOption} height={320} />
            </ChartCard>
          </div>

          {fuelResult && fuelResult.comparison.macc_curve.length > 0 && (
            <Card rounded="xl">
              <CardHeader>
                <CardTitle>Marginal Abatement Cost Curve (MACC)</CardTitle>
                <CardDescription>
                  Dispatched decarbonization levers ranked by ex-carbon marginal abatement cost.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Technology</TableHead>
                      <TableHead className="text-right">Heat Dispatched (kWh_th)</TableHead>
                      <TableHead className="text-right">Abatement (tCO2)</TableHead>
                      <TableHead className="text-right">MAC ex-Carbon (EUR/tCO2)</TableHead>
                      <TableHead className="text-right">Cumulative Abatement (tCO2)</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {fuelResult.comparison.macc_curve.map((row) => (
                      <TableRow key={row.technology}>
                        <TableCell className="font-medium">{row.technology}</TableCell>
                        <TableCell className="text-right">{fmtNum(row.dispatched_heat_kwh_th, 0)}</TableCell>
                        <TableCell className="text-right">{fmtNum(row.abatement_tco2, 3)}</TableCell>
                        <TableCell className="text-right">{fmtNum(row.mac_ex_carbon_eur_per_tco2, 1)}</TableCell>
                        <TableCell className="text-right">{fmtNum(row.cumulative_abatement_tco2, 3)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}
        </TabsContent>

        {/* ── TAB 2: STEAM & COMPRESSED AIR FLEX ──────────────────────────── */}
        <TabsContent value="steam-air" className="mt-5 flex flex-col gap-5">
          <ProvenanceBanner
            hydrated={steamResult?.hydrated_from_environment}
            presetLabel="Coupled VSD air receiver (6–8 bar_g) & 15 bar Ruths steam accumulator (EPEX EUR/MWh + kW)"
          />

          <Card rounded="xl">
            <CardHeader
              action={
                <Button
                  type="button"
                  size="sm"
                  onClick={() => void executeSteamAir()}
                  disabled={steamLoading || !token}
                >
                  {steamLoading ? 'Solving…' : 'Run Steam & Air Flex'}
                </Button>
              }
            >
              <CardTitle>Ruths Steam &amp; Compressed-Air Controls</CardTitle>
              <CardDescription>
                Uses exact IAPWS-95/97 saturated-steam flashing and isothermal ideal-gas receiver inventory (prices in EUR/MWh).
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-6">
              <Field>
                <FieldLabel>Plant Mode</FieldLabel>
                <Select
                  value={steamAirMode}
                  onValueChange={(v) => setSteamAirMode(v as typeof steamAirMode)}
                >
                  <SelectTrigger aria-label="Plant mode">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="coupled">Coupled Plant</SelectItem>
                    <SelectItem value="steam_header_only">Steam Header Only</SelectItem>
                    <SelectItem value="compressed_air_only">Compressed Air Only</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel htmlFor="sa-gas">Gas (EUR/MWh)</FieldLabel>
                <Input
                  id="sa-gas"
                  type="number"
                  min={0}
                  step={5}
                  value={gasPriceMwh}
                  onChange={(e) => setGasPriceMwh(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="sa-ets">ETS (EUR/tCO2)</FieldLabel>
                <Input
                  id="sa-ets"
                  type="number"
                  min={0}
                  step={5}
                  value={steamEtsPrice}
                  onChange={(e) => setSteamEtsPrice(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="sa-acc">Ruths Vessel (m3)</FieldLabel>
                <Input
                  id="sa-acc"
                  type="number"
                  min={0}
                  step={5}
                  value={accVolumeM3}
                  onChange={(e) => setAccVolumeM3(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="sa-tank">Air Receiver (m3)</FieldLabel>
                <Input
                  id="sa-tank"
                  type="number"
                  min={1}
                  step={5}
                  value={airTankM3}
                  onChange={(e) => setAirTankM3(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel>Compressor Type</FieldLabel>
                <Select
                  value={compressorType}
                  onValueChange={(v) => setCompressorType(v as 'vsd' | 'load_unload')}
                >
                  <SelectTrigger aria-label="Compressor type">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="vsd">VSD</SelectItem>
                    <SelectItem value="load_unload">Load / Unload</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
            </CardContent>
          </Card>

          {steamError && (
            <Alert variant="danger" title="Steam & air simulation failed" description={steamError} />
          )}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Plant Cost Savings"
                  value={fmtNum(steamResult?.plant_summary.cost_savings_eur, 0)}
                  unit="EUR"
                  sublabel={fmtPct(steamResult?.plant_summary.cost_savings_pct)}
                  tone="success"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Peak Electric Delta"
                  value={fmtNum(steamResult?.plant_summary.peak_electric_kw_shaved, 1)}
                  unit="kW"
                  sublabel={`Flex peak: ${fmtNum(steamResult?.plant_summary.flexible_peak_electric_kw, 0)} kW`}
                  tone="blue"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="CO2 Avoided"
                  value={fmtNum(steamResult?.plant_summary.co2_avoided_tonnes, 2)}
                  unit="tCO2"
                  sublabel={`Mode: ${steamResult?.mode ?? '—'}`}
                  tone="brand"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Ruths Capacity"
                  value={fmtNum(steamResult?.steam_header?.accumulator.capacity_kwh_th, 0)}
                  unit="kWh_th"
                  sublabel={
                    steamResult?.steam_header
                      ? `${fmtNum(steamResult.steam_header.accumulator.t_sat_min_c, 0)}–${fmtNum(steamResult.steam_header.accumulator.t_sat_max_c, 0)} °C`
                      : 'Compressed air only'
                  }
                  tone="warning"
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <ChartCard
              title="Plant Electric Power vs EPEX Price"
              description="Combined electrical demand of VSD compressor and electric steam boiler against hourly EPEX prices."
              height={320}
              loading={steamLoading}
              empty={!steamLoading && !steamResult}
            >
              <EChartsBase option={steamPowerOption} height={320} />
            </ChartCard>

            <ChartCard
              title="Ruths Steam Energy & Receiver Tank Pressure"
              description="Sliding-pressure steam accumulator energy inventory (kWh_th) and compressed-air pressure band (bar_g)."
              height={320}
              loading={steamLoading}
              empty={!steamLoading && !steamResult}
            >
              <EChartsBase option={steamStorageOption} height={320} />
            </ChartCard>
          </div>
        </TabsContent>

        {/* ── TAB 3: WATER & WWTP PUMPING ─────────────────────────────────── */}
        <TabsContent value="water-pumping" className="mt-5 flex flex-col gap-5">
          <ProvenanceBanner
            hydrated={waterResult?.hydrated_from_environment}
            presetLabel="Municipal elevated water tower (3,500 m3) + variable-speed Darcy-Weisbach pump + WWTP biogas CHP (step_hours=1h)"
          />

          <Card rounded="xl">
            <CardHeader
              action={
                <Button
                  type="button"
                  size="sm"
                  onClick={() => void executeWater()}
                  disabled={waterLoading || !token}
                >
                  {waterLoading ? 'Solving…' : 'Run Water & WWTP Flex'}
                </Button>
              }
            >
              <CardTitle>Hydraulics, Fire Reserve &amp; Biogas CHP Controls</CardTitle>
              <CardDescription>
                Enforces mandatory fire-fighting water reserve while shifting variable-speed pumping and biogas CHP dispatch.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Field>
                <FieldLabel htmlFor="wp-fire">Fire Reserve (m3)</FieldLabel>
                <Input
                  id="wp-fire"
                  type="number"
                  min={0}
                  max={2400}
                  step={100}
                  value={fireReserveM3}
                  onChange={(e) => setFireReserveM3(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="wp-dc">Demand Charge (EUR/kW)</FieldLabel>
                <Input
                  id="wp-dc"
                  type="number"
                  min={0}
                  step={1}
                  value={waterDemandCharge}
                  onChange={(e) => setWaterDemandCharge(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="wp-qmax">Pump Q_max (m3/h)</FieldLabel>
                <Input
                  id="wp-qmax"
                  type="number"
                  min={320}
                  step={20}
                  value={pumpMaxFlow}
                  onChange={(e) => setPumpMaxFlow(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="wp-chp">Biogas CHP Max (kW)</FieldLabel>
                <Input
                  id="wp-chp"
                  type="number"
                  min={0}
                  step={5}
                  value={chpMaxKw}
                  disabled={!biogasEnabled}
                  onChange={(e) => setChpMaxKw(e.target.value)}
                />
              </Field>
              <div className="flex items-end pb-1">
                <Switch
                  label="WWTP Biogas CHP"
                  checked={biogasEnabled}
                  onCheckedChange={setBiogasEnabled}
                />
              </div>
            </CardContent>
          </Card>

          {waterError && (
            <Alert variant="danger" title="Water pumping simulation failed" description={waterError} />
          )}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Total Cost Savings"
                  value={fmtNum(waterResult?.kpis.cost_savings_eur, 1)}
                  unit="EUR"
                  sublabel={fmtPct(waterResult?.kpis.cost_savings_pct)}
                  tone="success"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Peak Demand Shaved"
                  value={fmtNum(waterResult?.kpis.peak_demand_reduction_kw, 1)}
                  unit="kW"
                  sublabel={`Flex peak: ${fmtNum(waterResult?.kpis.flexible_peak_import_kw, 1)} kW`}
                  tone="blue"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="CO2 Reduction"
                  value={fmtNum(waterResult?.kpis.co2_reduction_kg, 1)}
                  unit="kgCO2"
                  sublabel={`Flaring cut: ${fmtNum(waterResult?.kpis.flared_biogas_reduction_nm3, 1)} Nm3`}
                  tone="brand"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Fire Reserve & Dominance"
                  value={
                    waterResult
                      ? waterResult.kpis.fire_reserve_respected && waterResult.kpis.cost_dominant
                        ? 'Respected'
                        : 'Check'
                      : '—'
                  }
                  sublabel={`Min observed: ${fmtNum(waterResult?.flexible.summary.reservoir_min_observed_m3, 0)} m3`}
                  tone={waterResult?.kpis.fire_reserve_respected ? 'success' : 'default'}
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <ChartCard
              title="Elevated Reservoir Trajectory vs Fire Reserve"
              description="Hourly water storage inventory staying strictly above the mandatory fire-fighting floor."
              height={320}
              loading={waterLoading}
              empty={!waterLoading && !waterResult}
            >
              <EChartsBase option={waterReservoirOption} height={320} />
            </ChartCard>

            <ChartCard
              title="Grid Import & WWTP Biogas CHP Dispatch"
              description="Baseline vs flexible grid import alongside on-site anaerobic-digester biogas CHP generation."
              height={320}
              loading={waterLoading}
              empty={!waterLoading && !waterResult}
            >
              <EChartsBase option={waterPowerOption} height={320} />
            </ChartCard>
          </div>
        </TabsContent>

        {/* ── TAB 4: URBAN LIGHTING & BATTERY-SWAP CABINETS ───────────────── */}
        <TabsContent value="urban-public" className="mt-5 flex flex-col gap-5">
          <ProvenanceBanner
            hydrated={urbanResult?.hydrated_from_environment}
            presetLabel="Eindhoven EN 13201 M3/M5 adaptive street lighting (90 W LEDs) + 24-bay e-moped swap cabinet on shared PV feeder"
          />

          <Card rounded="xl">
            <CardHeader
              action={
                <Button
                  type="button"
                  size="sm"
                  onClick={() => void executeUrban()}
                  disabled={urbanLoading || !token}
                >
                  {urbanLoading ? 'Solving…' : 'Run Urban Public Flex'}
                </Button>
              }
            >
              <CardTitle>EN 13201 Lighting &amp; Swap-Cabinet Controls</CardTitle>
              <CardDescription>
                Co-optimizes twilight-gated LED dimming within EN 13201 safety classes and battery-swap cabinet charging under a shared feeder cap.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Field>
                <FieldLabel htmlFor="up-lum">LED Luminaires (90 W)</FieldLabel>
                <Input
                  id="up-lum"
                  type="number"
                  min={0}
                  step={50}
                  value={numLuminaires}
                  onChange={(e) => setNumLuminaires(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel>EN 13201 Nominal Class</FieldLabel>
                <Select value={nominalClass} onValueChange={setNominalClass}>
                  <SelectTrigger aria-label="EN 13201 class">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="M2">M2 (1.50 cd/m2)</SelectItem>
                    <SelectItem value="M3">M3 (1.00 cd/m2)</SelectItem>
                    <SelectItem value="M4">M4 (0.75 cd/m2)</SelectItem>
                    <SelectItem value="P2">P2 (10.0 lx)</SelectItem>
                    <SelectItem value="P3">P3 (7.5 lx)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel htmlFor="up-bays">Swap Cabinet Bays</FieldLabel>
                <Input
                  id="up-bays"
                  type="number"
                  min={4}
                  step={4}
                  value={swapBays}
                  onChange={(e) => setSwapBays(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="up-cap">Feeder Import Cap (kW)</FieldLabel>
                <Input
                  id="up-cap"
                  type="number"
                  min={10}
                  step={5}
                  value={feederCapKw}
                  onChange={(e) => setFeederCapKw(e.target.value)}
                />
              </Field>
              <div className="flex items-end pb-1">
                <Switch
                  label="Lighting DR Dimming"
                  checked={lightingDrEnabled}
                  onCheckedChange={setLightingDrEnabled}
                />
              </div>
            </CardContent>
          </Card>

          {urbanError && (
            <Alert variant="danger" title="Urban flexibility simulation failed" description={urbanError} />
          )}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Total Municipal Savings"
                  value={fmtNum(urbanResult?.kpis.total_municipal_cost_savings_eur, 2)}
                  unit="EUR"
                  sublabel={`Flex vs adaptive: ${fmtNum(urbanResult?.kpis.cost_savings_eur, 2)} EUR`}
                  tone="success"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Municipal Peak Shaving"
                  value={fmtNum(urbanResult?.kpis.total_municipal_peak_shaving_kw, 1)}
                  unit="kW"
                  sublabel={`Flex peak: ${fmtNum(urbanResult?.kpis.flexible_peak_import_kw, 1)} kW`}
                  tone="blue"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="Swap SLA Fulfillment"
                  value={fmtPct((urbanResult?.kpis.flexible_sla_fulfillment_rate ?? 0) * 100, 1)}
                  sublabel={`PV self-consumption: ${fmtPct((urbanResult?.kpis.pv_self_consumption_rate ?? 0) * 100, 1)}`}
                  tone="brand"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="p-4">
                <CardStat
                  label="EN 13201 & Feeder Cap"
                  value={
                    urbanResult
                      ? `${fmtPct(urbanResult.kpis.en13201_safety_compliance_rate * 100, 0)} / ${fmtPct(urbanResult.kpis.feeder_import_cap_compliance_rate * 100, 0)}`
                      : '—'
                  }
                  sublabel={`CO2 saved: ${fmtNum(urbanResult?.kpis.total_municipal_co2_savings_kg, 1)} kg`}
                  tone={urbanResult?.kpis.en13201_safety_compliance_rate === 1 ? 'success' : 'default'}
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <ChartCard
              title="Shared Municipal Feeder Envelope"
              description="Uncontrolled dusk-to-dawn baseline vs adaptive baseline vs co-optimized flexible feeder import and local PV."
              height={320}
              loading={urbanLoading}
              empty={!urbanLoading && !urbanResult}
            >
              <EChartsBase option={urbanFeederOption} height={320} />
            </ChartCard>

            <ChartCard
              title="Swap Cabinet Inventory & Adaptive Street Lighting"
              description="Ready-pack battery inventory trajectory alongside twilight-gated EN 13201 street-lighting power."
              height={320}
              loading={urbanLoading}
              empty={!urbanLoading && !urbanResult}
            >
              <EChartsBase option={urbanCabinetOption} height={320} />
            </ChartCard>
          </div>
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
