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
  ChartCard,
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
import {
  getExperiments,
  runConformalMintReconciliation,
  runCoverageBacktest,
  runDieboldMarianoTest,
  runMultivariateForecastScore,
  type ConformalMintMethod,
  type ConformalMintRequest,
  type ConformalMintResponse,
  type CoverageBacktestResponse,
  type DieboldMarianoResponse,
  type DmLossFn,
  type Experiment,
  type MultivariateScoreRequest,
  type MultivariateScoreResponse,
} from '@/lib/api'
import { FORECAST_VERIFICATION_DESCRIPTION } from './forecast-verification-loading'

// ─── Deterministic PRNG & Labelled Sample Scenario Builders ──────────────────

function mulberry32(seed: number): () => number {
  let state = seed >>> 0
  return () => {
    state = (state + 0x6d2b79f5) >>> 0
    let t = Math.imul(state ^ (state >>> 15), 1 | state)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

function sampleStandardNormal(rng: () => number): number {
  const u1 = Math.max(1e-12, rng())
  const u2 = rng()
  return Math.sqrt(-2.0 * Math.log(u1)) * Math.cos(2.0 * Math.PI * u2)
}

function round3(value: number): number {
  return Math.round(value * 1000) / 1000
}

interface MultivariateSampleData {
  scoreRequest: MultivariateScoreRequest
  dmActuals: number[]
  dmCandidateForecast: number[]
  dmBaselineForecast: number[]
}

function buildMultivariateSamplePreset(variogramOrderP: number): MultivariateSampleData {
  const rng = mulberry32(202604)
  const nCases = 24
  const dim = 4
  const nMembers = 12

  const actuals: number[][] = []
  const candidateEnsembles: number[][][] = []
  const baselineEnsembles: number[][][] = []
  const dmActuals: number[] = []
  const dmCandidateForecast: number[] = []
  const dmBaselineForecast: number[] = []

  for (let t = 0; t < nCases; t += 1) {
    const diurnal = 12.0 + 5.5 * Math.sin((2.0 * Math.PI * (t - 6)) / 24.0)
    const sharedShock = sampleStandardNormal(rng) * 2.2
    const yRow: number[] = []
    for (let d = 0; d < dim; d += 1) {
      const buildingScale = 1.0 + 0.12 * d
      const val = diurnal * buildingScale + sharedShock + sampleStandardNormal(rng) * 0.45
      yRow.push(round3(val))
    }
    actuals.push(yRow)

    // Candidate: spatially correlated ensemble centered on true regime
    const candMembers: number[][] = []
    let candAggregateSum = 0
    for (let m = 0; m < nMembers; m += 1) {
      const memberShock = sampleStandardNormal(rng) * 2.2
      const row: number[] = []
      for (let d = 0; d < dim; d += 1) {
        const buildingScale = 1.0 + 0.12 * d
        const val = diurnal * buildingScale + memberShock + sampleStandardNormal(rng) * 0.45
        row.push(round3(val))
        candAggregateSum += val
      }
      candMembers.push(row)
    }
    candidateEnsembles.push(candMembers)

    // Baseline: uncorrelated independent draws + systematic forecast bias
    const baseMembers: number[][] = []
    let baseAggregateSum = 0
    for (let m = 0; m < nMembers; m += 1) {
      const row: number[] = []
      for (let d = 0; d < dim; d += 1) {
        const buildingScale = 1.0 + 0.12 * d
        const val =
          diurnal * buildingScale + 1.9 + sampleStandardNormal(rng) * 2.4
        row.push(round3(val))
        baseAggregateSum += val
      }
      baseMembers.push(row)
    }
    baselineEnsembles.push(baseMembers)

    const aggActual = yRow.reduce((acc, v) => acc + v, 0)
    dmActuals.push(round3(aggActual))
    dmCandidateForecast.push(round3(candAggregateSum / nMembers))
    dmBaselineForecast.push(round3(baseAggregateSum / nMembers))
  }

  return {
    scoreRequest: {
      actuals,
      candidate_ensembles: candidateEnsembles,
      baseline_ensembles: baselineEnsembles,
      variogram_order_p: variogramOrderP,
    },
    dmActuals,
    dmCandidateForecast,
    dmBaselineForecast,
  }
}

interface CoverageSampleData {
  actuals: number[]
  lower: number[]
  upper: number[]
  baselineLower: number[]
  baselineUpper: number[]
}

function buildCoverageSamplePreset(): CoverageSampleData {
  const n = 48
  const actuals: number[] = []
  const lower: number[] = []
  const upper: number[] = []
  const baselineLower: number[] = []
  const baselineUpper: number[] = []

  // Isolated candidate exceedance indices (5 / 48 = 10.4%, zero consecutive misses)
  const isolatedExceedances = new Set([6, 15, 25, 34, 43])
  // Clustered cloud-ramp baseline exceedance burst (6 consecutive steps -> fails Christoffersen IND)
  const clusteredBurst = new Set([18, 19, 20, 21, 22, 23])

  for (let t = 0; t < n; t += 1) {
    const baseLoad = 18.0 + 7.0 * Math.sin((2.0 * Math.PI * (t - 7)) / 24.0)
    const isIsolatedMiss = isolatedExceedances.has(t)
    const isBurst = clusteredBurst.has(t)
    const actual = round3(
      baseLoad + (isIsolatedMiss ? 3.2 : isBurst ? 2.4 : 0.6 * Math.cos(t * 0.9)),
    )

    // Calibrated candidate: sharp band +/- 2.6 kW, captures cloud ramp adaptively
    const candLo = round3(baseLoad - 2.6)
    const candHi = round3(baseLoad + (isBurst ? 3.1 : 2.6))

    // Uncalibrated baseline: wide band elsewhere, but lags during the 6-step cloud ramp
    const baseLo = round3(baseLoad - 4.2)
    const baseHi = round3(baseLoad + (isBurst ? 1.1 : 4.2))

    actuals.push(actual)
    lower.push(candLo)
    upper.push(candHi)
    baselineLower.push(baseLo)
    baselineUpper.push(baseHi)
  }

  return { actuals, lower, upper, baselineLower, baselineUpper }
}

function buildConformalMintSamplePreset(
  method: ConformalMintMethod,
  alpha: number,
  nonNegative: boolean,
  asymmetricConformal: boolean,
): ConformalMintRequest {
  const rng = mulberry32(202699)
  const hierarchy = {
    children: {
      District_PV: ['Feeder_North', 'Feeder_South'],
      Feeder_North: ['Bldg_1', 'Bldg_2'],
      Feeder_South: ['Bldg_3', 'Bldg_4'],
    },
  }

  const generateBlock = (
    nSteps: number,
  ): { baseRows: number[][]; actualRows: number[][] } => {
    const baseRows: number[][] = []
    const actualRows: number[][] = []

    for (let t = 0; t < nSteps; t += 1) {
      const solarFactor = Math.max(0.06, Math.sin((Math.PI * (t % 12)) / 11.0))
      const bottomActuals: number[] = []
      const bottomBase: number[] = []

      for (let b = 0; b < 4; b += 1) {
        const scale = (1.3 + 0.35 * b) * solarFactor
        // Right-skewed non-negative PV realization (exponential cloud-clearing bursts)
        const expScale = 0.65 * solarFactor + 0.16
        const skewDraw = -Math.log(Math.max(1e-12, rng())) * expScale - expScale
        const actualVal = Math.max(0.0, scale + skewDraw)
        const baseVal = scale + sampleStandardNormal(rng) * 0.58
        bottomActuals.push(round3(actualVal))
        bottomBase.push(round3(baseVal))
      }

      const feederNorthAct = round3(bottomActuals[0] + bottomActuals[1])
      const feederSouthAct = round3(bottomActuals[2] + bottomActuals[3])
      const districtAct = round3(feederNorthAct + feederSouthAct)

      // Incoherent aggregate base forecasts
      const feederNorthBase = round3(
        feederNorthAct + sampleStandardNormal(rng) * 0.95 + 0.65,
      )
      const feederSouthBase = round3(
        feederSouthAct + sampleStandardNormal(rng) * 0.95 - 0.55,
      )
      const districtBase = round3(
        districtAct + sampleStandardNormal(rng) * 1.35 + 0.85,
      )

      actualRows.push([
        districtAct,
        feederNorthAct,
        feederSouthAct,
        ...bottomActuals,
      ])
      baseRows.push([
        districtBase,
        feederNorthBase,
        feederSouthBase,
        ...bottomBase,
      ])
    }
    return { baseRows, actualRows }
  }

  const cal = generateBlock(60)
  const test = generateBlock(24)

  return {
    hierarchy,
    calibration_base_forecasts: cal.baseRows,
    calibration_actuals: cal.actualRows,
    test_base_forecasts: test.baseRows,
    test_actuals: test.actualRows,
    alpha,
    method,
    non_negative: nonNegative,
    asymmetric_conformal: asymmetricConformal,
  }
}

// ─── Formatting Helpers ──────────────────────────────────────────────────────

function fmtNum(val: number | null | undefined, digits = 3): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  return val.toFixed(digits)
}

function fmtPct(val: number | null | undefined, digits = 1): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  return `${(val * 100).toFixed(digits)}%`
}

