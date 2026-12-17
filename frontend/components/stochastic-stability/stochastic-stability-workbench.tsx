'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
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
  Field,
  FieldLabel,
  Input,
  OptimizationAlgorithmsIcon,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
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
import { getEnvironments, type Environment } from '@/lib/api/environments'
import {
  runFbmcZonal,
  runGridFormingBess,
  runStochasticCvar,
  type EnvironmentHydrationMetadata,
  type FbmcPeriodInput,
  type FbmcZonalRequest,
  type FbmcZonalResponse,
  type GridFormingBessRequest,
  type GridFormingBessResponse,
  type StochasticCvarRequest,
  type StochasticCvarResponse,
} from '@/lib/api/stochastic-stability'

type StudioTab = 'stochastic' | 'gfm' | 'fbmc'
type StochasticPresetId = 'nl-solar-wind' | 'winter-spike'
type GfmPresetId = 'nordic-weak-grid' | 'high-res-bus'
type FbmcPresetId = 'core-nl-be-de' | 'wind-export-stress'

const STANDALONE_ENV_VALUE = '__standalone__'

function fmtNumber(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function fmtSignedEur(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  const sign = value > 0 ? '+' : ''
  return `${sign}€${fmtNumber(value, digits)}`
}

function parseFiniteInput(raw: string, fallback: number, min?: number, max?: number): number {
  const parsed = Number.parseFloat(raw)
  if (!Number.isFinite(parsed)) return fallback
  let clamped = parsed
  if (min !== undefined) clamped = Math.max(min, clamped)
  if (max !== undefined) clamped = Math.min(max, clamped)
  return clamped
}

function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === 'AbortError'
}

// ─── Labelled Sample Presets ─────────────────────────────────────────────────

function buildStochasticPayload(
  preset: StochasticPresetId,
  params: {
    riskAversion: number
    cvarAlpha: number
    batteryCapacityKwh: number
    batteryPowerKw: number
    environmentId: number | null
  },
): StochasticCvarRequest {
  const isSpike = preset === 'winter-spike'
  const daImp = isSpike
    ? [0.11, 0.10, 0.12, 0.18, 0.28, 0.34, 0.31, 0.25, 0.22, 0.29, 0.36, 0.24]
    : [0.08, 0.07, 0.09, 0.14, 0.21, 0.24, 0.19, 0.15, 0.17, 0.25, 0.28, 0.18]
  const daExp = daImp.map((p) => Number((p * 0.82).toFixed(4)))

  const calmDef = daImp.map((p) => Number((p * 1.25).toFixed(4)))
  const calmSur = daExp.map((p) => Number((p * 0.72).toFixed(4)))
  const highDef = daImp.map((p) => Number((p * (isSpike ? 2.4 : 1.75)).toFixed(4)))
  const highSur = daExp.map((p) => Number((p * 0.55).toFixed(4)))
  const extremeDef = daImp.map((p) => Number((p * (isSpike ? 3.2 : 2.35)).toFixed(4)))
  const extremeSur = daExp.map((p) => Number((p * 0.42).toFixed(4)))

  const baseReq: StochasticCvarRequest = {
    dt_hours: 1.0,
    da_import_price_eur_per_kwh: daImp,
    da_export_price_eur_per_kwh: daExp,
    scenarios: [
      {
        scenario_id: 'high_solar_calm',
        probability: 0.35,
        demand_kw: [42, 40, 48, 62, 74, 78, 70, 65, 72, 82, 76, 58],
        pv_kw: [0, 6, 24, 52, 76, 84, 72, 48, 22, 6, 0, 0],
        imb_deficit_price_eur_per_kwh: calmDef,
        imb_surplus_price_eur_per_kwh: calmSur,
      },
      {
        scenario_id: 'expected_mixed',
        probability: 0.35,
        demand_kw: [52, 50, 60, 78, 92, 96, 86, 80, 90, 102, 94, 72],
        pv_kw: [0, 4, 14, 30, 44, 48, 40, 26, 12, 3, 0, 0],
        imb_deficit_price_eur_per_kwh: calmDef,
        imb_surplus_price_eur_per_kwh: calmSur,
      },
      {
        scenario_id: 'overcast_cold',
        probability: 0.20,
        demand_kw: [64, 62, 76, 98, 118, 124, 110, 102, 116, 132, 120, 90],
        pv_kw: [0, 2, 6, 12, 18, 20, 16, 10, 4, 1, 0, 0],
        imb_deficit_price_eur_per_kwh: highDef,
        imb_surplus_price_eur_per_kwh: highSur,
      },
      {
        scenario_id: 'tail_price_spike',
        probability: 0.10,
        demand_kw: [76, 78, 96, 128, 152, 162, 144, 134, 150, 168, 154, 114],
        pv_kw: [0, 1, 3, 6, 8, 9, 7, 4, 2, 0, 0, 0],
        imb_deficit_price_eur_per_kwh: extremeDef,
        imb_surplus_price_eur_per_kwh: extremeSur,
      },
    ],
    risk_aversion: params.riskAversion,
    cvar_alpha: params.cvarAlpha,
    include_pareto_frontier: true,
    pareto_lambdas: [0.0, 0.25, 0.5, 0.75, 1.0],
  }

  if (params.environmentId !== null) {
    return {
      ...baseReq,
      environment_id: params.environmentId,
    }
  }

  return {
    ...baseReq,
    grid_import_limit_kw: 500.0,
    grid_export_limit_kw: 500.0,
    battery: {
      capacity_kwh: params.batteryCapacityKwh,
      max_charge_kw: params.batteryPowerKw,
      max_discharge_kw: params.batteryPowerKw,
      charge_efficiency: 0.95,
      discharge_efficiency: 0.95,
      soc_min_fraction: 0.1,
      soc_max_fraction: 0.9,
      initial_soc_fraction: 0.5,
      terminal_soc_mode: 'at_least_initial',
      degradation_eur_per_kwh: 0.02,
    },
  }
}

