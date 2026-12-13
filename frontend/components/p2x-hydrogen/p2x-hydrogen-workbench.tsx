'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { EChartsBase } from '@/components/charts/echarts-base'
import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Badge,
  BadgeGroup,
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
  FlameWorkbenchIcon,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
} from '@/components/ui'
import { useChartTheme, withAlpha } from '@/hooks/use-chart-theme'
import {
  evaluateHydrogenRefuelingStation,
  evaluateHydrogenValueChain,
  evaluatePowerToGasBlending,
  getEnvironments,
  type ElectrolyserTechnology,
  type Environment,
  type GasGridSpec,
  type HydratedEnvironmentInfo,
  type HydrogenRefuelingStationRequest,
  type HydrogenRefuelingStationResponse,
  type HydrogenValueChainRequest,
  type HydrogenValueChainResponse,
  type PowerToGasBlendingRequest,
  type PowerToGasBlendingResponse,
  type RfnboTemporalCorrelation,
} from '@/lib/api'

type P2xTab = 'value-chain' | 'gas-blending' | 'refueling-station'

const HOURS_24 = Array.from({ length: 24 }, (_, idx) => `${String(idx).padStart(2, '0')}:00`)

// ─── Labelled Sample Presets (PRODUCT.md Principle 3) ───────────────────────

const SAMPLE_VALUE_CHAIN_PRESET: HydrogenValueChainRequest = {
  available_power_kw: [
    520, 610, 780, 1050, 1380, 1680, 1920, 2000,
    1860, 1620, 1340, 1080, 820, 680, 620, 840,
    1150, 1460, 1740, 1890, 1610, 1280, 940, 680,
  ],
  rated_capacity_kw: 2000,
  technology: 'PEM',
  timestep_hours: 1,
  waste_heat_recovery_fraction: 0.5,
  h2_demand_kg: [
    18, 18, 18, 18, 18, 20, 22, 24,
    24, 22, 20, 18, 18, 18, 18, 20,
    22, 24, 24, 22, 20, 18, 18, 18,
  ],
  storage_capacity_kg: 1000,
  initial_storage_kg: 250,
  storage_pressure_bar: 350,
  temporal_correlation: 'hourly',
  additionality_met: true,
  geographical_correlation_met: true,
  electricity_price_eur_per_kwh: 0.045,
  project_lifetime_years: 20,
  discount_rate: 0.07,
  heat_credit_eur_per_kwh: 0.03,
  annualize: true,
}

const SAMPLE_GAS_BLENDING_PRESET: PowerToGasBlendingRequest = {
  elec_price_eur_per_kwh: [
    -0.015, -0.01, 0.005, 0.015, 0.04, 0.08, 0.11, 0.12,
    0.09, 0.05, 0.02, 0.005, -0.02, -0.01, 0.01, 0.03,
    0.08, 0.13, 0.14, 0.11, 0.07, 0.04, 0.015, 0.005,
  ],
  gas_demand_kw_th: [
    1300, 1250, 1200, 1250, 1400, 1650, 1850, 1900,
    1750, 1550, 1450, 1400, 1350, 1350, 1400, 1550,
    1800, 1950, 1900, 1750, 1600, 1500, 1400, 1350,
  ],
  gas_price_eur_per_kwh_th: 0.055,
  curtailed_res_kw: [
    900, 850, 600, 300, 0, 0, 0, 0,
    100, 400, 800, 1100, 1300, 1200, 900, 500,
    0, 0, 0, 0, 100, 300, 600, 750,
  ],
  dt_hours: 1,
  grid_spec: 'L_gas',
  h2_max_vol_fraction: 0.2,
  p_elec_max_kw: 1500,
  eta_elec_lhv: 0.68,
  p_sabatier_h2_max_kw: 800,
  eta_heat_recovery: 0.75,
  co2_price_eur_per_t: 60,
  heat_credit_eur_per_kwh_th: 0.035,
  pipe_geometric_volume_m3: 120,
  enforce_terminal_linepack: true,
}

const SAMPLE_HRS_PRESET: HydrogenRefuelingStationRequest = {
  h35_demand_kg: [
    15, 10, 10, 15, 25, 35, 45, 50,
    40, 30, 25, 30, 35, 30, 25, 35,
    45, 50, 40, 30, 20, 15, 15, 10,
  ],
  h70_demand_kg: [
    10, 5, 5, 10, 15, 25, 35, 40,
    30, 25, 20, 25, 30, 25, 20, 30,
    40, 45, 35, 25, 15, 10, 10, 10,
  ],
  electricity_price_eur_per_kwh: [
    0.02, 0.015, 0.015, 0.02, 0.04, 0.08, 0.12, 0.14,
    0.11, 0.07, 0.04, 0.025, 0.015, 0.02, 0.035, 0.07,
    0.13, 0.15, 0.14, 0.1, 0.06, 0.04, 0.025, 0.02,
  ],
  pv_generation_kw: [
    0, 0, 0, 0, 0, 50, 250, 600,
    950, 1250, 1450, 1550, 1500, 1350, 1100, 750,
    350, 100, 0, 0, 0, 0, 0, 0,
  ],
  dt_hours: 1,
  ambient_temp_c: 15,
  electrolyser_max_power_kw: 3000,
  storage_terminal_min_kg: 620,
  total_capex_eur: 6_500_000,
  discount_rate: 0.06,
  lifetime_years: 15,
  h70_dispenser_capacity_kg_per_h: 120,
  h35_dispenser_capacity_kg_per_h: 120,
}