function fmtSignedPct(val: number | null | undefined, digits = 1): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const sign = val > 0 ? '+' : ''
  return `${sign}${val.toFixed(digits)}%`
}

// ─── Main Workbench Component ────────────────────────────────────────────────

export function ForecastVerificationWorkbench() {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken

  const [activeTab, setActiveTab] = useState<string>('multivariate')
  const [experiments, setExperiments] = useState<Experiment[]>([])

  // Tab 1: Multivariate Scoring & Modified Diebold-Mariano
  const [variogramP, setVariogramP] = useState<string>('0.5')
  const [dmLossFn, setDmLossFn] = useState<DmLossFn>('mse')
  const [dmHorizon, setDmHorizon] = useState<string>('1')
  const [dmSourceMode, setDmSourceMode] = useState<'sample' | 'experiments'>('sample')
  const [dmCandExpId, setDmCandExpId] = useState<string>('')
  const [dmBaseExpId, setDmBaseExpId] = useState<string>('')
  const [mvResult, setMvResult] = useState<MultivariateScoreResponse | null>(null)
  const [dmResult, setDmResult] = useState<DieboldMarianoResponse | null>(null)
  const [mvLoading, setMvLoading] = useState<boolean>(false)
  const [mvError, setMvError] = useState<string | null>(null)

  // Tab 2: Kupiec & Christoffersen Coverage Backtest
  const [covAlpha, setCovAlpha] = useState<string>('0.10')
  const [covExperimentId, setCovExperimentId] = useState<string>('sample')
  const [covSampleInput, setCovSampleInput] = useState<CoverageSampleData>(() =>
    buildCoverageSamplePreset(),
  )
  const [covResult, setCovResult] = useState<CoverageBacktestResponse | null>(null)
  const [covLoading, setCovLoading] = useState<boolean>(false)
  const [covError, setCovError] = useState<string | null>(null)

  // Tab 3: Non-Gaussian Conformalized MinT
  const [mintMethod, setMintMethod] = useState<ConformalMintMethod>('mint_shrink')
  const [mintAlpha, setMintAlpha] = useState<string>('0.10')
  const [mintNonNegative, setMintNonNegative] = useState<boolean>(true)
  const [mintAsymmetric, setMintAsymmetric] = useState<boolean>(true)
  const [mintResult, setMintResult] = useState<ConformalMintResponse | null>(null)
  const [mintLoading, setMintLoading] = useState<boolean>(false)
  const [mintError, setMintError] = useState<string | null>(null)

  // Load owned forecasting experiments from DB
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getExperiments(token)
      .then((rows) => {
        if (cancelled) return
        const forecasting = rows.filter((r) => r.service === 'forecasting')
        setExperiments(forecasting.length > 0 ? forecasting : rows)
      })
      .catch(() => {
        if (!cancelled) showOnlySamples('experiments')
      })
    return () => {
      cancelled = true
    }
  }, [token])

  // Execution callbacks
  const executeTab1 = useCallback(
    async (opts?: {
      pVal?: number
      lossFn?: DmLossFn
      horizon?: number
      sourceMode?: 'sample' | 'experiments'
      candExpId?: string
      baseExpId?: string
    }) => {
      if (!token) return
      const pNum = opts?.pVal ?? Number(variogramP)
      const loss = opts?.lossFn ?? dmLossFn
      const hNum = opts?.horizon ?? Number(dmHorizon)
      const mode = opts?.sourceMode ?? dmSourceMode
      const cId = opts?.candExpId ?? dmCandExpId
      const bId = opts?.baseExpId ?? dmBaseExpId

      setMvLoading(true)
      setMvError(null)
      try {
        const sample = buildMultivariateSamplePreset(pNum)
        const mvPromise = runMultivariateForecastScore(sample.scoreRequest, token)
        const dmPromise =
          mode === 'experiments' && cId && bId
            ? runDieboldMarianoTest(
                {
                  candidate_experiment_id: Number(cId),
                  baseline_experiment_id: Number(bId),
                  loss_fn: loss,
                  horizon: hNum,
                  significance_level: 0.05,
                  alternative: 'two_sided',
                },
                token,
              )
            : runDieboldMarianoTest(
                {
                  actuals: sample.dmActuals,
                  candidate_forecast: sample.dmCandidateForecast,
                  baseline_forecast: sample.dmBaselineForecast,
                  loss_fn: loss,
                  horizon: hNum,
                  significance_level: 0.05,
                  alternative: 'two_sided',
                },
                token,
              )
        const [mvData, dmData] = await Promise.all([mvPromise, dmPromise])
        setMvResult(mvData)
        setDmResult(dmData)
      } catch (err) {
        setMvError(err instanceof Error ? err.message : 'Verification request failed')
      } finally {
        setMvLoading(false)
      }
    },
    [token, variogramP, dmLossFn, dmHorizon, dmSourceMode, dmCandExpId, dmBaseExpId],
  )

  const executeTab2 = useCallback(
    async (opts?: { alphaVal?: number; expSelection?: string }) => {
      if (!token) return
      const alphaNum = opts?.alphaVal ?? Number(covAlpha)
      const sel = opts?.expSelection ?? covExperimentId

      setCovLoading(true)
      setCovError(null)
      try {
        if (sel !== 'sample') {
          const res = await runCoverageBacktest(
            {
              experiment_id: Number(sel),
              alpha: alphaNum,
              significance_level: 0.05,
            },
            token,
          )
          setCovResult(res)
        } else {
          const sample = buildCoverageSamplePreset()
          setCovSampleInput(sample)
          const res = await runCoverageBacktest(
            {
              actuals: sample.actuals,
              lower: sample.lower,
              upper: sample.upper,
              baseline_lower: sample.baselineLower,
              baseline_upper: sample.baselineUpper,
              alpha: alphaNum,
              significance_level: 0.05,
            },
            token,
          )
          setCovResult(res)
        }
      } catch (err) {
        setCovError(err instanceof Error ? err.message : 'Coverage backtest failed')
      } finally {
        setCovLoading(false)
      }
    },
    [token, covAlpha, covExperimentId],
  )

  const executeTab3 = useCallback(
    async (opts?: {
      method?: ConformalMintMethod
      alphaVal?: number
      nonNeg?: boolean
      asym?: boolean
    }) => {
      if (!token) return
      const m = opts?.method ?? mintMethod
      const a = opts?.alphaVal ?? Number(mintAlpha)
      const nn = opts?.nonNeg ?? mintNonNegative
      const asym = opts?.asym ?? mintAsymmetric

      setMintLoading(true)
      setMintError(null)
      try {
        const req = buildConformalMintSamplePreset(m, a, nn, asym)
        const res = await runConformalMintReconciliation(req, token)
        setMintResult(res)
      } catch (err) {
        setMintError(err instanceof Error ? err.message : 'Conformalized MinT failed')
      } finally {
        setMintLoading(false)
      }
    },
    [token, mintMethod, mintAlpha, mintNonNegative, mintAsymmetric],
  )

  // React StrictMode-safe auto-load: guarded strictly on committed state (no premature ref lock!)
  useEffect(() => {
    if (!token || mvResult !== null || mvError !== null) return
    let cancelled = false
    const sample = buildMultivariateSamplePreset(Number(variogramP))
    Promise.all([
      runMultivariateForecastScore(sample.scoreRequest, token),
      runDieboldMarianoTest(
        {
          actuals: sample.dmActuals,
          candidate_forecast: sample.dmCandidateForecast,
          baseline_forecast: sample.dmBaselineForecast,
          loss_fn: dmLossFn,
          horizon: Number(dmHorizon),
          significance_level: 0.05,
          alternative: 'two_sided',
        },
        token,
      ),
    ])
      .then(([mvData, dmData]) => {
        if (cancelled) return
        setMvResult(mvData)
        setDmResult(dmData)
      })
      .catch((err) => {
        if (cancelled) return
        setMvError(err instanceof Error ? err.message : 'Verification request failed')
      })
    return () => {
      cancelled = true
    }
  }, [token, mvResult, mvError, variogramP, dmLossFn, dmHorizon])

  useEffect(() => {
    if (!token || covResult !== null || covError !== null) return
    let cancelled = false
    const sample = buildCoverageSamplePreset()
    runCoverageBacktest(
      {
        actuals: sample.actuals,
        lower: sample.lower,
        upper: sample.upper,
        baseline_lower: sample.baselineLower,
        baseline_upper: sample.baselineUpper,
        alpha: Number(covAlpha),
        significance_level: 0.05,
      },
      token,
    )
      .then((res) => {
        if (cancelled) return
        setCovSampleInput(sample)
        setCovResult(res)
      })
      .catch((err) => {
        if (cancelled) return
        setCovError(err instanceof Error ? err.message : 'Coverage backtest failed')
      })
    return () => {
      cancelled = true
    }
  }, [token, covResult, covError, covAlpha])

  useEffect(() => {
    if (!token || mintResult !== null || mintError !== null) return
    let cancelled = false
    const req = buildConformalMintSamplePreset(
      mintMethod,
      Number(mintAlpha),
      mintNonNegative,
      mintAsymmetric,
    )
    runConformalMintReconciliation(req, token)
      .then((res) => {
        if (cancelled) return
        setMintResult(res)
      })
      .catch((err) => {
        if (cancelled) return
        setMintError(err instanceof Error ? err.message : 'Conformalized MinT failed')
      })
    return () => {
      cancelled = true
    }
  }, [token, mintResult, mintError, mintMethod, mintAlpha, mintNonNegative, mintAsymmetric])

  const isMvLoading = mvLoading || (Boolean(token) && mvResult === null && mvError === null)
  const isCovLoading = covLoading || (Boolean(token) && covResult === null && covError === null)
  const isMintLoading = mintLoading || (Boolean(token) && mintResult === null && mintError === null)

  // ─── Chart Options ─────────────────────────────────────────────────────────

  const multivariateBarOption = useMemo<EChartsOption>(() => {
    if (!mvResult) return {}
    const candEs = mvResult.candidate.mean_energy_score
    const baseEs = mvResult.baseline?.mean_energy_score ?? 0
    const candVs = mvResult.candidate.mean_variogram_score
    const baseVs = mvResult.baseline?.mean_variogram_score ?? 0
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { top: 4 },
      grid: { left: 52, right: 24, top: 40, bottom: 32 },
      xAxis: {
        type: 'category',
        data: ['Energy Score (lower = better)', `Variogram Score p=${mvResult.variogram_order_p}`],
      },
      yAxis: { type: 'value', name: 'Score' },
      series: [
        {
          name: 'Baseline ensemble',
          type: 'bar',
          barMaxWidth: 42,
          data: [round3(baseEs), round3(baseVs)],
        },
        {
          name: 'Candidate ensemble',
          type: 'bar',
          barMaxWidth: 42,
          data: [round3(candEs), round3(candVs)],
        },
      ],
    }
  }, [mvResult])

  const perCaseEnergyOption = useMemo<EChartsOption>(() => {
    if (!mvResult) return {}
    const labels = mvResult.candidate.per_case_energy_scores.map((_, idx) => `T+${idx + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 4 },
      grid: { left: 52, right: 20, top: 40, bottom: 32 },
      xAxis: { type: 'category', data: labels },
      yAxis: { type: 'value', name: 'Energy Score' },
      series: [
        ...(mvResult.baseline
          ? [
              {
                name: 'Baseline ES',
                type: 'line' as const,
                smooth: true,
                data: mvResult.baseline.per_case_energy_scores.map(round3),
              },
            ]
          : []),
        {
          name: 'Candidate ES',
          type: 'line',
          smooth: true,
          data: mvResult.candidate.per_case_energy_scores.map(round3),
        },
      ],
    }
  }, [mvResult])

  const coverageFanOption = useMemo<EChartsOption>(() => {
    if (!covResult) return {}
    if (covResult.data_source === 'database_experiment') {
      const labels = covResult.exceedance_sequence.map((_, idx) => `Step ${idx + 1}`)
      return {
        tooltip: { trigger: 'axis' },
        grid: { left: 52, right: 20, top: 32, bottom: 32 },
        xAxis: { type: 'category', data: labels },
        yAxis: { type: 'value', min: 0, max: 1, name: 'Exceedance (0/1)' },
        series: [
          {
            name: 'Interval Exceedance',
            type: 'bar',
            data: covResult.exceedance_sequence,
          },
        ],
      }
    }

    const labels = covSampleInput.actuals.map((_, idx) => `H${idx + 1}`)
    const bandWidth = covSampleInput.upper.map((hi, idx) =>
      round3(Math.max(0, hi - covSampleInput.lower[idx])),
    )
    const exceedMarkers: Array<[string, number]> = []
    covResult.exceedance_sequence.forEach((hit, idx) => {
      if (hit === 1) {
        exceedMarkers.push([labels[idx], covSampleInput.actuals[idx]])
      }
    })

    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 4 },
      grid: { left: 52, right: 20, top: 40, bottom: 32 },
      xAxis: { type: 'category', data: labels },
      yAxis: { type: 'value', name: 'Power (kW)' },
      series: [
        {
          name: 'Lower bound',
          type: 'line',
          stack: 'pi-band',
          symbol: 'none',
          lineStyle: { opacity: 0.4, type: 'dashed' },
          data: covSampleInput.lower,
        },
        {
          name: 'Prediction interval band',
          type: 'line',
          stack: 'pi-band',
          symbol: 'none',
          lineStyle: { opacity: 0 },
          areaStyle: { opacity: 0.22 },
          data: bandWidth,
        },
        {
          name: 'Observed actual',
          type: 'line',
          smooth: true,
          symbolSize: 4,
          data: covSampleInput.actuals,
        },
        {
          name: 'Exceedance',
          type: 'scatter',
          symbolSize: 10,
          data: exceedMarkers,
        },
      ],
    }
  }, [covResult, covSampleInput])

  const conformalWinklerOption = useMemo<EChartsOption>(() => {
    if (!mintResult) return {}
    const rows = mintResult.baseline_delta.per_series_comparison
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { top: 4 },
      grid: { left: 52, right: 20, top: 40, bottom: 48 },
      xAxis: {
        type: 'category',
        data: rows.map((r) => r.series_name),
        axisLabel: { rotate: 18 },
      },
      yAxis: { type: 'value', name: 'Winkler Score (lower = better)' },
      series: [
        {
          name: 'Gaussian MinT baseline',
          type: 'bar',
          barMaxWidth: 30,
          data: rows.map((r) => round3(r.winkler_gaussian ?? 0)),
        },
        {
          name: 'Conformalized MinT',
          type: 'bar',
          barMaxWidth: 30,
          data: rows.map((r) => round3(r.winkler_conformal ?? 0)),
        },
      ],
    }
  }, [mintResult])

  const conformalPicpOption = useMemo<EChartsOption>(() => {
    if (!mintResult) return {}
    const rows = mintResult.baseline_delta.per_series_comparison
    const nominalPct = round3(mintResult.nominal_coverage * 100)
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { top: 4 },
      grid: { left: 52, right: 20, top: 40, bottom: 48 },
      xAxis: {
        type: 'category',
        data: rows.map((r) => r.series_name),
        axisLabel: { rotate: 18 },
      },
      yAxis: { type: 'value', min: 0, max: 100, name: 'Coverage PICP (%)' },
      series: [
        {
          name: 'Gaussian MinT PICP (%)',
          type: 'bar',
          barMaxWidth: 26,
          data: rows.map((r) => round3((r.picp_gaussian ?? 0) * 100)),
        },
        {
          name: 'Conformalized MinT PICP (%)',
          type: 'bar',
          barMaxWidth: 26,
          data: rows.map((r) => round3((r.picp_conformal ?? 0) * 100)),
        },
        {
          name: `Nominal target (${nominalPct}%)`,
          type: 'line',
          symbol: 'none',
          lineStyle: { type: 'dashed', width: 2 },
          data: rows.map(() => nominalPct),
        },
      ],
    }
  }, [mintResult])

  // ─── DM Verdict Badge Helper ───────────────────────────────────────────────

  const dmVerdictBadge = useMemo(() => {
    if (!dmResult) return null
    if (!dmResult.statistically_significant || dmResult.winner === 'tie') {
      return (
        <Badge variant="neutral">
          Not Significant (p = {fmtNum(dmResult.p_value, 4)})
        </Badge>
      )
    }
    if (dmResult.winner === 'candidate') {
      return (
        <Badge variant="success">
          Candidate Better (p = {fmtNum(dmResult.p_value, 4)})
        </Badge>
      )
    }
    return (
      <Badge variant="warning">
        Baseline Better (p = {fmtNum(dmResult.p_value, 4)})
      </Badge>
    )
  }, [dmResult])

  if (status === 'loading') {
    return (
      <DashboardPageShell
        header={
          <PageHeader
            back={{ href: '/dashboard', label: 'Dashboard' }}
            title="Forecast verification"
            description={FORECAST_VERIFICATION_DESCRIPTION}
          />
        }
      >
        <div className="flex items-center gap-2 py-10">
          <Spinner size="sm" />
          <Text tone="soft">Authenticating session…</Text>
        </div>
      </DashboardPageShell>
    )
  }

  return (
    <DashboardPageShell
      header={
        <PageHeader
          back={{ href: '/dashboard', label: 'Dashboard' }}
          title="Forecast verification"
          description={FORECAST_VERIFICATION_DESCRIPTION}
          badge={
            <Badge variant="info" dot>
              Multivariate UQ &amp; Conformal MinT
            </Badge>
          }
        />
      }
    >
      <div className="flex flex-col gap-3">
        <Tabs value={activeTab} onValueChange={setActiveTab}>
          <TabsList>
            <TabsTrigger value="multivariate">
              Multivariate Scoring &amp; DM Significance
            </TabsTrigger>
            <TabsTrigger value="coverage">
              Kupiec &amp; Christoffersen Backtest
            </TabsTrigger>
            <TabsTrigger value="conformal-mint">
              Conformalized MinT Hierarchy
            </TabsTrigger>
          </TabsList>

          {/* ── TAB 1: Multivariate Proper Scoring & Finite-Sample Modified DM ── */}
          <TabsContent value="multivariate" className="mt-4 flex flex-col gap-5">
            <Card>
              <CardHeader
                action={
                  <div className="flex items-center gap-2">
                    <Badge variant="warning">
                      {dmSourceMode === 'experiments'
                        ? 'DB Experiments (DM) + Sample (Multivariate)'
                        : 'Sample scenario (labelled)'}
                    </Badge>
                    <Button
                      type="button"
                      size="sm"
                      onClick={() => void executeTab1()}
                      disabled={isMvLoading || !token}
                    >
                      {isMvLoading ? 'Running…' : 'Run verification'}
                    </Button>
                  </div>
                }
              >
                <CardTitle>Multivariate Score &amp; Finite-Sample Modified DM Controls</CardTitle>
                <CardDescription>
                  Evaluate 4-building correlated ensemble forecasts via unbiased Energy Score and
                  Variogram Score, paired with Newey-West HAC Finite-Sample Modified Diebold-Mariano
                  significance testing.
                </CardDescription>
              </CardHeader>
              <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <div className="flex flex-col gap-1.5">
                  <Text as="span" size="xs" weight="medium" tone="soft">
                    Variogram order p
                  </Text>
                  <Select value={variogramP} onValueChange={setVariogramP}>
                    <SelectTrigger aria-label="Variogram order p">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="0.5">p = 0.5 (standard)</SelectItem>
                      <SelectItem value="1.0">p = 1.0 (linear)</SelectItem>
                      <SelectItem value="2.0">p = 2.0 (quadratic)</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex flex-col gap-1.5">
                  <Text as="span" size="xs" weight="medium" tone="soft">
                    DM loss function
                  </Text>
                  <Select
                    value={dmLossFn}
                    onValueChange={(v) => setDmLossFn(v as DmLossFn)}
                  >
                    <SelectTrigger aria-label="DM loss function">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="mse">Squared error (MSE)</SelectItem>
                      <SelectItem value="mae">Absolute error (MAE)</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex flex-col gap-1.5">
                  <Text as="span" size="xs" weight="medium" tone="soft">
                    Forecast horizon h (HAC lag h-1)
                  </Text>
                  <Select value={dmHorizon} onValueChange={setDmHorizon}>
                    <SelectTrigger aria-label="Forecast horizon">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="1">h = 1 step</SelectItem>
                      <SelectItem value="2">h = 2 steps</SelectItem>
                      <SelectItem value="4">h = 4 steps</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex flex-col gap-1.5">
                  <Text as="span" size="xs" weight="medium" tone="soft">
                    Diebold-Mariano data source
                  </Text>
                  <Select
                    value={dmSourceMode}
                    onValueChange={(v) =>
                      setDmSourceMode(v as 'sample' | 'experiments')
                    }
                  >
                    <SelectTrigger aria-label="Diebold-Mariano data source">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="sample">Sample scenario (labelled)</SelectItem>
                      <SelectItem value="experiments">Owned DB Experiments</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                {dmSourceMode === 'experiments' && (
                  <>
                    <div className="flex flex-col gap-1.5 sm:col-span-1 lg:col-span-2">
                      <Text as="span" size="xs" weight="medium" tone="soft">
                        Candidate Experiment (DB)
                      </Text>
                      <Select value={dmCandExpId} onValueChange={setDmCandExpId}>
                        <SelectTrigger aria-label="Candidate Experiment">
                          <SelectValue placeholder="Select candidate experiment" />
                        </SelectTrigger>
                        <SelectContent>
                          {experiments.map((exp) => (
                            <SelectItem key={exp.id} value={String(exp.id)}>
                              #{exp.id} — {exp.name}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="flex flex-col gap-1.5 sm:col-span-1 lg:col-span-2">
                      <Text as="span" size="xs" weight="medium" tone="soft">
                        Baseline Experiment (DB)
                      </Text>
                      <Select value={dmBaseExpId} onValueChange={setDmBaseExpId}>
                        <SelectTrigger aria-label="Baseline Experiment">
                          <SelectValue placeholder="Select baseline experiment" />
                        </SelectTrigger>
                        <SelectContent>
                          {experiments.map((exp) => (
                            <SelectItem key={exp.id} value={String(exp.id)}>
                              #{exp.id} — {exp.name}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                  </>
                )}
              </CardContent>
            </Card>

            {mvError && (
              <Alert variant="danger">
                <AlertTitle>Multivariate verification error</AlertTitle>
                <AlertDescription>{mvError}</AlertDescription>
              </Alert>
            )}

            {mvResult && dmResult && (
              <>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Card className="p-4">
                    <CardStat
                      label="Energy Score Skill vs Baseline"
                      value={fmtPct(mvResult.baseline_delta?.energy_skill_score)}
                      sublabel={`Cand ${fmtNum(mvResult.candidate.mean_energy_score)} vs Base ${fmtNum(mvResult.baseline?.mean_energy_score)}`}
                      tone={
                        mvResult.baseline_delta?.improved_on_energy_score
                          ? 'success'
                          : 'warning'
                      }
                    />
                  </Card>
                  <Card className="p-4">
                    <CardStat
                      label="Variogram Score Skill vs Baseline"
                      value={fmtPct(mvResult.baseline_delta?.variogram_skill_score)}
                      sublabel={`Cand ${fmtNum(mvResult.candidate.mean_variogram_score)} vs Base ${fmtNum(mvResult.baseline?.mean_variogram_score)}`}
                      tone={
                        mvResult.baseline_delta?.improved_on_variogram_score
                          ? 'success'
                          : 'warning'
                      }
                    />
                  </Card>
                  <Card className="p-4">
                    <CardStat
                      label="Modified DM Statistic"
                      value={fmtNum(dmResult.modified_dm_stat, 3)}
                      sublabel={`Factor ${fmtNum(dmResult.finite_sample_factor, 4)} · HAC lag ${dmResult.max_lag} · df=${dmResult.degrees_of_freedom}`}
                      tone={dmResult.statistically_significant ? 'brand' : 'default'}
                    />
                  </Card>
                  <Card className="p-4">
                    <CardStat
                      label="DM Loss Reduction vs Baseline"
                      value={fmtSignedPct(dmResult.baseline_delta.loss_reduction_pct)}
                      sublabel={dmVerdictBadge}
                      tone={dmResult.winner === 'candidate' ? 'success' : 'warning'}
                    />
                  </Card>
                </div>

                <div className="grid gap-5 lg:grid-cols-2">
                  <ChartCard
                    title="Energy Score & Variogram Score Comparison"
                    description="Lower scores indicate superior joint calibration and spatial-temporal dependence."
                  >
                    <EChartsBase option={multivariateBarOption} height={300} />
                  </ChartCard>
                  <ChartCard
                    title="Per-Origin Energy Score Trajectory"
                    description={`${mvResult.n_cases} forecast origins × ${mvResult.dimension} LEC buildings (${mvResult.ensemble_size} ensemble members)`}
                  >
                    <EChartsBase option={perCaseEnergyOption} height={300} />
                  </ChartCard>
                </div>
              </>
            )}
          </TabsContent>

          {/* ── TAB 2: Kupiec POF & Christoffersen Coverage Backtest ── */}
          <TabsContent value="coverage" className="mt-4 flex flex-col gap-5">
            <Card>
              <CardHeader
                action={
                  <div className="flex items-center gap-2">
                    <Badge
                      variant={
                        covResult?.data_source === 'database_experiment'
                          ? 'info'
                          : 'warning'
                      }
                    >
                      {covResult?.data_source === 'database_experiment'
                        ? `DB Experiment #${covResult.hydrated_experiment_id}`
                        : 'Sample scenario (labelled)'}
                    </Badge>
                    <Button
                      type="button"
                      size="sm"
                      onClick={() => void executeTab2()}
                      disabled={isCovLoading || !token}
                    >
                      {isCovLoading ? 'Running…' : 'Run backtest'}
                    </Button>
                  </div>
                }
              >
                <CardTitle>Kupiec POF &amp; Christoffersen Independence Controls</CardTitle>
                <CardDescription>
                  Test unconditional coverage (LR_uc), first-order exceedance independence (LR_ind),
                  and joint conditional coverage (LR_cc) on either the labelled cloud-ramp sample or
                  an owned DB forecasting experiment.
                </CardDescription>
              </CardHeader>
              <CardContent className="grid gap-4 sm:grid-cols-2">
                <div className="flex flex-col gap-1.5">
                  <Text as="span" size="xs" weight="medium" tone="soft">
                    Data source (Sample or DB Experiment)
                  </Text>
                  <Select value={covExperimentId} onValueChange={setCovExperimentId}>
                    <SelectTrigger aria-label="Coverage backtest source">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="sample">
                        Sample scenario (labelled): 48h clustered cloud-ramp
                      </SelectItem>
                      {experiments.map((exp) => (
                        <SelectItem key={exp.id} value={String(exp.id)}>
                          DB Experiment #{exp.id} — {exp.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex flex-col gap-1.5">
                  <Text as="span" size="xs" weight="medium" tone="soft">
                    Nominal miscoverage rate α
                  </Text>
                  <Select value={covAlpha} onValueChange={setCovAlpha}>
                    <SelectTrigger aria-label="Nominal miscoverage rate">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="0.05">α = 0.05 (95% PI)</SelectItem>
                      <SelectItem value="0.10">α = 0.10 (90% PI)</SelectItem>
                      <SelectItem value="0.20">α = 0.20 (80% PI)</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </CardContent>
            </Card>

            {covError && (
              <Alert variant="danger">
                <AlertTitle>Coverage backtest error</AlertTitle>
                <AlertDescription>{covError}</AlertDescription>
              </Alert>
            )}

            {covResult && (
              <>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Card className="p-4">
                    <CardStat
                      label="Kupiec POF (LR_uc)"
                      value={fmtNum(covResult.kupiec_uc.lr_stat, 3)}
                      sublabel={
                        <Badge
                          variant={covResult.passes_uc ? 'success' : 'danger'}
                          size="sm"
                        >
                          {covResult.passes_uc ? 'PASS' : 'FAIL'} · p ={' '}
                          {fmtNum(covResult.kupiec_uc.p_value, 4)}
                        </Badge>
                      }
                      tone={covResult.passes_uc ? 'success' : 'danger'}
                    />
                  </Card>
                  <Card className="p-4">
                    <CardStat
                      label="Christoffersen Independence (LR_ind)"
                      value={fmtNum(covResult.christoffersen_ind.lr_stat, 3)}
                      sublabel={
                        <Badge
                          variant={covResult.passes_ind ? 'success' : 'danger'}
                          size="sm"
                        >
                          {covResult.passes_ind ? 'PASS' : 'FAIL'} · p ={' '}
                          {fmtNum(covResult.christoffersen_ind.p_value, 4)}
                        </Badge>
                      }
                      tone={covResult.passes_ind ? 'success' : 'danger'}
                    />
                  </Card>
                  <Card className="p-4">
                    <CardStat
                      label="Joint Conditional Coverage (LR_cc)"
                      value={fmtNum(covResult.conditional_coverage_cc.lr_stat, 3)}
                      sublabel={
                        <Badge
                          variant={covResult.passes_cc ? 'success' : 'danger'}
                          size="sm"
                        >
                          {covResult.passes_cc ? 'PASS' : 'FAIL'} · p ={' '}
                          {fmtNum(covResult.conditional_coverage_cc.p_value, 4)}
                        </Badge>
                      }
                      tone={covResult.passes_cc ? 'success' : 'danger'}
                    />
                  </Card>
                  <Card className="p-4">
                    <CardStat
                      label="Winkler Score & Calibration"
                      value={fmtNum(covResult.winkler_score, 2)}
                      sublabel={
                        covResult.baseline_delta
                          ? `Skill ${fmtPct(covResult.baseline_delta.winkler_skill_score)} · PICP ${fmtPct(covResult.picp)}`
                          : `PICP ${fmtPct(covResult.picp)} (target ${fmtPct(covResult.nominal_coverage)})`
                      }
                      tone={
                        covResult.baseline_delta &&
                        covResult.baseline_delta.winkler_delta < 0
                          ? 'success'
                          : 'brand'
                      }
                    />
                  </Card>
                </div>

                <ChartCard
                  title="Prediction Interval Fan & Exceedance Markers"
                  description={`Exceedances: ${covResult.n_exceedances}/${covResult.n_samples} (${fmtPct(covResult.empirical_exceedance_rate)}) · Markov transitions n00=${covResult.transitions.n00}, n01=${covResult.transitions.n01}, n10=${covResult.transitions.n10}, n11=${covResult.transitions.n11}`}
                  actions={
                    covResult.baseline_delta?.passes_cc_upgraded ? (
                      <Badge variant="success">
                        Upgraded Conditional Coverage vs Baseline
                      </Badge>
                    ) : null
                  }
                >
                  <EChartsBase option={coverageFanOption} height={320} />
                </ChartCard>
              </>
            )}
          </TabsContent>

          {/* ── TAB 3: Non-Gaussian Conformalized MinT Hierarchy ── */}
          <TabsContent value="conformal-mint" className="mt-4 flex flex-col gap-5">
            <Card>
              <CardHeader
                action={
                  <div className="flex items-center gap-2">
                    <Badge variant="warning">Sample scenario (labelled)</Badge>
                    <Button
                      type="button"
                      size="sm"
                      onClick={() => void executeTab3()}
                      disabled={isMintLoading || !token}
                    >
                      {isMintLoading ? 'Reconciling…' : 'Run Conformal MinT'}
                    </Button>
                  </div>
                }
              >
                <CardTitle>Non-Gaussian Conformalized MinT Hierarchy Controls</CardTitle>
                <CardDescription>
                  Compare distribution-free asymmetric split-conformal MinT with exact non-negative
                  coherent projection against a Gaussian MinT baseline on a skewed 3-level PV LEC
                  hierarchy (District → Feeders → 4 Buildings).
                </CardDescription>
              </CardHeader>
              <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <div className="flex flex-col gap-1.5">
                  <Text as="span" size="xs" weight="medium" tone="soft">
                    Reconciliation method
                  </Text>
                  <Select
                    value={mintMethod}
                    onValueChange={(v) => setMintMethod(v as ConformalMintMethod)}
                  >
                    <SelectTrigger aria-label="Reconciliation method">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="mint_shrink">MinT-Shrink (Ledoit-Wolf)</SelectItem>
                      <SelectItem value="wls_var">WLS-Variance</SelectItem>
                      <SelectItem value="ols">OLS</SelectItem>
                      <SelectItem value="bottom_up">Bottom-Up</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex flex-col gap-1.5">
                  <Text as="span" size="xs" weight="medium" tone="soft">
                    Nominal miscoverage rate α
                  </Text>
                  <Select value={mintAlpha} onValueChange={setMintAlpha}>
                    <SelectTrigger aria-label="Conformal alpha">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="0.05">α = 0.05 (95% PI)</SelectItem>
                      <SelectItem value="0.10">α = 0.10 (90% PI)</SelectItem>
                      <SelectItem value="0.20">α = 0.20 (80% PI)</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex items-center pt-5">
                  <Switch
                    checked={mintNonNegative}
                    onCheckedChange={setMintNonNegative}
                    label="Non-negative coherent projection"
                  />
                </div>

                <div className="flex items-center pt-5">
                  <Switch
                    checked={mintAsymmetric}
                    onCheckedChange={setMintAsymmetric}
                    label="Asymmetric conformal tails"
                  />
                </div>
              </CardContent>
            </Card>

            {mintError && (
              <Alert variant="danger">
                <AlertTitle>Conformalized MinT error</AlertTitle>
                <AlertDescription>{mintError}</AlertDescription>
              </Alert>
            )}

            {mintResult && (
              <>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Card className="p-4">
                    <CardStat
                      label="Bottom-Up Coherence"
                      value={mintResult.coherence.is_coherent ? 'Coherent' : 'Incoherent'}
                      sublabel={`Max err ${mintResult.coherence.reconciled_max_incoherence.toExponential(1)} (base ${fmtNum(mintResult.coherence.base_max_incoherence, 2)})`}
                      tone={mintResult.coherence.is_coherent ? 'success' : 'danger'}
                    />
                  </Card>
                  <Card className="p-4">
                    <CardStat
                      label="Zero Negative PV Bounds"
                      value={`${mintResult.non_negative_violations_conformal} violations`}
                      sublabel={`Eliminated ${mintResult.baseline_delta.negative_bounds_eliminated} negative Gaussian bounds`}
                      tone={
                        mintResult.non_negative_violations_conformal === 0
                          ? 'success'
                          : 'warning'
                      }
                    />
                  </Card>
                  <Card className="p-4">
                    <CardStat
                      label="Winkler Improvement vs Gaussian"
                      value={fmtSignedPct(
                        mintResult.baseline_delta.winkler_improvement_pct,
                      )}
                      sublabel={`Conf ${fmtNum(mintResult.baseline_delta.mean_winkler_conformal, 2)} vs Gauss ${fmtNum(mintResult.baseline_delta.mean_winkler_gaussian, 2)}`}
                      tone={
                        (mintResult.baseline_delta.winkler_improvement_pct ?? 0) > 0
                          ? 'success'
                          : 'warning'
                      }
                    />
                  </Card>
                  <Card className="p-4">
                    <CardStat
                      label="Mean Empirical Coverage (PICP)"
                      value={fmtPct(mintResult.baseline_delta.mean_picp_conformal)}
                      sublabel={`Gaussian baseline: ${fmtPct(mintResult.baseline_delta.mean_picp_gaussian)} · target ${fmtPct(mintResult.nominal_coverage)}`}
                      tone="brand"
                    />
                  </Card>
                </div>

                <div className="grid gap-5 lg:grid-cols-2">
                  <ChartCard
                    title="Per-Level Winkler Score: Gaussian vs Conformalized MinT"
                    description="Lower Winkler Score indicates sharper, better-calibrated intervals across skewed PV levels."
                  >
                    <EChartsBase option={conformalWinklerOption} height={300} />
                  </ChartCard>
                  <ChartCard
                    title="Per-Level Empirical Coverage (PICP) vs Nominal Target"
                    description={`Calibration set: ${mintResult.n_calibration} steps · Test set: ${mintResult.n_test} steps`}
                  >
                    <EChartsBase option={conformalPicpOption} height={300} />
                  </ChartCard>
                </div>

                <Card>
                  <CardHeader>
                    <CardTitle>Per-Level Hierarchy Verification Breakdown</CardTitle>
                    <CardDescription>
                      Asymmetric conformal radii, empirical coverage, Winkler deltas, and negative
                      bound elimination across District, Feeder, and Building nodes.
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Series</TableHead>
                          <TableHead>Level</TableHead>
                          <TableHead>Conformal Radii (Lo / Hi)</TableHead>
                          <TableHead>PICP (Conf / Gauss)</TableHead>
                          <TableHead>Winkler (Conf / Gauss)</TableHead>
                          <TableHead>Negative Bounds (Conf / Gauss)</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {mintResult.baseline_delta.per_series_comparison.map((row) => (
                          <TableRow key={row.series_name}>
                            <TableCell className="font-medium">
                              {row.series_name}
                            </TableCell>
                            <TableCell>
                              <Badge
                                variant={row.is_aggregate ? 'brand' : 'neutral'}
                                size="sm"
                              >
                                {row.is_aggregate ? 'Aggregate' : 'Bottom'}
                              </Badge>
                            </TableCell>
                            <TableCell>
                              {fmtNum(row.conformal_lower_radius, 2)} /{' '}
                              {fmtNum(row.conformal_upper_radius, 2)}
                            </TableCell>
                            <TableCell>
                              {fmtPct(row.picp_conformal)} / {fmtPct(row.picp_gaussian)}
                            </TableCell>
                            <TableCell>
                              {fmtNum(row.winkler_conformal, 2)} /{' '}
                              {fmtNum(row.winkler_gaussian, 2)}
                            </TableCell>
                            <TableCell>
                              {row.negative_bounds_conformal} /{' '}
                              {row.negative_bounds_gaussian}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </CardContent>
                </Card>
              </>
            )}
          </TabsContent>
        </Tabs>
      </div>
    </DashboardPageShell>
  )
}