function buildGfmPayload(
  preset: GfmPresetId,
  params: {
    pRatedMw: number
    eCapacityMwh: number
    pHeadroomMw: number
    hVsmS: number
    tariffMwH: number
    tariffMvasH: number
    deltaPMw: number
    sScMva: number
    environmentId: number | null
  },
): GridFormingBessRequest {
  const prices =
    preset === 'high-res-bus'
      ? [
          28, 22, 18, 15, 24, 46, 84, 124, 138, 102, 54, 30, 20, 18, 36, 78, 135, 168,
          152, 118, 86, 60, 42, 32,
        ]
      : [
          42, 35, 30, 28, 34, 52, 82, 116, 128, 96, 68, 52, 44, 40, 54, 88, 134, 158,
          142, 114, 86, 64, 49, 43,
        ]

  const safeHeadroom = Math.min(params.pHeadroomMw, params.pRatedMw)

  const baseReq: GridFormingBessRequest = {
    prices_eur_per_mwh: prices,
    dt_hours: 1.0,
    h_vsm_s: params.hVsmS,
    eta_charge: 0.95,
    eta_discharge: 0.95,
    degradation_eur_per_mwh: 5.0,
    soc_min: 0.1,
    soc_max: 0.9,
    soc_init: 0.5,
    soc_reserve_lo: 0.1,
    soc_reserve_hi: 0.1,
    gfm_tariff_eur_per_mw_h: params.tariffMwH,
    gfm_tariff_eur_per_mvas_h: params.tariffMvasH,
    include_timeseries: true,
    frequency_event: {
      delta_p_mw: params.deltaPMw,
      s_sys_mva: preset === 'high-res-bus' ? 70.0 : 85.0,
      h_sys_s: preset === 'high-res-bus' ? 1.8 : 2.2,
      d_sys_pu: 1.0,
      k_gov_pu: 20.0,
      t_gov_s: 4.0,
      t_delay_gfl_s: 0.15,
      t_ramp_gfl_s: 0.25,
      dt_s: 0.02,
      duration_s: 8.0,
      rocof_limit_hz_per_s: 1.0,
      f_nadir_min_hz: 49.2,
      f_zenith_max_hz: 50.8,
      include_timeseries: true,
    },
    weak_grid: {
      s_sc_mva: params.sScMva,
      v_poc_kv: 20.0,
      x_over_r_ratio: 5.0,
      colocated_ibrs: [
        { p_mw: preset === 'high-res-bus' ? 8.0 : 5.0, interaction_factor: 0.65 },
      ],
      escr_target: 2.5,
    },
  }

  if (params.environmentId !== null) {
    return {
      ...baseReq,
      environment_id: params.environmentId,
    }
  }

  return {
    ...baseReq,
    p_rated_mw: params.pRatedMw,
    e_capacity_mwh: params.eCapacityMwh,
    p_headroom_mw: safeHeadroom,
  }
}

function buildFbmcPayload(
  preset: FbmcPresetId,
  params: {
    minramFraction: number
    fRefMw: number
    frmMw: number
    environmentId: number | null
  },
): FbmcZonalRequest {
  const isWindStress = preset === 'wind-export-stress'
  const periods: FbmcPeriodInput[] = Array.from({ length: 8 }, (_, idx) => {
    const deWind = (isWindStress ? 760 : 620) + idx * 35
    const nlDemand = 410 + (idx % 4) * 35
    const beDemand = 370 + ((idx + 1) % 4) * 30
    return {
      period_id: `H${String(idx + 8).padStart(2, '0')}`,
      zonal_bids: {
        DE: {
          supply: [
            { price_eur_mwh: isWindStress ? 12 : 22, quantity_mw: deWind },
            { price_eur_mwh: 56, quantity_mw: 420 },
          ],
          demand: [{ price_eur_mwh: 185, quantity_mw: 310 }],
        },
        NL: {
          supply: [
            { price_eur_mwh: 74, quantity_mw: 240 },
            { price_eur_mwh: 122, quantity_mw: 320 },
          ],
          demand: [{ price_eur_mwh: 205, quantity_mw: nlDemand }],
        },
        BE: {
          supply: [
            { price_eur_mwh: 88, quantity_mw: 190 },
            { price_eur_mwh: 148, quantity_mw: 340 },
          ],
          demand: [{ price_eur_mwh: 215, quantity_mw: beDemand }],
        },
      },
    }
  })

  return {
    environment_id: params.environmentId ?? undefined,
    zones: ['DE', 'NL', 'BE'],
    // Intentionally omit ram_mw so the engine derives RAM = F_max - F_ref - FRM + FAV cleanly.
    cnecs: [
      {
        cnec_id: 'CNEC_DE_NL_CORE',
        ptdf: { DE: 0.6, NL: -0.3, BE: -0.3 },
        f_max_mw: 500.0,
        f_ref_mw: params.fRefMw,
        frm_mw: params.frmMw,
        fav_mw: 0.0,
      },
      {
        cnec_id: 'CNEC_NL_BE_CORE',
        ptdf: { DE: 0.2, NL: 0.4, BE: -0.6 },
        f_max_mw: 420.0,
        f_ref_mw: Math.round(params.fRefMw * 0.55),
        frm_mw: Math.round(params.frmMw * 0.8),
        fav_mw: 0.0,
      },
    ],
    periods,
    mtu_hours: 1.0,
    minram_fraction: params.minramFraction,
    include_period_details: true,
  }
}

// ─── Provenance Banner ───────────────────────────────────────────────────────

function HydrationBanner({ metadata }: { metadata: EnvironmentHydrationMetadata | null }) {
  if (!metadata) return null
  return (
    <Alert variant="info" size="compact">
      <AlertTitle>
        Hydrated from environment: {metadata.environment_name} ({metadata.country})
      </AlertTitle>
      <AlertDescription>
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Badge variant="brand" size="xs">
            Env #{metadata.environment_id}
          </Badge>
          {metadata.hydrated_fields.map((field) => (
            <Badge key={field} variant="info" size="xs" mono>
              {field}
            </Badge>
          ))}
          {metadata.notes.map((note) => (
            <Text key={note} as="span" size="xs" tone="soft">
              {note}
            </Text>
          ))}
        </div>
      </AlertDescription>
    </Alert>
  )
}

// ─── Main Studio Workbench ───────────────────────────────────────────────────

