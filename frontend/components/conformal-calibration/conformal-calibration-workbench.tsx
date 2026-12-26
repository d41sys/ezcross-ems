'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { EChartsBase } from '@/components/charts/echarts-base'
import { DashboardPageShell } from '@/components/layout'
import { showOnlySamples } from '@/components/layout/environments-failed'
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
  calibrateLoadPvAci,
  getExperiments,
  reconcileHierarchicalForecasts,
  runRegimeShiftBacktest,
  type Experiment,
  type HierarchicalReconciliationRequest,
  type HierarchicalReconciliationResponse,
  type LoadPvAciRequest,
  type LoadPvAciResponse,
  type ReconciliationMethod,
  type RegimeShiftBacktestRequest,
  type RegimeShiftBacktestResponse,
  type SeriesKind,
} from '@/lib/api'

type StudioTab = 'aci' | 'backtest' | 'reconciliation'
type AciPresetId = 'pv_cloud_transient' | 'befo_load_shift'

const SAMPLE_BADGE_LABEL = 'Sample scenario (labelled)'

const STRATEGY_LABELS: Record<string, string> = {
  static_split: 'Static Split (Baseline)',
  online_aci: 'Online ACI (EnbPI)',
  drift_coupled_aci: 'Drift-Coupled ACI',
}

const RECONCILIATION_METHOD_OPTIONS: Array<{ value: ReconciliationMethod; label: string }> = [
  { value: 'mint_shrink', label: 'MinT Shrinkage (Optimal)' },
  { value: 'mint_sample', label: 'MinT Sample Covariance' },
  { value: 'wls_variance', label: 'WLS Variance Scaling' },
  { value: 'wls_structural', label: 'WLS Structural Scaling' },
  { value: 'ols', label: 'OLS Projection' },
  { value: 'bu', label: 'Bottom-Up (BU)' },
  { value: 'td_ahp', label: 'Top-Down (AHP)' },
  { value: 'td_pha', label: 'Top-Down (PHA)' },
]

function buildPvCloudPreset(nSteps = 120): {
  series_kind: SeriesKind
  actual_kw: number[]
  point_forecast_kw: number[]
  clear_sky_kw: number[]
} {
  const actual_kw: number[] = []
  const point_forecast_kw: number[] = []
  const clear_sky_kw: number[] = []
  for (let t = 0; t < nSteps; t += 1) {
    const hour = t % 24
    if (hour >= 6 && hour <= 18) {
      const cs = Number(Math.max(0, 42 * Math.sin((Math.PI * (hour - 6)) / 12)).toFixed(4))
      const fc = Number((cs * 0.85).toFixed(4))
      const cloudAmp = t >= 72 ? 0.24 : 0.08
      const cloudFactor = 0.85 - cloudAmp * Math.sin(t * 0.7)
      const act = Number(Math.max(0, Math.min(cs, cs * cloudFactor)).toFixed(4))
      clear_sky_kw.push(cs)
      point_forecast_kw.push(fc)
      actual_kw.push(act)
    } else {
      clear_sky_kw.push(0)
      point_forecast_kw.push(hour === 2 ? 0.25 : 0)
      actual_kw.push(0)
    }
  }
  return { series_kind: 'pv', actual_kw, point_forecast_kw, clear_sky_kw }
}

function buildBefoLoadPreset(nSteps = 144): {
  series_kind: SeriesKind
  actual_kw: number[]
  point_forecast_kw: number[]
} {
  const actual_kw: number[] = []
  const point_forecast_kw: number[] = []
  for (let t = 0; t < nSteps; t += 1) {
    const hour = t % 24
    const base = 55 + 20 * Math.sin((2 * Math.PI * (hour - 7)) / 24)
    const err = 1.8 * Math.sin(t * 1.3) + 0.9 * Math.cos(t * 0.5)
    point_forecast_kw.push(Number(Math.max(0, base).toFixed(4)))
    actual_kw.push(Number(Math.max(0, base + err).toFixed(4)))
  }
  return { series_kind: 'load', actual_kw, point_forecast_kw }
}

function buildLecHierarchyPreset(
  method: ReconciliationMethod,
  nonNegative: boolean,
): HierarchicalReconciliationRequest {
  const children: Record<string, string[]> = {
    district: ['feeder_a', 'feeder_b'],
    feeder_a: ['b1_office', 'b2_workshop'],
    feeder_b: ['b3_residential', 'b4_ev_hub'],
  }

  const horizons = 12
  const b1: number[] = []
  const b2: number[] = []
  const b3: number[] = []
  const b4: number[] = []
  const feederA: number[] = []
  const feederB: number[] = []
  const district: number[] = []

  for (let h = 0; h < horizons; h += 1) {
    const wave = Math.sin((Math.PI * (h + 1)) / 12)
    const v1 = Number((26 + 8 * wave).toFixed(2))
    const v2 = h === 3 ? -6.5 : Number((21 + 6 * Math.cos(h * 0.5)).toFixed(2))
    const v3 = Number((23 + 7 * wave).toFixed(2))
    const v4 = Number((19 + 9 * Math.sin(h * 0.45)).toFixed(2))

    b1.push(v1)
    b2.push(v2)
    b3.push(v3)
    b4.push(v4)
    // Deliberate cross-level forecast incoherence representative of independent models
    feederA.push(Number((h === 3 ? 18.0 : v1 + v2 + 3.4 * Math.sin(h + 1)).toFixed(2)))
    feederB.push(Number((v3 + v4 - 2.6 * Math.cos(h)).toFixed(2)))
    district.push(
      Number(
        ((h === 3 ? 62.0 : v1 + v2 + v3 + v4) + 5.8 * Math.sin(h * 0.7 + 0.4)).toFixed(2),
      ),
    )
  }

  const base_forecasts: Record<string, number[]> = {
    district,
    feeder_a: feederA,
    feeder_b: feederB,
    b1_office: b1,
    b2_workshop: b2,
    b3_residential: b3,
    b4_ev_hub: b4,
  }

  const names = Object.keys(base_forecasts)
  const residuals: Record<string, number[]> = {}
  const historical_actuals: Record<string, number[]> = {}
  names.forEach((name, idx) => {
    residuals[name] = Array.from({ length: 24 }, (_, t) =>
      Number((0.9 * Math.sin(t * 0.8 + idx) + 0.45 * Math.cos(t * 1.4 - idx)).toFixed(4)),
    )
    historical_actuals[name] = Array.from({ length: 24 }, (_, t) =>
      Number((20 + (idx === 0 ? 75 : idx <= 2 ? 32 : 8) + 4 * Math.sin(t * 0.5 + idx)).toFixed(2)),
    )
  })

  const payload: HierarchicalReconciliationRequest = {
    hierarchy: { children },
    method,
    base_forecasts,
    residuals,
    non_negative: nonNegative,
    clip_intervals_non_negative: nonNegative,
    confidence_levels: [0.9],
    quantiles: [0.1, 0.5, 0.9],
  }
  if (method === 'td_ahp' || method === 'td_pha') {
    payload.historical_actuals = historical_actuals
  }
  return payload
}

