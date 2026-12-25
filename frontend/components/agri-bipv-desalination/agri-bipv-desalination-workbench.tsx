'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { EChartsOption } from 'echarts'
import { useSession } from 'next-auth/react'

import { EChartsBase } from '@/components/charts/echarts-base'
import { DashboardPageShell } from '@/components/layout'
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
  Field,
  FieldLabel,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
  SunWorkbenchIcon,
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
import { showEnvironmentsFailed } from '@/components/layout/environments-failed'
import { useChartTheme } from '@/hooks/use-chart-theme'
import {
  buildAgrivoltaicsPreset,
  buildBipvSmartGlazingPreset,
  buildSwroDesalinationPreset,
  evaluateAgrivoltaics,
  evaluateBipvSmartGlazing,
  evaluateSwroDesalination,
  getEnvironments,
  type AgrivoltaicsCropType,
  type AgrivoltaicsResponse,
  type BipvSmartGlazingResponse,
  type Environment,
  type GlazingControlMode,
  type SwroDesalinationResponse,
} from '@/lib/api'
import type { HydratedEnvironmentInfo } from '@/lib/api/agri-bipv-desalination'

type StudioTab = 'agrivoltaics' | 'bipv' | 'swro'

function fmtNum(value: number | undefined | null, decimals = 1): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  return value.toLocaleString(undefined, {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })
}

function fmtEur(value: number | undefined | null, decimals = 2): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  return `€${fmtNum(value, decimals)}`
}

function HydrationBanner({ info }: { info: HydratedEnvironmentInfo | null }) {
  if (!info) return null
  const appliedEntries = Object.entries(info.applied_fields)
  return (
    <Alert variant="info" data-testid="hydration-provenance-banner">
      <AlertTitle>
        Hydrated from environment: {info.environment_name} ({info.country})
      </AlertTitle>
      <AlertDescription className="flex flex-col gap-1.5">
        {appliedEntries.length > 0 && (
          <Text as="span" size="xs" mono>
            Applied DB fields:{' '}
            {appliedEntries
              .map(([key, val]) => `${key}=${typeof val === 'number' ? fmtNum(val, 2) : String(val)}`)
              .join(' · ')}
          </Text>
        )}
        {info.notes.map((note, idx) => (
          <Text key={idx} as="span" size="xs" tone="soft">
            {note}
          </Text>
        ))}
      </AlertDescription>
    </Alert>
  )
}

