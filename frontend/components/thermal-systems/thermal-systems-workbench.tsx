'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { DashboardPageShell } from '@/components/layout'
import { EChartsBase } from '@/components/charts/echarts-base'
import {
  Alert,
  AlertDescription,
  AlertTitle,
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
  HeatPumpWorkbenchIcon,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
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
  evaluateAtesSeasonal,
  evaluateBivalentHybridHp,
  evaluateChpSystem,
  evaluateStratifiedTes,
  getEnvironments,
  type AtesSeasonalResponse,
  type BivalentHybridHpResponse,
  type ChpSystemResponse,
  type Environment,
  type StratifiedTesResponse,
} from '@/lib/api'
import type { HydratedEnvironmentInfo } from '@/lib/api/thermal-systems'
import {
  ATES_SAMPLE_LABEL,
  ATES_SAMPLE_PRESET,
  CHP_SAMPLE_LABEL,
  CHP_SAMPLE_PRESET,
  HYBRID_HP_SAMPLE_LABEL,
  HYBRID_HP_SAMPLE_PRESET,
  MONTH_LABELS,
  SAMPLE_SCENARIO_BADGE,
  STRATIFIED_TES_SAMPLE_LABEL,
  STRATIFIED_TES_SAMPLE_PRESET,
} from './thermal-systems-presets'

type StudioTab = 'chp' | 'hybrid-hp' | 'stratified-tes' | 'ates'

const NONE_ENV_VALUE = '__none__'

function parseOptionalNumber(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const parsed = Number(trimmed)
  return Number.isFinite(parsed) ? parsed : null
}