function fmtNum(value: number | null | undefined, digits = 2, suffix = ''): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${value.toFixed(digits)}${suffix}`
}

function fmtPct(value: number | null | undefined, digits = 1): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${(value * 100).toFixed(digits)}%`
}

function meanOf(values: number[]): number {
  if (values.length === 0) return 0
  return values.reduce((acc, v) => acc + v, 0) / values.length
}

function verdictBadgeVariant(verdict: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (verdict === 'stable') return 'success'
  if (verdict === 'warning') return 'warning'
  if (verdict === 'drift') return 'danger'
  return 'neutral'
}

export function ConformalCalibrationWorkbench() {
  const { data: session, status: sessionStatus } = useSession()
  const token = session?.user?.accessToken ?? ''
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<StudioTab>('aci')

  // Owned DB experiments for optional hydration
  const [experiments, setExperiments] = useState<Experiment[]>([])
  const [selectedExperimentId, setSelectedExperimentId] = useState<string>('sample')

  // Tab 1 (Load/PV Online ACI) controls & result
  const [aciPreset, setAciPreset] = useState<AciPresetId>('pv_cloud_transient')
  const [alpha, setAlpha] = useState<string>('0.10')
  const [calibrationWindow, setCalibrationWindow] = useState<string>('48')
  const [enbpiWindow, setEnbpiWindow] = useState<string>('24')
  const [gammaBase, setGammaBase] = useState<string>('0.05')
  const [gammaDriftBoost, setGammaDriftBoost] = useState<string>('0.15')
  const [aciResult, setAciResult] = useState<LoadPvAciResponse | null>(null)
  const [aciLoading, setAciLoading] = useState<boolean>(false)
  const [aciError, setAciError] = useState<string | null>(null)

  // Tab 2 (Regime-Shift Stress Backtest) controls & result
  const [varianceMultiplier, setVarianceMultiplier] = useState<string>('3.5')
  const [biasShiftKw, setBiasShiftKw] = useState<string>('8.0')
  const [shiftStep, setShiftStep] = useState<string>('72')
  const [recoveryWindow, setRecoveryWindow] = useState<string>('12')
  const [backtestResult, setBacktestResult] = useState<RegimeShiftBacktestResponse | null>(null)
  const [backtestLoading, setBacktestLoading] = useState<boolean>(false)
  const [backtestError, setBacktestError] = useState<string | null>(null)

  // Tab 3 (Hierarchical Reconciliation) controls & result
  const [reconMethod, setReconMethod] = useState<ReconciliationMethod>('mint_shrink')
  const [nonNegative, setNonNegative] = useState<boolean>(true)
  const [reconResult, setReconResult] = useState<HierarchicalReconciliationResponse | null>(null)
  const [reconLoading, setReconLoading] = useState<boolean>(false)
  const [reconError, setReconError] = useState<string | null>(null)

  // Hydrate user experiments list once authenticated (StrictMode-safe)
  useEffect(() => {
    if (sessionStatus !== 'authenticated' || !token) return
    let cancelled = false

    getExperiments(token)
      .then((rows) => {
        if (cancelled) return
        const forecastingRows = rows.filter((exp) => exp.service === 'forecasting')
        setExperiments(forecastingRows)
      })
      .catch(() => {
        if (!cancelled) showOnlySamples('experiments')
      })

    return () => {
      cancelled = true
    }
  }, [sessionStatus, token])

  const buildAciPayload = useCallback((): LoadPvAciRequest => {
    const parsedAlpha = Math.min(0.45, Math.max(0.02, Number(alpha) || 0.1))
    const parsedCalW = Math.max(12, Math.round(Number(calibrationWindow) || 48))
    const parsedEnbpiW = Math.max(8, Math.round(Number(enbpiWindow) || 24))
    const parsedGamma = Math.min(0.5, Math.max(0.005, Number(gammaBase) || 0.05))
    const parsedBoost = Math.min(0.5, Math.max(0.0, Number(gammaDriftBoost) || 0.15))

    if (selectedExperimentId !== 'sample') {
      const expId = Number(selectedExperimentId)
      return {
        series_kind: aciPreset === 'pv_cloud_transient' ? 'pv' : 'load',
        experiment_id: expId,
        alpha: parsedAlpha,
        calibration_window: parsedCalW,
        enbpi_window: parsedEnbpiW,
        gamma_base: parsedGamma,
        gamma_drift_boost: parsedBoost,
      }
    }

    const preset =
      aciPreset === 'pv_cloud_transient' ? buildPvCloudPreset(120) : buildBefoLoadPreset(144)
    return {
      ...preset,
      alpha: parsedAlpha,
      calibration_window: Math.min(parsedCalW, preset.actual_kw.length - 12),
      enbpi_window: parsedEnbpiW,
      gamma_base: parsedGamma,
      gamma_drift_boost: parsedBoost,
    }
  }, [aciPreset, alpha, calibrationWindow, enbpiWindow, gammaBase, gammaDriftBoost, selectedExperimentId])

  const buildBacktestPayload = useCallback((): RegimeShiftBacktestRequest => {
    const parsedAlpha = Math.min(0.45, Math.max(0.02, Number(alpha) || 0.1))
    const parsedCalW = Math.max(12, Math.round(Number(calibrationWindow) || 48))
    const parsedEnbpiW = Math.max(8, Math.round(Number(enbpiWindow) || 24))
    const parsedGamma = Math.min(0.5, Math.max(0.005, Number(gammaBase) || 0.05))
    const parsedBoost = Math.min(0.5, Math.max(0.0, Number(gammaDriftBoost) || 0.15))
    const parsedVar = Math.min(10, Math.max(0.5, Number(varianceMultiplier) || 3.5))
    const parsedBias = Math.min(10000, Math.max(-10000, Number(biasShiftKw) || 0))
    const parsedRecW = Math.min(48, Math.max(4, Math.round(Number(recoveryWindow) || 12)))

    if (selectedExperimentId !== 'sample') {
      return {
        series_kind: 'load',
        experiment_id: Number(selectedExperimentId),
        alpha: parsedAlpha,
        calibration_window: parsedCalW,
        enbpi_window: parsedEnbpiW,
        gamma_base: parsedGamma,
        gamma_drift_boost: parsedBoost,
        variance_multiplier: parsedVar,
        bias_shift_kw: parsedBias,
        recovery_window: parsedRecW,
      }
    }

    const preset = buildBefoLoadPreset(144)
    const boundedCalW = Math.min(parsedCalW, preset.actual_kw.length - 24)
    const desiredShift = Math.round(Number(shiftStep) || 72)
    const boundedShift = Math.min(
      preset.actual_kw.length - 10,
      Math.max(boundedCalW + 1, desiredShift),
    )

    return {
      ...preset,
      alpha: parsedAlpha,
      calibration_window: boundedCalW,
      enbpi_window: parsedEnbpiW,
      gamma_base: parsedGamma,
      gamma_drift_boost: parsedBoost,
      shift_step: boundedShift,
      variance_multiplier: parsedVar,
      bias_shift_kw: parsedBias,
      recovery_window: parsedRecW,
    }
  }, [
    alpha,
    biasShiftKw,
    calibrationWindow,
    enbpiWindow,
    gammaBase,
    gammaDriftBoost,
    recoveryWindow,
    selectedExperimentId,
    shiftStep,
    varianceMultiplier,
  ])

  const handleRunAci = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setAciLoading(true)
      setAciError(null)
      try {
        const res = await calibrateLoadPvAci(buildAciPayload(), token, signal)
        if (!signal?.aborted) setAciResult(res)
      } catch (err) {
        if (signal?.aborted || (err instanceof Error && err.name === 'AbortError')) return
        setAciError(err instanceof Error ? err.message : 'Failed to calibrate intervals')
      } finally {
        if (!signal?.aborted) setAciLoading(false)
      }
    },
    [buildAciPayload, token],
  )

  const handleRunBacktest = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setBacktestLoading(true)
      setBacktestError(null)
      try {
        const res = await runRegimeShiftBacktest(buildBacktestPayload(), token, signal)
        if (!signal?.aborted) setBacktestResult(res)
      } catch (err) {
        if (signal?.aborted || (err instanceof Error && err.name === 'AbortError')) return
        setBacktestError(err instanceof Error ? err.message : 'Failed to run regime-shift backtest')
      } finally {
        if (!signal?.aborted) setBacktestLoading(false)
      }
    },
    [buildBacktestPayload, token],
  )

  const handleRunReconciliation = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setReconLoading(true)
      setReconError(null)
      try {
        const res = await reconcileHierarchicalForecasts(
          buildLecHierarchyPreset(reconMethod, nonNegative),
          token,
          signal,
        )
        if (!signal?.aborted) setReconResult(res)
      } catch (err) {
        if (signal?.aborted || (err instanceof Error && err.name === 'AbortError')) return
        setReconError(err instanceof Error ? err.message : 'Failed to reconcile hierarchy')
      } finally {
        if (!signal?.aborted) setReconLoading(false)
      }
    },
    [nonNegative, reconMethod, token],
  )

  // StrictMode-safe auto-run for each tab on first visit once authenticated
  useEffect(() => {
    if (sessionStatus !== 'authenticated' || !token) return
    let cancelled = false
    const controller = new AbortController()

    if (activeTab === 'aci' && !aciResult && !aciError) {
      calibrateLoadPvAci(buildAciPayload(), token, controller.signal)
        .then((res) => {
          if (!cancelled) setAciResult(res)
        })
        .catch((err: unknown) => {
          if (cancelled || (err instanceof Error && err.name === 'AbortError')) return
          setAciError(err instanceof Error ? err.message : 'Failed to calibrate intervals')
        })
    } else if (activeTab === 'backtest' && !backtestResult && !backtestError) {
      runRegimeShiftBacktest(buildBacktestPayload(), token, controller.signal)
        .then((res) => {
          if (!cancelled) setBacktestResult(res)
        })
        .catch((err: unknown) => {
          if (cancelled || (err instanceof Error && err.name === 'AbortError')) return
          setBacktestError(
            err instanceof Error ? err.message : 'Failed to run regime-shift backtest',
          )
        })
    } else if (activeTab === 'reconciliation' && !reconResult && !reconError) {
      reconcileHierarchicalForecasts(
        buildLecHierarchyPreset(reconMethod, nonNegative),
        token,
        controller.signal,
      )
        .then((res) => {
          if (!cancelled) setReconResult(res)
        })
        .catch((err: unknown) => {
          if (cancelled || (err instanceof Error && err.name === 'AbortError')) return
          setReconError(err instanceof Error ? err.message : 'Failed to reconcile hierarchy')
        })
    }

    return () => {
      cancelled = true
      controller.abort()
    }
  }, [
    activeTab,
    aciResult,
    aciError,
    backtestResult,
    backtestError,
    reconResult,
    reconError,
    sessionStatus,
    token,
    buildAciPayload,
    buildBacktestPayload,
    reconMethod,
    nonNegative,
  ])

  const aciBusy =
    aciLoading || (sessionStatus === 'authenticated' && Boolean(token) && activeTab === 'aci' && !aciResult && !aciError)
  const backtestBusy =
    backtestLoading ||
    (sessionStatus === 'authenticated' && Boolean(token) && activeTab === 'backtest' && !backtestResult && !backtestError)
  const reconBusy =
    reconLoading ||
    (sessionStatus === 'authenticated' && Boolean(token) && activeTab === 'reconciliation' && !reconResult && !reconError)

  // ── Chart 1: Prediction Fan Chart (Static Split vs Drift-Coupled ACI) ──────
  const fanChartOption = useMemo<EChartsOption>(() => {
    if (!aciResult) return {}
    const labels = aciResult.evaluation_indices.map((step) => `t+${step}`)
    const staticStrat = aciResult.strategies.static_split
    const driftStrat = aciResult.strategies.drift_coupled_aci
    if (!staticStrat || !driftStrat) return {}

    const driftLower = driftStrat.series.lower_kw
    const driftBandHeight = driftStrat.series.upper_kw.map((hi, i) =>
      Number(Math.max(0, hi - driftLower[i]).toFixed(4)),
    )

    const series: EChartsOption['series'] = [
      {
        name: 'Drift-Coupled Lower',
        type: 'line',
        stack: 'drift-band',
        data: driftLower,
        symbol: 'none',
        lineStyle: { width: 1, color: withAlpha(chartTheme.accent, 0.55) },
        areaStyle: { opacity: 0 },
      },
      {
        name: 'Drift-Coupled ACI Band',
        type: 'line',
        stack: 'drift-band',
        data: driftBandHeight,
        symbol: 'none',
        lineStyle: { width: 1, color: withAlpha(chartTheme.accent, 0.55) },
        areaStyle: { color: withAlpha(chartTheme.accent, 0.2) },
      },
      {
        name: 'Static Split Upper',
        type: 'line',
        data: staticStrat.series.upper_kw,
        symbol: 'none',
        lineStyle: { width: 1.25, type: 'dashed', color: chartTheme.status.orange },
      },
      {
        name: 'Static Split Lower',
        type: 'line',
        data: staticStrat.series.lower_kw,
        symbol: 'none',
        lineStyle: { width: 1.25, type: 'dashed', color: chartTheme.status.orange },
      },
      {
        name: 'Point Forecast',
        type: 'line',
        data: driftStrat.series.point_kw,
        symbol: 'none',
        lineStyle: { width: 1.75, color: chartTheme.status.blue },
      },
      {
        name: 'Actual kW',
        type: 'line',
        data: aciResult.actual_kw,
        symbol: 'circle',
        symbolSize: 4,
        lineStyle: { width: 2, color: chartTheme.textColor },
        itemStyle: { color: chartTheme.textColor },
      },
    ]

    if (aciResult.clear_sky_kw) {
      series.push({
        name: 'Clear-Sky Ceiling',
        type: 'line',
        data: aciResult.clear_sky_kw,
        symbol: 'none',
        lineStyle: { width: 1, type: 'dotted', color: chartTheme.status.yellow },
      })
    }

    return {
      tooltip: {
        trigger: 'axis',
        backgroundColor: chartTheme.tooltipBg,
        borderColor: chartTheme.tooltipBorder,
        textStyle: { color: chartTheme.tooltipText, fontFamily: chartTheme.monoFont },
      },
      legend: {
        top: 0,
        textStyle: { color: chartTheme.softColor, fontSize: 11 },
      },
      grid: { left: 48, right: 20, top: 56, bottom: 32 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        axisLine: { lineStyle: { color: chartTheme.borderColor } },
      },
      yAxis: {
        type: 'value',
        name: 'kW',
        nameTextStyle: { color: chartTheme.axisColor },
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series,
    }
  }, [aciResult, chartTheme])

  // ── Chart 2: Rolling Coverage & Residual PSI Recovery Curve ────────────────
  const backtestChartOption = useMemo<EChartsOption>(() => {
    if (!backtestResult) return {}
    const labels = backtestResult.evaluation_indices.map((step) => `t+${step}`)
    const staticStrat = backtestResult.strategies.static_split
    const onlineStrat = backtestResult.strategies.online_aci
    const driftStrat = backtestResult.strategies.drift_coupled_aci
    if (!staticStrat || !onlineStrat || !driftStrat) return {}

    const shiftLabel = `t+${backtestResult.shift_config.shift_step}`
    const targetPct = Number((backtestResult.nominal_coverage * 100).toFixed(1))

    return {
      tooltip: {
        trigger: 'axis',
        backgroundColor: chartTheme.tooltipBg,
        borderColor: chartTheme.tooltipBorder,
        textStyle: { color: chartTheme.tooltipText, fontFamily: chartTheme.monoFont },
      },
      legend: {
        top: 0,
        textStyle: { color: chartTheme.softColor, fontSize: 11 },
      },
      grid: { left: 52, right: 52, top: 56, bottom: 32 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        axisLine: { lineStyle: { color: chartTheme.borderColor } },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Rolling PICP (%)',
          min: 0,
          max: 100,
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'Residual PSI',
          min: 0,
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Drift-Coupled ACI Coverage',
          type: 'line',
          yAxisIndex: 0,
          symbol: 'none',
          data: driftStrat.series.rolling_picp.map((v) => Number((v * 100).toFixed(2))),
          lineStyle: { width: 2.25, color: chartTheme.accent },
          markLine: {
            silent: true,
            symbol: 'none',
            data: [
              {
                xAxis: shiftLabel,
                label: { formatter: 'Regime Shift', color: chartTheme.danger },
                lineStyle: { color: chartTheme.danger, type: 'dashed', width: 1.5 },
              },
              {
                yAxis: targetPct,
                label: { formatter: `Target ${targetPct}%`, color: chartTheme.axisColor },
                lineStyle: { color: chartTheme.axisColor, type: 'dotted', width: 1 },
              },
            ],
          },
        },
        {
          name: 'Online ACI Coverage',
          type: 'line',
          yAxisIndex: 0,
          symbol: 'none',
          data: onlineStrat.series.rolling_picp.map((v) => Number((v * 100).toFixed(2))),
          lineStyle: { width: 1.75, color: chartTheme.status.blue },
        },
        {
          name: 'Static Split Baseline',
          type: 'line',
          yAxisIndex: 0,
          symbol: 'none',
          data: staticStrat.series.rolling_picp.map((v) => Number((v * 100).toFixed(2))),
          lineStyle: { width: 1.5, type: 'dashed', color: chartTheme.status.orange },
        },
        {
          name: 'Rolling Residual PSI',
          type: 'bar',
          yAxisIndex: 1,
          data: driftStrat.series.psi_trace,
          itemStyle: { color: withAlpha(chartTheme.status.emerald, 0.32) },
        },
      ],
    }
  }, [backtestResult, chartTheme])

  // ── Chart 3: Base vs Reconciled Coherence & Series Means ───────────────────
  const reconChartOption = useMemo<EChartsOption>(() => {
    if (!reconResult) return {}
    const categories = reconResult.series_names
    const baseMeans = categories.map((name) =>
      Number(meanOf(reconResult.base_by_series[name] ?? []).toFixed(3)),
    )
    const reconciledMeans = categories.map((name) =>
      Number(meanOf(reconResult.reconciled_by_series[name] ?? []).toFixed(3)),
    )
    const maxAbsAdjustments = categories.map((name) => {
      const baseArr = reconResult.base_by_series[name] ?? []
      const recArr = reconResult.reconciled_by_series[name] ?? []
      const diffs = recArr.map((v, i) => Math.abs(v - (baseArr[i] ?? 0)))
      return Number((diffs.length > 0 ? Math.max(...diffs) : 0).toFixed(3))
    })

    return {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        backgroundColor: chartTheme.tooltipBg,
        borderColor: chartTheme.tooltipBorder,
        textStyle: { color: chartTheme.tooltipText, fontFamily: chartTheme.monoFont },
      },
      legend: {
        top: 0,
        textStyle: { color: chartTheme.softColor, fontSize: 11 },
      },
      grid: { left: 52, right: 52, top: 56, bottom: 36 },
      xAxis: {
        type: 'category',
        data: categories,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        axisLine: { lineStyle: { color: chartTheme.borderColor } },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Mean Forecast (kW)',
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'Max |Δ| (kW)',
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Base Forecast Mean',
          type: 'bar',
          yAxisIndex: 0,
          data: baseMeans,
          itemStyle: { color: withAlpha(chartTheme.status.orange, 0.72) },
        },
        {
          name: 'Reconciled Forecast Mean',
          type: 'bar',
          yAxisIndex: 0,
          data: reconciledMeans,
          itemStyle: { color: chartTheme.accent },
        },
        {
          name: 'Max Abs Coherence Adjustment',
          type: 'line',
          yAxisIndex: 1,
          data: maxAbsAdjustments,
          symbolSize: 7,
          lineStyle: { width: 2, color: chartTheme.status.blue },
          itemStyle: { color: chartTheme.status.blue },
        },
      ],
    }
  }, [reconResult, chartTheme])

  const activeDriftMetrics = aciResult?.strategies.drift_coupled_aci?.metrics
  const activeBacktestPost = backtestResult?.post_shift.drift_coupled_aci

  return (
    <DashboardPageShell
      header={
        <PageHeader
          title="Conformal Calibration & UQ Studio"
          description="Online drift-adaptive conformal intervals (ACI / EnbPI) with hard PV/load physics bounds, regime-shift stress backtesting, and coherent hierarchical LEC reconciliation."
        />
      }
    >
      {/* Shared provenance & experiment hydration bar */}
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle>Data Provenance & Experiment Hydration</CardTitle>
              <CardDescription>
                Calibrate directly from an owned persisted forecasting experiment or run a clearly labelled reference scenario.
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {selectedExperimentId === 'sample' ? (
                <Badge variant="warning">{SAMPLE_BADGE_LABEL}</Badge>
              ) : (
                <Badge variant="success">Database Experiment #{selectedExperimentId}</Badge>
              )}
              {aciResult?.hydrated_from_experiment && (
                <Badge variant="info">
                  Hydrated: {aciResult.hydrated_from_experiment.name} (
                  {aciResult.hydrated_from_experiment.rows_extracted} rows)
                </Badge>
              )}
            </div>
          </div>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <Field>
            <FieldLabel>Series Source</FieldLabel>
            <Select value={selectedExperimentId} onValueChange={setSelectedExperimentId}>
              <SelectTrigger aria-label="Select calibration data source">
                <SelectValue placeholder="Choose data source" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="sample">Sample scenario (labelled)</SelectItem>
                {experiments.map((exp) => (
                  <SelectItem key={exp.id} value={String(exp.id)}>
                    Experiment #{exp.id} — {exp.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>

          <Field>
            <FieldLabel>Sample Preset</FieldLabel>
            <Select
              value={aciPreset}
              onValueChange={(v) => setAciPreset(v as AciPresetId)}
              disabled={selectedExperimentId !== 'sample'}
            >
              <SelectTrigger aria-label="Select sample scenario preset">
                <SelectValue placeholder="Select preset" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="pv_cloud_transient">
                  Dutch PV Cloud-Transient Day (Night Zero Collapse)
                </SelectItem>
                <SelectItem value="befo_load_shift">
                  Befo Industrial Load Diurnal Profile
                </SelectItem>
              </SelectContent>
            </Select>
          </Field>

          <Field>
            <FieldLabel>Nominal Miscoverage (alpha)</FieldLabel>
            <Select value={alpha} onValueChange={setAlpha}>
              <SelectTrigger aria-label="Select miscoverage alpha">
                <SelectValue placeholder="Select alpha" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="0.05">0.05 (95% target coverage)</SelectItem>
                <SelectItem value="0.10">0.10 (90% target coverage)</SelectItem>
                <SelectItem value="0.20">0.20 (80% target coverage)</SelectItem>
              </SelectContent>
            </Select>
          </Field>
        </CardContent>
      </Card>

      <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as StudioTab)}>
        <TabsList>
          <TabsTrigger value="aci">Load/PV Online ACI</TabsTrigger>
          <TabsTrigger value="backtest">Regime-Shift Stress Backtest</TabsTrigger>
          <TabsTrigger value="reconciliation">Hierarchical Reconciliation</TabsTrigger>
        </TabsList>

        {/* ── TAB 1: LOAD/PV ONLINE ACI ───────────────────────────────────── */}
        <TabsContent value="aci" className="space-y-4">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Online ACI / EnbPI Controls</CardTitle>
                  <CardDescription>
                    Compares frozen Static Split-Conformal baseline against Online ACI and PSI Drift-Coupled ACI.
                  </CardDescription>
                </div>
                <Button
                  type="button"
                  onClick={() => void handleRunAci()}
                  disabled={aciBusy || !token}
                >
                  {aciBusy ? 'Calibrating…' : 'Run Online ACI'}
                </Button>
              </div>
            </CardHeader>
            <CardContent className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <Field>
                <FieldLabel htmlFor="aci-cal-window">Calibration Window</FieldLabel>
                <Input
                  id="aci-cal-window"
                  type="number"
                  min={12}
                  max={600}
                  value={calibrationWindow}
                  onChange={(e) => setCalibrationWindow(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="aci-enbpi-window">EnbPI Buffer Window</FieldLabel>
                <Input
                  id="aci-enbpi-window"
                  type="number"
                  min={8}
                  max={360}
                  value={enbpiWindow}
                  onChange={(e) => setEnbpiWindow(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="aci-gamma-base">Gamma Base</FieldLabel>
                <Input
                  id="aci-gamma-base"
                  type="number"
                  step="0.01"
                  min={0.005}
                  max={0.5}
                  value={gammaBase}
                  onChange={(e) => setGammaBase(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="aci-gamma-boost">Drift Boost (+gamma)</FieldLabel>
                <Input
                  id="aci-gamma-boost"
                  type="number"
                  step="0.01"
                  min={0}
                  max={0.5}
                  value={gammaDriftBoost}
                  onChange={(e) => setGammaDriftBoost(e.target.value)}
                />
              </Field>
            </CardContent>
          </Card>

          {aciError && (
            <Alert variant="danger">
              <AlertTitle>Calibration Error</AlertTitle>
              <AlertDescription>{aciError}</AlertDescription>
            </Alert>
          )}

          {aciResult && activeDriftMetrics && (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card className="p-4">
                  <CardStat
                    label="Drift-Coupled PICP"
                    value={fmtPct(activeDriftMetrics.picp)}
                    sublabel={`Target ${fmtPct(aciResult.nominal_coverage, 0)} · |ACE| ${fmtPct(activeDriftMetrics.abs_ace)}`}
                    tone="brand"
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Winkler Reduction vs Static"
                    value={fmtNum(aciResult.deltas.winkler_reduction, 2)}
                    unit="kW"
                    sublabel={`${fmtNum(aciResult.deltas.winkler_reduction_pct, 1, '%')} vs static baseline`}
                    tone={aciResult.deltas.winkler_reduction >= 0 ? 'success' : 'warning'}
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Imbalance Saved vs Static"
                    value={fmtNum(aciResult.deltas.imbalance_exposure_saved_eur, 2)}
                    unit="EUR"
                    sublabel={`Miss streak Δ ${aciResult.deltas.max_miss_streak_reduction >= 0 ? '-' : '+'}${Math.abs(aciResult.deltas.max_miss_streak_reduction)}`}
                    tone={aciResult.deltas.imbalance_exposure_saved_eur >= 0 ? 'success' : 'default'}
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Residual Drift (PSI)"
                    value={fmtNum(aciResult.residual_drift_summary.psi, 3)}
                    sublabel={`Boosted ${activeDriftMetrics.drift_boost_steps} steps`}
                    tone={
                      aciResult.residual_drift_summary.verdict === 'drift'
                        ? 'danger'
                        : aciResult.residual_drift_summary.verdict === 'warning'
                          ? 'warning'
                          : 'success'
                    }
                  />
                </Card>
              </div>

              <Card>
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>Prediction Fan Chart (Static Baseline vs Drift-Coupled ACI)</CardTitle>
                      <CardDescription>
                        Out-of-sample evaluation suffix ({aciResult.evaluation_steps} steps) with hard energy physics bounds enforced.
                      </CardDescription>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge variant={verdictBadgeVariant(aciResult.residual_drift_summary.verdict)}>
                        PSI: {aciResult.residual_drift_summary.verdict}
                      </Badge>
                      <Badge variant={aciResult.physics_audit.nighttime_zero_collapse_ok ? 'success' : 'danger'}>
                        Night Zero Collapse: {aciResult.physics_audit.nighttime_zero_collapse_ok ? 'PASS' : 'FAIL'}
                      </Badge>
                      <Badge variant={aciResult.physics_audit.clear_sky_ceiling_ok ? 'success' : 'danger'}>
                        Clear-Sky Bound: {aciResult.physics_audit.clear_sky_ceiling_ok ? 'PASS' : 'FAIL'}
                      </Badge>
                      <Badge variant={aciResult.physics_audit.quantile_crossings_count === 0 ? 'success' : 'danger'}>
                        Crossings: {aciResult.physics_audit.quantile_crossings_count}
                      </Badge>
                    </div>
                  </div>
                </CardHeader>
                <CardContent>
                  <EChartsBase option={fanChartOption} height={340} loading={aciBusy} />
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>Probabilistic UQ Strategy Comparison</CardTitle>
                  <CardDescription>
                    All strategies scored identically via compute_interval_metrics, pinball loss, CRPS, and imbalance exposure.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Strategy</TableHead>
                        <TableHead>PICP</TableHead>
                        <TableHead>|ACE|</TableHead>
                        <TableHead>Winkler</TableHead>
                        <TableHead>PINAW</TableHead>
                        <TableHead>CRPS</TableHead>
                        <TableHead>Max Streak</TableHead>
                        <TableHead>Imbalance (EUR)</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {(['static_split', 'online_aci', 'drift_coupled_aci'] as const).map((key) => {
                        const row = aciResult.strategies[key]
                        if (!row) return null
                        return (
                          <TableRow key={key}>
                            <TableCell className="font-medium">{STRATEGY_LABELS[key] ?? key}</TableCell>
                            <TableCell>{fmtPct(row.metrics.picp)}</TableCell>
                            <TableCell>{fmtPct(row.metrics.abs_ace)}</TableCell>
                            <TableCell>{fmtNum(row.metrics.winkler_score, 3)}</TableCell>
                            <TableCell>{fmtNum(row.metrics.pinaw, 3)}</TableCell>
                            <TableCell>{fmtNum(row.metrics.crps, 3)}</TableCell>
                            <TableCell>{row.metrics.max_miss_streak}</TableCell>
                            <TableCell>{fmtNum(row.metrics.imbalance_exposure_eur, 2)}</TableCell>
                          </TableRow>
                        )
                      })}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </>
          )}
        </TabsContent>

        {/* ── TAB 2: REGIME-SHIFT STRESS BACKTEST ─────────────────────────── */}
        <TabsContent value="backtest" className="space-y-4">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Regime-Shift Stress Configuration</CardTitle>
                  <CardDescription>
                    Injects a deterministic variance multiplier and bias shock at shift_step to benchmark post-shift coverage recovery.
                  </CardDescription>
                </div>
                <div className="flex items-center gap-2">
                  {selectedExperimentId === 'sample' && (
                    <Badge variant="warning">{SAMPLE_BADGE_LABEL}</Badge>
                  )}
                  <Button
                    type="button"
                    onClick={() => void handleRunBacktest()}
                    disabled={backtestBusy || !token}
                  >
                    {backtestBusy ? 'Running Stress Backtest…' : 'Run Stress Backtest'}
                  </Button>
                </div>
              </div>
            </CardHeader>
            <CardContent className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <Field>
                <FieldLabel htmlFor="shift-var">Variance Multiplier</FieldLabel>
                <Input
                  id="shift-var"
                  type="number"
                  step="0.25"
                  min={0.5}
                  max={10}
                  value={varianceMultiplier}
                  onChange={(e) => setVarianceMultiplier(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="shift-bias">Bias Shift (kW)</FieldLabel>
                <Input
                  id="shift-bias"
                  type="number"
                  step="0.5"
                  min={-10000}
                  max={10000}
                  value={biasShiftKw}
                  onChange={(e) => setBiasShiftKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="shift-step">Shift Onset Step</FieldLabel>
                <Input
                  id="shift-step"
                  type="number"
                  min={13}
                  max={712}
                  value={shiftStep}
                  onChange={(e) => setShiftStep(e.target.value)}
                  disabled={selectedExperimentId !== 'sample'}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="shift-rec-win">Recovery Window</FieldLabel>
                <Input
                  id="shift-rec-win"
                  type="number"
                  min={4}
                  max={48}
                  value={recoveryWindow}
                  onChange={(e) => setRecoveryWindow(e.target.value)}
                />
              </Field>
            </CardContent>
          </Card>

          {backtestError && (
            <Alert variant="danger">
              <AlertTitle>Backtest Error</AlertTitle>
              <AlertDescription>{backtestError}</AlertDescription>
            </Alert>
          )}

          {backtestResult && activeBacktestPost && (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card className="p-4">
                  <CardStat
                    label="Post-Shift |ACE| Reduction"
                    value={fmtPct(backtestResult.post_shift_deltas.post_shift_abs_ace_reduction)}
                    sublabel={`Drift-Coupled PICP ${fmtPct(activeBacktestPost.post_shift_picp)}`}
                    tone={
                      backtestResult.post_shift_deltas.post_shift_abs_ace_reduction > 0
                        ? 'success'
                        : 'warning'
                    }
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Post-Shift Winkler Gain"
                    value={fmtNum(backtestResult.post_shift_deltas.post_shift_winkler_reduction_pct, 1)}
                    unit="%"
                    sublabel={`-${fmtNum(backtestResult.post_shift_deltas.post_shift_winkler_reduction, 2)} kW vs static`}
                    tone={
                      backtestResult.post_shift_deltas.post_shift_winkler_reduction > 0
                        ? 'success'
                        : 'warning'
                    }
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Post-Shift Imbalance Saved"
                    value={fmtNum(backtestResult.post_shift_deltas.post_shift_imbalance_saved_eur, 2)}
                    unit="EUR"
                    sublabel={`Over ${backtestResult.shift_config.post_shift_steps} post-shift steps`}
                    tone="brand"
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Recovery Latency"
                    value={
                      activeBacktestPost.recovery_latency_steps != null
                        ? `${activeBacktestPost.recovery_latency_steps}`
                        : 'No rec.'
                    }
                    unit={activeBacktestPost.recovery_latency_steps != null ? 'steps' : undefined}
                    sublabel={`Static baseline: ${backtestResult.post_shift_deltas.baseline_recovery_latency_steps ?? 'never'}`}
                    tone="blue"
                  />
                </Card>
              </div>

              <Card>
                <CardHeader>
                  <CardTitle>Rolling Coverage & Residual PSI Recovery Curve</CardTitle>
                  <CardDescription>
                    Vertical dashed marker indicates shift onset at t+{backtestResult.shift_config.shift_step} (variance ×{backtestResult.shift_config.variance_multiplier}, bias {backtestResult.shift_config.bias_shift_kw >= 0 ? '+' : ''}{backtestResult.shift_config.bias_shift_kw} kW).
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <EChartsBase option={backtestChartOption} height={340} loading={backtestBusy} />
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>Post-Shift Strategy Breakdown</CardTitle>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Strategy</TableHead>
                        <TableHead>Post-Shift PICP</TableHead>
                        <TableHead>Post-Shift |ACE|</TableHead>
                        <TableHead>Post-Shift Winkler</TableHead>
                        <TableHead>Mean Width (kW)</TableHead>
                        <TableHead>Imbalance (EUR)</TableHead>
                        <TableHead>Recovery Latency</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {(['static_split', 'online_aci', 'drift_coupled_aci'] as const).map((key) => {
                        const row = backtestResult.post_shift[key]
                        if (!row) return null
                        return (
                          <TableRow key={key}>
                            <TableCell className="font-medium">{STRATEGY_LABELS[key] ?? key}</TableCell>
                            <TableCell>{fmtPct(row.post_shift_picp)}</TableCell>
                            <TableCell>{fmtPct(row.post_shift_abs_ace)}</TableCell>
                            <TableCell>{fmtNum(row.post_shift_winkler, 3)}</TableCell>
                            <TableCell>{fmtNum(row.post_shift_mean_width_kw, 2)}</TableCell>
                            <TableCell>{fmtNum(row.post_shift_imbalance_exposure_eur, 2)}</TableCell>
                            <TableCell>
                              {row.recovery_latency_steps != null
                                ? `${row.recovery_latency_steps} steps`
                                : 'Did not recover'}
                            </TableCell>
                          </TableRow>
                        )
                      })}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </>
          )}
        </TabsContent>

        {/* ── TAB 3: HIERARCHICAL RECONCILIATION ──────────────────────────── */}
        <TabsContent value="reconciliation" className="space-y-4">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>3-Level LEC District Reconciliation</CardTitle>
                  <CardDescription>
                    District → Feeder A / Feeder B → 4 Buildings hierarchy with optimal MinT / WLS / OLS coherent projection.
                  </CardDescription>
                </div>
                <div className="flex items-center gap-2">
                  <Badge variant="warning">{SAMPLE_BADGE_LABEL}</Badge>
                  <Button
                    type="button"
                    onClick={() => void handleRunReconciliation()}
                    disabled={reconBusy || !token}
                  >
                    {reconBusy ? 'Reconciling…' : 'Run Reconciliation'}
                  </Button>
                </div>
              </div>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <Field>
                <FieldLabel>Reconciliation Method</FieldLabel>
                <Select
                  value={reconMethod}
                  onValueChange={(v) => setReconMethod(v as ReconciliationMethod)}
                >
                  <SelectTrigger aria-label="Select reconciliation method">
                    <SelectValue placeholder="Choose method" />
                  </SelectTrigger>
                  <SelectContent>
                    {RECONCILIATION_METHOD_OPTIONS.map((opt) => (
                      <SelectItem key={opt.value} value={opt.value}>
                        {opt.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
              <div className="flex items-end pb-1">
                <Switch
                  checked={nonNegative}
                  onCheckedChange={setNonNegative}
                  label="Enforce non-negative load/PV projection"
                />
              </div>
            </CardContent>
          </Card>

          {reconError && (
            <Alert variant="danger">
              <AlertTitle>Reconciliation Error</AlertTitle>
              <AlertDescription>{reconError}</AlertDescription>
            </Alert>
          )}

          {reconResult && (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card className="p-4">
                  <CardStat
                    label="Base Max Incoherence"
                    value={fmtNum(reconResult.coherence.base_max_incoherence, 3)}
                    unit="kW"
                    sublabel={`${reconResult.n_total} series (${reconResult.n_aggregate} agg / ${reconResult.n_bottom} bottom)`}
                    tone="warning"
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Reconciled Max Incoherence"
                    value={reconResult.coherence.reconciled_max_incoherence.toExponential(1)}
                    unit="kW"
                    sublabel={reconResult.coherence.is_coherent ? 'Coherent (< 1e-9)' : 'Incoherent'}
                    tone={reconResult.coherence.is_coherent ? 'success' : 'danger'}
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Non-Negative Projections"
                    value={reconResult.non_negative_projected_horizons}
                    unit={`/ ${reconResult.n_horizons} h`}
                    sublabel={reconResult.non_negative ? 'Hard >= 0 kW enforced' : 'Unconstrained'}
                    tone="brand"
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Projection Diagnostics"
                    value={reconResult.unbiasedness.is_unbiased ? 'Unbiased' : 'Biased'}
                    sublabel={
                      reconResult.shrinkage_intensity != null
                        ? `Shrinkage λ = ${fmtNum(reconResult.shrinkage_intensity, 3)}`
                        : `Method: ${reconResult.method}`
                    }
                    tone="blue"
                  />
                </Card>
              </div>

              <Card>
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>Base vs Reconciled Hierarchy Means & Coherence Adjustments</CardTitle>
                      <CardDescription>
                        Compares independent base forecasts against coherent {reconResult.method} reconciled forecasts across all {reconResult.n_horizons} horizons.
                      </CardDescription>
                    </div>
                    <Badge variant={reconResult.coherence.is_coherent ? 'success' : 'danger'}>
                      {reconResult.coherence.is_coherent ? 'Coherence Verified' : 'Coherence Violation'}
                    </Badge>
                  </div>
                </CardHeader>
                <CardContent>
                  <EChartsBase option={reconChartOption} height={340} loading={reconBusy} />
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>Per-Series Coherence Summary</CardTitle>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Series</TableHead>
                        <TableHead>Level</TableHead>
                        <TableHead>Base Mean (kW)</TableHead>
                        <TableHead>Reconciled Mean (kW)</TableHead>
                        <TableHead>Reconciled Std (kW)</TableHead>
                        <TableHead>Mean Δ (kW)</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {reconResult.series_names.map((name, idx) => {
                        const baseM = meanOf(reconResult.base_by_series[name] ?? [])
                        const recM = meanOf(reconResult.reconciled_by_series[name] ?? [])
                        const isAgg = reconResult.aggregate_names.includes(name)
                        const std = reconResult.reconciled_std?.[idx] ?? null
                        return (
                          <TableRow key={name}>
                            <TableCell className="font-medium">
                              <Text as="span" mono>
                                {name}
                              </Text>
                            </TableCell>
                            <TableCell>
                              <Badge variant={isAgg ? 'brand' : 'neutral'} size="sm">
                                {isAgg ? 'Aggregate' : 'Bottom'}
                              </Badge>
                            </TableCell>
                            <TableCell>{fmtNum(baseM, 2)}</TableCell>
                            <TableCell>{fmtNum(recM, 2)}</TableCell>
                            <TableCell>{fmtNum(std, 2)}</TableCell>
                            <TableCell>{fmtNum(recM - baseM, 2)}</TableCell>
                          </TableRow>
                        )
                      })}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </>
          )}
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
