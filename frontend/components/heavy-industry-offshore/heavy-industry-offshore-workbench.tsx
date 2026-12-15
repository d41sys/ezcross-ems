'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { EChartsBase } from '@/components/charts/echarts-base'
import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  Badge,
  BoltWorkbenchIcon,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardStat,
  CardTitle,
  CheckWorkbenchIcon,
  Field,
  FieldLabel,
  FlameWorkbenchIcon,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Separator,
  Spinner,
  SunWorkbenchIcon,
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
  TransformerWorkbenchIcon,
} from '@/components/ui'
import { useChartTheme, withAlpha } from '@/hooks/use-chart-theme'
import { getEnvironments, type Environment } from '@/lib/api/environments'
import {
  evaluateOffshoreHybridPark,
  evaluateSmelterEafInterruptible,
  optimizeKilnTmpPortfolio,
  type HydrationProvenance,
  type KilnTmpPortfolioRequest,
  type KilnTmpPortfolioResponse,
  type OffshoreHybridParkRequest,
  type OffshoreHybridParkResponse,
  type SmelterEafInterruptibleRequest,
  type SmelterEafInterruptibleResponse,
} from '@/lib/api/heavy-industry-offshore'

type StudioTab = 'kiln-tmp' | 'smelter-eaf' | 'offshore-hybrid'

const HOURS_24 = Array.from({ length: 24 }, (_, h) => `${String(h).padStart(2, '0')}:00`)
const HOURS_25 = Array.from({ length: 25 }, (_, h) => `${String(h).padStart(2, '0')}:00`)

const KILN_TMP_ELEC_24 = [
  38, 32, 26, 22, 24, 34, 62, 96, 118, 108, 86, 68, 58, 52, 64, 88, 125, 148, 142, 118, 92, 74, 56, 44,
]

const SMELTER_EAF_PRICES_24 = [
  -12, -8, 14, 22, 30, 48, 82, 115, 134, 118, 92, 74, 58, 52, 68, 96, 138, 165, 152, 124, 94, 72, 46, 28,
]

const SMELTER_EAF_EVENT_MASK_24 = [
  false, false, false, false, false, false, false, false, false, false, false, false,
  false, false, false, false, true, true, true, false, false, false, false, false,
]

const OFFSHORE_WIND_24 = [
  13.2, 13.8, 14.1, 13.5, 12.6, 11.8, 10.5, 9.2, 8.4, 7.8, 8.6, 10.2,
  11.8, 12.9, 13.6, 14.2, 13.4, 11.6, 10.4, 9.8, 11.0, 12.2, 13.0, 13.5,
]

const OFFSHORE_IRR_24 = [
  0, 0, 0, 0, 0, 45, 180, 360, 540, 690, 780, 820,
  790, 710, 580, 410, 220, 75, 10, 0, 0, 0, 0, 0,
]

const OFFSHORE_SPOT_24 = [
  -15, -10, 12, 18, 28, 45, 76, 108, 122, 95, 68, 52,
  46, 48, 62, 92, 128, 154, 142, 116, 88, 64, 38, 18,
]

function formatEur(value: number): string {
  return new Intl.NumberFormat('en-IE', {
    maximumFractionDigits: Math.abs(value) >= 1000 ? 0 : 2,
  }).format(value)
}

function formatNum(value: number, digits = 1): string {
  return new Intl.NumberFormat('en-IE', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value)
}

function parseFinite(raw: string, fallback: number): number {
  const n = Number(raw)
  return Number.isFinite(n) ? n : fallback
}

function ProvenanceBanner({ provenance }: { provenance: HydrationProvenance | null }) {
  if (!provenance) return null
  const appliedEntries = Object.entries(provenance.applied_fields)

  return (
    <Alert
      variant="info"
      title={`Hydrated from environment "${provenance.environment_name}" (${provenance.country})`}
      description={
        <div className="mt-1 flex flex-col gap-1.5 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="outline" size="xs">
              kW → MW factor: {provenance.kw_to_mw_factor}
            </Badge>
            {appliedEntries.map(([key, val]) => (
              <Badge key={key} variant="brand" size="xs">
                {key}: {String(val)}
              </Badge>
            ))}
          </div>
          {provenance.notes.length > 0 && (
            <ul className="list-disc pl-4 text-(--text-soft)">
              {provenance.notes.map((note, idx) => (
                <li key={idx}>{note}</li>
              ))}
            </ul>
          )}
        </div>
      }
    />
  )
}

export function HeavyIndustryOffshoreWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''
  const theme = useChartTheme()

  const [activeTab, setActiveTab] = useState<StudioTab>('kiln-tmp')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')

  // Tab 1 controls & state (TMP Pulp & Drying Kiln)
  const [kilnGasPrice, setKilnGasPrice] = useState('42')
  const [kilnFeederCapMw, setKilnFeederCapMw] = useState('46')
  const [kilnElectricCop, setKilnElectricCop] = useState('2.6')
  const [tmpChestMaxAdt, setTmpChestMaxAdt] = useState('340')
  const [kilnBaselineFuel, setKilnBaselineFuel] = useState<'gas_first' | 'electric_first'>('gas_first')
  const [kilnResult, setKilnResult] = useState<KilnTmpPortfolioResponse | null>(null)
  const [kilnLoading, setKilnLoading] = useState(false)
  const [kilnError, setKilnError] = useState<string | null>(null)

  // Tab 2 controls & state (Smelter & EAF Interruptible DR)
  const [potlineNominalMw, setPotlineNominalMw] = useState('285')
  const [thermalMarginC, setThermalMarginC] = useState('3')
  const [fcrPrice, setFcrPrice] = useState('14')
  const [eafTargetHeats, setEafTargetHeats] = useState('6')
  const [eafPeakCharge, setEafPeakCharge] = useState('180')
  const [smelterResult, setSmelterResult] = useState<SmelterEafInterruptibleResponse | null>(null)
  const [smelterLoading, setSmelterLoading] = useState(false)
  const [smelterError, setSmelterError] = useState<string | null>(null)

  // Tab 3 controls & state (Offshore Hybrid Wind-FPV-BESS-H2)
  const [cableTech, setCableTech] = useState<'hvac' | 'hvdc_vsc'>('hvac')
  const [windRatedMw, setWindRatedMw] = useState('320')
  const [fpvDcMw, setFpvDcMw] = useState('75')
  const [elMaxMw, setElMaxMw] = useState('110')
  const [elSecKwhKg, setElSecKwhKg] = useState('51')
  const [h2Price, setH2Price] = useState('4.4')
  const [bessCapMwh, setBessCapMwh] = useState('160')
  const [offshoreResult, setOffshoreResult] = useState<OffshoreHybridParkResponse | null>(null)
  const [offshoreLoading, setOffshoreLoading] = useState(false)
  const [offshoreError, setOffshoreError] = useState<string | null>(null)

  const envIdNum = selectedEnvId !== 'none' ? Number(selectedEnvId) : undefined

  // Load user's environments for optional DB hydration
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((list) => {
        if (!cancelled) setEnvironments(list)
      })
      .catch(() => {
        // Non-blocking: presets remain runnable without DB hydration
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const buildKilnTmpPayload = useCallback((): KilnTmpPortfolioRequest => {
    const chestMax = Math.max(180, parseFinite(tmpChestMaxAdt, 340))
    const payload: KilnTmpPortfolioRequest = {
      electricity_prices_eur_per_mwh: KILN_TMP_ELEC_24,
      gas_prices_eur_per_mwh: Math.max(1, parseFinite(kilnGasPrice, 42)),
      dt_h: 1.0,
      feeder_cap_mw: Math.max(20, parseFinite(kilnFeederCapMw, 46)),
      tmp: {
        pulp_draw_adt_per_h: 11.0,
        specific_energy_mwh_per_adt: 2.1,
        min_refiner_load_mw: 12.0,
        max_refiner_load_mw: 38.0,
        standby_power_mw: 3.0,
        chest_min_adt: 40.0,
        chest_max_adt: chestMax,
        chest_initial_adt: Math.min(160.0, chestMax - 10.0),
        chest_terminal_min_adt: Math.min(155.0, chestMax - 15.0),
        chest_terminal_max_adt: Math.min(220.0, chestMax),
        steam_recovery_mwh_th_per_mwh_e: 0.62,
        steam_value_eur_per_mwh_th: 32.0,
      },
      kiln: {
        dry_mass_tonnes: 140.0,
        initial_moisture: 0.36,
        critical_moisture: 0.18,
        equilibrium_moisture: 0.02,
        target_final_moisture: 0.055,
        electric_max_thermal_mw: 14.0,
        electric_cop: Math.max(0.5, parseFinite(kilnElectricCop, 2.6)),
        gas_max_thermal_mw: 16.0,
        gas_efficiency: 0.88,
        max_product_temp_c: 160.0,
        thermal_resistance_c_per_mw: 5.0,
        baseline_fuel_mode: kilnBaselineFuel,
      },
    }
    if (envIdNum !== undefined) payload.environment_id = envIdNum
    return payload
  }, [envIdNum, kilnBaselineFuel, kilnElectricCop, kilnFeederCapMw, kilnGasPrice, tmpChestMaxAdt])

  const buildSmelterEafPayload = useCallback((): SmelterEafInterruptibleRequest => {
    const pNom = Math.max(80, parseFinite(potlineNominalMw, 285))
    const margin = Math.max(0, Math.min(15, parseFinite(thermalMarginC, 3)))
    const heats = Math.max(1, Math.min(8, Math.round(parseFinite(eafTargetHeats, 6))))
    const payload: SmelterEafInterruptibleRequest = {
      smelter: {
        potline: {
          n_pots: 200,
          nominal_power_mw: pNom,
          min_power_mw: Math.round(pNom * 0.79 * 10) / 10,
          max_power_mw: Math.round(pNom * 1.12 * 10) / 10,
          t_freeze_c: 940.0,
          t_max_c: 980.0,
          thermal_capacitance_mwh_per_c: 14.0,
          heat_loss_ua_mw_per_c: 0.156,
          ramp_rate_mw_per_min: 120.0,
        },
        electricity_prices_eur_per_mwh: SMELTER_EAF_PRICES_24,
        dt_hours: 1.0,
        initial_bath_temp_c: 960.0,
        thermal_reserve_margin_c: margin,
        terminal_bath_temp_min_c: Math.max(940 + margin, 958.0),
        terminal_bath_temp_max_c: Math.min(980 - margin, 966.0),
        production_opportunity_cost_eur_per_mwh: 12.0,
        overcurrent_wear_cost_eur_per_mwh: 8.0,
        fcr_capacity_price_eur_per_mw_h: Math.max(0, parseFinite(fcrPrice, 14)),
        mfrr_up_capacity_price_eur_per_mw_h: 8.0,
        mfrr_down_capacity_price_eur_per_mw_h: 5.0,
      },
      eaf: {
        electricity_prices_eur_per_mwh: SMELTER_EAF_PRICES_24,
        dt_hours: 1.0,
        tonnes_per_heat: 110.0,
        target_heats: heats,
        heat_modes: [
          { name: 'fast_melt', power_profile_mw: [72.0, 92.0], overhead_eur: 0.0 },
          { name: 'eco_melt', power_profile_mw: [54.0, 58.0, 52.0], overhead_eur: 350.0 },
        ],
        min_turnaround_steps: 1,
        idle_power_mw: 2.5,
        base_site_load_mw: 8.0,
        transformer_cap_mw: 110.0,
        peak_demand_charge_eur_per_mw: Math.max(0, parseFinite(eafPeakCharge, 180)),
        interruptible_event_mask: SMELTER_EAF_EVENT_MASK_24,
        event_power_cap_mw: 3.0,
        event_payment_eur_per_mwh: 95.0,
        interruptible_reserve_price_eur_per_mw_h: 6.5,
      },
    }
    if (envIdNum !== undefined) payload.environment_id = envIdNum
    return payload
  }, [eafPeakCharge, eafTargetHeats, envIdNum, fcrPrice, potlineNominalMw, thermalMarginC])

  const buildOffshorePayload = useCallback((): OffshoreHybridParkRequest => {
    const cap = Math.max(0, parseFinite(bessCapMwh, 160))
    const fpv = Math.max(0, parseFinite(fpvDcMw, 75))
    const secNom = Math.max(33.33, parseFinite(elSecKwhKg, 51))
    const h2 = Math.max(0.5, parseFinite(h2Price, 4.4))
    const payload: OffshoreHybridParkRequest = {
      generation: {
        wind_speed_m_s: OFFSHORE_WIND_24,
        wind_rated_mw: Math.max(10, parseFinite(windRatedMw, 320)),
        fpv_dc_capacity_mw: fpv,
        fpv_ac_capacity_mw: Math.round(fpv * 0.93 * 10) / 10,
        irradiance_w_m2: OFFSHORE_IRR_24,
        ambient_temp_c: 14.0,
        sea_surface_temp_c: 11.0,
        significant_wave_height_m: 1.2,
      },
      cable:
        cableTech === 'hvac'
          ? {
              technology: 'hvac',
              voltage_kv: 220.0,
              cable_length_km: 65.0,
              n_circuits: 1,
              rated_current_a: 720.0,
              resistance_ohm_per_km: 0.032,
              capacitance_uf_per_km: 0.18,
              reactive_compensation_fraction: 0.5,
              export_pwl_segments: 8,
            }
          : {
              technology: 'hvdc_vsc',
              dc_voltage_kv: 320.0,
              cable_length_km: 110.0,
              n_circuits: 1,
              rated_current_a: 850.0,
              resistance_ohm_per_km: 0.015,
              n_converter_stations: 2,
              converter_rated_mw: 270.0,
              export_pwl_segments: 8,
            },
      spot_price_eur_per_mwh: OFFSHORE_SPOT_24,
      dt_hours: 1.0,
      electrolyser: {
        location: 'offshore',
        max_power_mw: Math.max(0, parseFinite(elMaxMw, 110)),
        nominal_load_fraction: 0.85,
        sec_nominal_kwh_per_kg: secNom,
        sec_overload_kwh_per_kg: Math.max(secNom + 4.0, 56.0),
        h2_price_eur_per_kg: h2,
        var_om_eur_per_kg: 0.22,
      },
      bess: {
        capacity_mwh: cap,
        min_soc_mwh: cap * 0.1,
        max_soc_mwh: cap * 0.95,
        initial_soc_mwh: cap * 0.4,
        terminal_min_soc_mwh: cap * 0.3,
        terminal_max_soc_mwh: cap * 0.95,
        max_charge_mw: Math.min(cap, 60.0),
        max_discharge_mw: Math.min(cap, 60.0),
        charge_efficiency: 0.94,
        discharge_efficiency: 0.94,
        charge_degradation_eur_per_mwh: 1.5,
        discharge_degradation_eur_per_mwh: 1.5,
      },
      h2_buffer: {
        capacity_kg: 18000.0,
        min_inventory_kg: 1500.0,
        max_inventory_kg: 17500.0,
        initial_inventory_kg: 4000.0,
        max_injection_kg_per_h: 2500.0,
        max_withdrawal_kg_per_h: 2500.0,
        h2_offtake_price_eur_per_kg: [
          ...Array(12).fill(Math.max(0.5, h2 - 0.2)),
          ...Array(8).fill(h2 + 0.5),
          ...Array(4).fill(h2),
        ],
      },
      economics: {
        discount_rate: 0.07,
        project_lifetime_years: 25,
        fpv_capex_eur: 55_000_000,
        bess_capex_eur: 48_000_000,
        electrolyser_capex_eur: 115_000_000,
        h2_buffer_capex_eur: 9_000_000,
        electrolyser_fixed_om_eur_per_yr: 2_400_000,
        bess_fixed_om_eur_per_yr: 750_000,
        fpv_fixed_om_eur_per_yr: 950_000,
      },
    }
    if (envIdNum !== undefined) payload.environment_id = envIdNum
    return payload
  }, [bessCapMwh, cableTech, elMaxMw, elSecKwhKg, envIdNum, fpvDcMw, h2Price, windRatedMw])

  const runKilnTmp = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setKilnLoading(true)
      setKilnError(null)
      try {
        const res = await optimizeKilnTmpPortfolio(buildKilnTmpPayload(), token, signal)
        if (!signal?.aborted) setKilnResult(res)
      } catch (err) {
        if (!signal?.aborted) {
          setKilnError(err instanceof Error ? err.message : 'Kiln & TMP optimization failed.')
        }
      } finally {
        if (!signal?.aborted) setKilnLoading(false)
      }
    },
    [buildKilnTmpPayload, token],
  )

  const runSmelterEaf = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setSmelterLoading(true)
      setSmelterError(null)
      try {
        const res = await evaluateSmelterEafInterruptible(buildSmelterEafPayload(), token, signal)
        if (!signal?.aborted) setSmelterResult(res)
      } catch (err) {
        if (!signal?.aborted) {
          setSmelterError(err instanceof Error ? err.message : 'Smelter & EAF evaluation failed.')
        }
      } finally {
        if (!signal?.aborted) setSmelterLoading(false)
      }
    },
    [buildSmelterEafPayload, token],
  )

  const runOffshore = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setOffshoreLoading(true)
      setOffshoreError(null)
      try {
        const res = await evaluateOffshoreHybridPark(buildOffshorePayload(), token, signal)
        if (!signal?.aborted) setOffshoreResult(res)
      } catch (err) {
        if (!signal?.aborted) {
          setOffshoreError(err instanceof Error ? err.message : 'Offshore hybrid evaluation failed.')
        }
      } finally {
        if (!signal?.aborted) setOffshoreLoading(false)
      }
    },
    [buildOffshorePayload, token],
  )

  // Auto-run active tab preset once token is ready or when selected environment changes
  useEffect(() => {
    if (!token) return
    const controller = new AbortController()
    const signal = controller.signal

    if (activeTab === 'kiln-tmp') {
      optimizeKilnTmpPortfolio(buildKilnTmpPayload(), token, signal)
        .then((res) => {
          if (!signal.aborted) {
            setKilnError(null)
            setKilnResult(res)
          }
        })
        .catch((err) => {
          if (!signal.aborted) {
            setKilnError(err instanceof Error ? err.message : 'Kiln & TMP optimization failed.')
          }
        })
    } else if (activeTab === 'smelter-eaf') {
      evaluateSmelterEafInterruptible(buildSmelterEafPayload(), token, signal)
        .then((res) => {
          if (!signal.aborted) {
            setSmelterError(null)
            setSmelterResult(res)
          }
        })
        .catch((err) => {
          if (!signal.aborted) {
            setSmelterError(err instanceof Error ? err.message : 'Smelter & EAF evaluation failed.')
          }
        })
    } else {
      evaluateOffshoreHybridPark(buildOffshorePayload(), token, signal)
        .then((res) => {
          if (!signal.aborted) {
            setOffshoreError(null)
            setOffshoreResult(res)
          }
        })
        .catch((err) => {
          if (!signal.aborted) {
            setOffshoreError(err instanceof Error ? err.message : 'Offshore hybrid evaluation failed.')
          }
        })
    }

    return () => {
      controller.abort()
    }
  }, [activeTab, envIdNum, token]) // eslint-disable-line react-hooks/exhaustive-deps

  // ── Chart Options ──────────────────────────────────────────────────────────

  const kilnPowerOption = useMemo<EChartsOption>(() => {
    if (!kilnResult) return {}
    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { color: theme.axisColor } },
      grid: { left: 52, right: 56, top: 38, bottom: 28 },
      xAxis: { type: 'category', data: HOURS_24, axisLabel: { color: theme.axisColor } },
      yAxis: [
        { type: 'value', name: 'MW', axisLabel: { color: theme.axisColor }, splitLine: { lineStyle: { color: theme.gridColor } } },
        { type: 'value', name: 'EUR/MWh', axisLabel: { color: theme.axisColor }, splitLine: { show: false } },
      ],
      series: [
        {
          name: 'TMP Refiner (Opt)',
          type: 'bar',
          stack: 'opt',
          data: kilnResult.tmp.optimized.refiner_power_mw.map((v) => Number(v.toFixed(2))),
          itemStyle: { color: theme.status.blue },
        },
        {
          name: 'Kiln Electric (Opt)',
          type: 'bar',
          stack: 'opt',
          data: kilnResult.kiln.optimized.electric_power_mw.map((v) => Number(v.toFixed(2))),
          itemStyle: { color: theme.status.orange },
        },
        {
          name: 'Baseline Total (MW)',
          type: 'line',
          data: kilnResult.plant.baseline.total_electric_power_mw.map((v) => Number(v.toFixed(2))),
          lineStyle: { color: theme.status.gray, type: 'dashed', width: 2 },
          itemStyle: { color: theme.status.gray },
          symbol: 'none',
        },
        {
          name: 'Spot Price',
          type: 'line',
          yAxisIndex: 1,
          data: KILN_TMP_ELEC_24,
          lineStyle: { color: theme.status.violet, width: 2 },
          itemStyle: { color: theme.status.violet },
          symbol: 'none',
        },
      ],
    }
  }, [kilnResult, theme])

  const kilnProcessOption = useMemo<EChartsOption>(() => {
    if (!kilnResult) return {}
    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { color: theme.axisColor } },
      grid: { left: 52, right: 56, top: 38, bottom: 28 },
      xAxis: { type: 'category', data: HOURS_25, axisLabel: { color: theme.axisColor } },
      yAxis: [
        { type: 'value', name: 'Chest (ADT)', axisLabel: { color: theme.axisColor }, splitLine: { lineStyle: { color: theme.gridColor } } },
        { type: 'value', name: 'Moisture (%)', axisLabel: { color: theme.axisColor }, splitLine: { show: false } },
      ],
      series: [
        {
          name: 'Pulp Chest (Opt)',
          type: 'line',
          data: kilnResult.tmp.optimized.chest_level_adt.map((v) => Number(v.toFixed(1))),
          areaStyle: { color: withAlpha(theme.status.emerald, 0.16) },
          lineStyle: { color: theme.status.emerald, width: 2 },
          itemStyle: { color: theme.status.emerald },
          symbol: 'none',
        },
        {
          name: 'Pulp Chest (Base)',
          type: 'line',
          data: kilnResult.tmp.baseline.chest_level_adt.map((v) => Number(v.toFixed(1))),
          lineStyle: { color: theme.status.gray, type: 'dashed', width: 1.5 },
          itemStyle: { color: theme.status.gray },
          symbol: 'none',
        },
        {
          name: 'Kiln Moisture (Opt %)',
          type: 'line',
          yAxisIndex: 1,
          data: kilnResult.kiln.optimized.moisture_profile.map((v) => Number((v * 100).toFixed(2))),
          lineStyle: { color: theme.status.orange, width: 2 },
          itemStyle: { color: theme.status.orange },
          symbol: 'none',
        },
      ],
    }
  }, [kilnResult, theme])

  const smelterChartOption = useMemo<EChartsOption>(() => {
    if (!smelterResult?.smelter) return {}
    const sched = smelterResult.smelter.schedule
    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { color: theme.axisColor } },
      grid: { left: 54, right: 56, top: 38, bottom: 28 },
      xAxis: { type: 'category', data: HOURS_24, axisLabel: { color: theme.axisColor } },
      yAxis: [
        { type: 'value', name: 'MW', axisLabel: { color: theme.axisColor }, splitLine: { lineStyle: { color: theme.gridColor } } },
        { type: 'value', name: 'Bath °C', min: 935, max: 985, axisLabel: { color: theme.axisColor }, splitLine: { show: false } },
      ],
      series: [
        {
          name: 'Potline Power (Opt)',
          type: 'line',
          step: 'end',
          data: sched.power_ac_mw.map((v) => Number(v.toFixed(1))),
          lineStyle: { color: theme.status.blue, width: 2 },
          itemStyle: { color: theme.status.blue },
          symbol: 'none',
        },
        {
          name: 'Potline Baseline',
          type: 'line',
          data: sched.baseline_power_ac_mw.map((v) => Number(v.toFixed(1))),
          lineStyle: { color: theme.status.gray, type: 'dashed', width: 1.5 },
          itemStyle: { color: theme.status.gray },
          symbol: 'none',
        },
        {
          name: 'Bath Temp (°C)',
          type: 'line',
          yAxisIndex: 1,
          data: sched.bath_temp_c.slice(0, 24).map((v) => Number(v.toFixed(2))),
          lineStyle: { color: theme.status.orange, width: 2 },
          itemStyle: { color: theme.status.orange },
          symbol: 'none',
        },
      ],
    }
  }, [smelterResult, theme])

  const eafChartOption = useMemo<EChartsOption>(() => {
    if (!smelterResult?.eaf) return {}
    const sched = smelterResult.eaf.schedule
    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { color: theme.axisColor } },
      grid: { left: 52, right: 56, top: 38, bottom: 28 },
      xAxis: { type: 'category', data: HOURS_24, axisLabel: { color: theme.axisColor } },
      yAxis: [
        { type: 'value', name: 'MW', axisLabel: { color: theme.axisColor }, splitLine: { lineStyle: { color: theme.gridColor } } },
        { type: 'value', name: 'EUR/MWh', axisLabel: { color: theme.axisColor }, splitLine: { show: false } },
      ],
      series: [
        {
          name: 'EAF Optimized (MW)',
          type: 'bar',
          data: sched.power_mw.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: theme.status.emerald },
        },
        {
          name: 'EAF Baseline (MW)',
          type: 'line',
          step: 'middle',
          data: sched.baseline_power_mw.map((v) => Number(v.toFixed(1))),
          lineStyle: { color: theme.status.gray, type: 'dashed', width: 2 },
          itemStyle: { color: theme.status.gray },
          symbol: 'none',
        },
        {
          name: 'DR Curtailment (MW)',
          type: 'bar',
          data: sched.interruptible_curtailment_mw.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: theme.status.red },
        },
        {
          name: 'Spot Price',
          type: 'line',
          yAxisIndex: 1,
          data: SMELTER_EAF_PRICES_24,
          lineStyle: { color: theme.status.violet, width: 1.5 },
          itemStyle: { color: theme.status.violet },
          symbol: 'none',
        },
      ],
    }
  }, [smelterResult, theme])

  const offshoreFlowOption = useMemo<EChartsOption>(() => {
    if (!offshoreResult) return {}
    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { color: theme.axisColor } },
      grid: { left: 52, right: 48, top: 38, bottom: 28 },
      xAxis: { type: 'category', data: HOURS_24, axisLabel: { color: theme.axisColor } },
      yAxis: {
        type: 'value',
        name: 'MW / MWh',
        axisLabel: { color: theme.axisColor },
        splitLine: { lineStyle: { color: theme.gridColor } },
      },
      series: [
        {
          name: 'Subsea Export Sent',
          type: 'bar',
          stack: 'sink',
          data: offshoreResult.dispatch.export_sent_mwh.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: theme.status.blue },
        },
        {
          name: 'Electrolyser (H2)',
          type: 'bar',
          stack: 'sink',
          data: offshoreResult.dispatch.electrolyser_mwh.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: theme.status.emerald },
        },
        {
          name: 'Curtailed',
          type: 'bar',
          stack: 'sink',
          data: offshoreResult.dispatch.curtailed_mwh.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: theme.status.red },
        },
        {
          name: 'Total Hybrid Gen (MW)',
          type: 'line',
          data: offshoreResult.generation.hybrid_power_mw.map((v) => Number(v.toFixed(1))),
          lineStyle: { color: theme.status.yellow, width: 2 },
          itemStyle: { color: theme.status.yellow },
          symbol: 'none',
        },
      ],
    }
  }, [offshoreResult, theme])

  const offshoreStorageOption = useMemo<EChartsOption>(() => {
    if (!offshoreResult) return {}
    const h2Inv = offshoreResult.h2_buffer_dispatch?.h2_inventory_kg ?? []
    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { color: theme.axisColor } },
      grid: { left: 52, right: 64, top: 38, bottom: 28 },
      xAxis: { type: 'category', data: HOURS_25, axisLabel: { color: theme.axisColor } },
      yAxis: [
        { type: 'value', name: 'BESS (MWh)', axisLabel: { color: theme.axisColor }, splitLine: { lineStyle: { color: theme.gridColor } } },
        { type: 'value', name: 'H2 Buffer (t)', axisLabel: { color: theme.axisColor }, splitLine: { show: false } },
      ],
      series: [
        {
          name: 'Offshore BESS SoC',
          type: 'line',
          data: offshoreResult.dispatch.bess_soc_mwh.map((v) => Number(v.toFixed(1))),
          areaStyle: { color: withAlpha(theme.status.cyan, 0.16) },
          lineStyle: { color: theme.status.cyan, width: 2 },
          itemStyle: { color: theme.status.cyan },
          symbol: 'none',
        },
        ...(h2Inv.length > 0
          ? [
              {
                name: 'H2 Buffer Inventory (t)',
                type: 'line' as const,
                yAxisIndex: 1,
                data: h2Inv.map((v) => Number((v / 1000).toFixed(2))),
                lineStyle: { color: theme.status.emerald, width: 2 },
                itemStyle: { color: theme.status.emerald },
                symbol: 'none',
              },
            ]
          : []),
      ],
    }
  }, [offshoreResult, theme])

  return (
    <DashboardPageShell
      header={
        <PageHeader
          title="Heavy Industry & Offshore Hybrid Studio"
          description="Exact convex and dynamic-programming flexibility dispatch for megawatt-scale TMP pulp mills, drying kilns, aluminum potlines, steel EAFs, and offshore wind-BESS-hydrogen export parks."
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="warning" size="sm">
                Sample scenario (labelled)
              </Badge>
              <div className="w-56">
                <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                  <SelectTrigger aria-label="Optional environment hydration">
                    <SelectValue placeholder="Hydrate from environment" />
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
      <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as StudioTab)} className="flex flex-col gap-5">
        <TabsList>
          <TabsTrigger value="kiln-tmp" className="gap-1.5">
            <FlameWorkbenchIcon className="size-3.5" aria-hidden="true" />
            TMP Pulp &amp; Kiln Flex
          </TabsTrigger>
          <TabsTrigger value="smelter-eaf" className="gap-1.5">
            <BoltWorkbenchIcon className="size-3.5" aria-hidden="true" />
            Smelter &amp; EAF Interruptible DR
          </TabsTrigger>
          <TabsTrigger value="offshore-hybrid" className="gap-1.5">
            <SunWorkbenchIcon className="size-3.5" aria-hidden="true" />
            Offshore Wind-BESS-H2 Export
          </TabsTrigger>
        </TabsList>

        {/* ── TAB 1: TMP Pulp & Cement/Industrial Drying Kiln ─────────────── */}
        <TabsContent value="kiln-tmp" className="flex flex-col gap-5">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>TMP Refiner &amp; Hybrid Drying Kiln Parameters</CardTitle>
                  <CardDescription>
                    24-hour coupled feeder dispatch (MW / MWh / EUR/MWh, dt_h = 1 h). Sample scenario (labelled) with volatile spot prices vs constant gas tariff.
                  </CardDescription>
                </div>
                <Button type="button" size="sm" onClick={() => void runKilnTmp()} disabled={kilnLoading || !token}>
                  {kilnLoading && <Spinner className="mr-1.5 size-3.5" />}
                  Run optimization
                </Button>
              </div>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Field>
                <FieldLabel htmlFor="kiln-gas-price">Gas price (EUR/MWh)</FieldLabel>
                <Input id="kiln-gas-price" type="number" value={kilnGasPrice} onChange={(e) => setKilnGasPrice(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel htmlFor="kiln-feeder-cap">Shared feeder cap (MW)</FieldLabel>
                <Input id="kiln-feeder-cap" type="number" value={kilnFeederCapMw} onChange={(e) => setKilnFeederCapMw(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel htmlFor="kiln-cop">Kiln electric COP</FieldLabel>
                <Input id="kiln-cop" type="number" step="0.1" value={kilnElectricCop} onChange={(e) => setKilnElectricCop(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel htmlFor="tmp-chest-max">TMP chest max (ADT)</FieldLabel>
                <Input id="tmp-chest-max" type="number" value={tmpChestMaxAdt} onChange={(e) => setTmpChestMaxAdt(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel>Baseline fuel mode</FieldLabel>
                <Select value={kilnBaselineFuel} onValueChange={(v) => setKilnBaselineFuel(v as 'gas_first' | 'electric_first')}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="gas_first">Gas-first baseline</SelectItem>
                    <SelectItem value="electric_first">Electric-first baseline</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
            </CardContent>
          </Card>

          {kilnError && <Alert variant="danger" description={kilnError} />}
          {kilnResult && <ProvenanceBanner provenance={kilnResult.hydrated_from_environment} />}

          {kilnResult && (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Net Cost Savings"
                      value={`€${formatEur(kilnResult.kpis.cost_savings_eur)}`}
                      delta={Number(kilnResult.kpis.cost_savings_pct.toFixed(1))}
                      sublabel={`vs €${formatEur(kilnResult.kpis.baseline_cost_eur)} baseline`}
                      tone="success"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Electricity Savings"
                      value={`€${formatEur(kilnResult.kpis.electricity_cost_savings_eur)}`}
                      sublabel={`Gas delta: €${formatEur(kilnResult.kpis.gas_cost_savings_eur)}`}
                      tone="blue"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Steam Recovery Value"
                      value={`€${formatEur(kilnResult.kpis.steam_recovery_value_eur)}`}
                      sublabel={`${formatNum(kilnResult.tmp.optimized.total_steam_recovered_mwh_th, 1)} MWh_th`}
                      tone="yellow"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="CO2 Abatement"
                      value={formatNum(kilnResult.kpis.co2_abatement_tco2, 2)}
                      unit="tCO2"
                      sublabel={kilnResult.feeder_cap_binding ? 'Feeder cap active' : 'Feeder unconstrained'}
                      tone="violet"
                    />
                  </CardContent>
                </Card>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={kilnResult.kpis.production_quota_met ? 'success' : 'danger'} size="sm">
                  <CheckWorkbenchIcon className="size-3" aria-hidden="true" /> Pulp quota met
                </Badge>
                <Badge variant={kilnResult.kpis.moisture_spec_met ? 'success' : 'danger'} size="sm">
                  <CheckWorkbenchIcon className="size-3" aria-hidden="true" /> Kiln moisture spec ({formatNum(kilnResult.kiln.optimized.final_moisture * 100, 2)}%)
                </Badge>
                <Badge variant={kilnResult.kpis.temp_safety_met ? 'success' : 'danger'} size="sm">
                  <CheckWorkbenchIcon className="size-3" aria-hidden="true" /> Product temp safe ({formatNum(kilnResult.kiln.optimized.max_product_temp_c, 1)} °C)
                </Badge>
                <Badge variant={kilnResult.kpis.feeder_cap_met ? 'success' : 'danger'} size="sm">
                  <CheckWorkbenchIcon className="size-3" aria-hidden="true" /> Feeder cap respected
                </Badge>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader>
                    <CardTitle>Coupled Plant Electrical Dispatch vs Spot Price</CardTitle>
                    <CardDescription>TMP refiner and hybrid kiln electric loads shifted out of evening price peaks</CardDescription>
                  </CardHeader>
                  <CardContent>
                    <EChartsBase option={kilnPowerOption} height={300} />
                  </CardContent>
                </Card>
                <Card>
                  <CardHeader>
                    <CardTitle>TMP Pulp Chest Inventory &amp; Kiln Moisture Kinetics</CardTitle>
                    <CardDescription>Buffer chest pre-charging during off-peak hours and drying curve convergence</CardDescription>
                  </CardHeader>
                  <CardContent>
                    <EChartsBase option={kilnProcessOption} height={300} />
                  </CardContent>
                </Card>
              </div>
            </>
          )}
        </TabsContent>

        {/* ── TAB 2: Smelter & EAF Interruptible DR ──────────────────────── */}
        <TabsContent value="smelter-eaf" className="flex flex-col gap-5">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Aluminum Potline Virtual Battery &amp; Steel EAF Batch DR</CardTitle>
                  <CardDescription>
                    24-hour coupled portfolio (MW / EUR/MWh, dt_hours = 1 h) with freeze-out safety envelope, ENTSO-E reserve headroom, and 3-hour interruptible curtailment event.
                  </CardDescription>
                </div>
                <Button type="button" size="sm" onClick={() => void runSmelterEaf()} disabled={smelterLoading || !token}>
                  {smelterLoading && <Spinner className="mr-1.5 size-3.5" />}
                  Evaluate portfolio
                </Button>
              </div>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Field>
                <FieldLabel htmlFor="potline-nom-mw">Potline nominal (MW)</FieldLabel>
                <Input id="potline-nom-mw" type="number" value={potlineNominalMw} onChange={(e) => setPotlineNominalMw(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel htmlFor="thermal-margin-c">Thermal margin (°C)</FieldLabel>
                <Input id="thermal-margin-c" type="number" step="0.5" value={thermalMarginC} onChange={(e) => setThermalMarginC(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel htmlFor="fcr-price">FCR price (EUR/MW·h)</FieldLabel>
                <Input id="fcr-price" type="number" value={fcrPrice} onChange={(e) => setFcrPrice(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel htmlFor="eaf-heats">EAF target heats</FieldLabel>
                <Input id="eaf-heats" type="number" min={1} max={8} value={eafTargetHeats} onChange={(e) => setEafTargetHeats(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel htmlFor="eaf-peak-charge">Peak charge (EUR/MW)</FieldLabel>
                <Input id="eaf-peak-charge" type="number" value={eafPeakCharge} onChange={(e) => setEafPeakCharge(e.target.value)} />
              </Field>
            </CardContent>
          </Card>

          {smelterError && <Alert variant="danger" description={smelterError} />}
          {smelterResult && <ProvenanceBanner provenance={smelterResult.hydrated_from_environment} />}

          {smelterResult && (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Portfolio Net Savings"
                      value={`€${formatEur(smelterResult.portfolio_kpis.net_cost_savings_eur)}`}
                      sublabel={`vs €${formatEur(smelterResult.portfolio_kpis.baseline_net_cost_eur)} baseline`}
                      tone="success"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Reserve & DR Revenue"
                      value={`€${formatEur(smelterResult.portfolio_kpis.total_reserve_and_interruptible_revenue_eur)}`}
                      sublabel={`Energy savings: €${formatEur(smelterResult.portfolio_kpis.electricity_cost_savings_eur)}`}
                      tone="blue"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Freeze-Out Safety Margin"
                      value={
                        smelterResult.portfolio_kpis.freeze_out_safety_margin_c != null
                          ? formatNum(smelterResult.portfolio_kpis.freeze_out_safety_margin_c, 2)
                          : '—'
                      }
                      unit="°C"
                      sublabel={
                        smelterResult.smelter_headroom?.freeze_out.max_safe_trip_duration_minutes != null
                          ? `Max safe trip: ${formatNum(smelterResult.smelter_headroom.freeze_out.max_safe_trip_duration_minutes, 0)} min`
                          : 'Thermal envelope verified'
                      }
                      tone="yellow"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Avoided Emissions"
                      value={formatNum(smelterResult.portfolio_kpis.avoided_co2_tco2e, 2)}
                      unit="tCO2e"
                      sublabel={`Parity err: €${formatNum(smelterResult.portfolio_kpis.max_dispatch_economics_parity_error_eur, 4)}`}
                      tone="violet"
                    />
                  </CardContent>
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader>
                    <CardTitle>Aluminum Potline Modulation &amp; Cryolite Bath Temperature</CardTitle>
                    <CardDescription>Virtual-battery modulation absorbing negative prices while protecting the 940 °C freeze floor</CardDescription>
                  </CardHeader>
                  <CardContent>
                    <EChartsBase option={smelterChartOption} height={300} />
                  </CardContent>
                </Card>
                <Card>
                  <CardHeader>
                    <CardTitle>Steel EAF Batch Schedule &amp; Interruptible Curtailment</CardTitle>
                    <CardDescription>
                      {smelterResult.eaf
                        ? `${smelterResult.eaf.kpis.scheduled_heats}/${smelterResult.eaf.kpis.target_heats} heats (${formatNum(smelterResult.eaf.kpis.produced_tonnes, 0)} t steel) · ${smelterResult.eaf.kpis.event_slots_compliant}/${smelterResult.eaf.kpis.total_event_slots} DR event slots compliant`
                        : 'Discrete melt-mode batch optimization'}
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    <EChartsBase option={eafChartOption} height={300} />
                  </CardContent>
                </Card>
              </div>

              {smelterResult.smelter_headroom && (
                <Card>
                  <CardHeader>
                    <CardTitle>ENTSO-E Potline Reserve Headroom (Thermal &amp; Ramp Verified)</CardTitle>
                    <CardDescription>Closed-form upward, downward, and symmetric qualification across FCR, aFRR, and mFRR</CardDescription>
                  </CardHeader>
                  <CardContent>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Product</TableHead>
                          <TableHead>Delivery (h)</TableHead>
                          <TableHead>FAT (s)</TableHead>
                          <TableHead>Upward (MW)</TableHead>
                          <TableHead>Downward (MW)</TableHead>
                          <TableHead>Symmetric (MW)</TableHead>
                          <TableHead>Qualification</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {Object.entries(smelterResult.smelter_headroom.reserve_headroom).map(([product, spec]) => (
                          <TableRow key={product}>
                            <TableCell className="font-medium uppercase">{product}</TableCell>
                            <TableCell className="tabular-nums">{formatNum(spec.delivery_duration_hours, 2)}</TableCell>
                            <TableCell className="tabular-nums">{formatNum(spec.full_activation_time_seconds, 0)}</TableCell>
                            <TableCell className="tabular-nums">{formatNum(spec.upward_mw, 1)}</TableCell>
                            <TableCell className="tabular-nums">{formatNum(spec.downward_mw, 1)}</TableCell>
                            <TableCell className="tabular-nums">{formatNum(spec.symmetric_mw, 1)}</TableCell>
                            <TableCell>
                              <Badge variant={spec.eligible_symmetric ? 'success' : 'neutral'} size="xs">
                                {spec.eligible_symmetric ? 'Symmetric eligible' : 'Asymmetric / below min'}
                              </Badge>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </CardContent>
                </Card>
              )}
            </>
          )}
        </TabsContent>

        {/* ── TAB 3: Offshore Wind-FPV-BESS-H2 Hybrid Export ─────────────── */}
        <TabsContent value="offshore-hybrid" className="flex flex-col gap-5">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Offshore Wind, Floating PV, Subsea Cable, BESS &amp; H2 Export Park</CardTitle>
                  <CardDescription>
                    24-hour North Sea hybrid park (MW / EUR/MWh / kWh/kg SEC ≥ 33.33 LHV floor) benchmarked against wind-only direct export baseline.
                  </CardDescription>
                </div>
                <Button type="button" size="sm" onClick={() => void runOffshore()} disabled={offshoreLoading || !token}>
                  {offshoreLoading && <Spinner className="mr-1.5 size-3.5" />}
                  Simulate hybrid park
                </Button>
              </div>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel>Subsea export cable</FieldLabel>
                <Select value={cableTech} onValueChange={(v) => setCableTech(v as 'hvac' | 'hvdc_vsc')}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="hvac">220 kV HVAC (65 km)</SelectItem>
                    <SelectItem value="hvdc_vsc">±320 kV HVDC-VSC (110 km)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel htmlFor="offshore-wind-mw">Wind rated (MW)</FieldLabel>
                <Input id="offshore-wind-mw" type="number" value={windRatedMw} onChange={(e) => setWindRatedMw(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel htmlFor="offshore-fpv-mw">Floating PV DC (MWp)</FieldLabel>
                <Input id="offshore-fpv-mw" type="number" value={fpvDcMw} onChange={(e) => setFpvDcMw(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel htmlFor="offshore-el-mw">Electrolyser (MW)</FieldLabel>
                <Input id="offshore-el-mw" type="number" value={elMaxMw} onChange={(e) => setElMaxMw(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel htmlFor="offshore-sec">Electrolyser SEC (kWh/kg ≥ 33.33)</FieldLabel>
                <Input id="offshore-sec" type="number" step="0.5" min={33.33} value={elSecKwhKg} onChange={(e) => setElSecKwhKg(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel htmlFor="offshore-h2-price">H2 price (EUR/kg)</FieldLabel>
                <Input id="offshore-h2-price" type="number" step="0.1" value={h2Price} onChange={(e) => setH2Price(e.target.value)} />
              </Field>
              <Field>
                <FieldLabel htmlFor="offshore-bess-mwh">Offshore BESS (MWh)</FieldLabel>
                <Input id="offshore-bess-mwh" type="number" value={bessCapMwh} onChange={(e) => setBessCapMwh(e.target.value)} />
              </Field>
            </CardContent>
          </Card>

          {offshoreError && <Alert variant="danger" description={offshoreError} />}
          {offshoreResult && <ProvenanceBanner provenance={offshoreResult.hydrated_from_environment} />}

          {offshoreResult && (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Net Revenue Gain"
                      value={`€${formatEur(offshoreResult.economics.net_revenue_gain_eur)}`}
                      sublabel={`vs €${formatEur(offshoreResult.economics.baseline_net_revenue_eur)} wind-only`}
                      tone="success"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Green H2 Produced"
                      value={formatNum(offshoreResult.economics.h2_production_tonnes, 2)}
                      unit="t H2"
                      sublabel={`${formatNum(offshoreResult.economics.annualized_h2_production_tonnes_per_yr, 0)} t/yr annualized`}
                      tone="blue"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Total LCOH"
                      value={
                        offshoreResult.economics.lcoh_total_eur_per_kg != null
                          ? `€${formatNum(offshoreResult.economics.lcoh_total_eur_per_kg, 2)}`
                          : '—'
                      }
                      unit="/kg"
                      sublabel={
                        offshoreResult.economics.lcoh_direct_eur_per_kg != null
                          ? `Direct: €${formatNum(offshoreResult.economics.lcoh_direct_eur_per_kg, 2)}/kg`
                          : 'No H2 output'
                      }
                      tone="yellow"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Avoided Curtailment"
                      value={formatNum(offshoreResult.economics.avoided_curtailment_mwh, 1)}
                      unit="MWh"
                      delta={Number(offshoreResult.economics.avoided_curtailment_pct.toFixed(1))}
                      sublabel={`CO2 delta: +${formatNum(offshoreResult.economics.avoided_co2_delta_tco2e, 1)} tCO2e`}
                      tone="violet"
                    />
                  </CardContent>
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader>
                    <CardTitle>Offshore Generation Allocation (Export vs H2 vs Curtailment)</CardTitle>
                    <CardDescription>
                      Wind + water-cooled floating PV dispatched across PWL subsea cable losses and offshore electrolysis
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    <EChartsBase option={offshoreFlowOption} height={300} />
                  </CardContent>
                </Card>
                <Card>
                  <CardHeader>
                    <CardTitle>Offshore BESS State of Charge &amp; H2 Buffer Tank Inventory</CardTitle>
                    <CardDescription>
                      Dual-vector energy arbitrage across electrical BESS and pressurized hydrogen storage
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    <EChartsBase option={offshoreStorageOption} height={300} />
                  </CardContent>
                </Card>
              </div>

              <Card>
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>LCOH Breakdown, Subsea Cable Performance &amp; Incremental NPV</CardTitle>
                      <CardDescription>
                        Cable technology: {offshoreResult.cable.technology.toUpperCase()} · Mean effective capacity {formatNum(offshoreResult.cable.mean_effective_capacity_mw, 1)} MW · Losses {formatNum(offshoreResult.cable.loss_pct_of_sent, 2)}%
                      </CardDescription>
                    </div>
                    <Badge variant={offshoreResult.economics.baseline_dominance_verified ? 'success' : 'warning'} size="sm">
                      <TransformerWorkbenchIcon className="size-3" aria-hidden="true" />
                      {offshoreResult.economics.baseline_dominance_verified ? 'Baseline dominance verified' : 'Check storage bounds'}
                    </Badge>
                  </div>
                </CardHeader>
                <CardContent className="flex flex-col gap-4">
                  <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                    <div>
                      <Text size="xs" tone="soft">LCOH CAPEX</Text>
                      <Text size="sm" weight="semibold" className="tabular-nums">€{formatNum(offshoreResult.economics.lcoh_capex_eur_per_kg, 2)} / kg</Text>
                    </div>
                    <div>
                      <Text size="xs" tone="soft">LCOH Fixed + Var O&amp;M</Text>
                      <Text size="sm" weight="semibold" className="tabular-nums">
                        €{formatNum(offshoreResult.economics.lcoh_fixed_om_eur_per_kg + offshoreResult.economics.lcoh_var_om_eur_per_kg, 2)} / kg
                      </Text>
                    </div>
                    <div>
                      <Text size="xs" tone="soft">LCOH Electricity Opportunity</Text>
                      <Text size="sm" weight="semibold" className="tabular-nums">€{formatNum(offshoreResult.economics.lcoh_electricity_opportunity_eur_per_kg, 2)} / kg</Text>
                    </div>
                    <div>
                      <Text size="xs" tone="soft">Incremental 25-yr NPV</Text>
                      <Text size="sm" weight="semibold" className="tabular-nums">€{formatEur(offshoreResult.economics.incremental_npv_eur)}</Text>
                    </div>
                  </div>
                  <Separator />
                  <div className="flex flex-wrap items-center gap-4 text-xs text-(--text-soft)">
                    <span>
                      Cable load factor (baseline → hybrid):{' '}
                      <strong className="text-(--text-default)">
                        {formatNum(offshoreResult.economics.subsea_cable_load_factor_baseline * 100, 1)}% →{' '}
                        {formatNum(offshoreResult.economics.subsea_cable_load_factor_hybrid * 100, 1)}%
                      </strong>
                    </span>
                    <span>
                      FPV marine cooling gain:{' '}
                      <strong className="text-(--text-default)">
                        +{formatNum(offshoreResult.generation.fpv_water_cooling_gain_mwh, 2)} MWh
                      </strong>
                    </span>
                    <span>
                      Wind-PV complementarity index:{' '}
                      <strong className="text-(--text-default)">
                        {formatNum(offshoreResult.generation.complementarity_index, 2)}
                      </strong>
                    </span>
                  </div>
                </CardContent>
              </Card>
            </>
          )}
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