function formatNum(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function formatPct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${formatNum(value, digits)}%`
}

function formatEur(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  const sign = value < 0 ? '-' : ''
  return `${sign}€${formatNum(Math.abs(value), digits)}`
}

function formatHourLabels(count: number): string[] {
  return Array.from({ length: count }, (_, idx) => `H${idx + 1}`)
}

function ProvenanceBanner({ info }: { info: HydratedEnvironmentInfo | null }) {
  if (!info) return null
  const assetEntries = Object.entries(info.asset_capacities_kw)
  const appliedEntries = Object.entries(info.applied_defaults)
  return (
    <Alert variant="info">
      <AlertTitle>
        Hydrated from {info.environment_name} ({info.country})
      </AlertTitle>
      <AlertDescription className="flex flex-wrap items-center gap-2 pt-1">
        {assetEntries.length > 0 ? (
          assetEntries.map(([assetType, kw]) => (
            <Badge key={assetType} variant="brand" size="sm">
              {assetType}: {formatNum(kw, 1)} kW
            </Badge>
          ))
        ) : (
          <Text as="span" size="xs" tone="soft">
            No matching thermal assets on site; country emission factor applied.
          </Text>
        )}
        {appliedEntries.map(([field, val]) => (
          <Badge key={field} variant="neutral" size="sm" mono>
            {field}={String(val)}
          </Badge>
        ))}
      </AlertDescription>
    </Alert>
  )
}

export function ThermalSystemsWorkbench() {
  const { data: session, status: sessionStatus } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<StudioTab>('chp')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>(NONE_ENV_VALUE)

  // --- Tab 1: CHP state ---
  const [chpType, setChpType] = useState<'back_pressure' | 'extraction_condensing'>(
    CHP_SAMPLE_PRESET.chp_type ?? 'back_pressure',
  )
  const [chpDispatchMode, setChpDispatchMode] = useState<'spark_spread' | 'heat_led' | 'power_led'>(
    CHP_SAMPLE_PRESET.dispatch_mode ?? 'spark_spread',
  )
  const [chpRatedKw, setChpRatedKw] = useState<string>(String(CHP_SAMPLE_PRESET.p_rated_kw ?? 4500))
  const [chpCarbonPrice, setChpCarbonPrice] = useState<string>(
    String(CHP_SAMPLE_PRESET.carbon_price_eur_per_ton ?? 65),
  )
  const [chpResult, setChpResult] = useState<ChpSystemResponse | null>(null)
  const [chpLoading, setChpLoading] = useState(false)
  const [chpError, setChpError] = useState<string | null>(null)

  // --- Tab 2: Bivalent Hybrid HP state ---
  const [hpRatedKw, setHpRatedKw] = useState<string>(
    String(HYBRID_HP_SAMPLE_PRESET.hp_rated_thermal_kw ?? 6),
  )
  const [boilerRatedKw, setBoilerRatedKw] = useState<string>(
    String(HYBRID_HP_SAMPLE_PRESET.boiler_rated_thermal_kw ?? 24),
  )
  const [hybridGasPrice, setHybridGasPrice] = useState<string>(
    String(HYBRID_HP_SAMPLE_PRESET.gas_price_eur_per_kwh),
  )
  const [hybridCarbonPrice, setHybridCarbonPrice] = useState<string>(
    String(HYBRID_HP_SAMPLE_PRESET.carbon_price_eur_per_ton ?? 60),
  )
  const [hybridResult, setHybridResult] = useState<BivalentHybridHpResponse | null>(null)
  const [hybridLoading, setHybridLoading] = useState(false)
  const [hybridError, setHybridError] = useState<string | null>(null)

  // --- Tab 3: Stratified TES state ---
  const [tesNumNodes, setTesNumNodes] = useState<string>(
    String(STRATIFIED_TES_SAMPLE_PRESET.num_nodes ?? 8),
  )
  const [tesVolumeL, setTesVolumeL] = useState<string>(
    String(STRATIFIED_TES_SAMPLE_PRESET.volume_l ?? 500),
  )
  const [tesHpElecKw, setTesHpElecKw] = useState<string>(
    String(STRATIFIED_TES_SAMPLE_PRESET.p_hp_elec_max_kw ?? 4),
  )
  const [tesPasteurizationEnabled, setTesPasteurizationEnabled] = useState<boolean>(
    STRATIFIED_TES_SAMPLE_PRESET.pasteurization_enabled ?? true,
  )
  const [tesPasteurizationInterval, setTesPasteurizationInterval] = useState<string>(
    String(STRATIFIED_TES_SAMPLE_PRESET.pasteurization_interval_hours ?? 24),
  )
  const [tesPasteurizationTemp, setTesPasteurizationTemp] = useState<string>(
    String(STRATIFIED_TES_SAMPLE_PRESET.pasteurization_temp_c ?? 62),
  )
  const [tesResult, setTesResult] = useState<StratifiedTesResponse | null>(null)
  const [tesLoading, setTesLoading] = useState(false)
  const [tesError, setTesError] = useState<string | null>(null)

  // --- Tab 4: ATES / WKO state ---
  const [atesTWarm, setAtesTWarm] = useState<string>(String(ATES_SAMPLE_PRESET.t_warm_c ?? 16))
  const [atesTCold, setAtesTCold] = useState<string>(String(ATES_SAMPLE_PRESET.t_cold_c ?? 8))
  const [atesHpMaxKw, setAtesHpMaxKw] = useState<string>(
    String(ATES_SAMPLE_PRESET.hp_max_th_kw ?? 500),
  )
  const [atesMaxImbalance, setAtesMaxImbalance] = useState<string>(
    String(ATES_SAMPLE_PRESET.max_imbalance_ratio ?? 0.15),
  )
  const [atesRegenEnabled, setAtesRegenEnabled] = useState<boolean>(
    ATES_SAMPLE_PRESET.regeneration_enabled ?? true,
  )
  const [atesResult, setAtesResult] = useState<AtesSeasonalResponse | null>(null)
  const [atesLoading, setAtesLoading] = useState(false)
  const [atesError, setAtesError] = useState<string | null>(null)

  const environmentId = useMemo(
    () => (selectedEnvId === NONE_ENV_VALUE ? null : Number(selectedEnvId)),
    [selectedEnvId],
  )

  // StrictMode-safe environment loader
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((list) => {
        if (!cancelled) setEnvironments(list)
      })
      .catch(() => {
        if (!cancelled) setEnvironments([])
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const executeChp = useCallback(
    async (overrideEnvId?: number | null) => {
      if (!token) return
      setChpLoading(true)
      setChpError(null)
      try {
        const res = await evaluateChpSystem(token, {
          ...CHP_SAMPLE_PRESET,
          environment_id: overrideEnvId !== undefined ? overrideEnvId : environmentId,
          chp_type: chpType,
          dispatch_mode: chpDispatchMode,
          p_rated_kw: parseOptionalNumber(chpRatedKw),
          carbon_price_eur_per_ton: parseOptionalNumber(chpCarbonPrice) ?? 0,
        })
        setChpResult(res)
      } catch (err) {
        setChpError(err instanceof Error ? err.message : 'CHP evaluation failed')
      } finally {
        setChpLoading(false)
      }
    },
    [token, environmentId, chpType, chpDispatchMode, chpRatedKw, chpCarbonPrice],
  )

  const executeHybridHp = useCallback(
    async (overrideEnvId?: number | null) => {
      if (!token) return
      setHybridLoading(true)
      setHybridError(null)
      try {
        const res = await evaluateBivalentHybridHp(token, {
          ...HYBRID_HP_SAMPLE_PRESET,
          environment_id: overrideEnvId !== undefined ? overrideEnvId : environmentId,
          hp_rated_thermal_kw: parseOptionalNumber(hpRatedKw),
          boiler_rated_thermal_kw: parseOptionalNumber(boilerRatedKw),
          gas_price_eur_per_kwh: parseOptionalNumber(hybridGasPrice) ?? 0.11,
          carbon_price_eur_per_ton: parseOptionalNumber(hybridCarbonPrice) ?? 0,
        })
        setHybridResult(res)
      } catch (err) {
        setHybridError(err instanceof Error ? err.message : 'Hybrid heat pump evaluation failed')
      } finally {
        setHybridLoading(false)
      }
    },
    [token, environmentId, hpRatedKw, boilerRatedKw, hybridGasPrice, hybridCarbonPrice],
  )

  const executeStratifiedTes = useCallback(
    async (overrideEnvId?: number | null) => {
      if (!token) return
      setTesLoading(true)
      setTesError(null)
      try {
        const parsedNodes = parseOptionalNumber(tesNumNodes)
        const res = await evaluateStratifiedTes(token, {
          ...STRATIFIED_TES_SAMPLE_PRESET,
          environment_id: overrideEnvId !== undefined ? overrideEnvId : environmentId,
          num_nodes: parsedNodes !== null ? Math.round(parsedNodes) : 8,
          volume_l: parseOptionalNumber(tesVolumeL) ?? 500,
          p_hp_elec_max_kw: parseOptionalNumber(tesHpElecKw),
          pasteurization_enabled: tesPasteurizationEnabled,
          pasteurization_interval_hours: parseOptionalNumber(tesPasteurizationInterval) ?? 24,
          pasteurization_temp_c: parseOptionalNumber(tesPasteurizationTemp) ?? 62,
        })
        setTesResult(res)
      } catch (err) {
        setTesError(err instanceof Error ? err.message : 'Stratified TES evaluation failed')
      } finally {
        setTesLoading(false)
      }
    },
    [
      token,
      environmentId,
      tesNumNodes,
      tesVolumeL,
      tesHpElecKw,
      tesPasteurizationEnabled,
      tesPasteurizationInterval,
      tesPasteurizationTemp,
    ],
  )

  const executeAtes = useCallback(
    async (overrideEnvId?: number | null) => {
      if (!token) return
      setAtesLoading(true)
      setAtesError(null)
      try {
        const res = await evaluateAtesSeasonal(token, {
          ...ATES_SAMPLE_PRESET,
          environment_id: overrideEnvId !== undefined ? overrideEnvId : environmentId,
          t_warm_c: parseOptionalNumber(atesTWarm) ?? 16,
          t_cold_c: parseOptionalNumber(atesTCold) ?? 8,
          hp_max_th_kw: parseOptionalNumber(atesHpMaxKw),
          max_imbalance_ratio: parseOptionalNumber(atesMaxImbalance) ?? 0.15,
          regeneration_enabled: atesRegenEnabled,
        })
        setAtesResult(res)
      } catch (err) {
        setAtesError(err instanceof Error ? err.message : 'ATES seasonal simulation failed')
      } finally {
        setAtesLoading(false)
      }
    },
    [token, environmentId, atesTWarm, atesTCold, atesHpMaxKw, atesMaxImbalance, atesRegenEnabled],
  )

  // StrictMode-safe auto-load per tab guarded purely on committed React state
  useEffect(() => {
    if (!token) return
    let cancelled = false

    if (activeTab === 'chp' && chpResult === null && chpError === null) {
      evaluateChpSystem(token, { ...CHP_SAMPLE_PRESET, environment_id: environmentId })
        .then((res) => {
          if (!cancelled) setChpResult(res)
        })
        .catch((err) => {
          if (!cancelled) setChpError(err instanceof Error ? err.message : 'CHP evaluation failed')
        })
    } else if (activeTab === 'hybrid-hp' && hybridResult === null && hybridError === null) {
      evaluateBivalentHybridHp(token, { ...HYBRID_HP_SAMPLE_PRESET, environment_id: environmentId })
        .then((res) => {
          if (!cancelled) setHybridResult(res)
        })
        .catch((err) => {
          if (!cancelled)
            setHybridError(err instanceof Error ? err.message : 'Hybrid HP evaluation failed')
        })
    } else if (activeTab === 'stratified-tes' && tesResult === null && tesError === null) {
      evaluateStratifiedTes(token, {
        ...STRATIFIED_TES_SAMPLE_PRESET,
        environment_id: environmentId,
      })
        .then((res) => {
          if (!cancelled) setTesResult(res)
        })
        .catch((err) => {
          if (!cancelled)
            setTesError(err instanceof Error ? err.message : 'Stratified TES evaluation failed')
        })
    } else if (activeTab === 'ates' && atesResult === null && atesError === null) {
      evaluateAtesSeasonal(token, { ...ATES_SAMPLE_PRESET, environment_id: environmentId })
        .then((res) => {
          if (!cancelled) setAtesResult(res)
        })
        .catch((err) => {
          if (!cancelled)
            setAtesError(err instanceof Error ? err.message : 'ATES seasonal simulation failed')
        })
    }

    return () => {
      cancelled = true
    }
  }, [
    token,
    activeTab,
    environmentId,
    chpResult,
    chpError,
    hybridResult,
    hybridError,
    tesResult,
    tesError,
    atesResult,
    atesError,
  ])

  const chpBusy =
    chpLoading || (Boolean(token) && activeTab === 'chp' && chpResult === null && chpError === null)
  const hybridBusy =
    hybridLoading ||
    (Boolean(token) && activeTab === 'hybrid-hp' && hybridResult === null && hybridError === null)
  const tesBusy =
    tesLoading ||
    (Boolean(token) && activeTab === 'stratified-tes' && tesResult === null && tesError === null)
  const atesBusy =
    atesLoading ||
    (Boolean(token) && activeTab === 'ates' && atesResult === null && atesError === null)

  const handleEnvironmentChange = (value: string) => {
    setSelectedEnvId(value)
    if (value !== NONE_ENV_VALUE) {
      // Clear explicit capacities so DB assets (CHP, HEAT_PUMP, BOILER) hydrate automatically
      setChpRatedKw('')
      setHpRatedKw('')
      setBoilerRatedKw('')
      setTesHpElecKw('')
      setAtesHpMaxKw('')
    } else {
      setChpRatedKw(String(CHP_SAMPLE_PRESET.p_rated_kw ?? 4500))
      setHpRatedKw(String(HYBRID_HP_SAMPLE_PRESET.hp_rated_thermal_kw ?? 6))
      setBoilerRatedKw(String(HYBRID_HP_SAMPLE_PRESET.boiler_rated_thermal_kw ?? 24))
      setTesHpElecKw(String(STRATIFIED_TES_SAMPLE_PRESET.p_hp_elec_max_kw ?? 4))
      setAtesHpMaxKw(String(ATES_SAMPLE_PRESET.hp_max_th_kw ?? 500))
    }
  }

  // --- ECharts Options ---
  const chpChartOption = useMemo<EChartsOption>(() => {
    const ts = chpResult?.dispatch?.timeseries
    if (!ts) return {}
    const labels = formatHourLabels(ts.chp_elec_kw.length)
    return {
      tooltip: { trigger: 'axis' },
      grid: { left: 56, right: 24, top: 24, bottom: 32 },
      xAxis: { type: 'category', data: labels },
      yAxis: { type: 'value', name: 'kW' },
      series: [
        {
          name: 'CHP Heat Useful',
          type: 'bar',
          stack: 'heat',
          data: ts.chp_heat_useful_kw.map((v) => Math.round(v)),
          itemStyle: { color: chartTheme.node.heatDemand },
        },
        {
          name: 'Backup Boiler',
          type: 'bar',
          stack: 'heat',
          data: ts.boiler_heat_kw.map((v) => Math.round(v)),
          itemStyle: { color: chartTheme.node.boiler },
        },
        {
          name: 'CHP Electric Output',
          type: 'line',
          smooth: true,
          data: ts.chp_elec_kw.map((v) => Math.round(v)),
          lineStyle: { width: 2.5, color: chartTheme.status.indigo },
          itemStyle: { color: chartTheme.status.indigo },
        },
        {
          name: 'Grid Export',
          type: 'line',
          smooth: true,
          data: ts.grid_export_kw.map((v) => Math.round(v)),
          lineStyle: { width: 2, type: 'dashed', color: chartTheme.status.emerald },
          itemStyle: { color: chartTheme.status.emerald },
        },
      ],
    }
  }, [chpResult, chartTheme])

  const hybridCompareOption = useMemo<EChartsOption>(() => {
    if (!hybridResult) return {}
    const order = [
      { key: 'boiler_only', label: 'Boiler Only' },
      { key: 'bivalent_alternative', label: 'Bivalent Alt.' },
      { key: 'bivalent_parallel', label: 'Bivalent Parallel' },
      { key: 'price_optimal_hybrid', label: 'Price-Optimal' },
    ] as const
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      grid: { left: 56, right: 56, top: 24, bottom: 32 },
      xAxis: { type: 'category', data: order.map((o) => o.label) },
      yAxis: [
        { type: 'value', name: 'Cost (€)' },
        { type: 'value', name: 'CO2 (kg)' },
      ],
      series: [
        {
          name: 'Total Cost (€)',
          type: 'bar',
          data: order.map((o) =>
            Number(hybridResult.strategies[o.key].kpis.total_cost_eur.toFixed(2)),
          ),
          itemStyle: { color: chartTheme.status.indigo },
        },
        {
          name: 'Total CO2 (kg)',
          type: 'bar',
          yAxisIndex: 1,
          data: order.map((o) =>
            Number(hybridResult.strategies[o.key].kpis.co2_total_kg.toFixed(2)),
          ),
          itemStyle: { color: chartTheme.status.emerald },
        },
      ],
    }
  }, [hybridResult, chartTheme])

  const hybridDispatchOption = useMemo<EChartsOption>(() => {
    const ts = hybridResult?.strategies?.price_optimal_hybrid?.timeseries
    if (!ts) return {}
    const labels = formatHourLabels(ts.q_hp_th_kw.length)
    return {
      tooltip: { trigger: 'axis' },
      grid: { left: 52, right: 52, top: 24, bottom: 32 },
      xAxis: { type: 'category', data: labels },
      yAxis: [
        { type: 'value', name: 'kW_th' },
        { type: 'value', name: '°C' },
      ],
      series: [
        {
          name: 'Heat Pump Thermal',
          type: 'bar',
          stack: 'thermal',
          data: ts.q_hp_th_kw.map((v) => Number(v.toFixed(2))),
          itemStyle: { color: chartTheme.status.cyan },
        },
        {
          name: 'Condensing Boiler',
          type: 'bar',
          stack: 'thermal',
          data: ts.q_boiler_th_kw.map((v) => Number(v.toFixed(2))),
          itemStyle: { color: chartTheme.node.boiler },
        },
        {
          name: 'Outdoor Temp (°C)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          data: HYBRID_HP_SAMPLE_PRESET.outdoor_temp_c,
          lineStyle: { width: 2, color: chartTheme.status.violet },
          itemStyle: { color: chartTheme.status.violet },
        },
      ],
    }
  }, [hybridResult, chartTheme])

  const tesChartOption = useMemo<EChartsOption>(() => {
    if (!tesResult) return {}
    const labels = formatHourLabels(tesResult.stratified.top_temp_c_series.length)
    return {
      tooltip: { trigger: 'axis' },
      grid: { left: 52, right: 52, top: 24, bottom: 32 },
      xAxis: { type: 'category', data: labels },
      yAxis: [
        { type: 'value', name: 'Temp (°C)' },
        { type: 'value', name: 'COP', min: 0 },
      ],
      series: [
        {
          name: 'Stratified Top Node (°C)',
          type: 'line',
          smooth: true,
          data: tesResult.stratified.top_temp_c_series.map((v) => Number(v.toFixed(1))),
          lineStyle: { width: 2.5, color: chartTheme.status.red },
          itemStyle: { color: chartTheme.status.red },
        },
        {
          name: 'Stratified Bottom Node (°C)',
          type: 'line',
          smooth: true,
          data: tesResult.stratified.bottom_temp_c_series.map((v) => Number(v.toFixed(1))),
          lineStyle: { width: 2.5, color: chartTheme.status.blue },
          itemStyle: { color: chartTheme.status.blue },
        },
        {
          name: '1-Node Mixed Tank (°C)',
          type: 'line',
          smooth: true,
          data: tesResult.mixed_baseline.top_temp_c_series.map((v) => Number(v.toFixed(1))),
          lineStyle: { width: 1.8, type: 'dashed', color: chartTheme.status.gray },
          itemStyle: { color: chartTheme.status.gray },
        },
        {
          name: 'Stratified HP COP',
          type: 'bar',
          yAxisIndex: 1,
          data: tesResult.stratified.cop_series.map((v) => Number(v.toFixed(2))),
          itemStyle: { color: withAlpha(chartTheme.status.emerald, 0.45) },
        },
      ],
    }
  }, [tesResult, chartTheme])

  const atesChartOption = useMemo<EChartsOption>(() => {
    const ts = atesResult?.timeseries
    if (!ts) return {}
    const labels =
      ts.q_ext_warm_kw.length === 12
        ? [...MONTH_LABELS]
        : formatHourLabels(ts.q_ext_warm_kw.length)
    return {
      tooltip: { trigger: 'axis' },
      grid: { left: 56, right: 24, top: 24, bottom: 32 },
      xAxis: { type: 'category', data: labels },
      yAxis: { type: 'value', name: 'kW_th' },
      series: [
        {
          name: 'Warm-Well Extraction (Heating)',
          type: 'bar',
          data: ts.q_ext_warm_kw.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: chartTheme.status.orange },
        },
        {
          name: 'Warm-Well Injection (Free Cooling)',
          type: 'bar',
          data: ts.q_inj_warm_kw.map((v) => Number((-v).toFixed(1))),
          itemStyle: { color: chartTheme.status.cyan },
        },
        {
          name: 'Active Thermal Regeneration',
          type: 'line',
          smooth: true,
          data: ts.regen_heat_th_kw.map((v, idx) =>
            Number((v + (ts.regen_cold_th_kw[idx] ?? 0)).toFixed(1)),
          ),
          lineStyle: { width: 2.5, color: chartTheme.status.emerald },
          itemStyle: { color: chartTheme.status.emerald },
        },
      ],
    }
  }, [atesResult, chartTheme])

  const headerActions = (
    <div className="flex flex-wrap items-center gap-2">
      <div className="w-64">
        <Select value={selectedEnvId} onValueChange={handleEnvironmentChange}>
          <SelectTrigger aria-label="Hydrate from environment">
            <SelectValue placeholder="Site hydration (optional)" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={NONE_ENV_VALUE}>No site — sample parameters</SelectItem>
            {environments.map((env) => (
              <SelectItem key={env.id} value={String(env.id)}>
                {env.name} ({env.country})
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
    </div>
  )

  return (
    <DashboardPageShell
      header={
        <PageHeader
          eyebrow="Thermal Systems & Seasonal Storage"
          icon={<HeatPumpWorkbenchIcon />}
          title="Thermal & WKO Studio"
          description="EU EED high-efficiency CHP cogeneration, EN 14825 / NEN 7120 bivalent hybrid heat pumps, multi-node stratified TES with Legionella compliance, and Dutch WKO / ATES seasonal aquifer storage."
          badge={<Badge variant="brand">{SAMPLE_SCENARIO_BADGE}</Badge>}
          actions={headerActions}
        />
      }
    >
      {sessionStatus === 'loading' ? (
        <div className="flex items-center gap-2 py-8 text-sm text-(--text-muted)">
          <Spinner size="sm" />
          <Text as="span">Loading session…</Text>
        </div>
      ) : null}

      <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as StudioTab)}>
        <TabsList>
          <TabsTrigger value="chp">EU EED CHP Cogeneration</TabsTrigger>
          <TabsTrigger value="hybrid-hp">Bivalent Hybrid Heat Pump</TabsTrigger>
          <TabsTrigger value="stratified-tes">Stratified TES &amp; Legionella</TabsTrigger>
          <TabsTrigger value="ates">ATES / WKO Seasonal Storage</TabsTrigger>
        </TabsList>

        {/* ── TAB 1: EU EED CHP COGENERATION ─────────────────────────────── */}
        <TabsContent value="chp" className="flex flex-col gap-4">
          <Card rounded="xl">
            <CardHeader
              action={
                <div className="flex items-center gap-2">
                  <Badge variant="warning" size="sm">
                    {SAMPLE_SCENARIO_BADGE}
                  </Badge>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => void executeChp()}
                    disabled={chpBusy || !token}
                  >
                    {chpBusy ? <Spinner size="xs" /> : null}
                    Run CHP analysis
                  </Button>
                </div>
              }
            >
              <CardTitle>{CHP_SAMPLE_LABEL}</CardTitle>
              <CardDescription>
                Benchmarks spark-spread, heat-led, and power-led dispatch against separate grid electricity and boiler generation under EU EED Annex II PES rules.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel htmlFor="chp-type">CHP Topology</FieldLabel>
                <Select
                  value={chpType}
                  onValueChange={(v) =>
                    setChpType(v as 'back_pressure' | 'extraction_condensing')
                  }
                >
                  <SelectTrigger id="chp-type">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="back_pressure">Back-pressure</SelectItem>
                    <SelectItem value="extraction_condensing">Extraction-condensing</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel htmlFor="chp-mode">Primary Dispatch Mode</FieldLabel>
                <Select
                  value={chpDispatchMode}
                  onValueChange={(v) =>
                    setChpDispatchMode(v as 'spark_spread' | 'heat_led' | 'power_led')
                  }
                >
                  <SelectTrigger id="chp-mode">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="spark_spread">Spark-spread optimal</SelectItem>
                    <SelectItem value="heat_led">Heat-led</SelectItem>
                    <SelectItem value="power_led">Power-led</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel htmlFor="chp-rated-kw">Rated Electric Output (kWe)</FieldLabel>
                <Input
                  id="chp-rated-kw"
                  type="number"
                  min={1}
                  step={100}
                  value={chpRatedKw}
                  placeholder="Auto from DB CHP asset"
                  onChange={(e) => setChpRatedKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="chp-carbon">Carbon Price (€/tCO2)</FieldLabel>
                <Input
                  id="chp-carbon"
                  type="number"
                  min={0}
                  step={5}
                  value={chpCarbonPrice}
                  onChange={(e) => setChpCarbonPrice(e.target.value)}
                />
              </Field>
            </CardContent>
          </Card>

          {chpError ? (
            <Alert variant="danger">
              <AlertTitle>CHP evaluation failed</AlertTitle>
              <AlertDescription>{chpError}</AlertDescription>
            </Alert>
          ) : null}

          <ProvenanceBanner info={chpResult?.hydrated_from_environment ?? null} />

          {chpResult ? (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="EU EED PES"
                      value={formatPct(chpResult.annual_pes_pct, 1)}
                      tone={chpResult.high_efficiency_chp ? 'success' : 'warning'}
                      sublabel={
                        <Badge
                          variant={chpResult.high_efficiency_chp ? 'success' : 'warning'}
                          size="xs"
                        >
                          {chpResult.high_efficiency_chp
                            ? 'High-Efficiency CHP'
                            : 'Below EED Threshold'}
                        </Badge>
                      }
                    />
                  </CardContent>
                </Card>
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="Cost Savings vs Separate Gen."
                      value={formatEur(chpResult.cost_savings_eur, 0)}
                      tone={chpResult.cost_savings_eur >= 0 ? 'success' : 'danger'}
                      sublabel={`${formatPct(chpResult.cost_savings_pct, 1)} vs baseline ${formatEur(chpResult.baseline_total_cost_eur, 0)}`}
                    />
                  </CardContent>
                </Card>
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="CO2 Reduction"
                      value={`${formatNum(chpResult.co2_reduction_kg, 0)} kg`}
                      tone={chpResult.co2_reduction_kg >= 0 ? 'success' : 'warning'}
                      sublabel={`${formatPct(chpResult.co2_reduction_pct, 1)} vs separate generation`}
                    />
                  </CardContent>
                </Card>
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="Conservation Audit"
                      value={
                        chpResult.energy_reconciled && chpResult.cost_reconciled
                          ? 'Reconciled'
                          : 'Check residuals'
                      }
                      tone={
                        chpResult.energy_reconciled && chpResult.cost_reconciled
                          ? 'success'
                          : 'danger'
                      }
                      sublabel={`Hours on: ${formatNum(chpResult.dispatch.hours_on, 1)} h · Starts: ${chpResult.dispatch.n_starts}`}
                    />
                  </CardContent>
                </Card>
              </div>

              <ChartCard
                title="24h CHP Thermal & Electric Dispatch"
                description="Useful CHP thermal output, backup boiler top-up, CHP electrical generation, and grid export."
                height={340}
                loading={chpBusy}
              >
                <EChartsBase option={chpChartOption} height={340} />
              </ChartCard>

              {chpResult.mode_comparison ? (
                <Card rounded="xl">
                  <CardHeader>
                    <CardTitle>Dispatch Mode Benchmark</CardTitle>
                    <CardDescription>
                      Side-by-side comparison across heat-led, power-led, and clean-spark-spread dispatch on identical loads.
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Mode</TableHead>
                          <TableHead>Total Cost</TableHead>
                          <TableHead>Savings vs Baseline</TableHead>
                          <TableHead>EED PES</TableHead>
                          <TableHead>CO2 Saved</TableHead>
                          <TableHead>Hours On / Starts</TableHead>
                          <TableHead>Status</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {Object.entries(chpResult.mode_comparison).map(([mode, entry]) => (
                          <TableRow key={mode}>
                            <TableCell className="font-medium">{mode}</TableCell>
                            <TableCell>{formatEur(entry.total_system_cost_eur, 0)}</TableCell>
                            <TableCell>
                              {formatEur(entry.cost_savings_eur, 0)} ({formatPct(entry.cost_savings_pct, 1)})
                            </TableCell>
                            <TableCell>{formatPct(entry.annual_pes_pct, 1)}</TableCell>
                            <TableCell>{formatNum(entry.co2_reduction_kg, 0)} kg</TableCell>
                            <TableCell>
                              {formatNum(entry.hours_on, 1)} h / {entry.n_starts}
                            </TableCell>
                            <TableCell>
                              <Badge
                                variant={
                                  entry.high_efficiency_chp && entry.energy_reconciled
                                    ? 'success'
                                    : 'warning'
                                }
                                size="xs"
                              >
                                {entry.high_efficiency_chp ? 'HE-CHP' : 'Standard'}
                              </Badge>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </CardContent>
                </Card>
              ) : null}
            </>
          ) : null}
        </TabsContent>

        {/* ── TAB 2: BIVALENT HYBRID HEAT PUMP ───────────────────────────── */}
        <TabsContent value="hybrid-hp" className="flex flex-col gap-4">
          <Card rounded="xl">
            <CardHeader
              action={
                <div className="flex items-center gap-2">
                  <Badge variant="warning" size="sm">
                    {SAMPLE_SCENARIO_BADGE}
                  </Badge>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => void executeHybridHp()}
                    disabled={hybridBusy || !token}
                  >
                    {hybridBusy ? <Spinner size="xs" /> : null}
                    Run Hybrid HP analysis
                  </Button>
                </div>
              }
            >
              <CardTitle>{HYBRID_HP_SAMPLE_LABEL}</CardTitle>
              <CardDescription>
                Compares boiler-only, bivalent-alternative, bivalent-parallel, and price-optimal hybrid dispatch under EN 14825 / NEN 7120 curves.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel htmlFor="hybrid-hp-kw">HP Rated Thermal (kWth)</FieldLabel>
                <Input
                  id="hybrid-hp-kw"
                  type="number"
                  min={0.5}
                  step={0.5}
                  value={hpRatedKw}
                  placeholder="Auto from DB HEAT_PUMP"
                  onChange={(e) => setHpRatedKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="hybrid-boiler-kw">Boiler Rated Thermal (kWth)</FieldLabel>
                <Input
                  id="hybrid-boiler-kw"
                  type="number"
                  min={1}
                  step={1}
                  value={boilerRatedKw}
                  placeholder="Auto from DB BOILER"
                  onChange={(e) => setBoilerRatedKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="hybrid-gas">Gas Price (€/kWh HHV)</FieldLabel>
                <Input
                  id="hybrid-gas"
                  type="number"
                  min={0}
                  step={0.01}
                  value={hybridGasPrice}
                  onChange={(e) => setHybridGasPrice(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="hybrid-carbon">Carbon Price (€/tCO2)</FieldLabel>
                <Input
                  id="hybrid-carbon"
                  type="number"
                  min={0}
                  step={5}
                  value={hybridCarbonPrice}
                  onChange={(e) => setHybridCarbonPrice(e.target.value)}
                />
              </Field>
            </CardContent>
          </Card>

          {hybridError ? (
            <Alert variant="danger">
              <AlertTitle>Hybrid heat pump evaluation failed</AlertTitle>
              <AlertDescription>{hybridError}</AlertDescription>
            </Alert>
          ) : null}

          <ProvenanceBanner info={hybridResult?.hydrated_from_environment ?? null} />

          {hybridResult ? (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="Price-Optimal vs Boiler-Only"
                      value={formatEur(
                        hybridResult.comparison.price_optimal_vs_boiler_only.cost_savings_eur,
                        2,
                      )}
                      tone="success"
                      sublabel={`${formatPct(hybridResult.comparison.price_optimal_vs_boiler_only.cost_savings_pct, 1)} cost savings`}
                    />
                  </CardContent>
                </Card>
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="Natural Gas Displaced"
                      value={formatPct(
                        hybridResult.comparison.price_optimal_vs_boiler_only.gas_savings_pct,
                        1,
                      )}
                      tone="success"
                      sublabel={`${formatNum(hybridResult.comparison.price_optimal_vs_boiler_only.gas_savings_kwh, 1)} kWh_HHV avoided`}
                    />
                  </CardContent>
                </Card>
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="CO2 Reduction"
                      value={formatPct(
                        hybridResult.comparison.price_optimal_vs_boiler_only.co2_reduction_pct,
                        1,
                      )}
                      tone="success"
                      sublabel={`${formatNum(hybridResult.comparison.price_optimal_vs_boiler_only.co2_reduction_kg, 1)} kg CO2 avoided`}
                    />
                  </CardContent>
                </Card>
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="Thermal Bivalence Point"
                      value={`${formatNum(hybridResult.analytical.t_biv_thermal_c, 1)} °C`}
                      tone={hybridResult.comparison.price_optimal_dominates_all ? 'success' : 'warning'}
                      sublabel={
                        <Badge
                          variant={
                            hybridResult.comparison.price_optimal_dominates_all
                              ? 'success'
                              : 'warning'
                          }
                          size="xs"
                        >
                          {hybridResult.comparison.price_optimal_dominates_all
                            ? 'Price-Optimal Dominates All'
                            : 'Check Strategy Dominance'}
                        </Badge>
                      }
                    />
                  </CardContent>
                </Card>
              </div>

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <ChartCard
                  title="4-Strategy Cost & CO2 Benchmark"
                  description="Identical thermal delivery verified across all four dispatch strategies."
                  height={320}
                  loading={hybridBusy}
                >
                  <EChartsBase option={hybridCompareOption} height={320} />
                </ChartCard>
                <ChartCard
                  title="Price-Optimal Hybrid Dispatch & Outdoor Temp"
                  description="Hourly heat pump vs condensing boiler thermal split against cold-snap outdoor air temperature."
                  height={320}
                  loading={hybridBusy}
                >
                  <EChartsBase option={hybridDispatchOption} height={320} />
                </ChartCard>
              </div>

              <Card rounded="xl">
                <CardHeader>
                  <CardTitle>Strategy KPI Breakdown</CardTitle>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Strategy</TableHead>
                        <TableHead>Total Cost</TableHead>
                        <TableHead>CO2 (kg)</TableHead>
                        <TableHead>SCOP</TableHead>
                        <TableHead>HP Share (β)</TableHead>
                        <TableHead>Gas Fuel (kWh)</TableHead>
                        <TableHead>Conservation</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {Object.entries(hybridResult.strategies).map(([name, strat]) => {
                        const ok =
                          strat.conservation.thermal_balance_ok &&
                          strat.conservation.electrical_balance_ok &&
                          strat.conservation.co2_balance_ok
                        return (
                          <TableRow key={name}>
                            <TableCell className="font-medium">{name}</TableCell>
                            <TableCell>{formatEur(strat.kpis.total_cost_eur, 2)}</TableCell>
                            <TableCell>{formatNum(strat.kpis.co2_total_kg, 1)}</TableCell>
                            <TableCell>{formatNum(strat.kpis.scop, 2)}</TableCell>
                            <TableCell>
                              {formatPct(strat.kpis.electrification_share_beta * 100, 1)}
                            </TableCell>
                            <TableCell>{formatNum(strat.kpis.total_gas_fuel_kwh, 1)}</TableCell>
                            <TableCell>
                              <Badge variant={ok ? 'success' : 'danger'} size="xs">
                                {ok ? 'Conserved' : 'Residual'}
                              </Badge>
                            </TableCell>
                          </TableRow>
                        )
                      })}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </>
          ) : null}
        </TabsContent>

        {/* ── TAB 3: STRATIFIED TES & LEGIONELLA ─────────────────────────── */}
        <TabsContent value="stratified-tes" className="flex flex-col gap-4">
          <Card rounded="xl">
            <CardHeader
              action={
                <div className="flex items-center gap-2">
                  <Badge variant="warning" size="sm">
                    {SAMPLE_SCENARIO_BADGE}
                  </Badge>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => void executeStratifiedTes()}
                    disabled={tesBusy || !token}
                  >
                    {tesBusy ? <Spinner size="xs" /> : null}
                    Run Stratified TES
                  </Button>
                </div>
              }
            >
              <CardTitle>{STRATIFIED_TES_SAMPLE_LABEL}</CardTitle>
              <CardDescription>
                Couples a Lorentz-Carnot heat pump to an N-node stratified thermal buffer tank with EN 806 / ISSO 55.1 Legionella pasteurization cycles vs a 1-node fully-mixed baseline.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-6">
              <Field>
                <FieldLabel htmlFor="tes-nodes">Tank Nodes</FieldLabel>
                <Input
                  id="tes-nodes"
                  type="number"
                  min={1}
                  max={50}
                  step={1}
                  value={tesNumNodes}
                  onChange={(e) => setTesNumNodes(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="tes-volume">Volume (L)</FieldLabel>
                <Input
                  id="tes-volume"
                  type="number"
                  min={50}
                  step={50}
                  value={tesVolumeL}
                  onChange={(e) => setTesVolumeL(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="tes-hp-elec">HP Max Elec (kWe)</FieldLabel>
                <Input
                  id="tes-hp-elec"
                  type="number"
                  min={0.5}
                  step={0.5}
                  value={tesHpElecKw}
                  placeholder="Auto from DB HP"
                  onChange={(e) => setTesHpElecKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="tes-past-int">Legionella Interval (h)</FieldLabel>
                <Input
                  id="tes-past-int"
                  type="number"
                  min={6}
                  step={6}
                  value={tesPasteurizationInterval}
                  onChange={(e) => setTesPasteurizationInterval(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="tes-past-temp">Legionella Temp (°C)</FieldLabel>
                <Input
                  id="tes-past-temp"
                  type="number"
                  min={60}
                  max={85}
                  step={1}
                  value={tesPasteurizationTemp}
                  onChange={(e) => setTesPasteurizationTemp(e.target.value)}
                />
              </Field>
              <Field className="justify-end">
                <FieldLabel>EN 806 Pasteurization</FieldLabel>
                <Switch
                  checked={tesPasteurizationEnabled}
                  onCheckedChange={setTesPasteurizationEnabled}
                  label={tesPasteurizationEnabled ? 'Enabled' : 'Disabled'}
                />
              </Field>
            </CardContent>
          </Card>

          {tesError ? (
            <Alert variant="danger">
              <AlertTitle>Stratified TES evaluation failed</AlertTitle>
              <AlertDescription>{tesError}</AlertDescription>
            </Alert>
          ) : null}

          <ProvenanceBanner info={tesResult?.hydrated_from_environment ?? null} />

          {tesResult ? (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="COP Uplift vs 1-Node Mixed"
                      value={`+${formatPct(tesResult.cop_uplift_pct, 2)}`}
                      tone={tesResult.cop_uplift_pct >= 0 ? 'success' : 'warning'}
                      sublabel={`SCOP ${formatNum(tesResult.stratified_scop, 2)} vs ${formatNum(tesResult.mixed_scop, 2)} (${tesResult.num_nodes} nodes)`}
                    />
                  </CardContent>
                </Card>
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="Electricity Savings"
                      value={`${formatNum(tesResult.electricity_savings_kwh, 2)} kWh`}
                      tone={tesResult.electricity_savings_kwh >= 0 ? 'success' : 'warning'}
                      sublabel={`${formatPct(tesResult.electricity_savings_pct, 2)} vs mixed baseline`}
                    />
                  </CardContent>
                </Card>
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="Exergy Retained Ratio"
                      value={`${formatNum(tesResult.exergy_retained_ratio, 3)}×`}
                      tone="blue"
                      sublabel={`Mean ΔT: ${formatNum(tesResult.stratified.mean_stratification_delta_t_c, 1)} K`}
                    />
                  </CardContent>
                </Card>
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="Legionella EN 806 Compliance"
                      value={`${tesResult.pasteurization_cycles_completed} / ${tesResult.pasteurization_cycles_scheduled}`}
                      tone={tesResult.pasteurization_compliant ? 'success' : 'warning'}
                      sublabel={
                        <Badge
                          variant={tesResult.pasteurization_compliant ? 'success' : 'warning'}
                          size="xs"
                        >
                          {tesResult.pasteurization_compliant
                            ? `Compliant · +${formatNum(tesResult.pasteurization_elec_overhead_kwh, 2)} kWh`
                            : 'Non-compliant / Disabled'}
                        </Badge>
                      }
                    />
                  </CardContent>
                </Card>
              </div>

              <ChartCard
                title="48h Stratified Node Temperatures & HP COP Profile"
                description="Top and bottom node thermocline vs 1-node mixed baseline and instantaneous heat pump COP."
                height={340}
                loading={tesBusy}
              >
                <EChartsBase option={tesChartOption} height={340} />
              </ChartCard>
            </>
          ) : null}
        </TabsContent>

        {/* ── TAB 4: ATES / WKO SEASONAL STORAGE ─────────────────────────── */}
        <TabsContent value="ates" className="flex flex-col gap-4">
          <Card rounded="xl">
            <CardHeader
              action={
                <div className="flex items-center gap-2">
                  <Badge variant="warning" size="sm">
                    {SAMPLE_SCENARIO_BADGE}
                  </Badge>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => void executeAtes()}
                    disabled={atesBusy || !token}
                  >
                    {atesBusy ? <Spinner size="xs" /> : null}
                    Run ATES / WKO simulation
                  </Button>
                </div>
              }
            >
              <CardTitle>{ATES_SAMPLE_LABEL}</CardTitle>
              <CardDescription>
                Models a Dutch WKO warm/cold doublet (`step_hours = 730 h`), passive free cooling, statutory BRL 6000-21 thermal imbalance compliance, and active seasonal regeneration vs an air-source HP + chiller baseline.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Field>
                <FieldLabel htmlFor="ates-t-warm">Warm Well (°C)</FieldLabel>
                <Input
                  id="ates-t-warm"
                  type="number"
                  step={0.5}
                  value={atesTWarm}
                  onChange={(e) => setAtesTWarm(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="ates-t-cold">Cold Well (°C)</FieldLabel>
                <Input
                  id="ates-t-cold"
                  type="number"
                  step={0.5}
                  value={atesTCold}
                  onChange={(e) => setAtesTCold(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="ates-hp-max">WKO HP Capacity (kWth)</FieldLabel>
                <Input
                  id="ates-hp-max"
                  type="number"
                  min={10}
                  step={50}
                  value={atesHpMaxKw}
                  placeholder="Auto from DB HEAT_PUMP"
                  onChange={(e) => setAtesHpMaxKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="ates-imbalance">BRL 6000-21 Limit</FieldLabel>
                <Input
                  id="ates-imbalance"
                  type="number"
                  min={0.01}
                  max={0.95}
                  step={0.05}
                  value={atesMaxImbalance}
                  onChange={(e) => setAtesMaxImbalance(e.target.value)}
                />
              </Field>
              <Field className="justify-end">
                <FieldLabel>Active Regeneration</FieldLabel>
                <Switch
                  checked={atesRegenEnabled}
                  onCheckedChange={setAtesRegenEnabled}
                  label={atesRegenEnabled ? 'Enabled' : 'Disabled'}
                />
              </Field>
            </CardContent>
          </Card>

          {atesError ? (
            <Alert variant="danger">
              <AlertTitle>ATES / WKO simulation failed</AlertTitle>
              <AlertDescription>{atesError}</AlertDescription>
            </Alert>
          ) : null}

          <ProvenanceBanner info={atesResult?.hydrated_from_environment ?? null} />

          {atesResult ? (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="Savings vs ASHP + Chiller"
                      value={formatEur(atesResult.kpis.cost_savings_eur, 0)}
                      tone={atesResult.kpis.cost_savings_eur >= 0 ? 'success' : 'warning'}
                      sublabel={`${formatNum(atesResult.kpis.electricity_savings_kwh / 1000, 1)} MWh_e · ${formatNum(atesResult.kpis.co2_savings_kg / 1000, 1)} tCO2 saved`}
                    />
                  </CardContent>
                </Card>
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="System SPF vs Baseline"
                      value={formatNum(atesResult.kpis.ates_spf_system, 2)}
                      tone="success"
                      sublabel={`Baseline ASHP+Chiller SPF: ${formatNum(atesResult.kpis.baseline_spf_system, 2)}`}
                    />
                  </CardContent>
                </Card>
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="Peak Electrical Reduction"
                      value={`${formatNum(atesResult.kpis.peak_elec_reduction_kw, 1)} kW`}
                      tone="blue"
                      sublabel={
                        atesResult.conservation.all_conserved
                          ? 'Aquifer & grid balances conserved'
                          : 'Check conservation'
                      }
                    />
                  </CardContent>
                </Card>
                <Card rounded="xl">
                  <CardContent className="p-4">
                    <CardStat
                      label="BRL 6000-21 Aquifer Imbalance"
                      value={`${formatPct(Math.abs(atesResult.aquifer_balance.before_regeneration.imbalance_ratio) * 100, 1)} → ${formatPct(Math.abs(atesResult.aquifer_balance.after_regeneration.imbalance_ratio) * 100, 1)}`}
                      tone={atesResult.kpis.compliant_after_regen ? 'success' : 'danger'}
                      sublabel={
                        <Badge
                          variant={atesResult.kpis.compliant_after_regen ? 'success' : 'danger'}
                          size="xs"
                        >
                          {atesResult.aquifer_balance.regeneration.restored_compliance
                            ? 'Compliance Restored by Regen'
                            : atesResult.kpis.compliant_after_regen
                              ? 'BRL 6000-21 Compliant'
                              : 'Exceeds Statutory Limit'}
                        </Badge>
                      }
                    />
                  </CardContent>
                </Card>
              </div>

              <ChartCard
                title="12-Month Seasonal Aquifer Extraction, Injection & Regeneration"
                description="Positive bars show warm-well extraction for heating; negative bars show warm-well injection from free cooling; line shows active summer regeneration."
                height={340}
                loading={atesBusy}
              >
                <EChartsBase option={atesChartOption} height={340} />
              </ChartCard>
            </>
          ) : null}
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