export function AgriBipvDesalinationWorkbench() {
  const { data: session } = useSession()
  const accessToken = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<StudioTab>('agrivoltaics')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')

  // Tab 1: Agrivoltaics inputs & state
  const [cropType, setCropType] = useState<AgrivoltaicsCropType>('berries')
  const [dcCapacityKw, setDcCapacityKw] = useState<string>('850')
  const [rowPitchM, setRowPitchM] = useState<string>('6.5')
  const [landAreaHa, setLandAreaHa] = useState<string>('2.5')
  const [allowNegCurtailment, setAllowNegCurtailment] = useState<boolean>(false)
  const [agriResult, setAgriResult] = useState<AgrivoltaicsResponse | null>(null)
  const [agriLoading, setAgriLoading] = useState<boolean>(false)
  const [agriError, setAgriError] = useState<string | null>(null)

  // Tab 2: BIPV Smart Glazing inputs & state
  const [facadeAzimuthDeg, setFacadeAzimuthDeg] = useState<string>('205')
  const [bipvAreaM2, setBipvAreaM2] = useState<string>('220')
  const [windowAreaM2, setWindowAreaM2] = useState<string>('140')
  const [glazingMode, setGlazingMode] = useState<GlazingControlMode>('continuous')
  const [enforceGlare, setEnforceGlare] = useState<boolean>(true)
  const [bipvResult, setBipvResult] = useState<BipvSmartGlazingResponse | null>(null)
  const [bipvLoading, setBipvLoading] = useState<boolean>(false)
  const [bipvError, setBipvError] = useState<string | null>(null)

  // Tab 3: SWRO Desalination DR inputs & state
  const [feedSalinity, setFeedSalinity] = useState<string>('35')
  const [recoveryRatio, setRecoveryRatio] = useState<string>('0.45')
  const [erdEfficiency, setErdEfficiency] = useState<string>('0.96')
  const [tankCapacityM3, setTankCapacityM3] = useState<string>('3600')
  const [swroResult, setSwroResult] = useState<SwroDesalinationResponse | null>(null)
  const [swroLoading, setSwroLoading] = useState<boolean>(false)
  const [swroError, setSwroError] = useState<string | null>(null)

  const agriAbortRef = useRef<AbortController | null>(null)
  const bipvAbortRef = useRef<AbortController | null>(null)
  const swroAbortRef = useRef<AbortController | null>(null)

  const parsedEnvId = useMemo((): number | undefined => {
    if (selectedEnvId === 'none') return undefined
    const parsed = Number.parseInt(selectedEnvId, 10)
    return Number.isInteger(parsed) && parsed > 0 ? parsed : undefined
  }, [selectedEnvId])

  // Load owned environments for optional DB hydration
  useEffect(() => {
    if (!accessToken) return
    let cancelled = false
    getEnvironments(accessToken)
      .then((list) => {
        if (!cancelled) setEnvironments(list)
      })
      .catch(() => {
        if (!cancelled) showEnvironmentsFailed()
      })
    return () => {
      cancelled = true
    }
  }, [accessToken])

  const runAgrivoltaics = useCallback(
    async (signal?: AbortSignal) => {
      if (!accessToken) return
      agriAbortRef.current?.abort()
      const controller = signal ? null : new AbortController()
      if (controller) agriAbortRef.current = controller
      const effectiveSignal = signal ?? controller?.signal

      setAgriLoading(true)
      setAgriError(null)
      try {
        const dcKw = Number.parseFloat(dcCapacityKw)
        const pitchM = Number.parseFloat(rowPitchM)
        const areaHa = Number.parseFloat(landAreaHa)
        const payload = buildAgrivoltaicsPreset({
          environment_id: parsedEnvId,
          crop_type: cropType,
          dc_capacity_kw: Number.isFinite(dcKw) && dcKw > 0 ? dcKw : 850,
          row_pitch_m: Number.isFinite(pitchM) && pitchM > 2.5 ? pitchM : 6.5,
          land_area_ha: Number.isFinite(areaHa) && areaHa > 0 ? areaHa : 2.5,
          allow_negative_price_curtailment: allowNegCurtailment,
        })
        const res = await evaluateAgrivoltaics(accessToken, payload, effectiveSignal)
        if (!effectiveSignal?.aborted) {
          setAgriResult(res)
        }
      } catch (err) {
        if (effectiveSignal?.aborted) return
        setAgriError(err instanceof Error ? err.message : 'Agrivoltaics evaluation failed')
      } finally {
        if (!effectiveSignal?.aborted) {
          setAgriLoading(false)
        }
      }
    },
    [accessToken, parsedEnvId, cropType, dcCapacityKw, rowPitchM, landAreaHa, allowNegCurtailment],
  )

  const runBipv = useCallback(
    async (signal?: AbortSignal) => {
      if (!accessToken) return
      bipvAbortRef.current?.abort()
      const controller = signal ? null : new AbortController()
      if (controller) bipvAbortRef.current = controller
      const effectiveSignal = signal ?? controller?.signal

      setBipvLoading(true)
      setBipvError(null)
      try {
        const az = Number.parseFloat(facadeAzimuthDeg)
        const bipvA = Number.parseFloat(bipvAreaM2)
        const winA = Number.parseFloat(windowAreaM2)
        const payload = buildBipvSmartGlazingPreset({
          environment_id: parsedEnvId,
          facade_azimuth_deg: Number.isFinite(az) && az >= 0 && az <= 360 ? az : 205,
          bipv_area_m2: Number.isFinite(bipvA) && bipvA >= 0 ? bipvA : 220,
          window_area_m2: Number.isFinite(winA) && winA >= 0 ? winA : 140,
          glazing_control_mode: glazingMode,
          enforce_glare_limit: enforceGlare,
        })
        const res = await evaluateBipvSmartGlazing(accessToken, payload, effectiveSignal)
        if (!effectiveSignal?.aborted) {
          setBipvResult(res)
        }
      } catch (err) {
        if (effectiveSignal?.aborted) return
        setBipvError(err instanceof Error ? err.message : 'BIPV smart-glazing simulation failed')
      } finally {
        if (!effectiveSignal?.aborted) {
          setBipvLoading(false)
        }
      }
    },
    [accessToken, parsedEnvId, facadeAzimuthDeg, bipvAreaM2, windowAreaM2, glazingMode, enforceGlare],
  )

  const runSwro = useCallback(
    async (signal?: AbortSignal) => {
      if (!accessToken) return
      swroAbortRef.current?.abort()
      const controller = signal ? null : new AbortController()
      if (controller) swroAbortRef.current = controller
      const effectiveSignal = signal ?? controller?.signal

      setSwroLoading(true)
      setSwroError(null)
      try {
        const sal = Number.parseFloat(feedSalinity)
        const rec = Number.parseFloat(recoveryRatio)
        const erd = Number.parseFloat(erdEfficiency)
        const tank = Number.parseFloat(tankCapacityM3)
        const safeTank = Number.isFinite(tank) && tank >= 1200 ? tank : 3600
        const payload = buildSwroDesalinationPreset({
          environment_id: parsedEnvId,
          tank_capacity_m3: safeTank,
          fire_reserve_m3: Math.min(600, safeTank * 0.2),
          initial_tank_volume_m3: safeTank * 0.5,
          terminal_volume_min_m3: safeTank * 0.5,
          terminal_volume_max_m3: safeTank,
          membrane_physics: {
            feed_salinity_g_per_l: Number.isFinite(sal) && sal >= 1 && sal <= 60 ? sal : 35,
            recovery_ratio: Number.isFinite(rec) && rec > 0.2 && rec < 0.65 ? rec : 0.45,
            erd_efficiency: Number.isFinite(erd) && erd >= 0.8 && erd <= 0.98 ? erd : 0.96,
          },
        })
        const res = await evaluateSwroDesalination(accessToken, payload, effectiveSignal)
        if (!effectiveSignal?.aborted) {
          setSwroResult(res)
        }
      } catch (err) {
        if (effectiveSignal?.aborted) return
        setSwroError(err instanceof Error ? err.message : 'SWRO desalination optimization failed')
      } finally {
        if (!effectiveSignal?.aborted) {
          setSwroLoading(false)
        }
      }
    },
    [accessToken, parsedEnvId, feedSalinity, recoveryRatio, erdEfficiency, tankCapacityM3],
  )

  // StrictMode-safe auto-evaluation for active tab on token / environment change
  useEffect(() => {
    if (!accessToken) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      if (controller.signal.aborted) return
      if (activeTab === 'agrivoltaics') {
        void runAgrivoltaics(controller.signal)
      } else if (activeTab === 'bipv') {
        void runBipv(controller.signal)
      } else {
        void runSwro(controller.signal)
      }
    }, 0)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
    // Only auto-trigger on tab switch, session ready, or environment selection change
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accessToken, activeTab, parsedEnvId])

  // ─── ECharts Options ────────────────────────────────────────────────────

  const agriTimeseriesOption = useMemo<EChartsOption>(() => {
    const coOpt = agriResult?.strategies.crop_aware_co_optimized
    const pvOnly = agriResult?.strategies.pv_only_tracking
    const steps = coOpt?.p_ac_kw?.length ?? 0
    const labels = Array.from({ length: steps }, (_, i) => `H${i + 1}`)
    const preset = buildAgrivoltaicsPreset()

    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.softColor } },
      grid: { top: 28, left: 56, right: 56, bottom: 48 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: [
        {
          type: 'value',
          name: 'AC Power (kW)',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'EPEX (€/MWh)',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Co-Optimized AC (kW)',
          type: 'line',
          smooth: true,
          showSymbol: false,
          data: coOpt?.p_ac_kw ?? [],
          lineStyle: { color: chartTheme.status.emerald, width: 2.5 },
          itemStyle: { color: chartTheme.status.emerald },
        },
        {
          name: 'PV-Only Tracking AC (kW)',
          type: 'line',
          smooth: true,
          showSymbol: false,
          data: pvOnly?.p_ac_kw ?? [],
          lineStyle: { color: chartTheme.node.pv, width: 2, type: 'dashed' },
          itemStyle: { color: chartTheme.node.pv },
        },
        {
          name: 'EPEX Spot (€/MWh)',
          type: 'bar',
          yAxisIndex: 1,
          data: preset.epex_price_eur_per_mwh.slice(0, steps),
          itemStyle: { color: chartTheme.node.grid, opacity: 0.25 },
        },
      ],
    }
  }, [agriResult, chartTheme])

  const agriStrategyBarOption = useMemo<EChartsOption>(() => {
    const fixed = agriResult?.strategies.fixed_tilt_baseline
    const pvOnly = agriResult?.strategies.pv_only_tracking
    const coOpt = agriResult?.strategies.crop_aware_co_optimized
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0, textStyle: { color: chartTheme.softColor } },
      grid: { top: 24, left: 56, right: 20, bottom: 48 },
      xAxis: {
        type: 'category',
        data: ['Fixed Tilt', 'PV-Only Tracking', 'Crop-Aware Co-Opt'],
        axisLabel: { color: chartTheme.axisColor },
      },
      yAxis: {
        type: 'value',
        name: 'Value (€)',
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'PV Revenue (€)',
          type: 'bar',
          stack: 'value',
          data: [
            Number((fixed?.pv_revenue_eur ?? 0).toFixed(2)),
            Number((pvOnly?.pv_revenue_eur ?? 0).toFixed(2)),
            Number((coOpt?.pv_revenue_eur ?? 0).toFixed(2)),
          ],
          itemStyle: { color: chartTheme.node.pv },
        },
        {
          name: 'Crop Revenue (€)',
          type: 'bar',
          stack: 'value',
          data: [
            Number((fixed?.crop_revenue_eur ?? 0).toFixed(2)),
            Number((pvOnly?.crop_revenue_eur ?? 0).toFixed(2)),
            Number((coOpt?.crop_revenue_eur ?? 0).toFixed(2)),
          ],
          itemStyle: { color: chartTheme.status.emerald },
        },
        {
          name: 'Water Savings (€)',
          type: 'bar',
          stack: 'value',
          data: [
            Number((fixed?.water_savings_eur ?? 0).toFixed(2)),
            Number((pvOnly?.water_savings_eur ?? 0).toFixed(2)),
            Number((coOpt?.water_savings_eur ?? 0).toFixed(2)),
          ],
          itemStyle: { color: chartTheme.status.cyan },
        },
      ],
    }
  }, [agriResult, chartTheme])

  const bipvDispatchOption = useMemo<EChartsOption>(() => {
    const ts = bipvResult?.timeseries
    const n = ts?.bipv_ac_kw?.length ?? 0
    const hours = Array.from({ length: n }, (_, i) => `${String(i).padStart(2, '0')}:00`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.softColor } },
      grid: { top: 28, left: 56, right: 56, bottom: 48 },
      xAxis: {
        type: 'category',
        data: hours,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Power (kW)',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'SHGC',
          min: 0,
          max: 0.7,
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'BIPV AC Output (kW)',
          type: 'line',
          smooth: true,
          showSymbol: false,
          data: ts?.bipv_ac_kw ?? [],
          lineStyle: { color: chartTheme.node.pv, width: 2.5 },
          itemStyle: { color: chartTheme.node.pv },
        },
        {
          name: 'Optimized Grid Import (kW)',
          type: 'line',
          smooth: true,
          showSymbol: false,
          data: ts?.optimized_grid_import_kw ?? [],
          lineStyle: { color: chartTheme.status.blue, width: 2 },
          itemStyle: { color: chartTheme.status.blue },
        },
        {
          name: 'Solar Heat Gain (kW)',
          type: 'bar',
          data: ts?.optimized_solar_heat_gain_kw ?? [],
          itemStyle: { color: chartTheme.status.orange, opacity: 0.35 },
        },
        {
          name: 'Effective SHGC',
          type: 'line',
          step: 'middle',
          yAxisIndex: 1,
          showSymbol: false,
          data: ts?.optimized_shgc ?? [],
          lineStyle: { color: chartTheme.status.cyan, width: 2 },
          itemStyle: { color: chartTheme.status.cyan },
        },
      ],
    }
  }, [bipvResult, chartTheme])

  const bipvThermalOption = useMemo<EChartsOption>(() => {
    const ts = bipvResult?.timeseries
    const n = ts?.optimized_indoor_temp_c?.length ?? 0
    const hours = Array.from({ length: n }, (_, i) => `${String(i).padStart(2, '0')}:00`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.softColor } },
      grid: { top: 28, left: 56, right: 56, bottom: 48 },
      xAxis: {
        type: 'category',
        data: hours,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Cooling (kWth)',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'Indoor Temp (°C)',
          min: 19,
          max: 26,
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Baseline Cooling (kWth)',
          type: 'bar',
          data: ts?.baseline_q_cool_kw ?? [],
          itemStyle: { color: chartTheme.status.pink, opacity: 0.45 },
        },
        {
          name: 'Optimized Cooling (kWth)',
          type: 'bar',
          data: ts?.optimized_q_cool_kw ?? [],
          itemStyle: { color: chartTheme.status.blue, opacity: 0.75 },
        },
        {
          name: 'Optimized Indoor Temp (°C)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          showSymbol: false,
          data: ts?.optimized_indoor_temp_c ?? [],
          lineStyle: { color: chartTheme.status.emerald, width: 2.5 },
          itemStyle: { color: chartTheme.status.emerald },
        },
        {
          name: 'Baseline Indoor Temp (°C)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          showSymbol: false,
          data: ts?.baseline_indoor_temp_c ?? [],
          lineStyle: { color: chartTheme.status.gray, width: 1.5, type: 'dashed' },
          itemStyle: { color: chartTheme.status.gray },
        },
      ],
    }
  }, [bipvResult, chartTheme])

  const swroDispatchOption = useMemo<EChartsOption>(() => {
    const disp = swroResult?.dispatch
    const n = disp?.permeate_production_m3?.length ?? 0
    const hours = Array.from({ length: n }, (_, i) => `${String(i).padStart(2, '0')}:00`)
    const preset = buildSwroDesalinationPreset()
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.softColor } },
      grid: { top: 28, left: 60, right: 60, bottom: 48 },
      xAxis: {
        type: 'category',
        data: hours,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Flow (m³/h)',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'Tank Volume (m³)',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Permeate Production (m³/h)',
          type: 'bar',
          data: disp?.permeate_production_m3 ?? [],
          itemStyle: { color: chartTheme.status.cyan, opacity: 0.75 },
        },
        {
          name: 'Water Demand (m³/h)',
          type: 'line',
          smooth: true,
          showSymbol: false,
          data: preset.water_demand_m3.slice(0, n),
          lineStyle: { color: chartTheme.status.orange, width: 2, type: 'dashed' },
          itemStyle: { color: chartTheme.status.orange },
        },
        {
          name: 'Tank Volume (m³)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          showSymbol: false,
          data: (disp?.tank_volume_m3 ?? []).slice(0, n),
          lineStyle: { color: chartTheme.status.blue, width: 2.5 },
          itemStyle: { color: chartTheme.status.blue },
        },
      ],
    }
  }, [swroResult, chartTheme])

  const swroLcowOption = useMemo<EChartsOption>(() => {
    const base = swroResult?.economics.lcow_baseline
    const opt = swroResult?.economics.lcow_optimized
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0, textStyle: { color: chartTheme.softColor } },
      grid: { top: 24, left: 60, right: 20, bottom: 48 },
      xAxis: {
        type: 'category',
        data: ['Baseline SWRO', 'DR-Optimized SWRO'],
        axisLabel: { color: chartTheme.axisColor },
      },
      yAxis: {
        type: 'value',
        name: 'LCOW (€/m³)',
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'Electricity',
          type: 'bar',
          stack: 'lcow',
          data: [
            Number((base?.electricity_eur_per_m3 ?? 0).toFixed(4)),
            Number((opt?.electricity_eur_per_m3 ?? 0).toFixed(4)),
          ],
          itemStyle: { color: chartTheme.node.pv },
        },
        {
          name: 'Chemicals & Membrane VOM',
          type: 'bar',
          stack: 'lcow',
          data: [
            Number((base?.chemicals_membrane_vom_eur_per_m3 ?? 0).toFixed(4)),
            Number((opt?.chemicals_membrane_vom_eur_per_m3 ?? 0).toFixed(4)),
          ],
          itemStyle: { color: chartTheme.status.cyan },
        },
        {
          name: 'CAPEX',
          type: 'bar',
          stack: 'lcow',
          data: [
            Number((base?.capex_eur_per_m3 ?? 0).toFixed(4)),
            Number((opt?.capex_eur_per_m3 ?? 0).toFixed(4)),
          ],
          itemStyle: { color: chartTheme.status.blue },
        },
        {
          name: 'Fixed O&M',
          type: 'bar',
          stack: 'lcow',
          data: [
            Number((base?.fixed_om_eur_per_m3 ?? 0).toFixed(4)),
            Number((opt?.fixed_om_eur_per_m3 ?? 0).toFixed(4)),
          ],
          itemStyle: { color: chartTheme.status.emerald },
        },
      ],
    }
  }, [swroResult, chartTheme])

  const isCurrentTabLoading =
    activeTab === 'agrivoltaics'
      ? agriLoading
      : activeTab === 'bipv'
        ? bipvLoading
        : swroLoading

  return (
    <DashboardPageShell
      header={
        <PageHeader
          eyebrow="Water-Food-Envelope Nexus"
          title="Agri, BIPV & Desalination Studio"
          description="Optimize agrivoltaic trackers, smart-glazing BIPV facades, and SWRO desalination demand response."
          icon={<SunWorkbenchIcon className="size-4" aria-hidden="true" />}
          badge={
            <Badge variant="info" data-testid="sample-scenario-badge">
              Sample scenario (labelled)
            </Badge>
          }
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <div className="w-56">
                <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                  <SelectTrigger aria-label="Hydrate from environment">
                    <SelectValue placeholder="Hydrate from environment" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="none">Sample scenario</SelectItem>
                    {environments.map((env) => (
                      <SelectItem key={env.id} value={String(env.id)}>
                        {env.name} ({env.country})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <Button
                type="button"
                variant="default"
                disabled={!accessToken || isCurrentTabLoading}
                onClick={() => {
                  if (activeTab === 'agrivoltaics') void runAgrivoltaics()
                  else if (activeTab === 'bipv') void runBipv()
                  else void runSwro()
                }}
              >
                {isCurrentTabLoading && <Spinner size="sm" aria-hidden="true" />}
                Re-run active model
              </Button>
            </div>
          }
        />
      }
    >
      <Tabs
        value={activeTab}
        onValueChange={(value) => setActiveTab(value as StudioTab)}
        className="flex flex-col gap-5"
      >
        <TabsList aria-label="Nexus simulation studios">
          <TabsTrigger value="agrivoltaics">Agrivoltaics Co-Optimization</TabsTrigger>
          <TabsTrigger value="bipv">BIPV Smart Glazing</TabsTrigger>
          <TabsTrigger value="swro">SWRO Desalination DR</TabsTrigger>
        </TabsList>

        {/* ─── TAB 1: AGRIVOLTAICS ─────────────────────────────────────── */}
        <TabsContent value="agrivoltaics" className="flex flex-col gap-5">
          <HydrationBanner info={agriResult?.hydrated_from_environment ?? null} />
          {agriError && (
            <Alert variant="danger">
              <AlertTitle>Agrivoltaics error</AlertTitle>
              <AlertDescription>{agriError}</AlertDescription>
            </Alert>
          )}

          <Card>
            <CardHeader>
              <CardTitle>Agrivoltaic Array &amp; Crop Parameters</CardTitle>
              <CardDescription>
                48-hour summer sample scenario with midday negative EPEX prices (-€35 to -€45/MWh) and bifacial tracker feathering.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Field>
                  <FieldLabel>Crop Preset</FieldLabel>
                  <Select
                    value={cropType}
                    onValueChange={(val) => setCropType(val as AgrivoltaicsCropType)}
                  >
                    <SelectTrigger aria-label="Crop preset">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="berries">Berries (shade tolerant)</SelectItem>
                      <SelectItem value="lettuce">Lettuce (shade tolerant)</SelectItem>
                      <SelectItem value="potato">Potato (moderate)</SelectItem>
                      <SelectItem value="wheat">Wheat (sun loving)</SelectItem>
                      <SelectItem value="maize">Maize (sun loving)</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>
                <Field>
                  <FieldLabel htmlFor="agri-dc-kw">DC Capacity (kW)</FieldLabel>
                  <Input
                    id="agri-dc-kw"
                    type="number"
                    min={50}
                    max={50000}
                    step={50}
                    value={dcCapacityKw}
                    onChange={(e) => setDcCapacityKw(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="agri-pitch">Row Pitch (m)</FieldLabel>
                  <Input
                    id="agri-pitch"
                    type="number"
                    min={3}
                    max={20}
                    step={0.5}
                    value={rowPitchM}
                    onChange={(e) => setRowPitchM(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="agri-area">Land Area (ha)</FieldLabel>
                  <Input
                    id="agri-area"
                    type="number"
                    min={0.5}
                    max={100}
                    step={0.5}
                    value={landAreaHa}
                    onChange={(e) => setLandAreaHa(e.target.value)}
                  />
                </Field>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-(--border-subtle) pt-3">
                <Switch
                  label="Curtail at negative EPEX"
                  checked={allowNegCurtailment}
                  onCheckedChange={setAllowNegCurtailment}
                />
                <Button
                  type="button"
                  size="sm"
                  disabled={!accessToken || agriLoading}
                  onClick={() => void runAgrivoltaics()}
                >
                  Run Co-Optimization
                </Button>
              </div>
            </CardContent>
          </Card>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="pt-4">
                <CardStat
                  label="Co-Optimized Dual Value"
                  value={fmtEur(agriResult?.comparison.co_optimized_total_value_eur)}
                  tone="success"
                  sublabel={
                    agriResult?.comparison.strict_dominance_over_baselines
                      ? 'Dominates both baselines'
                      : 'Check constraints'
                  }
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-4">
                <CardStat
                  label="Gain vs PV-Only Tracking"
                  value={`+${fmtEur(agriResult?.comparison.total_value_gain_vs_pv_only_eur)}`}
                  tone="success"
                  sublabel={`+${fmtEur(agriResult?.comparison.total_value_gain_vs_fixed_eur)} vs fixed tilt`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-4">
                <CardStat
                  label="Land Equivalent Ratio (LER)"
                  value={fmtNum(
                    agriResult?.strategies.crop_aware_co_optimized.land_equivalent_ratio,
                    3,
                  )}
                  tone="blue"
                  sublabel={
                    agriResult?.strategies.crop_aware_co_optimized.din_spec_91434_compliant
                      ? 'DIN SPEC 91434 compliant'
                      : 'Below DIN crop floor'
                  }
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-4">
                <CardStat
                  label="Negative-EPEX Revenue Saved"
                  value={fmtEur(agriResult?.comparison.negative_price_pv_revenue_saved_eur)}
                  tone="violet"
                  sublabel={`+${fmtNum(agriResult?.comparison.negative_price_extra_ground_par_kwh_m2, 2)} kWh/m² ground PAR`}
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Tracker AC Output vs EPEX Spot Price</CardTitle>
                <CardDescription>
                  Crop-aware feathering sheds negative-price export while raising under-panel PAR.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={agriTimeseriesOption} height={310} loading={agriLoading} />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Strategy Value Stack Comparison</CardTitle>
                <CardDescription>
                  Combined PV market revenue, crop harvest revenue, and irrigation water savings.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={agriStrategyBarOption} height={310} loading={agriLoading} />
              </CardContent>
            </Card>
          </div>

          {agriResult && (
            <Card>
              <CardHeader>
                <CardTitle>Agrivoltaic Strategy Breakdown</CardTitle>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Strategy</TableHead>
                      <TableHead>PV Energy (kWh)</TableHead>
                      <TableHead>PV Revenue (€)</TableHead>
                      <TableHead>Crop Yield Ratio</TableHead>
                      <TableHead>Water Saved (m³)</TableHead>
                      <TableHead>LER</TableHead>
                      <TableHead>Total Value (€)</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(
                      [
                        ['Fixed-Tilt Baseline', agriResult.strategies.fixed_tilt_baseline],
                        ['PV-Only Tracking', agriResult.strategies.pv_only_tracking],
                        ['Crop-Aware Co-Optimized', agriResult.strategies.crop_aware_co_optimized],
                      ] as const
                    ).map(([label, row]) => (
                      <TableRow key={row.strategy}>
                        <TableCell className="font-medium">{label}</TableCell>
                        <TableCell>{fmtNum(row.pv_energy_kwh, 1)}</TableCell>
                        <TableCell>{fmtEur(row.pv_revenue_eur)}</TableCell>
                        <TableCell>{fmtNum(row.crop_yield_ratio * 100, 1)}%</TableCell>
                        <TableCell>{fmtNum(row.water_saved_m3, 1)}</TableCell>
                        <TableCell>{fmtNum(row.land_equivalent_ratio, 3)}</TableCell>
                        <TableCell className="font-semibold">{fmtEur(row.total_value_eur)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}
        </TabsContent>

        {/* ─── TAB 2: BIPV SMART GLAZING ───────────────────────────────── */}
        <TabsContent value="bipv" className="flex flex-col gap-5">
          <HydrationBanner info={bipvResult?.hydrated_from_environment ?? null} />
          {bipvError && (
            <Alert variant="danger">
              <AlertTitle>BIPV smart-glazing error</AlertTitle>
              <AlertDescription>{bipvError}</AlertDescription>
            </Alert>
          )}

          <Card>
            <CardHeader>
              <CardTitle>Vertical BIPV Facade &amp; Electrochromic Glazing Controls</CardTitle>
              <CardDescription>
                24-hour summer commercial zone (51.44°N) with Perez (1990) facade irradiance and dynamic tint optimization.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Field>
                <FieldLabel htmlFor="bipv-az">Facade Azimuth (°)</FieldLabel>
                <Input
                  id="bipv-az"
                  type="number"
                  min={0}
                  max={360}
                  step={5}
                  value={facadeAzimuthDeg}
                  onChange={(e) => setFacadeAzimuthDeg(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="bipv-area">BIPV Area (m²)</FieldLabel>
                <Input
                  id="bipv-area"
                  type="number"
                  min={20}
                  max={2000}
                  step={10}
                  value={bipvAreaM2}
                  onChange={(e) => setBipvAreaM2(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="bipv-win">Window Area (m²)</FieldLabel>
                <Input
                  id="bipv-win"
                  type="number"
                  min={10}
                  max={1000}
                  step={10}
                  value={windowAreaM2}
                  onChange={(e) => setWindowAreaM2(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel>Glazing Mode</FieldLabel>
                <Select
                  value={glazingMode}
                  onValueChange={(val) => setGlazingMode(val as GlazingControlMode)}
                >
                  <SelectTrigger aria-label="Glazing control mode">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="continuous">Continuous tint</SelectItem>
                    <SelectItem value="discrete">Discrete EC states</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <div className="flex flex-col justify-between gap-2 pt-1">
                <Switch
                  label="Enforce glare limit"
                  checked={enforceGlare}
                  onCheckedChange={setEnforceGlare}
                />
                <Button
                  type="button"
                  size="sm"
                  disabled={!accessToken || bipvLoading}
                  onClick={() => void runBipv()}
                >
                  Run Co-Simulation
                </Button>
              </div>
            </CardContent>
          </Card>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="pt-4">
                <CardStat
                  label="Net Electricity Bill Savings"
                  value={fmtEur(bipvResult?.kpis.net_electricity_bill_savings_eur)}
                  delta={
                    bipvResult
                      ? Number(bipvResult.kpis.net_electricity_bill_savings_pct.toFixed(1))
                      : undefined
                  }
                  tone="success"
                  sublabel={`Total savings ${fmtEur(bipvResult?.kpis.net_total_cost_savings_eur)}`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-4">
                <CardStat
                  label="BIPV Facade Generation"
                  value={fmtNum(bipvResult?.kpis.bipv_generation_kwh, 1)}
                  unit="kWh"
                  tone="yellow"
                  sublabel={`Self-consumption ${fmtNum((bipvResult?.kpis.self_consumption_ratio ?? 0) * 100, 1)}%`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-4">
                <CardStat
                  label="Glare Hours Eliminated"
                  value={fmtNum(bipvResult?.kpis.glare_hours_eliminated, 1)}
                  unit="h"
                  tone="blue"
                  sublabel={`${fmtNum(bipvResult?.kpis.glare_reduction_pct, 1)}% glare reduction`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-4">
                <CardStat
                  label="CO₂ Emissions Reduced"
                  value={fmtNum(bipvResult?.kpis.co2_reduction_kg, 1)}
                  unit="kg"
                  tone="success"
                  sublabel={`${fmtNum(bipvResult?.kpis.co2_reduction_pct, 1)}% vs clear static glazing`}
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>BIPV Output, Grid Import &amp; Dynamic SHGC</CardTitle>
                <CardDescription>
                  Electrochromic tinting cuts afternoon solar heat gain while BIPV offsets peak import.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={bipvDispatchOption} height={310} loading={bipvLoading} />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Zone Cooling Load &amp; Thermal Comfort</CardTitle>
                <CardDescription>
                  Baseline clear glass vs co-optimized thermal mass pre-cooling and smart tinting.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={bipvThermalOption} height={310} loading={bipvLoading} />
              </CardContent>
            </Card>
          </div>

          {bipvResult && (
            <Card>
              <CardHeader>
                <CardTitle>Electrochromic Tint Duty &amp; Solver Diagnostics</CardTitle>
              </CardHeader>
              <CardContent className="flex flex-wrap items-center gap-3">
                {Object.entries(bipvResult.optimized.glazing_state_hours).map(([state, hrs]) => (
                  <Badge key={state} variant="neutral">
                    {state}: {fmtNum(hrs, 1)} h
                  </Badge>
                ))}
                <Badge variant="success">
                  Parity error: {bipvResult.diagnostics.dispatch_economics_parity_error_eur.toExponential(1)} €
                </Badge>
                <Badge variant="success">
                  Thermal balance error: {bipvResult.diagnostics.max_thermal_balance_error_c.toExponential(1)} °C
                </Badge>
                <Badge variant="success">
                  BIPV balance error: {bipvResult.diagnostics.bipv_energy_balance_error_kwh.toExponential(1)} kWh
                </Badge>
              </CardContent>
            </Card>
          )}
        </TabsContent>

        {/* ─── TAB 3: SWRO DESALINATION DR ─────────────────────────────── */}
        <TabsContent value="swro" className="flex flex-col gap-5">
          <HydrationBanner info={swroResult?.hydrated_from_environment ?? null} />
          {swroError && (
            <Alert variant="danger">
              <AlertTitle>SWRO desalination error</AlertTitle>
              <AlertDescription>{swroError}</AlertDescription>
            </Alert>
          )}

          <Card>
            <CardHeader>
              <CardTitle>SWRO Membrane Physics &amp; Potable Tank Parameters</CardTitle>
              <CardDescription>
                24-hour coastal municipal plant with isobaric PX-ERD recovery, solar PV coupling, and TOU arbitrage.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Field>
                <FieldLabel htmlFor="swro-salinity">Feed Salinity (g/L)</FieldLabel>
                <Input
                  id="swro-salinity"
                  type="number"
                  min={10}
                  max={55}
                  step={1}
                  value={feedSalinity}
                  onChange={(e) => setFeedSalinity(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="swro-recovery">Recovery Ratio (0.21–0.64)</FieldLabel>
                <Input
                  id="swro-recovery"
                  type="number"
                  min={0.25}
                  max={0.6}
                  step={0.01}
                  value={recoveryRatio}
                  onChange={(e) => setRecoveryRatio(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="swro-erd">PX-ERD Efficiency (0.80–0.98)</FieldLabel>
                <Input
                  id="swro-erd"
                  type="number"
                  min={0.8}
                  max={0.98}
                  step={0.01}
                  value={erdEfficiency}
                  onChange={(e) => setErdEfficiency(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="swro-tank">Potable Tank (m³)</FieldLabel>
                <Input
                  id="swro-tank"
                  type="number"
                  min={1500}
                  max={20000}
                  step={200}
                  value={tankCapacityM3}
                  onChange={(e) => setTankCapacityM3(e.target.value)}
                />
              </Field>
              <div className="flex items-end">
                <Button
                  type="button"
                  size="sm"
                  className="w-full"
                  disabled={!accessToken || swroLoading}
                  onClick={() => void runSwro()}
                >
                  Run DR Optimization
                </Button>
              </div>
            </CardContent>
          </Card>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="pt-4">
                <CardStat
                  label="Total Operating Savings"
                  value={fmtEur(swroResult?.economics.total_cost_savings_eur)}
                  delta={
                    swroResult
                      ? Number(swroResult.economics.total_cost_savings_pct.toFixed(1))
                      : undefined
                  }
                  tone="success"
                  sublabel={`Electricity savings ${fmtNum(swroResult?.economics.electricity_cost_savings_pct, 1)}%`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-4">
                <CardStat
                  label="Optimized LCOW"
                  value={fmtEur(swroResult?.economics.lcow_optimized.total_eur_per_m3, 3)}
                  unit="/m³"
                  tone="blue"
                  sublabel={`-${fmtEur(swroResult?.economics.lcow_reduction_eur_per_m3, 3)}/m³ (-${fmtNum(swroResult?.economics.lcow_reduction_pct, 1)}%)`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-4">
                <CardStat
                  label="PV Self-Consumption Uplift"
                  value={`+${fmtNum(swroResult?.economics.pv_self_consumption_uplift_kwh, 0)}`}
                  unit="kWh"
                  tone="yellow"
                  sublabel={`+${fmtNum(swroResult?.economics.pv_self_consumption_uplift_pct_points, 1)} pp vs baseline`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-4">
                <CardStat
                  label="Membrane SEC (with PX-ERD)"
                  value={fmtNum(swroResult?.membrane_physics?.sec_total_kwh_per_m3, 2)}
                  unit="kWh/m³"
                  tone="success"
                  sublabel={
                    swroResult?.membrane_physics?.brine_compliant
                      ? `Brine ${fmtNum(swroResult.membrane_physics.brine_salinity_g_per_l, 1)} g/L (compliant)`
                      : 'Check brine outfall limit'
                  }
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>SWRO Permeate Dispatch &amp; Potable Tank Buffer</CardTitle>
                <CardDescription>
                  Shifts desalination production into low-tariff and solar-peak hours while holding fire reserve.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={swroDispatchOption} height={310} loading={swroLoading} />
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Levelized Cost of Water (LCOW) Breakdown</CardTitle>
                <CardDescription>
                  Additive EUR/m³ comparison between demand-following baseline and flexible DR dispatch.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={swroLcowOption} height={310} loading={swroLoading} />
              </CardContent>
            </Card>
          </div>

          {swroResult?.membrane_physics && (
            <Card>
              <CardHeader>
                <CardTitle>SWRO Membrane Thermodynamics &amp; Outfall Compliance</CardTitle>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Metric</TableHead>
                      <TableHead>Value</TableHead>
                      <TableHead>Metric</TableHead>
                      <TableHead>Value</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    <TableRow>
                      <TableCell>Feed Osmotic Pressure</TableCell>
                      <TableCell>{fmtNum(swroResult.membrane_physics.feed_osmotic_pressure_bar, 2)} bar</TableCell>
                      <TableCell>High-Pressure Feed</TableCell>
                      <TableCell>{fmtNum(swroResult.membrane_physics.feed_pressure_bar, 2)} bar</TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>PX-ERD Energy Savings</TableCell>
                      <TableCell>
                        {fmtNum(swroResult.membrane_physics.erd_energy_savings_kwh_per_m3, 2)} kWh/m³ (
                        {fmtNum(swroResult.membrane_physics.erd_energy_savings_pct, 1)}%)
                      </TableCell>
                      <TableCell>Second-Law RO Efficiency</TableCell>
                      <TableCell>{fmtNum(swroResult.membrane_physics.second_law_ro_efficiency * 100, 1)}%</TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>Brine Outfall Salinity</TableCell>
                      <TableCell>
                        {fmtNum(swroResult.membrane_physics.brine_salinity_g_per_l, 2)} g/L (limit{' '}
                        {fmtNum(swroResult.membrane_physics.max_brine_salinity_g_per_l, 1)} g/L)
                      </TableCell>
                      <TableCell>Unserved Water Shortfall</TableCell>
                      <TableCell>{fmtNum(swroResult.dispatch.total_unserved_m3, 3)} m³</TableCell>
                    </TableRow>
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