export function StochasticStabilityWorkbench() {
  const { data: session } = useSession()
  const accessToken = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<StudioTab>('stochastic')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<number | null>(null)

  // Tab 1: Stochastic CVaR state
  const [stochPreset, setStochPreset] = useState<StochasticPresetId>('nl-solar-wind')
  const [riskAversionStr, setRiskAversionStr] = useState('0.50')
  const [cvarAlphaStr, setCvarAlphaStr] = useState('0.80')
  const [batteryCapacityKwhStr, setBatteryCapacityKwhStr] = useState('200')
  const [batteryPowerKwStr, setBatteryPowerKwStr] = useState('100')
  const [stochResult, setStochResult] = useState<StochasticCvarResponse | null>(null)
  const [stochLoading, setStochLoading] = useState(false)
  const [stochError, setStochError] = useState<string | null>(null)

  // Tab 2: Grid-Forming BESS state
  const [gfmPreset, setGfmPreset] = useState<GfmPresetId>('nordic-weak-grid')
  const [pRatedMwStr, setPRatedMwStr] = useState('10')
  const [eCapacityMwhStr, setECapacityMwhStr] = useState('20')
  const [pHeadroomMwStr, setPHeadroomMwStr] = useState('3')
  const [hVsmSStr, setHVsmSStr] = useState('6')
  const [tariffMwHStr, setTariffMwHStr] = useState('14')
  const [tariffMvasHStr, setTariffMvasHStr] = useState('1.8')
  const [deltaPMwStr, setDeltaPMwStr] = useState('-12')
  const [sScMvaStr, setSScMvaStr] = useState('14')
  const [gfmResult, setGfmResult] = useState<GridFormingBessResponse | null>(null)
  const [gfmLoading, setGfmLoading] = useState(false)
  const [gfmError, setGfmError] = useState<string | null>(null)

  // Tab 3: EU Core FBMC state
  const [fbmcPreset, setFbmcPreset] = useState<FbmcPresetId>('core-nl-be-de')
  const [minramStr, setMinramStr] = useState('0.70')
  const [fRefMwStr, setFRefMwStr] = useState('260')
  const [frmMwStr, setFrmMwStr] = useState('40')
  const [fbmcResult, setFbmcResult] = useState<FbmcZonalResponse | null>(null)
  const [fbmcLoading, setFbmcLoading] = useState(false)
  const [fbmcError, setFbmcError] = useState<string | null>(null)

  const initializedTabsRef = useRef<Record<StudioTab, boolean>>({
    stochastic: false,
    gfm: false,
    fbmc: false,
  })
  const activeControllersRef = useRef<Partial<Record<StudioTab, AbortController>>>({})

  // Load user's environments for optional DB hydration (StrictMode-safe).
  useEffect(() => {
    if (!accessToken) return
    let cancelled = false
    getEnvironments(accessToken)
      .then((list) => {
        if (!cancelled) setEnvironments(list)
      })
      .catch(() => {
        if (!cancelled) setEnvironments([])
      })
    return () => {
      cancelled = true
    }
  }, [accessToken])

  const executeStochastic = useCallback(
    async (signal?: AbortSignal) => {
      if (!accessToken) return
      setStochLoading(true)
      setStochError(null)
      try {
        const payload = buildStochasticPayload(stochPreset, {
          riskAversion: parseFiniteInput(riskAversionStr, 0.5, 0, 1),
          cvarAlpha: parseFiniteInput(cvarAlphaStr, 0.8, 0.5, 0.95),
          batteryCapacityKwh: parseFiniteInput(batteryCapacityKwhStr, 200, 0, 100_000),
          batteryPowerKw: parseFiniteInput(batteryPowerKwStr, 100, 0, 50_000),
          environmentId: selectedEnvId,
        })
        const data = await runStochasticCvar(accessToken, payload, { signal })
        if (!signal?.aborted) {
          setStochResult(data)
        }
      } catch (err) {
        if (!isAbortError(err) && !signal?.aborted) {
          setStochError(err instanceof Error ? err.message : 'Stochastic CVaR evaluation failed')
        }
      } finally {
        if (!signal?.aborted) {
          setStochLoading(false)
        }
      }
    },
    [
      accessToken,
      stochPreset,
      riskAversionStr,
      cvarAlphaStr,
      batteryCapacityKwhStr,
      batteryPowerKwStr,
      selectedEnvId,
    ],
  )

  const executeGfm = useCallback(
    async (signal?: AbortSignal) => {
      if (!accessToken) return
      setGfmLoading(true)
      setGfmError(null)
      try {
        const payload = buildGfmPayload(gfmPreset, {
          pRatedMw: parseFiniteInput(pRatedMwStr, 10, 0.1, 500),
          eCapacityMwh: parseFiniteInput(eCapacityMwhStr, 20, 0.1, 2000),
          pHeadroomMw: parseFiniteInput(pHeadroomMwStr, 3, 0, 500),
          hVsmS: parseFiniteInput(hVsmSStr, 6, 0, 25),
          tariffMwH: parseFiniteInput(tariffMwHStr, 14, 0, 1000),
          tariffMvasH: parseFiniteInput(tariffMvasHStr, 1.8, 0, 1000),
          deltaPMw: parseFiniteInput(deltaPMwStr, -12, -500, 500),
          sScMva: parseFiniteInput(sScMvaStr, 14, 1, 50_000),
          environmentId: selectedEnvId,
        })
        const data = await runGridFormingBess(accessToken, payload, { signal })
        if (!signal?.aborted) {
          setGfmResult(data)
        }
      } catch (err) {
        if (!isAbortError(err) && !signal?.aborted) {
          setGfmError(err instanceof Error ? err.message : 'Grid-Forming BESS evaluation failed')
        }
      } finally {
        if (!signal?.aborted) {
          setGfmLoading(false)
        }
      }
    },
    [
      accessToken,
      gfmPreset,
      pRatedMwStr,
      eCapacityMwhStr,
      pHeadroomMwStr,
      hVsmSStr,
      tariffMwHStr,
      tariffMvasHStr,
      deltaPMwStr,
      sScMvaStr,
      selectedEnvId,
    ],
  )

  const executeFbmc = useCallback(
    async (signal?: AbortSignal) => {
      if (!accessToken) return
      setFbmcLoading(true)
      setFbmcError(null)
      try {
        const payload = buildFbmcPayload(fbmcPreset, {
          minramFraction: parseFiniteInput(minramStr, 0.7, 0.1, 1.0),
          fRefMw: parseFiniteInput(fRefMwStr, 260, -500, 500),
          frmMw: parseFiniteInput(frmMwStr, 40, 0, 250),
          environmentId: selectedEnvId,
        })
        const data = await runFbmcZonal(accessToken, payload, { signal })
        if (!signal?.aborted) {
          setFbmcResult(data)
        }
      } catch (err) {
        if (!isAbortError(err) && !signal?.aborted) {
          setFbmcError(err instanceof Error ? err.message : 'FBMC zonal coupling evaluation failed')
        }
      } finally {
        if (!signal?.aborted) {
          setFbmcLoading(false)
        }
      }
    },
    [accessToken, fbmcPreset, minramStr, fRefMwStr, frmMwStr, selectedEnvId],
  )

  // StrictMode-safe auto-run when each tab is first entered with an active session token.
  useEffect(() => {
    if (!accessToken) return
    if (initializedTabsRef.current[activeTab]) return

    let cancelled = false
    const controller = new AbortController()
    activeControllersRef.current[activeTab] = controller

    const runner =
      activeTab === 'stochastic'
        ? executeStochastic
        : activeTab === 'gfm'
          ? executeGfm
          : executeFbmc

    runner(controller.signal).then(() => {
      if (!cancelled) {
        initializedTabsRef.current[activeTab] = true
      }
    })

    return () => {
      cancelled = true
      controller.abort()
    }
  }, [accessToken, activeTab, executeStochastic, executeGfm, executeFbmc])

  // Abort any in-flight manual requests on unmount.
  useEffect(() => {
    const controllers = activeControllersRef.current
    return () => {
      for (const ctrl of Object.values(controllers)) {
        ctrl?.abort()
      }
    }
  }, [])

  const handleManualRun = (tab: StudioTab) => {
    activeControllersRef.current[tab]?.abort()
    const controller = new AbortController()
    activeControllersRef.current[tab] = controller
    initializedTabsRef.current[tab] = true
    if (tab === 'stochastic') void executeStochastic(controller.signal)
    else if (tab === 'gfm') void executeGfm(controller.signal)
    else void executeFbmc(controller.signal)
  }

  // ─── Chart Options (ECharts + useChartTheme) ─────────────────────────────

  const paretoChartOption = useMemo<EChartsOption>(() => {
    const points = stochResult?.pareto_frontier?.points ?? []
    const activeLambda = stochResult?.risk_comparison.risk_aversion ?? 0.5
    const seriesData = points.map((pt) => ({
      value: [Number(pt.expected_cost_eur.toFixed(2)), Number(pt.cvar_eur.toFixed(2))],
      lambda: pt.risk_aversion,
      itemStyle:
        Math.abs(pt.risk_aversion - activeLambda) < 1e-3
          ? { color: chartTheme.accent, borderColor: chartTheme.textColor, borderWidth: 2 }
          : { color: chartTheme.series[0] },
      symbolSize: Math.abs(pt.risk_aversion - activeLambda) < 1e-3 ? 13 : 9,
    }))

    return {
      tooltip: {
        trigger: 'item',
        backgroundColor: chartTheme.tooltipBg,
        borderColor: chartTheme.tooltipBorder,
        textStyle: { color: chartTheme.tooltipText, fontFamily: chartTheme.monoFont },
        formatter: (params: unknown) => {
          const rec = params as { data?: { value?: [number, number]; lambda?: number } }
          const val = rec.data?.value
          const lam = rec.data?.lambda
          if (!val) return ''
          return `λ = ${fmtNumber(lam, 2)}<br/>Expected Cost: €${fmtNumber(val[0], 2)}<br/>CVaR: €${fmtNumber(val[1], 2)}`
        },
      },
      grid: { left: 64, right: 24, top: 24, bottom: 48 },
      xAxis: {
        type: 'value',
        name: 'Expected Cost (EUR)',
        nameLocation: 'middle',
        nameGap: 30,
        scale: true,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      yAxis: {
        type: 'value',
        name: 'Tail Risk CVaR (EUR)',
        scale: true,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'CVaR Pareto Frontier',
          type: 'line',
          smooth: false,
          lineStyle: { width: 2.5, color: chartTheme.series[0] },
          data: seriesData,
        },
      ],
    }
  }, [stochResult, chartTheme])

  const daCommitmentChartOption = useMemo<EChartsOption>(() => {
    const rpNet = stochResult?.dispatch.first_stage.da_net_kw ?? []
    const evNet = stochResult?.ev_first_stage.da_net_kw ?? []
    const labels = rpNet.map((_, idx) => `T${idx + 1}`)
    return {
      tooltip: {
        trigger: 'axis',
        backgroundColor: chartTheme.tooltipBg,
        borderColor: chartTheme.tooltipBorder,
        textStyle: { color: chartTheme.tooltipText, fontFamily: chartTheme.monoFont },
      },
      legend: {
        bottom: 0,
        textStyle: { color: chartTheme.axisColor },
      },
      grid: { left: 56, right: 20, top: 20, bottom: 42 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: {
        type: 'value',
        name: 'Net DA Commitment (kW)',
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'Risk-Averse RP (kW)',
          type: 'bar',
          data: rpNet.map((v) => Number(v.toFixed(2))),
          itemStyle: { color: chartTheme.accent },
        },
        {
          name: 'Deterministic EV (kW)',
          type: 'line',
          smooth: false,
          lineStyle: { width: 2, type: 'dashed', color: chartTheme.warning },
          itemStyle: { color: chartTheme.warning },
          data: evNet.map((v) => Number(v.toFixed(2))),
        },
      ],
    }
  }, [stochResult, chartTheme])

  const frequencyEventChartOption = useMemo<EChartsOption>(() => {
    const comp = gfmResult?.frequency_event_comparison
    const time = comp?.gfm.timeseries?.time_s ?? []
    const gfmFreq = comp?.gfm.timeseries?.frequency_hz ?? []
    const gflFreq = comp?.gfl.timeseries?.frequency_hz ?? []
    const noBessFreq = comp?.no_bess.timeseries?.frequency_hz ?? []
    // Subsample evenly to <= 200 points for crisp canvas rendering.
    const step = Math.max(1, Math.floor(time.length / 200))
    const sampledTime = time.filter((_, i) => i % step === 0).map((t) => `${t.toFixed(2)}s`)
    const sample = (arr: number[]) =>
      arr.filter((_, i) => i % step === 0).map((v) => Number(v.toFixed(4)))

    return {
      tooltip: {
        trigger: 'axis',
        backgroundColor: chartTheme.tooltipBg,
        borderColor: chartTheme.tooltipBorder,
        textStyle: { color: chartTheme.tooltipText, fontFamily: chartTheme.monoFont },
      },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { left: 60, right: 20, top: 20, bottom: 42 },
      xAxis: {
        type: 'category',
        data: sampledTime,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: {
        type: 'value',
        name: 'Frequency (Hz)',
        scale: true,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'GFM Virtual Synchronous',
          type: 'line',
          showSymbol: false,
          lineStyle: { width: 2.5, color: chartTheme.success },
          itemStyle: { color: chartTheme.success },
          data: sample(gfmFreq),
        },
        {
          name: 'GFL-FFR Baseline',
          type: 'line',
          showSymbol: false,
          lineStyle: { width: 2, color: chartTheme.warning },
          itemStyle: { color: chartTheme.warning },
          data: sample(gflFreq),
        },
        {
          name: 'No BESS',
          type: 'line',
          showSymbol: false,
          lineStyle: { width: 1.8, type: 'dashed', color: chartTheme.danger },
          itemStyle: { color: chartTheme.danger },
          data: sample(noBessFreq),
        },
      ],
    }
  }, [gfmResult, chartTheme])

  const gfmDispatchChartOption = useMemo<EChartsOption>(() => {
    const ts = gfmResult?.timeseries
    const gfmDisp = ts?.gfm_dispatch_mw ?? []
    const gflDisp = ts?.gfl_dispatch_mw ?? []
    const gfmSoc = (ts?.gfm_soc ?? []).slice(0, gfmDisp.length).map((v) => Number((v * 100).toFixed(1)))
    const labels = gfmDisp.map((_, idx) => `H${idx + 1}`)

    return {
      tooltip: {
        trigger: 'axis',
        backgroundColor: chartTheme.tooltipBg,
        borderColor: chartTheme.tooltipBorder,
        textStyle: { color: chartTheme.tooltipText, fontFamily: chartTheme.monoFont },
      },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { left: 54, right: 54, top: 20, bottom: 42 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Power (MW)',
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'SoC (%)',
          min: 0,
          max: 100,
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'GFL Arbitrage (MW)',
          type: 'bar',
          itemStyle: { color: withAlpha(chartTheme.info, 0.45) },
          data: gflDisp.map((v) => Number(v.toFixed(3))),
        },
        {
          name: 'GFM Arbitrage (MW)',
          type: 'bar',
          itemStyle: { color: chartTheme.accent },
          data: gfmDisp.map((v) => Number(v.toFixed(3))),
        },
        {
          name: 'GFM SoC (%)',
          type: 'line',
          yAxisIndex: 1,
          lineStyle: { width: 2, color: chartTheme.series[4] },
          itemStyle: { color: chartTheme.series[4] },
          data: gfmSoc,
        },
      ],
    }
  }, [gfmResult, chartTheme])

  const fbmcPricesChartOption = useMemo<EChartsOption>(() => {
    const periods = fbmcResult?.periods ?? []
    const labels = periods.map((p) => String(p.period_id))
    return {
      tooltip: {
        trigger: 'axis',
        backgroundColor: chartTheme.tooltipBg,
        borderColor: chartTheme.tooltipBorder,
        textStyle: { color: chartTheme.tooltipText, fontFamily: chartTheme.monoFont },
      },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { left: 60, right: 20, top: 20, bottom: 42 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
      },
      yAxis: {
        type: 'value',
        name: 'Max Price Spread (EUR/MWh)',
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'Isolated Autarky',
          type: 'line',
          lineStyle: { width: 2, type: 'dashed', color: chartTheme.danger },
          itemStyle: { color: chartTheme.danger },
          data: periods.map((p) => Number(p.isolated.max_price_spread_eur_mwh.toFixed(2))),
        },
        {
          name: 'Actual-RAM FBMC',
          type: 'line',
          lineStyle: { width: 2.2, color: chartTheme.warning },
          itemStyle: { color: chartTheme.warning },
          data: periods.map((p) => Number(p.fbmc.max_price_spread_eur_mwh.toFixed(2))),
        },
        {
          name: '70% MinRAM FBMC',
          type: 'line',
          lineStyle: { width: 2.5, color: chartTheme.success },
          itemStyle: { color: chartTheme.success },
          data: periods.map((p) => Number(p.minram70.max_price_spread_eur_mwh.toFixed(2))),
        },
      ],
    }
  }, [fbmcResult, chartTheme])

  const fbmcWelfareChartOption = useMemo<EChartsOption>(() => {
    const iso = fbmcResult?.isolated_kpis
    const fbmc = fbmcResult?.fbmc_kpis
    const minram = fbmcResult?.minram70_kpis
    return {
      tooltip: {
        trigger: 'axis',
        backgroundColor: chartTheme.tooltipBg,
        borderColor: chartTheme.tooltipBorder,
        textStyle: { color: chartTheme.tooltipText, fontFamily: chartTheme.monoFont },
      },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { left: 72, right: 20, top: 20, bottom: 42 },
      xAxis: {
        type: 'category',
        data: ['Isolated Autarky', 'Actual FBMC', '70% MinRAM'],
        axisLabel: { color: chartTheme.axisColor },
      },
      yAxis: {
        type: 'value',
        name: 'EUR',
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'Social Welfare',
          type: 'bar',
          itemStyle: { color: chartTheme.accent },
          data: [
            Number((iso?.total_welfare_eur ?? 0).toFixed(0)),
            Number((fbmc?.total_welfare_eur ?? 0).toFixed(0)),
            Number((minram?.total_welfare_eur ?? 0).toFixed(0)),
          ],
        },
        {
          name: 'Congestion Rent',
          type: 'bar',
          itemStyle: { color: chartTheme.info },
          data: [
            0,
            Number((fbmc?.total_congestion_rent_eur ?? 0).toFixed(0)),
            Number((minram?.total_congestion_rent_eur ?? 0).toFixed(0)),
          ],
        },
      ],
    }
  }, [fbmcResult, chartTheme])

  const fbmcZones = useMemo(() => {
    if (!fbmcResult) return []
    return Object.keys(fbmcResult.isolated_kpis.average_zonal_prices_eur_mwh)
  }, [fbmcResult])

  return (
    <DashboardPageShell>
      <PageHeader
        eyebrow="Stochastic Risk & Grid Stability Studio"
        title="Stochastic CVaR, Grid-Forming BESS & EU Core FBMC"
        description="Evaluate two-stage stochastic recourse with CVaR tail-risk frontiers, co-valuate Grid-Forming BESS stability services under ENTSO-E RfG 2.0, and quantify EU CEP Art. 16(8) 70% MinRAM flow-based welfare uplift."
        icon={<OptimizationAlgorithmsIcon aria-hidden="true" />}
        badge={
          <Badge variant="warning" size="sm">
            Sample scenario (labelled)
          </Badge>
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <div className="w-60">
              <Select
                value={selectedEnvId !== null ? String(selectedEnvId) : STANDALONE_ENV_VALUE}
                onValueChange={(value) => {
                  const nextId = value === STANDALONE_ENV_VALUE ? null : Number.parseInt(value, 10)
                  setSelectedEnvId(Number.isFinite(nextId) ? nextId : null)
                }}
              >
                <SelectTrigger aria-label="Hydrate from environment">
                  <SelectValue placeholder="Standalone sample" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={STANDALONE_ENV_VALUE}>
                    Standalone sample (no DB hydration)
                  </SelectItem>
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

      <Tabs
        value={activeTab}
        onValueChange={(val) => setActiveTab(val as StudioTab)}
        className="w-full"
      >
        <TabsList>
          <TabsTrigger value="stochastic">Stochastic CVaR &amp; VSS/EVPI</TabsTrigger>
          <TabsTrigger value="gfm">Grid-Forming BESS &amp; RfG 2.0</TabsTrigger>
          <TabsTrigger value="fbmc">EU Core FBMC &amp; 70% MinRAM</TabsTrigger>
        </TabsList>

        {/* ─── TAB 1: STOCHASTIC CVaR / VSS / EVPI ─────────────────────────── */}
        <TabsContent value="stochastic" className="flex flex-col gap-5">
          <Card rounded="xl">
            <CardHeader
              action={
                <div className="flex items-center gap-2">
                  <Badge variant="warning" size="sm">
                    Sample scenario (labelled)
                  </Badge>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => handleManualRun('stochastic')}
                    disabled={stochLoading || !accessToken}
                  >
                    {stochLoading ? <Spinner size="xs" /> : null}
                    Run Stochastic Dispatch
                  </Button>
                </div>
              }
            >
              <CardTitle>Two-Stage Stochastic Recourse &amp; CVaR Configuration</CardTitle>
              <CardDescription>
                First-stage day-ahead commitment with second-stage real-time imbalance recourse
                (kW / kWh / EUR/kWh). Enforces no-arbitrage DA and imbalance price spreads.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
                <Field>
                  <FieldLabel>Sample Preset</FieldLabel>
                  <Select
                    value={stochPreset}
                    onValueChange={(val) => setStochPreset(val as StochasticPresetId)}
                  >
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="nl-solar-wind">NL Solar-Wind Uncertainty (4 scen.)</SelectItem>
                      <SelectItem value="winter-spike">Winter Price-Spike Stress (4 scen.)</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>
                <Field>
                  <FieldLabel htmlFor="stoch-lambda">Risk Aversion λ (0–1)</FieldLabel>
                  <Input
                    id="stoch-lambda"
                    type="number"
                    step="0.05"
                    min="0"
                    max="1"
                    value={riskAversionStr}
                    onChange={(e) => setRiskAversionStr(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="stoch-alpha">CVaR Confidence α</FieldLabel>
                  <Input
                    id="stoch-alpha"
                    type="number"
                    step="0.05"
                    min="0.5"
                    max="0.95"
                    value={cvarAlphaStr}
                    onChange={(e) => setCvarAlphaStr(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="stoch-batt-kwh">Battery Energy (kWh)</FieldLabel>
                  <Input
                    id="stoch-batt-kwh"
                    type="number"
                    min="0"
                    step="10"
                    disabled={selectedEnvId !== null}
                    value={batteryCapacityKwhStr}
                    onChange={(e) => setBatteryCapacityKwhStr(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="stoch-batt-kw">Battery Power (kW)</FieldLabel>
                  <Input
                    id="stoch-batt-kw"
                    type="number"
                    min="0"
                    step="10"
                    disabled={selectedEnvId !== null}
                    value={batteryPowerKwStr}
                    onChange={(e) => setBatteryPowerKwStr(e.target.value)}
                  />
                </Field>
              </div>

              <HydrationBanner metadata={stochResult?.hydrated_from_environment ?? null} />
              {stochError ? (
                <Alert variant="danger" title="Stochastic dispatch error" description={stochError} />
              ) : null}
            </CardContent>
          </Card>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="Expected Cost (RP)"
                  value={fmtNumber(stochResult?.dispatch.expected_cost_eur)}
                  unit="EUR"
                  tone="brand"
                  sublabel={`λ = ${fmtNumber(stochResult?.risk_comparison.risk_aversion)}`}
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="Tail Risk CVaR"
                  value={fmtNumber(stochResult?.dispatch.cvar_eur)}
                  unit="EUR"
                  tone="warning"
                  sublabel={`α = ${fmtNumber(stochResult?.dispatch.cvar_alpha)}`}
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="VSS (EEV − RP)"
                  value={fmtNumber(stochResult?.stochastic_value.vss_eur)}
                  unit="EUR"
                  tone="success"
                  sublabel={`${fmtNumber(stochResult?.stochastic_value.vss_pct_of_eev, 1)}% of EEV`}
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="EVPI (RP − WS)"
                  value={fmtNumber(stochResult?.stochastic_value.evpi_eur)}
                  unit="EUR"
                  tone="blue"
                  sublabel={`${fmtNumber(stochResult?.stochastic_value.evpi_pct_of_rp, 1)}% of RP`}
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="CVaR Reduction"
                  value={fmtNumber(stochResult?.risk_comparison.cvar_reduction_eur)}
                  unit="EUR"
                  tone="success"
                  sublabel="vs risk-neutral"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="Cost Premium"
                  value={fmtNumber(stochResult?.risk_comparison.expected_cost_premium_eur)}
                  unit="EUR"
                  tone="violet"
                  sublabel="hedging price"
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card rounded="xl">
              <CardHeader
                action={
                  stochResult?.pareto_frontier ? (
                    <Badge
                      variant={
                        stochResult.pareto_frontier.is_expected_cost_monotone &&
                        stochResult.pareto_frontier.is_cvar_monotone
                          ? 'success'
                          : 'warning'
                      }
                      size="xs"
                    >
                      {stochResult.pareto_frontier.is_expected_cost_monotone &&
                      stochResult.pareto_frontier.is_cvar_monotone
                        ? 'Monotone Pareto'
                        : 'Non-monotone'}
                    </Badge>
                  ) : null
                }
              >
                <CardTitle>Expected Cost vs CVaR Pareto Frontier</CardTitle>
                <CardDescription>
                  Exact convex trade-off across λ ∈ [0, 1] showing tail-risk reduction vs expected cost premium.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={paretoChartOption} height={300} loading={stochLoading} />
              </CardContent>
            </Card>

            <Card rounded="xl">
              <CardHeader>
                <CardTitle>First-Stage Day-Ahead Schedule (RP vs Deterministic EV)</CardTitle>
                <CardDescription>
                  Net hourly DA power commitment hedged against scenario demand &amp; price uncertainty.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={daCommitmentChartOption} height={300} loading={stochLoading} />
              </CardContent>
            </Card>
          </div>

          <Card rounded="xl">
            <CardHeader>
              <CardTitle>Scenario Recourse Breakdown (WS / RP / EEV)</CardTitle>
              <CardDescription>
                Wait-and-See perfect-information bound, two-stage stochastic recourse cost, and expected-value baseline.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Scenario</TableHead>
                    <TableHead>Prob.</TableHead>
                    <TableHead>WS Cost (EUR)</TableHead>
                    <TableHead>RP Cost (EUR)</TableHead>
                    <TableHead>EEV Cost (EUR)</TableHead>
                    <TableHead>Peak Import (kW)</TableHead>
                    <TableHead>Imbalance Up (kWh)</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(stochResult?.dispatch.scenarios ?? []).map((scen, idx) => {
                    const ws = stochResult?.ws_scenarios[idx]
                    const eev = stochResult?.eev_scenarios[idx]
                    return (
                      <TableRow key={scen.scenario_id}>
                        <TableCell className="font-medium">{scen.scenario_id}</TableCell>
                        <TableCell>{fmtNumber(scen.probability * 100, 0)}%</TableCell>
                        <TableCell>{fmtNumber(ws?.perfect_info_cost_eur)}</TableCell>
                        <TableCell>{fmtNumber(scen.total_cost_eur)}</TableCell>
                        <TableCell>{fmtNumber(eev?.total_cost_eur)}</TableCell>
                        <TableCell>{fmtNumber(scen.peak_import_kw, 1)}</TableCell>
                        <TableCell>{fmtNumber(scen.imbalance_up_kwh, 1)}</TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>

        {/* ─── TAB 2: GRID-FORMING BESS & RfG 2.0 ──────────────────────────── */}
        <TabsContent value="gfm" className="flex flex-col gap-5">
          <Card rounded="xl">
            <CardHeader
              action={
                <div className="flex items-center gap-2">
                  <Badge variant="warning" size="sm">
                    Sample scenario (labelled)
                  </Badge>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => handleManualRun('gfm')}
                    disabled={gfmLoading || !accessToken}
                  >
                    {gfmLoading ? <Spinner size="xs" /> : null}
                    Run GFM Co-Valuation
                  </Button>
                </div>
              }
            >
              <CardTitle>Grid-Forming BESS Stability Co-Valuation &amp; Weak-Grid Screening</CardTitle>
              <CardDescription>
                MW / MWh / EUR/MWh co-valuation of GFM headroom reservation vs GFL pure arbitrage,
                ENTSO-E RfG 2.0 frequency contingency response, and weak-grid SCR/ESCR sizing.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Field>
                  <FieldLabel>Sample Preset</FieldLabel>
                  <Select
                    value={gfmPreset}
                    onValueChange={(val) => setGfmPreset(val as GfmPresetId)}
                  >
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="nordic-weak-grid">Nordic Weak-Grid Feeder (10 MW)</SelectItem>
                      <SelectItem value="high-res-bus">High-Renewable Low-Inertia Bus</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>
                <Field>
                  <FieldLabel htmlFor="gfm-power">Rated Power (MW)</FieldLabel>
                  <Input
                    id="gfm-power"
                    type="number"
                    step="0.5"
                    min="0.1"
                    disabled={selectedEnvId !== null}
                    value={pRatedMwStr}
                    onChange={(e) => setPRatedMwStr(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="gfm-energy">Capacity (MWh)</FieldLabel>
                  <Input
                    id="gfm-energy"
                    type="number"
                    step="1"
                    min="0.1"
                    disabled={selectedEnvId !== null}
                    value={eCapacityMwhStr}
                    onChange={(e) => setECapacityMwhStr(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="gfm-headroom">Power Headroom (MW)</FieldLabel>
                  <Input
                    id="gfm-headroom"
                    type="number"
                    step="0.5"
                    min="0"
                    disabled={selectedEnvId !== null}
                    value={pHeadroomMwStr}
                    onChange={(e) => setPHeadroomMwStr(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="gfm-hvsm">Virtual Inertia H_vsm (s)</FieldLabel>
                  <Input
                    id="gfm-hvsm"
                    type="number"
                    step="0.5"
                    min="0"
                    value={hVsmSStr}
                    onChange={(e) => setHVsmSStr(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="gfm-tariff-mw">Power Tariff (EUR/MW-h)</FieldLabel>
                  <Input
                    id="gfm-tariff-mw"
                    type="number"
                    step="1"
                    min="0"
                    value={tariffMwHStr}
                    onChange={(e) => setTariffMwHStr(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="gfm-tariff-mvas">Inertia Tariff (EUR/MVAs-h)</FieldLabel>
                  <Input
                    id="gfm-tariff-mvas"
                    type="number"
                    step="0.2"
                    min="0"
                    value={tariffMvasHStr}
                    onChange={(e) => setTariffMvasHStr(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="gfm-ssc">Weak-Grid S_sc (MVA) / ΔP (MW)</FieldLabel>
                  <div className="grid grid-cols-2 gap-2">
                    <Input
                      id="gfm-ssc"
                      type="number"
                      step="1"
                      min="1"
                      aria-label="Short-circuit capacity MVA"
                      value={sScMvaStr}
                      onChange={(e) => setSScMvaStr(e.target.value)}
                    />
                    <Input
                      id="gfm-dp"
                      type="number"
                      step="1"
                      aria-label="Contingency power step MW"
                      value={deltaPMwStr}
                      onChange={(e) => setDeltaPMwStr(e.target.value)}
                    />
                  </div>
                </Field>
              </div>

              <HydrationBanner metadata={gfmResult?.hydrated_from_environment ?? null} />
              {gfmError ? (
                <Alert variant="danger" title="Grid-Forming BESS error" description={gfmError} />
              ) : null}
            </CardContent>
          </Card>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="Net GFM Value vs GFL"
                  value={fmtSignedEur(gfmResult?.net_gfm_value_delta_eur, 0)}
                  tone={(gfmResult?.net_gfm_value_delta_eur ?? 0) >= 0 ? 'success' : 'danger'}
                  sublabel={`Total €${fmtNumber(gfmResult?.gfm_total_revenue_eur, 0)}`}
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="Opportunity Cost"
                  value={fmtNumber(gfmResult?.headroom_opportunity_cost_eur, 0)}
                  unit="EUR"
                  tone="warning"
                  sublabel={`GFL €${fmtNumber(gfmResult?.gfl_arbitrage_revenue_eur, 0)}`}
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="Break-Even Power Tariff"
                  value={fmtNumber(gfmResult?.breakeven_tariff_eur_per_mw_h, 2)}
                  unit="EUR/MW-h"
                  tone="blue"
                  sublabel={`Inertia ${fmtNumber(gfmResult?.breakeven_tariff_eur_per_mvas_h, 2)}`}
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="Guaranteed Headroom"
                  value={fmtNumber(gfmResult?.min_guaranteed_power_headroom_mw, 2)}
                  unit="MW"
                  tone="brand"
                  sublabel={`Target ${fmtNumber(gfmResult?.p_headroom_mw, 2)} MW`}
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="500ms RoCoF Reduction"
                  value={fmtNumber(
                    gfmResult?.frequency_event_comparison?.rocof_500ms_reduction_pct,
                    1,
                  )}
                  unit="%"
                  tone="success"
                  sublabel={`Nadir +${fmtNumber(gfmResult?.frequency_event_comparison?.nadir_improvement_mhz, 0)} mHz`}
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="Weak-Grid ESCR"
                  value={fmtNumber(gfmResult?.weak_grid_screening?.escr, 2)}
                  tone={gfmResult?.weak_grid_screening?.is_weak_grid ? 'warning' : 'success'}
                  sublabel={`Post-GFM ${fmtNumber(gfmResult?.weak_grid_screening?.escr_post_gfm, 2)}`}
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card rounded="xl">
              <CardHeader
                action={
                  gfmResult?.frequency_event_comparison ? (
                    <Badge
                      variant={
                        gfmResult.frequency_event_comparison.gfm.rfg_compliant
                          ? 'success'
                          : 'danger'
                      }
                      size="xs"
                    >
                      {gfmResult.frequency_event_comparison.gfm.rfg_compliant
                        ? 'RfG 2.0 Compliant'
                        : 'RfG 2.0 Breach'}
                    </Badge>
                  ) : null
                }
              >
                <CardTitle>Frequency Contingency Response (GFM vs GFL vs No BESS)</CardTitle>
                <CardDescription>
                  Instantaneous virtual synchronous inertia response arresting RoCoF and raising frequency nadir.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={frequencyEventChartOption} height={300} loading={gfmLoading} />
              </CardContent>
            </Card>

            <Card rounded="xl">
              <CardHeader>
                <CardTitle>GFM vs GFL Arbitrage Dispatch &amp; Reserved SoC Band</CardTitle>
                <CardDescription>
                  GFM arbitrage stays strictly inside reserved power and SoC corridors while earning stability tariffs.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={gfmDispatchChartOption} height={300} loading={gfmLoading} />
              </CardContent>
            </Card>
          </div>

          <Card rounded="xl">
            <CardHeader>
              <CardTitle>Stability Revenue Stack &amp; Weak-Grid Screening Summary</CardTitle>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Metric</TableHead>
                    <TableHead>GFM Mode</TableHead>
                    <TableHead>GFL Baseline</TableHead>
                    <TableHead>No BESS / Screening Target</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  <TableRow>
                    <TableCell className="font-medium">Arbitrage Revenue (EUR)</TableCell>
                    <TableCell>{fmtNumber(gfmResult?.gfm_arbitrage_revenue_eur)}</TableCell>
                    <TableCell>{fmtNumber(gfmResult?.gfl_arbitrage_revenue_eur)}</TableCell>
                    <TableCell>
                      Opportunity cost €{fmtNumber(gfmResult?.headroom_opportunity_cost_eur)}
                    </TableCell>
                  </TableRow>
                  <TableRow>
                    <TableCell className="font-medium">Stability Service Revenue (EUR)</TableCell>
                    <TableCell>{fmtNumber(gfmResult?.gfm_stability_service_revenue_eur)}</TableCell>
                    <TableCell>0.00</TableCell>
                    <TableCell>
                      Power €{fmtNumber(gfmResult?.gfm_power_service_revenue_eur)} + Inertia €
                      {fmtNumber(gfmResult?.gfm_inertia_service_revenue_eur)}
                    </TableCell>
                  </TableRow>
                  <TableRow>
                    <TableCell className="font-medium">500ms |RoCoF| (Hz/s)</TableCell>
                    <TableCell>
                      {fmtNumber(
                        gfmResult?.frequency_event_comparison?.gfm.rocof_500ms_abs_hz_per_s,
                        3,
                      )}
                    </TableCell>
                    <TableCell>
                      {fmtNumber(
                        gfmResult?.frequency_event_comparison?.gfl.rocof_500ms_abs_hz_per_s,
                        3,
                      )}
                    </TableCell>
                    <TableCell>
                      {fmtNumber(
                        gfmResult?.frequency_event_comparison?.no_bess.rocof_500ms_abs_hz_per_s,
                        3,
                      )}
                    </TableCell>
                  </TableRow>
                  <TableRow>
                    <TableCell className="font-medium">Frequency Nadir (Hz)</TableCell>
                    <TableCell>
                      {fmtNumber(gfmResult?.frequency_event_comparison?.gfm.f_nadir_hz, 3)}
                    </TableCell>
                    <TableCell>
                      {fmtNumber(gfmResult?.frequency_event_comparison?.gfl.f_nadir_hz, 3)}
                    </TableCell>
                    <TableCell>
                      {fmtNumber(gfmResult?.frequency_event_comparison?.no_bess.f_nadir_hz, 3)}
                    </TableCell>
                  </TableRow>
                  <TableRow>
                    <TableCell className="font-medium">POI SCR / ESCR</TableCell>
                    <TableCell>
                      Post-GFM ESCR {fmtNumber(gfmResult?.weak_grid_screening?.escr_post_gfm, 2)}
                    </TableCell>
                    <TableCell>
                      SCR {fmtNumber(gfmResult?.weak_grid_screening?.scr, 2)} / ESCR{' '}
                      {fmtNumber(gfmResult?.weak_grid_screening?.escr, 2)}
                    </TableCell>
                    <TableCell>
                      Min GFM {fmtNumber(gfmResult?.weak_grid_screening?.min_gfm_capacity_mva, 2)}{' '}
                      MVA ({gfmResult?.weak_grid_screening?.grid_strength ?? '—'})
                    </TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>

        {/* ─── TAB 3: EU CORE FBMC & 70% MINRAM ────────────────────────────── */}
        <TabsContent value="fbmc" className="flex flex-col gap-5">
          <Card rounded="xl">
            <CardHeader
              action={
                <div className="flex items-center gap-2">
                  <Badge variant="warning" size="sm">
                    Sample scenario (labelled)
                  </Badge>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => handleManualRun('fbmc')}
                    disabled={fbmcLoading || !accessToken}
                  >
                    {fbmcLoading ? <Spinner size="xs" /> : null}
                    Run FBMC Coupling
                  </Button>
                </div>
              }
            >
              <CardTitle>EU Core Flow-Based Market Coupling &amp; 70% MinRAM</CardTitle>
              <CardDescription>
                Compares isolated zonal autarky, actual-RAM PTDF flow-based coupling, and EU CEP
                Art. 16(8) 70% MinRAM floor enforcement across DE–NL–BE bidding zones.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Field>
                  <FieldLabel>Sample Preset</FieldLabel>
                  <Select
                    value={fbmcPreset}
                    onValueChange={(val) => setFbmcPreset(val as FbmcPresetId)}
                  >
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="core-nl-be-de">NL–BE–DE Core Corridor (8h)</SelectItem>
                      <SelectItem value="wind-export-stress">DE High-Wind Export Stress (8h)</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>
                <Field>
                  <FieldLabel htmlFor="fbmc-minram">MinRAM Floor Fraction</FieldLabel>
                  <Input
                    id="fbmc-minram"
                    type="number"
                    step="0.05"
                    min="0.1"
                    max="1"
                    value={minramStr}
                    onChange={(e) => setMinramStr(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="fbmc-fref">CNEC Reference Flow F_ref (MW)</FieldLabel>
                  <Input
                    id="fbmc-fref"
                    type="number"
                    step="10"
                    value={fRefMwStr}
                    onChange={(e) => setFRefMwStr(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="fbmc-frm">Reliability Margin FRM (MW)</FieldLabel>
                  <Input
                    id="fbmc-frm"
                    type="number"
                    step="5"
                    min="0"
                    value={frmMwStr}
                    onChange={(e) => setFrmMwStr(e.target.value)}
                  />
                </Field>
              </div>

              <HydrationBanner metadata={fbmcResult?.hydrated_from_environment ?? null} />
              {fbmcError ? (
                <Alert variant="danger" title="FBMC coupling error" description={fbmcError} />
              ) : null}
            </CardContent>
          </Card>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="Isolated Welfare"
                  value={fmtNumber(fbmcResult?.isolated_kpis.total_welfare_eur, 0)}
                  unit="EUR"
                  tone="default"
                  sublabel="Autarky baseline"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="FBMC Uplift vs Iso."
                  value={fmtSignedEur(
                    fbmcResult?.baseline_deltas.fbmc_vs_isolated_welfare_gain_eur,
                    0,
                  )}
                  tone="blue"
                  sublabel={`Total €${fmtNumber(fbmcResult?.fbmc_kpis.total_welfare_eur, 0)}`}
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="70% MinRAM Uplift"
                  value={fmtSignedEur(
                    fbmcResult?.baseline_deltas.minram70_vs_fbmc_welfare_gain_eur,
                    0,
                  )}
                  tone="success"
                  sublabel="over Actual FBMC"
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="Price Convergence"
                  value={fmtNumber(fbmcResult?.minram70_kpis.price_convergence_rate_pct, 1)}
                  unit="%"
                  tone="brand"
                  sublabel={`FBMC ${fmtNumber(fbmcResult?.fbmc_kpis.price_convergence_rate_pct, 1)}%`}
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="Spread Reduction"
                  value={fmtNumber(
                    (fbmcResult?.baseline_deltas.fbmc_vs_isolated_spread_reduction_eur_mwh ?? 0) +
                      (fbmcResult?.baseline_deltas.minram70_vs_fbmc_spread_reduction_eur_mwh ?? 0),
                    1,
                  )}
                  unit="EUR/MWh"
                  tone="success"
                  sublabel="70% MinRAM vs Iso."
                />
              </CardContent>
            </Card>
            <Card rounded="xl">
              <CardContent className="pt-5">
                <CardStat
                  label="Pre-Floor MinRAM"
                  value={fmtNumber(fbmcResult?.minram_compliance.compliance_rate_pct, 1)}
                  unit="%"
                  tone={
                    (fbmcResult?.minram_compliance.compliance_rate_pct ?? 100) < 100
                      ? 'warning'
                      : 'success'
                  }
                  sublabel={`Uplift ${fmtNumber(fbmcResult?.minram_compliance.total_minram_uplift_mw_hours, 0)} MWh`}
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card rounded="xl">
              <CardHeader>
                <CardTitle>Zonal Price Spread Convergence Across Regimes</CardTitle>
                <CardDescription>
                  Hourly max zonal price spread (EUR/MWh) under Isolated Autarky, Actual FBMC, and 70% MinRAM.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={fbmcPricesChartOption} height={300} loading={fbmcLoading} />
              </CardContent>
            </Card>

            <Card rounded="xl">
              <CardHeader>
                <CardTitle>Total Social Welfare &amp; Congestion Rent Comparison</CardTitle>
                <CardDescription>
                  Cross-zonal coupling expands social welfare while 70% MinRAM relieves constrained CNEC bottlenecks.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={fbmcWelfareChartOption} height={300} loading={fbmcLoading} />
              </CardContent>
            </Card>
          </div>

          <Card rounded="xl">
            <CardHeader>
              <CardTitle>Zonal Average Clearing Prices &amp; Net Export Positions</CardTitle>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Bidding Zone</TableHead>
                    <TableHead>Isolated Price (EUR/MWh)</TableHead>
                    <TableHead>Actual FBMC Price (EUR/MWh)</TableHead>
                    <TableHead>70% MinRAM Price (EUR/MWh)</TableHead>
                    <TableHead>FBMC Net Export (MWh)</TableHead>
                    <TableHead>70% MinRAM Net Export (MWh)</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {fbmcZones.map((zone) => (
                    <TableRow key={zone}>
                      <TableCell className="font-medium">{zone}</TableCell>
                      <TableCell>
                        {fmtNumber(fbmcResult?.isolated_kpis.average_zonal_prices_eur_mwh[zone])}
                      </TableCell>
                      <TableCell>
                        {fmtNumber(fbmcResult?.fbmc_kpis.average_zonal_prices_eur_mwh[zone])}
                      </TableCell>
                      <TableCell>
                        {fmtNumber(fbmcResult?.minram70_kpis.average_zonal_prices_eur_mwh[zone])}
                      </TableCell>
                      <TableCell>
                        {fmtNumber(fbmcResult?.fbmc_kpis.total_net_export_mwh_by_zone[zone], 1)}
                      </TableCell>
                      <TableCell>
                        {fmtNumber(fbmcResult?.minram70_kpis.total_net_export_mwh_by_zone[zone], 1)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