function fmt(value: number | undefined | null, digits = 2): string {
  if (value === undefined || value === null || !Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function signedFmt(value: number | undefined | null, digits = 2, suffix = ''): string {
  if (value === undefined || value === null || !Number.isFinite(value)) return '—'
  const sign = value > 0 ? '+' : ''
  return `${sign}${fmt(value, digits)}${suffix}`
}

function parseFiniteNumber(raw: string, fallback: number): number {
  const parsed = Number(raw)
  return Number.isFinite(parsed) ? parsed : fallback
}

function ProvenanceBanner({ info }: { info: HydratedEnvironmentInfo | null }) {
  if (!info) return null
  return (
    <Badge variant="brand" size="sm">
      Hydrated from {info.environment_name} ({info.country}) · {fmt(info.solar_pv_capacity_kw, 0)} kW PV
      {info.applied_defaults.length > 0 ? ` · defaults: ${info.applied_defaults.join(', ')}` : ''}
    </Badge>
  )
}

export function P2xHydrogenWorkbench() {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<P2xTab>('value-chain')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')

  // Tab 1: Value Chain form + result state
  const [vcTechnology, setVcTechnology] = useState<ElectrolyserTechnology>('PEM')
  const [vcRatedKw, setVcRatedKw] = useState<string>('2000')
  const [vcElecPrice, setVcElecPrice] = useState<string>('0.045')
  const [vcTemporal, setVcTemporal] = useState<RfnboTemporalCorrelation>('hourly')
  const [vcResult, setVcResult] = useState<HydrogenValueChainResponse | null>(null)
  const [vcError, setVcError] = useState<string | null>(null)
  const [vcPending, setVcPending] = useState<boolean>(false)

  // Tab 2: Gas Blending form + result state
  const [gbGridSpec, setGbGridSpec] = useState<'auto' | 'L_gas' | 'H_gas'>('auto')
  const [gbElecMaxKw, setGbElecMaxKw] = useState<string>('1500')
  const [gbSabatierMaxKw, setGbSabatierMaxKw] = useState<string>('800')
  const [gbH2MaxPct, setGbH2MaxPct] = useState<string>('20')
  const [gbResult, setGbResult] = useState<PowerToGasBlendingResponse | null>(null)
  const [gbError, setGbError] = useState<string | null>(null)
  const [gbPending, setGbPending] = useState<boolean>(false)

  // Tab 3: Refueling Station form + result state
  const [hrsElecMaxKw, setHrsElecMaxKw] = useState<string>('3000')
  const [hrsTerminalMinKg, setHrsTerminalMinKg] = useState<string>('620')
  const [hrsAmbientC, setHrsAmbientC] = useState<string>('15')
  const [hrsResult, setHrsResult] = useState<HydrogenRefuelingStationResponse | null>(null)
  const [hrsError, setHrsError] = useState<string | null>(null)
  const [hrsPending, setHrsPending] = useState<boolean>(false)

  const resolvedEnvId = selectedEnvId !== 'none' ? Number(selectedEnvId) : null

  // StrictMode-safe environment hydration loader
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token).then(
      (list) => {
        if (!cancelled) setEnvironments(list)
      },
      () => {
        if (!cancelled) setEnvironments([])
      },
    )
    return () => {
      cancelled = true
    }
  }, [token])

  const buildValueChainPayload = useCallback((): HydrogenValueChainRequest => {
    const rated = Math.max(100, parseFiniteNumber(vcRatedKw, 2000))
    const scale = rated / 2000
    return {
      ...SAMPLE_VALUE_CHAIN_PRESET,
      environment_id: resolvedEnvId,
      technology: vcTechnology,
      rated_capacity_kw: rated,
      available_power_kw: SAMPLE_VALUE_CHAIN_PRESET.available_power_kw.map((p) =>
        Number((p * scale).toFixed(2)),
      ),
      electricity_price_eur_per_kwh: Math.max(0, parseFiniteNumber(vcElecPrice, 0.045)),
      temporal_correlation: vcTemporal,
    }
  }, [resolvedEnvId, vcElecPrice, vcRatedKw, vcTechnology, vcTemporal])

  const buildGasBlendingPayload = useCallback((): PowerToGasBlendingRequest => {
    const gridSpecValue: GasGridSpec | null =
      gbGridSpec === 'auto' ? (resolvedEnvId ? null : 'L_gas') : gbGridSpec
    const h2Frac = Math.min(1, Math.max(0.01, parseFiniteNumber(gbH2MaxPct, 20) / 100))
    return {
      ...SAMPLE_GAS_BLENDING_PRESET,
      environment_id: resolvedEnvId,
      grid_spec: gridSpecValue,
      p_elec_max_kw: Math.max(50, parseFiniteNumber(gbElecMaxKw, 1500)),
      p_sabatier_h2_max_kw: Math.max(0, parseFiniteNumber(gbSabatierMaxKw, 800)),
      h2_max_vol_fraction: h2Frac,
    }
  }, [gbElecMaxKw, gbGridSpec, gbH2MaxPct, gbSabatierMaxKw, resolvedEnvId])

  const buildHrsPayload = useCallback((): HydrogenRefuelingStationRequest => {
    return {
      ...SAMPLE_HRS_PRESET,
      environment_id: resolvedEnvId,
      electrolyser_max_power_kw: Math.max(100, parseFiniteNumber(hrsElecMaxKw, 3000)),
      storage_terminal_min_kg: Math.max(0, parseFiniteNumber(hrsTerminalMinKg, 620)),
      ambient_temp_c: Math.min(60, Math.max(-40, parseFiniteNumber(hrsAmbientC, 15))),
    }
  }, [hrsAmbientC, hrsElecMaxKw, hrsTerminalMinKg, resolvedEnvId])

  // StrictMode-safe initial auto-run for each tab, guarded solely on committed React state
  useEffect(() => {
    if (!token || activeTab !== 'value-chain' || vcResult !== null || vcError !== null) return
    let cancelled = false
    evaluateHydrogenValueChain(token, buildValueChainPayload()).then(
      (res) => {
        if (!cancelled) setVcResult(res)
      },
      (err: unknown) => {
        if (!cancelled) {
          setVcError(err instanceof Error ? err.message : 'Failed to evaluate green hydrogen value chain')
        }
      },
    )
    return () => {
      cancelled = true
    }
  }, [token, activeTab, vcResult, vcError, buildValueChainPayload])

  useEffect(() => {
    if (!token || activeTab !== 'gas-blending' || gbResult !== null || gbError !== null) return
    let cancelled = false
    evaluatePowerToGasBlending(token, buildGasBlendingPayload()).then(
      (res) => {
        if (!cancelled) setGbResult(res)
      },
      (err: unknown) => {
        if (!cancelled) {
          setGbError(err instanceof Error ? err.message : 'Failed to evaluate ISO 6976 gas blending')
        }
      },
    )
    return () => {
      cancelled = true
    }
  }, [token, activeTab, gbResult, gbError, buildGasBlendingPayload])

  useEffect(() => {
    if (!token || activeTab !== 'refueling-station' || hrsResult !== null || hrsError !== null) return
    let cancelled = false
    evaluateHydrogenRefuelingStation(token, buildHrsPayload()).then(
      (res) => {
        if (!cancelled) setHrsResult(res)
      },
      (err: unknown) => {
        if (!cancelled) {
          setHrsError(err instanceof Error ? err.message : 'Failed to evaluate SAE J2601 refueling station')
        }
      },
    )
    return () => {
      cancelled = true
    }
  }, [token, activeTab, hrsResult, hrsError, buildHrsPayload])

  const handleRunValueChain = async () => {
    if (!token) return
    setVcPending(true)
    setVcError(null)
    try {
      const res = await evaluateHydrogenValueChain(token, buildValueChainPayload())
      setVcResult(res)
    } catch (err: unknown) {
      setVcError(err instanceof Error ? err.message : 'Value chain evaluation failed')
    } finally {
      setVcPending(false)
    }
  }

  const handleRunGasBlending = async () => {
    if (!token) return
    setGbPending(true)
    setGbError(null)
    try {
      const res = await evaluatePowerToGasBlending(token, buildGasBlendingPayload())
      setGbResult(res)
    } catch (err: unknown) {
      setGbError(err instanceof Error ? err.message : 'Gas blending evaluation failed')
    } finally {
      setGbPending(false)
    }
  }

  const handleRunHrs = async () => {
    if (!token) return
    setHrsPending(true)
    setHrsError(null)
    try {
      const res = await evaluateHydrogenRefuelingStation(token, buildHrsPayload())
      setHrsResult(res)
    } catch (err: unknown) {
      setHrsError(err instanceof Error ? err.message : 'Refueling station evaluation failed')
    } finally {
      setHrsPending(false)
    }
  }

  const handleEnvironmentChange = (value: string) => {
    setSelectedEnvId(value)
    // Clear committed results so active tab re-evaluates cleanly with the chosen site provenance
    setVcResult(null)
    setVcError(null)
    setGbResult(null)
    setGbError(null)
    setHrsResult(null)
    setHrsError(null)
  }

  // Derived loading flags (no synchronous setState inside effects)
  const vcLoading =
    vcPending ||
    status === 'loading' ||
    (Boolean(token) && activeTab === 'value-chain' && vcResult === null && vcError === null)
  const gbLoading =
    gbPending ||
    status === 'loading' ||
    (Boolean(token) && activeTab === 'gas-blending' && gbResult === null && gbError === null)
  const hrsLoading =
    hrsPending ||
    status === 'loading' ||
    (Boolean(token) && activeTab === 'refueling-station' && hrsResult === null && hrsError === null)

  // ─── Chart Options ────────────────────────────────────────────────────────

  const vcProductionOption = useMemo<EChartsOption>(() => {
    if (!vcResult) return {}
    const hours = vcResult.electrolyser.h2_produced_kg_series.map(
      (_, i) => HOURS_24[i] ?? `H${i + 1}`,
    )
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 52, right: 56, bottom: 44 },
      xAxis: {
        type: 'category',
        data: hours,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: [
        {
          type: 'value',
          name: 'kg H₂/h',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'Storage (kg)',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'H₂ Produced (kg/h)',
          type: 'bar',
          data: vcResult.electrolyser.h2_produced_kg_series.map((v) => Number(v.toFixed(2))),
          itemStyle: { color: chartTheme.status.emerald, borderRadius: [3, 3, 0, 0] },
        },
        {
          name: 'Tank Inventory (kg)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          data: vcResult.storage.soc_kg_series.map((v) => Number(v.toFixed(1))),
          lineStyle: { color: chartTheme.status.blue, width: 2 },
          itemStyle: { color: chartTheme.status.blue },
        },
      ],
    }
  }, [vcResult, chartTheme])

  const vcLcohOption = useMemo<EChartsOption>(() => {
    if (!vcResult) return {}
    const lcoh = vcResult.lcoh
    const items = [
      { name: 'CAPEX', value: lcoh.capex_eur_per_kg, color: chartTheme.status.indigo },
      { name: 'Stack Repl.', value: lcoh.stack_replacement_eur_per_kg, color: chartTheme.status.violet },
      { name: 'Fixed OPEX', value: lcoh.fixed_opex_eur_per_kg, color: chartTheme.status.cyan },
      { name: 'Electricity', value: lcoh.electricity_eur_per_kg, color: chartTheme.status.yellow },
      { name: 'Comp. & Water', value: lcoh.compression_and_water_eur_per_kg, color: chartTheme.status.orange },
      { name: 'Byproduct Cr.', value: -lcoh.byproduct_credit_eur_per_kg, color: chartTheme.status.emerald },
    ]
    return {
      tooltip: { trigger: 'axis' },
      grid: { top: 24, left: 52, right: 24, bottom: 44 },
      xAxis: {
        type: 'category',
        data: items.map((item) => item.name),
        axisLabel: { color: chartTheme.axisColor, interval: 0 },
      },
      yAxis: {
        type: 'value',
        name: 'EUR / kg H₂',
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'LCOH Component',
          type: 'bar',
          data: items.map((item) => ({
            value: Number(item.value.toFixed(3)),
            itemStyle: { color: item.color, borderRadius: [4, 4, 0, 0] },
          })),
        },
      ],
    }
  }, [vcResult, chartTheme])

  const gbSupplyOption = useMemo<EChartsOption>(() => {
    if (!gbResult) return {}
    const ts = gbResult.timeseries
    const hours = ts.gas_demand_kwh_th.map((_, i) => HOURS_24[i] ?? `H${i + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 56, right: 24, bottom: 44 },
      xAxis: {
        type: 'category',
        data: hours,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: {
        type: 'value',
        name: 'kWh_th',
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'Natural Gas Import',
          type: 'bar',
          stack: 'supply',
          data: ts.natgas_import_kwh_th.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: chartTheme.status.gray },
        },
        {
          name: 'Direct H₂ Blend (LHV)',
          type: 'bar',
          stack: 'supply',
          data: ts.h2_direct_kwh_lhv.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: chartTheme.status.emerald },
        },
        {
          name: 'Sabatier SNG (LHV)',
          type: 'bar',
          stack: 'supply',
          data: ts.sng_produced_kwh_lhv.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: chartTheme.status.cyan },
        },
        {
          name: 'Gas Demand',
          type: 'line',
          data: ts.gas_demand_kwh_th.map((v) => Number(v.toFixed(1))),
          lineStyle: { color: chartTheme.textColor, width: 2, type: 'dashed' },
          symbol: 'none',
        },
      ],
    }
  }, [gbResult, chartTheme])

  const gbWobbeOption = useMemo<EChartsOption>(() => {
    if (!gbResult) return {}
    const ts = gbResult.timeseries
    const hours = ts.wobbe_superior_mj_nm3.map((_, i) => HOURS_24[i] ?? `H${i + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 56, right: 56, bottom: 44 },
      xAxis: {
        type: 'category',
        data: hours,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Wobbe (MJ/Nm³)',
          min: Math.floor(gbResult.metadata.wobbe_min_mj_nm3 - 1),
          max: Math.ceil(gbResult.metadata.wobbe_max_mj_nm3 + 1),
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'H₂ vol %',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Wobbe Index (MJ/Nm³)',
          type: 'line',
          data: ts.wobbe_superior_mj_nm3.map((v) => Number(v.toFixed(2))),
          lineStyle: { color: chartTheme.status.indigo, width: 2 },
          itemStyle: { color: chartTheme.status.indigo },
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { type: 'dashed', color: chartTheme.warning },
            data: [
              { yAxis: gbResult.metadata.wobbe_min_mj_nm3, name: 'Wobbe min' },
              { yAxis: gbResult.metadata.wobbe_max_mj_nm3, name: 'Wobbe max' },
            ],
          },
        },
        {
          name: 'H₂ Blend (vol %)',
          type: 'bar',
          yAxisIndex: 1,
          data: ts.h2_vol_fraction.map((v) => Number((v * 100).toFixed(2))),
          itemStyle: { color: withAlpha(chartTheme.status.emerald, 0.55) },
        },
      ],
    }
  }, [gbResult, chartTheme])

  const hrsDispatchOption = useMemo<EChartsOption>(() => {
    if (!hrsResult) return {}
    const hours = hrsResult.dispatch.h2_produced_kg.map((_, i) => HOURS_24[i] ?? `H${i + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 56, right: 56, bottom: 44 },
      xAxis: {
        type: 'category',
        data: hours,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: [
        {
          type: 'value',
          name: 'kWh',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'EUR/kWh',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'PV Self-Consumed (kWh)',
          type: 'bar',
          stack: 'elec',
          data: hrsResult.dispatch.pv_used_kwh.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: chartTheme.status.yellow },
        },
        {
          name: 'Grid Import (kWh)',
          type: 'bar',
          stack: 'elec',
          data: hrsResult.dispatch.grid_import_kwh.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: chartTheme.status.blue },
        },
        {
          name: 'Spot Price (EUR/kWh)',
          type: 'line',
          yAxisIndex: 1,
          data: SAMPLE_HRS_PRESET.electricity_price_eur_per_kwh,
          lineStyle: { color: chartTheme.status.violet, width: 2 },
          itemStyle: { color: chartTheme.status.violet },
        },
      ],
    }
  }, [hrsResult, chartTheme])

  const hrsStorageOption = useMemo<EChartsOption>(() => {
    if (!hrsResult) return {}
    const hours = hrsResult.dispatch.storage_soc_kg.map((_, i) => HOURS_24[i] ?? `H${i + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 56, right: 56, bottom: 44 },
      xAxis: {
        type: 'category',
        data: hours,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: [
        {
          type: 'value',
          name: 'kg H₂',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'Dispensed (kg/h)',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Cascade Storage SoC (kg)',
          type: 'line',
          smooth: true,
          areaStyle: { color: withAlpha(chartTheme.status.cyan, 0.18) },
          data: hrsResult.dispatch.storage_soc_kg.map((v) => Number(v.toFixed(1))),
          lineStyle: { color: chartTheme.status.cyan, width: 2 },
          itemStyle: { color: chartTheme.status.cyan },
        },
        {
          name: 'H35 Dispensed (kg)',
          type: 'bar',
          stack: 'dispensed',
          yAxisIndex: 1,
          data: hrsResult.cascade.dispensed_h35_kg.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: chartTheme.status.emerald },
        },
        {
          name: 'H70 Dispensed (kg)',
          type: 'bar',
          stack: 'dispensed',
          yAxisIndex: 1,
          data: hrsResult.cascade.dispensed_h70_kg.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: chartTheme.status.indigo },
        },
      ],
    }
  }, [hrsResult, chartTheme])

  return (
    <DashboardPageShell
      spacing="default"
      header={
        <PageHeader
          eyebrow="Power-to-X & Hydrogen"
          icon={<FlameWorkbenchIcon />}
          title="P2X Green Hydrogen Workbench"
          description="Evaluate EU RFNBO green hydrogen production, ISO 6976 gas-grid blending with Sabatier methanation and linepack storage, and SAE J2601 H35/H70 refueling stations against explicit baselines."
          badge={
            <Badge variant="info" size="sm">
              Sample scenario (labelled)
            </Badge>
          }
          actions={
            <div className="flex items-center gap-2">
              <Select value={selectedEnvId} onValueChange={handleEnvironmentChange}>
                <SelectTrigger className="w-60" aria-label="Hydrate from environment">
                  <SelectValue placeholder="Hydrate site defaults (optional)" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">Standalone sample defaults</SelectItem>
                  {environments.map((env) => (
                    <SelectItem key={env.id} value={String(env.id)}>
                      {env.name} ({env.country})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          }
        />
      }
    >
      <Tabs
        value={activeTab}
        onValueChange={(value) => setActiveTab(value as P2xTab)}
        className="flex flex-col gap-5"
      >
        <TabsList>
          <TabsTrigger value="value-chain">RFNBO Value Chain</TabsTrigger>
          <TabsTrigger value="gas-blending">ISO 6976 Gas Blending</TabsTrigger>
          <TabsTrigger value="refueling-station">SAE J2601 Refueling Station</TabsTrigger>
        </TabsList>

        {/* ─── TAB 1: RFNBO GREEN H2 VALUE CHAIN ──────────────────────────── */}
        <TabsContent value="value-chain" className="flex flex-col gap-5">
          <Card rounded="xl">
            <CardHeader
              action={
                <Button onClick={handleRunValueChain} disabled={vcLoading || !token} size="sm">
                  {vcLoading ? <Spinner size="xs" /> : null}
                  Run value chain
                </Button>
              }
            >
              <div className="flex flex-wrap items-center gap-2">
                <CardTitle>North Sea NL 2 MW PEM Electrolyser (24h)</CardTitle>
                <Badge variant="info" size="xs">Sample scenario (labelled)</Badge>
                <ProvenanceBanner info={vcResult?.hydrated_from_environment ?? null} />
              </div>
              <CardDescription>
                Compares hourly-matched renewable electrolysis against an unconstrained grid-powered electrolysis baseline.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel htmlFor="vc-tech">Technology</FieldLabel>
                <Select
                  value={vcTechnology}
                  onValueChange={(val) => setVcTechnology(val as ElectrolyserTechnology)}
                >
                  <SelectTrigger id="vc-tech">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="PEM">PEM (30 bar)</SelectItem>
                    <SelectItem value="ALKALINE">Alkaline (10 bar)</SelectItem>
                    <SelectItem value="SOEC">SOEC (1 bar)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel htmlFor="vc-rated">Rated Capacity (kW)</FieldLabel>
                <Input
                  id="vc-rated"
                  type="number"
                  min={100}
                  step={100}
                  value={vcRatedKw}
                  onChange={(e) => setVcRatedKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="vc-price">Renewable PPA (EUR/kWh)</FieldLabel>
                <Input
                  id="vc-price"
                  type="number"
                  min={0}
                  step={0.005}
                  value={vcElecPrice}
                  onChange={(e) => setVcElecPrice(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="vc-temporal">RFNBO Correlation</FieldLabel>
                <Select
                  value={vcTemporal}
                  onValueChange={(val) => setVcTemporal(val as RfnboTemporalCorrelation)}
                >
                  <SelectTrigger id="vc-temporal">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="hourly">Hourly (EU 2023/1184 post-2030)</SelectItem>
                    <SelectItem value="monthly">Monthly (transitional)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
            </CardContent>
          </Card>

          {vcError && (
            <Alert variant="danger">
              <AlertTitle>Value chain evaluation failed</AlertTitle>
              <AlertDescription>{vcError}</AlertDescription>
            </Alert>
          )}

          {vcResult && (
            <>
              <Card rounded="xl" className="overflow-hidden">
                <div className="grid grid-cols-2 gap-px lg:grid-cols-4 [&>*]:shadow-[1px_0_0_var(--border-subtle),0_1px_0_var(--border-subtle)]">
                  <div className="p-4">
                    <CardStat
                      label="Net LCOH vs Grid Baseline"
                      value={fmt(vcResult.summary.net_lcoh_eur_per_kg, 2)}
                      unit="EUR/kg"
                      delta={signedFmt(vcResult.baseline_delta.lcoh_delta_eur_per_kg, 2, ' EUR/kg')}
                      sublabel={`Baseline: ${fmt(vcResult.baseline_delta.baseline_net_lcoh_eur_per_kg, 2)} EUR/kg`}
                      tone="brand"
                    />
                  </div>
                  <div className="p-4">
                    <CardStat
                      label="GHG Intensity (RFNBO ≤ 3.384)"
                      value={fmt(vcResult.summary.ghg_intensity_kg_co2e_per_kg_h2, 2)}
                      unit="kgCO₂e/kg"
                      delta={signedFmt(vcResult.baseline_delta.ghg_intensity_delta_kg_co2e_per_kg_h2, 2)}
                      sublabel={`Baseline: ${fmt(vcResult.baseline_delta.baseline_ghg_intensity_kg_co2e_per_kg_h2, 2)} kgCO₂e/kg`}
                      tone={vcResult.rfnbo.ghg_threshold_met ? 'success' : 'danger'}
                    />
                  </div>
                  <div className="p-4">
                    <CardStat
                      label="RFNBO Compliant Share"
                      value={fmt(vcResult.summary.rfnbo_share * 100, 1)}
                      unit="%"
                      delta={signedFmt(vcResult.baseline_delta.rfnbo_share_delta * 100, 1, ' pp')}
                      sublabel={`Produced: ${fmt(vcResult.summary.h2_produced_kg, 1)} kg H₂`}
                      tone={vcResult.summary.rfnbo_compliant ? 'success' : 'warning'}
                    />
                  </div>
                  <div className="p-4 flex flex-col justify-between gap-2">
                    <Text as="span" size="xs" weight="medium" tone="soft">
                      Compliance & Mass/Energy Closure
                    </Text>
                    <BadgeGroup>
                      <Badge variant={vcResult.summary.rfnbo_compliant ? 'success' : 'danger'} size="sm">
                        {vcResult.summary.rfnbo_compliant ? 'RFNBO Compliant' : 'Non-RFNBO'}
                      </Badge>
                      <Badge variant={vcResult.all_reconciled ? 'success' : 'warning'} size="sm">
                        {vcResult.all_reconciled ? 'All Reconciled' : 'Check Balance'}
                      </Badge>
                    </BadgeGroup>
                    <Text as="span" size="xs" tone="muted">
                      Baseline: {vcResult.baseline_delta.baseline_label}
                    </Text>
                  </div>
                </div>
              </Card>

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <ChartCard
                  title="Electrolyser H₂ Production & Storage Inventory"
                  description="Hourly hydrogen output (kg/h) and pressurized tank state-of-charge (kg)."
                  height={320}
                  loading={vcLoading}
                >
                  <EChartsBase option={vcProductionOption} height={320} />
                </ChartCard>
                <ChartCard
                  title="Discounted LCOH Component Breakdown"
                  description="Levelized cost structure including CAPEX, stack replacement, electricity, and byproduct credits."
                  height={320}
                  loading={vcLoading}
                >
                  <EChartsBase option={vcLcohOption} height={320} />
                </ChartCard>
              </div>
            </>
          )}
        </TabsContent>

        {/* ─── TAB 2: ISO 6976 GAS BLENDING & LINEPACK ────────────────────── */}
        <TabsContent value="gas-blending" className="flex flex-col gap-5">
          <Card rounded="xl">
            <CardHeader
              action={
                <Button onClick={handleRunGasBlending} disabled={gbLoading || !token} size="sm">
                  {gbLoading ? <Spinner size="xs" /> : null}
                  Run gas blending
                </Button>
              }
            >
              <div className="flex flex-wrap items-center gap-2">
                <CardTitle>Dutch L-Gas Grid + Sabatier + Linepack (24h)</CardTitle>
                <Badge variant="info" size="xs">Sample scenario (labelled)</Badge>
                <ProvenanceBanner info={gbResult?.hydrated_from_environment ?? null} />
              </div>
              <CardDescription>
                Exact ISO 6976 Wobbe Index compliance with direct H₂ injection, Sabatier methanation overflow, and Bellman DP linepack arbitrage vs gas-only baseline.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel htmlFor="gb-spec">Gas Grid Specification</FieldLabel>
                <Select
                  value={gbGridSpec}
                  onValueChange={(val) => setGbGridSpec(val as 'auto' | 'L_gas' | 'H_gas')}
                >
                  <SelectTrigger id="gb-spec">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="auto">Auto (NL L-Gas / Site Country)</SelectItem>
                    <SelectItem value="L_gas">L-Gas (Dutch G-Gas)</SelectItem>
                    <SelectItem value="H_gas">H-Gas (High-Calorific EU)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel htmlFor="gb-elec">Electrolyser Max (kW)</FieldLabel>
                <Input
                  id="gb-elec"
                  type="number"
                  min={50}
                  step={100}
                  value={gbElecMaxKw}
                  onChange={(e) => setGbElecMaxKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="gb-sab">Sabatier H₂ Input Max (kW)</FieldLabel>
                <Input
                  id="gb-sab"
                  type="number"
                  min={0}
                  step={100}
                  value={gbSabatierMaxKw}
                  onChange={(e) => setGbSabatierMaxKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="gb-h2cap">Max H₂ Vol. Cap (%)</FieldLabel>
                <Input
                  id="gb-h2cap"
                  type="number"
                  min={1}
                  max={100}
                  step={1}
                  value={gbH2MaxPct}
                  onChange={(e) => setGbH2MaxPct(e.target.value)}
                />
              </Field>
            </CardContent>
          </Card>

          {gbError && (
            <Alert variant="danger">
              <AlertTitle>Gas blending evaluation failed</AlertTitle>
              <AlertDescription>{gbError}</AlertDescription>
            </Alert>
          )}

          {gbResult && (
            <>
              <Card rounded="xl" className="overflow-hidden">
                <div className="grid grid-cols-2 gap-px lg:grid-cols-4 [&>*]:shadow-[1px_0_0_var(--border-subtle),0_1px_0_var(--border-subtle)]">
                  <div className="p-4">
                    <CardStat
                      label="Net Savings vs Gas-Only"
                      value={fmt(gbResult.kpis.net_savings_eur, 1)}
                      unit="EUR"
                      delta={signedFmt(gbResult.kpis.savings_pct, 1, '%')}
                      sublabel={`Gas-only: ${fmt(gbResult.kpis.baseline_gas_only_cost_eur, 1)} EUR`}
                      tone={gbResult.kpis.net_savings_eur > 0 ? 'success' : 'warning'}
                    />
                  </div>
                  <div className="p-4">
                    <CardStat
                      label="P2G Gas Displaced (H₂ + SNG)"
                      value={fmt(gbResult.kpis.total_p2g_gas_kwh_th / 1000, 2)}
                      unit="MWh_th"
                      sublabel={`H₂: ${fmt(gbResult.kpis.total_h2_direct_kwh_lhv / 1000, 2)} · SNG: ${fmt(gbResult.kpis.total_sng_kwh_lhv / 1000, 2)} MWh`}
                      tone="brand"
                    />
                  </div>
                  <div className="p-4">
                    <CardStat
                      label="Curtailed RES Absorbed"
                      value={fmt(gbResult.kpis.total_curtailed_res_used_kwh / 1000, 2)}
                      unit="MWh_el"
                      sublabel={`Waste heat: ${fmt(gbResult.kpis.total_waste_heat_recovered_kwh / 1000, 2)} MWh_th`}
                      tone="blue"
                    />
                  </div>
                  <div className="p-4 flex flex-col justify-between gap-2">
                    <Text as="span" size="xs" weight="medium" tone="soft">
                      ISO 6976 Wobbe & H₂% Compliance
                    </Text>
                    <BadgeGroup>
                      <Badge variant={gbResult.kpis.all_constraints_compliant ? 'success' : 'danger'} size="sm">
                        {gbResult.kpis.all_constraints_compliant ? 'ISO 6976 Compliant' : 'Constraint Violation'}
                      </Badge>
                      <Badge variant="neutral" size="sm">
                        {gbResult.metadata.grid_spec}
                      </Badge>
                    </BadgeGroup>
                    <Text as="span" size="xs" tone="muted">
                      Binding: {gbResult.metadata.binding_blend_constraint} · Max H₂: {fmt(gbResult.kpis.max_h2_vol_fraction_observed * 100, 1)}%
                    </Text>
                  </div>
                </div>
              </Card>

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <ChartCard
                  title="Gas Supply Mix (Natural Gas, Direct H₂, Sabatier SNG)"
                  description="Hourly thermal energy balance across natural gas import and Power-to-Gas carriers."
                  height={320}
                  loading={gbLoading}
                >
                  <EChartsBase option={gbSupplyOption} height={320} />
                </ChartCard>
                <ChartCard
                  title="ISO 6976 Wobbe Index & H₂ Blend Trajectory"
                  description="Superior Wobbe Index against grid envelope bounds and volumetric H₂ injection share."
                  height={320}
                  loading={gbLoading}
                >
                  <EChartsBase option={gbWobbeOption} height={320} />
                </ChartCard>
              </div>
            </>
          )}
        </TabsContent>

        {/* ─── TAB 3: SAE J2601 REFUELING STATION ─────────────────────────── */}
        <TabsContent value="refueling-station" className="flex flex-col gap-5">
          <Card rounded="xl">
            <CardHeader
              action={
                <Button onClick={handleRunHrs} disabled={hrsLoading || !token} size="sm">
                  {hrsLoading ? <Spinner size="xs" /> : null}
                  Run refueling station
                </Button>
              }
            >
              <div className="flex flex-wrap items-center gap-2">
                <CardTitle>Heavy-Duty H35/H70 Corridor Depot (24h)</CardTitle>
                <Badge variant="info" size="xs">Sample scenario (labelled)</Badge>
                <ProvenanceBanner info={hrsResult?.hydrated_from_environment ?? null} />
              </div>
              <CardDescription>
                Exact Slope-Trick DP electrolyser scheduling, LP/MP/HP cascade dispensing, SAE J2601 pre-cooling, and EU AFIR Art. 6 compliance vs unscheduled grid-only baseline.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-3">
              <Field>
                <FieldLabel htmlFor="hrs-elec">Electrolyser Max Power (kW)</FieldLabel>
                <Input
                  id="hrs-elec"
                  type="number"
                  min={100}
                  step={250}
                  value={hrsElecMaxKw}
                  onChange={(e) => setHrsElecMaxKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="hrs-term">Terminal Storage Floor (kg H₂)</FieldLabel>
                <Input
                  id="hrs-term"
                  type="number"
                  min={0}
                  step={20}
                  value={hrsTerminalMinKg}
                  onChange={(e) => setHrsTerminalMinKg(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="hrs-amb">Ambient Temp (°C)</FieldLabel>
                <Input
                  id="hrs-amb"
                  type="number"
                  min={-40}
                  max={60}
                  step={1}
                  value={hrsAmbientC}
                  onChange={(e) => setHrsAmbientC(e.target.value)}
                />
              </Field>
            </CardContent>
          </Card>

          {hrsError && (
            <Alert variant="danger">
              <AlertTitle>Refueling station evaluation failed</AlertTitle>
              <AlertDescription>{hrsError}</AlertDescription>
            </Alert>
          )}

          {hrsResult && (
            <>
              <Card rounded="xl" className="overflow-hidden">
                <div className="grid grid-cols-2 gap-px lg:grid-cols-4 [&>*]:shadow-[1px_0_0_var(--border-subtle),0_1px_0_var(--border-subtle)]">
                  <div className="p-4">
                    <CardStat
                      label="Cost Savings vs Grid-Only"
                      value={fmt(hrsResult.baseline_delta.cost_savings_eur, 1)}
                      unit="EUR"
                      delta={signedFmt(hrsResult.baseline_delta.cost_savings_pct, 1, '%')}
                      sublabel={`LCOH reduction: ${fmt(hrsResult.baseline_delta.lcoh_reduction_eur_per_kg, 2)} EUR/kg`}
                      tone={hrsResult.baseline_delta.cost_savings_eur > 0 ? 'success' : 'warning'}
                    />
                  </div>
                  <div className="p-4">
                    <CardStat
                      label="Station LCOH (Dispensed)"
                      value={fmt(hrsResult.economics.lcoh_total_eur_per_kg, 2)}
                      unit="EUR/kg"
                      sublabel={`H₂ produced: ${fmt(hrsResult.dispatch.summary.total_h2_produced_kg, 1)} kg · Dispensed: ${fmt(hrsResult.cascade.summary.total_dispensed_kg, 1)} kg`}
                      tone="brand"
                    />
                  </div>
                  <div className="p-4">
                    <CardStat
                      label="CO₂e Avoided vs Grid-Only"
                      value={fmt(hrsResult.baseline_delta.co2e_reduction_kg, 0)}
                      unit="kg CO₂e"
                      sublabel={`PV self-consumption: ${fmt(hrsResult.baseline_delta.pv_self_consumption_rate * 100, 1)}%`}
                      tone="success"
                    />
                  </div>
                  <div className="p-4 flex flex-col justify-between gap-2">
                    <Text as="span" size="xs" weight="medium" tone="soft">
                      EU AFIR Art. 6 & RFNBO Compliance
                    </Text>
                    <BadgeGroup>
                      <Badge variant={hrsResult.compliance.afir_compliant ? 'success' : 'danger'} size="sm">
                        {hrsResult.compliance.afir_compliant ? 'AFIR Art. 6 Ready' : 'AFIR Deficit'}
                      </Badge>
                      <Badge variant={hrsResult.compliance.rfnbo_compliant ? 'success' : 'warning'} size="sm">
                        {hrsResult.compliance.rfnbo_compliant ? 'RFNBO Compliant' : 'Grid CI > 3.384'}
                      </Badge>
                    </BadgeGroup>
                    <Text as="span" size="xs" tone="muted">
                      Rated H70: {fmt(hrsResult.compliance.afir_rated_h70_capacity_kg_per_day, 0)} kg/day · CI: {fmt(hrsResult.compliance.rfnbo_carbon_intensity_kg_co2e_per_kg_h2, 2)} kgCO₂e/kg
                    </Text>
                  </div>
                </div>
              </Card>

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <ChartCard
                  title="Electrolyser Spot-Price Dispatch & PV Utilization"
                  description="Optimal PV self-consumption and low-tariff grid import scheduled by Slope-Trick DP."
                  height={320}
                  loading={hrsLoading}
                >
                  <EChartsBase option={hrsDispatchOption} height={320} />
                </ChartCard>
                <ChartCard
                  title="Cascade Storage Inventory & H35/H70 Dispensing"
                  description="Usable cascade hydrogen inventory (kg) alongside hourly heavy-duty H35 and H70 dispensing."
                  height={320}
                  loading={hrsLoading}
                >
                  <EChartsBase option={hrsStorageOption} height={320} />
                </ChartCard>
              </div>
            </>
          )}
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
